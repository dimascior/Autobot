"""D-TF-83: how the Taskforce speaks (design 2026-11-30 revision 3, PROP-46
and PROP-47, approved as DEC-56 and DEC-57; work order 2026-12-01, phase 8).

- Capacity by pool, never by name, in the Delegator's view: a pool is one
  worker's sessions, counted once however many kinds it offers, each kind
  inside or outside.
- O17 "waiting for staffing", derived read only from the staffing
  resolver: every session busy asks nobody; no worker, or a spent budget,
  permits RETIRE_UNIT.
- A unit retired while it waited on a spent budget closes the run
  LIMIT_EXHAUSTED.
- A seat's record: a read-only view over what is already recorded.
"""

import json
import sqlite3
import unittest
from argparse import Namespace

from intelligence import closure, outcomes
from intelligence.taskforce import Taskforce
from intelligence.workforce import seat_record, seat_record_lines
from test_taskforce_workforce import RosterTestCase


class CapacityTests(RosterTestCase):

    NEEDED = [("research", "investigator"), ("verification", "reviewer"),
              ("design", "architect")]

    def test_each_pool_is_one_workers_sessions_shown_once(self):
        cap = self.roster.capacity_by_pool(self.NEEDED)
        self.assertEqual([p["pool"] for p in cap["pools"]], [1, 2])
        both = cap["pools"][1]
        self.assertEqual(sorted((k["capability"], k["role"])
                                for k in both["kinds"]),
                         [("research", "investigator"),
                          ("verification", "reviewer")])
        self.assertEqual(cap["none_offered"],
                         [{"capability": "design", "role": "architect"}])
        self.assertFalse(any(k["inside"] for p in cap["pools"]
                             for k in p["kinds"]))
        text = json.dumps(cap)
        for name in ("alpha", "beta", self.alpha, self.beta, "fake", "m1"):
            self.assertNotIn(name, text)

    def test_a_busy_session_and_a_retained_seat_show(self):
        self._retained("alpha")
        self.assertIsNotNone(self._request())
        pool = self.roster.capacity_by_pool(self.NEEDED[:1])["pools"][0]
        self.assertTrue(pool["kinds"][0]["inside"])
        self.assertEqual(pool["free"], pool["total"] - 1)


class SeatRecordTests(RosterTestCase):

    def test_a_seats_record_joins_what_is_already_recorded(self):
        row, demo, _result = self._retained("alpha")
        seat = self._seat(row)
        record = seat_record(self.plan, seat["seat_id"])
        self.assertEqual(record["seat"]["seat_id"], seat["seat_id"])
        self.assertTrue(record["history"])
        self.assertEqual([d["demonstration_id"]
                          for d in record["demonstrations"]], [demo])
        self.assertEqual([a["kind"] for a in record["steward_answers"]],
                         ["RETAIN"])
        lines = seat_record_lines(record)
        self.assertTrue(lines[0].startswith("seat %s:" % seat["seat_id"]))
        self.assertIn("  demonstrations: 1 qualifying, 0 not", lines)
        self.assertIsNone(seat_record(self.plan, "ts_absent"))


class _Ro(object):
    def __init__(self, state="READY", attempts=()):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(
            "CREATE TABLE sequences (sequence_id TEXT PRIMARY KEY, state"
            " TEXT, updated_utc TEXT, current_attempt_id TEXT);"
            "CREATE TABLE attempts (attempt_id TEXT PRIMARY KEY,"
            " sequence_id TEXT, state TEXT);")
        self.conn.execute("INSERT INTO sequences VALUES ('sq_1', ?, 't1',"
                          " NULL)", (state,))
        for n, a in enumerate(attempts):
            self.conn.execute("INSERT INTO attempts VALUES (?, 'sq_1', ?)",
                              ("at_%d" % n, a))

    def execute(self, *args):
        return self.conn.execute(*args)


class _Plan(object):
    def authority_binding_for_node(self, node_id):
        return {"sequence_id": "sq_1"}

    def open_authorization(self, sequence_id):
        return None


class StaffingOutcomeTests(unittest.TestCase):

    NODE = {"node_id": "nd_1", "node_key": "catalog", "title": "t",
            "realization_kind": "TASK_CONTRACT", "status": "READY"}

    def _derive(self, waits, attempts=()):
        return outcomes.unit_outcome(_Plan(), _Ro(attempts=attempts),
                                     self.NODE, waits=waits)

    def test_a_unit_every_busy_session_could_take_waits_and_asks_nobody(self):
        o = self._derive({"sq_1": {"cause": "busy", "retire": False,
                                   "words": "every session that could"
                                            " take it is busy"}})
        self.assertEqual((o["outcome"], o["permits"]), ("O17", []))
        self.assertEqual(outcomes.digest_entries([o]), [])

    def test_a_unit_no_one_can_staff_permits_retirement(self):
        words = outcomes.O17_BUDGET_WORDS % "attempts"
        o = self._derive({"sq_1": {"cause": "budget:attempts",
                                   "retire": True, "words": words}})
        self.assertEqual((o["outcome"], o["permits"], o["reason"]),
                         ("O17", [outcomes.RETIRE_UNIT], words))
        self.assertEqual(len(outcomes.digest_entries([o])), 1)

    def test_no_wait_and_a_unit_already_run_are_not_o17(self):
        self.assertIsNone(self._derive(None))
        self.assertIsNone(self._derive({}))
        o = self._derive({"sq_1": {"cause": "busy", "retire": False,
                                   "words": "x"}}, attempts=("FAILED",))
        self.assertEqual(o["outcome"], "O4")


class _Resolver(object):
    def __init__(self, selection=None, outside=(), cause="no_retained_seat"):
        self.selection, self.outside, self.cause = selection, outside, cause

    def resolve(self, *args, **kwargs):
        return self.selection

    def outside_candidates(self, *args, **kwargs):
        return list(self.outside)

    def explain_unavailable(self, *args, **kwargs):
        return {"cause": self.cause}


class WouldWaitTests(unittest.TestCase):
    """``Taskforce._would_wait`` is ``_staff``'s answer, read only."""

    REQUEST = {"objective_id": "obj-1", "capability": "research",
               "role": "investigator", "subsystem": None,
               "staffing_mode": "taskforce", "staffing_specialist": None,
               "independent_of": [], "orchestration_node_id": "nd_1"}

    def _wait(self, resolver, attempts=5, outside=5):
        headroom = {"attempts": attempts, "outside_specialists": outside}
        fake = Namespace(
            plan=Namespace(budget_headroom=lambda o, d: headroom[d]),
            resolver=resolver,
            _record_payload=lambda h: {"source_domain": {
                "repository_id": "autobot"},
                "finalization_class": "READ_ONLY"})
        return Taskforce._would_wait(fake, {"record_hash": "rh"},
                                     self.REQUEST)

    def test_a_spent_attempts_budget_permits_retirement(self):
        wait = self._wait(_Resolver(), attempts=0)
        self.assertEqual((wait["cause"], wait["retire"]),
                         ("budget:attempts", True))

    def test_every_session_busy_waits_without_a_permit(self):
        wait = self._wait(_Resolver(cause="retained_seat_busy"))
        self.assertEqual((wait["cause"], wait["retire"]), ("busy", False))
        wait = self._wait(_Resolver(outside=[{"eligible": True,
                                              "available": False}]))
        self.assertEqual(wait["cause"], "busy")

    def test_no_worker_and_a_spent_outside_budget_permit_retirement(self):
        wait = self._wait(_Resolver(cause="no_retained_seat"))
        self.assertEqual((wait["cause"], wait["retire"]),
                         ("none_offered", True))
        wait = self._wait(_Resolver(outside=[{"eligible": True,
                                              "available": True}]),
                          outside=0)
        self.assertEqual(wait["cause"], "budget:outside_specialists")

    def test_a_unit_it_would_staff_now_does_not_wait(self):
        self.assertIsNone(self._wait(_Resolver(selection={
            "reason": {"path": "RETAINED_SEAT"}})))
        self.assertIsNone(self._wait(_Resolver(outside=[
            {"eligible": True, "available": True}])))


class ClosingTests(unittest.TestCase):

    RUN = {"orchestration_id": "run_1", "objective_id": "obj-1",
           "created_utc": "2026-12-01T09:00:00Z"}

    def _plan(self, reason):
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.execute("CREATE TABLE proposals (proposal_id TEXT, class TEXT,"
                     " objective_id TEXT, status TEXT, note TEXT, body TEXT,"
                     " created_utc TEXT)")
        conn.execute("INSERT INTO proposals VALUES ('p_1', 'RETIRE_UNIT',"
                     " 'obj-1', 'APPLIED', NULL, ?, '2026-12-01T10:00:00Z')",
                     (json.dumps({"outcome": "O17", "reason": reason}),))
        return Namespace(conn=conn)

    def test_a_unit_retired_on_a_spent_budget_closes_limit_exhausted(self):
        plan = self._plan(outcomes.O17_BUDGET_WORDS % "outside_specialists")
        out = closure.fulfillment_of(plan, self.RUN, [{"node_key": "u1"}],
                                     [], [], [])
        self.assertEqual(out["fulfillment"], closure.LIMIT_EXHAUSTED)
        self.assertIn("outside_specialists",
                      out["basis"]["refused_for_budget"][0]["note"])

    def test_a_unit_retired_while_busy_is_only_retired(self):
        plan = self._plan("every session that could take it is busy")
        out = closure.fulfillment_of(plan, self.RUN, [{"node_key": "u1"}],
                                     [], [], [])
        self.assertEqual(out["fulfillment"],
                         closure.COMPLETED_WITH_RETIRED_UNITS)


if __name__ == "__main__":
    unittest.main()
