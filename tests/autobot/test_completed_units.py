"""A completed unit can still be wrong (B21, 2026-11-28: "Yes, build all
four", after pilot 3).

DEC-25 (design addendum §14, PROP-22): a review states its judgment on a
fixed line; coverage needs an accepting judgment; a rejection is a unit
outcome (O15). Pilot 3's review put REJECT on its first line and nothing
read it. DEC-41: a unit whose session had every command refused at the
gate is an engineering problem (O16); pilot 3's execution_layer had both
of its commands refused and its result was accepted. A demonstration of
either counts toward no seat.

One sentence per test. Runs are driven on the fake transport, as in
test_stuck_units.
"""

import json
import unittest

from autobot.models import instant

from intelligence import closure, facts, stewardship
from intelligence.findings import (
    extract_review_judgment,
    legacy_review_judgment,
)
from intelligence.orchestrator_policy import _render_orchestrator_view
from intelligence.prompts import INPUTS_README, REVIEW_CONTRACT

from test_terminal_lease import _StagingTransport
from test_stuck_units import (
    _CATALOG,
    _Case,
    _Delegator,
    _complete_when_done,
    _repair,
    _result,
    _review,
    _review_of,
)


def _decision(verdict, code="GATE_REQUIRED", shell="bash"):
    """One Helios decision file, as the gate writes it."""
    reason = "HELIOS/1 ALLOW"
    if verdict == "DENY":
        reason = "HELIOS/1 DENY %s\n%s" % (code, json.dumps(
            {"code": code, "message": "GATE REQUIRED", "shell": shell}))
    return json.dumps({"verdict": verdict, "tier": 1, "reason": reason,
                       "tool_use_id": "exec-1"},
                      sort_keys=True).encode("utf-8")


def _refused_result():
    """A session that finished with both of its commands refused."""
    result = _result()
    result["witness_files"] = [
        w for w in result["witness_files"] if w[0] != "obj-12"] + [
        ("obj-12", "helios", _decision("DENY")),
        ("obj-12", "helios", _decision("DENY", "GATE_REJECTED"))]
    return result


def _rejecting_review(
        statement="The count conflates occurrences with resolutions.",
        follow_up=""):
    review = _review(judgment="REJECT")
    review["findings"] = [{
        "finding_class": "verification_gap",
        "affected_component": "catalog.md:3",
        "statement": statement,
        "significance": "high", "confidence": "high",
        "relation_to_requirement": "within",
        "suggested_follow_up": follow_up,
        "evidence_refs": ["catalog.md:3"]}]
    return review


def _on(kind, decide):
    """Answer ``decide(outcome)`` for the first outcome of ``kind``, then
    complete the run once everything is done."""
    def answer(view):
        for outcome in view.unit_outcomes:
            if outcome["outcome"] == kind:
                return [decide(outcome)]
        return _complete_when_done(view)
    return answer


class JudgmentLineTests(unittest.TestCase):
    """DEC-25: the judgment is read from its fixed line, strictly."""

    def test_the_review_contract_asks_for_one_judgment_line(self):
        for word in ("ACCEPT", "ACCEPT_WITH_NOTES", "REJECT"):
            self.assertIn("AUTOBOT_REVIEW_JUDGMENT: %s\n" % word,
                          REVIEW_CONTRACT)

    def test_the_judgment_line_is_read_strictly(self):
        self.assertEqual(extract_review_judgment(
            "x\nAUTOBOT_REVIEW_JUDGMENT: **REJECT**\n"), "REJECT")
        self.assertIsNone(extract_review_judgment(
            "AUTOBOT_REVIEW_JUDGMENT: ACCEPT\nAUTOBOT_REVIEW_JUDGMENT: REJECT"))
        self.assertIsNone(extract_review_judgment(
            "AUTOBOT_REVIEW_JUDGMENT: maybe"))
        self.assertIsNone(extract_review_judgment("REJECT"))

    def test_a_review_from_before_the_line_is_read_from_its_first_line(self):
        self.assertEqual(legacy_review_judgment("REJECT\n\nbody"), "REJECT")
        self.assertEqual(legacy_review_judgment(
            "## Overall assessment: REJECT\n"), "REJECT")
        self.assertEqual(legacy_review_judgment("\nACCEPT_WITH_NOTES\n"),
                         "ACCEPT_WITH_NOTES")
        self.assertIsNone(legacy_review_judgment(
            "Good. Node outputs grew from 20 to 23.\nREJECT"))


class RejectedReviewTests(_Case):
    """DEC-25 (I-25, I-26): a rejection is an outcome with choices, and the
    run does not close over it."""

    def test_a_rejected_unit_is_an_outcome_with_its_reviews_findings(self):
        self._drive(_Delegator(_CATALOG, _complete_when_done),
                    {"investigator": [_result()],
                     "reviewer": [_rejecting_review()]}, halt=False)
        catalog = self._outcomes()["catalog"]
        self.assertEqual(catalog["outcome"], "O15", self._snapshot())
        self.assertEqual(set(catalog["permits"]), {
            "REVISE_UNIT", "RETRY_UNIT", "REQUEST_REVIEW", "RETIRE_UNIT"})
        self.assertIn("catalog-review rejected it", catalog["reason"])
        self.assertIn("conflates", catalog["review"]["findings"][0][
            "statement"])
        self.assertEqual(self._run()["status"], "ACTIVE")
        refused = [r for r in self._applied("COMPLETE_RUN")
                   if r.get("status") == "REFUSED"]
        self.assertTrue(any("rejected" in r["reason"] for r in refused),
                        refused)

    def test_an_examined_review_with_no_judgment_covers_nothing(self):
        self._drive(_Delegator(_CATALOG, _complete_when_done),
                    {"investigator": [_result()],
                     "reviewer": [_review(judgment=None)]}, halt=False)
        catalog = self._outcomes()["catalog"]
        self.assertEqual(catalog["outcome"], "O12")
        self.assertIn("stated no judgment", catalog["reason"])

    def test_a_retry_runs_the_unit_and_its_review_again(self):
        self._drive(_Delegator(_CATALOG, _on("O15", lambda o: {
            "class": "RETRY_UNIT", "node_key": o["node_key"],
            "rationale": "the run read a ledger that moved"})),
            {"investigator": [_result(), _result()],
             "reviewer": [_rejecting_review(), _review()]}, halt=False)
        self.assertEqual(self._run()["status"], "COMPLETED", self._snapshot())
        self.assertEqual([b["status"] for b in self._bindings("catalog")],
                         ["SUPERSEDED", "COMPLETED"])
        self.assertEqual(
            [b["status"] for b in self._bindings("catalog-review")],
            ["SUPERSEDED", "COMPLETED"])

    def test_a_second_review_that_accepts_counts_over_the_first(self):
        # A second review with the first one's instruction would be the
        # same contract, and converge on the first review's sequence.
        second = dict(_review_of("catalog-review-2", "catalog"),
                      description="Check each count of catalog against its"
                                  " source at the capture time it states.")
        self._drive(_Delegator(_CATALOG, _on("O15", lambda o: second)),
                    {"investigator": [_result()],
                     "reviewer": [_rejecting_review(), _review()]},
                    halt=False)
        self.assertEqual(self._run()["status"], "COMPLETED", self._snapshot())
        judged = {r["node"]["node_key"]: r["judgment"]
                  for r in closure._judged_reviews(
                      self.plan, list(self._nodes().values()))}
        self.assertEqual(judged, {"catalog-review": "REJECT",
                                  "catalog-review-2": "ACCEPT"})

    def test_the_end_state_names_the_rejected_research(self):
        self._drive(_Delegator(_CATALOG, _complete_when_done),
                    {"investigator": [_result()],
                     "reviewer": [_rejecting_review()]}, halt=False)
        (asked,) = self.driver.end_state()
        self.assertTrue(asked.get("asked"))
        (ended,) = self.driver.end_state()
        self.assertEqual(ended["status"], "APPLIED", ended)
        self.assertEqual(ended["rejected_research"],
                         [{"node_key": "catalog", "review": "catalog-review"}])
        self.assertEqual(self._run()["status"], "COMPLETED")

    def test_a_review_from_before_the_line_is_backfilled_once(self):
        legacy = _result(b"REJECT\n\nIt overclaims.\n\nAUTOBOT_REVIEW:"
                         b" EXAMINED\n")
        self._drive(_Delegator(_CATALOG, _complete_when_done),
                    {"investigator": [_result()], "reviewer": [legacy]},
                    halt=False)
        row = self.plan.conn.execute(
            "SELECT assignment_id, execution FROM project_assignments WHERE"
            " role = 'reviewer'").fetchone()
        execution = json.loads(row["execution"])
        execution["review"] = {"verdict": "EXAMINED"}
        with self.plan.transaction() as cur:
            cur.execute("UPDATE project_assignments SET execution = ? WHERE"
                        " assignment_id = ?", (json.dumps(execution),
                                               row["assignment_id"]))
        self.assertEqual(facts.backfill_review_judgments(
            self.plan, self.driver.ro, self.rt.store), 1)
        review = json.loads(self.plan.conn.execute(
            "SELECT execution FROM project_assignments WHERE assignment_id"
            " = ?", (row["assignment_id"],)).fetchone()[0])["review"]
        self.assertEqual((review["judgment"], review["judgment_rule"]),
                         ("REJECT", "first_line"))
        self.assertEqual(facts.backfill_review_judgments(
            self.plan, self.driver.ro, self.rt.store), 0)

    def test_a_rejected_demonstration_counts_toward_no_seat(self):
        self._drive(_Delegator(_CATALOG, _complete_when_done),
                    {"investigator": [_result()],
                     "reviewer": [_rejecting_review()]}, halt=False)
        roster = self.driver.taskforce.roster
        demo = [d for d in roster.demonstrations(outcome="QUALIFYING")
                if d["role"] == "investigator"][0]
        self.assertIn("rejected it", roster.hold(demo))
        refused = roster.retain(
            demo["specialist_id"], demo["capability"], demo["role"],
            [demo["demonstration_id"]], "verified work",
            instant(self.clock.now()))
        self.assertEqual(refused["status"], "REJECTED")
        self.assertIn("does not count toward a seat", refused["note"])
        view = stewardship.stewardship_view(self.plan, self.driver.ro,
                                            roster)
        candidate = [c for c in view["candidates"]
                     if c["role"] == "investigator"][0]
        self.assertEqual((candidate["qualifying"], candidate["held"]), (0, 1))
        shown = candidate["demonstrations"][0]
        self.assertEqual((shown["judgment"], shown["counts"]),
                         ("REJECT", False))


class CumulativeRevisionTests(_Case):
    """B23 (after pilot 4): each revision of pilot 4's synthesis was told
    only its newest review's corrections and started from nothing, so the
    next review found earlier corrections undone. A revision now sees every
    judged review of its unit, and the unit run again is given its previous
    result and those reviews."""

    def setUp(self):
        _Case.setUp(self)
        self.transport = _StagingTransport()

    def _drive_two_rejections(self):
        revisions = []

        def revise(outcome):
            revisions.append(outcome)
            return {"class": "REVISE_UNIT", "node_key": outcome["node_key"],
                    "description": "Read the catalog (revision %d)."
                                   % len(revisions),
                    "rationale": "its review found gaps"}
        delegator = _Delegator(_CATALOG, _on("O15", revise))
        self._drive(delegator, {
            "investigator": [_result(b"first result\n"),
                             _result(b"second result\n"),
                             _result(b"third result\n")],
            "reviewer": [
                _rejecting_review(follow_up="Separate the two counts."),
                _rejecting_review("The capture times lack their dates."),
                _review()]}, halt=False)
        return delegator, revisions

    def _call_of(self, binding):
        return self.plan.conn.execute(
            "SELECT call_id FROM project_assignments WHERE sequence_id = ?",
            (binding["sequence_id"],)).fetchone()["call_id"]

    def test_a_second_rejection_shows_the_earlier_reviews_findings(self):
        delegator, revisions = self._drive_two_rejections()
        self.assertEqual(self._run()["status"], "COMPLETED", self._snapshot())
        self.assertEqual(len(revisions), 2)
        self.assertEqual(revisions[0]["review"]["history"], [])
        review = revisions[1]["review"]
        self.assertIn("capture times", review["findings"][0]["statement"])
        (earlier,) = review["history"]
        self.assertEqual((earlier["node_key"], earlier["binding_ordinal"],
                          earlier["judgment"]), ("catalog-review", 1, "REJECT"))
        self.assertIn("conflates", earlier["findings"][0]["statement"])
        self.assertEqual(earlier["findings"][0]["follow_up"],
                         "Separate the two counts.")
        text = _render_orchestrator_view(delegator.asked_about("O15")[-1])
        self.assertIn("earlier, catalog-review (binding 1) judged REJECT and"
                      " found: The count conflates", text)
        self.assertIn("→ Separate the two counts.", text)

    def test_the_unit_run_again_builds_on_its_previous_result(self):
        self._drive_two_rejections()
        first, second, third = self._bindings("catalog")
        self.assertNotIn(self._call_of(first), self.transport.staged)
        staged = dict(self.transport.staged[self._call_of(second)])
        self.assertEqual(staged["catalog.previous"], b"first result\n")
        self.assertEqual(sorted(n for n in staged if "review" in n),
                         ["catalog-review.1"])
        staged = dict(self.transport.staged[self._call_of(third)])
        self.assertEqual(staged["catalog.previous"], b"second result\n")
        for name in ("catalog-review.1", "catalog-review.2"):
            self.assertIn(b"AUTOBOT_REVIEW_JUDGMENT: REJECT", staged[name])
        note = staged[INPUTS_README].decode("utf-8")
        self.assertIn("- catalog.previous.md: this unit's previous result",
                      note)
        self.assertIn("which catalog-review judged REJECT", note)
        self.assertIn("correct everything any of them asked for", note)
        execution = json.loads(self.plan.conn.execute(
            "SELECT execution FROM project_assignments WHERE sequence_id = ?",
            (third["sequence_id"],)).fetchone()["execution"])
        self.assertEqual([(i["name"], i["kind"])
                          for i in execution["revision_inputs"]],
                         [("catalog.previous", "previous"),
                          ("catalog-review.1", "review"),
                          ("catalog-review.2", "review")])

    def test_a_review_run_again_is_given_no_earlier_results(self):
        self._drive_two_rejections()
        for binding in self._bindings("catalog-review"):
            staged = dict(self.transport.staged.get(self._call_of(binding),
                                                    []))
            self.assertFalse([n for n in staged if n.endswith(".previous")],
                             staged)

    def test_the_delegator_and_the_engineer_are_told_to_carry_them_all(self):
        from intelligence.orchestrator_policy import ORCHESTRATOR_SYSTEM_PROMPT
        from intelligence.policy import ASSESSMENT_INSTRUCTIONS
        flat = ORCHESTRATOR_SYSTEM_PROMPT.replace("\n", " ")
        self.assertIn("states every correction the unit's reviews have asked"
                      " for, the earlier reviews' included", flat)
        flat = ASSESSMENT_INSTRUCTIONS.replace("\n  ", " ")
        self.assertIn(".autobot/inputs/<unit key>.previous.md", flat)
        self.assertIn("correct everything any of them asked for", flat)

    def test_the_unit_run_again_cites_what_its_reviewer_is_given(self):
        # B25, after pilot 4's sixth review: synthesis 6 cited "Review 4"
        # for a fact, and the review of its result is given no reviews.
        self._drive_two_rejections()
        third = self._bindings("catalog")[2]
        note = dict(self.transport.staged[self._call_of(third)])[
            INPUTS_README].decode("utf-8")
        self.assertIn("Your result's reviewer is given your result. Cite"
                      " every fact from a file or command it names, so that"
                      " reviewer can retrieve it; the previous result and"
                      " the reviews show you what to keep and what to"
                      " correct.", note)
        taskforce = self.driver.taskforce
        inputs = [{"name": "trace", "sequence_id": "sq_t",
                   "attempt_id": "at_t", "bytes": b"trace\n"}]
        earlier = [{"kind": "review", "name": "catalog-review.1",
                    "sequence_id": "sq_r", "attempt_id": "at_r",
                    "judgment": "REJECT", "bytes": b"review\n"}]
        note = taskforce.inputs_note({"execution": None}, inputs, (),
                                     earlier).decode("utf-8")
        self.assertIn("Your result's reviewer is given your result and the"
                      " accepted results above it rests on. Cite every fact"
                      " from one of those, or from a file or command named"
                      " there, so that reviewer can retrieve it", note)
        # Work run for the first time is given its inputs and no such line.
        self.assertNotIn("Your result's reviewer", taskforce.inputs_note(
            {"execution": None}, inputs).decode("utf-8"))

    def test_the_engineer_is_told_to_cite_what_the_reviewer_is_given(self):
        from intelligence.policy import ASSESSMENT_INSTRUCTIONS
        flat = ASSESSMENT_INSTRUCTIONS.replace("\n  ", " ")
        self.assertIn("citing each fact from the accepted results it rests"
                      " on or a file or command they name. Its reviewer is"
                      " given its result and those accepted results", flat)


class GateDecisionTests(unittest.TestCase):
    """DEC-41: the gate's decisions are read from its decision files."""

    def test_a_refusal_names_its_code_and_the_shell_the_gate_saw(self):
        decision = facts.gate_decision(_decision("DENY"))
        self.assertEqual((decision["verdict"], decision["code"],
                          decision["shell"]),
                         ("DENY", "GATE_REQUIRED", "bash"))
        self.assertEqual(facts.gate_decision(_decision("ALLOW"))["verdict"],
                         "ALLOW")
        self.assertIsNone(facts.gate_decision(b"command governance log\n"))

    def test_only_a_session_with_refusals_and_no_admission_is_held(self):
        refused = facts.command_decisions(
            [_decision("DENY"), _decision("DENY", "GATE_REJECTED")])
        self.assertEqual((refused["admitted"], refused["refused"]), (0, 2))
        self.assertTrue(facts.no_command_admitted(refused))
        mixed = facts.command_decisions([_decision("DENY"),
                                         _decision("ALLOW")])
        self.assertFalse(facts.no_command_admitted(mixed))
        self.assertFalse(facts.no_command_admitted(
            facts.command_decisions([b"not a decision"])))


class NoCommandAdmittedTests(_Case):
    """DEC-41: a session that admitted no command is an engineering
    problem, its unit runs again, and its demonstration counts for
    nothing."""

    def test_it_is_an_engineering_problem_and_holds_the_run_open(self):
        self._drive(_Delegator(_CATALOG),
                    {"investigator": [_refused_result()],
                     "reviewer": [_review()]}, halt=False)
        (catalog,) = [u for u in self.driver.stuck_units()
                      if u["node_key"] == "catalog"]
        self.assertEqual(catalog["outcome"], "O16", self._snapshot())
        self.assertEqual(catalog["problem"]["kind"], "governance")
        self.assertIn("2 refused, 0 admitted", catalog["problem"]["cause"])
        self.assertIn("named its shell bash", catalog["problem"]["cause"])
        eligible, reason, _ = closure.can_complete_run(
            self.plan, self.driver.ro, self._run()["orchestration_id"],
            store=self.rt.store)
        self.assertFalse(eligible)
        self.assertIn("admitted no command", reason)

    def test_a_retry_runs_it_again_and_the_run_completes(self):
        self._drive(_Delegator(_CATALOG, _repair("RETRY_UNIT", kind="O16")),
                    {"investigator": [_refused_result(), _result()],
                     "reviewer": [_review(), _review()]}, halt=False)
        self.assertEqual(self._run()["status"], "COMPLETED", self._snapshot())
        self.assertEqual([b["status"] for b in self._bindings("catalog")],
                         ["SUPERSEDED", "COMPLETED"])

    def test_its_demonstration_counts_toward_no_seat(self):
        self._drive(_Delegator(_CATALOG),
                    {"investigator": [_refused_result()],
                     "reviewer": [_review()]}, halt=False)
        roster = self.driver.taskforce.roster
        demo = [d for d in roster.demonstrations(outcome="QUALIFYING")
                if d["role"] == "investigator"][0]
        self.assertIn("every command was refused", roster.hold(demo))


if __name__ == "__main__":
    unittest.main()
