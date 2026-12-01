"""measure.py reads a scan's facts and the gate's own decision files, and
splits each session's time into parts that add up to it (work order
2026-12-01, the second, phase 13).

    PYTHONPATH=src python -m pytest verification/scan/test_measure.py
"""

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name):
    spec = importlib.util.spec_from_file_location(
        "scan_" + name, os.path.join(HERE, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


measure = _load("measure")
T0 = datetime(2026, 12, 1, 14, 0, tzinfo=timezone.utc)


def at(minutes):
    return T0 + timedelta(minutes=minutes)


def _decision(folder, name, when, verdict, encoding="utf-8"):
    with open(os.path.join(folder, name + ".decision.json"), "w",
              encoding=encoding) as fh:
        json.dump({"timestamp_utc": when, "verdict": verdict,
                   "tool_use_id": name}, fh)


class StampTests(unittest.TestCase):

    def test_instants_with_offsets_and_seven_digit_fractions(self):
        self.assertEqual(measure.stamp("2026-12-01T14:00:00Z"), T0)
        self.assertEqual(measure.stamp("2026-12-01T14:00:00.1234567+00:00"),
                         T0 + timedelta(microseconds=123456))
        self.assertEqual(measure.stamp("2026-12-01T14:00:00.5Z"),
                         T0 + timedelta(microseconds=500000))
        self.assertIsNone(measure.stamp("not a time"))
        self.assertIsNone(measure.stamp(None))


class TimeSplitTests(unittest.TestCase):

    def test_the_parts_add_up_to_the_session(self):
        decisions = [(at(2), "DENY", "a"), (at(3), "DENY", "b"),
                     (at(4), "ALLOW", "c"), (at(10), "DENY", "d"),
                     (at(11), "ALLOW", "e"), (at(20), "ALLOW", "f"),
                     (at(30), "ALLOW", "g")]
        split = measure.time_split(at(0), decisions, at(40),
                                   made_at=[at(25)])
        # Before the first command; refused before the first admitted
        # one; one refusal after it; the gap in which it made a terminal;
        # the rest, the tail after the last decision included.
        self.assertEqual(split, {"provider_runtime": 2.0,
                                 "gate_learning": 2.0, "refusal": 1.0,
                                 "terminal_replacement": 10.0,
                                 "useful_execution": 25.0})
        self.assertEqual(sum(split.values()), 40.0)

    def test_a_session_with_no_command_is_all_provider_time(self):
        split = measure.time_split(at(0), [], at(0.75))
        self.assertEqual(split["provider_runtime"], 0.75)
        self.assertEqual(sum(split.values()), 0.75)

    def test_a_session_never_admitted_learns_the_gate_to_its_end(self):
        split = measure.time_split(
            at(0), [(at(1), "DENY", "a"), (at(2), "DENY", "b")], at(5))
        self.assertEqual((split["provider_runtime"], split["gate_learning"],
                          split["useful_execution"]), (1.0, 4.0, 0.0))

    def test_no_instant_no_split(self):
        self.assertIsNone(measure.time_split(None, [], at(1)))
        self.assertIsNone(measure.time_split(at(0), [], None))


class UnitTimeTests(unittest.TestCase):

    @staticmethod
    def seq(digest, frozen, predecessors=(), accepted=None):
        return {"record_hash": digest,
                "record": {"frozen_utc": frozen,
                           "predecessors": list(predecessors)},
                "acceptance": [1, "sha256:x", "t-s14", accepted]
                if accepted else None}

    def test_ready_when_frozen_and_every_input_is_accepted(self):
        a = self.seq("sha256:a", "2026-12-01T14:05:00Z",
                     accepted="2026-12-01T15:00:00Z")
        b = self.seq("sha256:b", "2026-12-01T14:05:00Z",
                     accepted="2026-12-01T15:30:00Z")
        c = self.seq("sha256:c", "2026-12-01T14:05:00Z",
                     ["sha256:a", "sha256:b"])
        index = {s["record_hash"]: s for s in (a, b, c)}
        self.assertEqual(measure.ready_utc(a, index), at(5))
        self.assertEqual(measure.ready_utc(c, index), at(90))
        b["acceptance"] = None
        self.assertIsNone(measure.ready_utc(c, index))

    def test_the_time_around_a_units_sessions(self):
        a = self.seq("sha256:a", "2026-12-01T14:05:00Z",
                     accepted="2026-12-01T15:00:00Z")
        measured = [
            {"created_utc": "2026-12-01T14:06:00Z", "duration_minutes": 10.0,
             "split": {"provider_runtime": 1.0, "useful_execution": 9.0}},
            {"created_utc": "2026-12-01T14:20:00Z", "duration_minutes": 30.0,
             "split": {"provider_runtime": 2.0, "useful_execution": 28.0}}]
        got = measure.unit_split(a, {"sha256:a": a}, measured)
        self.assertEqual(got["staffing_wait"], 1.0)
        self.assertEqual(got["between_sessions"], 4.0)
        self.assertEqual(got["verification_collection"], 10.0)
        self.assertEqual(got["session_split"]["useful_execution"], 37.0)
        self.assertEqual(got["accepted_utc"], "2026-12-01T15:00:00Z")


class GateDecisionTests(unittest.TestCase):

    def test_the_gates_decisions_in_time_order_up_to_the_scan(self):
        with tempfile.TemporaryDirectory() as root:
            folder = os.path.join(root, "evidence", "integrity", "sessions",
                                  "s1", "commands")
            os.makedirs(folder)
            _decision(folder, "b", "2026-12-01T14:02:00.1234567Z", "DENY",
                      encoding="utf-8-sig")
            _decision(folder, "a", "2026-12-01T14:01:00Z", "ALLOW")
            _decision(folder, "c", "2026-12-01T15:00:00Z", "ALLOW")
            with open(os.path.join(folder, "a.request.json"), "w") as fh:
                fh.write("{}")
            got = measure.gate_decisions(root, "s1",
                                         as_of="2026-12-01T14:30:00Z")
            self.assertEqual([(g[1], g[2]) for g in got],
                             [("ALLOW", "a"), ("DENY", "b")])
            self.assertIsNone(measure.gate_decisions(root, "s2"))


class MeasureTests(unittest.TestCase):

    def test_an_objective_measured_from_its_scan(self):
        with tempfile.TemporaryDirectory() as root:
            scan = os.path.join(root, "scan")
            facts = os.path.join(scan, "facts")
            os.makedirs(facts)
            store = os.path.join(root, "store")
            gate = os.path.join(root, "gate")
            data = "\n".join(json.dumps({"timestamp": t, "type": "x"}) for t in (
                "2026-12-01T14:06:00Z", "2026-12-01T14:46:00Z")).encode(
                    "utf-8")
            digest = hashlib.sha256(data).hexdigest()
            os.makedirs(os.path.join(store, "objects", digest[:2]))
            with open(os.path.join(store, "objects", digest[:2], digest),
                      "wb") as fh:
                fh.write(data)
            folder = os.path.join(gate, "evidence", "integrity", "sessions",
                                  "n1", "commands")
            os.makedirs(folder)
            for name, minute, verdict in (("a", 8, "DENY"),
                                          ("b", 9, "ALLOW"),
                                          ("c", 20, "ALLOW")):
                _decision(folder, name, "2026-12-01T14:%02d:00Z" % minute,
                          verdict)

            def write(name, doc):
                with open(os.path.join(facts, name), "w",
                          encoding="utf-8") as fh:
                    json.dump(doc, fh)

            write("scan.json", {"gate_root": gate, "store_root": store,
                                "file_sources_as_of": "2026-12-01T16:00:00Z"})
            write("objectives.json", {"objectives": [{
                "objective_id": "obj-1", "sequences": [["sq_1"]],
                "created_utc": "2026-12-01T14:00:00Z",
                "completed_utc": "2026-12-01T15:00:00Z"}]})
            write("sequences.json", {"sequences": [{
                "sequence_id": "sq_1", "record_hash": "sha256:r1",
                "unit": ["node", "u1"],
                "record": {"frozen_utc": "2026-12-01T14:05:00Z",
                           "predecessors": []},
                "acceptance": [1, "sha256:x", "t-s14",
                               "2026-12-01T14:50:00Z"]}]})
            write("sessions.json", {"sessions": [{
                "attempt_id": "at_1", "sequence_id": "sq_1",
                "state": "VERIFIED", "created_utc": "2026-12-01T14:06:00Z",
                "call": {"native_session_id": "n1", "provider": "codex"},
                "witnesses": {"obj-13": "sha256:" + digest},
                "route_instructions": {"route": "luna-6-max",
                                       "staged": None, "delivered": [],
                                       "result": "DELIVERED"},
                "terminal": {"created": [], "lent": None, "lent_calls": 0,
                             "result": "NOT_LENT"}}]})
            out = measure.measure(scan, "obj-1", "luna-6-max")
            # The command line writes the same figures and prints a line
            # per session, its split, and one per unit.
            path = os.path.join(root, "out.json")
            printed = io.StringIO()
            with contextlib.redirect_stdout(printed):
                self.assertEqual(measure.main([
                    "--scan", scan, "--objective", "obj-1", "--out", path]),
                    0)
            with open(path, "r", encoding="utf-8") as fh:
                self.assertEqual(json.load(fh), json.loads(json.dumps(out)))
        lines = printed.getvalue().splitlines()
        self.assertTrue(lines[0].startswith("at_1 sq_1: 3 commands, 1 refused"))
        self.assertTrue(lines[1].startswith("  split: "))
        self.assertTrue(lines[2].startswith("unit sq_1 u1 (luna-6-max): 1"
                                            " session(s)"))
        row = out["sessions"][0]
        self.assertEqual(row["decisions_from"], "gate folder")
        self.assertEqual((row["governed_commands"], row["refusals_in_all"],
                          row["refusals_before_first_admitted"]), (3, 1, 1))
        self.assertEqual(row["duration_minutes"], 40.0)
        self.assertEqual(row["split"], {
            "provider_runtime": 2.0, "gate_learning": 1.0, "refusal": 0.0,
            "terminal_replacement": 0.0, "useful_execution": 37.0})
        unit = out["units"][0]
        self.assertEqual((unit["unit"], unit["sessions"]), (["node", "u1"], 1))
        self.assertEqual(unit["session_split"], row["split"])
        self.assertEqual((unit["staffing_wait"], unit["between_sessions"],
                          unit["verification_collection"]), (1.0, 0.0, 4.0))
        self.assertEqual((out["objective"]["planning"],
                          out["objective"]["span"]), (5.0, 60.0))
        self.assertEqual(out["totals"]["split"]["useful_execution"], 37.0)


if __name__ == "__main__":
    unittest.main()
