"""Current, review-aware seat support, its reconciliation into stewardship,
and what each assignment is now (work order 6; D-TF-117 to D-TF-119).

A demonstration's own record is never rewritten; what a later review
decided about exactly that result changes how much it supports a seat now.
A seat that loses support it was established on is reconciled once: the
roster's rule moves it back to RETAINED when it falls below the threshold, a
StewardshipTrigger asks the planner whether to keep or release the
specialist, and the decision is validated and applied by the roster.

One sentence per test, over the roster test world of
test_taskforce_workforce (threshold 2). Which review judged a result is
stubbed where a test needs one (test_engineering_review drives the real
reading).
"""

import json
import sqlite3
import unittest
from unittest import mock

from intelligence import seat_support as support
from intelligence import query, stewardship
from intelligence.stewardship import (
    DEMONSTRATION_INVALIDATED,
    StewardshipPolicy,
    StewardshipService,
    planner_input,
    view_of,
)

from test_taskforce_workforce import T0, T1, T2, RosterTestCase

T3 = "2026-11-21T00:00:00.000Z"
T4 = "2026-11-22T00:00:00.000Z"


class _Seated(RosterTestCase):
    """alpha holds an ESTABLISHED research/investigator seat on two
    demonstrations; which review judged each is stubbed."""

    def setUp(self):
        RosterTestCase.setUp(self)
        self.judgments = {}
        self.superseded = set()
        patches = [
            mock.patch("intelligence.closure.design_judgment",
                       side_effect=lambda plan, ro, sid:
                       self.judgments.get(sid)),
            mock.patch("intelligence.closure.record_judgment",
                       return_value=None)]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        original = self.plan.authority_binding_for_sequence

        def binding(sequence_id):
            if sequence_id in self.superseded:
                return {"status": "SUPERSEDED"}
            return original(sequence_id)
        self.plan.authority_binding_for_sequence = binding
        first = self._select("alpha")
        self.first = self._conclude(first)
        self.assertEqual(self._retain(first, [self.first])["status"],
                         "APPLIED")
        second = self._request()
        self.second = self._conclude(second, now=T2)
        self.seat = self._seat(first)
        self.assertEqual(self.seat["status"], "ESTABLISHED")
        self.ro = None

    def _rejected(self, demonstration_id):
        sequence = self.roster.demonstration(demonstration_id)["sequence_id"]
        self.judgments[sequence] = {"judgment": "REJECT",
                                    "review_sequence_id": "sq_review"}

    def _accepted(self, demonstration_id):
        sequence = self.roster.demonstration(demonstration_id)["sequence_id"]
        self.judgments[sequence] = {"judgment": "ACCEPT",
                                    "review_sequence_id": "sq_review"}

    def _support(self):
        return support.seat_support(self.plan, self.ro, self.roster,
                                    self.roster.seat_for(
                                        self.alpha, "research",
                                        "investigator"))

    def _reconcile(self, now=T3):
        return support.reconcile_seat_support(self.plan, self.ro,
                                              self.roster, now)

    def _entry(self, demonstration_id):
        return [e for e in self._support()["demonstrations"]
                if e["demonstration_id"] == demonstration_id][0]


class DemonstrationSupportTests(_Seated):
    """D-TF-117: how one demonstration supports a seat now."""

    def test_an_unreviewed_result_supports_its_seat(self):
        self.assertEqual((self._entry(self.first)["support"],
                          self._entry(self.first)["counts"]),
                         (support.UNREVIEWED, True))

    def test_an_accepted_result_is_supported(self):
        self._accepted(self.first)
        self.assertEqual(self._entry(self.first)["support"],
                         support.SUPPORTED)

    def test_a_result_its_review_rejected_supports_nothing(self):
        self._rejected(self.first)
        entry = self._entry(self.first)
        self.assertEqual((entry["support"], entry["counts"],
                          entry["review"]["judgment"]),
                         (support.REJECTED_BY_REVIEW, False, "REJECT"))

    def test_a_held_result_supports_nothing(self):
        self.roster.hold_reader = lambda demo: (
            "every command was refused" if demo["demonstration_id"]
            == self.first else None)
        entry = self._entry(self.first)
        self.assertEqual((entry["support"], entry["counts"], entry["held"]),
                         (support.HELD, False, "every command was refused"))

    def test_work_the_plan_replaced_without_a_rejection_still_counts(self):
        self.superseded.add(
            self.roster.demonstration(self.first)["sequence_id"])
        entry = self._entry(self.first)
        self.assertEqual((entry["support"], entry["counts"]),
                         (support.SUPERSEDED, True))

    def test_the_demonstrations_own_record_is_never_rewritten(self):
        before = [dict(r) for r in self.plan.conn.execute(
            "SELECT * FROM capability_demonstrations ORDER BY rowid")]
        self._rejected(self.first)
        self._reconcile()
        after = [dict(r) for r in self.plan.conn.execute(
            "SELECT * FROM capability_demonstrations ORDER BY rowid")]
        self.assertEqual(before, after)


class SeatSupportTests(_Seated):
    """D-TF-117: what a seat stands on now, and since when."""

    def test_the_support_names_its_establishment(self):
        found = self._support()
        self.assertEqual((found["count"], found["status"],
                          found["established"]["decided_by"],
                          sorted(found["acknowledged"])),
                         (2, "ESTABLISHED", "taskforce",
                          sorted([self.first, self.second])))
        self.assertEqual((found["lost"], found["below_threshold"]),
                         ([], False))

    def test_a_rejected_result_is_support_lost(self):
        self._rejected(self.second)
        found = self._support()
        self.assertEqual((found["counted"], found["lost"],
                          found["below_threshold"]),
                         ([self.first], [self.second], True))

    def test_the_same_facts_give_the_same_support(self):
        self._rejected(self.second)
        self.assertEqual(self._support(), self._support())


class ReconciliationTests(_Seated):
    """D-TF-118: each support change is recorded once, as the roster's rule,
    a stewardship trigger and an acknowledgment."""

    def test_a_seat_below_the_threshold_stands_retained_again(self):
        self._rejected(self.second)
        (change,) = self._reconcile()
        seat = self.roster.seat_for(self.alpha, "research", "investigator")
        self.assertEqual((change["status_before"], change["status_after"],
                          seat["status"]),
                         ("ESTABLISHED", "RETAINED", "RETAINED"))
        history = [dict(r) for r in self.plan.conn.execute(
            "SELECT * FROM seat_history WHERE seat_id = ? ORDER BY"
            " history_id", (seat["seat_id"],))]
        self.assertEqual([(h["from_status"], h["to_status"], h["cause"])
                          for h in history[-1:]],
                         [("ESTABLISHED", "RETAINED",
                           "support_below_threshold")])
        self.assertEqual((change["lost"], change["counted"]),
                         ([self.second], [self.first]))

    def test_the_trigger_asks_the_planner_about_the_seat(self):
        self._rejected(self.second)
        (change,) = self._reconcile()
        trigger = StewardshipService(self.plan, self.ro, self.roster,
                                     StewardshipPolicy()).trigger(
                                         change["trigger_id"])
        self.assertEqual((trigger["trigger_kind"], trigger["status"],
                          trigger["origin"]),
                         (DEMONSTRATION_INVALIDATED, "PENDING",
                          support.SUPPORT_ORIGIN))
        (candidate,) = view_of(planner_input(trigger, "test"))["candidates"]
        self.assertEqual((candidate["support_review"],
                          candidate["lost_support"],
                          candidate["current_support"],
                          candidate["seat"]["status"]),
                         (True, [self.second], [self.first], "RETAINED"))

    def test_reconciling_again_changes_nothing(self):
        self._rejected(self.second)
        (change,) = self._reconcile()
        self.assertEqual(self._reconcile(T4), [])
        self.assertEqual([t["trigger_id"] for t in StewardshipService(
            self.plan, self.ro, self.roster, StewardshipPolicy()).triggers()
            if t["origin"] == support.SUPPORT_ORIGIN],
            [change["trigger_id"]])

    def test_a_restart_reconciles_to_the_same_state(self):
        self._rejected(self.second)
        self._reconcile()
        from intelligence.workforce import TaskforceRoster
        restarted = TaskforceRoster(self.plan, self.pool,
                                    established_threshold=2)
        self.assertEqual(support.reconcile_seat_support(
            self.plan, self.ro, restarted, T4), [])

    def test_the_same_change_mints_the_same_trigger_identity(self):
        self._rejected(self.second)
        pair = (self.alpha, "research", "investigator")
        rows = {r["demonstration_id"]: dict(r) for r in self.plan.conn.execute(
            "SELECT * FROM capability_demonstrations")}
        before = stewardship.demonstration_set_digest(
            [pair], [dict(rows[d], counts=True) for d in (self.first,
                                                          self.second)],
            with_standing=True)
        (change,) = self._reconcile()
        trigger = StewardshipService(self.plan, self.ro, self.roster,
                                     StewardshipPolicy()).trigger(
                                         change["trigger_id"])
        self.assertEqual(trigger["before_demonstration_digest"], before)
        self.assertEqual(change["trigger_id"], stewardship.trigger_identity(
            DEMONSTRATION_INVALIDATED, before,
            trigger["after_demonstration_digest"], [pair]))

    def test_gaining_support_is_no_loss(self):
        third = self._request()
        self._conclude(third, now=T3)
        self.assertEqual(self._reconcile(), [])

    def test_a_later_loss_is_a_new_change(self):
        third = self._request()
        self.third = self._conclude(third, now=T3)
        self._rejected(self.second)
        (first_change,) = self._reconcile()
        self.assertEqual(first_change["demoted"], False)
        self._rejected(self.third)
        (second_change,) = self._reconcile(T4)
        self.assertNotEqual(first_change["trigger_id"],
                            second_change["trigger_id"])
        self.assertEqual((second_change["lost"], second_change["demoted"]),
                         ([self.third], True))


class _Decides(StewardshipPolicy):

    def __init__(self, decisions):
        self.decisions = decisions

    def evaluate(self, planner_input_payload):
        return list(self.decisions), None


class PlannerDecisionTests(_Seated):
    """D-TF-118: the planner's decision on a seat whose support changed is
    validated against the frozen input and applied by the roster."""

    def _service(self, decisions):
        def apply_decision(proposal, now):
            if proposal["class"] == "RETAIN_SPECIALIST":
                result = self.roster.retain(
                    proposal["specialist_id"], proposal["capability"],
                    proposal["role"], proposal["demonstrations"],
                    proposal["rationale"], now,
                    reaffirm=bool(proposal.get("reaffirm")))
            else:
                result = self.roster.release(
                    proposal["specialist_id"], proposal["capability"],
                    proposal["role"], proposal["reason"],
                    proposal["rationale"], now)
            return dict(result, proposal_id="prop:" + proposal["class"])
        return StewardshipService(self.plan, self.ro, self.roster,
                                  _Decides(decisions),
                                  apply_decision=apply_decision)

    def _decide(self, decisions):
        self._rejected(self.second)
        (change,) = self._reconcile()
        service = self._service(decisions)
        reasoning = service.evaluate(change["trigger_id"], T4)
        return service, service.apply(reasoning["reasoning_id"], T4), change

    def test_keeping_the_seat_is_recorded_on_what_counts_now(self):
        service, (result,), change = self._decide([{
            "class": "RETAIN_SPECIALIST", "specialist_id": self.alpha,
            "capability": "research", "role": "investigator",
            "demonstrations": [self.first], "rationale": "still needed"}])
        self.assertEqual((result["status"], result.get("reaffirmed")),
                         ("APPLIED", True))
        seat = self.roster.seat_for(self.alpha, "research", "investigator")
        self.assertEqual(seat["status"], "RETAINED")
        decision = [d for d in self.roster.decisions(
            specialist_id=self.alpha) if d["kind"] == "RETAIN"][-1]
        self.assertEqual(json.loads(decision["demonstration_ids"]),
                         [self.first])
        self.assertEqual(service.trigger(change["trigger_id"])["status"],
                         "CONSUMED")

    def test_keeping_it_on_a_rejected_result_is_refused(self):
        _service, (result,), _change = self._decide([{
            "class": "RETAIN_SPECIALIST", "specialist_id": self.alpha,
            "capability": "research", "role": "investigator",
            "demonstrations": [self.second], "rationale": "still needed"}])
        self.assertEqual(result["status"], "REFUSED")
        self.assertIn("do not count toward a seat", result["reason"])

    def test_releasing_the_seat_releases_it(self):
        _service, (result,), _change = self._decide([{
            "class": "RELEASE_SPECIALIST", "specialist_id": self.alpha,
            "capability": "research", "role": "investigator",
            "reason": "poor_performance",
            "rationale": "its reviewed work was rejected"}])
        self.assertEqual(result["status"], "APPLIED")
        self.assertEqual(self.roster.seat_for(
            self.alpha, "research", "investigator")["status"], "RELEASED")

    def test_establishment_is_never_the_planners(self):
        _service, (result,), _change = self._decide([{
            "class": "ESTABLISH", "specialist_id": self.alpha,
            "capability": "research", "role": "investigator",
            "rationale": "x"}])
        self.assertEqual(result["status"], "REFUSED")


class OccupancyTests(RosterTestCase):
    """D-TF-119 (correction C25): each assignment is placed by what it is
    now, and only current occupancy makes a specialist busy."""

    def setUp(self):
        RosterTestCase.setUp(self)
        self.ro = sqlite3.connect(":memory:")
        self.ro.row_factory = sqlite3.Row
        self.ro.execute("CREATE TABLE sequences (sequence_id TEXT, state"
                        " TEXT)")
        self.bindings = {}
        self.plan.authority_binding_for_sequence = \
            lambda sid: self.bindings.get(sid)

    def tearDown(self):
        self.ro.close()
        RosterTestCase.tearDown(self)

    def _assignment(self, status, state=None, binding=None):
        # A busy specialist is selected for nothing else: the one that runs
        # is beta, the rest alpha's.
        row = self._select("beta" if status == "EXECUTING" else "alpha")
        with self.plan.transaction() as cur:
            self.roster.set_assignment_status(cur, row["assignment_id"],
                                              status, T1)
        if state:
            self.ro.execute("INSERT INTO sequences VALUES (?, ?)",
                            (row["sequence_id"], state))
        if binding:
            self.bindings[row["sequence_id"]] = {"status": binding}
        return row["assignment_id"]

    def _placed(self):
        found = query.assignment_occupancy(self.plan, self.ro)
        return {key: [e["assignment_id"] for e in found[key]]
                for key in ("current_occupancy", "waiting_authority",
                            "stranded_historical", "settled_history")}

    def test_every_assignment_is_in_exactly_one_place(self):
        running = self._assignment("EXECUTING")
        waiting = self._assignment("COLLECTED", "VERIFIED")
        stranded = self._assignment("COLLECTED", "EXECUTING", "FAILED")
        replaced = self._assignment("COLLECTED", "VERIFIED", "SUPERSEDED")
        done = self._assignment("SETTLED", "COMPLETED")
        collected_done = self._assignment("COLLECTED", "COMPLETED")
        self.assertEqual(self._placed(), {
            "current_occupancy": [running],
            "waiting_authority": [waiting],
            "stranded_historical": [stranded, replaced],
            "settled_history": [done, collected_done]})

    def test_a_collected_assignment_occupies_nobody(self):
        self._assignment("COLLECTED", "VERIFIED")
        self.assertEqual(self.roster.specialist_busy_count(self.alpha), 0)
        view = self.roster.view()
        self.assertEqual(view["active_assignments"], [])
        self.assertEqual(len(view["collected_assignments"]), 1)

    def test_a_running_assignment_occupies_its_specialist(self):
        self._assignment("EXECUTING")
        self.assertEqual(self.roster.specialist_busy_count(self.beta), 1)
        self.assertEqual(len(self.roster.view()["active_assignments"]), 1)


if __name__ == "__main__":
    unittest.main()
