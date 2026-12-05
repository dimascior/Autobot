"""Objective realization, declared and bound (work order 2026-12-02,
phase 4: OBJECTIVE_REALIZATION_BOUND).

One sentence per test. An objective declares how it is realized; the
Coordinator routes from that declaration alone, the same way every time;
a declaration it cannot route is held, never routed some other way; and
every realization path ends by itself.
"""

import hashlib
import json
import os
import tempfile
import types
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
)
from intelligence import closure, realization
from intelligence.cli import realization_problem
from intelligence.closure import run_outcome
from intelligence.coordinator import (
    CoordinatorService,
    DeclaredRealizationCoordinatorPolicy,
    DeterministicCoordinatorPolicy,
    OpusCoordinatorPolicy,
    PassthroughCoordinatorPolicy,
    ProductionCoordinatorPolicy,
)
from intelligence.deployment import resume_argv
from intelligence.runtime import AuthorityRuntime


class _Clock:
    def __init__(self):
        import datetime
        self._now = datetime.datetime(2026, 12, 2, 16, 0, 0)

    def now(self):
        return self._now


def _store():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    return PlanStore(path), path


class _Raising:
    """A reasoner that is never reachable."""

    def __call__(self, prompt):
        from intelligence.policy import ReasonerError
        raise ReasonerError("no model is reachable")


class _Store(unittest.TestCase):
    def setUp(self):
        self.store, self.path = _store()
        self.clock = _Clock()
        self.now = instant(self.clock.now())

    def tearDown(self):
        self.store.close()
        os.unlink(self.path)

    def _admit(self, objective_id, text, realization_mode=None,
               constraints=None, store=None, policy=None):
        store = store or self.store
        store.add_objective(objective_id, text, "operator", self.now,
                            constraints=constraints,
                            realization=realization_mode)
        service = CoordinatorService(
            store, policy or DeclaredRealizationCoordinatorPolicy(),
            self.clock)
        return service.admit_objective(objective_id, self.now)


class DeclaredRouteTests(_Store):
    """The route is the declaration's, whatever else the objective says."""

    def test_research_words_do_not_move_a_declared_engineer_objective(self):
        result = self._admit(
            "obj-1", "Research, investigate and survey the schema design,"
            " analyze and compare it, with an end-to-end benchmark",
            "ENGINEER_ELEVATED")
        self.assertEqual(result["decision"]["elevation_mode"],
                         "ENGINEER_ELEVATED")
        self.assertEqual(result["run"]["mode"], "ENGINEER_ELEVATED")
        self.assertEqual(result["decision"]["policy_id"],
                         "declared-realization/v1")

    def test_ten_design_constraints_do_not_move_a_declared_engineer_objective(
            self):
        result = self._admit(
            "obj-2", "Design the canonical identity", "ENGINEER_ELEVATED",
            constraints=["constraint %d" % i for i in range(10)])
        self.assertEqual(result["decision"]["elevation_mode"],
                         "ENGINEER_ELEVATED")
        self.assertEqual(realization.admission_findings(self.store, "obj-2"),
                         [])

    def test_simple_wording_does_not_move_a_declared_orchestrator_objective(
            self):
        result = self._admit("obj-3", "Fix the button color",
                             "ORCHESTRATOR_ELEVATED")
        self.assertEqual(result["decision"]["elevation_mode"],
                         "ORCHESTRATOR_ELEVATED")

    def test_constraints_on_a_route_without_a_design_planner_are_found(self):
        for mode in ("DIRECT", "ORCHESTRATOR_ELEVATED"):
            with self.subTest(mode=mode):
                oid = "obj-c-%s" % mode
                result = self._admit(oid, "Read the README", mode,
                                     constraints=["cite path:line"])
                self.assertEqual(result["decision"]["elevation_mode"], mode)
                findings = realization.admission_findings(self.store, oid)
                self.assertEqual(
                    [(f["kind"], f["consequence"]) for f in findings],
                    [(realization.CONSTRAINTS_WITHOUT_DESIGN_PLANNER,
                      realization.ROUTED_AS_DECLARED)])
                self.assertEqual(findings[0]["decision_id"],
                                 result["decision"]["decision_id"])


class DeterminismTests(_Store):
    """Equivalent frozen objectives get the same decision."""

    def test_the_same_frozen_objective_gets_the_same_decision(self):
        first = self._admit("obj-d", "Design it", "ENGINEER_ELEVATED",
                            constraints=["one", "two"])
        other, other_path = _store()
        try:
            # Another store, with other runs active: the organization is
            # observed, never part of the decision.
            for n in range(3):
                other.add_objective("busy-%d" % n, "x", "operator", self.now)
                CoordinatorService(other,
                                   DeterministicCoordinatorPolicy(
                                       mode="ORCHESTRATOR_ELEVATED"),
                                   self.clock).admit_objective(
                    "busy-%d" % n, self.now)
            second = self._admit("obj-d", "Design it", "ENGINEER_ELEVATED",
                                 constraints=["one", "two"], store=other)
            self.assertEqual(first["decision"]["decision_id"],
                             second["decision"]["decision_id"])
            self.assertEqual(first["decision"]["input_digest"],
                             second["decision"]["input_digest"])
            context = json.loads(realization.coordinator_inputs(
                other, "obj-d")[0]["context_json"])
            self.assertEqual(context["active_runs"], 3)
        finally:
            other.close()
            os.unlink(other_path)

    def test_admitting_again_returns_the_same_decision(self):
        first = self._admit("obj-a", "Design it", "ENGINEER_ELEVATED")
        again = CoordinatorService(
            self.store, DeclaredRealizationCoordinatorPolicy(),
            self.clock).admit_objective("obj-a", self.now)
        self.assertFalse(again["new"])
        self.assertEqual(again["decision"]["decision_id"],
                         first["decision"]["decision_id"])

    def test_a_reachable_or_unreachable_model_changes_no_route(self):
        # The production policy takes no reasoner into its decision.
        policy = AuthorityRuntime.production_coordinator_policy(
            None, reasoner=_Raising())
        self.assertIsInstance(policy, DeclaredRealizationCoordinatorPolicy)
        with_model = self._admit("obj-m", "Map the authority plane",
                                 "ORCHESTRATOR_ELEVATED", policy=policy)
        other, other_path = _store()
        try:
            without = self._admit(
                "obj-m", "Map the authority plane", "ORCHESTRATOR_ELEVATED",
                store=other,
                policy=AuthorityRuntime.production_coordinator_policy(None))
            self.assertEqual(with_model["decision"]["decision_id"],
                             without["decision"]["decision_id"])
        finally:
            other.close()
            os.unlink(other_path)

    def test_the_decision_digest_is_the_objectives_exact_frozen_fields(self):
        result = self._admit("obj-f", "Design it", "ENGINEER_ELEVATED",
                             constraints=["keep the schema additive"])
        row = realization.coordinator_inputs(self.store, "obj-f")[0]
        frozen = json.loads(row["input_json"])
        self.assertEqual(frozen["realization"], "ENGINEER_ELEVATED")
        self.assertEqual(frozen["constraints"], ["keep the schema additive"])
        self.assertEqual(frozen["constraints_sha256"],
                         realization.constraint_set_sha256(
                             ["keep the schema additive"]))
        self.assertEqual(frozen["authored_by"], "operator")
        self.assertIn("max_contracts", frozen["budget"])
        self.assertEqual(hashlib.sha256(
            row["input_json"].encode("utf-8")).hexdigest(),
            result["decision"]["input_digest"])
        self.assertEqual(row["decision_id"],
                         result["decision"]["decision_id"])
        self.assertNotIn("active_runs", frozen)


class HeldTests(_Store):
    """A declaration the Coordinator cannot route is held, not rerouted."""

    def test_an_undeclared_objective_is_held_with_no_decision_and_no_run(
            self):
        result = self._admit("obj-h", "Design the whole system")
        self.assertTrue(result["held"])
        self.assertTrue(result["recorded"])
        self.assertEqual(self.store.coordinator_decisions_for("obj-h"), [])
        self.assertEqual(self.store.active_orchestration_runs("obj-h"), [])
        self.assertEqual(realization.held_objectives(self.store), {"obj-h"})
        findings = realization.admission_findings(self.store, "obj-h")
        self.assertEqual([(f["kind"], f["consequence"]) for f in findings],
                         [(realization.UNDECLARED, realization.HELD)])
        again = CoordinatorService(
            self.store, DeclaredRealizationCoordinatorPolicy(),
            self.clock).admit_objective("obj-h", self.now)
        self.assertTrue(again["held"])
        self.assertFalse(again["recorded"])

    def test_an_unknown_mode_is_held(self):
        mode, findings = realization.validate(
            {"realization": "SOMETHING_ELSE", "constraints": []})
        self.assertIsNone(mode)
        self.assertEqual(findings[0]["kind"], realization.INVALID)


class FrozenObjectiveTests(_Store):
    """A declared objective is written once; a changed one is new."""

    def test_a_changed_declared_objective_is_refused_in_place(self):
        self.store.add_objective("obj-x", "Design it", "operator", self.now,
                                 constraints=["one"],
                                 realization="ENGINEER_ELEVATED")
        for change in ({"constraints": ["two"],
                        "realization": "ENGINEER_ELEVATED"},
                       {"constraints": ["one"],
                        "realization": "ORCHESTRATOR_ELEVATED"}):
            with self.subTest(change=change):
                with self.assertRaises(ValueError):
                    self.store.add_objective("obj-x", "Design it",
                                             "operator", self.now, **change)
        self.store.add_objective("obj-x", "Design it", "operator", self.now,
                                 constraints=["one"],
                                 realization="ENGINEER_ELEVATED")
        self.assertEqual(self.store.objective("obj-x")["constraints"],
                         json.dumps(["one"]))

    def test_an_unknown_mode_is_refused_when_the_objective_is_added(self):
        with self.assertRaises(ValueError):
            self.store.add_objective("obj-y", "x", "operator", self.now,
                                     realization="SOMEWHERE")

    def test_an_undeclared_objective_keeps_its_old_behavior(self):
        self.store.add_objective("obj-z", "first", "operator", self.now)
        self.store.add_objective("obj-z", "second", "operator", self.now)
        self.assertEqual(self.store.objective("obj-z")["text"], "first")


class KeywordPolicyTests(unittest.TestCase):
    def test_the_keyword_policy_counts_constraints_not_their_characters(self):
        objective = {"text": "fix the button",
                     "constraints": json.dumps(["one stated constraint"])}
        result = ProductionCoordinatorPolicy().evaluate(objective, {})
        self.assertNotIn("deep_dependencies", result["features"])


class _QuietTransport(FakeTransport):
    def collect(self, call_id):
        return None


class _RecordingPolicy(ChiefEngineerPolicy):
    def __init__(self, verdict=None):
        ChiefEngineerPolicy.__init__(self)
        self.objectives_seen = []
        self.verdict = verdict

    def plan(self, view):
        self.objectives_seen.append(
            [o["objective_id"] for o in view.objectives])
        return []

    def assess(self, view):
        if self.verdict is None:
            return ChiefEngineerPolicy.assess(self, view)
        return [dict({"node_id": u["node_id"]}, **self.verdict)
                for u in view["units"]]


class _DriverCase(unittest.TestCase):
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

    def _driver(self, policy, coordinator_policy):
        self.driver = ContinuousDriver(
            self.plan, self.rt.registry, self.rt.sequencer, self.rt.store,
            self.env, self.clock, policy, _QuietTransport(), None, self.pool,
            self.dir / "autobot.db", repo_path=self.repo,
            repository_context="realization test",
            coordinator_policy=coordinator_policy)
        return self.driver

    def _objective(self, objective_id, mode=None, constraints=None):
        self.plan.add_objective(objective_id, "Map the authority plane.",
                                "operator", instant(self.clock.now()),
                                constraints=constraints, realization=mode)


class DriverAdmissionTests(_DriverCase):
    def test_a_declaration_binds_whatever_policy_the_launch_was_given(self):
        self._objective("obj-dr", "ORCHESTRATOR_ELEVATED")
        policy = _RecordingPolicy()
        self._driver(policy, PassthroughCoordinatorPolicy()).step()
        decisions = self.plan.coordinator_decisions_for("obj-dr")
        self.assertEqual(len(decisions), 1)
        self.assertEqual(decisions[0]["policy_id"], "declared-realization/v1")
        self.assertEqual(decisions[0]["elevation_mode"],
                         "ORCHESTRATOR_ELEVATED")
        for seen in policy.objectives_seen:
            self.assertNotIn("obj-dr", seen)

    def test_a_held_objective_is_planned_by_nobody(self):
        self._objective("obj-held")
        policy = _RecordingPolicy()
        driver = self._driver(policy, DeclaredRealizationCoordinatorPolicy())
        report = driver.step()
        self.assertEqual(report["coordinator"]["held"][0]["objective_id"],
                         "obj-held")
        driver.step()
        self.assertEqual(self.plan.active_orchestration_runs("obj-held"), [])
        for seen in policy.objectives_seen:
            self.assertNotIn("obj-held", seen)

    def test_without_a_declaration_the_passthrough_flow_is_unchanged(self):
        self._objective("obj-legacy")
        policy = _RecordingPolicy()
        driver = self._driver(policy, PassthroughCoordinatorPolicy())
        driver.step()
        self.assertEqual(self.plan.coordinator_decisions_for("obj-legacy"),
                         [])
        self.assertTrue(any("obj-legacy" in seen
                            for seen in policy.objectives_seen))


class RunClosureTests(_DriverCase):
    """Every realization path ends by itself."""

    def _admitted(self, objective_id, mode):
        self._objective(objective_id, mode)
        now = instant(self.clock.now())
        service = CoordinatorService(
            self.plan, DeclaredRealizationCoordinatorPolicy(), self.clock)
        result = service.admit_objective(objective_id, now)
        node = service.create_initial_node(
            result["run"], self.plan.objective(objective_id), now)
        return result["run"], node

    def test_a_direct_run_completes_when_its_unit_is_done(self):
        run, node = self._admitted("obj-direct", "DIRECT")
        now = instant(self.clock.now())
        with self.plan.transaction() as cur:
            self.plan.update_node_status(cur, node["node_id"], "COMPLETED",
                                         now)
        driver = self._driver(_RecordingPolicy(),
                              PassthroughCoordinatorPolicy())
        closed = driver._close_realized_runs(now)
        self.assertEqual([(c["mode"], c["status"]) for c in closed],
                         [("DIRECT", "APPLIED")])
        self.assertEqual(self.plan.orchestration_run(
            run["orchestration_id"])["status"], "COMPLETED")
        self.assertEqual(self.plan.objective("obj-direct")["status"],
                         "COMPLETE")
        outcome = run_outcome(self.plan, run["orchestration_id"])
        self.assertEqual(outcome["fulfillment"], "FULFILLED")

    def test_a_run_whose_constraints_nobody_read_says_so(self):
        """D-TF-108: what the admission found, that no planner on the route
        reads the objective's design constraints, is in the record its
        fulfillment rests on."""
        for constraints in (["cite path:line"], None):
            with self.subTest(constraints=constraints):
                oid = "obj-read-%s" % bool(constraints)
                self._objective(oid, "DIRECT", constraints=constraints)
                now = instant(self.clock.now())
                service = CoordinatorService(
                    self.plan, DeclaredRealizationCoordinatorPolicy(),
                    self.clock)
                run = service.admit_objective(oid, now)["run"]
                record = closure.fulfillment_of(
                    self.plan, dict(run, objective_id=oid), [], [], [], [])
                self.assertEqual(record["fulfillment"], "FULFILLED")
                said = record["basis"].get("constraints_no_planner_read")
                if constraints:
                    self.assertIn("1 design constraint(s)", said[0])
                else:
                    self.assertIsNone(said)

    def test_a_direct_run_with_a_unit_not_done_stays_open(self):
        run, _node = self._admitted("obj-direct-open", "DIRECT")
        driver = self._driver(_RecordingPolicy(),
                              PassthroughCoordinatorPolicy())
        self.assertEqual(driver._close_realized_runs(
            instant(self.clock.now())), [])
        self.assertEqual(self.plan.orchestration_run(
            run["orchestration_id"])["status"], "ACTIVE")

    def test_the_end_state_takes_a_direct_run_nobody_can_move(self):
        # Before, the end state passed DIRECT runs over: a DIRECT unit that
        # could not move held its run open for good, unnamed.
        self._objective("obj-stuck", "DIRECT")
        driver = self._driver(
            _RecordingPolicy(verdict={"verdict": "NEEDS_OPERATOR",
                                      "operator_action": "grant it"}),
            PassthroughCoordinatorPolicy())
        driver.step()
        run = self.plan.active_orchestration_runs("obj-stuck")[0]
        node = self.plan.orchestration_nodes(run["orchestration_id"])[0]
        first = driver.end_state()
        self.assertEqual([e["orchestration_id"] for e in first
                          if e.get("asked")], [run["orchestration_id"]])
        driver.end_state()
        self.assertEqual(self.plan.orchestration_node(
            node["node_id"])["status"], "CANCELLED")

    def test_an_engineer_run_completes_with_its_objective(self):
        run, _node = self._admitted("obj-eng", "ENGINEER_ELEVATED")
        now = instant(self.clock.now())
        driver = self._driver(_RecordingPolicy(),
                              PassthroughCoordinatorPolicy())
        self.assertEqual(driver._close_realized_runs(now), [])
        self.plan.complete_objective("obj-eng", now)
        closed = driver._close_realized_runs(now)
        self.assertEqual([(c["mode"], c["status"]) for c in closed],
                         [("ENGINEER_ELEVATED", "APPLIED")])
        # Nothing of the Engineer's completed it: the record says so.
        outcome = run_outcome(self.plan, run["orchestration_id"])
        self.assertIsNone(outcome["basis"]["completed_by"])
        self.assertEqual(outcome["ended_by"], "the objective's closure, with"
                                              " no PROJECT_COMPLETE")

    def test_an_engineer_run_names_the_completion_that_ended_it(self):
        run, _node = self._admitted("obj-eng", "ENGINEER_ELEVATED")
        now = instant(self.clock.now())
        driver = self._driver(_RecordingPolicy(),
                              PassthroughCoordinatorPolicy())
        cycle = self.plan.open_cycle(now, 0, None)
        with self.plan.transaction() as cur:
            cur.execute(
                "INSERT INTO proposals (proposal_id, cycle_id, class,"
                " objective_id, status, rationale, body, snapshot_entries,"
                " created_utc) VALUES ('prop:done', ?, 'PROJECT_COMPLETE',"
                " 'obj-eng', 'APPLIED', 'done', '{}', 0, ?)", (cycle, now))
        self.plan.complete_objective("obj-eng", now)
        driver._close_realized_runs(now)
        outcome = run_outcome(self.plan, run["orchestration_id"])
        self.assertEqual((outcome["ended_by"],
                          outcome["basis"]["completed_by"]),
                         ("the Engineer's PROJECT_COMPLETE", "prop:done"))

    def test_an_engineer_run_whose_work_was_given_up_is_not_fulfilled(self):
        """Work the closure check counts as discharged but that was never
        done (ABANDONED, DELEGATION_REVOKED) is the run's retired work; the
        latest judgment of each reviewed record is named (phase 20
        review)."""
        from unittest import mock
        from intelligence import closure
        run, _node = self._admitted("obj-gone", "ENGINEER_ELEVATED")
        work = [{"sequence_id": "sq_done", "state": "COMPLETED"},
                {"sequence_id": "sq_gone", "state": "ABANDONED"},
                {"sequence_id": "sq_review", "state": "COMPLETED",
                 "reviews_record": "sha256:rec", "review_judgment": "ACCEPT"}]
        with mock.patch("intelligence.query.tasks", return_value=work):
            outcome = closure.engineer_run_outcome(self.plan, object(),
                                                   dict(run))
        self.assertEqual(outcome["fulfillment"],
                         closure.COMPLETED_WITH_RETIRED_UNITS)
        self.assertEqual(outcome["basis"]["retired"], ["sq_gone"])
        self.assertEqual(outcome["basis"]["review_judgments"],
                         [["sha256:rec", "ACCEPT"]])
        with mock.patch("intelligence.query.tasks",
                        return_value=work[:1] + work[2:]):
            self.assertEqual(closure.engineer_run_outcome(
                self.plan, object(), dict(run))["fulfillment"],
                closure.FULFILLED)


class CliTests(unittest.TestCase):
    def _args(self, **kw):
        base = {"objective": None, "realization": None, "coordinator": False}
        base.update(kw)
        return types.SimpleNamespace(**base)

    def test_a_realization_is_declared_only_with_a_new_objective(self):
        self.assertIsNotNone(realization_problem(
            self._args(realization="DIRECT")))

    def test_the_coordinator_needs_a_declared_realization(self):
        self.assertIsNotNone(realization_problem(
            self._args(objective="Do it", coordinator=True)))
        self.assertIsNone(realization_problem(
            self._args(objective="Do it", coordinator=True,
                       realization="ENGINEER_ELEVATED")))
        self.assertIsNone(realization_problem(self._args(objective="Do it")))

    def test_a_restart_drops_the_declaration_with_the_objective(self):
        argv = resume_argv(["engineer", "--objective", "Do it",
                            "--realization", "DIRECT", "--coordinator"],
                           python="py")
        self.assertEqual(argv, ["py", "-m", "intelligence.cli", "engineer",
                                "--coordinator"])


if __name__ == "__main__":
    unittest.main()
