"""D-TF-84: the Delegator's mail (design 2026-11-30 revision 3, PROP-33,
PROP-34 and PROP-40, approved as DEC-44, DEC-45 and DEC-50; work order
2026-12-01, phase 8).

- Pace and deadline signals: derived each step with no model, sent once
  from the driver to the run's Delegator, keyed by kind, unit and mark,
  never by a clock reading (I-40).
- The Delegator's mailbox in its view and digest: a new message asks it
  once; its delivery asks nobody again.
- SEND_MESSAGE (answer, ask the Engineer, a notice to a scope, renew,
  withdraw) and ACKNOWLEDGE, each closing what it answers.
- The run's mail closed at its end (I-43); settings fixed with the
  objective (I-48).
"""

import unittest
from argparse import Namespace

from intelligence import mail
from intelligence.driver import ContinuousDriver
from intelligence.orchestrator import (OrchestrationApplicator,
                                       OrchestratorPlanningView,
                                       OrchestratorService,
                                       validate_orchestration_decision)
from intelligence.orchestrator_policy import _render_orchestrator_view
from test_mail import T0, _Case, _at

SETTLED = "UPDATE project_assignments SET settled_utc = ? WHERE attempt_id" \
          " = 'at_done'"


class PaceTests(_Case):

    def setUp(self):
        super(PaceTests, self).setUp()
        self.plan.conn.execute(SETTLED, ("2026-12-01T09:33:00Z",))
        self.plan.conn.execute(
            "INSERT INTO orchestration_edges (edge_id, orchestration_id,"
            " source_node_id, target_node_id, dependency_kind, status)"
            " VALUES ('oe_1', 'run_1', 'nd_inv', 'nd_rev', 'DATA',"
            " 'PENDING')")

    def test_a_unit_past_its_mark_is_slow_and_says_what_it_blocks(self):
        self.assertEqual(mail.pace_signals(self.plan, "run_1", _at(0), None,
                                           None), [])
        signals = mail.pace_signals(self.plan, "run_1", _at(60), None, None)
        self.assertEqual(sorted(s["unit"] for s in signals),
                         ["inv", "inv2", "rev"])
        inv = next(s for s in signals if s["unit"] == "inv")
        self.assertEqual(inv["key"], "PACE:inv:slow")
        self.assertIn("median is 30 minutes", inv["body"])
        self.assertIn("It blocks rev", inv["body"])
        rev = next(s for s in signals if s["unit"] == "rev")
        self.assertIn("no peer has finished", rev["body"])

    def test_the_deadline_marks_follow_the_wall_bound(self):
        launch = {"started": "2026-12-01T09:00:00.000Z",
                  "wall_seconds": 7200}
        marks = [s["mark"] for s in mail.pace_signals(
            self.plan, "run_1", _at(0), launch, {"slow_floor_minutes": 999})
            if s["kind"] == "DEADLINE"]
        self.assertEqual(marks, ["0.5"])
        marks = [s["key"] for s in mail.pace_signals(
            self.plan, "run_1", _at(31), launch, {"slow_floor_minutes": 999})
            if s["kind"] == "DEADLINE"]
        self.assertEqual(marks, ["DEADLINE:2026-12-01T09:00:00.000Z:0.5",
                                 "DEADLINE:2026-12-01T09:00:00.000Z:0.75"])

    def test_the_driver_sends_each_signal_once_and_shows_the_mailbox(self):
        fake = Namespace(plan=self.plan, mail_settings={}, _launch=None,
                         mail_router=lambda objective: mail.Router(
                             self.plan))
        run = {"objective_id": "obj_1", "orchestration_id": "run_1"}
        bound = [{"sequence_id": "sq_inv"}]
        for minute in (60, 61):
            _router, view = ContinuousDriver._run_mail(fake, run, bound,
                                                       _at(minute))
        self.assertEqual(sorted(m["kind"] for m in view["messages"]),
                         ["PACE", "PACE", "PACE"])
        self.assertTrue(all(m["sender_words"] == "the driver"
                            for m in view["messages"]))
        self.assertIsNotNone(mail.settings_of(self.plan, "obj_1"))


class ApplicatorTests(_Case):

    def _apply(self, decision, now=T0):
        applicator = OrchestrationApplicator(self.plan,
                                             orchestration_id="run_1",
                                             router=self.router)
        return applicator._apply_one(
            validate_orchestration_decision(decision), now)

    def test_an_answer_goes_to_the_sender_and_closes_the_question(self):
        q = self.router.send(T0, "SESSION@at_inv", "SCOPE_REPORT",
                             "Three parts left.",
                             recipient="ORCHESTRATOR@run_1")["messages"][0]
        out = self._apply({"class": "SEND_MESSAGE", "kind": "ANSWER",
                           "in_reply_to": q, "body": "Keep the two parts."})
        self.assertEqual(out["status"], "APPLIED")
        self.assertEqual(self._box("ORCHESTRATOR@run_1"), [])
        answer = self._box("SESSION@at_inv")[0]
        self.assertEqual((answer["kind"], answer["in_reply_to"]),
                         ("ANSWER", q))

    def test_a_question_to_the_engineer_and_a_notice_to_a_unit(self):
        out = self._apply({"class": "SEND_MESSAGE", "kind": "QUESTION",
                           "to": "ENGINEER", "body": "Is the view right?"})
        self.assertEqual(out["status"], "APPLIED")
        self.assertEqual(len(self._box("ENGINEER@obj_1")), 1)
        out = self._apply({"class": "SEND_MESSAGE", "kind": "NOTICE",
                           "scope": "unit", "target": "rev",
                           "body": "The catalog is back."})
        self.assertEqual(out["status"], "APPLIED")
        self.assertEqual(len(self._box("SESSION@at_rev")), 1)
        out = self._apply({"class": "SEND_MESSAGE", "kind": "NOTICE",
                           "scope": "unit", "target": "nowhere",
                           "body": "x"})
        self.assertEqual(out["status"], "REJECTED")

    def test_a_notice_is_renewed_and_withdrawn_by_decision(self):
        nid = self._apply({"class": "SEND_MESSAGE", "kind": "NOTICE",
                           "scope": "run", "body": "Outage."})["notice_id"]
        self.assertEqual(self._apply({"class": "SEND_MESSAGE",
                                      "renews": nid}, _at(30))["status"],
                         "APPLIED")
        out = self._apply({"class": "SEND_MESSAGE", "withdraws": nid,
                           "reason": "over"}, _at(40))
        self.assertEqual(out["status"], "APPLIED")
        self.assertEqual(self.router.notices_in_effect(_at(41)), [])

    def test_acknowledge_closes_with_the_reason(self):
        m = self.router.send(T0, mail.DRIVER, "PACE", "slow",
                             recipient="ORCHESTRATOR@run_1")["messages"][0]
        out = self._apply({"class": "ACKNOWLEDGE", "message_ids": [m],
                           "reason": "it is the long unit; no action"})
        self.assertEqual(out["closed"], [m])
        self.assertEqual(self._box("ORCHESTRATOR@run_1"), [])
        out = self._apply({"class": "ACKNOWLEDGE", "message_ids": ["mm_x"],
                           "reason": "r"})
        self.assertEqual(out["status"], "REJECTED")

    def test_a_malformed_mail_decision_is_refused_before_it_applies(self):
        from intelligence.orchestrator import OrchestrationDecisionError
        for bad in ({"class": "SEND_MESSAGE", "kind": "NOTE", "body": "x",
                     "scope": "run"},
                    {"class": "SEND_MESSAGE", "kind": "NOTICE", "body": "x"},
                    {"class": "ACKNOWLEDGE", "message_ids": []}):
            with self.subTest(bad=bad):
                with self.assertRaises(OrchestrationDecisionError):
                    validate_orchestration_decision(bad)


class ViewAndDigestTests(unittest.TestCase):

    def _view(self, messages):
        return OrchestratorPlanningView(
            objectives=[{"objective_id": "obj_1", "status": "ACTIVE"}],
            projects=[], taskforce_state={},
            mail={"messages": messages, "notices": [{
                "notice_id": "mn_1", "scope": "run", "target": "run_1",
                "minutes_left": 75, "body": "The catalog is back."}]})

    def _digest(self, view):
        return OrchestratorService(plan=None, policy=None)\
            ._compute_organizational_digest(view)

    def test_a_new_message_asks_once_and_its_delivery_asks_nobody(self):
        m = {"message_id": "mm_1", "status": "QUEUED", "kind": "PACE",
             "sender": "DRIVER", "sender_words": "the driver",
             "body": "Unit inv has run 120 minutes."}
        none = self._digest(self._view([]))
        queued = self._digest(self._view([m]))
        delivered = self._digest(self._view([dict(m, status="DELIVERED")]))
        self.assertNotEqual(none, queued)
        self.assertEqual(queued, delivered)
        plain = OrchestratorPlanningView(
            objectives=[{"objective_id": "obj_1", "status": "ACTIVE"}],
            projects=[], taskforce_state={})
        self.assertEqual(self._digest(plain), none)

    def test_the_view_shows_the_mail_and_the_notices_in_effect(self):
        text = _render_orchestrator_view(self._view([{
            "message_id": "mm_1", "status": "QUEUED", "kind": "PACE",
            "sender": "DRIVER", "sender_words": "the driver",
            "body": "Unit inv has run 120 minutes."}]))
        self.assertIn("## Mail", text)
        self.assertIn("mm_1 from the driver: PACE", text)
        self.assertIn("## Your notices in effect", text)
        self.assertIn("75 minutes left", text)
        self.assertIn("SEND_MESSAGE, ACKNOWLEDGE", text)


if __name__ == "__main__":
    unittest.main()
