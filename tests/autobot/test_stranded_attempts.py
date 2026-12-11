"""A finished session that froze no candidate is an outcome (O18), and the
retirement or revision of its unit lets its run end.

Found by the production proof of the engineering-design route
(.verification/realization-proof, 2026-12-02): the candidate objective's
source-modifying unit implement-fix finished with no candidate tree. The
Taskforce left its attempt FINISHED (BLOCKED_NO_CANDIDATE_TREE) and no
outcome was derived. The Delegator's RETRY_UNIT, RETIRE_UNIT and
COMPLETE_RUN were each refused ("not stuck", "node ... is EXECUTING"), the
run could not end, and D-TF-79's END_STATE_CONVERGED failed for it.

One sentence per test. The driven runs use test_stuck_units' world. Where
the Taskforce collects the unit's session, its frozen record is read as
SOURCE_MODIFYING (``_SourceModifying``); the session's result names no
tree, so the attempt stays FINISHED, as in production.
"""

import json
import sqlite3
import unittest
from unittest import mock

from intelligence import closure
from intelligence import outcomes as units
from intelligence import taskforce as taskforce_module

from test_stuck_units import (
    OBJECTIVE,
    _CATALOG,
    _Case,
    _Delegator,
    _complete_when_done,
    _repair,
    _result,
    _review,
)


def _never(view):
    return []


# ----------------------------------------------------------------- fakes

class _Store(object):
    def __init__(self, blobs):
        self.blobs = blobs

    def get(self, address):
        return self.blobs[address]


class _Ro(object):
    """One sequence EXECUTING whose current attempt is in
    ``attempt_state``, its frozen record of ``finalization``, and the
    attempt's admitted result."""

    def __init__(self, attempt_state, finalization="SOURCE_MODIFYING",
                 artifact=b"implementation notes\n"):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(
            "CREATE TABLE sequences (sequence_id TEXT PRIMARY KEY, state"
            " TEXT, updated_utc TEXT, current_attempt_id TEXT, record_hash"
            " TEXT);"
            "CREATE TABLE attempts (attempt_id TEXT PRIMARY KEY, sequence_id"
            " TEXT, state TEXT, updated_utc TEXT);"
            "CREATE TABLE records (record_hash TEXT PRIMARY KEY,"
            " content_address TEXT);"
            "CREATE TABLE attempt_artifacts (attempt_id TEXT, content_sha256"
            " TEXT);"
            "CREATE TABLE attempt_witnesses (attempt_id TEXT, witness_kind"
            " TEXT, content_sha256 TEXT);")
        self.conn.execute("INSERT INTO sequences VALUES ('sq_1', 'EXECUTING',"
                          " 't0', 'at_1', 'rh_1')")
        self.conn.execute("INSERT INTO attempts VALUES ('at_1', 'sq_1', ?,"
                          " 't1')", (attempt_state,))
        self.conn.execute("INSERT INTO records VALUES ('rh_1', 'ca_record')")
        blobs = {"ca_record": json.dumps(
            {"finalization_class": finalization}).encode("utf-8")}
        if artifact is not None:
            self.conn.execute("INSERT INTO attempt_artifacts VALUES ('at_1',"
                              " 'ca_artifact')")
            blobs["ca_artifact"] = artifact
        self.store = _Store(blobs)

    def execute(self, *args):
        return self.conn.execute(*args)


class _Plan(object):
    def authority_binding_for_node(self, node_id):
        return {"sequence_id": "sq_1"}

    def open_authorization(self, sequence_id):
        return None


class _Bindings(object):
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


NODE = {"node_id": "nd_1", "node_key": "implement-fix", "title": "fix",
        "realization_kind": "TASK_CONTRACT", "status": "EXECUTING"}

GATE = {"admitted": 7, "refused": 11, "unread": 0,
        "codes": {"GATE_REJECTED": 11}, "shells": ["bash"]}


def _derive(ro):
    return units.unit_outcome(_Plan(), ro, NODE, ro.store)


# ----------------------------------------------------------------- tests

class CandidateEffectTests(unittest.TestCase):
    """The one reading of a source-modifying result's effect, the
    Taskforce's and O18's."""

    EFFECT = {"target_ref": "refs/heads/main", "expected_old": "a" * 40,
              "new_value": "b" * 40}

    def test_a_result_that_is_one_json_object_is_its_effect(self):
        self.assertEqual(units.candidate_effect(json.dumps(self.EFFECT)),
                         self.EFFECT)

    def test_an_effect_stated_inside_prose_is_found(self):
        text = "Done.\n\n%s\n\nThe tests pass." % json.dumps(self.EFFECT)
        self.assertEqual(units.candidate_effect(text)["new_value"], "b" * 40)

    def test_a_result_that_states_no_effect_has_none(self):
        for text in ("", None, "research output\n", "[1, 2]",
                     '{"target_ref": "x", "new_value": }'):
            self.assertEqual(units.candidate_effect(text), {}, text)


class StrandedOutcomeTests(unittest.TestCase):
    """O18: an attempt FINISHED beside a sequence still EXECUTING froze no
    candidate; its unit says why and permits REVISE_UNIT and RETIRE_UNIT."""

    def test_a_finished_attempt_of_an_executing_sequence_is_o18(self):
        o = _derive(_Ro("FINISHED"))
        self.assertEqual((o["outcome"], o["label"], o["sequence_id"],
                          o["since"]),
                         ("O18", "finished without a candidate", "sq_1",
                          "t1"))
        self.assertEqual(o["permits"], [units.REVISE_UNIT, units.RETIRE_UNIT])

    def test_its_reason_says_the_result_names_no_tree(self):
        self.assertEqual(
            _derive(_Ro("FINISHED"))["reason"],
            "its session finished, but no candidate was frozen: its result"
            " names no candidate tree")

    def test_its_reason_names_a_tree_that_did_not_freeze(self):
        effect = json.dumps({"target_ref": "refs/heads/main",
                             "new_value": "0123456789abcdef"})
        reason = _derive(_Ro("FINISHED", artifact=effect.encode("utf-8")))[
            "reason"]
        self.assertIn("its result names the tree 0123456789ab, which was"
                      " not frozen", reason)

    def test_its_reason_says_what_the_gate_decided(self):
        with mock.patch("intelligence.facts.commands_of", return_value=GATE):
            reason = _derive(_Ro("FINISHED"))["reason"]
        self.assertTrue(reason.endswith(
            "; the gate on its commands: 11 refused, 7 admitted"
            " (GATE_REJECTED x11)"), reason)

    def test_an_unreadable_result_and_a_read_only_record_are_named(self):
        self.assertIn("its result could not be read",
                      _derive(_Ro("FINISHED", artifact=None))["reason"])
        self.assertIn("its candidate was never frozen", _derive(
            _Ro("FINISHED", finalization="READ_ONLY"))["reason"])

    def test_a_session_still_launched_or_running_is_not_stuck(self):
        for state in ("DISPATCHED", "RUNNING"):
            self.assertIsNone(_derive(_Ro(state)), state)

    def test_it_permits_revision_and_retirement_but_not_a_retry(self):
        o = _derive(_Ro("FINISHED"))
        self.assertIn("does not permit RETRY_UNIT",
                      units.refusal(units.RETRY_UNIT, NODE, o))
        self.assertIsNone(units.refusal(units.REVISE_UNIT, NODE, o))
        self.assertIsNone(units.refusal(units.RETIRE_UNIT, NODE, o))

    def test_it_asks_the_delegator_once(self):
        first = units.digest_entries([_derive(_Ro("FINISHED"))])
        self.assertEqual(len(first), 1)
        self.assertEqual(first, units.digest_entries([_derive(
            _Ro("FINISHED"))]))

    def test_a_review_behind_it_waits_behind_a_stuck_unit(self):
        self.assertIn("O18", units.STUCK_KINDS)


class StrandedDischargeTests(unittest.TestCase):
    """DEC-20 with O18: a contract the plan replaced is discharged once no
    session of it is launched or running; an attempt FINISHED beside an
    EXECUTING sequence is not in flight."""

    def _discharged(self, binding, state, *attempts):
        return closure.discharged(_Bindings(sq_a=binding),
                                  _task(state, *attempts))

    def test_a_replaced_sequence_with_a_stranded_attempt_is_discharged(self):
        self.assertTrue(self._discharged("FAILED", "EXECUTING", "FINISHED"))
        self.assertEqual(closure.attempts_in_flight(
            _task("EXECUTING", "FINISHED")), [])

    def test_a_session_still_running_holds_its_sequence_open(self):
        for attempt in ("DISPATCHED", "RUNNING"):
            self.assertFalse(
                self._discharged("FAILED", "EXECUTING", attempt), attempt)

    def test_a_stranded_sequence_the_plan_did_not_replace_is_not_discharged(
            self):
        self.assertFalse(self._discharged("BOUND", "EXECUTING", "FINISHED"))

    def test_a_frozen_candidate_is_still_in_flight(self):
        self.assertEqual(closure.attempts_in_flight(
            _task("CANDIDATE_FROZEN", "CANDIDATE_FROZEN")),
            [{"state": "CANDIDATE_FROZEN"}])


class _SourceModifying(object):
    """The Taskforce's record reader, with the first unit (not review)
    record it collects read as SOURCE_MODIFYING."""

    def __init__(self):
        self.original = taskforce_module.Taskforce._record_payload
        self.record = None

    def __call__(self, taskforce, record_hash):
        payload = self.original(taskforce, record_hash)
        if any(edge.get("edge_id") == "review-of"
               for edge in payload.get("predecessors") or []):
            return payload
        if self.record is None:
            self.record = record_hash
        if record_hash != self.record:
            return payload
        return dict(payload, finalization_class="SOURCE_MODIFYING")


def _revise_stranded(view):
    """Revise a unit whose session froze no candidate, then complete the run
    once everything is done."""
    for outcome in view.unit_outcomes:
        if outcome["outcome"] == "O18" and \
                units.REVISE_UNIT in outcome["permits"]:
            return [{"class": units.REVISE_UNIT,
                     "node_key": outcome["node_key"],
                     "description": "Read the catalog once more.",
                     "rationale": "its session froze no candidate"}]
    return _complete_when_done(view)


class StrandedRunTests(_Case):
    """The production shape: the unit's session finishes with no candidate
    tree; O18 lets the Delegator retire or revise it, and the run ends."""

    def setUp(self):
        _Case.setUp(self)
        patcher = mock.patch.object(
            taskforce_module.Taskforce, "_record_payload", autospec=True,
            side_effect=_SourceModifying())
        patcher.start()
        self.addCleanup(patcher.stop)

    def _strand(self, answer, scripts=None):
        return self._drive(_Delegator(_CATALOG, answer),
                           scripts or {"investigator": [_result()],
                                       "reviewer": [_review()]},
                           halt=False)

    def _attempts(self, sequence_id):
        return [row["state"] for row in self.driver.ro.execute(
            "SELECT state FROM attempts WHERE sequence_id = ?",
            (sequence_id,)).fetchall()]

    def _left(self):
        (completion,) = [c for c in self._applied("COMPLETE_RUN")
                         if c.get("status") == "APPLIED"]
        return {entry["sequence_id"]: entry["state"]
                for entry in completion.get("left_in_ledger") or []}

    def test_the_stranded_unit_is_o18_and_its_review_waits_behind_it(self):
        delegator = self._strand(_never)
        (binding,) = self._bindings("catalog")
        self.assertEqual(self._state(binding["sequence_id"]), "EXECUTING")
        self.assertEqual(self._attempts(binding["sequence_id"]),
                         ["FINISHED"])
        found = self._outcomes()
        self.assertEqual(found["catalog"]["outcome"], "O18")
        self.assertEqual(found["catalog-review"]["outcome"], "O11")
        self.assertTrue(delegator.asked_about("O18"))
        self.assertEqual(self.driver.taskforce.in_flight(), [])
        self.assertEqual(self._run()["status"], "ACTIVE")

    def test_a_retired_stranded_unit_lets_the_run_complete(self):
        self._strand(_repair(units.RETIRE_UNIT, kind="O18"))
        (binding,) = self._bindings("catalog")
        self.assertEqual(self._nodes()["catalog"]["status"], "CANCELLED")
        self.assertEqual(self._nodes()["catalog-review"]["status"],
                         "CANCELLED")
        self.assertEqual(self._run()["status"], "COMPLETED", self._snapshot())
        # DEC-28: authority keeps the stranded sequence, inert and named.
        self.assertEqual(self._state(binding["sequence_id"]), "EXECUTING")
        self.assertEqual(self._left().get(binding["sequence_id"]),
                         "EXECUTING")

    def test_a_revised_stranded_unit_runs_again_and_the_run_completes(self):
        self._strand(_revise_stranded,
                     {"investigator": [_result(b"first\n"),
                                       _result(b"second\n")],
                      "reviewer": [_review()]})
        first, second = self._bindings("catalog")
        self.assertEqual(first["status"], "FAILED")
        self.assertEqual(self._state(first["sequence_id"]), "EXECUTING")
        self.assertEqual(self._state(second["sequence_id"]), "COMPLETED")
        self.assertEqual(self._run()["status"], "COMPLETED", self._snapshot())
        self.assertEqual(self.plan.objective(OBJECTIVE)["status"],
                         "COMPLETE")


if __name__ == "__main__":
    unittest.main()
