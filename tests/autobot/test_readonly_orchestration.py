"""Governed read-only orchestration (design draft 2026-11-27).

One sentence per test. Step 1: read-only work reads through governed
commands, so it is governed (DEC-2); RESEARCH work is witnessed by its
session transcript as well and states its conclusions as claims bound to
what it read (DEC-5, DEC-6).
"""

import datetime
import json
import sqlite3
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import support
from autobot.models import instant
from autobot.registry import SCHEMAS_DIR
from contract_library import content_address, load_schemas, validate_payload
from fake_transport import FakeTransport

from intelligence import (
    ChiefEngineerPolicy,
    ContinuousDriver,
    PlanStore,
    SpecialistPool,
    prompts,
)
from intelligence import query
from intelligence.closure import can_complete_run, unreviewed_research_units
from intelligence.compiler import compile_proposal, evidence_requirements_for
from intelligence.coordinator import (
    DeterministicCoordinatorPolicy,
    PassthroughCoordinatorPolicy,
)
from intelligence.coordinator import CoordinatorService
from intelligence.engineer import (
    ASSESSMENT_SHAPE,
    GOVERNED_READ_ONLY_CONSTRAINTS,
    STANDING_RULE_ID,
    _scope_authority,
    adopted_verdict,
    assessment_request,
    standing_assessment_rule,
    validate_assessment,
)
from intelligence.orchestrator import (
    DeterministicOrchestratorPolicy,
    OrchestrationApplicator,
    OrchestratorService,
    _backfill_context,
    mark_malformed,
    refused_decisions,
)
from intelligence.orchestrator_policy import (
    ORCHESTRATOR_SYSTEM_PROMPT,
    OpusOrchestratorPolicy,
)
from intelligence.policy import (
    ASSESSMENT_SYSTEM_PROMPT,
    SYSTEM_PROMPT,
    ClaudeCliReasoner,
    ReasonerError,
    ReasoningEngineerPolicy,
)
from intelligence.taskforce import Taskforce
from intelligence.workstream_bridge import (
    node_to_proposal,
    workstream_to_proposal,
)
from intelligence.production_seed import (
    BY_CLASS_PROFILE,
    EVIDENCE_BY_CLASS,
    EVIDENCE_BY_WORK_PROFILE,
    EVIDENCE_PROFILES,
    LIVE_PASS_SCRIPT,
    RESEARCH_ASSERTION_ID,
    RESEARCH_CHECK_SCRIPT,
    RESEARCH_VERIFIER_ID,
    SEED_VERSION,
    all_seed_objects,
    production_defaults,
)


class _Clock:
    def now(self):
        return datetime.datetime(2026, 11, 27, 0, 0, 0)


def _by_class_environment():
    """The test suite's bound environment with the production BY_CLASS
    evidence defaults, exactly as the engineer command compiles."""
    env = support.intelligence_environment()
    by_class = production_defaults(evidence_profile=BY_CLASS_PROFILE)
    env.defaults["evidence_requirements"] = by_class["evidence_requirements"]
    env.defaults["evidence_requirements_by_class"] = \
        by_class["evidence_requirements_by_class"]
    env.defaults["evidence_requirements_by_work_profile"] = \
        by_class["evidence_requirements_by_work_profile"]
    return env


def _proposal(work_profile=None, cls="INVESTIGATE"):
    requirement = {
        "objective": "Map the authority plane's sequence lifecycle.",
        "capability": "research",
        "roles": {"investigator": {"required": True,
                                   "success_outcomes": ["success"]}},
    }
    if work_profile is not None:
        requirement["work_profile"] = work_profile
    return {"class": cls, "requirement": requirement,
            "snapshot": {"entries": 1, "head_hash": "sha256:" + "a" * 64}}


class GovernedReadOnlyEvidenceTests(unittest.TestCase):

    def test_read_only_class_is_governed(self):
        self.assertIn("COMMAND_GOVERNANCE", EVIDENCE_BY_CLASS["READ_ONLY"])

    def test_research_profile_also_requires_its_transcript(self):
        self.assertEqual(EVIDENCE_BY_WORK_PROFILE["RESEARCH"],
                         EVIDENCE_PROFILES["RESEARCH_GOVERNED"])
        self.assertIn("SESSION_TRANSCRIPT",
                      EVIDENCE_PROFILES["RESEARCH_GOVERNED"])
        self.assertIn("COMMAND_GOVERNANCE",
                      EVIDENCE_PROFILES["RESEARCH_GOVERNED"])

    def test_by_class_defaults_carry_the_work_profile_map(self):
        defaults = production_defaults(evidence_profile=BY_CLASS_PROFILE)
        self.assertEqual(
            defaults["evidence_requirements_by_work_profile"]["RESEARCH"],
            EVIDENCE_PROFILES["RESEARCH_GOVERNED"])
        self.assertIn("COMMAND_GOVERNANCE",
                      defaults["evidence_requirements"])

    def test_a_work_profile_overrides_only_read_only_evidence(self):
        env = types.SimpleNamespace(
            defaults=production_defaults(evidence_profile=BY_CLASS_PROFILE))
        self.assertEqual(
            evidence_requirements_for(env, "READ_ONLY", "RESEARCH"),
            EVIDENCE_PROFILES["RESEARCH_GOVERNED"])
        self.assertEqual(evidence_requirements_for(env, "READ_ONLY"),
                         EVIDENCE_PROFILES["READ_ONLY_GOVERNED"])
        self.assertEqual(
            evidence_requirements_for(env, "SOURCE_MODIFYING", "RESEARCH"),
            EVIDENCE_PROFILES["SOURCE_MODIFYING_GOVERNED"])

    def test_a_research_contract_compiles_governed_with_its_transcript(self):
        payload = compile_proposal(_proposal("RESEARCH"),
                                   _by_class_environment(), _Clock())
        self.assertEqual(payload["finalization_class"], "READ_ONLY")
        self.assertEqual(payload["evidence_requirements"],
                         sorted(EVIDENCE_PROFILES["RESEARCH_GOVERNED"]))
        # The profile chooses the evidence; the v1 record has no field
        # for the profile itself (D-36).
        self.assertNotIn("work_profile", payload)

    def test_a_plain_read_only_contract_compiles_governed(self):
        payload = compile_proposal(_proposal(), _by_class_environment(),
                                   _Clock())
        self.assertEqual(payload["evidence_requirements"],
                         sorted(EVIDENCE_PROFILES["READ_ONLY_GOVERNED"]))


class GovernedReadOnlyContractTests(unittest.TestCase):

    def _governed(self, **kwargs):
        return prompts.compose_specialist_prompt(
            "Read the sequences table.", "READ_ONLY", governed=True,
            **kwargs)

    def test_the_governed_contract_forbids_repository_writes(self):
        text = self._governed().replace("\n", " ")
        self.assertIn("Change nothing in the repository", text)

    def test_the_gate_file_is_the_one_file_it_writes(self):
        text = self._governed().replace("\n", " ")
        self.assertIn("is the one kind of file this assignment writes",
                      text)
        self.assertIn("the command gate's pending directory, outside the"
                      " repository", text)

    def test_the_governed_contract_never_says_writes_are_not_granted(self):
        self.assertNotIn("File writes are not granted", self._governed())

    def test_the_governed_contract_keeps_every_session_rule(self):
        text = self._governed()
        for rule in (prompts.SHELL_RULES, prompts.SESSION_RULES,
                     prompts.TOOL_RULES):
            self.assertIn(rule, text)
        self.assertIn("path:line", text)

    def test_research_work_carries_the_claims_contract(self):
        research = self._governed(research=True)
        self.assertIn(prompts.CLAIMS_BEGIN, research)
        self.assertIn(prompts.CLAIMS_END, research)
        self.assertLess(research.index(prompts.FINDINGS_END),
                        research.index(prompts.CLAIMS_BEGIN))

    def test_other_work_carries_no_claims_contract(self):
        self.assertNotIn(prompts.CLAIMS_BEGIN, self._governed())

    def test_a_governed_review_keeps_its_review_contract(self):
        review = self._governed(review=True)
        self.assertIn(prompts.REVIEW_MARK, review)
        self.assertIn("READ-ONLY WORK UNDER COMMAND GOVERNANCE", review)

    def test_the_governed_contract_names_the_terminal_bridge(self):
        """2026-11-28: research reaches the Helios Evidence Catalog through
        this machine's CODEAPI terminal bridge, which a session's own
        sandboxed shell cannot replace (pilot 1: Invoke-Catalog.ps1:38).
        The rule follows the reach rule it qualifies, once."""
        for text in (self._governed(), self._governed(review=True),
                     self._governed(research=True)):
            self.assertEqual(text.count(prompts.TERMINAL_BRIDGE_RULES), 1)
            self.assertLess(text.index(prompts.TOOL_RULES),
                            text.index(prompts.TERMINAL_BRIDGE_RULES))
            flat = text.replace("\n", " ")
            for words in ("Invoke-RestMethod requests to 127.0.0.1",
                          "one command per write",
                          "data_sha256, terminal_id and enter",
                          # DEC-43: left at its prompt and reported, to be
                          # lent to later work.
                          "leave the terminal at its prompt and put this"
                          " line in your final response"):
                self.assertIn(words, flat)
            # 2026-11-28: one terminal's DELETE crashed the window's
            # extension host and every terminal in it; sessions close none.
            self.assertNotIn("close the terminal when", flat)

    def test_only_the_governed_contract_names_the_terminal_bridge(self):
        for text in (
                prompts.compose_specialist_prompt("Read it.", "READ_ONLY"),
                prompts.compose_specialist_prompt(
                    "Change it.", "SOURCE_MODIFYING",
                    allowed_paths=["docs"])):
            self.assertNotIn(prompts.TERMINAL_BRIDGE_RULES, text)

    def test_every_read_is_a_command_the_inputs_included(self):
        """2026-11-28: a Claude Code session read its inputs with its own
        file tools, ran no command, and its result could not be accepted
        (no command-governance witness)."""
        flat = self._governed().replace("\n", " ")
        self.assertIn("Read every file with a command, the inputs your"
                      " context names included", flat)
        self.assertIn("write a new gate file beside it under its own"
                      " correlation id", flat)
        self.assertNotIn(prompts.GOVERNED_READ_RULES,
                         prompts.compose_specialist_prompt("Read it.",
                                                           "READ_ONLY"))


class GovernedReadToolTests(unittest.TestCase):
    """D-TF-40 on Claude Code: read-only work under command governance
    launches with the provider's own file-reading tools switched off, so
    every read is a gated command (2026-11-28, pilot 1's stream7 re-run)."""

    governed = {"finalization_class": "READ_ONLY",
                "evidence_requirements": ["COMMAND_GOVERNANCE",
                                          "EXECUTION_LIFECYCLE",
                                          "SESSION_TRANSCRIPT"]}
    switched_off = "--disallowedTools=Read,Glob,Grep"

    def _args(self, provider="claude-code", record=None, args=None):
        from intelligence.taskforce import governed_session_args
        return governed_session_args(
            provider, self.governed if record is None else record,
            ["--dangerously-skip-permissions"] if args is None else args)

    def test_governed_read_only_work_on_claude_code_reads_by_command(self):
        self.assertEqual(self._args(), ["--dangerously-skip-permissions",
                                        self.switched_off])

    def test_codex_sessions_keep_their_arguments(self):
        self.assertEqual(self._args("codex", args=["--sandbox", "x"]),
                         ["--sandbox", "x"])

    def test_source_modifying_work_keeps_its_file_tools(self):
        record = dict(self.governed, finalization_class="SOURCE_MODIFYING")
        self.assertNotIn(self.switched_off, self._args(record=record))

    def test_work_without_command_governance_keeps_its_file_tools(self):
        record = dict(self.governed,
                      evidence_requirements=["EXECUTION_LIFECYCLE"])
        self.assertNotIn(self.switched_off, self._args(record=record))

    def test_a_route_that_denies_tools_itself_is_left_as_it_is(self):
        args = ["--disallowed-tools=WebFetch"]
        self.assertEqual(self._args(args=args), args)


class ScopedAuthorityTests(unittest.TestCase):
    """Step 2: what the Engineer is shown leaves out work it does not plan."""

    def _authority(self):
        return {
            "sequences": [{"sequence_id": "sq_own", "state": "READY"},
                          {"sequence_id": "sq_node", "state": "READY"}],
            "sequences_by_state": {"READY": ["sq_own", "sq_node"]},
            "released_edges": [{"predecessor_sequence_id": "sq_node"}],
            "attempts": [{"attempt_id": "at_node", "sequence_id": "sq_node",
                          "call": {"call_id": "call_x"}}],
            "live_attempts": ["at_node"],
            "work_eligibility": {"start_execution": ["sq_own", "sq_node"],
                                 "dispatch_attempt": ["at_node"]},
            "obligations": {"ready_work": ["sq_own", "sq_node"],
                            "running": ["at_node"],
                            "awaiting_verification": [
                                {"attempt_id": "at_node"}],
                            "queued_admissions": [7]},
            "permits": [{"sequence_id": "sq_node"}],
            "lease": {"holder": "x"},
            "journal": {"entries": 12, "head_hash": "sha256:" + "b" * 64},
        }

    def test_the_work_of_a_routed_objective_is_left_out(self):
        scoped = _scope_authority(self._authority(), {"sq_node"},
                                  {"at_node"})
        self.assertEqual([s["sequence_id"] for s in scoped["sequences"]],
                         ["sq_own"])
        self.assertEqual(scoped["sequences_by_state"], {"READY": ["sq_own"]})
        self.assertEqual(scoped["released_edges"], [])
        self.assertEqual(scoped["attempts"], [])
        self.assertEqual(scoped["live_attempts"], [])
        self.assertEqual(scoped["work_eligibility"],
                         {"start_execution": ["sq_own"],
                          "dispatch_attempt": []})
        self.assertEqual(scoped["obligations"]["ready_work"], ["sq_own"])
        self.assertEqual(scoped["obligations"]["running"], [])
        self.assertEqual(scoped["obligations"]["awaiting_verification"], [])
        self.assertEqual(scoped["permits"], [])

    def test_the_journal_identity_and_unrelated_entries_are_kept(self):
        authority = self._authority()
        scoped = _scope_authority(authority, {"sq_node"}, {"at_node"})
        self.assertEqual(scoped["journal"], authority["journal"])
        self.assertEqual(scoped["lease"], authority["lease"])
        self.assertEqual(scoped["obligations"]["queued_admissions"], [7])

    def test_nothing_routed_leaves_the_snapshot_as_it_is(self):
        authority = self._authority()
        self.assertIs(_scope_authority(authority, set(), set()), authority)


class _QuietTransport(FakeTransport):
    """A session that is launched and keeps running: nothing to collect."""

    def collect(self, call_id):
        return None


class _RecordingPolicy(ChiefEngineerPolicy):
    """Plans nothing; records what each cycle was shown."""

    def __init__(self):
        ChiefEngineerPolicy.__init__(self)
        self.objectives_seen = []
        self.sequences_seen = []

    def plan(self, view):
        self.objectives_seen.append(
            [o["objective_id"] for o in view.objectives])
        self.sequences_seen.append(
            [s["sequence_id"] for s in view.authority["sequences"]])
        return []


class _DriverCase(unittest.TestCase):
    """A bound authority plane, a plan store and a driver over them."""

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

    def _drive(self, policy, coordinator_policy, orchestrator_policy=None,
               steps=3, freeze_prompts=False):
        self.driver = ContinuousDriver(
            self.plan, self.rt.registry, self.rt.sequencer, self.rt.store,
            self.env, self.clock, policy, _QuietTransport(), None, self.pool,
            self.dir / "autobot.db", repo_path=self.repo,
            repository_context="read-only orchestration test",
            coordinator_policy=coordinator_policy,
            orchestrator_policy=orchestrator_policy,
            freeze_prompts=freeze_prompts)
        for _ in range(steps):
            self.driver.step()

    def _objective(self, objective_id):
        self.plan.add_objective(objective_id, "Map the authority plane.",
                                "operator", instant(self.clock.now()))


class CoordinatorBindingTests(_DriverCase):
    """Step 2: the Coordinator's decision binds the Engineer's planning
    cycle (DEC-4, I-1)."""

    def test_an_orchestrated_objective_is_not_planned_by_the_engineer(self):
        self._objective("obj-ro-1")
        policy = _RecordingPolicy()
        self._drive(policy,
                    DeterministicCoordinatorPolicy(
                        mode="ORCHESTRATOR_ELEVATED"),
                    DeterministicOrchestratorPolicy(decisions=[
                        {"class": "CREATE_NODE", "node_key": "authority-map",
                         "work_profile": "RESEARCH",
                         "realization_kind": "TASK_CONTRACT",
                         "capability": "research",
                         "description": "Map the sequence lifecycle."}]))
        run = self.plan.active_orchestration_runs("obj-ro-1")[0]
        node = self.plan.orchestration_nodes(run["orchestration_id"])[0]
        binding = self.plan.authority_binding_for_node(node["node_id"])
        self.assertIsNotNone(binding, "the Orchestrator's unit was admitted")
        for seen in policy.objectives_seen:
            self.assertNotIn("obj-ro-1", seen)
        for seen in policy.sequences_seen:
            self.assertNotIn(binding["sequence_id"], seen)
        engineer_work = [
            p for p in self.plan.proposals_by_status(
                "ADMITTED", "WAITING", "APPLIED", "REJECTED")
            if p["objective_id"] == "obj-ro-1"
            and p.get("origin_kind") != "ORCHESTRATION_NODE"]
        self.assertEqual(engineer_work, [])

    def test_workforce_news_of_routed_work_opens_no_engineer_cycle(self):
        # The 2026-11-27 pilot: a review waiting for the busy reviewer, a
        # settled demonstration and a resume each opened an Engineer cycle
        # over no objective, one model call each while the loop waited.
        self._objective("obj-ro-5")
        policy = _RecordingPolicy()
        self._drive(policy,
                    DeterministicCoordinatorPolicy(
                        mode="ORCHESTRATOR_ELEVATED"),
                    DeterministicOrchestratorPolicy(decisions=[
                        {"class": "CREATE_NODE", "node_key": "authority-map",
                         "work_profile": "RESEARCH",
                         "realization_kind": "TASK_CONTRACT",
                         "capability": "research",
                         "description": "Map the sequence lifecycle."}]))
        run = self.plan.active_orchestration_runs("obj-ro-5")[0]
        node = self.plan.orchestration_nodes(run["orchestration_id"])[0]
        sequence_id = self.plan.authority_binding_for_node(
            node["node_id"])["sequence_id"]
        now = instant(self.clock.now())
        with self.plan.transaction() as cur:
            self.plan.emit_workforce_event(
                cur, "test:wait", "staffing_unavailable", sequence_id,
                {"capability": "verification", "role": "reviewer"}, now)
            self.plan.emit_workforce_event(
                cur, "test:demo", "demonstration_recorded", "dem:test",
                {"sequence_id": sequence_id, "outcome": "QUALIFYING"}, now)
            self.plan.emit_workforce_event(
                cur, "test:resume", "operator_resumed", "obj-ro-5",
                {"objective_id": "obj-ro-5"}, now)
        cycles = len(policy.objectives_seen)
        self.driver.step()
        self.assertEqual(len(policy.objectives_seen), cycles,
                         "no Engineer cycle opened for routed work")
        sentinel = self.plan.orchestration_sentinel_cycle()
        consumed = {row["event_key"]: row["consumed_in_cycle"]
                    for row in self.plan.conn.execute(
                        "SELECT event_key, consumed_in_cycle FROM"
                        " workforce_events WHERE event_key LIKE 'test:%'")}
        self.assertEqual(consumed, {"test:wait": sentinel,
                                    "test:demo": sentinel,
                                    "test:resume": sentinel})

    def test_workforce_news_of_its_own_work_still_wakes_the_engineer(self):
        self._objective("obj-ro-6")
        policy = _RecordingPolicy()
        self._drive(policy, PassthroughCoordinatorPolicy())
        now = instant(self.clock.now())
        with self.plan.transaction() as cur:
            self.plan.emit_workforce_event(
                cur, "test:own", "staffing_unavailable", "sq_own_work",
                {"capability": "research", "role": "investigator"}, now)
        cycles = len(policy.objectives_seen)
        self.driver.step()
        self.assertGreater(len(policy.objectives_seen), cycles)

    def test_a_direct_objective_is_not_planned_by_the_engineer(self):
        self._objective("obj-ro-2")
        policy = _RecordingPolicy()
        self._drive(policy, DeterministicCoordinatorPolicy(mode="DIRECT"))
        for seen in policy.objectives_seen:
            self.assertNotIn("obj-ro-2", seen)

    def test_an_objective_without_a_coordinator_decision_is_planned(self):
        self._objective("obj-ro-3")
        policy = _RecordingPolicy()
        self._drive(policy, PassthroughCoordinatorPolicy())
        self.assertTrue(any("obj-ro-3" in seen
                            for seen in policy.objectives_seen))

    def test_an_engineer_elevated_objective_is_planned_by_the_engineer(self):
        self._objective("obj-ro-4")
        policy = _RecordingPolicy()
        self._drive(policy,
                    DeterministicCoordinatorPolicy(mode="ENGINEER_ELEVATED"))
        self.assertTrue(any("obj-ro-4" in seen
                            for seen in policy.objectives_seen))


class DelegatorPromptTests(unittest.TestCase):
    """Step 3: the Orchestrator answers under its own role and field
    schema (PROP-1)."""

    def test_a_reasoner_carries_the_role_it_is_given(self):
        reasoner = ClaudeCliReasoner("m", cli="claude", system_prompt="X")
        self.assertEqual(reasoner.system_prompt, "X")
        self.assertEqual(ClaudeCliReasoner("m", cli="claude").system_prompt,
                         SYSTEM_PROMPT)

    def test_the_opus_policy_reasons_under_the_delegators_prompt(self):
        policy = OpusOrchestratorPolicy(model="m")
        self.assertEqual(policy.reasoner.system_prompt,
                         ORCHESTRATOR_SYSTEM_PROMPT)
        self.assertNotEqual(ORCHESTRATOR_SYSTEM_PROMPT, SYSTEM_PROMPT)

    def test_the_prompt_teaches_the_fields_the_applicator_reads(self):
        text = ORCHESTRATOR_SYSTEM_PROMPT
        for field in ("node_key (required)", "title (required)",
                      "description (required)", "capability (required)",
                      "organizational_role (required)", "resource_scope",
                      "source_node, target_node (required)",
                      "review_of (required)",
                      "orchestration_id (required)"):
            self.assertIn(field, text)
        self.assertIn("Never name a provider, a model, a specialist or a"
                      " route", text.replace("\n", " "))

    def test_an_unusable_answer_is_returned_once_with_its_problems(self):
        answers = ["I would create three nodes.",
                   '[{"class": "CREATE_NODE", "node_key": "a",'
                   ' "work_profile": "RESEARCH",'
                   ' "realization_kind": "TASK_CONTRACT"}]']
        prompts_seen = []

        def reasoner(prompt):
            prompts_seen.append(prompt)
            return answers[len(prompts_seen) - 1]

        from intelligence.orchestrator import OrchestratorPlanningView
        view = OrchestratorPlanningView(
            objectives=[{"objective_id": "obj-1", "text": "t",
                         "status": "ACTIVE"}],
            projects=[], taskforce_state={})
        result = OpusOrchestratorPolicy(reasoner=reasoner).interpret(view)
        self.assertEqual(len(prompts_seen), 2)
        self.assertIn("could not be used", prompts_seen[1])
        self.assertEqual([d["node_key"] for d in result], ["a"])

    def test_a_malformed_decision_is_returned_once_with_its_reason(self):
        """D-TF-109: it was dropped, and the Delegator never told."""
        answers = ['[{"class": "ADD_EDGE", "source_node": "a",'
                   ' "target_node": "b", "dependency_kind": "AFTER"}]',
                   '[{"class": "ADD_EDGE", "source_node": "a",'
                   ' "target_node": "b", "dependency_kind": "COMPLETION"}]']
        prompts_seen = []

        def reasoner(prompt):
            prompts_seen.append(prompt)
            return answers[len(prompts_seen) - 1]

        from intelligence.orchestrator import OrchestratorPlanningView
        view = OrchestratorPlanningView(
            objectives=[{"objective_id": "obj-1", "text": "t",
                         "status": "ACTIVE"}],
            projects=[], taskforce_state={})
        result = OpusOrchestratorPolicy(reasoner=reasoner).interpret(view)
        self.assertEqual(len(prompts_seen), 2)
        self.assertIn("entry 0 (ADD_EDGE) is not well formed: ADD_EDGE"
                      " requires valid dependency_kind, got 'AFTER'",
                      prompts_seen[1])
        self.assertEqual([d["dependency_kind"] for d in result],
                         ["COMPLETION"])

    def test_the_answer_is_read_as_the_application_reads_it(self):
        """A decision whose field has another name is well formed: the same
        reading the application makes of it is asked about."""
        prompts_seen = []

        def reasoner(prompt):
            prompts_seen.append(prompt)
            return ('[{"class": "ADD_EDGE", "from": "a", "to": "b",'
                    ' "dependency_kind": "COMPLETION"}]')

        from intelligence.orchestrator import OrchestratorPlanningView
        view = OrchestratorPlanningView(
            objectives=[{"objective_id": "obj-1", "text": "t",
                         "status": "ACTIVE"}],
            projects=[], taskforce_state={})
        OpusOrchestratorPolicy(reasoner=reasoner).interpret(view)
        self.assertEqual(len(prompts_seen), 1)


class MalformedDecisionTests(unittest.TestCase):
    """D-TF-109: a malformed decision of the Delegator's answer is recorded,
    refused with its reason and shown to it, and asks it again once."""

    MALFORMED = {"class": "PROPOSE_OBJECTIVE", "candidate": {
        "proposed_text": "Map the gate.",
        "proposed_realization": "DIRECT",
        "design_constraints": ["Read only."],
        "target": {"component": "helios", "requirements": []},
        "scope_delta": "another component", "relation": "DISCOVERED_BY",
        "finding_ids": ["fnd:x"]}}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.clock = support.manual_clock()
        self.plan = PlanStore(Path(self.tmp.name) / "intelligence.db")
        self.addCleanup(self.plan.close)
        self.now = instant(self.clock.now())
        self.plan.add_objective("obj-m", "Map it.", "operator", self.now)
        self.run = CoordinatorService(
            self.plan, DeterministicCoordinatorPolicy(
                mode="ORCHESTRATOR_ELEVATED"),
            self.clock).admit_objective("obj-m", self.now)["run"]
        self.prompts = []
        self.answers = []

    def _reasoner(self, prompt):
        self.prompts.append(prompt)
        return json.dumps(self.answers)

    def _cycle(self):
        """One cycle as the driver makes it: the run's refusals in the view,
        the decisions applied, the application recorded."""
        service = OrchestratorService(
            self.plan, OpusOrchestratorPolicy(reasoner=self._reasoner),
            self.clock)
        run = self.plan.orchestration_run(self.run["orchestration_id"])
        report = service.run_cycle(
            objectives=[self.plan.objective("obj-m")], projects=[],
            taskforce_state={}, runs=[run],
            nodes=self.plan.orchestration_nodes(run["orchestration_id"]),
            edges=[], refusals=refused_decisions(self.plan, run))
        if report["decisions"]:
            applied = OrchestrationApplicator(
                self.plan,
                orchestration_id=run["orchestration_id"]).apply(
                    report["decisions"], self.now)
            self.plan.persist_orchestration_application(
                report["input_digest"], applied)
            report["applied"] = applied
        return report

    def test_it_is_recorded_refused_shown_and_asked_about_once_more(self):
        self.answers = [self.MALFORMED,
                        {"class": "CREATE_NODE", "node_key": "map",
                         "title": "Map", "description": "Map it.",
                         "capability": "research",
                         "organizational_role": "investigator",
                         "work_profile": "RESEARCH",
                         "realization_kind": "TASK_CONTRACT"}]
        report = self._cycle()
        # Told once in the same cycle, then kept.
        self.assertEqual(len(self.prompts), 2)
        self.assertIn("declared ENGINEER_ELEVATED", self.prompts[1])
        self.assertEqual([r["status"] for r in report["applied"]],
                         ["REFUSED", "CREATED"])
        self.assertIn("not well formed", report["applied"][0]["reason"])
        recorded = json.loads(self.plan.orchestration_for_digest(
            report["input_digest"])["decisions"])
        self.assertIn("ENGINEER_ELEVATED", recorded[0]["malformed"])
        # Shown next time, and that state is asked about.
        run = self.plan.orchestration_run(self.run["orchestration_id"])
        (refusal,) = refused_decisions(self.plan, run)
        self.assertTrue(refusal["asks"])
        self.answers = []
        again = self._cycle()
        self.assertFalse(again["replayed"])
        self.assertIn("## Refused decisions", self.prompts[-1])
        self.assertIn("- PROPOSE_OBJECTIVE -: not well formed",
                      self.prompts[-1])
        # And not asked again about the same refusal.
        asked = len(self.prompts)
        self.assertTrue(self._cycle()["replayed"])
        self.assertEqual(len(self.prompts), asked)

    def test_a_replay_applies_the_same_refusal(self):
        self.answers = [self.MALFORMED]
        first = self._cycle()
        recorded = json.loads(self.plan.orchestration_for_digest(
            first["input_digest"])["decisions"])
        again = OrchestrationApplicator(
            self.plan,
            orchestration_id=self.run["orchestration_id"]).apply(
                recorded, self.now)
        self.assertEqual(again, first["applied"])

    def test_the_same_refusal_again_is_the_same(self):
        self.answers = [self.MALFORMED]
        # Nothing else of the run changes: the refusal alone asks once more.
        self.assertEqual([self._cycle()["replayed"] for _ in range(4)],
                         [False, False, True, True])
        run = self.plan.orchestration_run(self.run["orchestration_id"])
        self.assertEqual(len(refused_decisions(self.plan, run)), 1)

    def test_a_repair_that_names_no_unit_asks_once_more(self):
        self.answers = [{"class": "RETRY_UNIT", "node_key": "nothing"}]
        self.assertEqual([self._cycle()["replayed"] for _ in range(3)],
                         [False, False, True])
        self.assertIn("RETRY_UNIT -: RETRY_UNIT names no unit of this run",
                      self.prompts[-1])

    def test_a_refused_completion_is_shown_and_asks_nobody(self):
        """Nothing dropped from the view either; its state is asked about
        when it changes, as before."""
        self.answers = [{"class": "COMPLETE_RUN", "orchestration_id":
                         self.run["orchestration_id"]}]
        with mock.patch.object(
                OrchestrationApplicator, "_apply_complete_run",
                return_value={"class": "COMPLETE_RUN", "status": "REFUSED",
                              "reason": "unit map is RUNNING"}):
            self.assertEqual([self._cycle()["replayed"] for _ in range(3)],
                             [False, True, True])
        run = self.plan.orchestration_run(self.run["orchestration_id"])
        (refusal,) = refused_decisions(self.plan, run)
        self.assertEqual((refusal["class"], refusal["asks"]),
                         ("COMPLETE_RUN", False))

    def test_a_model_that_keeps_writing_new_ones_is_not_asked_without_end(
            self):
        asked = []
        for n in range(16):
            self.answers = [{"class": "ADD_EDGE", "source_node": "a",
                             "target_node": "b",
                             "dependency_kind": "KIND_%d" % n}]
            report = self._cycle()
            asked.append(not report["replayed"])
        self.assertTrue(all(asked[:11]))
        self.assertFalse(any(asked[11:]))

    def test_the_model_cannot_write_the_mark(self):
        (kept,) = mark_malformed([
            {"class": "COMPLETE_RUN", "malformed": "no"}])
        self.assertNotIn("malformed", kept)


class DelegatorApplicationTests(unittest.TestCase):
    """Step 3: what the Delegator decides is applied as decided, or
    refused with the reason; nothing is dropped silently."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = support.manual_clock()
        self.plan = PlanStore(Path(self.tmp.name) / "intelligence.db")
        self.now = instant(self.clock.now())
        self.plan.add_objective("obj-d", "Map the authority plane.",
                                "operator", self.now)
        admission = CoordinatorService(
            self.plan,
            DeterministicCoordinatorPolicy(mode="ORCHESTRATOR_ELEVATED"),
            self.clock).admit_objective("obj-d", self.now)
        self.run_id = admission["run"]["orchestration_id"]
        self.applicator = OrchestrationApplicator(
            self.plan, orchestration_id=self.run_id)

    def tearDown(self):
        self.plan.close()
        self.tmp.cleanup()

    def _node(self, key):
        return next(n for n in self.plan.orchestration_nodes(self.run_id)
                    if n["node_key"] == key)

    def test_an_instruction_named_otherwise_becomes_the_description(self):
        decisions = [{"class": "CREATE_NODE", "node_key": "a",
                      "intent": "Read the sequences table.",
                      "resources": [{"kind": "DATABASE",
                                     "identity": "autobot.db",
                                     "activity_class": "OBSERVATION"}]}]
        _backfill_context(decisions, [{"objective_id": "obj-d",
                                       "text": "t"}])
        self.assertEqual(decisions[0]["description"],
                         "Read the sequences table.")
        self.assertEqual(decisions[0]["resource_scope"][0]["kind"],
                         "DATABASE")

    def test_a_unit_keeps_its_title_description_capability_and_scope(self):
        self.applicator.apply([{
            "class": "CREATE_NODE", "node_key": "authority-plane",
            "title": "Authority plane", "work_profile": "RESEARCH",
            "realization_kind": "TASK_CONTRACT", "capability": "research",
            "organizational_role": "investigator",
            "description": "Map the sequence lifecycle from autobot.db.",
            "resource_scope": [{"kind": "DATABASE",
                                "identity": "autobot.db",
                                "activity_class": "OBSERVATION"}]}],
            self.now)
        node = self._node("authority-plane")
        self.assertEqual(node["title"], "Authority plane")
        self.assertEqual(node["description"],
                         "Map the sequence lifecycle from autobot.db.")
        self.assertEqual(node["capability"], "research")
        self.assertEqual(node["resource_scope"][0]["identity"],
                         "autobot.db")

    def test_an_invalid_scope_is_refused_with_its_reason(self):
        results = self.applicator.apply([{
            "class": "CREATE_NODE", "node_key": "b",
            "work_profile": "RESEARCH", "realization_kind": "TASK_CONTRACT",
            "resource_scope": {"databases": ["autobot.db"]}}], self.now)
        self.assertEqual(results[0]["status"], "CREATED")
        self.assertIn("resource_scope", results[0]["note"])
        self.assertIsNone(self._node("b")["resource_scope"])

    def test_a_role_decision_keeps_its_capability(self):
        self.applicator.apply([
            {"class": "CREATE_NODE", "node_key": "c",
             "work_profile": "RESEARCH",
             "realization_kind": "TASK_CONTRACT"},
            {"class": "SET_NODE_ROLE", "node_id": "c",
             "organizational_role": "investigator",
             "capability": "research"}], self.now)
        node = self._node("c")
        self.assertEqual(node["organizational_role"], "investigator")
        self.assertEqual(node["capability"], "research")

    def test_a_named_route_or_specialist_is_dropped_and_the_unit_kept(self):
        results = self.applicator.apply([{
            "class": "CREATE_NODE", "node_key": "d",
            "work_profile": "RESEARCH", "realization_kind": "TASK_CONTRACT",
            "description": "Read the sequences table.",
            "specialist": "luna-investigator", "route": "luna-6-max"}],
            self.now)
        self.assertEqual(results[0]["status"], "CREATED")
        self.assertEqual(results[0]["dropped"], ["route", "specialist"])
        self.assertIn("names no provider, model, specialist or route",
                      results[0]["note"])
        self.assertEqual(self._node("d")["description"],
                         "Read the sequences table.")

    def test_a_decision_that_only_names_a_route_applies_nothing(self):
        results = self.applicator.apply([{
            "class": "SET_NODE_EXECUTION_PROFILE", "node_id": "c",
            "route": "luna-6-max",
            "specialist_handle": "luna-investigator"}], self.now)
        self.assertEqual(results[0]["status"], "SKIPPED")
        self.assertEqual(results[0]["dropped"],
                         ["route", "specialist_handle"])

    def test_a_completion_is_never_reported_applied_without_a_check(self):
        results = self.applicator.apply([{
            "class": "COMPLETE_RUN", "run_id": self.run_id,
            "rationale": "all done"}], self.now)
        self.assertEqual(results[0]["status"], "REFUSED")
        self.assertEqual(
            self.plan.orchestration_run(self.run_id)["status"], "ACTIVE")
        self.assertEqual(self.plan.objective("obj-d")["status"], "ACTIVE")


class ExactlyOnceDelegationTests(unittest.TestCase):
    """Step 3: a model is asked once per organizational state, an empty
    answer included (I-9)."""

    def test_the_same_state_is_not_asked_twice(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        clock = support.manual_clock()
        plan = PlanStore(Path(tmp.name) / "intelligence.db")
        self.addCleanup(plan.close)
        now = instant(clock.now())
        plan.add_objective("obj-e", "Map it.", "operator", now)
        run = CoordinatorService(
            plan, DeterministicCoordinatorPolicy(
                mode="ORCHESTRATOR_ELEVATED"),
            clock).admit_objective("obj-e", now)["run"]
        calls = []

        def reasoner(prompt):
            calls.append(prompt)
            return "[]"

        service = OrchestratorService(
            plan, OpusOrchestratorPolicy(reasoner=reasoner), clock)
        for _ in range(3):
            report = service.run_cycle(
                objectives=[plan.objective("obj-e")], projects=[],
                taskforce_state={}, runs=[run], nodes=[], edges=[])
            self.assertFalse(report["had_activity"])
        self.assertEqual(len(calls), 1)


def _unit(key, description, scope=None):
    decision = {"class": "CREATE_NODE", "node_key": key,
                "title": key.replace("-", " "),
                "work_profile": "RESEARCH",
                "realization_kind": "TASK_CONTRACT",
                "capability": "research",
                "organizational_role": "investigator",
                "description": description}
    if scope is not None:
        decision["resource_scope"] = scope
    return decision


_DB_SCOPE = [{"kind": "DATABASE", "identity": "autobot.db",
              "activity_class": "OBSERVATION"}]


class AssessmentShapeTests(unittest.TestCase):
    """Step 4: one research-assessment/v1 per unit, validated like a
    proposal (design §6)."""

    def test_a_ready_assessment_carries_its_guidance(self):
        item, problem = validate_assessment(
            {"node_id": "nd_a", "verdict": "READY"}, {"nd_a"})
        self.assertIsNone(item)
        self.assertIn("guidance", problem)

    def test_an_assessment_names_a_known_unit(self):
        item, problem = validate_assessment(
            {"node_id": "nd_x", "verdict": "READY", "guidance": "g"},
            {"nd_a"})
        self.assertIsNone(item)
        self.assertIn("unknown unit", problem)

    def test_an_assessment_names_no_model_or_route(self):
        item, problem = validate_assessment(
            {"node_id": "nd_a", "verdict": "READY", "guidance": "g",
             "model": "opus"}, {"nd_a"})
        self.assertIsNone(item)
        self.assertIn("model", problem)

    def test_escalation_is_a_word_never_a_model(self):
        item, problem = validate_assessment(
            {"node_id": "nd_a", "verdict": "READY", "guidance": "g",
             "escalation": "opus-4-6"}, {"nd_a"})
        self.assertIsNone(item)
        item, problem = validate_assessment(
            {"node_id": "nd_a", "verdict": "READY", "guidance": "g",
             "escalation": "deep_reasoning", "sources": ["autobot.db"],
             "risks": []}, {"nd_a"})
        self.assertIsNone(problem)
        self.assertEqual(item, {"node_id": "nd_a", "verdict": "READY",
                                "guidance": "g", "sources": ["autobot.db"],
                                "escalation": "deep_reasoning"})

    def test_the_standing_rule_accepts_each_unit_as_instructed(self):
        out = standing_assessment_rule({
            "objective": "Map the authority plane.",
            "units": [{"node_id": "nd_a", "instruction": "Read sequences."},
                      {"node_id": "nd_b", "instruction": ""}]})
        self.assertEqual([(a["node_id"], a["verdict"], a["guidance"])
                          for a in out],
                         [("nd_a", "READY", "Read sequences."),
                          ("nd_b", "READY", "Map the authority plane.")])
        none = standing_assessment_rule(
            {"objective": "", "units": [{"node_id": "nd_c"}]})
        self.assertEqual(none[0]["verdict"], "INFEASIBLE")

    def test_a_request_is_derived_from_the_unit_alone(self):
        node = {"node_id": "nd_a", "orchestration_id": "run_1",
                "description": "Read sequences.", "work_profile": "RESEARCH",
                "resource_scope": _DB_SCOPE}
        first = assessment_request(node)
        self.assertEqual(first, assessment_request(dict(node)))
        self.assertEqual(first["required_decision_shape"], ASSESSMENT_SHAPE)
        self.assertEqual(list(first["constraints"]),
                         list(GOVERNED_READ_ONLY_CONSTRAINTS))
        self.assertIn("autobot.db", first["resource_context"])
        revised = dict(node, description="Read attempts.")
        self.assertNotEqual(first["request_id"],
                            assessment_request(revised)["request_id"])

    def test_the_engineer_is_told_the_terminal_bridge_is_this_machine(self):
        """A unit that names the CODEAPI terminal bridge is work on this
        machine: the Engineer assesses it like any other read-only unit."""
        from intelligence.policy import ASSESSMENT_INSTRUCTIONS
        bridge = [c for c in GOVERNED_READ_ONLY_CONSTRAINTS
                  if "CODEAPI terminal bridge" in c]
        self.assertEqual(len(bridge), 1)
        self.assertIn("127.0.0.1", bridge[0])
        self.assertIn("one per write", bridge[0])
        flat = ASSESSMENT_INSTRUCTIONS.replace("\n  ", " ")
        self.assertIn("CODEAPI terminal bridge", flat)
        self.assertIn("Helios Evidence Catalog", flat)


class ReasoningAssessmentTests(unittest.TestCase):
    """Step 4: the reasoning Engineer answers a batch once, with one
    second try for an unusable answer (PROP-3)."""

    VIEW = {"shape": ASSESSMENT_SHAPE, "objective": "Map it.",
            "units": [{"node_id": "nd_a", "instruction": "Read sequences."},
                      {"node_id": "nd_b", "instruction": "Read attempts."}]}

    def _policy(self, answers, seen):
        def reasoner(prompt):
            seen.append(prompt)
            answer = answers[len(seen) - 1]
            if isinstance(answer, Exception):
                raise answer
            return answer

        def planner(prompt):
            raise AssertionError("the planning reasoner assessed")

        return ReasoningEngineerPolicy(planner, assessment_reasoner=reasoner)

    @staticmethod
    def _ready(*node_ids):
        return json.dumps({"assessments": [
            {"node_id": n, "verdict": "READY", "guidance": "Do " + n}
            for n in node_ids]})

    def test_a_usable_answer_is_one_assessment_per_unit(self):
        seen = []
        out = self._policy([self._ready("nd_a", "nd_b")], seen).assess(
            self.VIEW)
        self.assertEqual(len(seen), 1)
        self.assertEqual([a["guidance"] for a in out],
                         ["Do nd_a", "Do nd_b"])
        self.assertIn("UNITS", seen[0])

    def test_an_unusable_answer_is_returned_once_with_its_problems(self):
        seen = []
        out = self._policy(["I would assess them.",
                            self._ready("nd_a", "nd_b")], seen).assess(
            self.VIEW)
        self.assertEqual(len(seen), 2)
        self.assertIn("NOT USABLE AS GIVEN", seen[1])
        self.assertEqual(len(out), 2)

    def test_a_retry_that_answers_the_missing_unit_keeps_the_others(self):
        seen = []
        out = self._policy([self._ready("nd_a"), self._ready("nd_b")],
                           seen).assess(self.VIEW)
        self.assertIn("no assessment for ['nd_b']", seen[1])
        self.assertEqual([a["node_id"] for a in out], ["nd_a", "nd_b"])

    def test_no_answer_at_all_is_not_an_empty_answer(self):
        seen = []
        policy = self._policy([ReasonerError("down"), ReasonerError("down")],
                              seen)
        with self.assertRaises(ReasonerError):
            policy.assess(self.VIEW)

    def test_the_block_answers_under_its_own_role(self):
        self.assertIn("assessing units of work", ASSESSMENT_SYSTEM_PROMPT)
        self.assertNotEqual(ASSESSMENT_SYSTEM_PROMPT, SYSTEM_PROMPT)


class _AssessingPolicy(_RecordingPolicy):
    """Plans nothing; answers each assessment batch as scripted (by
    default the standing assessment rule)."""

    def __init__(self, answer=None, fail=False):
        _RecordingPolicy.__init__(self)
        self.answer = answer
        self.fail = fail
        self.views = []

    def assess(self, view):
        self.views.append(view)
        if self.fail:
            raise RuntimeError("the reasoner is unavailable")
        if self.answer is None:
            return ChiefEngineerPolicy.assess(self, view)
        return self.answer(view)


def _verdict(verdict, **fields):
    def answer(view):
        return [dict({"node_id": u["node_id"], "verdict": verdict}, **fields)
                for u in view["units"]]
    return answer


class _OrchestratedCase(_DriverCase):
    """An orchestrated objective whose Delegator answers as scripted."""

    def _orchestrate(self, policy, *units, **kwargs):
        self._objective("obj-eb")
        self._drive(policy,
                    DeterministicCoordinatorPolicy(
                        mode="ORCHESTRATOR_ELEVATED"),
                    DeterministicOrchestratorPolicy(decisions=list(units)),
                    **kwargs)
        run = self.plan.active_orchestration_runs("obj-eb")[0]
        return {n["node_key"]: n for n in
                self.plan.orchestration_nodes(run["orchestration_id"])}

    def _request(self, node):
        return self.plan.engineering_request(
            assessment_request(node)["request_id"])

    def _payload(self, node):
        binding = self.plan.authority_binding_for_node(node["node_id"])
        if binding is None:
            rows = self.plan.conn.execute(
                "SELECT status, note FROM proposals WHERE origin_id = ?",
                (node["node_id"],)).fetchall()
            self.fail("the unit was not admitted; its proposals: %s"
                      % [tuple(r) for r in rows])
        return json.loads(self.plan.proposal(
            binding["proposal_id"])["candidate"])


class EngineerBlockTests(_OrchestratedCase):
    """Step 4: the Delegator's units are assessed by the Engineer block,
    and only READY units are admitted, seeded with its guidance (DEC-3,
    PROP-2 to PROP-4, I-2, I-3, I-9)."""

    def test_the_applicator_files_one_request_per_contract_unit(self):
        nodes = self._orchestrate(
            _AssessingPolicy(_verdict("NEEDS_OPERATOR",
                                      operator_action="grant the catalog")),
            _unit("catalog", "Read the catalog."),
            _unit("synthesis", "Combine the catalog findings."),
            {"class": "ADD_EDGE", "source_node": "catalog",
             "target_node": "synthesis",
             "dependency_kind": "ACCEPTED_ARTIFACT"})
        rows = self.plan.conn.execute(
            "SELECT * FROM orchestration_engineering_bindings"
            " WHERE required_decision_shape = ?",
            (ASSESSMENT_SHAPE,)).fetchall()
        self.assertEqual(sorted(r["node_id"] for r in rows),
                         sorted(n["node_id"] for n in nodes.values()))
        inputs = json.loads(self._request(nodes["synthesis"])[
            "accepted_inputs"])
        self.assertEqual([i["node_key"] for i in inputs], ["catalog"])

    def test_a_unit_waits_until_it_is_assessed_ready(self):
        for verdict, fields in (
                ("NEEDS_OPERATOR", {"operator_action": "grant the catalog"}),
                ("INFEASIBLE", {"reason": "no source names the lifecycle"})):
            with self.subTest(verdict=verdict):
                self.tearDown()
                self.setUp()
                nodes = self._orchestrate(
                    _AssessingPolicy(_verdict(verdict, **fields)),
                    _unit("catalog", "Read the catalog."))
                node = nodes["catalog"]
                self.assertIsNone(
                    self.plan.authority_binding_for_node(node["node_id"]))
                seen = self.driver._engineering_view_of(node)
                self.assertEqual(seen["verdict"], verdict)
                self.assertEqual(seen["note"], list(fields.values())[0])

    def test_a_ready_unit_is_seeded_with_the_engineers_guidance(self):
        guidance = ("Read the sequences table of autobot.db through a"
                    " read-only sqlite3 command and report each state.")
        nodes = self._orchestrate(
            _AssessingPolicy(_verdict("READY", guidance=guidance)),
            _unit("catalog", "Read the catalog."), freeze_prompts=True)
        payload = self._payload(nodes["catalog"])
        prompt = prompts.frozen_specialist_prompt(payload, self.rt.store)
        self.assertTrue(prompt.startswith(guidance))
        self.assertEqual(payload["objective"], "Read the catalog.")

    def test_units_with_different_instructions_never_share_a_sequence(self):
        nodes = self._orchestrate(
            _AssessingPolicy(),
            _unit("catalog", "Read the catalog."),
            _unit("ledger", "Read the authority ledger."))
        sequences = set(
            self.plan.authority_binding_for_node(n["node_id"])["sequence_id"]
            for n in nodes.values())
        self.assertEqual(len(sequences), 2)

    def test_a_research_contract_is_admitted_governed_with_its_claims(self):
        self.env = _by_class_environment()
        nodes = self._orchestrate(
            _AssessingPolicy(), _unit("catalog", "Read the catalog.",
                                      scope=_DB_SCOPE), freeze_prompts=True)
        payload = self._payload(nodes["catalog"])
        self.assertEqual(payload["finalization_class"], "READ_ONLY")
        self.assertEqual(payload["evidence_requirements"],
                         sorted(EVIDENCE_PROFILES["RESEARCH_GOVERNED"]))
        prompt = prompts.frozen_specialist_prompt(payload, self.rt.store)
        self.assertIn("READ-ONLY WORK UNDER COMMAND GOVERNANCE", prompt)
        self.assertIn(prompts.CLAIMS_BEGIN, prompt)
        # The profile and scope stay with the unit: the v1 record has no
        # field for them, and the Registry rejects unknown fields (D-36).
        for field in ("work_profile", "execution_profile", "resource_scope"):
            self.assertNotIn(field, payload)
        self.assertEqual(nodes["catalog"]["resource_scope"][0]["identity"],
                         "autobot.db")

    def test_an_answer_is_recorded_once_and_never_re_asked(self):
        policy = _AssessingPolicy(lambda view: [])
        nodes = self._orchestrate(policy,
                                  _unit("catalog", "Read the catalog."))
        self.assertEqual(len(policy.views), 1)
        self.assertIsNone(
            self.plan.authority_binding_for_node(nodes["catalog"]["node_id"]))
        self.assertIsNone(self._request(nodes["catalog"])["adopted_utc"])

    def test_no_answer_is_recorded_when_the_engineer_gave_none(self):
        policy = _AssessingPolicy(fail=True)
        self._orchestrate(policy, _unit("catalog", "Read the catalog."))
        self.assertEqual(len(policy.views), 3)
        self.assertEqual(self.plan.conn.execute(
            "SELECT COUNT(*) FROM meta WHERE key LIKE 'assessment:%'"
        ).fetchone()[0], 0)

    def test_the_coordinators_direct_unit_is_assessed_too(self):
        self._objective("obj-direct")
        policy = _AssessingPolicy()
        self._drive(policy, DeterministicCoordinatorPolicy(mode="DIRECT"))
        run = self.plan.active_orchestration_runs("obj-direct")[0]
        node = self.plan.orchestration_nodes(run["orchestration_id"])[0]
        self.assertEqual(len(policy.views), 1)
        self.assertEqual(
            adopted_verdict(self._request(node))["verdict"], "READY")
        self.assertIsNotNone(
            self.plan.authority_binding_for_node(node["node_id"]))


_REVIEW = {"class": "REQUEST_REVIEW", "node_key": "catalog-review",
           "review_of": "catalog", "title": "Catalog review",
           "description": "Check each catalog claim against its source."}


class ReviewUnitTests(_OrchestratedCase):
    """Step 6: a REQUEST_REVIEW is a review unit of its own: assessed,
    admitted as a review of the reviewed unit's frozen record, staffed
    independently, under the review contract (PROP-11, I-14)."""

    def test_a_review_request_becomes_a_review_unit(self):
        nodes = self._orchestrate(
            _AssessingPolicy(_verdict("NEEDS_OPERATOR",
                                      operator_action="hold")),
            _unit("catalog", "Read the catalog."), dict(_REVIEW))
        review = nodes["catalog-review"]
        self.assertEqual(review["organizational_role"], "reviewer")
        self.assertEqual(review["capability"], "verification")
        self.assertEqual(review["realization_kind"], "TASK_CONTRACT")
        self.assertEqual(review["work_profile"], "RESEARCH")
        self.assertEqual(review["description"],
                         "Check each catalog claim against its source.")
        edges = self.plan.edges_for_node(review["node_id"], "inbound")
        self.assertEqual([(e["source_node_id"], e["dependency_kind"])
                          for e in edges],
                         [(nodes["catalog"]["node_id"], "REVIEW_OF")])
        self.assertIsNotNone(self._request(review))

    def test_a_review_of_no_unit_is_refused_with_its_reason(self):
        self._objective("obj-rv")
        admission = CoordinatorService(
            self.plan,
            DeterministicCoordinatorPolicy(mode="ORCHESTRATOR_ELEVATED"),
            self.clock).admit_objective("obj-rv", instant(self.clock.now()))
        applicator = OrchestrationApplicator(
            self.plan, orchestration_id=admission["run"]["orchestration_id"])
        results = applicator.apply([dict(_REVIEW, review_of="missing")],
                                   instant(self.clock.now()))
        self.assertEqual(results[0]["status"], "REFUSED")
        self.assertIn("not in this run", results[0]["reason"])

    def test_a_review_unit_reviews_the_frozen_record(self):
        nodes = self._orchestrate(
            _AssessingPolicy(), _unit("catalog", "Read the catalog."),
            dict(_REVIEW), steps=4, freeze_prompts=True)
        reviewed = self.plan.authority_binding_for_node(
            nodes["catalog"]["node_id"])
        binding = self.plan.authority_binding_for_node(
            nodes["catalog-review"]["node_id"])
        self.assertIsNotNone(binding, "the review unit was admitted")
        row = self.plan.proposal(binding["proposal_id"])
        self.assertEqual(row["class"], "REQUEST_REVIEW")
        body = json.loads(row["body"])
        self.assertEqual(body["review_of"]["record_hash"],
                         reviewed["record_hash"])
        payload = json.loads(row["candidate"])
        self.assertEqual(payload["finalization_class"], "READ_ONLY")
        self.assertEqual(
            [(e["edge_id"], e["target"]) for e in payload["predecessors"]],
            [("review-of", reviewed["record_hash"])])
        prompt = prompts.frozen_specialist_prompt(payload, self.rt.store)
        self.assertIn(prompts.REVIEW_MARK, prompt)
        work = query.work_requirement(self.plan, binding["sequence_id"])
        authors = sorted(set(r["specialist_id"] for r in self.plan.conn.execute(
            "SELECT specialist_id FROM project_assignments"
            " WHERE sequence_id = ? AND status != 'ABANDONED'",
            (reviewed["sequence_id"],)).fetchall()))
        self.assertEqual(query.review_authors(
            self.plan, self.driver.ro, work), authors)


class StaffingRecordTests(_OrchestratedCase):
    """Step 8: work no project owns is staffed by the standing rule,
    recorded with the rule's id (PROP-6, D-TF-41)."""

    def test_a_unit_is_staffed_by_the_recorded_standing_rule(self):
        nodes = self._orchestrate(_AssessingPolicy(),
                                  _unit("catalog", "Read the catalog."))
        node_id = nodes["catalog"]["node_id"]
        rows = self.plan.conn.execute(
            "SELECT selection_path, decided_by, selected_reason"
            " FROM project_assignments WHERE orchestration_node_id = ?",
            (node_id,)).fetchall()
        self.assertTrue(rows, "the unit was staffed")
        reason = json.loads(rows[0]["selected_reason"])
        self.assertEqual(rows[0]["selection_path"], "OUTSIDE_SPECIALIST")
        self.assertEqual(rows[0]["decided_by"], "TASKFORCE")
        self.assertTrue(reason.get("node_fallback"))
        self.assertEqual(reason.get("rule"), STANDING_RULE_ID)


class ReviewCoverageTests(unittest.TestCase):
    """Step 6: an orchestrated run completes only when an EXAMINED review
    covers every research unit (I-14), at either granularity (OPEN-8)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = support.manual_clock()
        self.now = instant(self.clock.now())
        self.plan = PlanStore(Path(self.tmp.name) / "intelligence.db")
        self.verdicts = {}
        patcher = mock.patch(
            "intelligence.closure.review_verdict_of_sequence",
            lambda plan, sequence_id: self.verdicts.get(sequence_id))
        patcher.start()
        self.addCleanup(patcher.stop)
        # DEC-25: coverage also needs an accepting judgment; each review
        # here that examined its work accepts it.
        judged = mock.patch(
            "intelligence.closure.review_judgment_of_sequence",
            lambda plan, sequence_id: "ACCEPT"
            if self.verdicts.get(sequence_id) == "EXAMINED" else None)
        judged.start()
        self.addCleanup(judged.stop)

    def tearDown(self):
        self.plan.close()
        self.tmp.cleanup()

    def _run(self, mode="ORCHESTRATOR_ELEVATED"):
        self.plan.add_objective("obj-c", "Map it.", "operator", self.now)
        with self.plan.transaction() as cur:
            self.plan.record_coordinator_decision(
                cur, "cd_c", "obj-c", "test-policy/v1", "digest", mode, {},
                None, self.now)
            self.plan.create_orchestration_run(
                cur, "run_c", "obj-c", "cd_c", mode, "test", self.now)
        return "run_c"

    def _node(self, key, role=None, review=None, verdict=None):
        node_id = "nd_" + key
        with self.plan.transaction() as cur:
            self.plan.create_orchestration_node(
                cur, node_id, "run_c", key, self.now,
                work_profile="RESEARCH", realization_kind="TASK_CONTRACT",
                organizational_role=role)
            self.plan.update_node_status(cur, node_id, "COMPLETED", self.now)
            if review is not None:
                self.plan.create_orchestration_edge(
                    cur, "oe_" + key, "run_c", "nd_" + review, node_id,
                    "REVIEW_OF")
                self.plan.create_authority_binding(
                    cur, "ab_" + key, node_id, self.now,
                    sequence_id="sq_" + key)
                self.verdicts["sq_" + key] = verdict
        return node_id

    def _edge(self, source, target):
        with self.plan.transaction() as cur:
            self.plan.create_orchestration_edge(
                cur, "oe_%s_%s" % (source, target), "run_c", "nd_" + source,
                "nd_" + target, "ACCEPTED_ARTIFACT")

    def _unreviewed(self):
        return sorted(n["node_key"] for n in unreviewed_research_units(
            self.plan, self.plan.orchestration_nodes("run_c")))

    def test_research_without_a_review_is_unreviewed(self):
        self._run()
        self._node("catalog")
        self.assertEqual(self._unreviewed(), ["catalog"])

    def test_an_examined_review_covers_its_unit(self):
        self._run()
        self._node("catalog")
        self._node("catalog-review", "reviewer", "catalog", "EXAMINED")
        self.assertEqual(self._unreviewed(), [])

    def test_a_review_that_did_not_examine_covers_nothing(self):
        self._run()
        self._node("catalog")
        self._node("catalog-review", "reviewer", "catalog", "NOT_EXAMINED")
        self.assertEqual(self._unreviewed(), ["catalog"])

    def test_a_synthesis_review_covers_the_units_it_rests_on(self):
        self._run()
        self._node("catalog")
        self._node("ledger")
        self._node("synthesis")
        self._edge("catalog", "synthesis")
        self._edge("ledger", "synthesis")
        self._node("synthesis-review", "reviewer", "synthesis", "EXAMINED")
        self.assertEqual(self._unreviewed(), [])

    def test_the_run_cannot_complete_while_research_is_unreviewed(self):
        self._run()
        self._node("catalog")
        eligible, reason, _objective = can_complete_run(
            self.plan, None, "run_c")
        self.assertFalse(eligible)
        self.assertIn("without an EXAMINED review that accepts it: catalog",
                      reason)


class ResearchVerifierTests(unittest.TestCase):
    """Step 7: the registered research verifier judges a research result
    by the claims its session stated (PROP-10, I-11, I-13)."""

    def _verify(self, response):
        """Run the registered closure's exact bytes the way the verifier
        runner does: the context path as its argument, the conclusion as
        its last stdout line."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        script = root / "verify.py"
        script.write_bytes(RESEARCH_CHECK_SCRIPT)
        artifact = root / "result"
        artifact.write_bytes(response.encode("utf-8"))
        context = root / "context.json"
        context.write_text(json.dumps({"subject": {"artifacts": [
            {"file": str(artifact), "logical_path": "result",
             "content_sha256": "sha256:" + "0" * 64}]}}), encoding="utf-8")
        proc = subprocess.run([sys.executable, str(script), str(context)],
                              capture_output=True, cwd=str(root))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        line = proc.stdout.decode("utf-8").strip().splitlines()[-1]
        return json.loads(line)["autobot_verifier_result"]

    @staticmethod
    def _response(claims):
        return "I read the ledger.\n%s\n%s\n%s\n" % (
            prompts.CLAIMS_BEGIN, json.dumps(claims), prompts.CLAIMS_END)

    def test_a_result_without_claims_fails(self):
        result = self._verify("Done. Everything looks fine.")
        self.assertEqual(result["conclusion"], "FAIL")
        self.assertIn("no claims block", result["detail"])

    def test_a_result_that_read_nothing_fails(self):
        self.assertEqual(self._verify(self._response([]))["conclusion"],
                         "FAIL")

    def test_a_claim_that_cites_nothing_fails(self):
        result = self._verify(self._response([
            {"claim_id": "c1", "statement": "Sequences start PENDING.",
             "sources": ["src/autobot/models.py:12"]},
            {"claim_id": "c2", "statement": "Attempts retry twice.",
             "sources": []}]))
        self.assertEqual(result["conclusion"], "FAIL")
        self.assertIn("claim c2 cites no source", result["detail"])

    def test_a_result_whose_claims_cite_their_sources_passes(self):
        result = self._verify(self._response([
            {"claim_id": "c1", "statement": "Sequences start PENDING.",
             "sources": ["src/autobot/models.py:12"]}]))
        self.assertEqual(result["conclusion"], "PASS")
        self.assertIn("OPEN-9", result["detail"])

    def test_a_malformed_block_fails(self):
        result = self._verify("%s\nnot json\n%s" % (prompts.CLAIMS_BEGIN,
                                                    prompts.CLAIMS_END))
        self.assertEqual(result["conclusion"], "FAIL")

    def test_the_checker_reads_the_claims_contracts_markers(self):
        text = RESEARCH_CHECK_SCRIPT.decode("utf-8")
        self.assertIn('BEGIN = "%s"' % prompts.CLAIMS_BEGIN, text)
        self.assertIn('END = "%s"' % prompts.CLAIMS_END, text)

    def test_seed_v2_registers_the_research_verifier(self):
        self.assertEqual(SEED_VERSION, "pilot-read-only-v2")
        objects = dict(all_seed_objects())
        registration = objects["verifier/research-checker"]
        self.assertEqual(registration["verifier_id"], RESEARCH_VERIFIER_ID)
        self.assertEqual(registration["closure"]["script_sha256"],
                         content_address(RESEARCH_CHECK_SCRIPT))
        schemas = load_schemas(str(SCHEMAS_DIR))
        result = validate_payload("VerifierRegistration", registration,
                                  schemas)
        self.assertTrue(result.ok, result.codes())
        # The v1 objects are unchanged.
        self.assertEqual(
            objects["verifier/registry-checker"]["closure"]["script_sha256"],
            content_address(LIVE_PASS_SCRIPT))
        self.assertEqual(
            objects["verifier/registry-checker"]["registration_id"],
            "rg_" + "c1".rjust(32, "0"))

    def test_a_research_contract_binds_the_verifier_where_registered(self):
        def ids(payload):
            return [a["assertion_id"] for a in payload[
                "acceptance_assertions"]["ids_and_environment_constraints"]]

        env = _by_class_environment()
        self.assertNotIn(RESEARCH_ASSERTION_ID, ids(
            compile_proposal(_proposal("RESEARCH"), env, _Clock())))
        env.verifier_ids = env.verifier_ids | {RESEARCH_VERIFIER_ID}
        payload = compile_proposal(_proposal("RESEARCH"), env, _Clock())
        bound = [a for a in payload["acceptance_assertions"][
            "ids_and_environment_constraints"]
            if a["assertion_id"] == RESEARCH_ASSERTION_ID]
        self.assertEqual(bound, [{"assertion_id": RESEARCH_ASSERTION_ID,
                                  "verifier_id": RESEARCH_VERIFIER_ID,
                                  "mode": "DETERMINISTIC"}])
        self.assertNotIn(RESEARCH_ASSERTION_ID, ids(
            compile_proposal(_proposal(), env, _Clock())))
        result = validate_payload("TaskContractRecord", payload,
                                  load_schemas(str(SCHEMAS_DIR)))
        self.assertTrue(result.ok, result.codes())


class ConfiguredCatalogTests(unittest.TestCase):
    """The repository's own catalog can run the seven-stream objective:
    five research sessions at once beside the reviewer, and the synthesis
    (a builder) on the Opus specialist (OPEN-4, set 2026-11-27)."""

    def setUp(self):
        from intelligence import runtime
        if runtime.tomllib is None:
            self.skipTest("no TOML reader in this interpreter")
        root = Path(__file__).resolve().parents[2]
        self.pool = runtime.build_pool(runtime._load_config(root))

    def test_the_research_specialist_runs_five_sessions_at_once(self):
        self.assertEqual(
            self.pool.profile("luna-investigator")["max_concurrent"], 5)

    def test_a_synthesis_builder_lands_on_the_opus_specialist(self):
        profile = self.pool.profile("opus-counsel")
        self.assertIn(("architecture", "builder"),
                      [tuple(offer) for offer in profile["offers"]])
        self.assertEqual(profile["route_name"], "opus-4-6-1m")


class UnitBridgeTests(unittest.TestCase):
    """Step 5: a unit's contract is the unit's (I-2 to I-4); the Engineer's
    project workstreams keep their legacy shape."""

    NODE = {"node_id": "nd_a", "node_key": "catalog",
            "work_profile": "RESEARCH", "organizational_role": "investigator",
            "realization_kind": "TASK_CONTRACT", "capability": "research",
            "execution_profile": "luna-research/v1",
            "description": "Read the catalog.", "resource_scope": _DB_SCOPE}

    def test_a_research_unit_carries_its_dimensions(self):
        req = node_to_proposal(self.NODE, "Map the plane.",
                               guidance="Read it this way.")["requirement"]
        self.assertEqual(req["work_profile"], "RESEARCH")
        self.assertEqual(req["execution_profile"], "luna-research/v1")
        self.assertEqual(req["resource_scope"][0]["identity"], "autobot.db")
        self.assertEqual(req["objective"], "Read the catalog.")
        self.assertEqual(req["guidance"], "Read it this way.")

    def test_without_guidance_the_instruction_is_the_guidance(self):
        req = node_to_proposal(self.NODE, "Map the plane.")["requirement"]
        self.assertEqual(req["guidance"], "Read the catalog.")

    def test_an_invalid_scope_is_refused_not_dropped(self):
        node = dict(self.NODE, resource_scope=[{"kind": "WEB_SOURCE"}])
        with self.assertRaises(ValueError):
            node_to_proposal(node, "Map the plane.")

    def test_legacy_workstreams_keep_their_dimensions_on_the_workstream(self):
        ws = {"workstream_key": "legacy", "work_profile": "RESEARCH",
              "description": "Read the catalog."}
        req = workstream_to_proposal(ws, "Map the plane.", "pj-1")[
            "requirement"]
        self.assertNotIn("work_profile", req)
        self.assertEqual(req["objective"], "Map the plane.")


class UnitInputNamingTests(unittest.TestCase):
    """Step 5: a dependent unit receives each accepted input under the key
    of the unit that produced it (I-7)."""

    def test_an_input_is_named_by_its_unit_key(self):
        ro = sqlite3.connect(":memory:")
        ro.row_factory = sqlite3.Row
        ro.executescript(
            "CREATE TABLE released_edges (edge_kind TEXT, edge_value TEXT,"
            " predecessor_sequence_id TEXT);"
            "CREATE TABLE attempts (attempt_id TEXT, sequence_id TEXT,"
            " state TEXT);"
            "CREATE TABLE attempt_artifacts (attempt_id TEXT,"
            " content_sha256 TEXT);"
            "INSERT INTO released_edges VALUES ('RECORD', 'rh_1', 'sq_1');"
            "INSERT INTO attempts VALUES ('at_1', 'sq_1', 'VERIFIED');"
            "INSERT INTO attempt_artifacts VALUES ('at_1', 'sha256:x');")
        plan = types.SimpleNamespace(
            workstream_of_sequence=lambda sequence_id: None,
            node_of_sequence=lambda sequence_id: {"node_key": "catalog"})
        store = types.SimpleNamespace(get=lambda address: b"accepted")
        fake = types.SimpleNamespace(ro=ro, plan=plan, store=store)
        inputs = Taskforce.predecessor_inputs(fake, {"predecessors": [
            {"edge_kind": "RECORD", "target": "rh_1"}]})
        self.assertEqual([i["name"] for i in inputs], ["catalog"])
        ro.close()


if __name__ == "__main__":
    unittest.main()
