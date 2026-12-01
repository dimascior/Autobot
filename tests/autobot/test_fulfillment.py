"""D-TF-75 (B26, after pilot 4): a completed run's fulfillment, kept apart
from its lifecycle.

Pilot 4's objective read COMPLETE when the driver's end state retired its
rejected synthesis after the contracts budget refused the revision. A
completed run now records, once, whether its work was FULFILLED,
LIMIT_EXHAUSTED, or completed with retired, rejected or unreviewed work;
the objective's status stays its lifecycle.

One sentence per test; runs are driven on the fake transport, as in
test_stuck_units and test_completed_units.
"""

from intelligence import closure

from test_completed_units import _on, _rejecting_review
from test_stuck_units import (
    _CATALOG,
    _Case,
    _Delegator,
    _complete_when_done,
    _result,
    _review,
)


class FulfillmentTests(_Case):

    def _recorded_outcome(self):
        return closure.run_outcome(self.plan, self._run()["orchestration_id"])

    def _revise_on_rejection(self):
        return _Delegator(_CATALOG, _on("O15", lambda o: {
            "class": "REVISE_UNIT", "node_key": o["node_key"],
            "description": "Read the catalog once more.",
            "rationale": "its review found a gap"}))

    def test_an_accepted_run_is_fulfilled(self):
        self._drive(_Delegator(_CATALOG, _complete_when_done),
                    {"investigator": [_result()], "reviewer": [_review()]},
                    halt=False)
        self.assertEqual(self._run()["status"], "COMPLETED", self._snapshot())
        outcome = self._recorded_outcome()
        self.assertEqual((outcome["lifecycle"], outcome["fulfillment"]),
                         ("COMPLETED", closure.FULFILLED))

    def test_a_rejection_with_budget_left_is_revised_then_fulfilled(self):
        self._drive(self._revise_on_rejection(), {
            "investigator": [_result(b"first\n"), _result(b"second\n")],
            "reviewer": [_rejecting_review(), _review()]}, halt=False)
        self.assertEqual(len(self._bindings("catalog")), 2)
        self.assertEqual(self._recorded_outcome()["fulfillment"],
                         closure.FULFILLED)

    def test_a_rejection_at_the_contracts_limit_is_limit_exhausted(self):
        self._drive(self._revise_on_rejection(), {
            "investigator": [_result(b"first\n"), _result(b"second\n")],
            "reviewer": [_rejecting_review(), _review()]}, halt=False,
            budget={"max_contracts": 2})
        self.assertEqual(len(self._bindings("catalog")), 1)
        refused = self.plan.conn.execute(
            "SELECT note FROM proposals WHERE status = 'REJECTED' AND note"
            " LIKE 'budget:%'").fetchall()
        self.assertTrue(refused)
        (asked,) = self.driver.end_state()
        self.assertTrue(asked.get("asked"))
        (ended,) = self.driver.end_state()
        self.assertEqual(ended["status"], "APPLIED", ended)
        self.assertEqual(ended["fulfillment"], closure.LIMIT_EXHAUSTED)
        objective = self.plan.conn.execute(
            "SELECT status FROM objectives").fetchone()["status"]
        outcome = self._recorded_outcome()
        # The lifecycle ended; the work was not done, and the record says so.
        self.assertEqual((objective, outcome["fulfillment"]),
                         ("COMPLETE", closure.LIMIT_EXHAUSTED))
        self.assertIn("catalog", outcome["basis"]["retired"])
        self.assertTrue(outcome["basis"]["refused_for_budget"])

    def test_an_end_state_retirement_without_a_limit_is_named(self):
        self._drive(_Delegator(_CATALOG, _complete_when_done),
                    {"investigator": [_result(governed=False)]}, halt=True)
        (asked,) = self.driver.end_state()
        (ended,) = self.driver.end_state()
        self.assertEqual(ended["status"], "APPLIED", ended)
        self.assertEqual(self._recorded_outcome()["fulfillment"],
                         closure.COMPLETED_WITH_RETIRED_UNITS)

    def test_closure_over_rejected_reviewed_work_is_not_fulfilled(self):
        self._drive(_Delegator(_CATALOG, _complete_when_done),
                    {"investigator": [_result()],
                     "reviewer": [_rejecting_review()]}, halt=False)
        (asked,) = self.driver.end_state()
        (ended,) = self.driver.end_state()
        self.assertEqual(ended["rejected_research"],
                         [{"node_key": "catalog", "review": "catalog-review"}])
        outcome = self._recorded_outcome()
        self.assertEqual(outcome["fulfillment"],
                         closure.COMPLETED_WITH_REJECTED_WORK)
        self.assertEqual(outcome["basis"]["rejected"], ["catalog"])

    def test_the_outcome_is_recorded_once(self):
        self._drive(_Delegator(_CATALOG, _complete_when_done),
                    {"investigator": [_result()], "reviewer": [_review()]},
                    halt=False)
        rows = self.plan.conn.execute(
            "SELECT COUNT(*) FROM meta WHERE key = ?",
            (closure.OUTCOME_KEY + self._run()["orchestration_id"],)
        ).fetchone()[0]
        self.assertEqual(rows, 1)
