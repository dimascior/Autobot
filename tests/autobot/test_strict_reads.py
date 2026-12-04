"""A read that fails is not a read of nothing, and a decision that changed
nothing is not applied (work order 5, section 29).

Four modules read their own tables through one helper that took every
database error as "no rows". Only one error says that: the table is not there
yet. Any other (a disk error, a locked schema, a column that does not exist)
said to the admission that a problem had no earlier objective, to the ledger
of owners that a finding had none, to the Coordinator that an objective was
not held. One sentence per test."""

import sqlite3
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import support
from autobot.models import instant
from intelligence import (
    ContinuousDriver, PlanStore, candidates, design, ownership, realization,
    workforce)
from intelligence.coordinator import (
    CoordinatorService, DeterministicCoordinatorPolicy)
from intelligence.orchestrator import OrchestrationApplicator

READERS = (candidates._rows, design._rows, ownership._rows,
           realization._rows)
BROKEN = sqlite3.OperationalError("disk I/O error")


class _Broken:
    """A plan whose database cannot be read."""

    class conn:
        @staticmethod
        def execute(*_args):
            raise BROKEN


class _PlanCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.plan = PlanStore(Path(tmp.name) / "intelligence.db")
        self.addCleanup(self.plan.close)
        self.clock = support.manual_clock()
        self.now = instant(self.clock.now())


class ReadTests(_PlanCase):
    def test_a_table_that_is_not_there_yet_reads_as_nothing(self):
        for read in READERS:
            self.assertEqual(read(self.plan, "SELECT * FROM not_there"), [])

    def test_a_column_that_is_not_there_is_an_error(self):
        for read in READERS:
            with self.assertRaises(sqlite3.OperationalError):
                read(self.plan, "SELECT not_there FROM findings")

    def test_a_database_that_cannot_be_read_is_an_error(self):
        for read in READERS:
            with self.assertRaises(sqlite3.OperationalError):
                read(_Broken, "SELECT * FROM findings")

    def test_an_objective_whose_hold_cannot_be_read_is_not_taken_as_free(
            self):
        with self.assertRaises(sqlite3.OperationalError):
            realization.held_objectives(_Broken)

    def test_the_delegators_findings_are_read_or_it_is_not_asked(self):
        driver = types.SimpleNamespace(plan=_Broken)
        with self.assertRaises(sqlite3.OperationalError):
            ContinuousDriver._findings_of(driver, ["sq_1"])
        driver = types.SimpleNamespace(plan=self.plan)
        self.assertEqual(ContinuousDriver._findings_of(driver, ["sq_1"]), [])


class HoldTests(_PlanCase):
    """Retention rests on work no review rejected (DEC-25); what cannot be
    read is not known to be unrejected."""

    def setUp(self):
        _PlanCase.setUp(self)
        conn = self.plan.conn
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("INSERT INTO specialists VALUES ('sp_1', 'opus', 'claude',"
                     " NULL, '{}', '[]', 'catalog', 'ACTIVE', ?, ?)",
                     (self.now, self.now))
        conn.execute(
            "INSERT INTO capability_demonstrations (demonstration_id,"
            " specialist_id, assignment_id, standing, capability, role,"
            " environment, system_domains, sequence_id, attempt_id,"
            " task_contract_id, record_hash, contract_digest,"
            " verification_refs, evidence_refs, criteria, outcome,"
            " observed_findings, recorded_utc) VALUES ('dem_1', 'sp_1',"
            " 'asg_1', 'OUTSIDE', 'architecture', 'builder', 'e', '[]',"
            " 'sq_1', 'at_1', 'tc', 'sha256:r', 'cd', '[]', '{}', '{}',"
            " 'QUALIFYING', '[]', ?)", (self.now,))
        self.roster = workforce.TaskforceRoster(self.plan, None)

    def _retain(self):
        return self.roster.retain("sp_1", "architecture", "builder",
                                  ["dem_1"], "verified work", self.now)

    def test_a_hold_that_cannot_be_read_earns_no_seat(self):
        self.roster.hold_reader = mock.Mock(side_effect=BROKEN)
        result = self._retain()
        self.assertEqual(result["status"], "REJECTED")
        self.assertIn("does not count toward a seat: what holds it could not"
                      " be read (OperationalError: disk I/O error)",
                      result["note"])
        self.assertEqual(self.plan.conn.execute(
            "SELECT COUNT(*) FROM retention_decisions").fetchone()[0], 0)

    def test_read_again_and_not_held_it_earns_its_seat(self):
        self.roster.hold_reader = mock.Mock(side_effect=[BROKEN, None, None])
        self.assertEqual(self._retain()["status"], "REJECTED")
        self.assertEqual(self._retain()["status"], "APPLIED")


class DecisionTests(_PlanCase):
    def setUp(self):
        _PlanCase.setUp(self)
        self.plan.add_objective("obj-d", "Map it.", "operator", self.now)
        self.run_id = CoordinatorService(
            self.plan, DeterministicCoordinatorPolicy(
                mode="ORCHESTRATOR_ELEVATED"),
            self.clock).admit_objective(
                "obj-d", self.now)["run"]["orchestration_id"]
        self.applicator = OrchestrationApplicator(
            self.plan, orchestration_id=self.run_id)
        self.applicator.apply([{
            "class": "CREATE_NODE", "node_key": "c",
            "work_profile": "RESEARCH", "realization_kind": "TASK_CONTRACT",
            "organizational_role": "investigator"}], self.now)

    def _set(self, node, role="reviewer"):
        (result,) = self.applicator.apply([{
            "class": "SET_NODE_ROLE", "node_id": node,
            "organizational_role": role}], self.now)
        return result

    def _role(self):
        (node,) = self.plan.orchestration_nodes(self.run_id)
        return node["organizational_role"]

    def test_a_decision_that_set_its_unit_is_applied(self):
        self.assertEqual(self._set("c")["status"], "APPLIED")
        self.assertEqual(self._role(), "reviewer")

    def test_a_decision_about_no_unit_is_refused(self):
        result = self._set("nobody")
        self.assertEqual((result["status"], result["reason"]),
                         ("REFUSED", "there is no unit nobody"))

    def test_a_write_that_failed_is_refused_with_its_reason(self):
        with mock.patch.object(self.plan, "update_node_dimension",
                               side_effect=BROKEN):
            result = self._set("c")
        self.assertEqual((result["status"], result["reason"]),
                         ("REFUSED", "it could not be set (disk I/O error)"))
        self.assertEqual(self._role(), "investigator")


if __name__ == "__main__":
    unittest.main()
