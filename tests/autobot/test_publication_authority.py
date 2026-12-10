"""What a source change may publish, who granted it, and what happens when a
publication is interrupted or refused (D-TF-102 to D-TF-105).

Work order 5 (2026-12-03), sections 10, 11, 23 and 29: the final adversarial
review of the publication path found that
- a received fix's session could change the frozen authority surfaces (I-33),
  which the delegation covers, and the standing allowance would have published
  it; a renamed file was read by its new path only; and a result could name a
  ref, which can name another commit by the time it is published (D-TF-102);
- a crash between a standing grant's permit and its record lost the record,
  and a permit the allowance granted for one candidate was the sequence's
  (D-TF-103);
- nothing moved a sequence left COMMITTING, so a crash around the branch's
  move ended with the published unit retired (D-TF-104);
- a deployment put in effect every commit below the one it deployed, a fix
  whose objective was not fulfilled included (D-TF-105).

One sentence per test. The driven ones use the real Sequencer, Taskforce and
local CAS over a real repository, as test_reviewed_publication does.
"""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import support
from autobot.git_adapter import (
    changed_paths,
    is_object_name,
    verify_mutation_scope,
)
from autobot.git_executor import observe_and_resolve
from autobot.models import instant
from autobot.publication_authority import (
    DELEGATION_EXCLUDED_AUTHORITY_SURFACES,
    delegation_scope,
)

from intelligence import deployment, problems
from intelligence import outcomes as units
from intelligence.planstore import PlanStore
from intelligence.taskforce import STANDING_GRANT_KEY, Taskforce

import test_reviewed_publication as reviewed
import test_standing_self_repair as standing
from test_stuck_units import _result, _review

MAIN = "refs/heads/main"
SCOPE = "docs/architecture/chapter1"
CAS = "intelligence.taskforce.execute_local_cas"


def _git(repo, *args):
    proc = subprocess.run(["git", "-C", str(repo)] + list(args),
                          capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError("git %s: %s" % (args, proc.stderr))
    return proc.stdout.strip()


def _commit(repo, base, files, message="change"):
    """A commit on ``base``: ``files`` maps each path to its text, None to
    remove it. The branch is not moved."""
    _git(repo, "checkout", "-q", "--detach", base)
    for path, text in files.items():
        target = Path(repo) / path
        if text is None:
            _git(repo, "rm", "-q", path)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        _git(repo, "add", path)
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


class ChangedPathsTests(unittest.TestCase):
    """D-TF-102: the paths a change names are all the paths it changes."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name) / "repo"
        self.old, _new = support.init_git_repo(self.repo)

    def tearDown(self):
        self.tmp.cleanup()

    def _renamed(self, before, after):
        base = _commit(self.repo, self.old, {before: "one line\n" * 40})
        _git(self.repo, "checkout", "-q", "--detach", base)
        (self.repo / after).parent.mkdir(parents=True, exist_ok=True)
        _git(self.repo, "mv", before, after)
        _git(self.repo, "commit", "-q", "-m", "rename")
        return base, _git(self.repo, "rev-parse", "HEAD")

    def test_a_renamed_file_is_read_by_both_its_paths(self):
        base, head = self._renamed("outside.txt", SCOPE + "/moved.txt")
        self.assertEqual(changed_paths(self.repo, base, head),
                         [SCOPE + "/moved.txt", "outside.txt"])

    def test_a_file_renamed_out_of_scope_is_outside_it(self):
        base, head = self._renamed("outside.txt", SCOPE + "/moved.txt")
        self.assertEqual(verify_mutation_scope(
            changed_paths(self.repo, base, head), [SCOPE]), ["outside.txt"])

    def test_a_renamed_test_is_one_of_the_fixs_tests(self):
        base, head = self._renamed("src/test_before.py", "src/test_after.py")
        self.assertEqual(deployment.changed_tests(self.repo, base, head),
                         ["src/test_after.py"])

    def test_only_a_full_object_name_identifies_a_commit(self):
        self.assertTrue(is_object_name(self.old))
        for value in (MAIN, "HEAD", self.old[:12], self.old.upper(), "",
                      None, 7, "g" * 40):
            self.assertFalse(is_object_name(value), value)


class _World(reviewed._World):
    """The reviewed-publication world, and the reason the Delegator was
    given for a unit that cannot move."""

    def _asked(self, kind):
        return [o for v in self.delegator.asked_about(kind)
                for o in v.unit_outcomes if o["outcome"] == kind]

    def _effect_of(self, **over):
        effect = {"target_ref": MAIN, "expected_old": self.sha_old,
                  "new_value": self.sha_new}
        effect.update(over)
        return json.dumps({k: v for k, v in effect.items()
                           if v is not None}).encode("utf-8")

    def _o18(self, **over):
        self._start({"builder": [_result(self._effect_of(**over))],
                     "reviewer": []}, left=None)
        self.assertEqual(self._rows("SELECT * FROM attempt_candidates WHERE"
                                    " candidate_tree IS NOT NULL"), [])
        return self._asked("O18")[0]["reason"]

    def _frozen_scope(self):
        """A scope that names the test repository's own pages among the
        surfaces no fix changes."""
        scope = problems.standing_scope_record(self.repo)
        scope["admission"]["candidates"]["excluded_paths"].append(SCOPE)
        return scope

    def _intents(self, sequence_id):
        return [r["state"] for r in self._rows(
            "SELECT state FROM effect_intents WHERE sequence_id = ? ORDER BY"
            " rowid", sequence_id)]

    def _permit(self, sequence_id):
        (row,) = self._rows("SELECT permitted_uses, consumed_uses,"
                            " reserved_uses FROM permit_state WHERE"
                            " sequence_id = ?", sequence_id)
        return (row["permitted_uses"], row["consumed_uses"],
                row["reserved_uses"])

    def _sweep(self):
        return self.driver.taskforce.advance_authority_arcs(
            instant(self.clock.now()))

    def _run_on(self):
        return self.driver.run_until_stable(max_steps=64, end_state=True)


class CaptureTests(_World):
    """D-TF-102: what a session's result must say for a candidate to be
    frozen, and that a result that says otherwise stops nothing else."""

    def test_a_result_naming_a_ref_freezes_no_candidate(self):
        _git(self.repo, "update-ref", "refs/heads/candidate", self.sha_new)
        self.assertIn("it is not a commit's full name",
                      self._o18(new_value="refs/heads/candidate"))

    def test_a_result_naming_no_base_freezes_no_candidate(self):
        self.assertIn("names no commit it was made from",
                      self._o18(expected_old=None))

    def test_a_commit_no_repository_holds_stops_nothing(self):
        self.assertIn("changed-path derivation failed",
                      self._o18(new_value="c" * 40))

    def test_a_commit_not_made_from_the_base_it_names_is_not_frozen(self):
        other = _commit(self.repo, self.sha_old, {SCOPE + "/three.txt": "3"})
        self.assertIn("candidate parent", self._o18(expected_old=other))

    def test_a_path_outside_the_contracts_scope_is_named(self):
        outside = _commit(self.repo, self.sha_old, {"outside.txt": "x"})
        self.assertIn("outside the contract's allowed scope: outside.txt",
                      self._o18(new_value=outside))

    def test_a_file_renamed_out_of_scope_is_not_frozen(self):
        base = _commit(self.repo, self.sha_old,
                       {"outside.txt": "one line\n" * 40})
        _git(self.repo, "update-ref", MAIN, base)
        _git(self.repo, "checkout", "-q", "--detach", base)
        _git(self.repo, "mv", "outside.txt", SCOPE + "/moved.txt")
        _git(self.repo, "commit", "-q", "-m", "rename")
        head = _git(self.repo, "rev-parse", "HEAD")
        self.assertIn("allowed scope: outside.txt",
                      self._o18(expected_old=base, new_value=head))

    def _waits_for_your_word(self):
        """A received fix that changes a surface the scope excludes: it is
        verified and reviewed, its request recorded, and the standing
        allowance does not cover it (work order 6, D-TF-112)."""
        self._start({"builder": [_result(self._effect())],
                     "reviewer": [_review()]})
        fix = self._binding("implement")["sequence_id"]
        self.assertEqual(self._state(fix), "VERIFIED", self._snapshot())
        self.assertEqual(self._main(), self.sha_old)
        publication = self.driver.taskforce.publication
        (request,) = publication.requests(fix)
        self.assertIsNone(publication.permit_for(fix))
        reasons = [r for e in publication.evaluations(request["request_id"])
                   for source in e["reasons"] for r in source["reasons"]]
        self.assertIn("it changes delegation-excluded authority surfaces: "
                      + SCOPE, reasons)
        return fix, request

    def test_a_received_fix_to_a_frozen_surface_waits_for_your_word(self):
        self._standing(scope=self._frozen_scope())
        fix, request = self._waits_for_your_word()
        self.assertEqual(request["changed_paths"], [SCOPE + "/two.txt"])
        self.assertEqual(self._grants(), [])

    def test_the_standing_objectives_own_work_waits_for_it_too(self):
        self._standing(received=False, scope=self._frozen_scope())
        with mock.patch.object(problems, "is_standing", return_value=True):
            self._start({"builder": [_result(self._effect())],
                         "reviewer": [_review()]})
        fix = self._binding("implement")["sequence_id"]
        self.assertEqual(self._state(fix), "VERIFIED", self._snapshot())
        self.assertEqual(self._main(), self.sha_old)

    def test_your_word_publishes_what_the_allowance_does_not_cover(self):
        self._standing(scope=self._frozen_scope())
        fix, request = self._waits_for_your_word()
        authorization = self.driver.taskforce.publication.\
            record_operator_authorization(
                [{"sequence_id": fix, "commit": self.sha_new,
                  "expected_old": self.sha_old}],
                {"words": "Yes, publish it"})
        self._run_on()
        self.assertEqual(self._main(), self.sha_new)
        permit = self.driver.taskforce.publication.permit_for(fix)
        self.assertEqual((permit["source_kind"], permit["request_id"]),
                         ("OPERATOR_AUTHORIZATION", request["request_id"]))
        (entry,) = authorization["entries"]
        self.assertEqual(permit["source_id"], entry["entry_id"])

    def test_your_own_objective_may(self):
        self._standing(received=False, scope=self._frozen_scope())
        self._start({"builder": [_result(self._effect())], "reviewer": []},
                    left=None)
        self.assertEqual(self._state(self._binding("implement")[
            "sequence_id"]), "VERIFIED")


class DelegationScopeTests(unittest.TestCase):
    """D-TF-102 under work order 6 (D-TF-112): the standing allowance reaches
    what the delegation reaches, read from the paths the candidate itself
    changes; a delegation-excluded authority surface is reached only by a
    delegation that names it."""

    ORDINARY = {"delegation_id": "dg_ordinary",
                "allowed_scope": {"paths": ["docs", "src/autobot",
                                            "src/intelligence", "tests"],
                                  "artifact_paths": []}}

    def _scope(self, paths, delegation=None, excluded=None):
        return delegation_scope(paths, delegation or self.ORDINARY, excluded)

    def test_a_change_to_a_frozen_surface_is_not_covered(self):
        scope = self._scope(["src/autobot/sequencer.py",
                             "src/intelligence/candidates.py"])
        self.assertFalse(scope["holds"])
        self.assertEqual(scope["excluded_surfaces_touched"], [
            {"path": "src/autobot/sequencer.py",
             "surfaces": ["src/autobot/sequencer.py"]}])
        self.assertEqual(scope["inside"], ["src/intelligence/candidates.py"])

    def test_the_publication_policy_itself_is_not_covered(self):
        for path in ("src/autobot/publication_authority.py",
                     "src/autobot/review_evidence.py",
                     "src/autobot/git_executor.py",
                     "src/intelligence/review_policy.py",
                     "src/autobot/schemas/delegation_contract.schema.json"):
            with self.subTest(path):
                self.assertFalse(self._scope([path])["holds"])

    def test_a_frozen_surface_renamed_away_is_not_covered(self):
        # Without rename detection a rename is its old path and its new one.
        scope = self._scope(["src/autobot/db.py",
                             "src/intelligence/moved.py"])
        self.assertEqual([hit["path"] for hit in
                          scope["excluded_surfaces_touched"]],
                         ["src/autobot/db.py"])

    def test_a_surface_the_recorded_scope_names_is_excluded_too(self):
        excluded = list(DELEGATION_EXCLUDED_AUTHORITY_SURFACES) + ["src/own"]
        delegation = {"allowed_scope": {"paths": ["src"]}}
        self.assertFalse(self._scope(["src/own/rule.py"], delegation,
                                     excluded)["holds"])

    def test_a_delegation_that_names_a_surface_reaches_it(self):
        kernel = {"delegation_id": "dg_kernel",
                  "allowed_scope": {"paths": ["src/autobot/sequencer.py"]}}
        self.assertTrue(self._scope(["src/autobot/sequencer.py"],
                                    kernel)["holds"])
        self.assertFalse(self._scope(["src/autobot/db.py"], kernel)["holds"])

    def test_a_path_outside_the_delegation_is_named(self):
        scope = self._scope(["verification/scan/verify.py",
                             "docs/notes/a.md"])
        self.assertEqual(scope["outside_delegation"],
                         ["verification/scan/verify.py"])
        self.assertFalse(scope["holds"])

    def test_ordinary_self_repair_surfaces_are_covered(self):
        paths = ["src/intelligence/taskforce.py", "src/intelligence/mail.py",
                 "src/intelligence/engineer.py", "src/intelligence/query.py",
                 "src/intelligence/orchestrator.py",
                 "src/autobot/autoswarm_transport.py", "tests/autobot/x.py",
                 "docs/notes/a.md"]
        self.assertTrue(self._scope(paths)["holds"])

    def test_the_dashboard_is_ordinary_work(self):
        self.assertTrue(self._scope(
            ["src/intelligence/dashboard/views.py"])["holds"])


class StandingGrantRecordTests(_World):
    """D-TF-103 under work order 6: the permit and its authority record are
    one transaction; the organization's record of a standing grant survives
    a crash after it, names the one candidate it is for, and is never read
    into a permit you granted."""

    def _accepted_and_waiting(self):
        self._standing()
        self._start({"builder": [_result(self._effect())],
                     "reviewer": [_review()]}, left=None)
        fix = self._binding("implement")["sequence_id"]
        self.assertEqual(self._state(fix), "VERIFIED", self._snapshot())
        return fix

    def _intended(self):
        return [r["key"] for r in self.plan.conn.execute(
            "SELECT key FROM meta WHERE key LIKE ?",
            (STANDING_GRANT_KEY + "%",))]

    def test_a_crash_after_the_permit_keeps_the_grants_record(self):
        fix = self._accepted_and_waiting()
        support.standing_allowance(self.driver, self.repo)
        emit = Taskforce._emit

        def killed(tf, key, *args):
            if key.startswith("standing_permit:"):
                raise RuntimeError("killed")
            return emit(tf, key, *args)
        with mock.patch.object(Taskforce, "_emit", killed):
            with self.assertRaises(RuntimeError):
                self._sweep()
        self.assertEqual(self._permit(fix), (1, 0, 0))
        permit = self.driver.taskforce.publication.permit_for(fix)
        self.assertEqual(permit["source_kind"], "STANDING_ALLOWANCE")
        self.assertEqual(self._grants(), [])
        # The next sweep records it as it was decided, and publishes.
        self._run_on()
        (grant,) = self._grants()
        self.assertTrue(grant["settled_after_restart"])
        self.assertEqual((grant["new_value"], grant["review"]["judgment"],
                          grant["changed_paths"], grant["permit_id"]),
                         (self.sha_new, "ACCEPT", [SCOPE + "/two.txt"],
                          permit["permit_id"]))
        self.assertEqual(self._intended(), [])
        self.assertEqual(self._main(), self.sha_new)
        self.assertEqual(self._outcome_record()["fulfillment"], "FULFILLED")

    def test_a_crash_inside_the_grant_leaves_neither_permit_nor_record(self):
        fix = self._accepted_and_waiting()
        support.standing_allowance(self.driver, self.repo)
        from autobot import publication_authority
        append = publication_authority.journal.append

        def killed(cur, payload):
            if payload.get("rule") == "ch2:grant-permit":
                raise RuntimeError("killed")
            return append(cur, payload)
        with mock.patch.object(publication_authority.journal, "append",
                               killed):
            with self.assertRaises(RuntimeError):
                self._sweep()
        self.assertEqual(self._rows("SELECT * FROM permit_state"), [])
        self.assertEqual(self._rows("SELECT * FROM publication_permits"), [])
        # A start without the allowance, then your own word.
        self.driver.taskforce.publication.current_launch = "ln_other"
        self.driver.taskforce.publication.record_operator_authorization(
            [{"sequence_id": fix, "commit": self.sha_new,
              "expected_old": self.sha_old}], {"words": "Yes, publish it"})
        self._run_on()
        self.assertEqual(self._main(), self.sha_new)
        self.assertEqual(self._grants(), [])

    def test_an_undisturbed_grant_leaves_no_intention(self):
        self._standing()
        self._start({"builder": [_result(self._effect())],
                     "reviewer": [_review()]})
        self.assertEqual(self._intended(), [])
        (grant,) = self._grants()
        self.assertNotIn("settled_after_restart", grant)
        self.assertEqual(grant["left"], 2)
        (allowance,) = self.driver.taskforce.publication.allowances()
        self.assertEqual((allowance["remaining_uses"],
                          grant["allowance_id"]),
                         (2, allowance["allowance_id"]))

    def test_a_standing_grant_covers_only_its_candidate(self):
        fix = self._accepted_and_waiting()
        facts = {"objective_id": "x", "attempt_id": "at_another",
                 "new_value": self.sha_new}
        with self.plan.transaction() as cur:
            self.plan.emit_workforce_event(
                cur, "standing_permit:%s" % fix, "standing_permit", fix,
                facts, instant(self.clock.now()))
        self.rt.sequencer.grant_permit(fix, permitted_uses=1)
        self._sweep()
        self.assertEqual(self._main(), self.sha_old)
        self.assertEqual(self._state(fix), "VERIFIED")

    def test_a_permit_you_granted_is_the_sequences(self):
        fix = self._accepted_and_waiting()
        taskforce = self.driver.taskforce
        self.assertTrue(taskforce._grant_covers(fix, "at_any", None))


class InterruptedPublicationTests(_World):
    """D-TF-104: a publication interrupted between its intent and its record
    is resumed by looking at the branch, and recorded once."""

    def _permitted(self):
        self._start({"builder": [_result(self._effect())],
                     "reviewer": [_review()]}, left=None)
        fix = self._binding("implement")["sequence_id"]
        self.assertEqual(self._state(fix), "VERIFIED", self._snapshot())
        self.rt.sequencer.grant_permit(fix, permitted_uses=1)
        return fix

    def _published(self, fix, intents):
        self._run_on()
        self.assertEqual(self._main(), self.sha_new)
        self.assertEqual(self._state(fix), "COMPLETED", self._snapshot())
        self.assertEqual(self._intents(fix), intents)
        self.assertEqual(self._permit(fix), (1, 1, 0))
        self.assertEqual(self._run()["status"], "COMPLETED")
        self.assertEqual(self._outcome_record()["fulfillment"], "FULFILLED")
        self.assertEqual(self._applied(units.RETIRE_UNIT), [])

    def test_a_crash_before_the_branch_moved_publishes_again(self):
        fix = self._permitted()
        with mock.patch(CAS, side_effect=RuntimeError("killed")):
            with self.assertRaises(RuntimeError):
                self._sweep()
        self.assertEqual((self._state(fix), self._main()),
                         ("COMMITTING", self.sha_old))
        self._published(fix, ["ABSENT", "HAPPENED"])

    def test_a_crash_after_the_branch_moved_records_it(self):
        fix = self._permitted()

        def moved(_sequencer, _intent, repo):
            _git(repo, "update-ref", MAIN, self.sha_new, self.sha_old)
            raise RuntimeError("killed")
        with mock.patch(CAS, side_effect=moved):
            with self.assertRaises(RuntimeError):
                self._sweep()
        self.assertEqual((self._state(fix), self._intents(fix)),
                         ("COMMITTING", ["PENDING"]))
        self._published(fix, ["HAPPENED"])

    def test_a_crash_before_the_record_records_it(self):
        fix = self._permitted()
        with mock.patch.object(self.rt.sequencer, "commit_committed",
                               side_effect=RuntimeError("killed")):
            with self.assertRaises(RuntimeError):
                self._sweep()
        self.assertEqual((self._state(fix), self._intents(fix)),
                         ("COMMITTING", ["HAPPENED"]))
        self._published(fix, ["HAPPENED"])

    def test_a_crash_after_the_window_closed_records_it(self):
        """The intent's window passed while the driver was down: the branch
        still says what happened."""
        fix = self._permitted()

        def moved(_sequencer, _intent, repo):
            _git(repo, "update-ref", MAIN, self.sha_new, self.sha_old)
            raise RuntimeError("killed")
        with mock.patch(CAS, side_effect=moved):
            with self.assertRaises(RuntimeError):
                self._sweep()
        self.clock.advance(301)
        self.rt.sequencer.expire_intents()
        self.assertEqual(self._intents(fix), ["UNKNOWN_OUTCOME"])
        self._published(fix, ["HAPPENED"])

    def test_an_interrupted_publication_is_no_outcome(self):
        fix = self._permitted()
        with mock.patch(CAS, side_effect=RuntimeError("killed")):
            with self.assertRaises(RuntimeError):
                self._sweep()
        self.assertEqual(self._state(fix), "COMMITTING")
        self.assertNotIn("implement", self._outcomes())

    def test_a_permitted_candidate_its_run_replaced_is_not_published(self):
        fix = self._permitted()
        binding = self._binding("implement")
        with self.plan.transaction() as cur:
            self.plan.update_authority_binding(
                cur, binding["binding_id"], status="FAILED",
                superseded_utc=instant(self.clock.now()))
        self._sweep()
        self.assertEqual((self._main(), self._state(fix)),
                         (self.sha_old, "VERIFIED"))


class RefusedPublicationTests(_World):
    """D-TF-104: a publication that did not happen because the branch had
    moved, or would not move, is an outcome the Delegator decides on."""

    def _moved(self, answer, second_result=None):
        """The branch moves to another commit while the verified candidate
        waits for its permit; the permit's publication is then refused."""
        other = _commit(self.repo, self.sha_old, {SCOPE + "/three.txt": "3"})
        builder = [_result(self._effect())]
        if second_result:
            builder.append(second_result(other))
        self._start({"builder": builder, "reviewer": [_review(), _review()]},
                    answer=answer, left=None)
        fix = self._binding("implement")["sequence_id"]
        _git(self.repo, "update-ref", MAIN, other)
        self.rt.sequencer.grant_permit(fix, permitted_uses=1)
        self._run_on()
        return fix, other

    def test_a_moved_branch_is_o20_and_nothing_is_published(self):
        fix, other = self._moved(reviewed._complete_when_done)
        self.assertEqual((self._main(), self._state(fix)),
                         (other, "COMMITTING"))
        asked = self._asked("O20")[0]
        self.assertEqual((asked["node_key"], asked["label"],
                          asked["permits"]),
                         ("implement", "publication refused",
                          [units.RETRY_UNIT, units.REVISE_UNIT,
                           units.RETIRE_UNIT]))
        self.assertIn("refs/heads/main had moved on", asked["reason"])
        self.assertEqual(
            (asked["publication"]["observation"],
             asked["publication"]["new_value"], asked["retry"]["attempts"]),
            ("target_other", self.sha_new, 1))

    def test_nobody_decides_and_the_run_says_the_unit_was_given_up(self):
        fix, _other = self._moved(reviewed._complete_when_done)
        self.assertEqual(self._run()["status"], "COMPLETED", self._snapshot())
        self.assertEqual(self._outcome_record()["fulfillment"],
                         "COMPLETED_WITH_RETIRED_UNITS")
        self.assertEqual(self._state(fix), "COMMITTING")

    def test_a_retry_runs_the_same_contract_from_the_branch_as_it_is(self):
        def again(base):
            head = _commit(self.repo, base, {SCOPE + "/two.txt": "two\n"})
            self.third = head
            return _result(self._effect_of(expected_old=base,
                                           new_value=head))
        fix, _other = self._moved(
            reviewed._decide(units.RETRY_UNIT, "O20"), again)
        first, second = self._bindings("implement")
        self.assertEqual((first["status"], first["sequence_id"]),
                         ("SUPERSEDED", fix))
        contracts = {self._rows("SELECT contract_digest FROM sequences WHERE"
                                " sequence_id = ?", b["sequence_id"])[0][
                                    "contract_digest"]
                     for b in (first, second)}
        self.assertEqual(len(contracts), 1)
        self.assertEqual(self._state(second["sequence_id"]), "VERIFIED",
                         self._snapshot())
        # The refused candidate's permit is its sequence's, not this one's.
        self.assertEqual(self._outcomes()["implement"]["outcome"], "O19")
        self.rt.sequencer.grant_permit(second["sequence_id"],
                                       permitted_uses=1)
        self._run_on()
        self.assertEqual(self._main(), self.third)
        self.assertEqual(self._outcome_record()["fulfillment"], "FULFILLED")

    def test_a_branch_that_will_not_move_is_tried_three_times(self):
        self._start({"builder": [_result(self._effect())],
                     "reviewer": [_review()]}, left=None)
        fix = self._binding("implement")["sequence_id"]
        self.rt.sequencer.grant_permit(fix, permitted_uses=1)

        def refused(sequencer, intent_id, repo):
            return observe_and_resolve(sequencer, intent_id, repo,
                                       executor_fenced=True)
        with mock.patch(CAS, side_effect=refused):
            self._run_on()
        self.assertEqual(self._intents(fix),
                         ["ABSENT"] * units.PUBLICATION_TRIES)
        self.assertEqual((self._state(fix), self._main()),
                         ("COMMITTING", self.sha_old))
        self.assertIn("was tried 3 times and the branch did not move",
                      self._asked("O20")[0]["reason"])

    def test_the_reviews_of_a_refused_candidate_run_again(self):
        """In the standing objective's work the review comes first, so it
        has finished when the publication is refused."""
        self._standing()
        other = _commit(self.repo, self.sha_old, {SCOPE + "/three.txt": "3"})
        third = _commit(self.repo, other, {SCOPE + "/two.txt": "two\n"})

        def moved(sequencer, intent_id, repo):
            # The branch moves between the allowance's check and the CAS.
            _git(repo, "update-ref", MAIN, other)
            return observe_and_resolve(sequencer, intent_id, repo,
                                       executor_fenced=True)
        with mock.patch(CAS, side_effect=moved) as cas:
            self._start(
                {"builder": [_result(self._effect()), _result(
                    self._effect_of(expected_old=other, new_value=third))],
                 "reviewer": [_review(), _review()]},
                answer=reviewed._decide(units.RETRY_UNIT, "O20"), left=1)
            self.assertEqual(cas.call_count, 1)
        self.assertEqual(len(self._bindings("implement-review")), 2,
                         self._snapshot())
        second = self._binding("implement")["sequence_id"]
        self.assertEqual(self._state(second), "VERIFIED", self._snapshot())
        self.assertEqual(self._execution(self._binding("implement-review")[
            "sequence_id"])["candidate_review"]["commit"], third)
        # The next start's allowance publishes exactly what was accepted.
        support.standing_allowance(self.driver, self.repo,
                                   launch_id="ln_" + "0" * 31 + "2")
        self._run_on()
        self.assertEqual(self._main(), third)
        self.assertEqual([g["new_value"] for g in self._grants()],
                         [self.sha_new, third])
        self.assertEqual(self._outcome_record()["fulfillment"], "FULFILLED")


class StaleCandidateTests(_World):
    """C47: a verified candidate no authority covered, whose branch moved on
    past the commit it was made from before its publication began, is an
    outcome the Delegator decides on (O20), not a wait for a permit nobody
    can grant."""

    def _waiting(self, answer=reviewed._complete_when_done, second=None):
        """The verified candidate waits at the boundary (no allowance, no
        word); then the branch moves on to a commit made on its base."""
        other = _commit(self.repo, self.sha_old, {SCOPE + "/three.txt": "3"})
        builder = [_result(self._effect())]
        if second:
            builder.append(second(other))
        self._start({"builder": builder, "reviewer": [_review(), _review()]},
                    answer=answer, left=None)
        fix = self._binding("implement")["sequence_id"]
        self.assertEqual(self._state(fix), "VERIFIED", self._snapshot())
        self.assertEqual(self._outcomes()["implement"]["outcome"], "O19")
        _git(self.repo, "update-ref", MAIN, other)
        return fix, other

    def _moved_records(self):
        return [dict(json.loads(r["facts"]), event_key=r["event_key"])
                for r in self.plan.conn.execute(
                    "SELECT event_key, facts FROM workforce_events WHERE"
                    " event_kind = ? ORDER BY event_id",
                    (units.TARGET_MOVED_KIND,))]

    def test_a_branch_moved_on_before_publication_is_o20(self):
        fix, other = self._waiting()
        self._run_on()
        (moved,) = self._moved_records()
        attempt = self._rows("SELECT attempt_id FROM attempts WHERE"
                             " sequence_id = ?", fix)[0]["attempt_id"]
        self.assertEqual(
            (moved["event_key"], moved["observed"], moved["expected_old"],
             moved["new_value"]),
            ("%s%s:%s" % (units.TARGET_MOVED_KEY, fix, attempt), other,
             self.sha_old, self.sha_new))
        asked = self._asked("O20")[0]
        self.assertEqual((asked["node_key"], asked["label"],
                          asked["permits"]),
                         ("implement", "publication refused",
                          [units.RETRY_UNIT, units.REVISE_UNIT,
                           units.RETIRE_UNIT]))
        self.assertIn("refs/heads/main had moved on to %s before it was"
                      " published" % other[:12], asked["reason"])
        self.assertEqual(
            (asked["publication"]["observation"],
             asked["publication"]["observed"], asked["retry"]["attempts"]),
            ("target_moved_before_publication", other, 1))
        self.assertEqual((self._state(fix), self._intents(fix), self._main()),
                         ("VERIFIED", [], other))

    def test_it_is_recorded_once_and_is_no_longer_a_wait(self):
        fix, _other = self._waiting()
        self._sweep()
        self._sweep()
        self.assertEqual(len(self._moved_records()), 1)
        self.assertEqual(units.publication_waits(
            self.plan, self.driver.ro, self._nodes().values(),
            self.rt.store), [])
        self.assertEqual(self._outcomes()["implement"]["outcome"], "O20")

    def test_nobody_decides_and_the_stale_candidate_is_given_up(self):
        fix, other = self._waiting()
        self._run_on()
        self.assertEqual(self._run()["status"], "COMPLETED", self._snapshot())
        self.assertEqual(self._outcome_record()["fulfillment"],
                         "COMPLETED_WITH_RETIRED_UNITS")
        self.assertEqual((self._state(fix), self._main()), ("VERIFIED", other))

    def test_a_retry_rebuilds_it_from_the_branch_as_it_is(self):
        def again(base):
            head = _commit(self.repo, base, {SCOPE + "/two.txt": "two\n"})
            self.third = head
            return _result(self._effect_of(expected_old=base,
                                           new_value=head))
        fix, other = self._waiting(
            reviewed._decide(units.RETRY_UNIT, "O20"), again)
        self._run_on()
        first, second = self._bindings("implement")
        self.assertEqual((first["status"], first["sequence_id"]),
                         ("SUPERSEDED", fix))
        self.assertEqual(self._state(second["sequence_id"]), "VERIFIED",
                         self._snapshot())
        self.assertEqual(self._outcomes()["implement"]["outcome"], "O19")
        # The replaced candidate stays verified, and nothing publishes it.
        self.assertEqual((self._state(fix), self._intents(fix)),
                         ("VERIFIED", []))
        self.driver.taskforce.publication.record_operator_authorization(
            [{"sequence_id": second["sequence_id"], "commit": self.third,
              "expected_old": other}],
            {"words": "Yes, publish the rebuilt fix"})
        self._run_on()
        self.assertEqual(self._main(), self.third)
        self.assertEqual(self._outcome_record()["fulfillment"], "FULFILLED")

    def test_a_branch_on_another_line_keeps_the_candidate_waiting(self):
        """A target at a commit that does not descend from the candidate's
        base is another line of history: nothing is recorded."""
        self._start({"builder": [_result(self._effect())],
                     "reviewer": [_review()]}, left=None)
        elsewhere = _git(self.repo, "commit-tree", self.sha_old + "^{tree}",
                         "-m", "another line")
        _git(self.repo, "update-ref", MAIN, elsewhere)
        self._run_on()
        self.assertEqual(self._moved_records(), [])
        self.assertEqual(self._outcomes()["implement"]["outcome"], "O19")
        self.assertEqual(self._asked("O20"), [])


class DeclinedCandidateTests(_World):
    """C48: the operator's refusal of an exact verified candidate. It is
    never published, its unit is an outcome the Delegator decides on (O21),
    and a revision's instruction carries the operator's words."""

    WORDS = "Send it back"
    REASON = "its test runs the CLI with -I, which drops PYTHONPATH"

    def _rt(self):
        from types import SimpleNamespace
        return SimpleNamespace(db=SimpleNamespace(conn=self.driver.ro),
                               plan=self.plan, store=self.rt.store,
                               clock=self.clock)

    def _verified(self, answer=reviewed._complete_when_done, second=None):
        """A verified candidate that waits at the boundary (no allowance,
        no word)."""
        builder = [_result(self._effect())]
        if second is not None:
            builder.append(second)
        self._start({"builder": builder, "reviewer": [_review(), _review()]},
                    answer=answer, left=None)
        fix = self._binding("implement")["sequence_id"]
        self.assertEqual(self._state(fix), "VERIFIED", self._snapshot())
        self.assertEqual(self._outcomes()["implement"]["outcome"], "O19")
        return fix

    def _decline(self, fix):
        from intelligence.cli import _operator_decline
        (record,) = _operator_decline(self._rt(), [fix], self.WORDS,
                                      self.REASON)
        return record

    def test_a_declined_candidate_is_o21_and_never_published(self):
        fix = self._verified()
        record = self._decline(fix)
        self.assertEqual(
            (record["candidate_commit"], record["words"], record["reason"],
             record["given_through"]),
            (self.sha_new, self.WORDS, self.REASON,
             "engineer --decline-publication"))
        self._run_on()
        asked = self._asked("O21")[0]
        self.assertEqual((asked["node_key"], asked["label"],
                          asked["permits"]),
                         ("implement", "declined by the operator",
                          [units.REVISE_UNIT, units.RETIRE_UNIT]))
        self.assertIn('"Send it back"; the reason given: %s' % self.REASON,
                      asked["reason"])
        self.assertEqual((self._state(fix), self._intents(fix), self._main()),
                         ("VERIFIED", [], self.sha_old))
        self.assertEqual(units.publication_waits(
            self.plan, self.driver.ro, self._nodes().values(),
            self.rt.store), [])

    def test_nobody_decides_and_the_declined_unit_is_given_up(self):
        fix = self._verified()
        self._decline(fix)
        self._run_on()
        self.assertEqual(self._run()["status"], "COMPLETED", self._snapshot())
        self.assertEqual(self._outcome_record()["fulfillment"],
                         "COMPLETED_WITH_RETIRED_UNITS")
        self.assertEqual(self._main(), self.sha_old)

    def test_a_revision_carries_the_words_and_your_word_publishes_it(self):
        third = self._another_change()
        fix = self._verified(
            reviewed._decide(units.REVISE_UNIT, "O21",
                             description="Make the change again, answering"
                                         " the operator."),
            _result(self._effect(new_value=third)))
        self._decline(fix)
        self._run_on()
        first, second = self._bindings("implement")
        self.assertEqual((first["status"], first["sequence_id"]),
                         ("FAILED", fix))
        self.assertEqual(self._state(second["sequence_id"]), "VERIFIED",
                         self._snapshot())
        instruction = self._nodes()["implement"]["description"]
        self.assertIn(units.REFUSALS_HEADING, instruction)
        self.assertIn('"Send it back"; the reason given: ' + self.REASON,
                      instruction)
        (revised,) = self._applied(units.REVISE_UNIT)
        (refusal,) = revised["effect"]["corrections"]["operator_refusals"]
        self.assertEqual((refusal["sequence_id"], refusal["candidate_commit"]),
                         (fix, self.sha_new))
        self.assertEqual(self._outcomes()["implement"]["outcome"], "O19")
        self.driver.taskforce.publication.record_operator_authorization(
            [{"sequence_id": second["sequence_id"], "commit": third,
              "expected_old": self.sha_old}],
            {"words": "Yes, publish the revised fix"})
        self._run_on()
        self.assertEqual(self._main(), third)
        self.assertEqual((self._state(fix), self._intents(fix)),
                         ("VERIFIED", []))
        self.assertEqual(self._outcome_record()["fulfillment"], "FULFILLED")

    def test_what_cannot_be_declined_is_refused(self):
        from intelligence.cli import _operator_authorization, _operator_decline
        from intelligence.runtime import ConfigError
        fix = self._verified()
        with self.assertRaises(ConfigError):
            _operator_decline(self._rt(), [fix], "  ")
        with self.assertRaises(ConfigError):
            _operator_decline(self._rt(), ["sq_" + "0" * 32], self.WORDS)
        self._decline(fix)
        with self.assertRaises(ConfigError) as twice:
            _operator_decline(self._rt(), [fix], self.WORDS)
        self.assertIn("declined already", str(twice.exception))
        with self.assertRaises(ConfigError) as authorized:
            _operator_authorization(self._rt(), [fix], "Publish it")
        self.assertIn("never published", str(authorized.exception))

    def test_a_candidate_with_a_permit_cannot_be_declined(self):
        from intelligence.cli import _operator_decline
        from intelligence.runtime import ConfigError
        self._start({"builder": [_result(self._effect())],
                     "reviewer": [_review()]}, left=None)
        fix = self._binding("implement")["sequence_id"]
        self.rt.sequencer.grant_permit(fix, permitted_uses=1)
        with self.assertRaises(ConfigError):
            _operator_decline(self._rt(), [fix], self.WORDS)


class DeploymentTests(unittest.TestCase):
    """D-TF-105: a published fix whose objective is not fulfilled is put in
    effect by no other fix's deployment."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "repo"
        self.old, self.first = support.init_git_repo(self.root)
        self.second = _commit(self.root, self.first,
                              {SCOPE + "/three.txt": "three\n"})
        _git(self.root, "checkout", "-q", "--detach", self.old)
        _git(self.root, "update-ref", MAIN, self.second)
        self.plan = PlanStore(str(Path(self.tmp.name) / "intelligence.db"))

    def tearDown(self):
        self.plan.close()
        self.tmp.cleanup()

    def _update(self, first, second):
        from intelligence.driver import ContinuousDriver
        driver = ContinuousDriver.__new__(ContinuousDriver)
        driver.problem_context = problems.ProblemContext(
            code_root=self.root, code_revision=self.old,
            repo_path=self.root, self_update=True)
        driver.engineer = mock.Mock()
        driver.engineer.environment.declaration = {"canonical_ref": MAIN}
        driver.clock = support.manual_clock()
        driver.plan, driver.ro = self.plan, None
        driver.engineering_problems = lambda: []
        received = [{"receipt_id": "sr_%d" % n, "objective_id": "obj-%d" % n,
                     "sequence_id": "sq_%d" % n, "commit": commit,
                     "fulfilled": fulfilled}
                    for n, (commit, fulfilled) in enumerate(
                        ((self.first, first), (self.second, second)))]
        with mock.patch("intelligence.driver.received_publications",
                        return_value=received), \
                mock.patch.object(deployment, "self_check",
                                  return_value=(True, "")):
            return driver.self_update()

    def _events(self, kind):
        return [json.loads(r["facts"]) for r in self.plan.conn.execute(
            "SELECT facts FROM workforce_events WHERE event_kind = ?",
            (kind,))]

    def test_two_fulfilled_fixes_are_both_put_in_effect(self):
        restart = self._update(True, True)
        self.assertEqual((restart["to"], restart["commits"]),
                         (self.second, [self.first, self.second]))
        self.assertNotIn("held", self._events("self_update")[0])

    def test_an_unfulfilled_fix_above_is_left_out(self):
        restart = self._update(True, False)
        self.assertEqual((restart["to"], restart["commits"]),
                         (self.first, [self.first]))
        self.assertEqual(deployment.revision(self.root), self.first)
        (facts,) = self._events("self_update")
        self.assertEqual([h["commit"] for h in facts["held"]], [self.second])

    def test_an_unfulfilled_fix_below_holds_the_one_made_on_it(self):
        self.assertIsNone(self._update(False, True))
        self.assertEqual(deployment.revision(self.root), self.old)
        (facts,) = self._events("self_update_held")
        self.assertEqual((facts["pending"],
                          [h["commit"] for h in facts["held"]]),
                         ([self.second], [self.first]))

    def test_unfulfilled_fixes_alone_put_nothing_in_effect(self):
        self.assertIsNone(self._update(False, False))
        self.assertEqual(deployment.revision(self.root), self.old)
        self.assertEqual(self._events("self_update_held"), [])


if __name__ == "__main__":
    unittest.main()
