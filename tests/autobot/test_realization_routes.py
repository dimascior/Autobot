"""The two control loops, pinned at their boundaries (work order
2026-12-02, phases 5 to 8: ENGINEERING_REASONING_APPLIED,
DESIGN_CONSTRAINTS_CONSUMED, Engineer.Assessment for every origin).

One sentence per test.

Orchestration route: Coordinator → ORCHESTRATOR_ELEVATED →
Orchestrator.Planning → units → Engineer.Assessment → admission →
Taskforce → findings → Orchestrator.Planning. The Engineer never plans it.

Engineering-design route: Coordinator → ENGINEER_ELEVATED →
EngineeringDesignRequest → Engineer.Planning → typed proposals →
Engineer.Assessment → admission → Taskforce → findings →
Engineer.Planning.
"""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

import support
from autobot.models import instant
from fake_transport import FakeTransport

from intelligence import (
    ChiefEngineerPolicy,
    ContinuousDriver,
    PlanStore,
    SpecialistPool,
    prompts,
)
from intelligence import design, realization
from intelligence.coordinator import PassthroughCoordinatorPolicy
from intelligence.engineer import validate_assessment
from intelligence.findings import admit_finding
from intelligence.orchestrator import DeterministicOrchestratorPolicy
from intelligence.policy import render_projection

_FORBIDDEN = ("provider", "model", "route", "specialist", "specialist_id",
              "specialist_handle", "handle", "staffing")


class _QuietTransport(FakeTransport):
    def collect(self, call_id):
        return None


def _base(view, objective_id):
    return {"objective_id": objective_id,
            "snapshot": {"entries": view.snapshot["entries"],
                         "head_hash": view.snapshot["head_hash"]},
            "provenance": {"findings": [], "events": []}}


def _open(view, objective_id):
    p = _base(view, objective_id)
    p.update({"class": "OPEN_PROJECT", "rationale": "coordinated work",
              "project": {"title": "Design the identity",
                          "solution": "One investigation first."}})
    return p


def _investigate(view, objective_id, name, **requirement):
    p = _base(view, objective_id)
    body = {"objective": "Investigate workstream %s." % name,
            "capability": "research",
            "roles": {"investigator": {"required": True,
                                       "success_outcomes": ["success"]}},
            "guidance": "Investigate %s only." % name}
    body.update(requirement)
    p.update({"class": "INVESTIGATE",
              "rationale": "the objective needs workstream " + name,
              "requirement": body, "workstream": name})
    return p


class _Reasoner:
    """Counts every call: the design route asks no separate question."""

    def __init__(self):
        self.calls = []

    def __call__(self, prompt):
        self.calls.append(prompt)
        return "{}"


class _DesignPolicy(ChiefEngineerPolicy):
    """Plans the design objective once; assesses as scripted."""

    def __init__(self, verdict="READY", guidance=None):
        ChiefEngineerPolicy.__init__(self)
        self.reasoner = _Reasoner()
        self.views = []
        self.assessed = []
        self.verdict = verdict
        self.guidance = guidance
        self.planned = set()

    def plan(self, view):
        self.views.append(view)
        out = []
        for objective in view.objectives:
            oid = objective["objective_id"]
            if oid in self.planned or objective.get("standing"):
                continue
            self.planned.add(oid)
            out += [_open(view, oid), _investigate(view, oid, "identity")]
        return out

    def assess(self, view):
        self.assessed.append(view)
        out = []
        for unit in view["units"]:
            item = {"node_id": unit["node_id"], "verdict": self.verdict}
            if self.verdict == "READY":
                item["guidance"] = self.guidance or unit["instruction"]
            elif self.verdict == "INFEASIBLE":
                item["reason"] = "no source names the identity"
            else:
                item["operator_action"] = "grant the catalog"
            out.append(item)
        return out


class _RecordingPolicy(ChiefEngineerPolicy):
    def __init__(self):
        ChiefEngineerPolicy.__init__(self)
        self.objectives_seen = []

    def plan(self, view):
        self.objectives_seen.append(
            [o["objective_id"] for o in view.objectives])
        return []


class _SeeingOrchestrator(DeterministicOrchestratorPolicy):
    def __init__(self, decisions):
        DeterministicOrchestratorPolicy.__init__(self, decisions)
        self.views = []

    def interpret(self, view):
        self.views.append(view)
        return DeterministicOrchestratorPolicy.interpret(self, view)


class _Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.clock = support.manual_clock()
        self.rt = support.make_runtime(self.dir, self.clock)
        support.seed_bound_objects(self.rt)
        graph = support.load_fixture("graph.json")
        self.rt.registry.admit_object(graph["declaration_local"],
                                      submitted_by="you")
        self.rt.sequencer.acquire_lease(ttl_seconds=360000)
        self.env = support.intelligence_environment()
        self.repo = self.dir / "repo"
        support.init_git_repo(self.repo)
        self.pool = SpecialistPool()
        for capability, role in (("research", "investigator"),
                                 ("verification", "reviewer")):
            self.pool.register(capability, role, "fake")
        self.plan = PlanStore(self.dir / "intelligence.db")
        self.driver = None

    def tearDown(self):
        if self.driver is not None:
            self.driver.close()
        self.plan.close()
        self.rt.db.close()
        self.tmp.cleanup()

    def _driver(self, policy, orchestrator_policy=None,
                freeze_prompts=False):
        self.driver = ContinuousDriver(
            self.plan, self.rt.registry, self.rt.sequencer, self.rt.store,
            self.env, self.clock, policy, _QuietTransport(), None, self.pool,
            self.dir / "autobot.db", repo_path=self.repo,
            repository_context="route test",
            coordinator_policy=PassthroughCoordinatorPolicy(),
            orchestrator_policy=orchestrator_policy,
            freeze_prompts=freeze_prompts)
        return self.driver

    def _objective(self, objective_id, mode, constraints=None):
        self.plan.add_objective(objective_id, "Design the identity.",
                                "operator", instant(self.clock.now()),
                                constraints=constraints, realization=mode)

    def _finding(self, sequence_id, statement="the identity collides"):
        return admit_finding(self.plan, {
            "attempt_id": "at_test", "sequence_id": sequence_id,
            "role": "investigator", "finding_class": "implementation_defect",
            "affected_component": "src/intelligence/proposals_util.py",
            "significance": "high", "confidence": "high",
            "relation_to_requirement": "blocks", "statement": statement},
            instant(self.clock.now()))


_UNIT = {"class": "CREATE_NODE", "node_key": "authority-map",
         "work_profile": "RESEARCH", "realization_kind": "TASK_CONTRACT",
         "capability": "research",
         "description": "Map the sequence lifecycle."}


class OrchestrationRouteTests(_Case):
    """ORCHESTRATOR_ELEVATED: the Delegator owns decomposition and the
    run's findings; the Engineer assesses and never plans."""

    def test_the_engineer_never_plans_an_orchestrated_objective(self):
        self._objective("obj-o1", "ORCHESTRATOR_ELEVATED")
        policy = _RecordingPolicy()
        self._driver(policy, DeterministicOrchestratorPolicy([_UNIT]))
        for _ in range(2):
            self.driver.step()
        run = self.plan.active_orchestration_runs("obj-o1")[0]
        node = self.plan.orchestration_nodes(run["orchestration_id"])[0]
        self.assertIsNotNone(
            self.plan.authority_binding_for_node(node["node_id"]))
        for seen in policy.objectives_seen:
            self.assertNotIn("obj-o1", seen)
        own = [p for p in self.plan.proposals_by_status(
            "ADMITTED", "WAITING", "APPLIED", "REJECTED")
            if p["objective_id"] == "obj-o1"
            and p.get("origin_kind") != "ORCHESTRATION_NODE"]
        self.assertEqual(own, [])

    def test_a_routed_finding_reaches_the_delegator_and_not_the_engineer(
            self):
        self._objective("obj-o2", "ORCHESTRATOR_ELEVATED")
        policy = _RecordingPolicy()
        orchestrator = _SeeingOrchestrator([_UNIT])
        self._driver(policy, orchestrator)
        self.driver.step()
        run = self.plan.active_orchestration_runs("obj-o2")[0]
        node = self.plan.orchestration_nodes(run["orchestration_id"])[0]
        sequence_id = self.plan.authority_binding_for_node(
            node["node_id"])["sequence_id"]
        finding_id = self._finding(sequence_id)
        cycles = len(policy.objectives_seen)
        self.driver.step()
        self.assertEqual(len(policy.objectives_seen), cycles,
                         "the finding woke no Engineer cycle")
        row = self.plan.conn.execute(
            "SELECT consumed_in_cycle FROM findings WHERE finding_id = ?",
            (finding_id,)).fetchone()
        self.assertEqual(row["consumed_in_cycle"],
                         self.plan.orchestration_sentinel_cycle())
        shown = [f["finding_id"] for v in orchestrator.views
                 for f in (getattr(v, "findings", None) or [])]
        self.assertIn(finding_id, shown)

    def test_every_delegated_unit_is_assessed_before_admission(self):
        self._objective("obj-o3", "ORCHESTRATOR_ELEVATED")
        self._driver(_DesignPolicy(verdict="NEEDS_OPERATOR"),
                     DeterministicOrchestratorPolicy([_UNIT]))
        self.driver.step()
        run = self.plan.active_orchestration_runs("obj-o3")[0]
        node = self.plan.orchestration_nodes(run["orchestration_id"])[0]
        self.assertIsNone(
            self.plan.authority_binding_for_node(node["node_id"]))


class DesignEntryTests(_Case):
    """ENGINEER_ELEVATED enters Engineer.Planning through one durable
    design request, answered by the planning loop itself."""

    def test_the_design_request_is_filed_and_no_separate_question_asked(
            self):
        self._objective("obj-d1", "ENGINEER_ELEVATED",
                        constraints=["keep the schema additive"])
        policy = _DesignPolicy()
        self._driver(policy).step()
        requests = design.design_requests(self.plan, "obj-d1")
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0]["required_decision_shape"],
                         design.DESIGN_REQUEST_SHAPE)
        self.assertEqual(json.loads(requests[0]["constraints"]),
                         ["keep the schema additive"])
        self.assertEqual(policy.reasoner.calls, [])

    def test_the_planning_cycle_answers_the_request_and_completes_the_node(
            self):
        self._objective("obj-d2", "ENGINEER_ELEVATED")
        self._driver(_DesignPolicy()).step()
        request = design.design_requests(self.plan, "obj-d2")[0]
        self.assertTrue(request["engineering_decision_id"].startswith(
            "cycle:"))
        cycle_id = int(request["engineering_decision_id"].split(":")[1])
        recorded = json.loads(self.plan.conn.execute(
            "SELECT proposals FROM cycle_reasoning WHERE cycle_id = ?",
            (cycle_id,)).fetchone()["proposals"])
        self.assertEqual(request["content_sha256"], "sha256:" + hashlib.sha256(
            json.dumps(recorded, sort_keys=True, default=str)
            .encode("utf-8")).hexdigest())
        node = self.plan.orchestration_node(request["node_id"])
        self.assertEqual(node["status"], "COMPLETED")
        outputs = self.plan.outputs_for_node(node["node_id"])
        self.assertEqual([(o["output_kind"], o["engineering_decision_id"])
                          for o in outputs],
                         [("ENGINEERING_DECISION",
                           request["engineering_decision_id"])])

    def test_a_cycle_that_proposes_nothing_leaves_the_request_open(self):
        self._objective("obj-d3", "ENGINEER_ELEVATED")
        self._driver(_RecordingPolicy()).step()
        request = design.design_requests(self.plan, "obj-d3")[0]
        self.assertIsNone(request["adopted_utc"])
        self.assertEqual(self.plan.orchestration_node(
            request["node_id"])["status"], "EXECUTING")


class DesignConstraintTests(_Case):
    """The objective's frozen constraints reach Engineer.Planning by
    identity, every cycle."""

    def test_the_planner_is_shown_the_constraints_and_their_identity(self):
        constraints = ["keep the schema additive", "cite path:line"]
        self._objective("obj-c1", "ENGINEER_ELEVATED",
                        constraints=constraints)
        policy = _DesignPolicy()
        self._driver(policy).step()
        shown = [o for o in policy.views[0].objectives
                 if o["objective_id"] == "obj-c1"][0]
        identity = realization.constraint_set_sha256(constraints)
        self.assertEqual(shown["constraints_sha256"], identity)
        projected = [o for o in render_projection(policy.views[0])[
            "objectives"] if o["objective_id"] == "obj-c1"][0]
        self.assertEqual(projected["constraints"], constraints)
        self.assertEqual(projected["constraints_sha256"], identity)
        self.assertEqual(projected["realization"], "ENGINEER_ELEVATED")
        self.assertEqual(projected["design_request"]["request_id"],
                         design.design_requests(
                             self.plan, "obj-c1")[0]["engineering_request_id"])

    def test_each_cycle_records_the_constraint_identity_it_planned_from(
            self):
        constraints = ["keep the schema additive"]
        self._objective("obj-c2", "ENGINEER_ELEVATED",
                        constraints=constraints)
        self._driver(_DesignPolicy()).step()
        inputs = design.planning_inputs(self.plan, "obj-c2")
        self.assertEqual(len(inputs), 1)
        self.assertEqual(inputs[0]["constraints_sha256"],
                         realization.constraint_set_sha256(constraints))
        self.assertEqual(json.loads(inputs[0]["constraints_json"]),
                         constraints)
        self.assertEqual(inputs[0]["design_request_id"],
                         design.design_requests(
                             self.plan, "obj-c2")[0]["engineering_request_id"])

    def test_the_assessment_is_given_the_constraints_too(self):
        self._objective("obj-c3", "ENGINEER_ELEVATED",
                        constraints=["keep the schema additive"])
        policy = _DesignPolicy()
        self._driver(policy).step()
        unit = policy.assessed[0]["units"][0]
        self.assertIn("keep the schema additive", unit["constraints"])


class DesignAssessmentTests(_Case):
    """Each unit Engineer.Planning makes passes Engineer.Assessment before
    admission; staffing stays the Taskforce's."""

    def test_a_ready_unit_is_admitted_seeded_with_its_assessment(self):
        guidance = ("Read src/intelligence/proposals_util.py and report"
                    " every canonicalization rule with path:line.")
        self._objective("obj-a1", "ENGINEER_ELEVATED")
        self._driver(_DesignPolicy(guidance=guidance),
                     freeze_prompts=True).step()
        rows = design.unit_assessments(self.plan, "obj-a1")
        self.assertEqual([(r["verdict"], r["proposal_status"]) for r in rows],
                         [("READY", "ADMITTED")])
        self.assertEqual(rows[0]["seeded_guidance_sha256"],
                         design.sha_of_text(guidance))
        proposal = self.plan.proposal(rows[0]["proposal_id"])
        payload = json.loads(proposal["candidate"])
        self.assertTrue(prompts.frozen_specialist_prompt(
            payload, self.rt.store).startswith(guidance))
        self.assertIsNotNone(proposal["sequence_id"])

    def test_an_infeasible_unit_is_refused_and_the_engineer_told(self):
        self._objective("obj-a2", "ENGINEER_ELEVATED")
        self._driver(_DesignPolicy(verdict="INFEASIBLE")).step()
        rows = design.unit_assessments(self.plan, "obj-a2")
        self.assertEqual([(r["verdict"], r["proposal_status"]) for r in rows],
                         [("INFEASIBLE", "REJECTED")])
        refused = self.plan.proposal(rows[0]["proposal_id"])
        self.assertTrue(refused["note"].startswith("Engineer.Assessment:"))
        self.assertIn("no source names the identity", refused["note"])
        event = self.plan.conn.execute(
            "SELECT event_kind FROM workforce_events WHERE event_key = ?",
            ("proposal_refused:" + rows[0]["proposal_id"],)).fetchone()
        self.assertIsNotNone(event)
        admitted = [p for p in self.plan.proposals_by_status("ADMITTED")
                    if p["objective_id"] == "obj-a2"]
        self.assertEqual(admitted, [])

    def test_a_unit_awaiting_the_operator_is_not_admitted(self):
        self._objective("obj-a3", "ENGINEER_ELEVATED")
        self._driver(_DesignPolicy(verdict="NEEDS_OPERATOR")).step()
        rows = design.unit_assessments(self.plan, "obj-a3")
        self.assertEqual(rows[0]["verdict"], "NEEDS_OPERATOR")
        self.assertEqual(rows[0]["proposal_status"], "REJECTED")

    def test_the_assessment_names_no_execution_identity(self):
        self._objective("obj-a4", "ENGINEER_ELEVATED")
        policy = _DesignPolicy()
        self._driver(policy).step()
        view = policy.assessed[0]
        for unit in view["units"]:
            for key in _FORBIDDEN:
                self.assertNotIn(key, unit)
        bad, problem = validate_assessment(
            {"node_id": view["units"][0]["node_id"], "verdict": "READY",
             "guidance": "x", "specialist_id": "sp_1"},
            {view["units"][0]["node_id"]})
        self.assertIsNone(bad)
        self.assertIn("names no provider", problem)

    def test_an_objective_without_a_design_route_is_not_gated(self):
        # The Engineer-driven flow (no Coordinator decision) is unchanged.
        self.plan.add_objective("obj-a5", "Design the identity.", "operator",
                                instant(self.clock.now()))
        policy = _DesignPolicy(verdict="INFEASIBLE")
        self._driver(policy).step()
        self.assertEqual(policy.assessed, [])
        self.assertTrue([p for p in self.plan.proposals_by_status("ADMITTED")
                         if p["objective_id"] == "obj-a5"])

    def test_a_finding_of_engineer_owned_work_wakes_engineer_planning(self):
        self._objective("obj-a6", "ENGINEER_ELEVATED")
        policy = _DesignPolicy()
        self._driver(policy).step()
        sequence_id = design.unit_assessments(self.plan, "obj-a6")[0]
        sequence_id = self.plan.proposal(
            sequence_id["proposal_id"])["sequence_id"]
        finding_id = self._finding(sequence_id)
        views = len(policy.views)
        self.driver.step()
        self.assertGreater(len(policy.views), views)
        self.assertIn(finding_id, [f["finding_id"]
                                   for f in policy.views[-1].findings])
        row = self.plan.conn.execute(
            "SELECT consumed_in_cycle FROM findings WHERE finding_id = ?",
            (finding_id,)).fetchone()
        self.assertNotEqual(row["consumed_in_cycle"],
                            self.plan.orchestration_sentinel_cycle())


if __name__ == "__main__":
    unittest.main()
