"""An engineering objective's semantic completion follows its independent
reviews (work order 5, D-TF-94).

The realization proof's design objective (obj-eng-20261202180811) closed
after three REJECT reviews, by the Engineer's PROJECT_COMPLETE, and its run
recorded FULFILLED: PROJECT_COMPLETE, review ACCEPT and FULFILLED were one
fact. They are three. The Engineer still decides when its project closes;
the fulfillment record says whether the reviewed design was accepted.

One sentence per test. The work rows are ``query.tasks`` rows, as the
runtime reads them; the plan is a real PlanStore holding the proposals
(their Engineer cycles), the findings (the cycle that consumed each) and
the budget's refusals the rule reads.
"""

import json
import os
import sqlite3
import tempfile
import unittest
from unittest import mock

import support  # noqa: F401  (puts src on the path, as every suite here)
from intelligence import PlanStore
from intelligence import closure
from intelligence import query

OBJ = "obj-eng-design"
T0 = "2026-12-03T08:00:00.000Z"
RUN = {"orchestration_id": "run_design", "objective_id": OBJ,
       "created_utc": T0, "mode": "ENGINEER_ELEVATED"}
# The policy's name, written out so the module is collected on code that
# does not define it (closure.ENGINEERING_REVIEW_POLICY).
POLICY = "engineering-review/v1"


def _design(n, provenance=None):
    return {"class": "CREATE_TASK", "proposal_id": "prop:d%d" % n,
            "sequence_id": "sq_d%d" % n, "record_hash": "sha256:d%d" % n,
            "state": "COMPLETED", "provenance": provenance or {},
            "attempts": [{"attempt_id": "at_d%d" % n, "state": "VERIFIED"}]}


def _review(n, target, judgment="REJECT", verdict="EXAMINED"):
    return {"class": "REQUEST_REVIEW", "proposal_id": "prop:r%d" % n,
            "sequence_id": "sq_r%d" % n, "record_hash": "sha256:r%d" % n,
            "reviews_record": target, "review_verdict": verdict,
            "review_judgment": judgment, "state": "COMPLETED",
            "provenance": {},
            "attempts": [{"attempt_id": "at_r%d" % n, "state": "VERIFIED"}]}


class _Case(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.plan = PlanStore(self.path)
        self.plan.add_objective(OBJ, "Design the closing rule.", "operator",
                                T0, realization="ENGINEER_ELEVATED")

    def tearDown(self):
        self.plan.close()
        os.unlink(self.path)

    def _cycle(self, cycle_id):
        self.plan.conn.execute(
            "INSERT OR IGNORE INTO cycles (cycle_id, started_utc,"
            " snapshot_entries, status) VALUES (?, ?, 0, 'CLOSED')",
            (cycle_id, T0))

    def _proposal(self, proposal_id, cycle_id, cls="CREATE_TASK",
                  status="ADMITTED", note=None, created=T0):
        self._cycle(cycle_id)
        self.plan.conn.execute(
            "INSERT INTO proposals (proposal_id, cycle_id, class,"
            " objective_id, status, rationale, body, snapshot_entries,"
            " created_utc, note) VALUES (?, ?, ?, ?, ?, 'r', '{}', 0, ?, ?)",
            (proposal_id, cycle_id, cls, OBJ, status, created, note))

    def _finding(self, finding_id, sequence_id, consumed_in_cycle):
        self.plan.conn.execute(
            "INSERT INTO findings (finding_id, attempt_id, sequence_id, role,"
            " finding_class, affected_component, evidence_refs, significance,"
            " confidence, relation_to_requirement, admitted_utc,"
            " consumed_in_cycle) VALUES (?, 'at_x', ?, 'reviewer',"
            " 'design_gap', 'closing rule', '[]', 'MATERIAL', 'HIGH',"
            " 'WITHIN_REQUIREMENT', ?, ?)",
            (finding_id, sequence_id, T0, consumed_in_cycle))

    def _designs(self, *cycles):
        """Design n (1-based) proposed in Engineer cycle ``cycles[n-1]``."""
        for n, cycle in enumerate(cycles, 1):
            self._proposal("prop:d%d" % n, cycle)

    def _completed(self, work):
        """The fulfillment record engineer_run_outcome writes for RUN when
        the objective's admitted work is ``work``."""
        with mock.patch("intelligence.query.tasks", return_value=work):
            return closure.engineer_run_outcome(self.plan, object(),
                                                dict(RUN))

    def _revised_once(self, final="ACCEPT"):
        """Design 1, rejected; its review's finding consumed in cycle 2,
        which proposed design 2; design 2 reviewed with ``final``."""
        self._designs(1, 2)
        self._finding("fnd_r1", "sq_r1", 2)
        return [_design(1), _review(1, "sha256:d1"), _design(2),
                _review(2, "sha256:d2", judgment=final)]


class SemanticCompletionTests(_Case):
    """The fulfillment record of a completed ENGINEER_ELEVATED run."""

    def test_a_design_completed_over_a_reject_is_rejected_work(self):
        self._designs(1)
        outcome = self._completed([_design(1), _review(1, "sha256:d1")])
        self.assertEqual(outcome["lifecycle"], "COMPLETED")
        self.assertEqual(outcome["fulfillment"],
                         "COMPLETED_WITH_REJECTED_WORK")
        self.assertEqual(outcome["basis"]["rejected"], ["sq_d1"])

    def test_a_revision_answering_its_review_then_accepted_is_fulfilled(self):
        outcome = self._completed(self._revised_once("ACCEPT"))
        self.assertEqual(outcome["fulfillment"], "FULFILLED")
        designs = outcome["basis"]["engineering_review"]["designs"]
        self.assertEqual([(d["sequence_id"], d["current"], d["state"],
                           d["superseded_by"]) for d in designs],
                         [("sq_d1", False, "REJECTED", "sq_d2"),
                          ("sq_d2", True, "ACCEPTED", None)])

    def test_a_revision_naming_the_findings_in_its_provenance_answers(self):
        # Design 2 was proposed in a cycle that consumed nothing of review
        # 1; its provenance names review 1's finding.
        self._designs(1, 7)
        self._finding("fnd_r1", "sq_r1", None)
        outcome = self._completed([
            _design(1), _review(1, "sha256:d1"),
            _design(2, provenance={"findings": ["fnd_r1"]}),
            _review(2, "sha256:d2", judgment="ACCEPT_WITH_NOTES")])
        self.assertEqual(outcome["fulfillment"], "FULFILLED")

    def test_a_revision_rejected_again_is_rejected_work(self):
        outcome = self._completed(self._revised_once("REJECT"))
        self.assertEqual(outcome["fulfillment"],
                         "COMPLETED_WITH_REJECTED_WORK")
        self.assertEqual(outcome["basis"]["rejected"], ["sq_d2"])

    def test_three_rejects_closed_at_the_budget_boundary_stay_truthful(self):
        self._designs(1, 2, 3)
        self._finding("fnd_r1", "sq_r1", 2)
        self._finding("fnd_r2", "sq_r2", 3)
        work = [_design(1), _review(1, "sha256:d1"), _design(2),
                _review(2, "sha256:d2"), _design(3), _review(3, "sha256:d3")]
        self.assertEqual(self._completed(work)["fulfillment"],
                         "COMPLETED_WITH_REJECTED_WORK")
        # The fourth revision the contracts budget refused.
        self._proposal("prop:d4", 4, status="REJECTED",
                       note="budget: contracts 6 of 6 used",
                       created="2026-12-03T09:00:00.000Z")
        outcome = self._completed(work)
        self.assertEqual(outcome["fulfillment"], "LIMIT_EXHAUSTED")
        self.assertEqual(outcome["basis"]["rejected"], ["sq_d3"])
        self.assertEqual([r["proposal_id"] for r in
                          outcome["basis"]["refused_for_budget"]],
                         ["prop:d4"])

    def test_the_newest_review_of_a_design_governs(self):
        self._designs(1)
        accepted_then_rejected = [_design(1),
                                  _review(1, "sha256:d1", judgment="ACCEPT"),
                                  _review(2, "sha256:d1", judgment="REJECT")]
        self.assertEqual(self._completed(accepted_then_rejected)["fulfillment"],
                         "COMPLETED_WITH_REJECTED_WORK")
        rejected_then_accepted = [_design(1),
                                  _review(1, "sha256:d1", judgment="REJECT"),
                                  _review(2, "sha256:d1", judgment="ACCEPT")]
        self.assertEqual(self._completed(rejected_then_accepted)["fulfillment"],
                         "FULFILLED")

    def test_a_review_of_a_superseded_design_does_not_count(self):
        work = self._revised_once("ACCEPT") + [
            _review(3, "sha256:d1", judgment="REJECT")]
        outcome = self._completed(work)
        self.assertEqual(outcome["fulfillment"], "FULFILLED")

    def test_a_review_of_work_outside_the_objective_is_not_acceptance(self):
        self._designs(1)
        outcome = self._completed([
            _design(1), _review(1, "sha256:d1"),
            _review(2, "sha256:elsewhere", judgment="ACCEPT")])
        self.assertEqual(outcome["fulfillment"],
                         "COMPLETED_WITH_REJECTED_WORK")
        (excluded,) = outcome["basis"]["engineering_review"][
            "excluded_reviews"]
        self.assertEqual(excluded["sequence_id"], "sq_r2")
        self.assertIn("no design record of this objective",
                      excluded["reason"])

    def test_a_review_that_did_not_examine_the_work_is_not_acceptance(self):
        self._designs(1)
        outcome = self._completed([
            _design(1), _review(1, "sha256:d1", judgment="ACCEPT",
                                verdict="NOT_EXAMINED")])
        self.assertEqual(outcome["fulfillment"],
                         "COMPLETED_WITH_UNREVIEWED_WORK")
        self.assertEqual(outcome["basis"]["unreviewed"], ["sq_d1"])

    def test_the_record_names_the_policy_and_the_governing_review(self):
        outcome = self._completed(self._revised_once("ACCEPT"))
        basis = outcome["basis"]
        self.assertEqual(basis["completion_policy"], POLICY)
        review = basis["engineering_review"]
        self.assertEqual((review["objective_id"], review["required"],
                          review["satisfied"]), (OBJ, True, True))
        governing = review["designs"][1]["review"]
        self.assertEqual(governing, {
            "sequence_id": "sq_r2", "proposal_id": "prop:r2",
            "attempt_id": "at_r2", "verdict": "EXAMINED",
            "judgment": "ACCEPT", "reviews_record": "sha256:d2"})

    def test_the_realization_proofs_shape_is_not_fulfilled(self):
        """Three reviews judged REJECT, each answered by a revision, and the
        Engineer completed the project with no budget refusal recorded:
        the production BEFORE (obj-eng-20261202180811, recorded FULFILLED
        by the code before this rule)."""
        self._designs(48, 57, 64)
        self._finding("fnd_a", "sq_r1", 57)
        self._finding("fnd_b", "sq_r2", 64)
        outcome = self._completed([
            _design(1), _review(1, "sha256:d1"), _design(2),
            _review(2, "sha256:d2"), _design(3), _review(3, "sha256:d3")])
        self.assertNotEqual(outcome["fulfillment"], "FULFILLED")


class SupersededDesignTests(_Case):
    """A design a later design replaced holds nothing open (D-TF-98). The
    Engineer review proof (obj-eng-20261203081704, 2026-12-03): the first
    draft's review said NOT_EXAMINED and reported eight findings; the second
    draft's proposal named every one of them. The closure check still wanted
    an examined review of the first draft, the contract budget was spent,
    and the Engineer could only wait (WAIT_FOR_AUTHORITY, 11:35:42Z)."""

    def _answered_unexamined(self, final="ACCEPT"):
        self._designs(1, 2)
        self._finding("fnd_r1", "sq_r1", 2)
        return [_design(1), _review(1, "sha256:d1", verdict="NOT_EXAMINED"),
                _design(2, provenance={"findings": ["fnd_r1"]}),
                _review(2, "sha256:d2", judgment=final)]

    def _annotated(self, work):
        """``work`` as query.tasks returns it."""
        rows = [dict(row) for row in work]
        with mock.patch("intelligence.query.contract_proposals",
                        return_value=[{"status": "ADMITTED"}] * len(rows)), \
                mock.patch("intelligence.query.task", side_effect=rows):
            return query.tasks(self.plan, object(), OBJ)

    def test_naming_an_unexamined_reviews_findings_replaces_the_design(self):
        outcome = self._completed(self._answered_unexamined("ACCEPT"))
        self.assertEqual(outcome["fulfillment"], "FULFILLED")
        self.assertEqual(
            [(d["sequence_id"], d["current"], d["state"], d["superseded_by"])
             for d in outcome["basis"]["engineering_review"]["designs"]],
            [("sq_d1", False, "UNREVIEWED", "sq_d2"),
             ("sq_d2", True, "ACCEPTED", None)])

    def test_the_proofs_three_drafts_close_as_rejected_work(self):
        """The production shape: two drafts replaced, the third reviewed
        NOT_EXAMINED twice and then REJECT."""
        self._designs(76, 82, 88)
        self._finding("fnd_r1", "sq_r1", 82)
        self._finding("fnd_r2", "sq_r2", 88)
        self._finding("fnd_gate", "sq_r3", 94)
        work = [_design(1), _review(1, "sha256:d1", verdict="NOT_EXAMINED"),
                _design(2, provenance={"findings": ["fnd_r1"]}),
                _review(2, "sha256:d2"),
                _design(3, provenance={"findings": ["fnd_r2"]}),
                _review(3, "sha256:d3", judgment=None,
                        verdict="NOT_EXAMINED"),
                _review(4, "sha256:d3", judgment=None,
                        verdict="NOT_EXAMINED"),
                _review(5, "sha256:d3")]
        rows = self._annotated(work)
        self.assertTrue(query.completion_obligations_from_work(rows)[
            "eligible"])
        outcome = self._completed(work)
        self.assertEqual(outcome["fulfillment"],
                         "COMPLETED_WITH_REJECTED_WORK")
        self.assertEqual(outcome["basis"]["rejected"], ["sq_d3"])
        self.assertEqual(outcome["basis"]["unreviewed"], [])

    def test_the_closure_check_wants_no_review_of_a_replaced_design(self):
        rows = self._annotated(self._answered_unexamined())
        self.assertEqual([row["superseded_by"] for row in rows],
                         ["sq_d2", None, None, None])
        self.assertEqual(query.unexamined_reviews(rows), [])
        self.assertTrue(query.completion_obligations_from_work(rows)[
            "eligible"])

    def test_the_engineer_is_told_which_designs_are_replaced(self):
        from intelligence.policy import INSTRUCTIONS
        text = " ".join(INSTRUCTIONS.split())
        self.assertIn('shows "superseded_by" when a later design answers a'
                      " review of it", text)

    def test_the_cycle_alone_does_not_answer_an_unexamined_review(self):
        # Design 2 was made in the cycle that consumed review 1's finding,
        # and its provenance names nothing of it: what stopped review 1 is
        # not answered by a design.
        self._designs(1, 2)
        self._finding("fnd_r1", "sq_r1", 2)
        work = [_design(1), _review(1, "sha256:d1", verdict="NOT_EXAMINED"),
                _design(2)]
        outcome = self._completed(work)
        self.assertEqual(outcome["fulfillment"],
                         "COMPLETED_WITH_UNREVIEWED_WORK")
        self.assertEqual(outcome["basis"]["unreviewed"], ["sq_d1"])

    def test_a_design_nothing_replaced_still_needs_an_examined_review(self):
        self._designs(1)
        rows = [_design(1), _review(1, "sha256:d1", verdict="NOT_EXAMINED")]
        (unexamined,) = query.unexamined_reviews(rows)
        self.assertEqual(unexamined, {"reviews_record": "sha256:d1",
                                      "reviews": ["sq_r1"]})


class LifecycleGuardTests(_Case):
    """What the rule leaves as it was: these hold before and after it."""

    def test_work_with_no_review_keeps_the_lifecycle_rule(self):
        self._designs(1)
        outcome = self._completed([_design(1)])
        self.assertEqual(outcome["fulfillment"], "FULFILLED")
        self.assertNotIn("completion_policy", outcome["basis"])

    def test_given_up_work_is_still_the_runs_retired_work(self):
        self._designs(1)
        gone = dict(_design(1), state="ABANDONED")
        outcome = self._completed([gone])
        self.assertEqual(outcome["fulfillment"],
                         "COMPLETED_WITH_RETIRED_UNITS")

    def test_an_accepted_design_is_still_fulfilled(self):
        self._designs(1)
        outcome = self._completed([_design(1),
                                 _review(1, "sha256:d1", judgment="ACCEPT")])
        self.assertEqual(outcome["fulfillment"], "FULFILLED")


class DemonstrationTests(_Case):
    """D-TF-106: a demonstration of an engineering result its review rejected
    counts toward no seat, as DEC-25 has it on the Delegator's path."""

    def setUp(self):
        _Case.setUp(self)
        self.plan.conn.execute("PRAGMA foreign_keys = OFF")
        self.ro = sqlite3.connect(":memory:")
        self.ro.row_factory = sqlite3.Row
        self.ro.execute("CREATE TABLE sequences (sequence_id TEXT, state"
                        " TEXT, record_hash TEXT)")
        self.ro.execute("INSERT INTO sequences VALUES ('sq_d1', 'COMPLETED',"
                        " 'sha256:d1')")
        self._assignment("asg_d1", "sq_d1", None)

    def tearDown(self):
        self.ro.close()
        _Case.tearDown(self)

    def _assignment(self, assignment_id, sequence_id, review):
        self.plan.conn.execute(
            "INSERT INTO project_assignments (assignment_id, specialist_id,"
            " sequence_id, attempt_ordinal, attempt_id, capability, role,"
            " provider, selection_path, decided_by, selected_reason,"
            " standing_at_assignment, execution, status, selected_utc) VALUES"
            " (?, 'sp_1', ?, 1, ?, 'architecture', 'builder', 'codex',"
            " 'OUTSIDE_SPECIALIST', 'PROJECT_MANAGER', '{}', 'OUTSIDE', ?,"
            " 'SETTLED', ?)",
            (assignment_id, sequence_id, "at" + sequence_id[2:],
             json.dumps({"review": review}) if review else None, T0))

    def _reviewed(self, n, judgment, verdict="EXAMINED", of="sha256:d1",
                  state="COMPLETED"):
        sequence_id = "sq_r%d" % n
        self.ro.execute("INSERT INTO sequences VALUES (?, ?, ?)",
                        (sequence_id, state, "sha256:r%d" % n))
        self._proposal("prop:r%d" % n, n, cls="REQUEST_REVIEW")
        self.plan.conn.execute(
            "UPDATE proposals SET sequence_id = ?, body = ? WHERE proposal_id"
            " = ?", (sequence_id, json.dumps(
                {"review_of": {"record_hash": of}}), "prop:r%d" % n))
        self._assignment("asg_r%d" % n, sequence_id,
                         {"verdict": verdict, "judgment": judgment})

    def _hold(self):
        from intelligence import facts
        with mock.patch("intelligence.facts.commands_of", return_value=None):
            return facts.demonstration_hold(
                self.plan, self.ro, None, {"assignment_id": "asg_d1",
                                           "sequence_id": "sq_d1"})

    def test_a_rejected_design_counts_toward_no_seat(self):
        self._reviewed(1, "REJECT")
        self.assertEqual(self._hold(), "its review sq_r1 rejected it")

    def test_an_accepted_design_counts(self):
        self._reviewed(1, "ACCEPT_WITH_NOTES")
        self.assertIsNone(self._hold())

    def test_an_unreviewed_design_counts(self):
        self.assertIsNone(self._hold())

    def test_the_newest_judgment_of_the_same_result_governs(self):
        self._reviewed(1, "REJECT")
        self._reviewed(2, "ACCEPT")
        self.assertIsNone(self._hold())
        self._reviewed(3, "REJECT")
        self.assertIn("sq_r3", self._hold())

    def test_a_review_of_another_result_does_not_hold_it(self):
        self._reviewed(1, "REJECT", of="sha256:d2")
        self.assertIsNone(self._hold())

    def test_a_review_that_examined_nothing_holds_nothing(self):
        self._reviewed(1, "REJECT", verdict="NOT_EXAMINED")
        self._reviewed(2, None)
        self._reviewed(3, "REJECT", state="VERIFIED")
        self.assertIsNone(self._hold())


class DerivationTests(_Case):
    """The same durable facts give the same result, every time."""

    def test_every_derivation_is_the_same(self):
        work = self._revised_once("ACCEPT")
        first = closure.engineering_review_state(self.plan, work)
        self.assertEqual(first, closure.engineering_review_state(self.plan,
                                                                 work))
        self.assertEqual(self._completed(work), self._completed(work))

    def test_a_restart_between_review_and_completion_reads_the_same(self):
        work = self._revised_once("REJECT")
        before = self._completed(work)
        self.plan.close()
        self.plan = PlanStore(self.path)
        self.assertEqual(self._completed(work), before)

    def test_the_engineer_is_told_completion_is_not_fulfillment(self):
        from intelligence.policy import INSTRUCTIONS
        text = " ".join(INSTRUCTIONS.split())
        self.assertIn("Completing the project is not the objective"
                      " fulfilled.", text)
        self.assertIn("never FULFILLED", text)


if __name__ == "__main__":
    unittest.main()
