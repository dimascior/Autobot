"""Review observations, their grounding, review obligations and review
policies (work order 6; D-TF-114 to D-TF-116).

A review states facts (observations bound to exact places), interprets them
(findings that name the observations they rest on) and judges (ACCEPT,
ACCEPT_WITH_NOTES or REJECT). The facts are checked deterministically
against the revision the review was given; a review whose facts do not hold
governs nothing and its mismatch is reported. Each review fills a named
obligation, so two reviews in the same words are two contracts, and a
policy says how many independent reviews a change needs.

One sentence per test. The driven ones run the real Sequencer, Taskforce
and local CAS over a real repository, with the production setting
``review_obligations`` on.
"""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

import support
from autobot import review_evidence as rev
from autobot.models import instant

from intelligence import ContinuousDriver, query, review_policy
from intelligence import outcomes as units
from intelligence.coordinator import DeterministicCoordinatorPolicy
from intelligence.prompts import (
    OBLIGATION_NOTE,
    REVIEW_EVIDENCE_CONTRACT,
    compose_specialist_prompt,
)

import test_publication_authority as authority_world
import test_publication_requests as requests_world
from test_publication_wait import _IMPLEMENT
from test_stuck_units import (
    OBJECTIVE,
    _Delegator,
    _Engineer,
    _PassRunner,
    _complete_when_done,
    _result,
    _review_of,
)

SCOPE = "docs/architecture/chapter1"
NOTE = "docs/notes/n.md"
LINES = "alpha\nbeta\ngamma\ndelta\nepsilon\n"


def _observation(path, location, quote=None, sha=None, version=None,
                 oid="o1"):
    locator = {"domain": "git", "object": path, "location": location}
    if version:
        locator["version"] = version
    out = {"observation_id": oid, "locator": locator,
           "statement": "what those lines show"}
    if quote is not None:
        out["quote"] = quote
    if sha is not None:
        out["sha256"] = sha
    return out


def _review_text(observations=None, findings=None, subject=None,
                 judgment="ACCEPT", evidence=True, raw=None):
    text = "The review.\nAUTOBOT_REVIEW: EXAMINED\n"
    if judgment:
        text += "AUTOBOT_REVIEW_JUDGMENT: %s\n" % judgment
    if evidence:
        block = {"observations": observations or []}
        if subject:
            block["subject"] = {"revision": subject}
        text += "%s\n%s\n%s\n" % (rev.EVIDENCE_BEGIN,
                                  raw if raw is not None
                                  else json.dumps(block), rev.EVIDENCE_END)
    if findings is not None:
        text += "%s\n%s\n%s\n" % (rev.FINDINGS_BEGIN, json.dumps(findings),
                                  rev.FINDINGS_END)
    return text


class _Repo(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name) / "repo"
        self.old, self.new = support.init_git_repo(self.repo)
        self.reviewed = authority_world._commit(self.repo, self.new,
                                                {NOTE: LINES})
        self.later = authority_world._commit(
            self.repo, self.reviewed, {NOTE: LINES.replace("beta", "BETA")})

    def tearDown(self):
        self.tmp.cleanup()

    def _ground(self, text, revision=None):
        return rev.ground_review(text, revision or self.reviewed,
                                 repo_path=self.repo)


class GroundingTests(_Repo):
    """D-TF-114: each fact is checked against the reviewed revision."""

    def test_a_quoted_fact_at_the_reviewed_revision_is_valid(self):
        result = self._ground(_review_text(
            [_observation(NOTE, "L2-L3", quote="beta\ngamma")],
            findings=[], subject=self.reviewed))
        self.assertEqual(result["result"], rev.VALID, result)
        self.assertEqual(result["observations"][0]["status"], "RESOLVED")

    def test_the_digest_is_of_the_exact_lines_each_ending_in_lf(self):
        digest = hashlib.sha256(b"beta\ngamma\n").hexdigest()
        result = self._ground(_review_text(
            [_observation(NOTE, "L2-L3", sha=digest)]))
        self.assertEqual(result["result"], rev.VALID, result)
        wrong = self._ground(_review_text(
            [_observation(NOTE, "L2-L3", sha=hashlib.sha256(
                b"beta\ngamma").hexdigest())]))
        self.assertEqual(wrong["result"], rev.MISMATCH)

    def test_the_review_says_x_and_the_revision_holds_y(self):
        """C17: a review's reason was false and nothing checked it."""
        result = self._ground(_review_text(
            [_observation(NOTE, "L2", quote="the rule is unchanged")],
            judgment="REJECT"))
        self.assertEqual(result["result"], rev.MISMATCH)
        self.assertEqual(result["observations"][0]["reason"],
                         "the quoted text is not there")

    def test_a_wrong_path_is_unresolved(self):
        result = self._ground(_review_text(
            [_observation("docs/notes/missing.md", "L1", quote="alpha")]))
        self.assertEqual((result["result"],
                          result["observations"][0]["status"]),
                         (rev.MISMATCH, "UNRESOLVED"))
        self.assertIn("does not exist", result["observations"][0]["reason"])

    def test_the_right_path_with_the_wrong_range(self):
        moved = self._ground(_review_text(
            [_observation(NOTE, "L4-L5", quote="beta")]))
        self.assertEqual(moved["result"], rev.MISMATCH)
        beyond = self._ground(_review_text(
            [_observation(NOTE, "L4-L9", quote="delta")]))
        self.assertEqual(beyond["observations"][0]["status"], "UNRESOLVED")

    def test_a_previous_candidate_revision_is_not_the_subject(self):
        result = self._ground(_review_text(
            [_observation(NOTE, "L1", quote="alpha", version=self.new)]))
        self.assertEqual(result["result"], rev.MISMATCH)
        self.assertIn("the review's subject is",
                      result["observations"][0]["reason"])

    def test_a_later_candidate_revision_is_not_the_subject(self):
        result = self._ground(_review_text(
            [_observation(NOTE, "L2", quote="BETA", version=self.later)]))
        self.assertEqual(result["result"], rev.MISMATCH)
        stated = self._ground(_review_text(
            [_observation(NOTE, "L1", quote="alpha")], subject=self.later))
        self.assertEqual(stated["result"], rev.MISMATCH)

    def test_an_abbreviated_revision_of_the_subject_is_the_subject(self):
        result = self._ground(_review_text(
            [_observation(NOTE, "L1", quote="alpha",
                          version=self.reviewed[:12])],
            subject=self.reviewed[:12]))
        self.assertEqual(result["result"], rev.VALID, result)

    def test_a_finding_rests_on_resolved_observations(self):
        good = _observation(NOTE, "L1", quote="alpha")
        cases = {"a missing observation": [{"observations": ["o9"]}],
                 "no observation": [{"statement": "x"}],
                 "a false observation": [{"observations": ["o2"]}]}
        observations = [good, _observation(NOTE, "L1", quote="omega",
                                           oid="o2")]
        for why, findings in sorted(cases.items()):
            with self.subTest(why):
                result = self._ground(_review_text(observations, findings))
                self.assertEqual(result["result"], rev.MISMATCH)
                self.assertEqual(result["findings"][0]["status"],
                                 "UNGROUNDED")
        result = self._ground(_review_text([good],
                                           [{"observations": ["o1"]}]))
        self.assertEqual((result["result"], result["findings"][0]["status"]),
                         (rev.VALID, "GROUNDED"))

    def test_no_block_is_absent_and_a_broken_one_malformed(self):
        self.assertEqual(self._ground(_review_text(evidence=False))["result"],
                         rev.ABSENT)
        self.assertEqual(self._ground(_review_text(raw="{not json"))[
            "result"], rev.MALFORMED)
        self.assertEqual(self._ground(_review_text([]))["result"],
                         rev.MISMATCH)

    def test_an_artifact_locator_reads_a_json_pointer(self):
        store = support.make_runtime(Path(self.tmp.name) / "data",
                                     support.manual_clock()).store
        address = store.put(json.dumps({"a": [1, {"b": "x"}]}).encode())
        good = {"observation_id": "o1", "quote": "x", "locator": {
            "domain": "artifact", "version": address, "object": "/a/1/b"}}
        result = rev.ground_review(_review_text([good]), None, store=store)
        self.assertEqual(result["result"], rev.VALID, result)
        bad = dict(good, locator=dict(good["locator"], object="/a/9"))
        result = rev.ground_review(_review_text([bad]), None, store=store)
        self.assertEqual(result["observations"][0]["status"], "UNRESOLVED")

    def test_a_domain_without_a_resolver_is_named(self):
        result = self._ground(_review_text([{
            "observation_id": "o1", "quote": "x",
            "locator": {"domain": "plc", "object": "tag/3"}}]))
        self.assertIn("no resolver for domain 'plc'",
                      result["observations"][0]["reason"])

    def test_the_judgment_stays_the_reviewers_reasoning(self):
        text = _review_text([_observation(NOTE, "L1", quote="alpha")],
                            judgment="REJECT")
        self.assertEqual(self._ground(text)["result"], rev.VALID)
        self.assertEqual((rev.review_judgment(text), rev.review_verdict(text)),
                         ("REJECT", "EXAMINED"))

    def test_the_same_review_grounds_the_same_twice(self):
        text = _review_text([_observation(NOTE, "L1", quote="alpha")])
        self.assertEqual(self._ground(text), self._ground(text))


class GovernsTests(unittest.TestCase):
    """D-TF-114: which collected reviews may govern."""

    CHANGE = rev.obligation("sha256:" + "a" * 64, 1)
    ARTIFACT = rev.obligation("sha256:" + "a" * 64, 1,
                              subject=rev.ARTIFACT_SUBJECT)

    def _governs(self, obligation, result):
        return rev.grounding_governs({
            "review_obligation": obligation,
            "review_grounding": {"result": result}})

    def test_a_review_from_before_obligations_governs_as_it_did(self):
        self.assertTrue(rev.grounding_governs({"review": {}}))

    def test_a_change_review_governs_only_once_grounded(self):
        self.assertTrue(self._governs(self.CHANGE, rev.VALID))
        for result in (rev.MISMATCH, rev.ABSENT, rev.MALFORMED, None):
            self.assertFalse(self._governs(self.CHANGE, result), result)

    def test_an_artifact_review_governs_unless_its_facts_fail(self):
        for result in (rev.VALID, rev.ABSENT, rev.NOT_REQUIRED):
            self.assertTrue(self._governs(self.ARTIFACT, result), result)
        for result in (rev.MISMATCH, rev.MALFORMED):
            self.assertFalse(self._governs(self.ARTIFACT, result), result)


class ObligationTests(unittest.TestCase):
    """D-TF-115: the organizational reason a review exists."""

    RECORD = "sha256:" + "b" * 64

    def test_identical_wording_in_two_slots_is_two_obligations(self):
        first = rev.obligation(self.RECORD, 1, rev.TWO_REVIEWS)
        second = rev.obligation(self.RECORD, 2, rev.TWO_REVIEWS)
        self.assertNotEqual(first["obligation_id"], second["obligation_id"])

    def test_a_restart_derives_the_same_obligation(self):
        self.assertEqual(rev.obligation(self.RECORD, 1, rev.TWO_REVIEWS),
                         rev.obligation(self.RECORD, 1, rev.TWO_REVIEWS))

    def test_record_policy_slot_role_and_purpose_are_its_identity(self):
        base = rev.obligation(self.RECORD, 1)["obligation_id"]
        variants = [rev.obligation("sha256:" + "c" * 64, 1),
                    rev.obligation(self.RECORD, 1, rev.TWO_REVIEWS),
                    rev.obligation(self.RECORD, 2),
                    rev.obligation(self.RECORD, 1, role="investigator"),
                    rev.obligation(self.RECORD, 1, capability="security"),
                    rev.obligation(self.RECORD, 1, purpose="another"),
                    rev.obligation(self.RECORD, 1,
                                   subject=rev.ARTIFACT_SUBJECT)]
        self.assertNotIn(base, [v["obligation_id"] for v in variants])
        self.assertEqual(len({v["obligation_id"] for v in variants}),
                         len(variants))

    def test_the_frozen_prompt_names_it_and_asks_for_evidence(self):
        prompts = [compose_specialist_prompt(
            "Check each claim of implement against its source.",
            "READ_ONLY", review=True,
            obligation=rev.obligation(self.RECORD, slot, rev.TWO_REVIEWS))
            for slot in (1, 2)]
        self.assertNotEqual(prompts[0], prompts[1])
        for slot, prompt in zip((1, 2), prompts):
            self.assertIn("independence slot %d of review policy %s" % (
                slot, rev.TWO_REVIEWS), prompt)
            self.assertIn(REVIEW_EVIDENCE_CONTRACT, prompt)
        self.assertIn("This review fills obligation", OBLIGATION_NOTE)

    def test_an_artifact_review_is_not_asked_for_line_evidence(self):
        prompt = compose_specialist_prompt(
            "Check the synthesis.", "READ_ONLY", review=True,
            obligation=rev.obligation(self.RECORD, 1,
                                      subject=rev.ARTIFACT_SUBJECT))
        self.assertNotIn(REVIEW_EVIDENCE_CONTRACT, prompt)


class PolicyTests(unittest.TestCase):
    """D-TF-116: what satisfies a review policy."""

    def _slot(self, slot, reviewer, judgment):
        return {"slot": slot, "obligation_id": "ro_%d" % slot,
                "review": {"sequence_id": "sq_%d" % slot,
                           "attempt_id": "at_%d" % slot,
                           "specialist_id": reviewer, "judgment": judgment,
                           "grounding": rev.VALID}}

    def test_under_one_review_the_newest_decides(self):
        result = rev.policy_result(rev.ONE_REVIEW, [
            self._slot(1, "sp_a", "REJECT"), self._slot(2, "sp_b",
                                                        "ACCEPT")])
        self.assertEqual(result["result"], rev.SATISFIED)
        self.assertEqual([s["slot"] for s in result["slots"]], [2])

    def test_two_reviews_by_distinct_reviewers_that_accept_satisfy_it(self):
        result = rev.policy_result(rev.TWO_REVIEWS, [
            self._slot(1, "sp_a", "ACCEPT"),
            self._slot(2, "sp_b", "ACCEPT_WITH_NOTES")], ["sp_author"])
        self.assertEqual((result["result"], result["missing_reviews"]),
                         (rev.SATISFIED, 0))
        self.assertEqual([(s["review_sequence_id"], s["judgment"])
                          for s in result["slots"]],
                         [("sq_1", "ACCEPT"), ("sq_2", "ACCEPT_WITH_NOTES")])
        again = rev.policy_result(rev.TWO_REVIEWS, [
            self._slot(1, "sp_a", "ACCEPT"),
            self._slot(2, "sp_b", "ACCEPT_WITH_NOTES")], ["sp_author"])
        self.assertEqual(again["binding_sha256"], result["binding_sha256"])

    def test_a_rejection_rejects_it(self):
        result = rev.policy_result(rev.TWO_REVIEWS, [
            self._slot(1, "sp_a", "ACCEPT"), self._slot(2, "sp_b",
                                                        "REJECT")])
        self.assertEqual(result["result"], rev.REJECTED)

    def test_the_same_reviewer_twice_fills_one_requirement(self):
        result = rev.policy_result(rev.TWO_REVIEWS, [
            self._slot(1, "sp_a", "ACCEPT"), self._slot(2, "sp_a",
                                                        "ACCEPT")])
        self.assertEqual((result["result"], result["missing_reviews"],
                          result["slots"][1]["state"]),
                         (rev.PENDING, 1, "NOT_INDEPENDENT"))

    def test_an_author_fills_none(self):
        result = rev.policy_result(rev.TWO_REVIEWS, [
            self._slot(1, "sp_author", "ACCEPT"),
            self._slot(2, "sp_b", "ACCEPT")], ["sp_author"])
        self.assertEqual((result["result"], result["missing_reviews"]),
                         (rev.PENDING, 1))

    def test_a_further_independent_review_fills_what_is_missing(self):
        result = rev.policy_result(rev.TWO_REVIEWS, [
            self._slot(1, "sp_a", "ACCEPT"), self._slot(2, "sp_a", "ACCEPT"),
            self._slot(3, "sp_c", "ACCEPT")])
        self.assertEqual(result["result"], rev.SATISFIED)

    def test_no_review_yet_is_pending(self):
        result = rev.policy_result(rev.TWO_REVIEWS, [])
        self.assertEqual((result["result"], result["missing_reviews"]),
                         (rev.PENDING, 2))


class _Driven(requests_world._World):
    """The publication world with the production setting on: every review
    fills an obligation and grounds its facts."""

    def setUp(self):
        requests_world._World.setUp(self)
        # A second reviewer, so two reviews can be independent of each
        # other as well as of the change's author.
        self.pool.register("verification", "reviewer", "fake",
                           handle="verification-reviewer-2")

    def _start(self, scripts, answer=_complete_when_done, left=3,
               decisions=None, policy=None):
        self.transport.scripts = scripts
        now = instant(self.clock.now())
        self.plan.add_objective(OBJECTIVE, "Fix the admission rule.",
                                "operator", now)
        if policy:
            review_policy.set_policy(self.plan, OBJECTIVE, policy, now)
        self.delegator = _Delegator(decisions or _IMPLEMENT, answer)
        self.driver = ContinuousDriver(
            self.plan, self.rt.registry, self.rt.sequencer, self.rt.store,
            self.env, self.clock, _Engineer(), self.transport,
            _PassRunner(self.rt.sequencer), self.pool,
            self.dir / "autobot.db", repo_path=self.repo,
            repository_context="review evidence test",
            coordinator_policy=DeterministicCoordinatorPolicy(
                mode="ORCHESTRATOR_ELEVATED"),
            orchestrator_policy=self.delegator, isolate_read_only=True,
            freeze_prompts=True, review_obligations=True)
        if left is not None:
            support.standing_allowance(self.driver, self.repo, uses=left)
        self.transport.prompt_of = self._prompt
        return self.driver.run_until_stable(max_steps=64, end_state=True)

    def _grounded(self, judgment="ACCEPT", quote="two"):
        return _result(_review_text(
            [_observation(SCOPE + "/two.txt", "L1", quote=quote)],
            findings=[], judgment=judgment).encode("utf-8"))

    def _review_execution(self, key):
        return self._execution(self._binding(key)["sequence_id"])


class GroundedReviewDrivenTests(_Driven):
    """D-TF-114, driven: the review's facts decide whether it governs."""

    def test_a_grounded_accept_governs_publication_and_completion(self):
        self._standing()
        self._start({"builder": [_result(self._effect())],
                     "reviewer": [self._grounded()]})
        self.assertEqual(self._main(), self.sha_new, self._snapshot())
        execution = self._review_execution("implement-review")
        self.assertEqual(
            (execution["review_obligation"]["independence_slot"],
             execution["review_obligation"]["subject"],
             execution["review_grounding"]["result"],
             execution["review_grounding"]["revision"]),
            (1, rev.GIT_SUBJECT, rev.VALID, self.sha_new))
        self.assertEqual(self._outcome_record()["fulfillment"], "FULFILLED")

    def test_an_ungrounded_accept_governs_nothing_and_is_reported(self):
        self._standing()
        self._start({"builder": [_result(self._effect())],
                     "reviewer": [self._grounded(quote="three")]})
        fix = self._fix()
        self.assertEqual((self._state(fix), self._main()),
                         ("VERIFIED", self.sha_old), self._snapshot())
        execution = self._review_execution("implement-review")
        self.assertEqual(execution["review"]["judgment"], "ACCEPT")
        self.assertEqual(execution["review_grounding"]["result"],
                         rev.MISMATCH)
        self.assertIsNone(self.publication.permit_for(fix))
        review = self._binding("implement-review")["sequence_id"]
        (finding,) = [dict(r) for r in self.plan.conn.execute(
            "SELECT * FROM findings WHERE sequence_id = ?", (review,))]
        self.assertEqual((finding["finding_class"], finding["role"]),
                         ("verification_gap", "review_evidence_verifier"))
        self.assertIn("did not hold", finding["statement"])
        asked = [o for v in self.delegator.asked_about("O12")
                 for o in v.unit_outcomes if o["outcome"] == "O12"]
        self.assertIn("its evidence did not hold", asked[0]["reason"])
        self.assertEqual(asked[0]["permits"], [units.REQUEST_REVIEW,
                                               units.RETIRE_UNIT])

    def test_a_grounded_reject_governs_a_revision(self):
        self._standing()
        self._start({"builder": [_result(self._effect())],
                     "reviewer": [self._grounded(judgment="REJECT")]})
        self.assertEqual(self._main(), self.sha_old)
        asked = [o for v in self.delegator.asked_about("O15")
                 for o in v.unit_outcomes if o["outcome"] == "O15"]
        self.assertEqual((asked[0]["node_key"], asked[0]["permits"]),
                         ("implement", [units.REVISE_UNIT,
                                        units.REQUEST_REVIEW,
                                        units.RETIRE_UNIT]))


class TwoReviewDrivenTests(_Driven):
    """D-TF-115, D-TF-116, driven: two reviews in the same words are two
    obligations, two contracts, two assignments, two sessions and two
    reviewers, and the policy reads both."""

    DECISIONS = [_IMPLEMENT[0], _review_of("review-1", "implement"),
                 _review_of("review-2", "implement")]

    def test_identical_wording_two_obligations_two_sessions(self):
        self._standing()
        self._start({"builder": [_result(self._effect())],
                     "reviewer": [self._grounded(), self._grounded()]},
                    decisions=self.DECISIONS, policy=rev.TWO_REVIEWS)
        self.assertEqual(self._main(), self.sha_new, self._snapshot())
        first, second = (self._binding("review-1"),
                         self._binding("review-2"))
        records = [self._record(k) for k in ("review-1", "review-2")]
        self.assertEqual(records[0]["objective"], records[1]["objective"])
        self.assertNotEqual(first["record_hash"], second["record_hash"])
        executions = [self._execution(b["sequence_id"])
                      for b in (first, second)]
        self.assertEqual([e["review_obligation"]["independence_slot"]
                          for e in executions], [1, 2])
        self.assertNotEqual(executions[0]["review_obligation"][
            "obligation_id"], executions[1]["review_obligation"][
            "obligation_id"])
        assignments = [dict(r) for r in self.plan.conn.execute(
            "SELECT * FROM project_assignments WHERE sequence_id IN (?, ?)",
            (first["sequence_id"], second["sequence_id"]))]
        self.assertEqual(len({a["call_id"] for a in assignments}), 2)
        self.assertEqual(len({a["specialist_id"] for a in assignments}), 2)
        permit = self.publication.permit_for(self._fix())
        result = permit["derivation"]["checks"]["review"]["policy_result"]
        self.assertEqual((result["policy_id"], result["result"]),
                         (rev.TWO_REVIEWS, rev.SATISFIED))
        self.assertEqual(self._outcome_record()["fulfillment"], "FULFILLED")

    def test_the_delegator_is_told_what_each_review_said(self):
        """Work order 6, launch B: one review counted and the other's
        evidence did not hold, and the Delegator was told that the review
        that counted had stated no judgment. Each review is named by what it
        said, and the policy by what it still needs."""
        self._standing()
        self._start({"builder": [_result(self._effect())],
                     "reviewer": [self._grounded(),
                                  self._grounded(quote="three")]},
                    decisions=self.DECISIONS, policy=rev.TWO_REVIEWS)
        asked = [o for v in self.delegator.asked_about("O12")
                 for o in v.unit_outcomes if o["outcome"] == "O12"]
        self.assertTrue(asked, self._snapshot())
        reason = asked[-1]["reason"]
        self.assertNotIn("stated no judgment", reason)
        self.assertTrue(reason.startswith(
            "its reviews do not yet satisfy its review policy"), reason)
        self.assertIn("said EXAMINED and judged ACCEPT;", reason)
        self.assertIn("judged ACCEPT, and its evidence did not hold", reason)
        self.assertIn("still needs 1 more independent accepting review",
                      reason)

    def test_a_reviewer_whose_review_counted_for_nothing_reviews_again(self):
        """Work order 6, launch B (D-TF-121): one of two reviews had facts
        that did not hold, so the policy needed one more reviewer not yet
        counted. Staffing barred every earlier reviewer of the record, so
        the third review found no one. A reviewer whose review counted for
        nothing is not yet counted: the third review goes to them, and two
        accepting reviews by two reviewers satisfy the policy."""
        self._standing()
        asked = []

        def answer(view):
            for outcome in view.unit_outcomes:
                if outcome["outcome"] == "O12" and not asked and \
                        units.REQUEST_REVIEW in outcome["permits"]:
                    asked.append(outcome["node_key"])
                    return [dict(_review_of("review-3", outcome["node_key"]),
                                 rationale="the policy needs one more")]
            return _complete_when_done(view)

        self._start({"builder": [_result(self._effect())],
                     "reviewer": [self._grounded(),
                                  self._grounded(quote="three"),
                                  self._grounded()]},
                    answer=answer, decisions=self.DECISIONS,
                    policy=rev.TWO_REVIEWS)
        self.assertEqual(asked, ["implement"], self._snapshot())

        def assignment(key):
            binding = self._binding(key) or {}
            row = self.plan.conn.execute(
                "SELECT specialist_id, execution FROM project_assignments"
                " WHERE sequence_id = ? ORDER BY attempt_ordinal DESC LIMIT 1",
                (binding.get("sequence_id"),)).fetchone()
            return (row[0], json.loads(row[1] or "{}")) if row else (None, {})
        keys = ("implement", "review-1", "review-2", "review-3")
        who = {k: assignment(k)[0] for k in keys}
        held = {k: (assignment(k)[1].get("review_grounding") or {}).get(
            "result") for k in keys[1:]}
        # The two first reviews are collected in no fixed order, so which
        # one got the evidence that holds is read, not assumed.
        counted = [k for k in keys[1:3] if held[k] == rev.VALID]
        uncounted = [k for k in keys[1:3] if held[k] == rev.MISMATCH]
        self.assertEqual((len(counted), len(uncounted)), (1, 1), held)
        self.assertEqual(self._main(), self.sha_new,
                         (who, held, self._snapshot()))
        self.assertEqual(who["review-3"], who[uncounted[0]], (who, held))
        self.assertNotEqual(who["review-3"], who[counted[0]], (who, held))
        # The rule itself: the third review is kept apart from the author
        # and from the reviewer who counted, not from the one who did not.
        work = query.work_requirement(
            self.plan, self._binding("review-3")["sequence_id"])
        self.assertEqual(query.review_authors(self.plan, self.driver.ro,
                                              work),
                         sorted([who["implement"], who[counted[0]]]))
        permit = self.publication.permit_for(self._fix())
        result = permit["derivation"]["checks"]["review"]["policy_result"]
        self.assertEqual((result["result"], [s["state"]
                                             for s in result["slots"]]),
                         (rev.SATISFIED, ["ACCEPTED", "ACCEPTED"]))
        self.assertEqual(self._outcome_record()["fulfillment"], "FULFILLED")

    def test_one_accepting_review_is_not_enough(self):
        self._standing()
        self._start({"builder": [_result(self._effect())],
                     "reviewer": [self._grounded()]},
                    decisions=self.DECISIONS, policy=rev.TWO_REVIEWS)
        self.assertEqual(self._main(), self.sha_old)
        self.assertIsNone(self.publication.permit_for(self._fix()))

    def test_the_policy_is_declared_once_with_its_objective(self):
        now = instant(self.clock.now())
        self.plan.add_objective(OBJECTIVE, "x", "operator", now)
        review_policy.set_policy(self.plan, OBJECTIVE, rev.TWO_REVIEWS, now)
        self.assertEqual(review_policy.policy_of(self.plan, OBJECTIVE),
                         rev.TWO_REVIEWS)
        with self.assertRaises(ValueError):
            review_policy.set_policy(self.plan, OBJECTIVE, rev.ONE_REVIEW,
                                     now)
        self.assertEqual(review_policy.policy_of(self.plan, "obj-other"),
                         rev.ONE_REVIEW)


if __name__ == "__main__":
    unittest.main()
