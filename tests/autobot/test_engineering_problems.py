"""Engineering problems: nothing waits on you, and problems that need
engineering prompt the Engineer.

Design addendum autobot-stuck-units-and-retention-design-20261127.md §22, at
your words B17 ("im looking for this system to not wait for my input") and
B18 ("the prompts should be generated based on if the problems exist that
require engineering"), approved and built as DEC-29 to DEC-40 (B19).

One sentence per test. Halts are driven on the fake transport, as in
test_stuck_units: a session's result lacks a witness its frozen contract
requires, and once the evidence window passes authority halts the
sequence. The live transport is never broken to get there.
"""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import support
from autobot.models import instant

from intelligence import PlanStore
from intelligence import deployment
from intelligence import outcomes as units
from intelligence import problems
from intelligence.engineer import EngineerService
from intelligence.orchestrator import OrchestratorPlanningView
from intelligence.orchestrator_policy import (
    ORCHESTRATOR_SYSTEM_PROMPT,
    _render_orchestrator_view,
)

from test_stuck_units import (
    OBJECTIVE,
    _CATALOG,
    _Case,
    _Delegator,
    _Engineer,
    _complete_when_done,
    _repair,
    _result,
    _review,
    _unit,
)


def _transcript(*tools):
    """A Claude Code session transcript whose assistant turns used
    ``tools`` (JSON lines, as the provider writes them)."""
    lines = []
    for name in tools:
        lines.append(json.dumps({
            "type": "assistant",
            "message": {"content": [{"type": "tool_use", "name": name,
                                     "input": {}}]}}))
    return ("\n".join(lines) + "\n").encode("utf-8")


def _read_only_result(*tools):
    """A result whose session read with its own file tools and ran no
    command: no command-governance decisions (obj-12) and a transcript
    that shows why."""
    result = _result(governed=False)
    result["witness_files"] = [
        w for w in result["witness_files"] if w[0] != "obj-13"] + [
        ("obj-13", "agent_clis", _transcript(*tools))]
    return result


class _Diagnoses(_Engineer):
    """Diagnoses every engineering problem with one scripted verdict, and
    counts how often it is asked."""

    def __init__(self, verdict, **fields):
        _Engineer.__init__(self)
        self.verdict = verdict
        self.fields = fields
        self.asked = []

    def diagnose(self, view):
        self.asked.append(view)
        return [dict({"problem_id": p["problem_id"],
                      "verdict": self.verdict,
                      "diagnosis": "the scripted diagnosis"}, **self.fields)
                for p in view["problems"]]


class _Fixer(_Diagnoses):
    """Diagnoses every problem as a FIX, and as Project Manager of the
    standing objective proposes the fix each FIX finding names, citing it
    (I-30): read-only work here, so the fake transport carries it
    through."""

    def __init__(self):
        _Diagnoses.__init__(self, "FIX", fix={
            "summary": "switch the session's own file tools off",
            "affected_paths": ["src/intelligence/taskforce.py"],
            "acceptance": ["the next session's transcript shows commands"]})
        self.views = []

    def plan(self, view):
        self.views.append(view)
        standing = [o for o in view.objectives if o.get("standing")]
        out = []
        for finding in view.findings:
            if finding.get("role") != problems.PROBLEM_FINDING_ROLE or \
                    not standing:
                continue
            out.append({
                "class": "INVESTIGATE",
                "objective_id": standing[0]["objective_id"],
                "rationale": "the fix the diagnosis names",
                "snapshot": {"entries": view.snapshot["entries"],
                             "head_hash": view.snapshot["head_hash"]},
                "provenance": {"findings": [finding["finding_id"]],
                               "events": []},
                "requirement": {
                    "objective": "Make the fix: %s"
                                 % finding["suggested_follow_up"],
                    "capability": "research",
                    "roles": {"investigator": {
                        "required": True,
                        "success_outcomes": ["success"]}},
                    "guidance": "Make the fix the finding names."}})
        return out


def _never(view):
    """A Delegator that never decides anything about a stuck unit."""
    return []


class _ProblemCase(_Case):

    def _problems(self):
        return {p["node_key"]: p for p in problems.run_problems(
            self.plan, self.driver.ro, self._run()["orchestration_id"],
            self.driver.problem_context)}

    def _stuck(self):
        return {o["node_key"]: o for o in problems.stuck_outcomes(
            self.plan, self.driver.ro, self._nodes().values(),
            self.driver.problem_context)}

    def _standing(self):
        objective_id, _created = problems.ensure_standing_objective(
            self.plan, instant(self.clock.now()))
        return objective_id


class ProblemTests(_ProblemCase):
    """DEC-29: a stuck unit whose cause needs engineering is an engineering
    problem, its cause in words from records that already exist."""

    def test_an_evidence_halt_is_an_engineering_problem(self):
        self._drive(_Delegator(_CATALOG, _never),
                    {"investigator": [_result(governed=False)]})
        problem = self._problems()["catalog"]
        self.assertEqual(problem["kind"], "evidence")
        self.assertIn("could not be certified", problem["cause"])
        self.assertIn("command governance decisions", problem["cause"])

    def test_the_cause_says_the_session_ran_no_governed_command(self):
        self._drive(_Delegator(_CATALOG, _never),
                    {"investigator": [_read_only_result(
                        "Read", "Read", "Glob")]})
        cause = self._problems()["catalog"]["cause"]
        self.assertIn("the session ran no governed command", cause)
        self.assertIn("Read x2", cause)

    def test_a_planning_outcome_is_no_engineering_problem(self):
        outcome = {"node_id": "nd_a", "node_key": "catalog",
                   "outcome": "O13", "reason": "no source holds it"}
        self.assertIsNone(problems.problem_of(None, None, outcome))

    def test_the_transcript_tools_are_counted_for_both_providers(self):
        codex = b"\n".join([
            json.dumps({"type": "response_item", "payload": {
                "type": "function_call", "name": "shell"}}).encode("utf-8"),
            json.dumps({"type": "item.completed", "item": {
                "type": "CommandExecution", "id": "exec-1"}}).encode("utf-8")])
        self.assertEqual(problems.tool_counts(_transcript("Bash", "Read")),
                         {"Bash": 1, "Read": 1})
        self.assertEqual(problems.tool_counts(codex), {"shell": 2})
        self.assertIsNone(problems.tool_counts(b"not a record"))


class PromptTests(_ProblemCase):
    """DEC-30, I-29: the Engineer is prompted only when a problem exists,
    once per problem."""

    def test_a_run_with_no_problem_never_prompts_the_engineer(self):
        engineer = _Diagnoses("TRANSIENT")
        self._drive(_Delegator(_CATALOG, _complete_when_done),
                    {"investigator": [_result()], "reviewer": [_review()]},
                    engineer=engineer)
        self.assertEqual(self._run()["status"], "COMPLETED", self._snapshot())
        self.assertEqual(engineer.asked, [])

    def test_a_problem_is_diagnosed_once(self):
        engineer = _Diagnoses("EXTERNAL", external="the catalog's ACL")
        self._drive(_Delegator(_CATALOG, _never),
                    {"investigator": [_result(governed=False)]},
                    engineer=engineer)
        self.driver.run_until_stable(max_steps=64)
        self.clock.advance(600)
        self.driver.run_until_stable(max_steps=64)
        self.assertEqual(len(engineer.asked), 1)
        self.assertEqual(self._problems()["catalog"]["verdict"], "EXTERNAL")


class VerdictTests(_ProblemCase):
    """DEC-31, DEC-33: what each verdict lets the Delegator do."""

    def test_while_the_engineer_diagnoses_only_a_retirement_applies(self):
        self.assertEqual(problems.permits_for("O7", problems.ASKED),
                         (units.RETIRE_UNIT,))
        self.assertEqual(problems.permits_for("O7", problems.FIX_IN_PROGRESS),
                         (units.RETIRE_UNIT,))

    def test_a_transient_problem_permits_running_the_unit_again(self):
        self._drive(_Delegator(_CATALOG, _never),
                    {"investigator": [_result(governed=False)]})
        catalog = self._stuck()["catalog"]
        self.assertEqual(catalog["problem"]["state"], problems.TRANSIENT)
        self.assertEqual(catalog["permits"],
                         [units.RETRY_UNIT, units.RETIRE_UNIT])

    def test_an_external_problem_permits_a_revision_or_retirement(self):
        self._drive(_Delegator(_CATALOG, _never),
                    {"investigator": [_result(governed=False)]},
                    engineer=_Diagnoses("EXTERNAL",
                                        external="the catalog's ACL"))
        catalog = self._stuck()["catalog"]
        self.assertEqual(catalog["problem"]["state"], problems.EXTERNAL)
        self.assertEqual(catalog["permits"],
                         [units.REVISE_UNIT, units.RETIRE_UNIT])
        self.assertIn("the catalog's ACL", catalog["problem"]["note"])

    def test_a_fix_without_a_standing_objective_is_named_not_awaited(self):
        self._drive(_Delegator(_CATALOG, _never),
                    {"investigator": [_result(governed=False)]},
                    engineer=_Fixer())
        catalog = self._stuck()["catalog"]
        self.assertEqual(catalog["problem"]["state"], problems.EXTERNAL)
        self.assertIn("no standing engineering objective",
                      catalog["problem"]["note"])

    def test_a_fix_that_would_change_a_frozen_surface_is_external(self):
        item, why = problems.validate_diagnosis(
            {"problem_id": "ep_1", "verdict": "FIX", "diagnosis": "d",
             "fix": {"summary": "s",
                     "affected_paths": ["src/autobot/sequencer.py"]}},
            {"ep_1"})
        self.assertIsNone(why)
        self.assertEqual(item["verdict"], "EXTERNAL")
        self.assertIn("frozen authority surface", item["external"])

    def test_the_frozen_surfaces_are_matched_by_path(self):
        self.assertEqual(problems.touches_frozen_surface(
            ["src/intelligence/taskforce.py"]), [])
        self.assertEqual(problems.touches_frozen_surface(
            ["src/autobot/autoswarm_transport.py"]), [])
        self.assertIn("src/autobot/sequencer.py",
                      problems.touches_frozen_surface(["src/autobot"]))
        self.assertIn("src/contract_library", problems.touches_frozen_surface(
            ["src/contract_library/digests.py"]))


class FixLoopTests(_ProblemCase):
    """DEC-31, DEC-32, DEC-34, I-30, I-31: an O7 driven through the whole
    loop. The Engineer diagnoses a FIX, its own finding reaches its planning
    cycle under the standing objective, its fix runs, and once the fix is
    in effect the Delegator runs the unit again and the run completes."""

    def _loop(self):
        self._standing()
        engineer = _Fixer()
        self._drive(_Delegator(_CATALOG, _repair(units.RETRY_UNIT)),
                    {"investigator": [_result(governed=False), _result(),
                                      _result()],
                     "reviewer": [_review()]},
                    engineer=engineer)
        return engineer

    def test_the_fix_is_the_engineers_finding_under_the_standing_objective(
            self):
        engineer = self._loop()
        finding = self.plan.conn.execute(
            "SELECT * FROM findings WHERE role = ?",
            (problems.PROBLEM_FINDING_ROLE,)).fetchone()
        self.assertIsNotNone(finding, "the FIX was recorded as a finding")
        self.assertIn(problems.STANDING_OBJECTIVE_ID, finding["statement"])
        seen = [f["finding_id"] for v in engineer.views for f in v.findings]
        self.assertIn(finding["finding_id"], seen,
                      "the Engineer's planning cycle saw its own finding")

    def test_the_fix_runs_and_the_unit_runs_again_once_it_is_in_effect(self):
        self._loop()
        fix = self.plan.conn.execute(
            "SELECT * FROM proposals WHERE objective_id = ? AND class ="
            " 'INVESTIGATE'", (problems.STANDING_OBJECTIVE_ID,)).fetchone()
        self.assertIsNotNone(fix, "the Engineer proposed the fix")
        self.assertEqual(self._state(fix["sequence_id"]), "COMPLETED")
        problem = self._problems()["catalog"]
        self.assertEqual(problem["state"], problems.FIX_IN_EFFECT)
        retries = units.unit_decisions(self.plan, classes=(units.RETRY_UNIT,))
        self.assertEqual(len(retries), 1)
        self.assertEqual(self._run()["status"], "COMPLETED", self._snapshot())

    def test_the_fix_finding_has_its_owner_before_a_planner_takes_it(self):
        """Work order 6 (D-TF-122): the FIX finding is admitted after the
        step has given out owners, and the Engineer's planning cycle may
        take it in that same step. It gets its owner when it is admitted."""
        from intelligence import ownership
        self._loop()
        finding = self.plan.conn.execute(
            "SELECT * FROM findings WHERE role = ?",
            (problems.PROBLEM_FINDING_ROLE,)).fetchone()
        owner = ownership.ownership(self.plan, finding["finding_id"])
        self.assertIsNotNone(owner, "the FIX finding has no owner")
        self.assertEqual((owner["owner_role"], owner["assigned_utc"]),
                         ("ENGINEER", finding["admitted_utc"]))

    def test_the_standing_objective_stays_open(self):
        self._loop()
        self.assertEqual(
            self.plan.objective(problems.STANDING_OBJECTIVE_ID)["status"],
            "ACTIVE")


class StandingObjectiveTests(_ProblemCase):
    """DEC-32, DEC-40, I-29: the standing objective is authored once, never
    routed, never wakes the Engineer by itself, and its limits renew at each
    driver start."""

    def test_it_is_authored_once_and_consumed_at_once(self):
        first = self._standing()
        again, created = problems.ensure_standing_objective(
            self.plan, instant(self.clock.now()))
        self.assertEqual(first, again)
        self.assertFalse(created)
        self.assertIsNotNone(
            self.plan.objective(first)["consumed_in_cycle"],
            "it never wakes the Engineer by itself")

    def test_the_coordinator_never_routes_it(self):
        self._standing()
        self._drive(_Delegator(_CATALOG, _complete_when_done),
                    {"investigator": [_result()], "reviewer": [_review()]},
                    halt=False)
        routed = self.plan.conn.execute(
            "SELECT COUNT(*) AS n FROM orchestration_runs WHERE"
            " objective_id = ?", (problems.STANDING_OBJECTIVE_ID,)).fetchone()
        self.assertEqual(routed["n"], 0)

    def test_its_limits_renew_at_each_driver_start(self):
        objective_id = self._standing()
        limits = problems.renew_standing_limits(self.plan,
                                                instant(self.clock.now()))
        used = self.plan.budget_usage(objective_id)
        self.assertEqual(limits["max_contracts"], used["contracts"] + 6)
        self.assertEqual(limits["max_repairs"], used["repairs"] + 4)

    def test_completing_a_fix_project_keeps_the_objective(self):
        objective_id = self._standing()
        engine = EngineerService(self.plan, None, self.env, self.clock,
                                 _Engineer())
        proposal = {"class": "PROJECT_COMPLETE", "objective_id": objective_id,
                    "rationale": "the fix is done",
                    "snapshot": {"entries": 0, "head_hash": None},
                    "provenance": {"findings": [], "events": []}}
        result = engine._dispose(proposal, None, None,
                                 instant(self.clock.now()))
        self.assertTrue(result[0]["objective_stays"])
        self.assertEqual(self.plan.objective(objective_id)["status"], "ACTIVE")


class DelegatorViewTests(_ProblemCase):
    """DEC-33, DEC-35: the Delegator sees each problem's cause and state,
    and nothing in its view is the operator's."""

    def test_the_view_carries_the_problem_and_nothing_is_yours(self):
        delegator = self._drive(_Delegator(_CATALOG, _never),
                                {"investigator": [_result(governed=False)]})
        shown = [o for v in delegator.views for o in v.unit_outcomes
                 if o["node_key"] == "catalog"]
        self.assertTrue(shown)
        self.assertEqual(shown[-1]["problem"]["kind"], "evidence")
        self.assertTrue(all(o.get("yours") is None
                            for v in delegator.views for o in v.unit_outcomes))

    def test_the_prompt_teaches_engineering_problems_and_no_operator(self):
        prompt = " ".join(ORCHESTRATOR_SYSTEM_PROMPT.split())
        self.assertIn("engineering problem", prompt)
        self.assertIn("Nothing waits on the operator", prompt)
        self.assertNotIn("is left to the operator", prompt)

    def test_a_problem_and_the_open_problems_are_rendered(self):
        problem = {"problem_id": "ep_1", "kind": "evidence",
                   "cause": "the session ran no governed command",
                   "state": "asked", "words": "the Engineer is diagnosing it",
                   "provider": "claude-code", "node_key": "catalog"}
        text = _render_orchestrator_view(OrchestratorPlanningView(
            objectives=[], projects=[], taskforce_state={},
            unit_outcomes=[{"node_id": "nd_a", "node_key": "catalog",
                            "outcome": "O7", "label": units.LABELS["O7"],
                            "reason": "r", "permits": [units.RETIRE_UNIT],
                            "problem": problem}],
            open_problems=[problem], closing=True))
        self.assertIn("engineering problem ep_1", text)
        self.assertIn("## Open engineering problems", text)
        self.assertIn("it ran on claude-code", text)
        self.assertIn("## The run cannot move by itself", text)


class NoWaitTests(_ProblemCase):
    """DEC-35: nothing a run needs waits on you."""

    def test_a_spent_repairs_budget_is_final_for_the_run(self):
        outcome = {"node_id": "nd_a", "node_key": "catalog", "outcome": "O7",
                   "label": units.LABELS["O7"], "reason": "r",
                   "permits": [units.RETRY_UNIT, units.RETIRE_UNIT]}
        why = units.refusal(units.RETRY_UNIT, {"node_id": "nd_a"}, outcome,
                            repairs_headroom=0)
        self.assertIn("refused for the rest of the run", why)
        self.assertNotIn("your", why)

    def test_a_verified_fix_unpublished_is_external(self):
        work = [{"status": "ADMITTED", "sequence_id": "sq_fix"}]
        with mock.patch.object(problems, "_fix_work", return_value=work), \
                mock.patch.object(problems, "_sequence",
                                  return_value={"state": "VERIFIED"}):
            state = problems.fix_state(None, None, "fnd:x",
                                       problems.ProblemContext())
            published = problems.fix_state(
                None, None, "fnd:x", problems.ProblemContext(
                    repo_path="repo", self_update=True))
        self.assertEqual(state["state"], problems.EXTERNAL)
        self.assertIn("publishing it is not set up", state["note"])
        self.assertEqual(published["state"], problems.FIX_IN_PROGRESS)

    def test_a_published_fix_the_driver_does_not_run_yet_waits(self):
        work = [{"status": "ADMITTED", "sequence_id": "sq_fix"}]
        context = problems.ProblemContext()
        context._self_repo = True
        with mock.patch.object(problems, "_fix_work", return_value=work), \
                mock.patch.object(problems, "_sequence",
                                  return_value={"state": "COMPLETED"}), \
                mock.patch.object(problems, "_published_commit",
                                  return_value="c" * 40), \
                mock.patch.object(problems, "_self_update_failure",
                                  return_value=None), \
                mock.patch.object(context, "in_effect", return_value=False):
            state = problems.fix_state(None, None, "fnd:x", context)
        self.assertEqual(state["state"], problems.FIX_PUBLISHED)
        self.assertEqual(state["pending_commits"], ["c" * 40])


class IntegrityTests(unittest.TestCase):
    """DEC-37: an integrity-halted unit re-runs at most once, never with the
    specialist whose session failed it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.plan = PlanStore(Path(self.tmp.name) / "intelligence.db")

    def tearDown(self):
        self.plan.close()
        self.tmp.cleanup()

    def test_it_re_runs_once(self):
        self.assertEqual(problems.permits_for("O8", problems.TRANSIENT),
                         (units.RETRY_UNIT, units.RETIRE_UNIT))
        self.assertEqual(problems.permits_for(
            "O8", problems.FIX_IN_EFFECT, integrity_retried=True),
            (units.REVISE_UNIT, units.RETIRE_UNIT))

    def test_its_rerun_excludes_the_specialist_that_failed_it(self):
        body = {"class": units.RETRY_UNIT, "node_id": "nd_a",
                "outcome": "O8", "orchestration_id": "run_a",
                "effect": {"exclude_specialists": ["sp_failed"]}}
        with self.plan.transaction() as cur:
            cur.execute(
                "INSERT INTO proposals (proposal_id, cycle_id, class,"
                " objective_id, status, rationale, body, snapshot_entries,"
                " created_utc, decided_utc, origin_kind, origin_id) VALUES"
                " ('prop:a', ?, ?, 'obj-a', 'APPLIED', 'again', ?, 0,"
                " '2026-11-28T00:00:00Z', '2026-11-28T00:00:00Z',"
                " 'ORCHESTRATION_NODE', 'nd_a')",
                (self.plan.orchestration_sentinel_cycle(), units.RETRY_UNIT,
                 json.dumps(body)))
        self.assertEqual(problems.excluded_specialists(self.plan, "nd_a"),
                         ["sp_failed"])


class EndStateTests(_ProblemCase):
    """DEC-36, I-34: every run ends by itself. Told once that the run cannot
    move, a Delegator that decides nothing leaves the driver to retire what
    is stuck and complete the run with its gaps named."""

    def _stuck_run(self):
        delegator = _Delegator(_CATALOG, _never)
        self._drive(delegator, {"investigator": [_result(governed=False)]},
                    engineer=_Diagnoses("EXTERNAL",
                                        external="the catalog's ACL"))
        self.driver.run_until_stable(max_steps=64, end_state=True)
        return delegator

    def test_the_delegator_is_told_once_that_the_run_cannot_move(self):
        delegator = self._stuck_run()
        self.assertEqual(sum(1 for v in delegator.views if v.closing), 1)

    def test_the_driver_retires_what_is_stuck_and_completes_the_run(self):
        self._stuck_run()
        nodes = self._nodes()
        self.assertEqual(nodes["catalog"]["status"], "CANCELLED")
        self.assertEqual(self._run()["status"], "COMPLETED", self._snapshot())
        self.assertEqual(self.plan.objective(OBJECTIVE)["status"], "COMPLETE")
        retired = {u["node_key"]: u["reason"]
                   for u in units.retired_units(
                       self.plan, self._run()["orchestration_id"])}
        self.assertIn("no move left", retired["catalog"])
        self.assertIn("the catalog's ACL", retired["catalog"])

    def test_unreviewed_research_is_named_not_held_open(self):
        self._drive(_Delegator(_CATALOG, _never),
                    {"investigator": [_result()],
                     "reviewer": [_review("NOT_EXAMINED")]}, halt=False)
        (asked,) = self.driver.end_state()
        self.assertTrue(asked["asked"])
        # The Delegator is told the run cannot move, and decides nothing.
        self.driver.run_until_stable(max_steps=64)
        (ended,) = self.driver.end_state()
        self.assertEqual(ended["status"], "APPLIED", ended)
        self.assertEqual(ended["unreviewed_research"], ["catalog"])
        self.assertEqual(self._run()["status"], "COMPLETED", self._snapshot())
        self.assertEqual(self.driver.end_state(), [], "nothing is left open")


def _git(root, *args):
    proc = subprocess.run(["git", "-C", str(root)] + list(args),
                          capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError("git %s: %s" % (args, proc.stderr))
    return proc.stdout.strip()


class DeploymentTests(unittest.TestCase):
    """DEC-38: a published fix to the driver's own code takes effect through
    a checked restart of a clean checkout, never of a working tree with
    uncommitted changes."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "repo"
        self.old, self.new = support.init_git_repo(self.root)
        _git(self.root, "checkout", "-q", "--detach", self.old)
        _git(self.root, "update-ref", "refs/heads/main", self.new)

    def tearDown(self):
        self.tmp.cleanup()

    def _driver(self, self_update=True):
        """A driver shell holding only what ``self_update`` reads."""
        from intelligence.driver import ContinuousDriver
        driver = ContinuousDriver.__new__(ContinuousDriver)
        driver.problem_context = problems.ProblemContext(
            code_root=self.root, code_revision=self.old,
            repo_path=self.root, self_update=self_update)
        driver.engineer = mock.Mock()
        driver.engineer.environment.declaration = {
            "canonical_ref": "refs/heads/main"}
        driver.clock = support.manual_clock()
        driver.plan = mock.MagicMock()
        driver.engineering_problems = lambda: [{
            "state": problems.FIX_PUBLISHED, "pending_commits": [self.new]}]
        return driver

    def test_the_git_reads(self):
        self.assertEqual(deployment.revision(self.root), self.old)
        self.assertEqual(deployment.ref_commit(self.root, "refs/heads/main"),
                         self.new)
        self.assertTrue(deployment.is_ancestor(self.old, self.new, self.root))
        self.assertFalse(deployment.is_ancestor(self.new, self.old, self.root))
        self.assertTrue(deployment.same_repository(self.root, self.root))
        self.assertTrue(deployment.clean(self.root))

    def test_a_clean_checkout_moves_to_the_fix_after_its_check(self):
        driver = self._driver()
        with mock.patch.object(deployment, "self_check",
                               return_value=(True, "")):
            restart = driver.self_update()
        self.assertEqual(restart["from"], self.old)
        self.assertEqual(restart["to"], self.new)
        self.assertEqual(deployment.revision(self.root), self.new)

    def test_a_failed_check_moves_the_checkout_back(self):
        driver = self._driver()
        with mock.patch.object(deployment, "self_check",
                               return_value=(False, "ImportError: boom")):
            self.assertIsNone(driver.self_update())
        self.assertEqual(deployment.revision(self.root), self.old)

    def test_uncommitted_changes_are_never_moved(self):
        (self.root / "docs" / "architecture" / "chapter1" / "one.txt"
         ).write_text("changed\n", encoding="utf-8")
        driver = self._driver()
        self.assertIsNone(driver.self_update())
        self.assertEqual(deployment.revision(self.root), self.old)

    def test_without_self_update_nothing_moves(self):
        self.assertIsNone(self._driver(self_update=False).self_update())
        self.assertEqual(deployment.revision(self.root), self.old)

    def test_a_restart_resumes_without_new_intent(self):
        argv = deployment.resume_argv(
            ["engineer", "--objective", "Do it", "--objective-id", "obj-1",
             "--max-contracts=18", "--coordinator", "--orchestrator",
             "--trace"], python="py")
        self.assertEqual(argv, ["py", "-m", "intelligence.cli", "engineer",
                                "--coordinator", "--orchestrator", "--trace"])


if __name__ == "__main__":
    unittest.main()
