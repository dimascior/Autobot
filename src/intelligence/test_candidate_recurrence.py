import hashlib
import os
import sqlite3
import tempfile
import unittest

from intelligence.planstore import PlanStore
from intelligence import candidates
from intelligence import ownership


class TestCandidateRecurrence(unittest.TestCase):

    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.plan = PlanStore(self.db_path)
        self.plan.add_objective("obj-parent", "parent objective",
                                "test", "2026-01-01T00:00:00Z")

    def tearDown(self):
        self.plan.close()
        os.unlink(self.db_path)

    def _seed_finding(self, finding_id, objective_id, admitted_utc=None):
        admitted = admitted_utc or "2026-01-01T00:00:00Z"
        with self.plan.transaction() as cur:
            cur.execute(
                "INSERT OR IGNORE INTO findings (finding_id, attempt_id,"
                " sequence_id, role, finding_class, affected_component,"
                " evidence_refs, significance, confidence,"
                " relation_to_requirement, admitted_utc)"
                " VALUES (?, 'at-test', 'sq-test', 'ENGINEER',"
                " 'implementation_defect', 'test/component', '[]',"
                " 'low', 'high', 'within', ?)",
                (finding_id, admitted))
            ownership.ensure(cur)
            cur.execute(
                "INSERT OR IGNORE INTO finding_ownership (finding_id,"
                " objective_id, sequence_id, orchestration_id, owner_role,"
                " owner, route, basis, assigned_utc)"
                " VALUES (?, ?, 'sq-test', 'run-test', 'ENGINEER',"
                " 'test-proposer', 'test', 'test', ?)",
                (finding_id, objective_id, admitted))

    def _make_candidate(self, finding_ids):
        if isinstance(finding_ids, str):
            finding_ids = [finding_ids]
        return {
            "parent_objective_id": "obj-parent",
            "finding_ids": finding_ids,
            "evidence_refs": ["test:1"],
            "proposed_text": "test objective",
            "proposed_realization": "DIRECT",
            "design_constraints": [],
            "target": {"component": "test/component",
                       "requirements": ["REQ-1"]},
            "scope_delta": "out of scope of parent",
            "relation": "DISCOVERED_BY",
        }

    def test_active_objective_linked(self):
        """The same problem while its objective is ACTIVE is LINKED."""
        self._seed_finding("f-1", "obj-parent")
        cand = self._make_candidate("f-1")
        candidates.propose(self.plan, cand, "ENGINEER", "test",
                           "2026-01-01T00:01:00Z")
        r1 = candidates.admit_candidates(self.plan, "2026-01-01T00:02:00Z")
        self.assertEqual(len(r1), 1)
        self.assertEqual(r1[0]["status"], "MINTED")
        first_obj = r1[0]["objective_id"]
        self.assertEqual(self.plan.objective(first_obj)["status"], "ACTIVE")

        self._seed_finding("f-2", "obj-parent")
        cand2 = self._make_candidate("f-2")
        candidates.propose(self.plan, cand2, "ENGINEER", "test",
                           "2026-01-01T00:03:00Z")
        r2 = candidates.admit_candidates(self.plan, "2026-01-01T00:04:00Z")
        self.assertEqual(len(r2), 1)
        self.assertEqual(r2[0]["status"], "LINKED")
        self.assertEqual(r2[0]["objective_id"], first_obj)

    def test_recurrence_after_complete_mints_r2(self):
        """A recurrence after COMPLETE mints the -r2 objective and records
        its recurrence row; every column is checked."""
        self._seed_finding("f-1", "obj-parent",
                           admitted_utc="2026-01-01T00:00:30Z")
        cand = self._make_candidate("f-1")
        candidates.propose(self.plan, cand, "ENGINEER", "test",
                           "2026-01-01T00:01:00Z")
        r1 = candidates.admit_candidates(self.plan, "2026-01-01T00:02:00Z")
        first_obj = r1[0]["objective_id"]
        key = candidates.dedup_key(cand)
        base = "obj-cand-" + key[len("ock_"):][:16]
        self.assertEqual(first_obj, base)

        self.plan.complete_objective(first_obj, "2026-01-01T00:03:00Z")

        self._seed_finding("f-2", "obj-parent",
                           admitted_utc="2026-01-01T00:04:00Z")
        cand2 = self._make_candidate("f-2")
        candidates.propose(self.plan, cand2, "ENGINEER", "test",
                           "2026-01-01T00:05:00Z")
        r2 = candidates.admit_candidates(self.plan, "2026-01-01T00:06:00Z")
        self.assertEqual(len(r2), 1)
        self.assertEqual(r2[0]["status"], "MINTED")
        expected_id = base + "-r2"
        self.assertEqual(r2[0]["objective_id"], expected_id)
        new_obj = self.plan.objective(expected_id)
        self.assertIsNotNone(new_obj)
        self.assertEqual(new_obj["status"], "ACTIVE")

        rows = [dict(r) for r in self.plan.conn.execute(
            "SELECT * FROM objective_recurrences").fetchall()]
        self.assertEqual(len(rows), 1)
        rc = rows[0]
        self.assertEqual(rc["candidate_id"], r2[0]["candidate_id"])
        self.assertEqual(rc["dedup_key"], key)
        self.assertEqual(rc["prior_objective_id"], first_obj)
        self.assertEqual(rc["prior_completed_utc"], "2026-01-01T00:03:00Z")
        self.assertEqual(rc["finding_id"], "f-2")
        self.assertEqual(rc["finding_admitted_utc"], "2026-01-01T00:04:00Z")
        self.assertEqual(rc["objective_id"], expected_id)
        self.assertEqual(rc["created_utc"], "2026-01-01T00:06:00Z")
        expected_rc = "rc_" + hashlib.sha256(
            rc["candidate_id"].encode("utf-8")).hexdigest()[:32]
        self.assertEqual(rc["recurrence_id"], expected_rc)

    def test_second_recurrence_after_r2_complete_mints_r3(self):
        """A second recurrence after the -r2 objective completes mints
        the -r3 objective."""
        self._seed_finding("f-1", "obj-parent",
                           admitted_utc="2026-01-01T00:00:30Z")
        cand = self._make_candidate("f-1")
        candidates.propose(self.plan, cand, "ENGINEER", "test",
                           "2026-01-01T00:01:00Z")
        r1 = candidates.admit_candidates(self.plan, "2026-01-01T00:02:00Z")
        first_obj = r1[0]["objective_id"]
        key = candidates.dedup_key(cand)
        base = "obj-cand-" + key[len("ock_"):][:16]

        self.plan.complete_objective(first_obj, "2026-01-01T00:03:00Z")

        self._seed_finding("f-2", "obj-parent",
                           admitted_utc="2026-01-01T00:04:00Z")
        cand2 = self._make_candidate("f-2")
        candidates.propose(self.plan, cand2, "ENGINEER", "test",
                           "2026-01-01T00:05:00Z")
        r2 = candidates.admit_candidates(self.plan, "2026-01-01T00:06:00Z")
        r2_obj = r2[0]["objective_id"]
        self.assertEqual(r2_obj, base + "-r2")

        self.plan.complete_objective(r2_obj, "2026-01-01T00:07:00Z")

        self._seed_finding("f-3", "obj-parent",
                           admitted_utc="2026-01-01T00:08:00Z")
        cand3 = self._make_candidate("f-3")
        candidates.propose(self.plan, cand3, "ENGINEER", "test",
                           "2026-01-01T00:09:00Z")
        r3 = candidates.admit_candidates(self.plan, "2026-01-01T00:10:00Z")
        self.assertEqual(len(r3), 1)
        self.assertEqual(r3[0]["status"], "MINTED")
        self.assertEqual(r3[0]["objective_id"], base + "-r3")

    def test_findings_before_completion_linked_with_reuse_note(self):
        """Findings admitted before completion are LINKED with the reuse
        note, with no recurrence row and no new objective."""
        self._seed_finding("f-1", "obj-parent",
                           admitted_utc="2026-01-01T00:00:30Z")
        cand = self._make_candidate("f-1")
        candidates.propose(self.plan, cand, "ENGINEER", "test",
                           "2026-01-01T00:01:00Z")
        r1 = candidates.admit_candidates(self.plan, "2026-01-01T00:02:00Z")
        first_obj = r1[0]["objective_id"]
        key = candidates.dedup_key(cand)
        base = "obj-cand-" + key[len("ock_"):][:16]

        self.plan.complete_objective(first_obj, "2026-01-01T00:03:00Z")

        self._seed_finding("f-2", "obj-parent",
                           admitted_utc="2026-01-01T00:02:30Z")
        cand2 = self._make_candidate("f-2")
        candidates.propose(self.plan, cand2, "ENGINEER", "test",
                           "2026-01-01T00:04:00Z")
        r2 = candidates.admit_candidates(self.plan, "2026-01-01T00:05:00Z")
        self.assertEqual(len(r2), 1)
        self.assertEqual(r2[0]["status"], "LINKED")
        self.assertEqual(r2[0]["objective_id"], first_obj)

        row = candidates.candidate_row(self.plan, r2[0]["candidate_id"])
        self.assertIn("the completed objective's result is reused",
                       row["decision_note"])

        try:
            recs = [dict(r) for r in self.plan.conn.execute(
                "SELECT * FROM objective_recurrences").fetchall()]
        except sqlite3.OperationalError:
            recs = []
        self.assertEqual(len(recs), 0)

        self.assertIsNone(self.plan.objective(base + "-r2"))

    def test_idempotent_admit(self):
        """Admitting again changes nothing."""
        self._seed_finding("f-1", "obj-parent")
        cand = self._make_candidate("f-1")
        candidates.propose(self.plan, cand, "ENGINEER", "test",
                           "2026-01-01T00:01:00Z")
        r1 = candidates.admit_candidates(self.plan, "2026-01-01T00:02:00Z")
        self.assertEqual(len(r1), 1)
        self.assertEqual(r1[0]["status"], "MINTED")

        r2 = candidates.admit_candidates(self.plan, "2026-01-01T00:03:00Z")
        self.assertEqual(len(r2), 0)


if __name__ == "__main__":
    unittest.main()
