"""Finding ownership and the finding → objective boundary (work order
2026-12-02, phases 9 to 12: FINDING_OWNERSHIP, OBJECTIVE_CANDIDATE,
OBJECTIVE_PROMOTION, OBJECTIVE_DEDUPLICATION, OBJECTIVE_RELATION).

One sentence per test. A finding has one owner, the planner of the work it
came from; that planner alone may turn it into an ObjectiveCandidate; a
candidate becomes an objective only through deterministic admission, once
per problem; and a REQUIRED_BY child holds its parent's fulfillment back
while a DISCOVERED_BY child never does.
"""

import json
import os
import tempfile
import unittest
from unittest import mock

from autobot.models import instant

from intelligence import candidates, ownership, realization
from intelligence.closure import FULFILLED, OUTCOME_KEY
from intelligence.coordinator import (
    CoordinatorService,
    DeclaredRealizationCoordinatorPolicy,
)
from intelligence.findings import admit_finding
from intelligence.planstore import PlanStore


class _Clock:
    def __init__(self):
        import datetime
        self._now = datetime.datetime(2026, 12, 2, 17, 0, 0)

    def now(self):
        return self._now


class _Case(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.plan = PlanStore(self.path)
        self.clock = _Clock()
        self.now = instant(self.clock.now())

    def tearDown(self):
        self.plan.close()
        os.unlink(self.path)

    def _objective(self, objective_id, mode):
        self.plan.add_objective(objective_id, "Objective %s." % objective_id,
                                "operator", self.now, realization=mode)
        result = CoordinatorService(
            self.plan, DeclaredRealizationCoordinatorPolicy(),
            self.clock).admit_objective(objective_id, self.now)
        return result["run"]

    def _unit(self, run, key, sequence_id):
        with self.plan.transaction() as cur:
            node = self.plan.create_orchestration_node(
                cur, "nd_" + key, run["orchestration_id"], key, self.now,
                realization_kind="TASK_CONTRACT", capability="research")
            cur.execute(
                "INSERT INTO orchestration_authority_bindings (binding_id,"
                " node_id, sequence_id, status, bound_utc) VALUES"
                " (?, ?, ?, 'ACTIVE', ?)",
                ("ab_" + key, "nd_" + key, sequence_id, self.now))
        return node

    def _engineer_work(self, objective_id, sequence_id):
        cycle = self.plan.open_cycle(self.now, 0, None)
        with self.plan.transaction() as cur:
            cur.execute(
                "INSERT INTO proposals (proposal_id, cycle_id, class,"
                " objective_id, status, rationale, body, snapshot_entries,"
                " created_utc, sequence_id) VALUES (?, ?, 'INVESTIGATE', ?,"
                " 'ADMITTED', 'work', '{}', 0, ?, ?)",
                ("prop:" + sequence_id, cycle, objective_id, self.now,
                 sequence_id))

    def _finding(self, sequence_id, statement="the key collides",
                 role="investigator"):
        return admit_finding(self.plan, {
            "attempt_id": "at_" + sequence_id, "sequence_id": sequence_id,
            "role": role, "finding_class": "implementation_defect",
            "affected_component": "src/intelligence/proposals_util.py",
            "significance": "high", "confidence": "high",
            "relation_to_requirement": "outside", "statement": statement},
            self.now)

    def _candidate(self, parent, findings, text="Fix the identity",
                   component="src/intelligence/proposals_util.py",
                   relation=candidates.DISCOVERED_BY,
                   realization_mode="ENGINEER_ELEVATED"):
        return {"parent_objective_id": parent, "finding_ids": findings,
                "evidence_refs": [], "proposed_text": text,
                "proposed_realization": realization_mode,
                "design_constraints": [],
                "target": {"component": component,
                           "requirements": ["D-TF-12"]},
                "scope_delta": "the defect is outside the parent's scope",
                "relation": relation}


class OwnershipTests(_Case):
    def test_a_finding_of_an_orchestrated_unit_is_the_delegators(self):
        run = self._objective("obj-o", "ORCHESTRATOR_ELEVATED")
        self._unit(run, "map", "sq_map")
        finding = self._finding("sq_map")
        ownership.assign_owners(self.plan, self.now)
        owner = ownership.ownership(self.plan, finding)
        self.assertEqual((owner["owner_role"], owner["owner"]),
                         ("ORCHESTRATOR",
                          "ORCHESTRATOR@" + run["orchestration_id"]))
        self.assertEqual(owner["objective_id"], "obj-o")

    def test_a_finding_of_engineer_planned_work_is_the_engineers(self):
        self._objective("obj-e", "ENGINEER_ELEVATED")
        self._engineer_work("obj-e", "sq_eng")
        finding = self._finding("sq_eng")
        ownership.assign_owners(self.plan, self.now)
        owner = ownership.ownership(self.plan, finding)
        self.assertEqual((owner["owner_role"], owner["owner"], owner["route"]),
                         ("ENGINEER", "ENGINEER@obj-e", "ENGINEER_ELEVATED"))

    def test_a_direct_units_finding_has_no_planner(self):
        run = self._objective("obj-d", "DIRECT")
        self._unit(run, "direct", "sq_direct")
        finding = self._finding("sq_direct")
        ownership.assign_owners(self.plan, self.now)
        owner = ownership.ownership(self.plan, finding)
        self.assertEqual((owner["owner_role"], owner["route"]),
                         ("NONE", "DIRECT"))

    def test_a_finding_of_no_known_work_is_named_ownerless(self):
        finding = self._finding("sq_nowhere")
        ownership.assign_owners(self.plan, self.now)
        owner = ownership.ownership(self.plan, finding)
        self.assertEqual((owner["owner_role"], owner["route"]),
                         ("NONE", "UNKNOWN"))

    def test_each_planner_is_stimulated_once_by_a_finding(self):
        finding = self._finding("sq_s")
        with self.plan.transaction() as cur:
            first = ownership.record_stimuli(
                self.plan, cur, [finding], "ORCHESTRATOR", "digest-1",
                self.now)
            again = ownership.record_stimuli(
                self.plan, cur, [finding], "ORCHESTRATOR", "digest-2",
                self.now)
        self.assertEqual(first, [finding])
        self.assertEqual(again, [])
        self.assertEqual(len(ownership.stimuli(self.plan, finding)), 1)

    def test_a_consumed_finding_is_never_given_an_owner_later(self):
        finding = self._finding("sq_old")
        with self.plan.transaction() as cur:
            self.plan.consume_findings(cur, [finding], 1)
        self.assertEqual(ownership.assign_owners(self.plan, self.now), [])


class CandidateTests(_Case):
    def _owned(self, objective_id="obj-p", sequence_id="sq_p",
               statement="the key collides"):
        if self.plan.objective(objective_id) is None:
            self._objective(objective_id, "ENGINEER_ELEVATED")
        self._engineer_work(objective_id, sequence_id)
        finding = self._finding(sequence_id, statement)
        ownership.assign_owners(self.plan, self.now)
        return finding

    def test_a_candidate_states_everything_admission_needs(self):
        for missing in ("proposed_text", "finding_ids", "scope_delta",
                        "target"):
            with self.subTest(missing=missing):
                bad = self._candidate("obj-p", ["fnd:x"])
                bad[missing] = [] if missing == "finding_ids" else None
                with self.assertRaises(candidates.CandidateError):
                    candidates.validate(bad)
        bad = self._candidate("obj-p", ["fnd:x"], realization_mode="SOMEHOW")
        with self.assertRaises(candidates.CandidateError):
            candidates.validate(bad)

    def test_design_constraints_are_the_engineers(self):
        """D-TF-108: only Engineer.Planning reads them, so a candidate that
        states any is ENGINEER_ELEVATED. The first self-repair run's fix was
        proposed for the Delegator with its six rules as constraints, and
        nobody who planned, built or reviewed it was shown one."""
        for mode in ("DIRECT", "ORCHESTRATOR_ELEVATED"):
            with self.subTest(mode=mode):
                bad = self._candidate("obj-p", ["fnd:x"],
                                      realization_mode=mode)
                candidates.validate(bad)
                bad["design_constraints"] = ["Keep the table append-only."]
                with self.assertRaises(candidates.CandidateError) as caught:
                    candidates.validate(bad)
                self.assertIn("declared ENGINEER_ELEVATED",
                              str(caught.exception))
        good = self._candidate("obj-p", ["fnd:x"])
        good["design_constraints"] = ["Keep the table append-only."]
        candidates.validate(good)

    def test_a_candidate_refused_for_its_constraints_is_not_recorded(self):
        finding = self._owned()
        bad = self._candidate("obj-p", [finding],
                              realization_mode="ORCHESTRATOR_ELEVATED")
        bad["design_constraints"] = ["Keep the table append-only."]
        with self.assertRaises(candidates.CandidateError):
            candidates.propose(self.plan, bad, "ENGINEER", "ENGINEER@obj-p",
                               self.now)
        self.assertEqual(candidates.candidates(self.plan), [])

    def test_only_the_engineer_and_the_delegator_propose(self):
        finding = self._owned()
        with self.assertRaises(candidates.CandidateError):
            candidates.propose(self.plan, self._candidate("obj-p", [finding]),
                               "SESSION", "x", self.now)

    def test_admission_mints_an_objective_with_its_declared_realization(self):
        finding = self._owned()
        row = candidates.propose(self.plan,
                                 self._candidate("obj-p", [finding]),
                                 "ENGINEER", "cycle:1", self.now)
        self.assertEqual(row["status"], candidates.PROPOSED)
        self.assertEqual(row["originating_sequence_id"], "sq_p")
        decided = candidates.admit_candidates(self.plan, self.now)
        self.assertEqual([d["status"] for d in decided], [candidates.MINTED])
        objective = self.plan.objective(decided[0]["objective_id"])
        self.assertEqual(objective["realization"], "ENGINEER_ELEVATED")
        self.assertEqual(objective["authored_by"],
                         "candidate:" + row["candidate_id"])
        relation = candidates.relations(self.plan, parent="obj-p")[0]
        self.assertEqual((relation["child_objective_id"], relation["kind"]),
                         (objective["objective_id"], candidates.DISCOVERED_BY))
        # The Coordinator routes it from its declaration, like any other.
        routed = CoordinatorService(
            self.plan, DeclaredRealizationCoordinatorPolicy(),
            self.clock).admit_objective(objective["objective_id"], self.now)
        self.assertEqual(routed["decision"]["elevation_mode"],
                         "ENGINEER_ELEVATED")

    def test_a_candidate_whose_findings_do_not_exist_is_refused(self):
        self._owned()
        candidates.propose(self.plan,
                           self._candidate("obj-p", ["fnd:missing"]),
                           "ENGINEER", "cycle:1", self.now)
        decided = candidates.admit_candidates(self.plan, self.now)
        self.assertEqual(decided[0]["status"], candidates.REFUSED)
        self.assertIn("does not exist", decided[0]["reason"])

    def test_a_candidate_pointing_to_the_wrong_parent_is_refused(self):
        finding = self._owned()
        self._objective("obj-other", "ENGINEER_ELEVATED")
        candidates.propose(self.plan,
                           self._candidate("obj-other", [finding]),
                           "ENGINEER", "cycle:1", self.now)
        decided = candidates.admit_candidates(self.plan, self.now)
        self.assertEqual(decided[0]["status"], candidates.REFUSED)
        self.assertIn("not the candidate's parent", decided[0]["reason"])

    def test_a_planner_cannot_promote_a_finding_it_does_not_own(self):
        finding = self._owned()
        candidates.propose(self.plan, self._candidate("obj-p", [finding]),
                           "ORCHESTRATOR", "digest", self.now)
        decided = candidates.admit_candidates(self.plan, self.now)
        self.assertEqual(decided[0]["status"], candidates.REFUSED)
        self.assertIn("is owned by ENGINEER@obj-p", decided[0]["reason"])

    def test_two_findings_of_one_problem_converge_on_one_objective(self):
        first = self._owned(sequence_id="sq_a", statement="collides once")
        second = self._owned(sequence_id="sq_b", statement="collides again")
        candidates.propose(
            self.plan, self._candidate("obj-p", [first],
                                       text="Fix the identity collision"),
            "ENGINEER", "cycle:1", self.now)
        candidates.propose(
            self.plan, self._candidate(
                "obj-p", [second],
                text="Make proposal identities collision-free"),
            "ENGINEER", "cycle:2", self.now)
        decided = candidates.admit_candidates(self.plan, self.now)
        self.assertEqual([d["status"] for d in decided],
                         [candidates.MINTED, candidates.LINKED])
        self.assertEqual(decided[0]["objective_id"],
                         decided[1]["objective_id"])
        linked = [c for c in candidates.candidates(self.plan)
                  if c["status"] == candidates.LINKED][0]
        self.assertIn("equivalent to candidate", linked["decision_note"])
        self.assertEqual(len([o for o in [self.plan.objective(
            decided[0]["objective_id"])] if o]), 1)

    def test_the_same_candidate_proposed_twice_is_one_candidate(self):
        finding = self._owned()
        a = candidates.propose(self.plan, self._candidate("obj-p", [finding]),
                               "ENGINEER", "cycle:1", self.now)
        b = candidates.propose(self.plan, self._candidate("obj-p", [finding]),
                               "ENGINEER", "cycle:2", self.now)
        self.assertEqual(a["candidate_id"], b["candidate_id"])
        self.assertEqual(len(candidates.candidates(self.plan)), 1)

    def _half_admitted(self, failing):
        """Admission of a REQUIRED_BY candidate by a process that ends where
        ``failing`` names. Returns the candidate's id."""
        finding = self._owned()
        row = candidates.propose(
            self.plan, self._candidate("obj-p", [finding],
                                       relation=candidates.REQUIRED_BY),
            "ENGINEER", "cycle:1", self.now)
        with mock.patch(failing, side_effect=RuntimeError("it ended here")):
            with self.assertRaises(RuntimeError):
                candidates.admit_candidates(self.plan, self.now)
        return row["candidate_id"]

    def test_an_admission_that_ends_midway_is_made_again_whole(self):
        """D-TF-107: the decision, the relation and the standing receipt are
        one transaction, so a process that ends between them leaves the
        candidate as it was; before, the candidate read decided, nothing
        looked at it again, and its REQUIRED_BY parent was never held."""
        for failing in ("intelligence.candidates._relate",
                        "intelligence.problems.receive_candidate"):
            with self.subTest(failing=failing):
                candidate = self._half_admitted(failing)
                row = candidates.candidate_row(self.plan, candidate)
                self.assertEqual(row["status"], candidates.PROPOSED)
                self.assertIsNone(row["objective_id"])
                self.assertEqual(candidates.relations(self.plan), [])
                (entry,) = candidates.admit_candidates(self.plan, self.now)
                # Its own objective, added before the process ended: minted.
                self.assertEqual(entry["status"], candidates.MINTED)
                (relation,) = candidates.relations(self.plan, parent="obj-p")
                self.assertEqual(
                    (relation["child_objective_id"], relation["kind"]),
                    (entry["objective_id"], candidates.REQUIRED_BY))
                self.assertEqual(candidates.admit_candidates(
                    self.plan, self.now), [])
                self.tearDown()
                self.setUp()

    def test_an_objective_another_author_added_is_joined_not_minted(self):
        finding = self._owned()
        row = candidates.propose(self.plan,
                                 self._candidate("obj-p", [finding]),
                                 "ENGINEER", "cycle:1", self.now)
        taken = "obj-cand-" + row["dedup_key"][len("ock_"):][:16]
        self.plan.add_objective(taken, row["proposed_text"], "operator",
                                self.now, realization="ENGINEER_ELEVATED")
        (entry,) = candidates.admit_candidates(self.plan, self.now)
        self.assertEqual((entry["status"], entry["objective_id"]),
                         (candidates.LINKED, taken))

    def test_follow_on_chains_are_bounded(self):
        parent = "obj-p"
        finding = self._owned(objective_id=parent)
        # The parent is already MAX_DEPTH follow-on links from an objective
        # you added: obj-up-3 -> obj-up-2 -> obj-up-1 -> obj-p.
        with self.plan.transaction() as cur:
            candidates.ensure(cur)
            for n in range(candidates.MAX_DEPTH):
                cur.execute(
                    "INSERT INTO objective_relations (relation_id,"
                    " parent_objective_id, child_objective_id, kind,"
                    " candidate_id, created_utc) VALUES (?, ?, ?,"
                    " 'DISCOVERED_BY', 'oc_y', ?)",
                    ("or_deep_%d" % n, "obj-up-%d" % (n + 1),
                     parent if n == 0 else "obj-up-%d" % n, self.now))
        self.assertEqual(candidates.depth_of(self.plan, parent),
                         candidates.MAX_DEPTH)
        candidates.propose(self.plan, self._candidate(parent, [finding]),
                           "ENGINEER", "cycle:1", self.now)
        decided = candidates.admit_candidates(self.plan, self.now)
        self.assertEqual(decided[0]["status"], candidates.REFUSED)
        self.assertIn("follow-on links deep", decided[0]["reason"])


class RelationFulfillmentTests(_Case):
    def _completed(self, objective_id, fulfillment):
        run = self._objective(objective_id, "DIRECT")
        with self.plan.transaction() as cur:
            self.plan.complete_orchestration_run(
                cur, run["orchestration_id"], self.now)
            cur.execute("INSERT OR IGNORE INTO meta (key, value) VALUES"
                        " (?, ?)", (OUTCOME_KEY + run["orchestration_id"],
                                    json.dumps({"fulfillment": fulfillment,
                                                "lifecycle": "COMPLETED"})))
        self.plan.complete_objective(objective_id, self.now)
        return run

    def _relate(self, parent, child, kind):
        with self.plan.transaction() as cur:
            candidates.ensure(cur)
            cur.execute(
                "INSERT INTO objective_relations (relation_id,"
                " parent_objective_id, child_objective_id, kind,"
                " candidate_id, created_utc) VALUES (?, ?, ?, ?, 'oc_t', ?)",
                ("or_" + child, parent, child, kind, self.now))

    def test_a_discovered_child_never_holds_back_its_parent(self):
        self._completed("obj-a", FULFILLED)
        self.plan.add_objective("obj-b", "b", "operator", self.now,
                                realization="DIRECT")
        self._relate("obj-a", "obj-b", candidates.DISCOVERED_BY)
        result = candidates.objective_fulfillment(self.plan, "obj-a")
        self.assertEqual(result["fulfillment"], FULFILLED)
        self.assertEqual(result["required"], [])

    def test_a_required_child_holds_back_its_parent_until_fulfilled(self):
        self._completed("obj-a", FULFILLED)
        self.plan.add_objective("obj-c", "c", "operator", self.now,
                                realization="DIRECT")
        self._relate("obj-a", "obj-c", candidates.REQUIRED_BY)
        held = candidates.objective_fulfillment(self.plan, "obj-a")
        self.assertEqual(held["fulfillment"], candidates.AWAITING_REQUIRED)
        self.assertEqual(held["lifecycle"], "COMPLETE")
        self.assertEqual(held["required"],
                         [{"objective_id": "obj-c", "fulfillment": None}])
        run = CoordinatorService(
            self.plan, DeclaredRealizationCoordinatorPolicy(),
            self.clock).admit_objective("obj-c", self.now)["run"]
        with self.plan.transaction() as cur:
            self.plan.complete_orchestration_run(
                cur, run["orchestration_id"], self.now)
            cur.execute("INSERT INTO meta (key, value) VALUES (?, ?)",
                        (OUTCOME_KEY + run["orchestration_id"],
                         json.dumps({"fulfillment": FULFILLED})))
        self.assertEqual(candidates.objective_fulfillment(
            self.plan, "obj-a")["fulfillment"], FULFILLED)

    def test_a_parent_completed_awaiting_is_fulfilled_once_its_child_is(
            self):
        """The completion path records AWAITING_REQUIRED_OBJECTIVES when
        the required child is not yet fulfilled; the parent is fulfilled
        once the child is (the phase 20 review's correction: the recorded
        AWAITING used to stand for good)."""
        from intelligence import closure
        run = self._objective("obj-p", "DIRECT")
        # The child as _completed adds it below (the same frozen fields).
        self.plan.add_objective("obj-q", "Objective obj-q.", "operator",
                                self.now, realization="DIRECT")
        self._relate("obj-p", "obj-q", candidates.REQUIRED_BY)
        outcome = closure.fulfillment_of(self.plan, run, [], [], [], [])
        self.assertEqual(outcome["fulfillment"],
                         closure.AWAITING_REQUIRED_OBJECTIVES)
        self.assertEqual(outcome["basis"]["own_fulfillment"], FULFILLED)
        self.assertEqual(outcome["basis"]["required_objectives"],
                         [{"objective_id": "obj-q", "fulfillment": None}])
        with self.plan.transaction() as cur:
            self.plan.complete_orchestration_run(
                cur, run["orchestration_id"], self.now)
            cur.execute("INSERT INTO meta (key, value) VALUES (?, ?)",
                        (OUTCOME_KEY + run["orchestration_id"],
                         json.dumps(outcome, sort_keys=True)))
        self.plan.complete_objective("obj-p", self.now)
        self.assertEqual(candidates.objective_fulfillment(
            self.plan, "obj-p")["fulfillment"], candidates.AWAITING_REQUIRED)
        self._completed("obj-q", FULFILLED)
        self.assertEqual(candidates.objective_fulfillment(
            self.plan, "obj-p")["fulfillment"], FULFILLED)

    def test_a_parent_awaiting_and_short_of_its_own_work_stays_short(self):
        """A recorded own fulfillment other than FULFILLED stands, whatever
        the children come to."""
        run = self._objective("obj-r", "DIRECT")
        with self.plan.transaction() as cur:
            self.plan.complete_orchestration_run(
                cur, run["orchestration_id"], self.now)
            cur.execute("INSERT INTO meta (key, value) VALUES (?, ?)",
                        (OUTCOME_KEY + run["orchestration_id"],
                         json.dumps({"fulfillment": "COMPLETED_WITH_RETIRED"
                                                    "_UNITS"})))
        self.assertEqual(candidates.own_fulfillment(self.plan, "obj-r"),
                         "COMPLETED_WITH_RETIRED_UNITS")


if __name__ == "__main__":
    unittest.main()
