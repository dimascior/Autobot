"""Work order 6, section 26: the whole architecture in one scenario.

One sentence per test. The first two run the real Sequencer, Taskforce,
local compare-and-swap and Git, with the production setting
review_obligations on (test_review_evidence's world). The third runs the
roster and stewardship over the roster world (test_seat_support's). Each
checks the durable record of every step.

1. The standing self-repair chain: a fix the standing objective received is
   verified; two reviews in the same words fill two obligations, in two
   sessions, by two reviewers, and both ground their facts; the request is
   covered by the standing allowance inside its delegation; the permit is
   derived; the effect happens by compare-and-swap; deployment puts the fix
   in effect; and the restarted runtime records what the fix's tests show.
2. The boundary: a fix to a surface the delegation leaves out is verified,
   reviewed and requested; the standing allowance does not cover it; your
   authorization of that exact sequence does.
3. A review that rejects a result a seat stands on: the seat's current
   support falls below the threshold, the roster moves it back to RETAINED,
   one StewardshipTrigger asks the planner, and the planner's decision is
   validated, applied and recorded, while the original records stay as
   they were.
"""

import json
import unittest
from unittest import mock

from autobot import review_evidence as rev

from intelligence import deployment, problems
from intelligence.stewardship import DEMONSTRATION_INVALIDATED

import test_review_evidence as evidence
import test_seat_support as seats
from test_publication_wait import _IMPLEMENT
from test_stuck_units import _result, _review_of

MAIN = "refs/heads/main"
SCOPE = evidence.SCOPE


class StandingChainScenarioTests(evidence._Driven):
    """Parts 1 and 2 of the scenario."""

    DECISIONS = [_IMPLEMENT[0], _review_of("review-1", "implement"),
                 _review_of("review-2", "implement")]

    def _deployment_checkout(self):
        """The driver's own code: a checkout of the same repository, at the
        commit the run started from."""
        path = self.dir / "deployed"
        evidence.authority_world._git(self.repo, "worktree", "add", "-q",
                                      "--detach", str(path), self.sha_old)
        return path

    def _context(self, root, revision):
        return problems.ProblemContext(code_root=root, code_revision=revision,
                                       repo_path=self.repo, self_update=True)

    def test_the_standing_chain_from_request_to_corrected_runtime(self):
        self._standing()
        self._start({"builder": [_result(self._effect())],
                     "reviewer": [self._grounded(), self._grounded()]},
                    decisions=self.DECISIONS, policy=rev.TWO_REVIEWS)
        fix = self._fix()
        publication = self.publication

        # The Taskforce's request names the exact work and carries no power.
        (request,) = publication.requests(fix)
        self.assertEqual(
            (request["candidate_commit"], request["expected_old"],
             request["target_ref"], request["changed_paths"]),
            (self.sha_new, self.sha_old, MAIN, [SCOPE + "/two.txt"]))
        self.assertNotIn("permit", json.dumps(request["requested_by"]))

        # Two reviews in the same words: two obligations, two sessions, two
        # reviewers, each grounded at the reviewed commit.
        bindings = [self._binding(k) for k in ("review-1", "review-2")]
        records = [self._record(k) for k in ("review-1", "review-2")]
        self.assertEqual(records[0]["objective"], records[1]["objective"])
        self.assertNotEqual(bindings[0]["record_hash"],
                            bindings[1]["record_hash"])
        executions = [self._execution(b["sequence_id"]) for b in bindings]
        self.assertEqual(
            [(e["review_obligation"]["independence_slot"],
              e["review_grounding"]["result"]) for e in executions],
            [(1, rev.VALID), (2, rev.VALID)])
        assignments = [dict(r) for r in self.plan.conn.execute(
            "SELECT * FROM project_assignments WHERE sequence_id IN (?, ?)",
            tuple(b["sequence_id"] for b in bindings))]
        self.assertEqual(len({a["call_id"] for a in assignments}), 2)
        self.assertEqual(len({a["specialist_id"] for a in assignments}), 2)

        # The permit: derived from the standing allowance, for this request,
        # inside the delegation, after the two-review policy was satisfied.
        permit = publication.permit_for(fix)
        (allowance,) = publication.allowances()
        checks = permit["derivation"]["checks"]
        self.assertEqual(
            (permit["source_kind"], permit["source_id"],
             permit["request_id"], permit["permitted_uses"]),
            ("STANDING_ALLOWANCE", allowance["allowance_id"],
             request["request_id"], 1))
        self.assertTrue(checks["scope"]["holds"])
        policy = checks["review"]["policy_result"]
        self.assertEqual((policy["policy_id"], policy["result"]),
                         (rev.TWO_REVIEWS, rev.SATISFIED))

        # The effect: one intent; the compare-and-swap moved main.
        self.assertEqual(self._intents(fix), ["HAPPENED"])
        self.assertEqual(self._main(), self.sha_new)
        self.assertEqual(self._permit(fix), (1, 1, 0))
        self.assertEqual(self._outcome_record()["fulfillment"], "FULFILLED")

        # Deployment puts the fulfilled fix in effect.
        deployed = self._deployment_checkout()
        self.driver.problem_context = self._context(deployed, self.sha_old)
        with mock.patch.object(deployment, "self_check",
                               return_value=(True, "")), \
                mock.patch.object(deployment, "changed_tests",
                                  return_value=["tests/test_fix.py"]):
            restart = self.driver.self_update()
        self.assertEqual((restart["from"], restart["to"], restart["commits"]),
                         (self.sha_old, self.sha_new, [self.sha_new]))
        self.assertEqual(deployment.revision(deployed), self.sha_new)

        # The restarted runtime is the corrected one: its first act records
        # what the fix's own tests show from the deployed code.
        self.driver.problem_context = self._context(deployed, self.sha_new)
        with mock.patch.object(deployment, "run_tests",
                               return_value=(True, "ok", "1 passed")):
            effect = self.driver.record_self_update_effect()
        self.assertEqual((effect["revision"], effect["from"],
                          effect["passed"]),
                         (self.sha_new, self.sha_old, True))

    def test_a_surface_the_delegation_leaves_out_takes_your_word(self):
        self._standing(scope=self._frozen_scope())
        self._start({"builder": [_result(self._effect())],
                     "reviewer": [self._grounded()]})
        fix = self._fix()
        publication = self.publication

        # Verified, reviewed and requested; the standing allowance does not
        # cover it, and the evaluation says why.
        self.assertEqual(self._state(fix), "VERIFIED", self._snapshot())
        (request,) = publication.requests(fix)
        self.assertIsNone(publication.permit_for(fix))
        self.assertEqual(self._main(), self.sha_old)
        reasons = [r for e in publication.evaluations(request["request_id"])
                   for source in e["reasons"] for r in source["reasons"]]
        self.assertIn("it changes delegation-excluded authority surfaces: "
                      + SCOPE, reasons)

        # Your authorization of that exact sequence covers it.
        authorization = publication.record_operator_authorization(
            [{"sequence_id": fix, "commit": self.sha_new,
              "expected_old": self.sha_old}],
            {"words": "Publish this exact sequence"})
        self._run_on()
        (entry,) = authorization["entries"]
        permit = publication.permit_for(fix)
        self.assertEqual(
            (permit["source_kind"], permit["source_id"],
             permit["request_id"]),
            ("OPERATOR_AUTHORIZATION", entry["entry_id"],
             request["request_id"]))
        self.assertEqual(self._intents(fix), ["HAPPENED"])
        self.assertEqual(self._main(), self.sha_new)
        (allowance,) = publication.allowances()
        self.assertEqual(allowance["remaining_uses"], 3)


class SeatStewardshipScenarioTests(seats._Seated):
    """Part 3 of the scenario."""

    _service = seats.PlannerDecisionTests._service

    def test_a_review_that_rejects_a_seats_result_reaches_the_planner(self):
        seat_key = (self.alpha, "research", "investigator")
        before = self._support()
        self.assertEqual((before["status"], before["count"], before["lost"]),
                         ("ESTABLISHED", 2, []))
        originals = {r["demonstration_id"]: dict(r)
                     for r in self.plan.conn.execute(
                         "SELECT * FROM capability_demonstrations")}

        # A later review rejects one result the seat was established on.
        self._rejected(self.second)
        (change,) = self._reconcile()
        self.assertEqual((change["lost"], change["counted"],
                          change["demoted"]),
                         ([self.second], [self.first], True))
        self.assertEqual(self.roster.seat_for(*seat_key)["status"],
                         "RETAINED")

        # One trigger asks the planner; its decision is validated, applied
        # and recorded.
        service = self._service([{
            "class": "RELEASE_SPECIALIST", "specialist_id": self.alpha,
            "capability": "research", "role": "investigator",
            "reason": "poor_performance",
            "rationale": "a review rejected the work it stood on"}])
        trigger = service.trigger(change["trigger_id"])
        self.assertEqual((trigger["trigger_kind"], trigger["status"]),
                         (DEMONSTRATION_INVALIDATED, "PENDING"))
        reasoning = service.evaluate(change["trigger_id"], seats.T4)
        (result,) = service.apply(reasoning["reasoning_id"], seats.T4)
        self.assertEqual(result["status"], "APPLIED")
        self.assertEqual(service.trigger(change["trigger_id"])["status"],
                         "CONSUMED")
        self.assertEqual(self.roster.seat_for(*seat_key)["status"],
                         "RELEASED")

        # The seat's history says why it was established, what changed and
        # what was decided; the demonstrations' own records are untouched.
        seat_id = self.seat["seat_id"]
        history = [(h["from_status"], h["to_status"], h["cause"])
                   for h in self.plan.conn.execute(
                       "SELECT * FROM seat_history WHERE seat_id = ? ORDER BY"
                       " history_id", (seat_id,))]
        self.assertEqual(history[-2:], [
            ("ESTABLISHED", "RETAINED", "support_below_threshold"),
            ("RETAINED", "RELEASED", "release_decision")])
        self.assertIn("ESTABLISHED", [h[1] for h in history])
        after = {r["demonstration_id"]: dict(r)
                 for r in self.plan.conn.execute(
                     "SELECT * FROM capability_demonstrations")}
        self.assertEqual({k: after[k] for k in originals}, originals)


if __name__ == "__main__":
    unittest.main()
