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
from intelligence.prompts import REVIEW_CONTRACT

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


def _rejecting_review():
    review = _review(judgment="REJECT")
    review["findings"] = [{
        "finding_class": "verification_gap",
        "affected_component": "catalog.md:3",
        "statement": "The count conflates occurrences with resolutions.",
        "significance": "high", "confidence": "high",
        "relation_to_requirement": "within", "suggested_follow_up": "",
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
