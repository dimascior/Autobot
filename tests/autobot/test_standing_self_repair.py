"""The standing engineering objective as Autobot's self-repair scope, and
self-deployment through the existing deployment architecture (work order 5,
2026-12-03, sections 9, 10, 11 and 23).

One sentence per test. The standing objective is bound to Autobot's own
repository by a recorded scope. It receives the self-repair objectives the
Engineer proposes through ObjectiveCandidate admission, under one
deterministic rule. Their verified fix work may use the standing
publication allowance only inside the scope's repository, target ref and
count, and nobody who reasons can grant or widen it. A received fix is put
in effect only once its objective is FULFILLED. The restarted driver
imports the deployed code, keeps its closing record, and, as its first act,
records what the fix's own tests show from that code.
"""

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import support
from autobot.models import instant

from intelligence import candidates, deployment, ownership, problems
from intelligence.coordinator import (
    CoordinatorService,
    DeclaredRealizationCoordinatorPolicy,
)
from intelligence.findings import admit_finding
from intelligence.planstore import PlanStore


def _git(root, *args):
    proc = subprocess.run(["git", "-C", str(root)] + list(args),
                          capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError("git %s: %s" % (args, proc.stderr))
    return proc.stdout.strip()


def _other_repository(path):
    """A repository of another history: its root commit is not the fixture
    repository's, whatever second both were made in."""
    Path(path).mkdir(parents=True)
    _git(path, "init", "-q", "-b", "main")
    (Path(path) / "other.txt").write_text("another history\n",
                                          encoding="utf-8")
    _git(path, "add", "other.txt")
    _git(path, "-c", "user.email=o@test.invalid", "-c", "user.name=other",
         "commit", "-q", "-m", "another root")
    return path


class _Case(unittest.TestCase):
    """A plan store, a real git repository (main at commit A, commit B an
    object), and the standing objective with its scope bound to it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.repo = self.dir / "repo"
        self.old, self.new = support.init_git_repo(self.repo)
        self.plan = PlanStore(str(self.dir / "intelligence.db"))
        self.clock = support.manual_clock()
        self.now = instant(self.clock.now())

    def tearDown(self):
        self.plan.close()
        self.tmp.cleanup()

    def _standing(self, repo=None):
        objective_id, _created = problems.ensure_standing_objective(
            self.plan, self.now)
        scope = problems.standing_scope_record(repo or self.repo)
        digest = problems.record_standing_scope(self.plan, scope, self.now)
        return objective_id, scope, digest

    def _parent(self, objective_id="obj-review", mode="ENGINEER_ELEVATED"):
        self.plan.add_objective(objective_id, "Review the admission rule.",
                                "operator", self.now, realization=mode)
        CoordinatorService(self.plan, DeclaredRealizationCoordinatorPolicy(),
                           self.clock).admit_objective(objective_id, self.now)
        cycle = self.plan.open_cycle(self.now, 0, None)
        with self.plan.transaction() as cur:
            cur.execute(
                "INSERT INTO proposals (proposal_id, cycle_id, class,"
                " objective_id, status, rationale, body, snapshot_entries,"
                " created_utc, sequence_id) VALUES (?, ?, 'INVESTIGATE', ?,"
                " 'ADMITTED', 'work', '{}', 0, ?, ?)",
                ("prop:sq_review", cycle, objective_id, self.now,
                 "sq_review"))
        return objective_id

    def _finding(self, finding_class="implementation_defect"):
        finding = admit_finding(self.plan, {
            "attempt_id": "at_review", "sequence_id": "sq_review",
            "role": "investigator", "finding_class": finding_class,
            "affected_component": "src/intelligence/candidates.py",
            "significance": "high", "confidence": "high",
            "relation_to_requirement": "outside",
            "statement": "a LINK to a COMPLETE objective hides a recurrence"},
            self.now)
        ownership.assign_owners(self.plan, self.now)
        return finding

    def _propose(self, parent, findings, **over):
        candidate = {
            "parent_objective_id": parent, "finding_ids": findings,
            "evidence_refs": [], "proposed_text": "Fix the recurrence rule.",
            "proposed_realization": "ORCHESTRATOR_ELEVATED",
            "design_constraints": [],
            "target": {"component": "src/intelligence/candidates.py",
                       "requirements": ["D-TF-95"]},
            "scope_delta": "a fix to Autobot's own code",
            "relation": candidates.REQUIRED_BY}
        candidate.update(over)
        role = over.pop("_role", None) or "ENGINEER"
        candidate.pop("_role", None)
        return candidates.propose(self.plan, candidate, role,
                                  "ENGINEER@%s" % parent, self.now)

    def _admitted(self, **over):
        parent = self._parent()
        finding = self._finding()
        self._propose(parent, [finding], **over)
        (entry,) = candidates.admit_candidates(self.plan, self.now)
        return entry


class ScopeTests(_Case):
    """Section 9: the standing objective's identity is deterministic and
    durable, and its scope binds it to Autobot's repository identity."""

    def test_the_scope_binds_the_repository_by_its_root_commits(self):
        _id, scope, _digest = self._standing()
        roots = _git(self.repo, "rev-list", "--max-parents=0",
                     "refs/heads/main").split()
        self.assertEqual(scope["repository"]["root_commits"], sorted(roots))
        self.assertEqual(scope["repository"]["canonical_ref"],
                         "refs/heads/main")
        self.assertEqual(scope["objective_id"], problems.STANDING_OBJECTIVE_ID)
        for key in ("admission", "budget", "review", "fulfillment",
                    "deployment"):
            self.assertIn(key, scope)

    def test_the_scope_is_recorded_once_per_content_and_survives_restart(
            self):
        _id, scope, digest = self._standing()
        again = problems.record_standing_scope(self.plan, scope, self.now)
        self.assertEqual(again, digest)
        events = self.plan.conn.execute(
            "SELECT COUNT(*) AS n FROM workforce_events WHERE event_kind ="
            " 'standing_scope'").fetchone()["n"]
        self.assertEqual(events, 1)
        self.plan.close()
        self.plan = PlanStore(str(self.dir / "intelligence.db"))
        self.assertEqual(problems.standing_scope(self.plan), scope)
        self.assertEqual(problems.standing_objective(self.plan),
                         problems.STANDING_OBJECTIVE_ID)

    def test_a_clone_of_the_repository_holds_the_scope(self):
        _id, scope, _digest = self._standing()
        clone = self.dir / "clone"
        _git(self.dir, "clone", "-q", str(self.repo), str(clone))
        # The clone's own main, at the same history.
        _git(clone, "update-ref", "refs/heads/main", self.old)
        self.assertEqual(problems.scope_holds(scope, clone,
                                              "refs/heads/main"), (True, None))

    def test_the_standing_objective_is_never_work_left_over(self):
        """A launch's remaining objectives exclude it: it stays ACTIVE by
        design (DEC-32), so a run with one still ends complete."""
        from intelligence.cli import _left_over
        standing, _scope, _digest = self._standing()
        self._parent("obj-work")
        remaining, named = _left_over(self.plan.active_objectives(),
                                      self.plan)
        self.assertEqual((remaining, named), (["obj-work"], standing))
        self.assertEqual(_left_over([], self.plan), ([], standing))

    def test_another_repository_or_ref_does_not(self):
        _id, scope, _digest = self._standing()
        other = _other_repository(self.dir / "other")
        self.assertFalse(problems.scope_holds(scope, other,
                                              "refs/heads/main")[0])
        self.assertFalse(problems.scope_holds(scope, self.repo,
                                              "refs/heads/elsewhere")[0])
        self.assertFalse(problems.scope_holds(None, self.repo,
                                              "refs/heads/main")[0])


class ReceiptTests(_Case):
    """Section 9: the standing objective receives an admitted self-repair
    candidate under one deterministic rule; the admission is unchanged."""

    def test_an_engineer_fix_of_autobots_code_is_received(self):
        self._standing()
        entry = self._admitted()
        self.assertEqual(entry["status"], candidates.MINTED)
        (receipt,) = problems.standing_receipts(self.plan)
        self.assertEqual(entry["standing_receipt"], receipt["receipt_id"])
        self.assertEqual(receipt["objective_id"], entry["objective_id"])
        self.assertEqual(receipt["component"],
                         "src/intelligence/candidates.py")
        self.assertEqual(receipt["rule"], problems.STANDING_ADMISSION_RULE_ID)
        self.assertEqual(problems.standing_eligible(
            self.plan, entry["objective_id"]), receipt["receipt_id"])
        # The minted objective is the candidate's own, routed by its own
        # declaration, and related to its parent as declared.
        objective = self.plan.objective(entry["objective_id"])
        self.assertEqual(objective["realization"], "ORCHESTRATOR_ELEVATED")
        (relation,) = candidates.relations(self.plan,
                                           child=entry["objective_id"])
        self.assertEqual((relation["parent_objective_id"], relation["kind"]),
                         ("obj-review", candidates.REQUIRED_BY))

    def test_without_a_scope_nothing_is_received(self):
        problems.ensure_standing_objective(self.plan, self.now)
        entry = self._admitted()
        self.assertNotIn("standing_receipt", entry)
        self.assertEqual(problems.standing_receipts(self.plan), [])
        self.assertIsNone(problems.standing_eligible(
            self.plan, entry["objective_id"]))

    def test_what_the_rule_does_not_receive(self):
        cases = {
            "DIRECT plans no change": {"proposed_realization": "DIRECT"},
            "a frozen authority surface": {"target": {
                "component": "src/autobot/sequencer.py",
                "requirements": []}},
            "a path outside the repository": {"target": {
                "component": "C:/elsewhere/tool.py", "requirements": []}},
            "a climbing path": {"target": {
                "component": "../other/x.py", "requirements": []}},
        }
        for why, over in sorted(cases.items()):
            with self.subTest(why):
                self.tearDown()
                self.setUp()
                self._standing()
                entry = self._admitted(**over)
                self.assertNotIn("standing_receipt", entry, why)

    def test_a_finding_of_another_class_is_not_received(self):
        self._standing()
        parent = self._parent()
        finding = self._finding(finding_class="external_dependency")
        self._propose(parent, [finding])
        (entry,) = candidates.admit_candidates(self.plan, self.now)
        self.assertNotIn("standing_receipt", entry)

    def test_a_replayed_admission_records_one_receipt(self):
        self._standing()
        entry = self._admitted()
        row = candidates.candidate_row(self.plan, entry["candidate_id"])
        again = problems.receive_candidate(self.plan, row, self.now)
        self.assertEqual(again["receipt_id"], entry["standing_receipt"])
        self.assertEqual(len(problems.standing_receipts(self.plan)), 1)
        self.assertEqual(candidates.admit_candidates(self.plan, self.now), [])

    def test_an_admission_that_ends_at_the_receipt_is_received_next_time(
            self):
        """D-TF-107: before, the candidate read decided and its fix work had
        no receipt, so no standing allowance, for good."""
        self._standing()
        parent = self._parent()
        self._propose(parent, [self._finding()])
        with mock.patch.object(self.plan, "emit_workforce_event",
                               side_effect=RuntimeError("it ended here")):
            with self.assertRaises(RuntimeError):
                candidates.admit_candidates(self.plan, self.now)
        self.assertEqual(problems.standing_receipts(self.plan), [])
        self.assertEqual(candidates.relations(self.plan), [])
        (entry,) = candidates.admit_candidates(self.plan, self.now)
        (receipt,) = problems.standing_receipts(self.plan)
        self.assertEqual((entry["status"], entry["standing_receipt"]),
                         (candidates.MINTED, receipt["receipt_id"]))
        (relation,) = candidates.relations(self.plan, parent=parent)
        self.assertEqual(relation["child_objective_id"],
                         entry["objective_id"])

    def test_the_standing_objective_itself_stays_open_and_unrouted(self):
        standing, _scope, _digest = self._standing()
        self._admitted()
        self.assertEqual(self.plan.objective(standing)["status"], "ACTIVE")
        self.assertEqual(problems.standing_eligible(self.plan, standing),
                         "standing")


class PermitTests(_Case):
    """Sections 10 and 23: the standing allowance publishes only received
    or standing fix work an independent review accepted, inside the scope's
    repository and target ref, from the ref's current value, once per
    sequence, within its count."""

    def _taskforce(self, effect, objective_id, left=3, repo=None):
        from intelligence.taskforce import Taskforce
        tf = Taskforce.__new__(Taskforce)
        tf.plan = self.plan
        ro = sqlite3.connect(":memory:")
        ro.row_factory = sqlite3.Row
        ro.execute("CREATE TABLE attempts (attempt_id TEXT, sequence_id TEXT,"
                   " state TEXT)")
        ro.execute("CREATE TABLE sequences (sequence_id TEXT, state TEXT,"
                   " record_hash TEXT)")
        ro.execute("INSERT INTO sequences VALUES ('sq_fix', 'VERIFIED',"
                   " 'sha256:fix')")
        ro.execute("CREATE TABLE permit_state (sequence_id TEXT,"
                   " permitted_uses INTEGER, consumed_uses INTEGER,"
                   " reserved_uses INTEGER)")
        ro.execute("INSERT INTO attempts VALUES ('at_fix', 'sq_fix',"
                   " 'VERIFIED')")
        tf.ro = ro
        tf.sequencer = mock.Mock()
        tf.store = mock.Mock()
        tf.store.get.return_value = json.dumps(effect).encode("utf-8")
        tf.repo_path = repo or self.repo
        tf.standing_publication = {"left": left}
        tf.clock = self.clock
        tf._emit = mock.Mock()
        cycle = self.plan.open_cycle(self.now, 0, None)
        with self.plan.transaction() as cur:
            cur.execute(
                "INSERT INTO proposals (proposal_id, cycle_id, class,"
                " objective_id, status, rationale, body, snapshot_entries,"
                " created_utc, sequence_id) VALUES (?, ?, 'CREATE_TASK', ?,"
                " 'ADMITTED', 'fix', '{}', 0, ?, 'sq_fix')",
                ("prop:sq_fix", cycle, objective_id, self.now))
            cur.execute(
                "INSERT INTO seats (seat_id, sequence_id, attempt_id, role,"
                " capability, provider, artifact_address, status,"
                " created_utc, updated_utc) VALUES ('seat_fix', 'sq_fix',"
                " 'at_fix', 'builder', 'implementation', 'codex',"
                " 'sha256:effect', 'COLLECTED', ?, ?)", (self.now, self.now))
        return tf

    def _effect(self, **over):
        effect = {"target_ref": "refs/heads/main", "expected_old": self.old,
                  "new_value": self.new}
        effect.update(over)
        return effect

    REVIEW = {"sequence_id": "sq_review_of_fix", "judgment": "ACCEPT"}

    def _accepted(self, review=REVIEW):
        """An independent review of the candidate before publication
        (D-TF-101; test_reviewed_publication drives the real one)."""
        from intelligence.taskforce import Taskforce
        patcher = mock.patch.object(Taskforce, "_accepting_review",
                                    return_value=review)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def test_a_received_fix_is_granted_one_use_inside_the_scope(self):
        _standing, _scope, digest = self._standing()
        entry = self._admitted()
        asked = self._accepted()
        tf = self._taskforce(self._effect(), entry["objective_id"])
        self.assertTrue(tf._standing_permit("sq_fix", self.now))
        tf.sequencer.grant_permit.assert_called_once_with(
            "sq_fix", permitted_uses=1)
        self.assertEqual(tf.standing_publication["left"], 2)
        ((sequence_id, att, effect), _kw) = asked.call_args
        self.assertEqual((sequence_id, att["attempt_id"], effect),
                         ("sq_fix", "at_fix", self._effect()))
        facts = tf._emit.call_args[0][3]
        self.assertEqual(facts["review"], self.REVIEW)
        self.assertEqual(facts["basis"], entry["standing_receipt"])
        self.assertEqual(facts["scope_sha256"], digest)
        self.assertEqual((facts["target_ref"], facts["expected_old"],
                          facts["new_value"]),
                         ("refs/heads/main", self.old, self.new))

    def test_without_an_accepting_review_nothing_is_granted(self):
        self._standing()
        entry = self._admitted()
        tf = self._taskforce(self._effect(), entry["objective_id"])
        self.assertFalse(tf._standing_permit("sq_fix", self.now))
        tf.sequencer.grant_permit.assert_not_called()
        self.assertEqual(tf.standing_publication["left"], 3)

    def test_the_standing_objectives_own_work_needs_one_too(self):
        standing, _scope, _digest = self._standing()
        tf = self._taskforce(self._effect(), standing)
        self.assertFalse(tf._standing_permit("sq_fix", self.now))
        self._accepted()
        self.assertTrue(tf._standing_permit("sq_fix", self.now))

    def test_outside_the_scope_nothing_is_granted(self):
        self._standing()
        self._accepted()
        entry = self._admitted()
        other = _other_repository(self.dir / "other")
        _git(other, "update-ref", "refs/heads/main",
             _git(other, "rev-parse", "HEAD"))
        cases = {"another ref": (self._effect(
                     target_ref="refs/heads/elsewhere"), None),
                 "a stale expected old": (self._effect(
                     expected_old=self.new), None),
                 "another repository": (self._effect(), other)}
        for why, (effect, repo) in sorted(cases.items()):
            with self.subTest(why):
                tf = self._taskforce(effect, entry["objective_id"],
                                     repo=repo)
                self.assertFalse(tf._standing_permit("sq_fix", self.now))
                tf.sequencer.grant_permit.assert_not_called()
                with self.plan.transaction() as cur:
                    cur.execute("DELETE FROM proposals WHERE proposal_id ="
                                " 'prop:sq_fix'")
                    cur.execute("DELETE FROM seats WHERE seat_id ="
                                " 'seat_fix'")

    def test_work_the_standing_objective_did_not_receive_is_yours(self):
        self._standing()
        self._accepted()
        self._parent("obj-other", "ORCHESTRATOR_ELEVATED")
        tf = self._taskforce(self._effect(), "obj-other")
        self.assertFalse(tf._standing_permit("sq_fix", self.now))
        tf.sequencer.grant_permit.assert_not_called()

    def test_a_spent_allowance_or_an_existing_permit_grants_nothing(self):
        self._standing()
        self._accepted()
        entry = self._admitted()
        tf = self._taskforce(self._effect(), entry["objective_id"], left=0)
        self.assertFalse(tf._standing_permit("sq_fix", self.now))
        tf.standing_publication = {"left": 3}
        tf.ro.execute("INSERT INTO permit_state VALUES ('sq_fix', 1, 0, 0)")
        self.assertFalse(tf._standing_permit("sq_fix", self.now))
        tf.sequencer.grant_permit.assert_not_called()

    def test_without_self_update_there_is_no_allowance(self):
        self._standing()
        self._accepted()
        entry = self._admitted()
        tf = self._taskforce(self._effect(), entry["objective_id"])
        tf.standing_publication = None
        self.assertFalse(tf._standing_permit("sq_fix", self.now))

    def test_no_reasoning_role_can_mint_publication_authority(self):
        """The Engineer and the Delegator reach the allowance only through
        a candidate's deterministic admission; neither proposal vocabulary
        grants a permit, and the Delegator proposes no candidate the
        standing objective receives."""
        from intelligence import proposals
        from intelligence.orchestrator import ORCHESTRATOR_DECISION_CLASSES
        classes = set(proposals.PROPOSAL_CLASSES) | set(
            ORCHESTRATOR_DECISION_CLASSES)
        self.assertTrue(classes)
        for name in classes:
            # WAIT_FOR_AUTHORITY names a wait for your authority, not a
            # grant of it.
            self.assertNotIn("PERMIT", name)
            self.assertNotIn("PUBLISH", name)
            self.assertNotIn("AUTHORIZE", name)
            self.assertFalse(name.startswith("GRANT"), name)
        self._standing()
        entry = self._admitted(_role="ORCHESTRATOR")
        self.assertNotIn("standing_receipt", entry)


class DeploymentGateTests(unittest.TestCase):
    """Section 11: a received fix is put in effect only once its objective
    is FULFILLED, through the checked restart, with the fix's own tests in
    the start-up check."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "repo"
        self.old, self.new = support.init_git_repo(self.root)
        _git(self.root, "checkout", "-q", "--detach", self.old)
        _git(self.root, "update-ref", "refs/heads/main", self.new)

    def tearDown(self):
        self.tmp.cleanup()

    def _driver(self, fulfilled):
        from intelligence.driver import ContinuousDriver
        driver = ContinuousDriver.__new__(ContinuousDriver)
        driver.problem_context = problems.ProblemContext(
            code_root=self.root, code_revision=self.old,
            repo_path=self.root, self_update=True)
        driver.engineer = mock.Mock()
        driver.engineer.environment.declaration = {
            "canonical_ref": "refs/heads/main"}
        driver.clock = support.manual_clock()
        driver.plan = mock.MagicMock()
        driver.ro = None
        driver.engineering_problems = lambda: []
        self.received = [{"receipt_id": "sr_1", "objective_id": "obj-fix",
                          "sequence_id": "sq_fix", "commit": self.new,
                          "fulfilled": fulfilled}]
        return driver

    def test_an_unfulfilled_received_fix_is_not_deployed(self):
        driver = self._driver(fulfilled=False)
        with mock.patch("intelligence.driver.received_publications",
                        return_value=self.received):
            self.assertIsNone(driver.self_update())
        self.assertEqual(deployment.revision(self.root), self.old)

    def test_a_fulfilled_received_fix_is_deployed_after_its_tests(self):
        driver = self._driver(fulfilled=True)
        with mock.patch("intelligence.driver.received_publications",
                        return_value=self.received), \
                mock.patch.object(deployment, "self_check",
                                  return_value=(True, "")) as check, \
                mock.patch.object(deployment, "changed_tests",
                                  return_value=["tests/test_fix.py"]):
            restart = driver.self_update()
        self.assertEqual((restart["from"], restart["to"]),
                         (self.old, self.new))
        self.assertEqual(restart["tests"], ["tests/test_fix.py"])
        self.assertEqual(check.call_args[1]["tests"], ["tests/test_fix.py"])
        self.assertEqual(deployment.revision(self.root), self.new)

    def test_a_fix_whose_tests_fail_is_moved_back(self):
        driver = self._driver(fulfilled=True)
        with mock.patch("intelligence.driver.received_publications",
                        return_value=self.received), \
                mock.patch.object(deployment, "self_check",
                                  return_value=(False, "1 failed")):
            self.assertIsNone(driver.self_update())
        self.assertEqual(deployment.revision(self.root), self.old)


class RestartTests(unittest.TestCase):
    """Section 11: the restarted driver imports the deployed checkout's
    code, keeps its closing record beside the first, and runs the fix's
    tests from that code."""

    def test_a_restart_keeps_its_report_beside_the_first(self):
        argv = deployment.resume_argv(
            ["--root", "D", "engineer", "--objective", "Do it",
             "--report", "E:/p/closing-1.json", "--verify", "--trace"],
            python="py", report_suffix="abcdef123456")
        self.assertEqual(argv, ["py", "-m", "intelligence.cli", "--root", "D",
                                "engineer", "--report",
                                "E:/p/closing-1-after-abcdef123456.json",
                                "--verify", "--trace"])
        argv = deployment.resume_argv(["engineer", "--report=r.json"],
                                      python="py", report_suffix="x")
        self.assertEqual(argv[-1], "--report=r-after-x.json")

    def test_the_restart_imports_the_deployed_code(self):
        env = deployment.code_env("C:/deploy", base={"PYTHONPATH": "C:/old"})
        self.assertEqual(env["PYTHONPATH"].split(os.pathsep),
                         [str(Path("C:/deploy") / "src"), "C:/old"])

    def test_the_fix_tests_are_the_test_files_it_changed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            old, _new = support.init_git_repo(root)
            (root / "tests").mkdir()
            (root / "tests" / "test_fix.py").write_text(
                "def test_fixed():\n    assert 1 + 1 == 2\n",
                encoding="utf-8")
            (root / "tests" / "helper.py").write_text("X = 1\n",
                                                      encoding="utf-8")
            _git(root, "add", "tests")
            _git(root, "-c", "user.email=a@test.invalid", "-c",
                 "user.name=t", "commit", "-q", "-m", "fix")
            head = _git(root, "rev-parse", "HEAD")
            self.assertEqual(deployment.changed_tests(root, old, head),
                             ["tests/test_fix.py"])
            ok, _words, summary = deployment.run_tests(
                root, ["tests/test_fix.py"], python=sys.executable)
            self.assertTrue(ok, _words)
            self.assertIn("1 passed", summary)

    def test_a_fix_carries_its_tests_beside_the_code(self):
        """C16: the delegation lets the organization change src/intelligence
        and not tests/, so a fix's tests lie beside the code it changes
        (faf47972's src/intelligence/test_coordinator_policy.py); they are
        its tests all the same, and run from the deployed package."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            old, _new = support.init_git_repo(root)
            package = root / "src" / "fixed"
            package.mkdir(parents=True)
            (package / "__init__.py").write_text("ANSWER = 2\n",
                                                 encoding="utf-8")
            (package / "test_answer.py").write_text(
                "from fixed import ANSWER\n\n\n"
                "def test_fixed():\n    assert ANSWER == 2\n",
                encoding="utf-8")
            _git(root, "add", "src")
            _git(root, "-c", "user.email=a@test.invalid", "-c",
                 "user.name=t", "commit", "-q", "-m", "fix")
            head = _git(root, "rev-parse", "HEAD")
            tests = deployment.changed_tests(root, old, head)
            self.assertEqual(tests, ["src/fixed/test_answer.py"])
            ok, words, summary = deployment.run_tests(
                root, tests, python=sys.executable)
            self.assertTrue(ok, words)
            self.assertIn("1 passed", summary)

    def test_the_deployed_driver_records_its_effect_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            plan = PlanStore(str(Path(tmp) / "intelligence.db"))
            try:
                from intelligence.driver import ContinuousDriver
                driver = ContinuousDriver.__new__(ContinuousDriver)
                driver.plan = plan
                driver.clock = support.manual_clock()
                driver.problem_context = problems.ProblemContext(
                    code_root=Path(tmp), code_revision="b" * 40,
                    repo_path=Path(tmp), self_update=True)
                self.assertIsNone(driver.record_self_update_effect())
                with plan.transaction() as cur:
                    plan.emit_workforce_event(
                        cur, "self_update:" + "b" * 40, "self_update",
                        "b" * 40, {"from": "a" * 40, "to": "b" * 40,
                                   "commits": ["b" * 40],
                                   "tests": ["tests/test_fix.py"]},
                        instant(driver.clock.now()))
                with mock.patch.object(deployment, "run_tests",
                                       return_value=(True, "ok",
                                                     "1 passed")) as run:
                    record = driver.record_self_update_effect()
                    self.assertIsNone(driver.record_self_update_effect())
                run.assert_called_once()
                self.assertTrue(record["passed"])
                self.assertEqual(record["tests"], ["tests/test_fix.py"])
                row = plan.conn.execute(
                    "SELECT facts FROM workforce_events WHERE event_kind ="
                    " 'self_update_effective'").fetchone()
                self.assertEqual(json.loads(row["facts"])["summary"],
                                 "1 passed")
            finally:
                plan.close()

    def test_a_deployment_with_no_tests_is_not_called_effective(self):
        with tempfile.TemporaryDirectory() as tmp:
            plan = PlanStore(str(Path(tmp) / "intelligence.db"))
            try:
                from intelligence.driver import ContinuousDriver
                driver = ContinuousDriver.__new__(ContinuousDriver)
                driver.plan = plan
                driver.clock = support.manual_clock()
                driver.problem_context = problems.ProblemContext(
                    code_root=Path(tmp), code_revision="c" * 40,
                    repo_path=Path(tmp), self_update=True)
                with plan.transaction() as cur:
                    plan.emit_workforce_event(
                        cur, "self_update:" + "c" * 40, "self_update",
                        "c" * 40, {"tests": []}, instant(driver.clock.now()))
                record = driver.record_self_update_effect()
                self.assertFalse(record["passed"])
            finally:
                plan.close()


if __name__ == "__main__":
    unittest.main()
