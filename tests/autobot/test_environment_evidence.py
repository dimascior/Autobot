"""D-TF-81: the environment's facts, stated by code and recorded apart from
any diagnosis (work order 2026-12-01, phase 9).

The B26 production run's first launch ran CPython 3.12.11; its contracts
froze that interpreter while the registered closures pinned 3.8.10, and
the resumed driver's verifications halted env_mismatch. The halt kept only
its reason; the Engineer diagnosed a sandboxed provider.
"""

import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from argparse import Namespace
from datetime import datetime, timezone
from pathlib import Path

from autobot import Store, environment_probe
from intelligence import cli, environment, problems
from intelligence.planstore import PlanStore
from intelligence.taskforce import Taskforce

LIVE = environment_probe.interpreter_identity()
LIVE_VERSION = environment.identity_parts(LIVE)["version"]
OTHER = "cpython-3.12.11-windows-x86_64"


def _record(versions):
    return {"acceptance_assertions": {"ids_and_environment_constraints": [
        {"assertion_id": "a1", "environment_constraint": {
            "interpreter": {"implementations": ["cpython"],
                            "versions": versions}}}]}}


class _Clock:
    def now(self):
        return datetime(2026, 12, 1, 9, 0, 0, tzinfo=timezone.utc)


class _Case(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.plan = PlanStore(os.path.join(self.dir, "intelligence.db"))
        self.addCleanup(self.plan.close)
        self.store = Store(os.path.join(self.dir, "store"))
        self.auth_path = os.path.join(self.dir, "autobot.db")
        db = sqlite3.connect(self.auth_path)
        db.executescript(
            "CREATE TABLE objects (object_id TEXT PRIMARY KEY, kind TEXT,"
            " content_address TEXT, minted_utc TEXT);"
            "CREATE TABLE sequences (sequence_id TEXT PRIMARY KEY, state"
            " TEXT, record_hash TEXT);"
            "CREATE TABLE records (record_hash TEXT PRIMARY KEY,"
            " content_address TEXT);"
            "CREATE TABLE attempt_environments (admission_id TEXT PRIMARY"
            " KEY, attempt_id TEXT, content_sha256 TEXT, admitted_utc"
            " TEXT);")
        db.commit()
        db.close()

    def _auth(self, sql, args=()):
        db = sqlite3.connect(self.auth_path)
        db.execute(sql, args)
        db.commit()
        db.close()

    def _ro(self):
        ro = sqlite3.connect(self.auth_path)
        ro.row_factory = sqlite3.Row
        self.addCleanup(ro.close)
        return ro

    def _pin(self, interpreter_id, n=1):
        address = self.store.put(json.dumps({
            "kind": "VerifierRegistration", "verifier_id": "v%d" % n,
            "closure": {"kind": "python",
                        "interpreter_id": interpreter_id}}).encode("utf-8"))
        self._auth("INSERT INTO objects VALUES (?, 'VerifierRegistration',"
                   " ?, ?)", ("ob_%d" % n, address, "t%d" % n))


class FactsTests(_Case):

    def test_a_launch_on_the_pinned_interpreter_is_consistent(self):
        self._pin(LIVE)
        verdict, facts = environment.launch_check(
            LIVE, environment.closure_pins(self._ro(), self.store), [])
        self.assertEqual(verdict, environment.CONSISTENT)
        self.assertEqual(facts["closures_refusing_live"], [])

    def test_a_launch_no_closure_accepts_is_a_closure_mismatch(self):
        self._pin(OTHER)
        verdict, facts = environment.launch_check(
            LIVE, environment.closure_pins(self._ro(), self.store), [])
        self.assertEqual(verdict, environment.CLOSURE_MISMATCH)
        self.assertEqual(facts["closures_refusing_live"], [OTHER])

    def test_contracts_frozen_with_another_interpreter_are_named(self):
        self._pin(LIVE)
        record = self.store.put(json.dumps(_record(["3.12.11"])).encode(
            "utf-8"))
        self._auth("INSERT INTO records VALUES ('rh_1', ?)", (record,))
        self._auth("INSERT INTO sequences VALUES ('sq_1', 'RUNNING',"
                   " 'rh_1')")
        self._auth("INSERT INTO sequences VALUES ('sq_2', 'ACCEPTED',"
                   " 'rh_1')")
        ro = self._ro()
        contracts = environment.unfinished_contracts(
            ro, self.store, ["sq_1", "sq_2"])
        self.assertEqual([c[0] for c in contracts], ["sq_1"])
        verdict, facts = environment.launch_check(
            LIVE, environment.closure_pins(ro, self.store), contracts)
        if LIVE_VERSION == "3.12.11":
            self.assertEqual(verdict, environment.CONSISTENT)
        else:
            self.assertEqual(verdict, environment.CONTRACT_MISMATCH)
            self.assertEqual(
                facts["contracts_requiring_another_interpreter"], ["sq_1"])

    def test_a_halt_on_another_interpreter_names_both_in_words(self):
        verdict, facts = environment.halt_evidence(
            _record(["3.12.11"]),
            {"interpreter": {"implementation": "cpython",
                             "version": "3.8.10"}},
            "cpython-3.8.10-windows-x86_64", "environment mismatch (t-s12"
            " env_mismatch): interpreter version '3.8.10' not in"
            " ['3.12.11']", [{"interpreter_id": "cpython-3.8.10-windows-"
                                                "x86_64"}])
        self.assertEqual(verdict, environment.INTERPRETER_MISMATCH)
        words = environment.halt_words({"verdict": verdict, "facts": facts})
        self.assertIn("requires the interpreter cpython 3.12.11", words)
        self.assertIn("ran cpython 3.8.10", words)

    def test_a_halt_whose_interpreter_is_admitted_is_another_mismatch(self):
        verdict, _facts = environment.halt_evidence(
            _record(["3.8.10"]),
            {"interpreter": {"implementation": "cpython",
                             "version": "3.8.10"}}, LIVE, "tool missing")
        self.assertEqual(verdict, environment.OTHER_MISMATCH)


class RecordTests(_Case):

    def test_the_halt_records_its_evidence_apart_once(self):
        capture = self.store.put(json.dumps({"interpreter": {
            "implementation": "cpython", "version": "3.8.10"}}).encode(
                "utf-8"))
        self._auth("INSERT INTO attempt_environments VALUES ('ad_1',"
                   " 'at_1', ?, 't1')", (capture,))
        self._pin("cpython-3.8.10-windows-x86_64")
        fake = Namespace(ro=self._ro(), store=self.store, plan=self.plan,
                         clock=_Clock())
        att = {"attempt_id": "at_1", "sequence_id": "sq_1"}
        for _ in range(2):
            Taskforce._record_environment_halt(
                fake, att, _record(["3.12.11"]),
                "environment mismatch (t-s12 env_mismatch): version")
        evidence = environment.evidence_of(self.plan, environment.HALT,
                                           "at_1")
        self.assertEqual(evidence["verdict"],
                         environment.INTERPRETER_MISMATCH)
        self.assertEqual(evidence["facts"]["sequence_id"], "sq_1")
        self.assertEqual(evidence["facts"]["captured"]["version"], "3.8.10")
        self.assertEqual(evidence["recorded_utc"],
                         "2026-12-01T09:00:00.000Z")
        rows = self.plan.conn.execute(
            "SELECT COUNT(*) FROM environment_evidence").fetchone()[0]
        self.assertEqual(rows, 1)

    def test_the_problem_says_what_the_evidence_says(self):
        evidence = {"verdict": environment.INTERPRETER_MISMATCH, "facts": {
            "required": [{"assertion": "a1", "implementations": ["cpython"],
                          "versions": ["3.12.11"]}],
            "captured": {"implementation": "cpython", "version": "3.8.10"},
            "live": "cpython-3.8.10-windows-x86_64",
            "closure_pins": ["cpython-3.8.10-windows-x86_64"]}}
        text = problems.cause_words("verification", {
            "halt_reason": "env_mismatch",
            "environment": {"verdict": evidence["verdict"],
                            "words": environment.halt_words(evidence)}})
        self.assertTrue(text.startswith("verification halted:"
                                        " env_mismatch: the contract"
                                        " requires the interpreter"))
        self.assertIn("3.8.10", text)
        # Without evidence the words are as before.
        self.assertEqual(problems.cause_words(
            "verification", {"halt_reason": "env_mismatch"}),
            "verification halted: env_mismatch")

    def test_evidence_is_read_without_a_table_and_inside_a_transaction(self):
        self.assertIsNone(environment.evidence_of(self.plan,
                                                  environment.HALT, "x"))
        environment.record(self.plan, None, environment.HALT, "x",
                           environment.OTHER_MISMATCH, {"refusal": "r"})
        with self.plan.transaction():
            self.assertEqual(environment.evidence_of(
                self.plan, environment.HALT, "x")["verdict"],
                environment.OTHER_MISMATCH)

    def test_the_launch_records_its_check(self):
        self._pin(OTHER)
        rt = Namespace(plan=self.plan, store=self.store, clock=_Clock(),
                       _authority_db_path=Path(self.auth_path))
        verdict, facts = cli._environment_check(rt, ["obj-none"], "ln_1")
        self.assertEqual(verdict, environment.CLOSURE_MISMATCH)
        recorded = environment.evidence_of(self.plan, environment.LAUNCH,
                                           "ln_1")
        self.assertEqual(recorded["verdict"], environment.CLOSURE_MISMATCH)
        self.assertEqual(recorded["facts"]["live"], LIVE)


if __name__ == "__main__":
    unittest.main()
