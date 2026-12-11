"""Findings through the running organization (work order 2026-12-02,
phases 9 and 10, end to end through the driver).

One sentence per test. The driver gives each new finding its owner before
either planner looks; the owner alone is stimulated by it, once; and a
planner's PROPOSE_OBJECTIVE becomes an objective only through the
deterministic admission the driver runs, which the Coordinator then routes
from the declared realization.
"""

import unittest

from autobot.models import instant

from intelligence import candidates, ownership
from intelligence.orchestrator import DeterministicOrchestratorPolicy

from test_realization_routes import (
    _Case,
    _DesignPolicy,
    _RecordingPolicy,
    _UNIT,
    _base,
)


class _PromotingPolicy(_DesignPolicy):
    """Plans once, then proposes one objective candidate per new finding
    it is shown."""

    def plan(self, view):
        out = _DesignPolicy.plan(self, view)
        for finding in view.findings:
            for objective in view.objectives:
                proposal = _base(view, objective["objective_id"])
                proposal.update({
                    "class": "PROPOSE_OBJECTIVE",
                    "rationale": "outside this objective",
                    "candidate": {
                        "proposed_text": "Make proposal identities"
                                         " collision-free",
                        "proposed_realization": "ENGINEER_ELEVATED",
                        "design_constraints": [],
                        "target": {"component":
                                   "src/intelligence/proposals_util.py",
                                   "requirements": ["D-TF-12"]},
                        "scope_delta": "the collision is in the identity"
                                       " library",
                        "relation": "DISCOVERED_BY",
                        "finding_ids": [finding["finding_id"]],
                        "evidence_refs": []}})
                out.append(proposal)
        return out


class _PromotingOrchestrator(DeterministicOrchestratorPolicy):
    """Creates the unit; once a finding of the run is shown, proposes an
    objective candidate from it."""

    def __init__(self):
        DeterministicOrchestratorPolicy.__init__(self, [_UNIT])

    def interpret(self, view):
        decisions = list(DeterministicOrchestratorPolicy.interpret(
            self, view))
        for finding in view.findings:
            decisions.append({
                "class": "PROPOSE_OBJECTIVE",
                "candidate": {
                    "proposed_text": "Map the gate's refusal text",
                    "proposed_realization": "ORCHESTRATOR_ELEVATED",
                    "design_constraints": [],
                    "target": {"component": "helios/gate_check.ps1",
                               "requirements": []},
                    "scope_delta": "the gate is outside this research run",
                    "relation": "DISCOVERED_BY",
                    "finding_ids": [finding["finding_id"]],
                    "evidence_refs": []}})
        return decisions


class OwnerStimulusTests(_Case):
    def test_a_design_routes_finding_stimulates_engineer_planning_once(self):
        self._objective("obj-s1", "ENGINEER_ELEVATED")
        policy = _DesignPolicy()
        self._driver(policy).step()
        row = [r for r in self.plan.proposals_by_status("ADMITTED")
               if r["objective_id"] == "obj-s1"][0]
        finding = self._finding(row["sequence_id"])
        self.driver.step()
        owner = ownership.ownership(self.plan, finding)
        self.assertEqual(owner["owner"], "ENGINEER@obj-s1")
        stimuli = ownership.stimuli(self.plan, finding)
        self.assertEqual([s["planner"] for s in stimuli], ["ENGINEER"])
        self.assertTrue(stimuli[0]["reasoning_ref"].startswith("cycle:"))
        self.driver.step()
        self.assertEqual(len(ownership.stimuli(self.plan, finding)), 1)

    def test_an_orchestrated_finding_stimulates_the_delegator_once(self):
        self._objective("obj-s2", "ORCHESTRATOR_ELEVATED")
        self._driver(_RecordingPolicy(),
                     DeterministicOrchestratorPolicy([_UNIT])).step()
        run = self.plan.active_orchestration_runs("obj-s2")[0]
        node = self.plan.orchestration_nodes(run["orchestration_id"])[0]
        sequence_id = self.plan.authority_binding_for_node(
            node["node_id"])["sequence_id"]
        finding = self._finding(sequence_id)
        self.driver.step()
        self.driver.step()
        owner = ownership.ownership(self.plan, finding)
        self.assertEqual(owner["owner"],
                         "ORCHESTRATOR@" + run["orchestration_id"])
        stimuli = ownership.stimuli(self.plan, finding)
        self.assertEqual([s["planner"] for s in stimuli], ["ORCHESTRATOR"])
        self.assertTrue(stimuli[0]["reasoning_ref"].startswith(
            "orchestration:"))


class _ViewingOrchestrator(DeterministicOrchestratorPolicy):
    """Creates the unit; keeps, per run, the finding ids each view showed."""

    def __init__(self):
        DeterministicOrchestratorPolicy.__init__(self, [_UNIT])
        self.shown = {}

    def interpret(self, view):
        for run in view.runs:
            self.shown.setdefault(run["orchestration_id"], set()).update(
                f["finding_id"] for f in view.findings)
        return DeterministicOrchestratorPolicy.interpret(self, view)


class SharedSequenceTests(_Case):
    def test_a_shared_units_finding_is_shown_only_to_its_owners_delegator(
            self):
        """Two runs whose units are one contract share its sequence; the
        finding on it has one owner, and only that run's Delegator is shown
        it (work order 2026-12-02, phase 20 review)."""
        self._objective("obj-x", "ORCHESTRATOR_ELEVATED")
        self._objective("obj-y", "ORCHESTRATOR_ELEVATED")
        delegator = _ViewingOrchestrator()
        self._driver(_RecordingPolicy(), delegator).step()
        bound = {}
        for oid in ("obj-x", "obj-y"):
            run = self.plan.active_orchestration_runs(oid)[0]
            node = self.plan.orchestration_nodes(run["orchestration_id"])[0]
            bound[run["orchestration_id"]] = \
                self.plan.authority_binding_for_node(
                    node["node_id"])["sequence_id"]
        self.assertEqual(len(set(bound.values())), 1, bound)
        finding = self._finding(list(bound.values())[0])
        self.driver.step()
        self.driver.step()
        owner = ownership.ownership(self.plan, finding)
        self.assertEqual(owner["owner_role"], "ORCHESTRATOR")
        mine = owner["owner"].split("@", 1)[1]
        other = [r for r in bound if r != mine][0]
        self.assertIn(finding, delegator.shown.get(mine, set()))
        self.assertNotIn(finding, delegator.shown.get(other, set()))
        self.assertEqual(
            [s["planner"] for s in ownership.stimuli(self.plan, finding)],
            ["ORCHESTRATOR"])


class PromotionTests(_Case):
    def test_the_engineer_promotes_a_finding_it_owns_into_an_objective(self):
        self._objective("obj-p1", "ENGINEER_ELEVATED")
        policy = _PromotingPolicy()
        self._driver(policy).step()
        row = [r for r in self.plan.proposals_by_status("ADMITTED")
               if r["objective_id"] == "obj-p1"][0]
        finding = self._finding(row["sequence_id"])
        report = self.driver.step()
        promoted = report["orchestration"]["candidates"]
        self.assertEqual([c["status"] for c in promoted],
                         [candidates.MINTED])
        child = promoted[0]["objective_id"]
        candidate = candidates.candidates(self.plan)[0]
        self.assertEqual(candidate["created_by_role"], "ENGINEER")
        self.assertEqual(candidate["parent_objective_id"], "obj-p1")
        self.assertEqual(candidate["originating_sequence_id"],
                         row["sequence_id"])
        self.assertIn(finding, candidate["finding_ids"])
        self.driver.step()
        decision = self.plan.coordinator_decisions_for(child)[0]
        self.assertEqual((decision["policy_id"], decision["elevation_mode"]),
                         ("declared-realization/v1", "ENGINEER_ELEVATED"))
        self.assertEqual(candidates.relations(self.plan, parent="obj-p1")[0][
            "kind"], candidates.DISCOVERED_BY)

    def test_the_delegator_promotes_a_finding_of_its_run(self):
        self._objective("obj-p2", "ORCHESTRATOR_ELEVATED")
        self._driver(_RecordingPolicy(), _PromotingOrchestrator()).step()
        run = self.plan.active_orchestration_runs("obj-p2")[0]
        node = self.plan.orchestration_nodes(run["orchestration_id"])[0]
        sequence_id = self.plan.authority_binding_for_node(
            node["node_id"])["sequence_id"]
        self._finding(sequence_id)
        promoted = []
        for _ in range(2):
            report = self.driver.step()
            promoted += report["orchestration"].get("candidates") or []
        self.assertEqual([c["status"] for c in promoted],
                         [candidates.MINTED])
        candidate = candidates.candidates(self.plan)[0]
        self.assertEqual(candidate["created_by_role"], "ORCHESTRATOR")
        self.assertEqual(candidate["originating_run_id"],
                         run["orchestration_id"])
        self.assertEqual(candidate["originating_node_id"], node["node_id"])
        self.driver.step()
        decision = self.plan.coordinator_decisions_for(
            promoted[0]["objective_id"])[0]
        self.assertEqual(decision["elevation_mode"], "ORCHESTRATOR_ELEVATED")

    def test_no_finding_becomes_an_objective_without_a_planners_proposal(
            self):
        self._objective("obj-p3", "ENGINEER_ELEVATED")
        self._driver(_DesignPolicy()).step()
        row = [r for r in self.plan.proposals_by_status("ADMITTED")
               if r["objective_id"] == "obj-p3"][0]
        self._finding(row["sequence_id"])
        for _ in range(3):
            self.driver.step()
        self.assertEqual(candidates.candidates(self.plan), [])
        self.assertEqual([o["objective_id"]
                          for o in self.plan.active_objectives()],
                         ["obj-p3"])


if __name__ == "__main__":
    unittest.main()
