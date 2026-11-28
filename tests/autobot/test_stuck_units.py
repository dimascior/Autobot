"""Units that cannot move on their own, and the Delegator's repairs.

Design addendum autobot-stuck-units-and-retention-design-20261127.md:
PROP-12 to PROP-17, approved as DEC-15 to DEC-20 and built on B16, with the
named-gaps rulings DEC-27 (OPEN-13) and DEC-28 (OPEN-14).

One sentence per test. A halt is driven on the fake transport: a session's
result lacks a witness its frozen contract requires, the receipt is
INCOMPLETE, and once its completion bound passes authority fails the
attempt (t-a13) and halts the sequence (t-s45). The live transport is never
broken to get there (design §19).
"""

import json
import tempfile
import unittest
from pathlib import Path

import support
from autobot.models import instant
from fake_transport import FakeTransport
from fake_verifier import FakeVerifierRunner, bound_receipt_bytes

from intelligence import ChiefEngineerPolicy, ContinuousDriver, PlanStore
from intelligence import SpecialistPool
from intelligence import outcomes as units
from intelligence.coordinator import DeterministicCoordinatorPolicy
from intelligence.engineer import assessment_request, unit_request
from intelligence.orchestrator import (
    OrchestrationApplicator,
    OrchestrationDecisionError,
    OrchestratorPlanningView,
    OrchestratorPolicy,
    OrchestratorService,
    validate_orchestration_decision,
)
from intelligence.orchestrator_policy import (
    ORCHESTRATOR_SYSTEM_PROMPT,
    _render_orchestrator_view,
)

OBJECTIVE = "obj-su"


class _Transport(FakeTransport):
    """Hands each collected session the next scripted result of its
    role."""

    def __init__(self):
        FakeTransport.__init__(self)
        self.scripts = {}

    def collect(self, call_id):
        queue = self.scripts.get(self.sessions[call_id]["record"]["role"])
        return queue.pop(0) if queue else None


class _PassRunner(FakeVerifierRunner):
    """Every registered assertion passes."""

    def __init__(self, sequencer=None):
        import platform
        FakeVerifierRunner.__init__(
            self, sequencer=sequencer,
            environment_overrides={
                "implementation": platform.python_implementation().lower(),
                "version": platform.python_version()})

    def run_assertion(self, assertion, registration, context):
        return "PASS", bound_receipt_bytes(
            self.sequencer, context["attempt_id"],
            assertion["assertion_id"], "PASS", context["environment"])


class _FailingRunner(_PassRunner):
    """Verification fails for the first ``failing`` attempts (every attempt
    when None), then passes."""

    def __init__(self, sequencer=None, failing=None):
        _PassRunner.__init__(self, sequencer)
        self.failing = failing
        self.attempts = []

    def run_assertion(self, assertion, registration, context):
        attempt = context["attempt_id"]
        if attempt not in self.attempts:
            self.attempts.append(attempt)
        fails = self.failing is None or \
            self.attempts.index(attempt) < self.failing
        outcome = "FAIL" if fails else "PASS"
        return outcome, bound_receipt_bytes(
            self.sequencer, attempt, assertion["assertion_id"], outcome,
            context["environment"])


def _result(artifact=b"research output\n", governed=True):
    """A session's scripted result. Without ``governed`` it lacks the
    command governance decisions (obj-12) its contract requires, so its
    receipt is INCOMPLETE."""
    witnesses = [("obj-11", "autoswarm",
                  json.dumps({"prompt": support.VA_INPUT},
                             sort_keys=True).encode("utf-8"))]
    if governed:
        witnesses.append(("obj-12", "helios", b"command governance log\n"))
    witnesses.append(("obj-13", "agent_clis", b"session transcript\n"))
    return {"witness_files": witnesses, "outcome": "success",
            "artifact_bytes": artifact, "findings": []}


def _review(verdict="EXAMINED", judgment="ACCEPT"):
    """A review's scripted result: its examined line and, unless
    ``judgment`` is None, its judgment line (DEC-25)."""
    text = "The review of the unit.\n\nAUTOBOT_REVIEW: %s\n" % verdict
    if judgment:
        text += "AUTOBOT_REVIEW_JUDGMENT: %s\n" % judgment
    return _result(text.encode("utf-8"))


def _unit(key, description, capability="research", role="investigator"):
    return {"class": "CREATE_NODE", "node_key": key, "title": key,
            "work_profile": "RESEARCH", "realization_kind": "TASK_CONTRACT",
            "capability": capability, "organizational_role": role,
            "description": description}


def _edge(source, target):
    return {"class": "ADD_EDGE", "source_node": source,
            "target_node": target, "dependency_kind": "ACCEPTED_ARTIFACT"}


def _review_of(key, reviewed):
    return {"class": "REQUEST_REVIEW", "node_key": key, "review_of": reviewed,
            "title": "Review of %s" % reviewed,
            "description": "Check each claim of %s against its source."
                           % reviewed}


class _Engineer(ChiefEngineerPolicy):
    """Plans nothing (the Engineer never plans a routed objective) and
    assesses each unit by the standing rule."""

    def plan(self, view):
        return []


class _Verdicts(_Engineer):
    """Assesses every unit with one scripted verdict."""

    def __init__(self, verdict, **fields):
        _Engineer.__init__(self)
        self.verdict = verdict
        self.fields = fields

    def assess(self, view):
        return [dict({"node_id": u["node_id"], "verdict": self.verdict},
                     **self.fields) for u in view["units"]]


class _Delegator(OrchestratorPolicy):
    """A scripted Delegator: the run's units when it has none, then what
    ``answer`` says for each view. Its answers are recorded, empty ones
    too, as the production Delegator's are (I-9)."""

    policy_id = "scripted-delegator/v1"
    lenient_validation = True
    records_empty_answers = True

    def __init__(self, decisions, answer=None):
        self.decisions = list(decisions)
        self.answer = answer
        self.views = []

    def interpret(self, view):
        self.views.append(view)
        if not view.nodes:
            return list(self.decisions)
        return list(self.answer(view) if self.answer else [])

    def asked_about(self, kind):
        return [v for v in self.views
                if any(o["outcome"] == kind for o in v.unit_outcomes)]


def _complete_when_done(view):
    """COMPLETE_RUN once every unit is done or retired."""
    if view.nodes and all(n.get("status") in ("COMPLETED", "CANCELLED")
                          for n in view.nodes):
        return [{"class": "COMPLETE_RUN",
                 "orchestration_id": view.runs[0]["orchestration_id"],
                 "rationale": "every unit is done or retired"}]
    return []


def _repair(cls, kind="O7"):
    """Answer ``cls`` for every unit whose outcome permits it, then
    complete the run once everything is done."""
    def answer(view):
        for outcome in view.unit_outcomes:
            if outcome["outcome"] == kind and cls in outcome["permits"]:
                return [{"class": cls, "node_key": outcome["node_key"],
                         "rationale": "the evidence pipeline lost a witness"}]
        return _complete_when_done(view)
    return answer


class _Case(unittest.TestCase):
    """A bound authority plane, a plan store, the fake transport and a
    driver with the Coordinator routing to the Delegator."""

    pairs = (("research", "investigator"), ("verification", "reviewer"),
             ("documentation", "builder"), ("architecture", "builder"))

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
        for capability, role in self.pairs:
            # One specialist per pair: a reviewer is independent of the
            # authors of the work it reviews (D-TF-15).
            self.pool.register(capability, role, "fake",
                               handle="%s-%s" % (capability, role))
        self.plan = PlanStore(self.dir / "intelligence.db")
        self.transport = _Transport()
        self.driver = None

    def tearDown(self):
        if self.driver is not None:
            self.driver.close()
        self.plan.close()
        self.rt.db.close()
        self.tmp.cleanup()

    def _drive(self, delegator, scripts, halt=True, budget=None,
               runner=None, engineer=None):
        """Run the objective until it is stable; with ``halt``, let the
        evidence window pass and run it again."""
        self.transport.scripts = scripts
        now = instant(self.clock.now())
        self.plan.add_objective(OBJECTIVE, "Map the authority plane.",
                                "operator", now)
        if budget:
            self.plan.set_budget(OBJECTIVE, now, **budget)
        runner = runner or _PassRunner()
        runner.sequencer = self.rt.sequencer
        self.driver = ContinuousDriver(
            self.plan, self.rt.registry, self.rt.sequencer, self.rt.store,
            self.env, self.clock, engineer or _Engineer(), self.transport,
            runner, self.pool,
            self.dir / "autobot.db", repo_path=self.repo,
            repository_context="stuck units test",
            coordinator_policy=DeterministicCoordinatorPolicy(
                mode="ORCHESTRATOR_ELEVATED"),
            orchestrator_policy=delegator)
        self.driver.run_until_stable(max_steps=64)
        if halt:
            self._pass_the_window()
        return delegator

    def _pass_the_window(self):
        self.clock.advance(3601)
        self.driver.run_until_stable(max_steps=64)

    def _run(self):
        return dict(self.plan.conn.execute(
            "SELECT * FROM orchestration_runs WHERE objective_id = ?",
            (OBJECTIVE,)).fetchone())

    def _nodes(self):
        return {n["node_key"]: n for n in
                self.plan.orchestration_nodes(self._run()["orchestration_id"])}

    def _bindings(self, key):
        return [dict(r) for r in self.plan.conn.execute(
            "SELECT * FROM orchestration_authority_bindings WHERE node_id = ?"
            " ORDER BY binding_ordinal",
            (self._nodes()[key]["node_id"],)).fetchall()]

    def _state(self, sequence_id):
        return self.driver.ro.execute(
            "SELECT state FROM sequences WHERE sequence_id = ?",
            (sequence_id,)).fetchone()["state"]

    def _payload(self, binding):
        return json.loads(self.plan.proposal(
            binding["proposal_id"])["candidate"])

    def _outcomes(self):
        return {o["node_key"]: o for o in units.derive_outcomes(
            self.plan, self.driver.ro, self._nodes().values(),
            self.rt.store)}

    def _applied(self, cls):
        """Every applied result of ``cls`` the driver persisted."""
        out = []
        for row in self.plan.conn.execute(
                "SELECT application_results FROM orchestration_reasoning"
                " WHERE application_results IS NOT NULL"
                " ORDER BY orchestration_cycle_id").fetchall():
            out.extend(r for r in json.loads(row["application_results"])
                       if r.get("class") == cls)
        return out

    def _snapshot(self):
        """Each unit's status and its bindings' sequence states, for a
        failing assertion's message."""
        out = {}
        for key, node in self._nodes().items():
            out[key] = (node["status"], [
                (b["binding_ordinal"], b["status"],
                 self._state(b["sequence_id"]) if b["sequence_id"] else None)
                for b in self._bindings(key)])
        out["run"] = self._run()["status"]
        out["completions"] = self._applied("COMPLETE_RUN")
        out["in_flight"] = self.driver.taskforce.in_flight()
        return out

    def _apply(self, decision):
        run = self._run()
        return OrchestrationApplicator(
            self.plan, orchestration_id=run["orchestration_id"],
            ro=self.driver.ro, store=self.rt.store).apply(
                [decision], instant(self.clock.now()))[0]


_CATALOG = [_unit("catalog", "Read the catalog."),
            _review_of("catalog-review", "catalog")]


class UnitOutcomeTests(_Case):
    """DEC-15 and I-15, I-16: a unit that cannot move is an outcome shown
    to the Delegator with its reason and the decisions it permits, and a
    change asks the Delegator exactly once."""

    def test_an_incomplete_halt_names_the_missing_evidence(self):
        self._drive(_Delegator(_CATALOG),
                    {"investigator": [_result(governed=False)]})
        catalog = self._outcomes()["catalog"]
        self.assertEqual(catalog["outcome"], "O7")
        self.assertIn("command governance decisions (obj-12)",
                      catalog["reason"])
        self.assertEqual(catalog["permits"], [
            units.RETRY_UNIT, units.REVISE_UNIT, units.RETIRE_UNIT])
        self.assertIsNone(catalog["yours"])

    def test_the_review_waits_behind_the_halted_unit(self):
        self._drive(_Delegator(_CATALOG),
                    {"investigator": [_result(governed=False)]})
        review = self._outcomes()["catalog-review"]
        self.assertEqual(review["outcome"], "O11")
        self.assertEqual(review["permits"], [])
        self.assertIn("catalog", review["reason"])

    def test_inside_its_window_the_unit_waits_for_its_evidence(self):
        self._drive(_Delegator(_CATALOG),
                    {"investigator": [_result(governed=False)]}, halt=False)
        catalog = self._outcomes()["catalog"]
        self.assertEqual(catalog["outcome"], "O6")
        self.assertEqual(catalog["permits"], [])

    def test_the_delegator_sees_the_halt(self):
        delegator = self._drive(_Delegator(_CATALOG),
                                {"investigator": [_result(governed=False)]})
        self.assertTrue(delegator.asked_about("O7"),
                        "the Delegator was shown the halt")

    def test_an_unchanged_halt_is_asked_about_once(self):
        delegator = self._drive(_Delegator(_CATALOG),
                                {"investigator": [_result(governed=False)]})
        self.driver.run_until_stable(max_steps=64)
        self.clock.advance(600)
        self.driver.run_until_stable(max_steps=64)
        self.assertEqual(len(delegator.asked_about("O7")), 1)

    def test_the_closing_report_lists_the_stuck_units(self):
        self._drive(_Delegator(_CATALOG),
                    {"investigator": [_result(governed=False)]})
        stuck = {u["node_key"]: u for u in self.driver.stuck_units()}
        self.assertEqual(stuck["catalog"]["outcome"], "O7")
        self.assertEqual(stuck["catalog"]["objective_id"], OBJECTIVE)


class RetryTests(_Case):
    """DEC-16, DEC-17, DEC-18: a retry of an evidence-incomplete halt runs
    the same contract as a new sequence, re-binds its blocked review, and
    the run completes (I-18, I-19, I-21, I-24, DEC-28)."""

    def _retry(self, **kwargs):
        return self._drive(
            _Delegator(_CATALOG, _repair(units.RETRY_UNIT)),
            {"investigator": [_result(governed=False), _result()],
             "reviewer": [_review()]}, **kwargs)

    def test_a_retry_runs_the_same_contract_as_a_new_sequence(self):
        self._retry()
        first, second = self._bindings("catalog")
        self.assertEqual(first["status"], "FAILED")
        self.assertEqual(self._state(first["sequence_id"]), "HALTED")
        self.assertEqual(second["binding_ordinal"], 2)
        self.assertNotEqual(second["sequence_id"], first["sequence_id"])
        self.assertEqual(second["contract_digest"], first["contract_digest"])
        self.assertTrue(self._payload(second)["force_new_sequence"])
        self.assertEqual(self._state(second["sequence_id"]), "COMPLETED")

    def test_the_blocked_review_is_rebound_to_the_new_record(self):
        self._retry()
        old, new = self._bindings("catalog-review")
        self.assertEqual(old["status"], "SUPERSEDED")
        self.assertEqual(self._state(old["sequence_id"]), "BLOCKED")
        reviewed = self._bindings("catalog")[1]
        body = json.loads(self.plan.proposal(new["proposal_id"])["body"])
        self.assertEqual(body["review_of"]["record_hash"],
                         reviewed["record_hash"])

    def test_a_retry_counts_against_the_repairs_budget(self):
        self._retry()
        self.assertEqual(self.plan.budget_usage(OBJECTIVE)["repairs"], 1)

    def test_the_run_completes_and_names_what_it_left_in_the_ledger(self):
        self._retry()
        self.assertEqual(self._run()["status"], "COMPLETED",
                         self._snapshot())
        self.assertEqual(self.plan.objective(OBJECTIVE)["status"],
                         "COMPLETE")
        completion = self._applied("COMPLETE_RUN")[-1]
        self.assertEqual(completion["status"], "APPLIED")
        left = {(l["node_key"], l["state"])
                for l in completion["left_in_ledger"]}
        self.assertEqual(left, {("catalog", "HALTED"),
                                ("catalog-review", "BLOCKED")})

    def test_a_second_incomplete_halt_is_a_new_problem_to_diagnose(self):
        # DEC-33 and DEC-35 supersede DEC-19: a second halt is not yours.
        # It is a new engineering problem, diagnosed again, and the unit
        # may run again within the repairs budget (I-24).
        from intelligence import problems
        self._drive(_Delegator(_CATALOG, _repair(units.RETRY_UNIT)),
                    {"investigator": [_result(governed=False),
                                      _result(governed=False), _result()],
                     "reviewer": [_review()]})
        self._pass_the_window()
        retries = units.unit_decisions(self.plan,
                                       classes=(units.RETRY_UNIT,))
        self.assertEqual(len(retries), 2, self._snapshot())
        filed = problems.run_problems(self.plan, self.driver.ro,
                                      self._run()["orchestration_id"])
        self.assertEqual(len(filed), 2)
        self.assertEqual({p["verdict"] for p in filed}, {"TRANSIENT"})
        self.assertEqual(self._run()["status"], "COMPLETED", self._snapshot())

    def test_without_repairs_left_the_retry_is_refused_and_shown(self):
        delegator = self._drive(
            _Delegator(_CATALOG, _repair(units.RETRY_UNIT)),
            {"investigator": [_result(governed=False)]},
            budget={"max_repairs": 0})
        refused = self._applied(units.RETRY_UNIT)
        self.assertEqual(refused[0]["status"], "REFUSED")
        self.assertIn("repairs budget is spent", refused[0]["reason"])
        shown = [v.refusals for v in delegator.views if v.refusals]
        self.assertTrue(shown, "the next view shows the refusal")
        self.assertIn("repairs budget is spent", shown[-1][0]["reason"])
        self.assertEqual(self._bindings("catalog")[0]["status"], "BOUND")


class RepairWordTests(_Case):
    """O4 and O10: a unit whose verification failed is returned to READY by
    authority (t-s11) and waits for a word; the Delegator's RETRY_UNIT is
    that word, the same AUTHORIZED seat a REPAIR_TASK writes (DEC-17).
    Failing again after its frozen repairs, it halts (t-s12)."""

    def test_a_failed_verification_waits_for_a_repair_word(self):
        self._drive(_Delegator([_unit("catalog", "Read the catalog.")]),
                    {"investigator": [_result(), _result()]}, halt=False,
                    runner=_FailingRunner(failing=1))
        catalog = self._outcomes()["catalog"]
        self.assertEqual(catalog["outcome"], "O4")
        self.assertIn("failed verification", catalog["reason"])
        self.assertIn(units.RETRY_UNIT, catalog["permits"])

    def test_a_retry_of_the_same_sequence_is_an_authorized_seat(self):
        self._drive(_Delegator([_unit("catalog", "Read the catalog.")],
                               _repair(units.RETRY_UNIT, kind="O4")),
                    {"investigator": [_result(), _result()]}, halt=False,
                    runner=_FailingRunner(failing=1))
        (binding,) = self._bindings("catalog")
        self.assertEqual(self._state(binding["sequence_id"]), "COMPLETED")
        (retry,) = units.unit_decisions(self.plan, classes=(
            units.RETRY_UNIT,))
        seat = self.plan.conn.execute(
            "SELECT * FROM seats WHERE authorized_by_proposal = ?",
            (retry["proposal_id"],)).fetchone()
        self.assertIsNotNone(seat, "the retry is the next attempt's word")
        self.assertEqual(seat["sequence_id"], binding["sequence_id"])

    def test_failing_after_its_repairs_permits_a_revision_or_retirement(self):
        self._drive(_Delegator([_unit("catalog", "Read the catalog.")],
                               _repair(units.RETRY_UNIT, kind="O4")),
                    {"investigator": [_result(), _result()]}, halt=False,
                    runner=_FailingRunner())
        catalog = self._outcomes()["catalog"]
        self.assertEqual(catalog["outcome"], "O10")
        self.assertEqual(catalog["permits"],
                         [units.REVISE_UNIT, units.RETIRE_UNIT])


class _Instruction(_Engineer):
    """Diagnoses every engineering problem as the unit's instruction's
    (DEC-31): the Delegator may then revise the unit (DEC-33)."""

    def diagnose(self, view):
        return [{"problem_id": p["problem_id"], "verdict": "INSTRUCTION",
                 "diagnosis": "the instruction named no log to read",
                 "instruction_issue": "it reads the catalog, not its digest"}
                for p in view["problems"]]


class ReviseTests(_Case):
    """DEC-16, DEC-17: a revision is a new instruction for the same unit,
    re-assessed by the Engineer and admitted as its next binding. Since
    DEC-33 it applies once the Engineer found the instruction the cause."""

    def test_a_revision_is_reassessed_and_admitted_as_the_next_binding(self):
        def revise(view):
            for outcome in view.unit_outcomes:
                if outcome["outcome"] == "O7":
                    return [{"class": units.REVISE_UNIT,
                             "node_key": outcome["node_key"],
                             "description": "Read the catalog's digest.",
                             "rationale": "the first reading lost its log"}]
            return []
        self._drive(_Delegator([_unit("catalog", "Read the catalog.")],
                               revise),
                    {"investigator": [_result(governed=False), _result()]},
                    engineer=_Instruction())
        catalog = self._nodes()["catalog"]
        self.assertEqual(catalog["description"], "Read the catalog's digest.")
        first, second = self._bindings("catalog")
        self.assertEqual(first["status"], "FAILED")
        self.assertNotEqual(second["contract_digest"],
                            first["contract_digest"])
        self.assertEqual(self._state(second["sequence_id"]), "COMPLETED")
        self.assertIsNotNone(self.plan.engineering_request(unit_request(
            self.plan, catalog)["request_id"])["adopted_utc"])


class AssessmentOutcomeTests(_Case):
    """O13 and O14: an Engineer's INFEASIBLE goes back to the Delegator,
    and so, since DEC-35, does a NEEDS_OPERATOR: nothing waits for it."""

    def test_an_infeasible_unit_permits_a_revision_or_retirement(self):
        self._drive(_Delegator([_unit("catalog", "Read the catalog.")]),
                    {}, halt=False, engineer=_Verdicts(
                        "INFEASIBLE", reason="no source holds it"))
        catalog = self._outcomes()["catalog"]
        self.assertEqual(catalog["outcome"], "O13")
        self.assertEqual(catalog["reason"], "no source holds it")
        self.assertEqual(catalog["permits"],
                         [units.REVISE_UNIT, units.RETIRE_UNIT])

    def test_a_unit_that_needs_the_operator_is_revised_or_retired(self):
        self._drive(_Delegator([_unit("catalog", "Read the catalog.")]),
                    {}, halt=False, engineer=_Verdicts(
                        "NEEDS_OPERATOR", operator_action="grant the catalog"))
        catalog = self._outcomes()["catalog"]
        self.assertEqual(catalog["outcome"], "O14")
        self.assertEqual(catalog["reason"], "grant the catalog")
        self.assertIsNone(catalog["yours"])
        self.assertEqual(catalog["permits"],
                         [units.REVISE_UNIT, units.RETIRE_UNIT])


class UnexaminedReviewTests(_Case):
    """O12: research no review examined, with nothing pending to cover it,
    permits another review or its retirement."""

    def test_a_review_that_examined_nothing_permits_another_review(self):
        self._drive(_Delegator(_CATALOG),
                    {"investigator": [_result()],
                     "reviewer": [_review("NOT_EXAMINED")]}, halt=False)
        catalog = self._outcomes()["catalog"]
        self.assertEqual(catalog["outcome"], "O12")
        self.assertIn("catalog-review said NOT_EXAMINED", catalog["reason"])
        self.assertEqual(catalog["permits"],
                         [units.REQUEST_REVIEW, units.RETIRE_UNIT])


class RetireTests(_Case):
    """DEC-16, DEC-18, DEC-20, DEC-27: a retired unit takes its review
    with it, its other dependents are re-assessed without it, and the run
    completes naming what it gave up."""

    def test_a_retired_unit_takes_its_review_with_it(self):
        self._drive(_Delegator(_CATALOG, _repair(units.RETIRE_UNIT)),
                    {"investigator": [_result(governed=False)]})
        nodes = self._nodes()
        self.assertEqual(nodes["catalog"]["status"], "CANCELLED")
        self.assertEqual(nodes["catalog-review"]["status"], "CANCELLED")

    def test_the_run_completes_naming_the_retired_units(self):
        self._drive(_Delegator(_CATALOG, _repair(units.RETIRE_UNIT)),
                    {"investigator": [_result(governed=False)]})
        self.assertEqual(self._run()["status"], "COMPLETED")
        completion = self._applied("COMPLETE_RUN")[-1]
        retired = {u["node_key"]: u["reason"]
                   for u in completion["retired_units"]}
        self.assertEqual(retired["catalog"],
                         "the evidence pipeline lost a witness")
        self.assertIn("retired with catalog", retired["catalog-review"])
        self.assertEqual(self.plan.objective(OBJECTIVE)["status"],
                         "COMPLETE")

    def test_a_dependent_that_lost_an_input_is_reassessed_without_it(self):
        self._drive(_Delegator(
            [_unit("catalog", "Read the catalog."),
             _unit("ledger", "Read the ledger.", "documentation", "builder"),
             _unit("synthesis", "Combine the catalog and the ledger.",
                   "architecture", "builder"),
             _edge("catalog", "synthesis"), _edge("ledger", "synthesis")],
            _repair(units.RETIRE_UNIT)),
            {"investigator": [_result(governed=False)],
             "builder": [_result(b"ledger\n"), _result(b"synthesis\n")]})
        synthesis = self._nodes()["synthesis"]
        request = unit_request(self.plan, synthesis)
        self.assertNotEqual(request["request_id"],
                            assessment_request(synthesis)["request_id"])
        self.assertIsNotNone(self.plan.engineering_request(
            request["request_id"])["adopted_utc"])
        self.assertEqual([i["node_key"] for i in request["accepted_inputs"]],
                         ["ledger"])
        current = self._bindings("synthesis")[-1]
        targets = [e["target"] for e in self._payload(current)["predecessors"]]
        self.assertEqual(targets, [self._bindings("ledger")[0]["record_hash"]])


class CoverageTests(_Case):
    """DEC-20 with I-14: a unit whose own review examined nothing is
    covered by the examined review of the unit that consumes it, and the
    objective's closure follows the run's rule."""

    def test_a_unit_covered_through_its_consumer_lets_the_run_complete(self):
        self._drive(_Delegator(
            [_unit("catalog", "Read the catalog."),
             _unit("synthesis", "Combine the catalog findings.",
                   "architecture", "builder"),
             _edge("catalog", "synthesis"),
             _review_of("catalog-review", "catalog"),
             _review_of("synthesis-review", "synthesis")],
            _complete_when_done),
            {"investigator": [_result()],
             "builder": [_result(b"synthesis\n")],
             "reviewer": [_review("NOT_EXAMINED"), _review("EXAMINED")]},
            halt=False)
        completions = self._applied("COMPLETE_RUN")
        self.assertTrue(completions, self._snapshot())
        completion = completions[-1]
        self.assertEqual(completion["status"], "APPLIED", completion)
        self.assertEqual(self._run()["status"], "COMPLETED")


class _StagingTransport(_Transport):
    """Records the native session arguments staged for each call."""

    def __init__(self):
        _Transport.__init__(self)
        self.staged = {}

    def stage_session(self, call_id, provider_args=(), effort=None,
                      provider=None):
        self.staged[call_id] = list(provider_args)


class GovernedReadToolLaunchTests(_Case):
    """D-TF-40 on Claude Code, driven: a read-only unit staffed on a Claude
    Code specialist launches with its own file-reading tools switched off.
    The assignment records the route as configured; the switch is derived
    at each launch from the provider and the frozen record, so a relaunch
    repeats it."""

    switched_off = "--disallowedTools=Read,Glob,Grep"

    def setUp(self):
        _Case.setUp(self)
        self.pool = SpecialistPool()
        self.pool.register("research", "investigator", "claude-code",
                           handle="research-claude",
                           provider_args=("--dangerously-skip-permissions",))
        self.transport = _StagingTransport()

    def test_the_session_launches_with_its_file_tools_switched_off(self):
        self._drive(_Delegator([_unit("catalog", "Read the catalog.")]),
                    {"investigator": [_result()]}, halt=False)
        self.assertTrue(self.transport.staged, "a session was staged")
        for args in self.transport.staged.values():
            self.assertEqual(args, ["--dangerously-skip-permissions",
                                    self.switched_off])
        routes = [json.loads(r["execution"])["route"]
                  for r in self.plan.conn.execute(
                      "SELECT execution FROM project_assignments"
                      " WHERE provider = 'claude-code'").fetchall()]
        self.assertTrue(routes, "the assignment recorded its route")
        for route in routes:
            self.assertEqual(route["provider_args"],
                             ["--dangerously-skip-permissions"])


class RefusalPolicyTests(unittest.TestCase):
    """DEC-33 and DEC-37 (superseding DEC-19 and I-20): which halts the
    Delegator may handle, by the state of their engineering problem."""

    node = {"node_id": "nd_a", "node_key": "catalog"}

    def _stuck(self, kind, permits, yours=None):
        return {"node_id": "nd_a", "node_key": "catalog", "outcome": kind,
                "label": units.LABELS[kind], "reason": "r",
                "permits": list(permits), "yours": yours}

    def test_an_integrity_halt_waits_for_its_diagnosis_then_re_runs_once(
            self):
        from intelligence import problems
        outcome = self._stuck("O8", problems.permits_for(
            "O8", problems.ASKED))
        why = units.refusal(units.RETRY_UNIT, self.node, outcome)
        self.assertIn("does not permit RETRY_UNIT", why)
        self.assertNotIn("yours", why)
        self.assertIsNone(units.refusal(units.RETIRE_UNIT, self.node,
                                        outcome))
        self.assertIn(units.RETRY_UNIT, problems.permits_for(
            "O8", problems.TRANSIENT))
        self.assertNotIn(units.RETRY_UNIT, problems.permits_for(
            "O8", problems.TRANSIENT, integrity_retried=True))

    def test_spent_repairs_permit_a_revision_or_a_retirement(self):
        outcome = self._stuck("O10", [units.REVISE_UNIT,
                                      units.RETIRE_UNIT])
        self.assertIsNotNone(units.refusal(units.RETRY_UNIT, self.node,
                                           outcome))
        self.assertIsNone(units.refusal(units.REVISE_UNIT, self.node,
                                        outcome, repairs_headroom=1))

    def test_a_unit_that_is_not_stuck_takes_no_repair(self):
        why = units.refusal(units.RETIRE_UNIT, self.node, None)
        self.assertIn("is not stuck", why)

    def test_a_repair_needs_the_budget_a_retirement_does_not(self):
        outcome = self._stuck("O7", [units.RETRY_UNIT, units.REVISE_UNIT,
                                     units.RETIRE_UNIT])
        self.assertIn("budget", units.refusal(
            units.RETRY_UNIT, self.node, outcome, repairs_headroom=0))
        self.assertIsNone(units.refusal(
            units.RETIRE_UNIT, self.node, outcome, repairs_headroom=0))


class DelegatorInputTests(unittest.TestCase):
    """DEC-15, DEC-16: the Delegator is taught the three decisions, sees
    each stuck unit and is asked once per change (I-16)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = support.manual_clock()
        self.plan = PlanStore(Path(self.tmp.name) / "intelligence.db")

    def tearDown(self):
        self.plan.close()
        self.tmp.cleanup()

    def _stuck(self, kind="O7", reason="evidence incomplete",
               permits=(units.RETRY_UNIT, units.REVISE_UNIT,
                        units.RETIRE_UNIT)):
        return {"node_id": "nd_a", "node_key": "catalog", "outcome": kind,
                "label": units.LABELS[kind], "reason": reason,
                "since": "2026-11-28T00:00:00.000Z",
                "permits": list(permits), "yours": None}

    def _asks(self, *outcome_sets):
        calls = []

        class Policy(OrchestratorPolicy):
            policy_id = "counting/v1"
            records_empty_answers = True

            def interpret(self, view):
                calls.append(view)
                return []

        service = OrchestratorService(self.plan, Policy(), self.clock)
        objective = {"objective_id": "obj-d", "status": "ACTIVE"}
        for outcomes in outcome_sets:
            service.run_cycle(objectives=[objective], projects=[],
                              taskforce_state={}, nodes=[],
                              unit_outcomes=outcomes)
        return len(calls)

    def test_the_prompt_teaches_the_three_repairs(self):
        for cls in units.UNIT_DECISION_CLASSES:
            self.assertIn(cls, ORCHESTRATOR_SYSTEM_PROMPT)

    def test_a_stuck_unit_is_rendered_with_what_it_permits(self):
        text = _render_orchestrator_view(OrchestratorPlanningView(
            objectives=[], projects=[], taskforce_state={},
            unit_outcomes=[self._stuck()]))
        self.assertIn("Units that cannot move on their own", text)
        self.assertIn("catalog (O7)", text)
        self.assertIn("you may decide: RETRY_UNIT, REVISE_UNIT, RETIRE_UNIT",
                      text)

    def test_the_same_outcome_is_asked_about_once(self):
        self.assertEqual(self._asks([self._stuck()], [self._stuck()]), 1)

    def test_a_changed_outcome_asks_again(self):
        self.assertEqual(self._asks(
            [self._stuck()], [self._stuck(reason="another reason")]), 2)

    def test_an_outcome_that_permits_nothing_leaves_the_digest_as_it_was(self):
        self.assertEqual(self._asks(
            [], [self._stuck("O11", "waits", permits=())]), 1)

    def test_a_repair_names_its_unit(self):
        with self.assertRaises(OrchestrationDecisionError):
            validate_orchestration_decision({"class": units.RETRY_UNIT})

    def test_a_revision_states_its_new_instruction(self):
        with self.assertRaises(OrchestrationDecisionError):
            validate_orchestration_decision(
                {"class": units.REVISE_UNIT, "node_key": "catalog"})


if __name__ == "__main__":
    unittest.main()
