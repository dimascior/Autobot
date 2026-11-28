"""The Engineer's stewardship of the Taskforce for orchestrated work.

Design addendum autobot-stuck-units-and-retention-design-20261127.md §11:
PROP-19, approved as DEC-22 (B15) and built at your word (B20). Pilot 1's
cycle 26 and pilot 3's cycle 28 both decided to retain proven specialists,
and every decision was refused: "objective_id None is not an active
objective []". The stewardship seam decides at the driver's end state and
charges each decision to the objective of the candidate's newest
demonstration.

One sentence per test. Runs are driven on the fake transport, as in
test_stuck_units.
"""

import unittest
from unittest import mock

from autobot import project_state
from autobot.models import instant

from intelligence import stewardship
from intelligence.findings import admit_finding
from intelligence.policy import STEWARDSHIP_INSTRUCTIONS

from test_stuck_units import (
    OBJECTIVE,
    _CATALOG,
    _Case,
    _Delegator,
    _Engineer,
    _complete_when_done,
    _result,
    _review,
)


def _retain_investigator_release_reviewer(view):
    """Retain the research investigator; let the reviewer go, task-only."""
    out = []
    for candidate in view["candidates"]:
        if (candidate["capability"], candidate["role"]) == (
                "research", "investigator"):
            out.append({"class": "RETAIN_SPECIALIST",
                        "specialist_id": candidate["specialist_id"],
                        "capability": candidate["capability"],
                        "role": candidate["role"],
                        "demonstrations": [
                            d["demonstration_id"]
                            for d in candidate["demonstrations"]],
                        "rationale": "its investigations were verified and"
                                     " the units keep asking for them"})
        else:
            out.append({"class": "RELEASE_SPECIALIST",
                        "specialist_id": candidate["specialist_id"],
                        "capability": candidate["capability"],
                        "role": candidate["role"],
                        "reason": "task_only",
                        "rationale": "one review; needed once"})
    return out


class _Steward(_Engineer):
    """Plans nothing, assesses by the standing rule, and decides retention
    with ``decide``; counts how often it is asked."""

    def __init__(self, decide=None):
        _Engineer.__init__(self)
        self.decide = decide or (lambda view: [])
        self.views = []

    def steward(self, view):
        self.views.append(view)
        return self.decide(view)


class _StewardCase(_Case):

    def _completed_run(self, steward, budget=None):
        self._drive(_Delegator(_CATALOG, _complete_when_done),
                    {"investigator": [_result()], "reviewer": [_review()]},
                    halt=False, engineer=steward, budget=budget)
        self.assertEqual(self._run()["status"], "COMPLETED", self._snapshot())
        return steward

    def _seat(self, capability, role):
        return self.plan.conn.execute(
            "SELECT * FROM taskforce_seats WHERE capability = ? AND role = ?",
            (capability, role)).fetchone()


class StewardshipTests(_StewardCase):
    """DEC-22: retention for orchestrated work is decided at the driver's
    end state, once per candidate set, and charged to an objective."""

    def test_the_end_state_seats_a_proven_specialist(self):
        steward = self._completed_run(
            _Steward(_retain_investigator_release_reviewer))
        closing = self.driver.run_until_stable(max_steps=64, end_state=True)
        applied = [r for r in closing["stewardship"]
                   if r.get("status") == "APPLIED"]
        self.assertEqual(len(applied), 2, closing["stewardship"])
        seat = self._seat("research", "investigator")
        self.assertIsNotNone(seat, "retention created the retained seat")
        self.assertEqual(seat["status"], "RETAINED")
        member = self.plan.conn.execute(
            "SELECT * FROM taskforce_memberships WHERE specialist_id = ?",
            (seat["specialist_id"],)).fetchone()
        self.assertIsNotNone(member, "and the Taskforce membership")
        # B22: one frozen trigger per pair, each reasoned once.
        self.assertEqual(len(steward.views), 2)

    def test_each_decision_is_charged_to_its_demonstrations_objective(self):
        self._completed_run(_Steward(_retain_investigator_release_reviewer))
        self.driver.steward()
        rows = self.plan.conn.execute(
            "SELECT objective_id FROM retention_decisions").fetchall()
        self.assertTrue(rows)
        self.assertEqual({r["objective_id"] for r in rows}, {OBJECTIVE})

    def test_decided_candidates_are_no_longer_candidates(self):
        self._completed_run(_Steward(_retain_investigator_release_reviewer))
        self.driver.steward()
        view = stewardship.stewardship_view(
            self.plan, self.driver.ro, self.driver.taskforce.roster)
        self.assertEqual(view["candidates"], [])

    def test_an_unchanged_candidate_set_is_not_asked_again(self):
        steward = self._completed_run(_Steward())
        self.driver.steward()
        self.driver.steward()
        # B22: one reasoning per trigger, one trigger per pair.
        self.assertEqual(len(steward.views), 2)

    def test_a_spent_retention_budget_refuses_the_decision(self):
        self._completed_run(_Steward(_retain_investigator_release_reviewer),
                            budget={"max_retention_decisions": 0})
        results = self.driver.steward()
        self.assertTrue(results)
        self.assertTrue(all(r.get("status") == "REJECTED" for r in results),
                        results)
        self.assertIsNone(self._seat("research", "investigator"))

    def test_the_view_shows_each_demonstrations_unit_and_review(self):
        steward = self._completed_run(_Steward())
        self.driver.steward()
        (view,) = [v for v in steward.views
                   if any(c["role"] == "investigator"
                          for c in v["candidates"])]
        investigator = [c for c in view["candidates"]
                        if c["role"] == "investigator"][0]
        demo = investigator["demonstrations"][0]
        self.assertEqual(demo["unit"], "catalog")
        self.assertEqual(demo["objective_id"], OBJECTIVE)
        self.assertEqual(demo["sequence_state"], "COMPLETED")
        self.assertIn("catalog-review: EXAMINED", demo["reviews"])
        self.assertEqual(investigator["charged_to"], OBJECTIVE)
        self.assertNotIn("handle", str(view))


class HandOverTests(_StewardCase):
    """A routed objective that has closed stays another planner's: its late
    findings never wake the Engineer's planning cycle with nothing to plan
    (pilot 1's cycle 26, pilot 3's cycle 28)."""

    def test_a_closed_routed_objectives_finding_wakes_no_cycle(self):
        self._completed_run(_Steward())
        self.assertEqual(self.plan.objective(OBJECTIVE)["status"], "COMPLETE")
        binding = self._bindings("catalog")[0]
        attempt = self.driver.ro.execute(
            "SELECT attempt_id FROM attempts WHERE sequence_id = ?",
            (binding["sequence_id"],)).fetchone()["attempt_id"]
        now = instant(self.clock.now())
        finding_id = admit_finding(self.plan, {
            "attempt_id": attempt, "sequence_id": binding["sequence_id"],
            "role": "investigator", "finding_class": "verification_gap",
            "affected_component": "catalog", "significance": "high",
            "confidence": "high", "relation_to_requirement": "within",
            "statement": "a late finding of the routed run"}, now)
        report = self.driver.engineer.run_cycle(self.driver.ro,
                                                project_state, now)
        self.assertIsNone(report["cycle_id"], "nothing woke the Engineer")
        consumed = self.plan.conn.execute(
            "SELECT consumed_in_cycle FROM findings WHERE finding_id = ?",
            (finding_id,)).fetchone()["consumed_in_cycle"]
        self.assertEqual(consumed, self.plan.orchestration_sentinel_cycle())


class ValidationTests(unittest.TestCase):
    """What a stewardship answer may say."""

    view = {"candidates": [{
        "specialist_id": "sp_a", "capability": "research",
        "role": "investigator", "charged_to": "obj-a",
        "demonstrations": [{"demonstration_id": "dem:1"},
                           {"demonstration_id": "dem:2"}]}]}

    def _check(self, **raw):
        base = {"class": "RETAIN_SPECIALIST", "specialist_id": "sp_a",
                "capability": "research", "role": "investigator",
                "demonstrations": ["dem:1"], "rationale": "proven"}
        base.update(raw)
        return stewardship.validate_decision(base, self.view)

    def test_a_retention_binds_the_candidates_own_demonstrations(self):
        item, why = self._check()
        self.assertIsNone(why)
        self.assertEqual(item["demonstrations"], ["dem:1"])
        _item, why = self._check(demonstrations=["dem:9"])
        self.assertIn("not this candidate's", why)
        _item, why = self._check(demonstrations=[])
        self.assertIn("binds the qualifying demonstrations", why)

    def test_a_decision_names_a_candidate_and_no_route(self):
        _item, why = self._check(specialist_id="sp_b")
        self.assertIn("no candidate", why)
        _item, why = self._check(handle="luna-investigator")
        self.assertIn("names no handle", why)

    def test_a_release_states_a_registered_reason(self):
        item, why = self._check(**{"class": "RELEASE_SPECIALIST",
                                   "reason": "task_only"})
        self.assertIsNone(why)
        self.assertEqual(item["demonstrations"], ["dem:1", "dem:2"])
        _item, why = self._check(**{"class": "RELEASE_SPECIALIST",
                                    "reason": "bored"})
        self.assertIn("reason must be one of", why)

    def test_a_proposal_is_charged_to_the_candidates_objective(self):
        item, _why = self._check()
        proposal = stewardship.proposal_for(
            item, self.view["candidates"][0], {"entries": 3}, "d" * 64)
        self.assertEqual(proposal["objective_id"], "obj-a")
        self.assertEqual(proposal["origin_kind"], "STEWARDSHIP")

    def test_work_outside_orchestration_is_no_candidate(self):
        roster = mock.Mock()
        roster.demonstration.return_value = {
            "assignment_id": "asg_1", "sequence_id": "sq_1",
            "outcome": "QUALIFYING", "recorded_utc": "2026-11-28T00:00:00Z"}
        roster.assignment.return_value = {"orchestration_node_id": None,
                                          "objective_id": "obj-e"}
        self.assertIsNone(stewardship.demonstration_context(
            None, None, roster, "dem:1"))

    def test_the_prompt_teaches_the_retention_rules(self):
        for word in ("RETAIN_SPECIALIST", "RELEASE_SPECIALIST", "asked_pairs",
                     "charged_to", "established_threshold"):
            self.assertIn(word, STEWARDSHIP_INSTRUCTIONS)


if __name__ == "__main__":
    unittest.main()
