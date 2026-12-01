"""A run halted in verification can still end, and a run that cannot end
stops the launch instead of being tried again without end.

Found by the B26 production run (obj-eng-20261130080220, stopped by hand on
2026-12-01 after 73 minutes of steps that changed nothing):

- Three sequences halted in verification (t-s12, an environment mismatch)
  kept their attempts EVIDENCE_COMPLETE. The plan had replaced them, yet the
  closure rule counted those attempts as in flight, so every completion of
  the run was refused "3 unfinished": the Delegator's and the driver's own.
- The driver's end state then repeated: a refused completion counted as
  progress, the wall bound is checked only while a session is in flight,
  and the runaway guard counts only steps that did something.
- The terminal showed neither: a refused COMPLETE_RUN printed no reason, and
  every quiet step read "waiting for specialists" with none in flight.

One sentence per test. Runs are driven on the fake transport, as in
test_stuck_units; a halt in verification is an INCONCLUSIVE assertion, which
takes the same arc as the mismatch (taskforce.verify_evidence_complete).
"""

import io
import unittest
from unittest import mock

from fake_verifier import bound_receipt_bytes

from intelligence import closure
from intelligence import outcomes as units
from intelligence.trace import StepTracer

from test_engineering_problems import _Diagnoses, _ProblemCase, _never
from test_stuck_units import (
    OBJECTIVE,
    _CATALOG,
    _Delegator,
    _PassRunner,
    _complete_when_done,
    _repair,
    _result,
    _review,
)


class _Inconclusive(_PassRunner):
    """Verification reaches no conclusion for the first ``failing`` attempts
    (every attempt when None): authority halts the sequence (t-s12) and its
    attempt stays EVIDENCE_COMPLETE."""

    def __init__(self, sequencer=None, failing=None):
        _PassRunner.__init__(self, sequencer)
        self.failing = failing
        self.attempts = []

    def run_assertion(self, assertion, registration, context):
        attempt = context["attempt_id"]
        if attempt not in self.attempts:
            self.attempts.append(attempt)
        halts = self.failing is None or \
            self.attempts.index(attempt) < self.failing
        outcome = "INCONCLUSIVE" if halts else "PASS"
        return outcome, bound_receipt_bytes(
            self.sequencer, attempt, assertion["assertion_id"], outcome,
            context["environment"])


class _Bindings:
    """A plan that knows one binding status per sequence."""

    def __init__(self, **status):
        self.status = status

    def authority_binding_for_sequence(self, sequence_id):
        status = self.status.get(sequence_id)
        return {"status": status} if status else None


def _task(state, *attempts):
    """One admitted contract as ``query.task`` gives it."""
    return {"sequence_id": "sq_a", "state": state,
            "attempts": [{"state": a} for a in attempts]}


def _revise_then_complete(view):
    """Revise a unit halted in verification once its problem permits it,
    then complete the run once everything is done."""
    for outcome in view.unit_outcomes:
        if outcome["outcome"] == "O9" and \
                units.REVISE_UNIT in outcome["permits"]:
            return [{"class": units.REVISE_UNIT,
                     "node_key": outcome["node_key"],
                     "description": "Read the catalog once more.",
                     "rationale": "its verification halted outside the"
                                  " organization's control"}]
    return _complete_when_done(view)


def _complete_when_told(view):
    """COMPLETE_RUN as soon as the run is said to be unable to move,
    whatever its units' state."""
    if view.closing:
        return [{"class": "COMPLETE_RUN",
                 "orchestration_id": view.runs[0]["orchestration_id"],
                 "rationale": "nothing more can be done"}]
    return []


class DischargeTests(unittest.TestCase):
    """DEC-20: a contract the plan replaced is discharged once no attempt of
    it is in flight, and a finished attempt of a halted sequence is not."""

    def _discharged(self, binding, state, *attempts):
        return closure.discharged(_Bindings(sq_a=binding),
                                  _task(state, *attempts))

    def test_a_replaced_sequence_halted_in_verification_is_discharged(self):
        self.assertTrue(
            self._discharged("FAILED", "HALTED", "EVIDENCE_COMPLETE"))

    def test_every_finished_attempt_of_a_halted_sequence_is_out_of_flight(
            self):
        for attempt in ("FINISHED", "CANDIDATE_FROZEN", "EVIDENCE_COMPLETE"):
            self.assertTrue(self._discharged(
                "SUPERSEDED", "HALTED_AFTER_VERIFICATION", attempt), attempt)

    def test_a_replaced_sequence_still_verifying_is_not_discharged(self):
        self.assertFalse(
            self._discharged("FAILED", "VERIFYING", "EVIDENCE_COMPLETE"))

    def test_a_session_still_running_holds_a_halted_sequence_open(self):
        for attempt in ("DISPATCHED", "RUNNING"):
            self.assertFalse(
                self._discharged("FAILED", "HALTED", attempt), attempt)

    def test_a_halted_sequence_the_plan_did_not_replace_is_not_discharged(
            self):
        self.assertFalse(
            self._discharged("BOUND", "HALTED", "EVIDENCE_COMPLETE"))
        self.assertFalse(
            self._discharged(None, "HALTED", "EVIDENCE_COMPLETE"))

    def test_the_attempts_in_flight_are_named(self):
        self.assertEqual(closure.attempts_in_flight(
            _task("HALTED", "EVIDENCE_COMPLETE", "RUNNING")),
            [{"state": "RUNNING"}])
        self.assertEqual(closure.attempts_in_flight(
            _task("VERIFYING", "EVIDENCE_COMPLETE", "FAILED")),
            [{"state": "EVIDENCE_COMPLETE"}])


class VerificationHaltTests(_ProblemCase):
    """A unit halted in verification, then retired or revised, lets its run
    complete: the halted sequence stays in the ledger, inert and named."""

    def _halt(self, delegator, scripts, failing=None):
        self._drive(delegator, scripts, halt=False,
                    runner=_Inconclusive(failing=failing),
                    engineer=_Diagnoses("EXTERNAL",
                                        external="the verifier's interpreter"))
        return delegator

    def _attempts(self, sequence_id):
        return [row["state"] for row in self.driver.ro.execute(
            "SELECT state FROM attempts WHERE sequence_id = ?",
            (sequence_id,)).fetchall()]

    def _left(self):
        (completion,) = [c for c in self._applied("COMPLETE_RUN")
                         if c.get("status") == "APPLIED"]
        return {entry["sequence_id"]: entry["state"]
                for entry in completion.get("left_in_ledger") or []}

    def _named_as_left(self, halted):
        """DEC-28: the completion names the halted sequence, and with it
        the review that was bound to the replaced record and never ran."""
        left = self._left()
        self.assertEqual(left.pop(halted["sequence_id"], None), "HALTED")
        self.assertEqual(set(left.values()), {"BLOCKED"}, left)

    def test_a_halt_in_verification_leaves_its_attempt_evidence_complete(
            self):
        self._halt(_Delegator(_CATALOG, _never),
                   {"investigator": [_result()]})
        (binding,) = self._bindings("catalog")
        self.assertEqual(self._state(binding["sequence_id"]), "HALTED")
        self.assertEqual(self._attempts(binding["sequence_id"]),
                         ["EVIDENCE_COMPLETE"])
        self.assertEqual(self._outcomes()["catalog"]["outcome"], "O9")
        self.assertEqual(self.driver.taskforce.in_flight(), [])

    def test_a_retired_unit_halted_in_verification_lets_the_run_complete(
            self):
        self._halt(_Delegator(_CATALOG, _repair(units.RETIRE_UNIT,
                                                kind="O9")),
                   {"investigator": [_result()]})
        (binding,) = self._bindings("catalog")
        self.assertEqual(self._attempts(binding["sequence_id"]),
                         ["EVIDENCE_COMPLETE"])
        self.assertEqual(self._nodes()["catalog"]["status"], "CANCELLED")
        self.assertEqual(self._run()["status"], "COMPLETED", self._snapshot())
        self._named_as_left(binding)

    def test_a_revised_unit_halted_in_verification_lets_the_run_complete(
            self):
        # The production shape: the first sequence halts in verification,
        # its revision is accepted and reviewed, and the run completes.
        self._halt(_Delegator(_CATALOG, _revise_then_complete),
                   {"investigator": [_result(b"first\n"),
                                     _result(b"second\n")],
                    "reviewer": [_review()]}, failing=1)
        first, second = self._bindings("catalog")
        self.assertEqual(first["status"], "FAILED")
        self.assertEqual(self._state(first["sequence_id"]), "HALTED")
        self.assertEqual(self._attempts(first["sequence_id"]),
                         ["EVIDENCE_COMPLETE"])
        self.assertEqual(self._state(second["sequence_id"]), "COMPLETED")
        self.assertEqual(self._run()["status"], "COMPLETED", self._snapshot())
        self.assertEqual(self.plan.objective(OBJECTIVE)["status"],
                         "COMPLETE")
        self._named_as_left(first)
        outcome = closure.run_outcome(self.plan,
                                      self._run()["orchestration_id"])
        self.assertEqual(outcome["fulfillment"], closure.FULFILLED)

    def test_the_end_state_ends_a_run_halted_in_verification(self):
        self._halt(_Delegator(_CATALOG, _never),
                   {"investigator": [_result()]})
        report = self.driver.run_until_stable(max_steps=64, end_state=True)
        self.assertEqual(self._nodes()["catalog"]["status"], "CANCELLED")
        self.assertEqual(self._run()["status"], "COMPLETED", self._snapshot())
        self.assertEqual(report["unended_runs"], [])


class RefusedEndTests(_ProblemCase):
    """DEC-36: every run ends by itself; when the driver's own completion of
    a run is refused, the launch ends and names the run with the reason."""

    REFUSAL = (False, "3 unfinished", OBJECTIVE)

    def _stuck(self, answer=_never):
        delegator = _Delegator(_CATALOG, answer)
        self._drive(delegator, {"investigator": [_result(governed=False)]},
                    engineer=_Diagnoses("EXTERNAL",
                                        external="the catalog's ACL"))
        return delegator

    def _named(self, report):
        (unended,) = report["unended_runs"]
        self.assertEqual(unended["reason"], "3 unfinished")
        self.assertEqual(unended["objective_id"], OBJECTIVE)
        self.assertEqual(unended["orchestration_id"],
                         self._run()["orchestration_id"])
        self.assertEqual(self._run()["status"], "ACTIVE")

    def test_a_refused_end_stops_the_bounded_loop_and_names_the_run(self):
        self._stuck()
        with mock.patch.object(closure, "can_complete_run",
                               return_value=self.REFUSAL) as check:
            report = self.driver.run_until_stable(max_steps=64,
                                                  end_state=True)
        self._named(report)
        self.assertEqual(check.call_count, 1, "the end is tried once")

    def test_a_refused_end_stops_the_production_loop_and_names_the_run(self):
        self._stuck()
        with mock.patch.object(closure, "can_complete_run",
                               return_value=self.REFUSAL) as check:
            report = self.driver.run(
                max_wall_seconds=600, poll_seconds=5, max_active_steps=32,
                sleep=lambda seconds: self.clock.advance(seconds))
        self.assertTrue(report["stable"])
        self.assertFalse(report["timed_out"])
        self._named(report)
        self.assertEqual(check.call_count, 1, "the end is tried once")
        self.assertLess(report["steps"], 16, "it stops; it does not spin")

    def test_a_run_that_ends_is_not_named(self):
        self._stuck()
        report = self.driver.run_until_stable(max_steps=64, end_state=True)
        self.assertEqual(self._run()["status"], "COMPLETED", self._snapshot())
        self.assertEqual(report["unended_runs"], [])

    def test_the_terminal_says_why_and_never_waits_for_nobody(self):
        self._stuck(_complete_when_told)
        out = io.StringIO()
        self.driver._tracer = StepTracer(out=out)
        with mock.patch.object(closure, "can_complete_run",
                               return_value=self.REFUSAL):
            self.driver.run_until_stable(max_steps=64, end_state=True)
        shown = out.getvalue()
        # The Delegator's refused completion, and the driver's own.
        self.assertIn("COMPLETE_RUN refused: 3 unfinished", shown)
        self.assertIn("could not be ended: 3 unfinished", shown)
        self.assertIn("quiet: nothing in flight", shown)
        self.assertNotIn("waiting for specialists", shown)


class TraceTests(unittest.TestCase):
    """A quiet step says what it waits for, and what happens between two
    steps is written at once."""

    def setUp(self):
        self.out = io.StringIO()
        self.tracer = StepTracer(out=self.out)

    def _quiet(self, **kwargs):
        self.tracer.step_begin(1)
        self.tracer.step_end(True, **kwargs)

    def test_a_quiet_step_with_a_session_in_flight_waits_for_specialists(
            self):
        self._quiet()
        self.assertIn("waiting for specialists", self.out.getvalue())

    def test_a_quiet_step_with_nothing_in_flight_says_so(self):
        self._quiet(waiting=False)
        self.assertIn("quiet: nothing in flight", self.out.getvalue())
        self.assertNotIn("waiting for specialists", self.out.getvalue())

    def test_the_line_is_written_again_only_when_what_it_waits_for_changes(
            self):
        for waiting in (True, True, False, False):
            self._quiet(waiting=waiting)
        shown = self.out.getvalue()
        self.assertEqual(shown.count("waiting for specialists"), 1)
        self.assertEqual(shown.count("nothing in flight"), 1)

    def test_a_note_is_written_at_once(self):
        self.tracer.step_begin(7)
        self.tracer.note("run run_a could not be ended: 3 unfinished")
        self.assertIn("could not be ended: 3 unfinished",
                      self.out.getvalue())


if __name__ == "__main__":
    unittest.main()
