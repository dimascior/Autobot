"""A source change is governed by its independent review on the orchestrated
path (D-TF-100), and the standing allowance publishes only a verified
candidate that review accepted (D-TF-101).

Work order 5 (2026-12-03), sections 8, 11, 22 and 29. Two things were found
while the self-repair proof was prepared. A review of a source change waits
for that change's acceptance, which follows its publication, so the standing
allowance published a fix before anybody had reviewed it. And on the
orchestrated path only research was governed by its reviews, so a run whose
review rejected a change completed FULFILLED, and the fix would have been put
in effect.

One sentence per test. The driven ones use test_stuck_units' world with a
real SOURCE_MODIFYING unit whose session proposes moving refs/heads/main of
the test repository from commit A to commit B, and the real Sequencer,
Taskforce and local CAS.
"""

import json
import subprocess
import unittest
from unittest import mock

from autobot.models import instant

import support
from intelligence import ContinuousDriver, closure, problems
from intelligence import outcomes as units
from intelligence.compiler import compile_proposal
from intelligence.coordinator import DeterministicCoordinatorPolicy
from intelligence.engineer import EngineerService
from intelligence.prompts import (
    INPUTS_NOTE,
    REVIEWS_ACCEPTED,
    REVIEWS_CANDIDATE,
    compose_specialist_prompt,
)

from test_publication_wait import _IMPLEMENT, _git
from test_stuck_units import (
    OBJECTIVE,
    _Case,
    _Delegator,
    _Engineer,
    _PassRunner,
    _Transport,
    _complete_when_done,
    _result,
    _review,
    _review_of,
)


class _Staging(_Transport):
    """The fake transport, keeping what each call was given. Each session
    says it was given its contract's frozen prompt, as authority checks
    (INV-49), and its transcript holds the inputs note it was given."""

    def __init__(self):
        _Transport.__init__(self)
        self.staged = {}
        self.prompt_of = None

    def stage_inputs(self, call_id, files):
        self.staged.setdefault(call_id, []).extend(files)

    def collect(self, call_id):
        result = _Transport.collect(self, call_id)
        if result is None:
            return None
        told = json.dumps({"prompt": self.prompt_of(call_id)},
                          sort_keys=True).encode("utf-8")
        note = dict(self.staged.get(call_id) or []).get("README") or b""
        says = {"obj-11": lambda data: told,
                "obj-13": lambda data: data + note}
        return dict(result, witness_files=[
            (kind, source, says.get(kind, lambda data: data)(data))
            for kind, source, data in result["witness_files"]])


def _decide(cls, kind, **fields):
    """Answer ``cls`` once for a unit whose outcome ``kind`` permits it, then
    complete the run once everything is done."""
    done = []

    def answer(view):
        for outcome in view.unit_outcomes:
            if not done and outcome["outcome"] == kind and \
                    cls in outcome["permits"]:
                done.append(outcome["node_key"])
                return [dict({"class": cls, "rationale": "the review says so",
                              "node_key": outcome["node_key"]}, **fields)]
        return _complete_when_done(view)
    return answer


class _World(_Case):
    """The stuck-units world with an allowance, and the standing objective's
    scope bound to the test repository."""

    def setUp(self):
        _Case.setUp(self)
        self.transport = _Staging()
        self.sha_old = _git(self.repo, "rev-parse", "refs/heads/main")
        self.sha_new = _git(self.repo, "rev-parse", "HEAD")

    def _effect(self, new_value=None):
        return json.dumps({"target_ref": "refs/heads/main",
                           "expected_old": self.sha_old,
                           "new_value": new_value or self.sha_new}
                          ).encode("utf-8")

    def _another_change(self):
        """A second commit on A: what a revised session proposes."""
        _git(self.repo, "checkout", "-q", "--detach", self.sha_old)
        path = self.repo / "docs" / "architecture" / "chapter1" / "three.txt"
        path.write_text("three\n", encoding="utf-8")
        _git(self.repo, "add", "docs/architecture/chapter1/three.txt")
        _git(self.repo, "commit", "-q", "-m", "commit C")
        return _git(self.repo, "rev-parse", "HEAD")

    def _standing(self, received=True, scope=None):
        now = instant(self.clock.now())
        standing, _created = problems.ensure_standing_objective(self.plan,
                                                                now)
        problems.record_standing_scope(
            self.plan, scope or problems.standing_scope_record(self.repo),
            now)
        if received:
            with self.plan.transaction() as cur:
                for ddl in problems.STANDING_RECEIPTS_DDL:
                    cur.execute(ddl)
                cur.execute(
                    "INSERT INTO standing_receipts VALUES ('sr_1', ?, 'oc_1',"
                    " ?, '[]', 'src/intelligence/candidates.py', ?,"
                    " 'sha256:scope', ?)",
                    (standing, OBJECTIVE,
                     problems.STANDING_ADMISSION_RULE_ID, now))
        return standing

    def _start(self, scripts, answer=_complete_when_done, left=3,
               decisions=None):
        self.transport.scripts = scripts
        now = instant(self.clock.now())
        self.plan.add_objective(OBJECTIVE, "Fix the admission rule.",
                                "operator", now)
        self.delegator = _Delegator(decisions or _IMPLEMENT, answer)
        self.driver = ContinuousDriver(
            self.plan, self.rt.registry, self.rt.sequencer, self.rt.store,
            self.env, self.clock, _Engineer(), self.transport,
            _PassRunner(self.rt.sequencer), self.pool,
            self.dir / "autobot.db", repo_path=self.repo,
            repository_context="reviewed publication test",
            coordinator_policy=DeterministicCoordinatorPolicy(
                mode="ORCHESTRATOR_ELEVATED"),
            orchestrator_policy=self.delegator, isolate_read_only=True,
            freeze_prompts=True)
        if left is not None:
            # Work order 6 (D-TF-111): the allowance a driver start
            # establishes from its frozen configuration.
            support.standing_allowance(self.driver, self.repo, uses=left)
        self.transport.prompt_of = self._prompt
        return self.driver.run_until_stable(max_steps=64, end_state=True)

    def _prompt(self, call_id):
        """The frozen prompt of the contract a call runs."""
        row = self.driver.ro.execute(
            "SELECT s.record_hash FROM attempt_calls c JOIN attempts a ON"
            " a.attempt_id = c.attempt_id JOIN sequences s ON s.sequence_id"
            " = a.sequence_id WHERE c.call_id = ?", (call_id,)).fetchone()
        record = self.driver.taskforce._record_payload(row["record_hash"])
        return self.rt.store.get(record["specification_inputs"][
            "name_to_exact_byte_sha256"]["specialist_prompt"]).decode("utf-8")

    def _main(self):
        return _git(self.repo, "rev-parse", "refs/heads/main")

    def _binding(self, key, ordinal=-1):
        return self._bindings(key)[ordinal]

    def _rows(self, sql, *args):
        return [dict(r) for r in self.driver.ro.execute(sql, args)]

    def _execution(self, sequence_id):
        row = self.plan.conn.execute(
            "SELECT execution FROM project_assignments WHERE sequence_id = ?"
            " ORDER BY attempt_ordinal DESC LIMIT 1",
            (sequence_id,)).fetchone()
        return json.loads(row["execution"] or "{}") if row else None

    def _grants(self):
        return [json.loads(r["facts"]) for r in self.plan.conn.execute(
            "SELECT facts FROM workforce_events WHERE event_kind ="
            " 'standing_permit' ORDER BY event_id")]

    def _journal(self, machine, subject, to_state):
        for row in self._rows("SELECT seq, payload FROM transition_journal"
                              " ORDER BY seq"):
            entry = json.loads(row["payload"])
            if (entry.get("machine"), entry.get("subject_id"),
                    entry.get("to_state")) == (machine, subject, to_state):
                return row["seq"]
        return None

    def _record(self, key):
        return self.driver.taskforce._record_payload(
            self._binding(key)["record_hash"])

    def _outcome_record(self):
        return closure.run_outcome(self.plan,
                                   self._run()["orchestration_id"])


class ReviewBeforePublicationTests(_World):
    """D-TF-101, driven: in work the standing objective received, the review
    examines the verified candidate, and the allowance publishes only what
    it accepted."""

    def test_an_accepted_candidate_is_published_after_its_review(self):
        self._standing()
        self._start({"builder": [_result(self._effect())],
                     "reviewer": [_review()]})
        fix = self._binding("implement")["sequence_id"]
        review = self._binding("implement-review")["sequence_id"]
        self.assertEqual(self._state(fix), "COMPLETED", self._snapshot())
        self.assertEqual(self._state(review), "COMPLETED")
        self.assertEqual(self._main(), self.sha_new)
        # The review finished before the ref's move began.
        self.assertLess(self._journal("sequence", review, "COMPLETED"),
                        self._journal("sequence", fix, "COMMITTING"))
        (grant,) = self._grants()
        examined = self._execution(review)
        self.assertEqual(examined["source_revision"], self.sha_new)
        self.assertEqual(
            (examined["candidate_review"]["sequence_id"],
             examined["candidate_review"]["commit"],
             examined["candidate_review"]["published"]),
            (fix, self.sha_new, False))
        self.assertEqual(
            (grant["review"]["sequence_id"], grant["review"]["judgment"],
             grant["review"]["commit"], grant["attempt_id"]),
            (review, "ACCEPT", self.sha_new,
             examined["candidate_review"]["attempt_id"]))
        self.assertEqual(self._run()["status"], "COMPLETED", self._snapshot())
        self.assertEqual(self._outcome_record()["fulfillment"], "FULFILLED")

    def test_the_reviews_contract_waits_for_no_acceptance(self):
        self._standing()
        self._start({"builder": [_result(self._effect())],
                     "reviewer": [_review()]})
        record = self._record("implement-review")
        self.assertEqual(record["predecessors"], [])
        body = json.loads(self.plan.proposal(
            self._binding("implement-review")["proposal_id"])["body"])
        reviewed = self._binding("implement")["record_hash"]
        self.assertEqual(body["review_of"], {"record_hash": reviewed,
                                             "before_publication": True})
        (call,) = [r["call_id"] for r in self._rows(
            "SELECT c.call_id FROM attempts a JOIN attempt_calls c ON"
            " c.attempt_id = a.attempt_id WHERE a.sequence_id = ?",
            self._binding("implement-review")["sequence_id"])]
        prompt = self._prompt(call)
        self.assertIn(reviewed, prompt)
        self.assertIn(REVIEWS_CANDIDATE, prompt)
        self.assertNotIn(REVIEWS_ACCEPTED, prompt)

    def test_the_reviewer_is_given_the_candidate_and_its_commit(self):
        self._standing()
        self._start({"builder": [_result(self._effect())],
                     "reviewer": [_review()]})
        review = self._binding("implement-review")["sequence_id"]
        (call,) = [r["call_id"] for r in self._rows(
            "SELECT c.call_id FROM attempts a JOIN attempt_calls c ON"
            " c.attempt_id = a.attempt_id WHERE a.sequence_id = ?", review)]
        files = dict(self.transport.staged[call])
        self.assertEqual(files["implement"], self._effect())
        note = files["README"].decode("utf-8")
        self.assertIn("It is verified and not published.", note)
        self.assertIn("git diff %s %s" % (self.sha_old, self.sha_new), note)
        self.assertIn("the files in it ARE the changed files", note)
        self.assertIn("the work under review is not accepted", note)
        execution = self._execution(review)
        self.assertNotIn("predecessor_inputs", execution)
        self.assertEqual(execution["candidate_input"]["commit"], self.sha_new)

    def test_the_review_waits_unstaffed_until_the_change_is_verified(self):
        self._standing()
        self._start({"builder": [], "reviewer": [_review()]})
        review = self._binding("implement-review")["sequence_id"]
        self.assertEqual(self._state(review), "READY", self._snapshot())
        self.assertIsNone(self._execution(review))
        waits = self.driver.taskforce.staffing_waits()
        self.assertEqual((waits[review]["cause"], waits[review]["retire"]),
                         ("candidate_not_verified", False))
        found = {o["node_key"]: o for o in units.derive_outcomes(
            self.plan, self.driver.ro, self._nodes().values(), self.rt.store,
            waits=waits)}
        self.assertEqual((found["implement-review"]["outcome"],
                          found["implement-review"]["permits"]), ("O17", []))

    def test_a_rejected_candidate_is_not_published(self):
        self._standing()
        self._start({"builder": [_result(self._effect())],
                     "reviewer": [_review(judgment="REJECT")]})
        fix = self._binding("implement")["sequence_id"]
        self.assertEqual(self._state(fix), "VERIFIED", self._snapshot())
        self.assertEqual(self._main(), self.sha_old)
        self.assertEqual(self._grants(), [])
        self.assertEqual(self._rows("SELECT * FROM permit_state"), [])
        asked = [o for v in self.delegator.asked_about("O15")
                 for o in v.unit_outcomes if o["outcome"] == "O15"]
        self.assertEqual((asked[0]["node_key"], asked[0]["permits"]),
                         ("implement", [units.REVISE_UNIT,
                                        units.REQUEST_REVIEW,
                                        units.RETIRE_UNIT]))

    def test_a_rejected_candidate_nobody_decides_on_waits_for_no_permit(
            self):
        """Nothing waits on you for it: the end state retires it, as any
        unit nobody moved, and says so."""
        self._standing()
        closing = self._start({"builder": [_result(self._effect())],
                               "reviewer": [_review(judgment="REJECT")]})
        self.assertEqual(closing["authority_waits"], [])
        self.assertEqual(self._run()["status"], "COMPLETED", self._snapshot())
        self.assertEqual(self._binding("implement")["status"], "FAILED")
        outcome = self._outcome_record()
        self.assertEqual(outcome["fulfillment"],
                         "COMPLETED_WITH_RETIRED_UNITS")
        self.assertIn("implement", outcome["basis"]["retired"])
        # Its candidate stays in the ledger, inert: nothing publishes it.
        self.driver.taskforce.advance_authority_arcs(
            instant(self.clock.now()))
        self.assertEqual(self._main(), self.sha_old)

    def test_a_revision_after_a_rejection_is_reviewed_again_and_published(
            self):
        self._standing()
        second = self._another_change()
        self._start(
            {"builder": [_result(self._effect()),
                         _result(self._effect(second))],
             "reviewer": [_review(judgment="REJECT"), _review()]},
            answer=_decide(units.REVISE_UNIT, "O15",
                           description="Add the third page instead."))
        first, revised = self._bindings("implement")
        self.assertEqual(first["status"], "SUPERSEDED")
        self.assertEqual(self._state(first["sequence_id"]), "VERIFIED")
        self.assertEqual(self._state(revised["sequence_id"]), "COMPLETED",
                         self._snapshot())
        self.assertEqual(self._main(), second)
        (grant,) = self._grants()
        self.assertEqual(grant["review"]["commit"], second)
        self.assertEqual([r["sequence_id"] for r in self._rows(
            "SELECT sequence_id FROM permit_state")],
            [revised["sequence_id"]])
        self.assertEqual(self._outcome_record()["fulfillment"], "FULFILLED")

    def test_a_review_that_examined_nothing_publishes_nothing(self):
        self._standing()
        self._start({"builder": [_result(self._effect())],
                     "reviewer": [_review("NOT_EXAMINED", None)]})
        self.assertEqual(self._main(), self.sha_old)
        asked = [o for v in self.delegator.asked_about("O12")
                 for o in v.unit_outcomes if o["outcome"] == "O12"]
        self.assertEqual((asked[0]["node_key"], asked[0]["permits"]),
                         ("implement", [units.REQUEST_REVIEW,
                                        units.RETIRE_UNIT]))
        self.assertEqual(self._outcome_record()["fulfillment"],
                         "COMPLETED_WITH_RETIRED_UNITS")

    def test_a_second_review_may_accept_what_the_first_rejected(self):
        self._standing()
        asked = []

        def answer(view):
            for outcome in view.unit_outcomes:
                if not asked and outcome["outcome"] == "O15":
                    asked.append(outcome["node_key"])
                    # In the same words it would be the same contract.
                    return [dict(_review_of("second-review", "implement"),
                                 description="The first review misread the"
                                             " change: check it again.")]
            return _complete_when_done(view)

        self._start({"builder": [_result(self._effect())],
                     "reviewer": [_review(judgment="REJECT"), _review()]},
                    answer=answer)
        second = self._binding("second-review")["sequence_id"]
        self.assertEqual(self._main(), self.sha_new, self._snapshot())
        (grant,) = self._grants()
        self.assertEqual(grant["review"]["sequence_id"], second)

    def test_an_accepted_candidate_waits_at_the_boundary_without_allowance(
            self):
        self._standing()
        closing = self._start({"builder": [_result(self._effect())],
                               "reviewer": [_review()]}, left=0)
        fix = self._binding("implement")["sequence_id"]
        self.assertEqual(self._state(fix), "VERIFIED")
        self.assertEqual(self._outcomes()["implement"]["outcome"], "O19")
        (wait,) = closing["authority_waits"]
        self.assertEqual(wait["sequence_id"], fix)
        self.assertEqual(self._run()["status"], "ACTIVE")
        # The allowance of the next driver start publishes what was accepted.
        support.standing_allowance(self.driver, self.repo,
                                   launch_id="ln_" + "0" * 31 + "2")
        self.driver.run_until_stable(max_steps=64, end_state=True)
        self.assertEqual(self._main(), self.sha_new)

    def test_a_restart_between_the_review_and_the_grant_decides_the_same(
            self):
        self._standing()
        self._start({"builder": [_result(self._effect())],
                     "reviewer": [_review()]}, left=None)
        fix = self._binding("implement")["sequence_id"]
        taskforce = self.driver.taskforce
        att = self.driver.ro.execute(
            "SELECT attempt_id FROM attempts WHERE sequence_id = ? AND state"
            " = 'VERIFIED'", (fix,)).fetchone()
        effect = taskforce._proposed_effect(att["attempt_id"])
        before = taskforce._accepting_review(fix, att, effect)
        self.assertEqual(before["judgment"], "ACCEPT")
        self.assertEqual(taskforce._accepting_review(fix, att, effect),
                         before)

    def test_a_review_of_another_candidate_accepts_nothing(self):
        self._standing()
        self._start({"builder": [_result(self._effect())],
                     "reviewer": [_review()]}, left=None)
        fix = self._binding("implement")["sequence_id"]
        taskforce = self.driver.taskforce
        att = self.driver.ro.execute(
            "SELECT attempt_id FROM attempts WHERE sequence_id = ? AND state"
            " = 'VERIFIED'", (fix,)).fetchone()
        effect = taskforce._proposed_effect(att["attempt_id"])
        other = dict(effect, new_value=self.sha_old)
        self.assertIsNone(taskforce._accepting_review(fix, att, other))
        self.assertIsNone(taskforce._accepting_review(
            fix, {"attempt_id": "at_other"}, effect))

    def test_a_review_by_the_candidates_own_author_accepts_nothing(self):
        self._standing()
        self._start({"builder": [_result(self._effect())],
                     "reviewer": [_review()]}, left=None)
        fix = self._binding("implement")["sequence_id"]
        review = self._binding("implement-review")["sequence_id"]
        taskforce = self.driver.taskforce
        att = self.driver.ro.execute(
            "SELECT attempt_id FROM attempts WHERE sequence_id = ? AND state"
            " = 'VERIFIED'", (fix,)).fetchone()
        effect = taskforce._proposed_effect(att["attempt_id"])
        with self.plan.transaction() as cur:
            cur.execute("UPDATE project_assignments SET specialist_id ="
                        " (SELECT specialist_id FROM project_assignments"
                        " WHERE sequence_id = ?) WHERE sequence_id = ?",
                        (fix, review))
        self.assertIsNone(taskforce._accepting_review(fix, att, effect))

    def test_a_retired_candidate_is_never_published(self):
        self._standing()
        self._start({"builder": [_result(self._effect())],
                     "reviewer": [_review()]}, left=None)
        binding = self._binding("implement")
        with self.plan.transaction() as cur:
            self.plan.update_authority_binding(
                cur, binding["binding_id"], status="FAILED",
                superseded_utc=instant(self.clock.now()))
        support.standing_allowance(self.driver, self.repo)
        self.driver.taskforce.advance_authority_arcs(
            instant(self.clock.now()))
        self.assertEqual(self._main(), self.sha_old)
        self.assertEqual(self._grants(), [])


class WhereTheRuleDoesNotHoldTests(_World):
    """A review comes before publication only in the standing objective's
    work, under a scope that states the rule."""

    def _edges(self):
        return [e["edge_id"] for e in self._record(
            "implement-review")["predecessors"]]

    def test_work_nobody_received_is_reviewed_after_its_acceptance(self):
        self._standing(received=False)
        self._start({"builder": [_result(self._effect())],
                     "reviewer": [_review()]})
        self.assertEqual(self._edges(), ["review-of"])
        self.assertEqual(self._state(self._binding("implement-review")[
            "sequence_id"]), "BLOCKED")
        self.assertEqual(self._main(), self.sha_old)

    def test_a_scope_without_the_rule_keeps_the_review_after(self):
        scope = problems.standing_scope_record(self.repo)
        del scope["review"]["publication"]
        self._standing(scope=scope)
        self.assertFalse(problems.review_before_publication(self.plan,
                                                            OBJECTIVE))
        self._start({"builder": [_result(self._effect())],
                     "reviewer": [_review()]}, left=None)
        self.assertEqual(self._edges(), ["review-of"])

    def test_the_scope_states_the_rule(self):
        self._standing()
        scope = problems.standing_scope(self.plan)
        self.assertEqual(scope["review"]["publication"],
                         problems.REVIEW_BEFORE_PUBLICATION)
        self.assertEqual(scope["review"]["orchestrated"],
                         closure.CHANGE_REVIEW_POLICY)
        self.assertTrue(problems.review_before_publication(self.plan,
                                                           OBJECTIVE))


class ChangesAreGovernedTests(_World):
    """D-TF-100, driven: on the orchestrated path a source change is governed
    by the reviews its run had made of it."""

    def _published(self, judgment, answer=_complete_when_done):
        self._start({"builder": [_result(self._effect())],
                     "reviewer": [_review(judgment=judgment)]},
                    answer=answer, left=None)
        self.rt.sequencer.grant_permit(
            self._binding("implement")["sequence_id"], permitted_uses=1)
        return self.driver.run_until_stable(max_steps=64, end_state=True)

    def test_an_accepted_change_completes_fulfilled(self):
        self._published("ACCEPT_WITH_NOTES")
        self.assertEqual(self._main(), self.sha_new)
        outcome = self._outcome_record()
        self.assertEqual(outcome["fulfillment"], "FULFILLED")
        self.assertEqual(outcome["basis"]["completion_policy"],
                         closure.CHANGE_REVIEW_POLICY)
        (change,) = outcome["basis"]["change_review"]["changes"]
        self.assertEqual(
            (change["node_key"], change["state"], change["judgment"],
             change["review_key"], change["required"]),
            ("implement", "ACCEPTED", "ACCEPT_WITH_NOTES",
             "implement-review", False))
        self.assertEqual(change["sequence_id"],
                         self._binding("implement")["sequence_id"])

    def test_a_rejected_change_is_not_fulfilled(self):
        self._published("REJECT")
        self.assertEqual(self._main(), self.sha_new)
        self.assertEqual(self._run()["status"], "COMPLETED", self._snapshot())
        outcome = self._outcome_record()
        self.assertEqual(outcome["fulfillment"],
                         "COMPLETED_WITH_REJECTED_WORK")
        self.assertEqual(outcome["basis"]["rejected"], ["implement"])
        (change,) = outcome["basis"]["change_review"]["changes"]
        self.assertEqual(change["state"], "REJECTED")

    def test_a_rejected_change_asks_the_delegator_for_a_decision(self):
        self._published("REJECT")
        self.assertTrue(self.delegator.asked_about("O15"))
        asked = [o for v in self.delegator.asked_about("O15")
                 for o in v.unit_outcomes if o["outcome"] == "O15"]
        self.assertEqual(asked[0]["permits"], [
            units.REVISE_UNIT, units.REQUEST_REVIEW, units.RETIRE_UNIT])

    def test_a_delegator_cannot_complete_over_a_rejected_change(self):
        def answer(view):
            if view.nodes and all(n.get("status") == "COMPLETED"
                                  for n in view.nodes):
                return [{"class": "COMPLETE_RUN", "rationale": "done",
                         "orchestration_id":
                             view.runs[0]["orchestration_id"]}]
            return []
        self._published("REJECT", answer)
        refused = [d for d in self._applied("COMPLETE_RUN")
                   if d.get("status") == "REFUSED"]
        self.assertTrue(refused)
        self.assertIn("source change(s) their review rejected: implement"
                      " (by implement-review)", refused[0]["reason"])

    def test_a_change_nobody_reviewed_is_governed_by_no_review(self):
        self._start({"builder": [_result(self._effect())]}, left=None,
                    decisions=_IMPLEMENT[:1])
        self.rt.sequencer.grant_permit(
            self._binding("implement")["sequence_id"], permitted_uses=1)
        self.driver.run_until_stable(max_steps=64, end_state=True)
        outcome = self._outcome_record()
        self.assertEqual(outcome["fulfillment"], "FULFILLED")
        self.assertNotIn("completion_policy", outcome["basis"])

    def test_a_received_change_nobody_reviewed_is_not_fulfilled(self):
        self._standing()
        self._start({"builder": [_result(self._effect())]},
                    decisions=_IMPLEMENT[:1])
        # The allowance publishes nothing unreviewed; your own word could.
        self.assertEqual(self._main(), self.sha_old)
        self.rt.sequencer.grant_permit(
            self._binding("implement")["sequence_id"], permitted_uses=1)
        self.driver.run_until_stable(max_steps=64, end_state=True)
        outcome = self._outcome_record()
        self.assertEqual(outcome["fulfillment"],
                         "COMPLETED_WITH_UNREVIEWED_WORK")
        (change,) = outcome["basis"]["change_review"]["changes"]
        self.assertEqual((change["state"], change["required"]),
                         ("UNREVIEWED", True))


class ContractTests(unittest.TestCase):
    """What a review before publication freezes, apart from a run."""

    RECORD = "sha256:" + "ab" * 32

    def test_the_prompt_names_the_record_and_not_accepted_work(self):
        text = compose_specialist_prompt(
            "Review it.", "READ_ONLY", review=True,
            candidate_record=self.RECORD)
        self.assertIn(self.RECORD, text)
        self.assertIn(REVIEWS_CANDIDATE, text)
        self.assertNotIn(REVIEWS_ACCEPTED, text)
        self.assertNotIn(INPUTS_NOTE, text)

    def test_another_record_is_another_contract(self):
        texts = {compose_specialist_prompt(
            "Review it.", "READ_ONLY", review=True, candidate_record=r)
            for r in (self.RECORD, "sha256:" + "cd" * 32)}
        self.assertEqual(len(texts), 2)

    def test_a_review_of_accepted_work_reads_as_before(self):
        text = compose_specialist_prompt("Review it.", "READ_ONLY",
                                         review=True, predecessor_inputs=True)
        self.assertIn("You are reviewing work the authority plane has"
                      " accepted. A review counts only if", text)
        self.assertIn(INPUTS_NOTE, text)

    def _service(self, applies=True):
        service = EngineerService.__new__(EngineerService)
        service.plan = mock.Mock()
        service.store = mock.Mock()
        patcher = mock.patch("intelligence.problems."
                             "review_before_publication",
                             return_value=applies)
        patcher.start()
        self.addCleanup(patcher.stop)
        return service

    def _proposal(self, cls="REQUEST_REVIEW"):
        return {"class": cls, "objective_id": "obj-1",
                "review_of": {"record_hash": self.RECORD}}

    def test_a_decomposed_review_of_a_source_change_comes_before(self):
        service = self._service()
        out = service._review_timing(self._proposal(), None,
                                     {self.RECORD: "SOURCE_MODIFYING"})
        self.assertTrue(out["review_of"]["before_publication"])

    def test_a_review_of_read_only_work_does_not(self):
        service = self._service()
        proposal = self._proposal()
        self.assertEqual(service._review_timing(
            proposal, None, {self.RECORD: "READ_ONLY"}), proposal)

    def test_other_work_and_other_classes_do_not(self):
        service = self._service()
        task = self._proposal("CREATE_TASK")
        self.assertEqual(service._review_timing(task, None), task)
        service = self._service(applies=False)
        proposal = self._proposal()
        self.assertEqual(service._review_timing(
            proposal, None, {self.RECORD: "SOURCE_MODIFYING"}), proposal)

    def test_the_operators_word_for_a_replaced_sequence_is_refused(self):
        """Work order 6 (D-TF-113): your word names exact work, so a
        sequence its run replaced or retired is refused by name, and nothing
        is granted to anything (test_publication_requests drives the rest)."""
        from intelligence import cli
        from intelligence.runtime import ConfigError
        rt = mock.Mock()
        rt.plan.authority_binding_for_sequence.side_effect = lambda sid: {
            "sq_gone": {"status": "FAILED"},
            "sq_replaced": {"status": "SUPERSEDED"},
            "sq_mine": {"status": "BOUND"}}[sid]
        rt.db.conn.execute.return_value.fetchone.return_value = None
        for named in (["sq_gone"], ["sq_replaced"], ["sq_replaced",
                                                     "sq_mine"]):
            with self.subTest(named):
                with self.assertRaises(ConfigError):
                    cli._operator_authorization(rt, named, "Yes")
        rt.sequencer.grant_permit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
