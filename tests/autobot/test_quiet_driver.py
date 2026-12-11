"""Quiet runs converge (work order 2026-12-01, phase 2; requirement D-TF-79).

test_unended_runs (from the reviewing session's fix) pins the correction
itself: a sequence halted in verification is discharged once the plan has
replaced it, and a launch whose end state changes nothing ends and names
the run. These tests pin what the work order also asks:
- a resumed quiet run ends at once and asks nobody again;
- repeated steps over an unchanged state change nothing;
- the closure is asked once per unchanged state;
- a launch that left a run unended says so to --verify's end scan.

One sentence per test, on the fake transport as in test_stuck_units.
"""

import unittest
from unittest import mock

from intelligence import ContinuousDriver, closure
from intelligence.cli import _launch_ending
from intelligence.coordinator import DeterministicCoordinatorPolicy

from test_engineering_problems import _Diagnoses, _ProblemCase, _never
from test_stuck_units import OBJECTIVE, _CATALOG, _Delegator, _PassRunner
from test_stuck_units import _result


class QuietConvergenceTests(_ProblemCase):
    """A run that cannot end, driven again and again. The first launch's
    end state retires what is stuck (DEC-36), which changes the state the
    Delegator was shown, so the next launch tells it once more. From then
    on the state no longer changes, and neither does anything else."""

    REFUSAL = (False, "3 unfinished", OBJECTIVE)

    def _stuck(self):
        self.delegator = _Delegator(_CATALOG, _never)
        self.engineer = _Diagnoses("EXTERNAL", external="the catalog's ACL")
        self._drive(self.delegator,
                    {"investigator": [_result(governed=False)]},
                    engineer=self.engineer)

    def _settle(self):
        """Two launches: the end state's retirement, then the Delegator
        told of the state it left. Returns the second launch's report."""
        self.driver.run_until_stable(max_steps=64, end_state=True)
        return self.driver.run_until_stable(max_steps=64, end_state=True)

    def _resume(self):
        """A new launch over the same stores, as ``--resume`` starts one."""
        self.driver.close()
        runner = _PassRunner()
        runner.sequencer = self.rt.sequencer
        self.driver = ContinuousDriver(
            self.plan, self.rt.registry, self.rt.sequencer, self.rt.store,
            self.env, self.clock, self.engineer, self.transport, runner,
            self.pool, self.dir / "autobot.db", repo_path=self.repo,
            repository_context="quiet driver test",
            coordinator_policy=DeterministicCoordinatorPolicy(
                mode="ORCHESTRATOR_ELEVATED"),
            orchestrator_policy=self.delegator)

    def _counts(self):
        return {table: self.plan.conn.execute(
            "SELECT COUNT(*) FROM %s" % table).fetchone()[0]
            for table in ("orchestration_reasoning", "proposals",
                          "planning_events")}

    def test_a_resumed_quiet_run_ends_at_once_and_asks_nobody_again(self):
        self._stuck()
        with mock.patch.object(closure, "can_complete_run",
                               return_value=self.REFUSAL):
            first = self._settle()
            asked, counts = len(self.delegator.views), self._counts()
            self._resume()
            second = self.driver.run_until_stable(max_steps=64,
                                                  end_state=True)
        self.assertEqual(first["unended_runs"], second["unended_runs"])
        self.assertEqual(len(self.delegator.views), asked)
        self.assertEqual(self._counts(), counts)
        self.assertLess(second["steps"], 8, "it ends; it does not spin")

    def test_repeated_steps_over_an_unchanged_state_change_nothing(self):
        self._stuck()
        with mock.patch.object(closure, "can_complete_run",
                               return_value=self.REFUSAL):
            self._settle()
            counts = self._counts()
            for _ in range(3):
                again = self.driver.run_until_stable(max_steps=64,
                                                     end_state=True)
                self.assertEqual(len(again["unended_runs"]), 1)
        self.assertEqual(self._counts(), counts)
        self.assertEqual(self._run()["status"], "ACTIVE")

    def test_the_closure_is_asked_once_per_unchanged_state(self):
        self._stuck()
        with mock.patch.object(closure, "can_complete_run",
                               return_value=self.REFUSAL) as check:
            self._settle()
            told = len([v for v in self.delegator.views if v.closing])
            tried = check.call_count
            for _ in range(3):
                self.driver.run_until_stable(max_steps=64, end_state=True)
        closing = [v for v in self.delegator.views if v.closing]
        self.assertEqual(len(closing), told,
                         "an unchanged state is not told again")
        self.assertEqual(check.call_count, tried + 3,
                         "each launch tries the end once")

    def test_without_the_refusal_the_quiet_run_completes(self):
        self._stuck()
        report = self.driver.run_until_stable(max_steps=64, end_state=True)
        self.assertEqual(self._run()["status"], "COMPLETED", self._snapshot())
        self.assertEqual(report["unended_runs"], [])


class LaunchEndingTests(unittest.TestCase):
    """--verify's end scan is told how the launch ended."""

    def test_a_launch_that_left_a_run_unended_says_so(self):
        self.assertEqual(_launch_ending(
            {"stable": True, "unended_runs": [{"orchestration_id": "r"}]}),
            "unended")

    def test_the_other_endings_are_as_before(self):
        self.assertEqual(_launch_ending({"stable": True,
                                         "unended_runs": []}), "stable")
        self.assertEqual(_launch_ending({"stable": True}), "stable")
        self.assertEqual(_launch_ending({"stable": False}), "timeout")
        self.assertEqual(_launch_ending({"stable": True,
                                         "restart": {"to": "x"}}),
                         "restart")


if __name__ == "__main__":
    unittest.main()
