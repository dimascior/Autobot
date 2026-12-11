"""D-TF-82: mail between the organization's principals (design 2026-11-30
revision 3, PROP-37, PROP-38, PROP-48; DEC-47, DEC-48, DEC-58; work order
2026-12-01, phase 8).

Fixture: objective obj_1 with run run_1 (units u_inv, u_rev) and
objective obj_2 with run run_2 (unit u_other). Sessions: at_inv (live,
research:investigator on u_inv), at_inv2 (live, the same line), at_rev
(live, verification:reviewer on u_rev), at_done (finished, on u_inv),
at_other (live, run_2).
"""

import os
import shutil
import sqlite3
import tempfile
import unittest

from intelligence import mail
from intelligence.planstore import PlanStore

T0 = "2026-12-01T10:00:00.000Z"


def _at(minutes):
    return "2026-12-01T%02d:%02d:00.000Z" % (10 + minutes // 60,
                                             minutes % 60)


class _Case(unittest.TestCase):
    SESSIONS = (
        # attempt, sequence, objective, run, node, capability, role, status
        ("at_inv", "sq_inv", "obj_1", "run_1", "nd_inv", "research",
         "investigator", "EXECUTING"),
        ("at_inv2", "sq_inv2", "obj_1", "run_1", "nd_inv2", "research",
         "investigator", "DISPATCHED"),
        ("at_rev", "sq_rev", "obj_1", "run_1", "nd_rev", "verification",
         "reviewer", "EXECUTING"),
        ("at_done", "sq_done", "obj_1", "run_1", "nd_inv", "research",
         "investigator", "SETTLED"),
        ("at_other", "sq_other", "obj_2", "run_2", "nd_other", "research",
         "investigator", "EXECUTING"),
    )

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        path = os.path.join(self.dir, "intelligence.db")
        PlanStore(path).close()
        raw = sqlite3.connect(path)
        for run, obj in (("run_1", "obj_1"), ("run_2", "obj_2")):
            raw.execute("INSERT INTO orchestration_runs (orchestration_id,"
                        " objective_id, mode, status, created_utc,"
                        " created_by) VALUES (?, ?, 'ORCHESTRATOR_ELEVATED',"
                        " 'ACTIVE', ?, 'test')", (run, obj, T0))
        nodes = {}
        for n, (att, seq, obj, run, node, cap, role, status) in enumerate(
                self.SESSIONS):
            if node not in nodes:
                nodes[node] = run
                raw.execute("INSERT INTO orchestration_nodes (node_id,"
                            " orchestration_id, node_key, status,"
                            " created_utc) VALUES (?, ?, ?, 'EXECUTING', ?)",
                            (node, run, node[3:], T0))
            raw.execute("INSERT INTO orchestration_authority_bindings"
                        " (binding_id, node_id, sequence_id, status,"
                        " bound_utc) VALUES (?, ?, ?, 'ACTIVE', ?)",
                        ("ob_%d" % n, node, seq, T0))
            raw.execute(
                "INSERT INTO project_assignments (assignment_id,"
                " specialist_id, sequence_id, attempt_ordinal, attempt_id,"
                " objective_id, capability, role, provider, selection_path,"
                " decided_by, selected_reason, standing_at_assignment,"
                " status, selected_utc) VALUES (?, 'sp_1', ?, 1, ?, ?, ?, ?,"
                " 'codex', 'RETAINED_SEAT', 'TASKFORCE', 'r', 'ESTABLISHED',"
                " ?, ?)", ("pa_%d" % n, seq, att, obj, cap, role, status,
                           "2026-12-01T09:%02d:00Z" % n))
        raw.commit()
        raw.close()
        self.plan = PlanStore(path)
        self.addCleanup(self.plan.close)
        self.router = mail.Router(self.plan, forbidden_words=(
            "luna-6-max", "gpt-6-luna", "luna-investigator", "codex"))

    def _box(self, name, statuses=mail.OPEN):
        return self.router.mailbox(name, statuses)


class RoutingTests(_Case):

    def test_a_session_asks_its_engineer_and_reports_to_its_delegator(self):
        out = self.router.send(T0, "SESSION@at_inv", "QUESTION",
                               "Which catalog view holds the digests?",
                               recipient="ENGINEER@obj_1")
        self.assertIsNone(out["refused"])
        out = self.router.send(T0, "SESSION@at_inv", "SCOPE_REPORT",
                               "Two parts done, three left.",
                               recipient="ORCHESTRATOR@run_1")
        self.assertIsNone(out["refused"])
        self.assertEqual(len(self._box("ENGINEER@obj_1")), 1)
        self.assertEqual(self._box("ORCHESTRATOR@run_1")[0]["kind"],
                         "SCOPE_REPORT")

    def test_refusals_are_recorded_with_the_reason_and_told_back(self):
        cases = (
            ("ENGINEER@obj_2", "QUESTION", "of its objective"),
            ("ORCHESTRATOR@run_2", "PROGRESS", "of its run"),
            ("ORCHESTRATOR@run_1", "QUESTION", "to its Engineer"),
            ("SESSION@at_inv2", "NOTE", "OPEN-32"),
            ("USER@dimas", "QUESTION", "not a principal of the run"),
        )
        for recipient, kind, why in cases:
            with self.subTest(recipient=recipient, kind=kind):
                out = self.router.send(T0, "SESSION@at_inv", kind, "hello",
                                       recipient=recipient)
                self.assertIn(why, out["refused"])
        refused = [m for m in self.plan.conn.execute(
            "SELECT * FROM mail_messages WHERE status = 'REFUSED'")]
        self.assertEqual(len(refused), len(cases))
        told = self._box("SESSION@at_inv")
        self.assertEqual(len(told), len(cases))
        self.assertTrue(all(m["sender"] == mail.ROUTER for m in told))

    def test_no_message_names_a_route_or_carries_a_credential(self):
        for body in ("Use luna-6-max for this", "token= abc123",
                     "-----BEGIN RSA PRIVATE KEY-----"):
            with self.subTest(body=body):
                out = self.router.send(T0, "SESSION@at_inv", "QUESTION",
                                       body, recipient="ENGINEER@obj_1")
                self.assertIn("I-37", out["refused"])

    def test_mail_to_a_finished_session_expires(self):
        out = self.router.send(T0, "ENGINEER@obj_1", "ANSWER", "Yes.",
                               recipient="SESSION@at_done")
        self.assertEqual(out["refused"], "the session has finished")
        row = self._box("SESSION@at_done", (mail.EXPIRED,))
        self.assertEqual(len(row), 1)

    def test_the_engineer_and_delegator_stay_in_their_objective(self):
        self.assertIsNone(self.router.send(
            T0, "ENGINEER@obj_1", "QUESTION", "Is the review ready?",
            recipient="ORCHESTRATOR@run_1")["refused"])
        self.assertEqual(self.router.send(
            T0, "ENGINEER@obj_1", "NOTICE", "x",
            recipient="SESSION@at_other")["refused"], "across objectives")
        self.assertIn("its run's sessions", self.router.send(
            T0, "ORCHESTRATOR@run_1", "NOTICE", "x",
            recipient="SESSION@at_other")["refused"])

    def test_the_limits_refuse_past_their_count(self):
        router = mail.Router(self.plan, settings={"session_messages": 2,
                                                  "run_messages": 3})
        results = [router.send(T0, "SESSION@at_inv", "PROGRESS", "p%d" % n,
                               recipient="ORCHESTRATOR@run_1")["refused"]
                   for n in range(3)]
        self.assertEqual(results[:2], [None, None])
        self.assertIn("session's mail limit (2)", results[2])
        router.send(T0, "SESSION@at_inv2", "PROGRESS", "q",
                    recipient="ORCHESTRATOR@run_1")
        self.assertIn("run's mail limit (3)", router.send(
            T0, "SESSION@at_rev", "PROGRESS", "r",
            recipient="ORCHESTRATOR@run_1")["refused"])


class ChainTests(_Case):

    def test_each_mailbox_is_a_gapless_chain_and_a_tamper_breaks_it(self):
        for n in range(3):
            self.router.send(T0, "SESSION@at_inv", "PROGRESS", "step %d" % n,
                             recipient="ORCHESTRATOR@run_1")
        rows = self._box("ORCHESTRATOR@run_1")
        self.assertEqual([r["ordinal"] for r in rows], [1, 2, 3])
        self.assertEqual(rows[1]["previous_message_id"],
                         rows[0]["message_id"])
        self.assertTrue(mail.chain_holds(self.plan, "ORCHESTRATOR@run_1"))
        self.plan.conn.execute("UPDATE mail_messages SET body = 'changed'"
                               " WHERE ordinal = 2")
        self.assertFalse(mail.chain_holds(self.plan, "ORCHESTRATOR@run_1"))

    def test_every_status_is_an_event(self):
        mid = self.router.send(T0, "SESSION@at_inv", "QUESTION", "Why?",
                               recipient="ENGINEER@obj_1")["messages"][0]
        self.router.delivered(_at(1), [mid])
        self.router.close(_at(2), mid, mail.ANSWERED, "answered er_1")
        events = [r["status"] for r in self.plan.conn.execute(
            "SELECT status FROM mail_events WHERE message_id = ? ORDER BY"
            " event_id", (mid,))]
        self.assertEqual(events, ["CREATED", "ADMITTED", "DELIVERED",
                                  "RESPONDED"])
        self.assertTrue(mail.lifecycle_holds(self.plan, mid))
        with self.assertRaises(mail.MailError):
            self.router.close(_at(3), mid, mail.ACKNOWLEDGED, "again")


class NoticeTests(_Case):

    def test_a_line_notice_reaches_live_sessions_seated_or_outside(self):
        out = self.router.send(T0, "ENGINEER@obj_1", "NOTICE",
                               "The catalog is back.", scope="line",
                               target="run_1:research:investigator")
        self.assertIsNone(out["refused"])
        self.assertEqual(len(out["messages"]), 2)
        for att in ("at_inv", "at_inv2"):
            self.assertEqual(len(self._box("SESSION@%s" % att)), 1)
        self.assertEqual(self._box("SESSION@at_rev"), [])

    def test_a_session_launched_while_a_notice_is_in_effect_gets_it(self):
        out = self.router.send(T0, "ENGINEER@obj_1", "NOTICE",
                               "The fix is in effect.", scope="run",
                               target="run_1")
        self.assertEqual(len(out["messages"]), 3)
        self.plan.conn.execute("UPDATE project_assignments SET status ="
                               " 'DISPATCHED' WHERE attempt_id = 'at_done'")
        ids = self.router.deliver_at_launch(_at(30), "at_done")
        self.assertEqual(len(ids), 1)
        self.assertEqual(self.router.deliver_at_launch(_at(31), "at_done"),
                         [])

    def test_a_notice_lasts_two_hours_unless_renewed_or_withdrawn(self):
        nid = self.router.send(T0, "ORCHESTRATOR@run_1", "NOTICE",
                               "Terminal 3 is back.", scope="run",
                               target="run_1")["notice_id"]
        effect = self.router.notices_in_effect(_at(60), sender=
                                               "ORCHESTRATOR@run_1")
        self.assertEqual([n["minutes_left"] for n in effect], [60])
        self.router.renew(_at(90), "ORCHESTRATOR@run_1", nid)
        self.assertEqual(self.router.sweep(_at(150)), [])
        self.assertEqual(self.router.sweep(_at(211)), [nid])
        copies = self.plan.conn.execute(
            "SELECT DISTINCT status FROM mail_messages WHERE notice_id = ?",
            (nid,)).fetchall()
        self.assertEqual([c[0] for c in copies], [mail.EXPIRED])
        nid2 = self.router.send(T0, "ORCHESTRATOR@run_1", "NOTICE",
                                "Outage.", scope="run",
                                target="run_1")["notice_id"]
        self.router.withdraw(_at(5), "ORCHESTRATOR@run_1", nid2, "over")
        self.assertEqual(self.router.notices_in_effect(_at(6)), [])
        with self.assertRaises(mail.MailError):
            self.router.withdraw(_at(7), "ENGINEER@obj_1", nid2, "x")

    def test_the_end_state_closes_the_runs_open_mail(self):
        question = self.router.send(T0, "SESSION@at_inv", "QUESTION",
                                    "Open?", recipient="ENGINEER@obj_1"
                                    )["messages"][0]
        self.router.send(T0, "ENGINEER@obj_1", "NOTICE", "In effect.",
                         scope="run", target="run_1")
        self.assertTrue(self.router.open_mail("run_1"))
        closed = self.router.close_run(_at(10), "run_1")
        self.assertTrue(closed)
        self.assertEqual(self.router.open_mail("run_1"), [])
        self.assertEqual(self.router.notices_in_effect(_at(11)), [])
        # The Engineer's mailbox belongs to the objective: it outlives the
        # run and closes when the objective completes, its question
        # outstanding.
        self.assertEqual([m["message_id"] for m in self._box(
            "ENGINEER@obj_1")], [question])
        self.assertEqual(self.router.close_objective(_at(20), "obj_1"),
                         [question])
        report = self.router.closing_report(objective_id="obj_1")
        self.assertEqual([m["message_id"] for m in report["outstanding"]],
                         [question])


class SettingsTests(_Case):

    def test_the_settings_are_fixed_with_the_objective(self):
        first, changed = mail.fix_settings(self.plan, "obj_1",
                                           {"notice_hours": 3}, T0)
        self.assertEqual((first["notice_hours"], changed), (3, []))
        later, changed = mail.fix_settings(self.plan, "obj_1",
                                           {"notice_hours": 1,
                                            "run_messages": 50}, _at(30))
        self.assertEqual(later["notice_hours"], 3)
        self.assertEqual(changed, ["notice_hours", "run_messages"])
        self.assertEqual(mail.settings_of(self.plan, "obj_1"), first)


if __name__ == "__main__":
    unittest.main()
