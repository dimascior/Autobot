"""The frozen StewardshipTrigger and its proof package (B22, 2026-11-28).

A demonstration and the trigger naming it commit in one transaction; the
trigger freezes its pair's closure; the planner is asked exactly once per
trigger, its answer recorded with the exact input before anything applies
it; RETAIN and RELEASE go through the roster, which alone establishes a seat
(independence/v1: one demonstration per work unit). The proof exporter
reads it all back read-only, the replay on a copy writes nothing, and an
independent oracle agrees and catches every planted fault.

One sentence per test. Runs are driven on the fake transport, as in
test_stuck_units.
"""

import importlib.util
import json
import os
import sqlite3
import tempfile
import unittest
from unittest import mock

from autobot.models import instant

from intelligence import stewardship
from intelligence.proof import replay as proof_replay
from intelligence.proof import stewardship as proof

from test_stewardship import _Steward
from test_stuck_units import (
    _Case,
    _Delegator,
    _complete_when_done,
    _result,
    _review,
    _review_of,
    _unit,
)

_HERE = os.path.dirname(os.path.abspath(__file__))
_SPEC = importlib.util.spec_from_file_location(
    "stewardship_oracle", os.path.join(_HERE, "..", "..", "verification",
                                       "stewardship_oracle.py"))
oracle = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(oracle)

_THREE = [_unit("a", "Read a."), _unit("b", "Read b."),
          _unit("c", "Read c."), _review_of("a-review", "a"),
          _review_of("b-review", "b"), _review_of("c-review", "c")]


def _retain_all(view):
    return [{"class": "RETAIN_SPECIALIST",
             "specialist_id": c["specialist_id"],
             "capability": c["capability"], "role": c["role"],
             "demonstrations": [d["demonstration_id"]
                                for d in c["demonstrations"]
                                if d.get("counts", True)],
             "rationale": "three verified units, and the units keep asking"}
            for c in view["candidates"]]


class _TriggerCase(_Case):

    def _three_units(self, steward=None):
        steward = steward or _Steward(_retain_all)
        self._drive(_Delegator(_THREE, _complete_when_done),
                    {"investigator": [_result(), _result(), _result()],
                     "reviewer": [_review(), _review(), _review()]},
                    halt=False, engineer=steward)
        self.assertEqual(self._run()["status"], "COMPLETED", self._snapshot())
        return steward

    def _triggers(self, status=None):
        sql = "SELECT * FROM stewardship_triggers"
        if status:
            sql += " WHERE status = '%s'" % status
        return [dict(r) for r in self.plan.conn.execute(sql).fetchall()]

    def _seat(self, role):
        return self.plan.conn.execute(
            "SELECT * FROM taskforce_seats WHERE role = ?",
            (role,)).fetchone()

    def _consumed(self, role):
        for row in self._triggers("CONSUMED"):
            if json.loads(row["affected_pairs"])[0][2] == role:
                return row["trigger_id"]
        return None


class MintingTests(_TriggerCase):
    """A demonstration and its trigger are one durable fact."""

    def test_every_demonstration_commits_with_its_trigger(self):
        self._three_units()
        sources = set()
        for row in self._triggers():
            sources.update(json.loads(row["source_event_ids"]))
        for row in self.plan.conn.execute(
                "SELECT demonstration_id FROM capability_demonstrations"):
            self.assertIn("demonstration:" + row[0], sources)

    def test_a_trigger_that_cannot_be_minted_records_no_demonstration(self):
        with mock.patch("intelligence.stewardship.observe_demonstration",
                        side_effect=RuntimeError("planted")):
            try:
                self._drive(_Delegator(_THREE, _complete_when_done),
                            {"investigator": [_result()] * 3,
                             "reviewer": [_review()] * 3},
                            halt=False, engineer=_Steward())
            except RuntimeError:
                pass
            count = self.plan.conn.execute(
                "SELECT COUNT(*) FROM capability_demonstrations").fetchone()
            self.assertEqual(count[0], 0)
        self.driver.run_until_stable(max_steps=64)
        demos = self.plan.conn.execute(
            "SELECT COUNT(*) FROM capability_demonstrations").fetchone()[0]
        self.assertGreater(demos, 0)
        self.assertEqual(len(self._triggers()), demos)

    def test_the_same_change_is_one_trigger(self):
        self._three_units()
        before = len(self._triggers())
        # The last one recorded: its pair's set has not changed since.
        demo = self.plan.conn.execute(
            "SELECT demonstration_id FROM capability_demonstrations ORDER BY"
            " rowid DESC LIMIT 1").fetchone()[0]
        mine = [r["trigger_id"] for r in self._triggers()
                if "demonstration:" + demo in json.loads(
                    r["source_event_ids"])]
        builder = stewardship.StewardshipTriggerBuilder(
            self.plan, self.driver.ro, self.driver.taskforce.roster)
        with self.plan.transaction() as cur:
            again = builder.observe_demonstration(
                cur, demo, "demonstration:" + demo, instant(self.clock.now()))
        self.assertEqual([again], mine)
        self.assertEqual(len(self._triggers()), before)


class StewardshipTests(_TriggerCase):
    """One reasoning per trigger, applied through the roster, which alone
    establishes a seat."""

    def test_retention_is_decided_and_the_roster_establishes_the_seat(self):
        self._three_units()
        self.driver.steward()
        for role in ("investigator", "reviewer"):
            self.assertEqual(self._seat(role)["status"], "ESTABLISHED", role)
        kinds = sorted(r[0] for r in self.plan.conn.execute(
            "SELECT kind FROM retention_decisions"))
        self.assertEqual(kinds, ["ESTABLISH", "ESTABLISH", "RETAIN",
                                 "RETAIN"])
        # One trigger consumed per pair; the older ones superseded (a review
        # that finished after its unit's demonstration refreshes it).
        self.assertEqual(len(self._triggers("CONSUMED")), 2)
        self.assertGreaterEqual(len(self._triggers("SUPERSEDED")), 4)
        self.assertEqual(len(self._triggers("PENDING")), 0)

    def test_each_trigger_is_reasoned_once_across_a_restart(self):
        steward = self._three_units()
        self.driver.steward()
        self.driver.steward()
        self.driver.stewardship_service().run_pending(
            instant(self.clock.now()))
        self.assertEqual(len(steward.views), 2)
        self.assertEqual(self.plan.conn.execute(
            "SELECT COUNT(*) FROM stewardship_reasoning").fetchone()[0], 2)

    def test_an_answer_is_recorded_before_it_is_applied(self):
        steward = self._three_units()
        service = self.driver.stewardship_service()
        now = instant(self.clock.now())
        for trigger in service.pending():
            service.evaluate(trigger["trigger_id"], now)
        rows = self.plan.conn.execute(
            "SELECT input_payload, applied_utc FROM stewardship_reasoning"
            ).fetchall()
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(r[1] is None for r in rows))
        self.assertEqual(json.loads(rows[0][0])["shape"],
                         stewardship.PLANNER_INPUT_SHAPE)
        self.assertEqual(self.plan.conn.execute(
            "SELECT COUNT(*) FROM retention_decisions").fetchone()[0], 0)
        self.driver.steward()
        self.assertEqual(len(steward.views), 2)
        self.assertEqual(self._seat("investigator")["status"], "ESTABLISHED")

    def test_establish_is_never_a_planner_decision(self):
        self._three_units(_Steward(lambda view: [
            {"class": "ESTABLISH", "specialist_id": c["specialist_id"],
             "capability": c["capability"], "role": c["role"],
             "rationale": "establish it"} for c in view["candidates"]]))
        results = self.driver.steward()
        self.assertTrue(results)
        self.assertTrue(all(r["status"] == "REFUSED" for r in results))
        self.assertIn("roster establishes", results[0]["reason"])
        self.assertIsNone(self._seat("investigator"))

    def test_two_demonstrations_of_one_work_unit_count_once(self):
        self._three_units()
        nodes = [r[0] for r in self.plan.conn.execute(
            "SELECT orchestration_node_id FROM project_assignments WHERE"
            " role = 'investigator' ORDER BY assignment_id")]
        with self.plan.transaction() as cur:
            cur.execute("UPDATE project_assignments SET"
                        " orchestration_node_id = ? WHERE"
                        " orchestration_node_id = ?", (nodes[0], nodes[1]))
        self.driver.steward()
        self.assertEqual(self._seat("investigator")["status"], "RETAINED")
        self.assertEqual(self._seat("reviewer")["status"], "ESTABLISHED")


class ProofPackageTests(_TriggerCase):
    """The exporter reconstructs the chain; the oracle agrees; every planted
    fault is caught; the replay writes nothing; the manifest seals it."""

    def _docs(self, trigger_id):
        path = str(self.dir / "intelligence.db").replace("\\", "/")
        plan_ro = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
        plan_ro.row_factory = sqlite3.Row
        try:
            docs = proof.collect(plan_ro, self.driver.ro, self.rt.store,
                                 trigger_id, source={"commit": "test"})
        finally:
            plan_ro.close()
        with tempfile.TemporaryDirectory() as scratch:
            docs["replay_proof.json"] = proof_replay.replay(
                str(self.dir / "intelligence.db"), self.driver.ro,
                self.rt.store, trigger_id, scratch)
        return docs

    def test_the_package_verifies_and_every_fault_is_caught(self):
        self._three_units()
        self.driver.steward()
        docs = self._docs(self._consumed("investigator"))
        self.assertEqual(docs["replay_proof.json"]["result"], "PASS",
                         docs["replay_proof.json"])
        verdict = oracle.verify(docs)
        self.assertEqual(verdict["result"], "PASS", verdict)
        (establishment,) = docs["establishment_evidence.json"][
            "establishments"]
        self.assertEqual(establishment["result"], "PASS", establishment)
        self.assertEqual(len(establishment["independent_demonstrations"]), 3)
        matrix = oracle.run_matrix(docs)
        self.assertEqual(matrix["result"], "PASS", matrix)
        self.assertFalse([r for r in matrix["rows"]
                          if r["result"] == "NOT_APPLICABLE"])
        out = str(self.dir / "package")
        proof.write_package(docs, out, extras={
            "adversarial_matrix.json": matrix}, oracle=verdict)
        self.assertEqual(oracle.verify_manifest(out), [])
        recon = json.loads(open(os.path.join(out, "reconciliation.json"),
                                encoding="utf-8").read())
        self.assertEqual({c["id"]: c["status"] for c in recon["claims"]}[
            "R8"], "PASS")
        with open(os.path.join(out, "planner_decisions.json"), "ab") as f:
            f.write(b" ")
        self.assertEqual(oracle.verify_manifest(out)[0]["code"],
                         "MANIFEST_MISMATCH")

    def test_the_package_rebuilds_byte_for_byte(self):
        self._three_units()
        self.driver.steward()
        trigger_id = self._consumed("reviewer")
        first, second = str(self.dir / "p1"), str(self.dir / "p2")
        proof.write_package(self._docs(trigger_id), first)
        proof.write_package(self._docs(trigger_id), second)
        for name in proof.ARTIFACTS + ("manifest.json",):
            with open(os.path.join(first, name), "rb") as a, \
                    open(os.path.join(second, name), "rb") as b:
                self.assertEqual(a.read(), b.read(), name)

    def test_a_dec22_pass_is_backfilled_and_proved(self):
        self._three_units()
        self.driver._steward_dec22()
        (trigger_id,) = stewardship.backfill_dec22(
            self.plan, self.rt.store, instant(self.clock.now()))
        docs = self._docs(trigger_id)
        verdict = oracle.verify(docs)
        self.assertEqual(verdict["result"], "PASS", verdict)
        self.assertEqual(len(docs["establishment_evidence.json"][
            "establishments"]), 2)
        self.driver.steward()
        self.assertEqual(self.plan.conn.execute(
            "SELECT COUNT(*) FROM retention_decisions WHERE kind ="
            " 'RETAIN'").fetchone()[0], 2)


class MigrationTests(unittest.TestCase):
    """An existing store gains the trigger tables (schema v8); the live
    intelligence.db was at v7 when B22 first ran against it."""

    def test_a_v7_store_gains_the_stewardship_tables_on_open(self):
        from intelligence import PlanStore
        from intelligence.planstore import PLAN_SCHEMA_VERSION
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "intelligence.db")
            PlanStore(path).close()
            conn = sqlite3.connect(path)
            conn.execute("DROP TABLE stewardship_reasoning")
            conn.execute("DROP TABLE stewardship_triggers")
            conn.execute("UPDATE meta SET value = '7' WHERE key ="
                         " 'schema_version'")
            conn.commit()
            conn.close()
            plan = PlanStore(path)
            try:
                tables = {r[0] for r in plan.conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'")}
                version = plan.conn.execute(
                    "SELECT value FROM meta WHERE key = 'schema_version'"
                    ).fetchone()[0]
            finally:
                plan.close()
        self.assertIn("stewardship_triggers", tables)
        self.assertIn("stewardship_reasoning", tables)
        self.assertEqual(int(version), PLAN_SCHEMA_VERSION)
        self.assertEqual(PLAN_SCHEMA_VERSION, 8)


if __name__ == "__main__":
    unittest.main()
