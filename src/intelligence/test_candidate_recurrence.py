import os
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

    def _seed_finding(self, finding_id, objective_id):
        with self.plan.transaction() as cur:
            cur.execute(
                "INSERT OR IGNORE INTO findings (finding_id, attempt_id,"
                " sequence_id, role, finding_class, affected_component,"
                " evidence_refs, significance, confidence,"
                " relation_to_requirement, admitted_utc)"
                " VALUES (?, 'at-test', 'sq-test', 'ENGINEER',"
                " 'test_class', 'test_component', '[]', 'low', 'high',"
                " 'within', '2026-01-01T00:00:00Z')",
                (finding_id,))
            ownership.ensure(cur)
            cur.execute(
                "INSERT OR IGNORE INTO finding_ownership (finding_id,"
                " objective_id, sequence_id, orchestration_id, owner_role,"
                " owner, route, basis, assigned_utc)"
                " VALUES (?, ?, 'sq-test', 'run-test', 'ENGINEER',"
                " 'test-proposer', 'test', 'test', '2026-01-01T00:00:00Z')",
                (finding_id, objective_id))

    def _make_candidate(self, finding_id):
        return {
            "parent_objective_id": "obj-parent",
            "finding_ids": [finding_id],
            "evidence_refs": ["test:1"],
            "proposed_text": "test objective",
            "proposed_realization": "DIRECT",
            "design_constraints": [],
            "target": {"component": "test/component",
                       "requirements": ["REQ-1"]},
            "scope_delta": "out of scope of parent",
            "relation": "DISCOVERED_BY",
        }

    def test_first_time_candidate_admitted(self):
        self._seed_finding("f-1", "obj-parent")
        cand = self._make_candidate("f-1")
        candidates.propose(self.plan, cand, "ENGINEER", "test",
                           "2026-01-01T00:01:00Z")
        results = candidates.admit_candidates(self.plan,
                                              "2026-01-01T00:02:00Z")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["status"], "MINTED")
        obj = self.plan.objective(results[0]["objective_id"])
        self.assertIsNotNone(obj)
        self.assertEqual(obj["status"], "ACTIVE")

    def test_recurrence_after_complete_is_visible(self):
        self._seed_finding("f-1", "obj-parent")
        cand1 = self._make_candidate("f-1")
        candidates.propose(self.plan, cand1, "ENGINEER", "test",
                           "2026-01-01T00:01:00Z")
        results1 = candidates.admit_candidates(self.plan,
                                               "2026-01-01T00:02:00Z")
        self.assertEqual(len(results1), 1)
        self.assertEqual(results1[0]["status"], "MINTED")
        first_obj_id = results1[0]["objective_id"]

        key = candidates.dedup_key(cand1)
        expected_id = "obj-cand-" + key[len("ock_"):][:16]
        self.assertEqual(first_obj_id, expected_id,
                         "first objective uses the production-formula ID")

        self.plan.complete_objective(first_obj_id,
                                     "2026-01-01T00:03:00Z")
        obj = self.plan.objective(first_obj_id)
        self.assertEqual(obj["status"], "COMPLETE")

        self._seed_finding("f-2", "obj-parent")
        cand2 = self._make_candidate("f-2")
        self.assertEqual(candidates.dedup_key(cand2), key,
                         "recurrence has the same dedup key")
        candidates.propose(self.plan, cand2, "ENGINEER", "test",
                           "2026-01-01T00:04:00Z")
        results2 = candidates.admit_candidates(self.plan,
                                               "2026-01-01T00:05:00Z")
        self.assertEqual(len(results2), 1)
        self.assertEqual(results2[0]["status"], "MINTED")
        second_obj_id = results2[0]["objective_id"]
        self.assertNotEqual(second_obj_id, first_obj_id,
                            "recurrence gets a distinct objective ID")
        new_obj = self.plan.objective(second_obj_id)
        self.assertIsNotNone(new_obj)
        self.assertEqual(new_obj["status"], "ACTIVE")

    def test_recurrence_during_active_is_linked(self):
        self._seed_finding("f-1", "obj-parent")
        cand1 = self._make_candidate("f-1")
        candidates.propose(self.plan, cand1, "ENGINEER", "test",
                           "2026-01-01T00:01:00Z")
        results1 = candidates.admit_candidates(self.plan,
                                               "2026-01-01T00:02:00Z")
        self.assertEqual(results1[0]["status"], "MINTED")
        first_obj_id = results1[0]["objective_id"]

        self._seed_finding("f-2", "obj-parent")
        cand2 = self._make_candidate("f-2")
        candidates.propose(self.plan, cand2, "ENGINEER", "test",
                           "2026-01-01T00:03:00Z")
        results2 = candidates.admit_candidates(self.plan,
                                               "2026-01-01T00:04:00Z")
        self.assertEqual(len(results2), 1)
        self.assertEqual(results2[0]["status"], "LINKED")
        self.assertEqual(results2[0]["objective_id"], first_obj_id)
