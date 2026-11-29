"""A staged file longer than one tool output shows is also staged in parts
(B24, 2026-11-29: "WE CAN BUILD NOW", after pilot 4).

Pilot 4's synthesis 5 and 6 read their previous result whole and saw only a
preview of it: Claude Code saves an output longer than about 30,000
characters to a file, and a governed session cannot read that file. The
parts are cut at line ends, rebuild the file byte for byte, are recorded on
the assignment with their hashes, and the inputs note names them.

One sentence per test. Runs are driven on the fake transport, as in
test_stuck_units.
"""

import hashlib
import json
import unittest

from intelligence.prompts import INPUTS_README
from intelligence.taskforce import STAGED_PART_BYTES, staged_parts

from test_completed_units import _on, _rejecting_review
from test_terminal_lease import _StagingTransport
from test_stuck_units import _CATALOG, _Case, _Delegator, _result, _review


def _long(lines):
    return b"".join(b"finding %05d: the catalog says so at line %05d\n"
                    % (n, n) for n in range(lines))


def _parts_of(staged, name):
    found = [(int(n.rsplit(".part", 1)[1]), n) for n in staged
             if n.startswith(name + ".part")]
    return [n for _, n in sorted(found)]


class PartsTests(unittest.TestCase):
    """How a file is cut."""

    def test_a_file_within_one_part_has_none(self):
        self.assertEqual(staged_parts("x", b"a line\n" * 100), [])

    def test_the_parts_rebuild_the_file_and_keep_its_lines_whole(self):
        data = _long(2000)
        parts = staged_parts("x", data)
        self.assertGreater(len(parts), 1)
        self.assertEqual([n for n, _ in parts],
                         ["x.part%d" % i for i in range(1, len(parts) + 1)])
        self.assertEqual(b"".join(p for _, p in parts), data)
        for _, part in parts:
            self.assertLessEqual(len(part), STAGED_PART_BYTES)
            self.assertTrue(part.endswith(b"\n"))

    def test_a_line_longer_than_a_part_is_cut_between_characters(self):
        data = ("é" * STAGED_PART_BYTES).encode("utf-8") + b"\n"
        parts = staged_parts("x", data)
        self.assertEqual(b"".join(p for _, p in parts), data)
        for _, part in parts:
            self.assertLessEqual(len(part), STAGED_PART_BYTES)
            part.decode("utf-8")


class StagedPartsTests(_Case):
    """What a unit run again is given when its previous result is long."""

    def setUp(self):
        _Case.setUp(self)
        self.transport = _StagingTransport()

    def _drive_one_rejection(self, first):
        def revise(outcome):
            return {"class": "REVISE_UNIT", "node_key": outcome["node_key"],
                    "description": "Read the catalog again.",
                    "rationale": "its review found gaps"}
        self._drive(_Delegator(_CATALOG, _on("O15", revise)), {
            "investigator": [_result(first), _result(b"second result\n")],
            "reviewer": [_rejecting_review(), _review()]}, halt=False)
        first_binding, second_binding = self._bindings("catalog")
        call = self.plan.conn.execute(
            "SELECT call_id, execution FROM project_assignments WHERE"
            " sequence_id = ?", (second_binding["sequence_id"],)).fetchone()
        return (dict(self.transport.staged[call["call_id"]]),
                json.loads(call["execution"]))

    def test_a_long_previous_result_is_staged_whole_and_in_parts(self):
        first = _long(1500)
        staged, execution = self._drive_one_rejection(first)
        self.assertEqual(staged["catalog.previous"], first)
        names = _parts_of(staged, "catalog.previous")
        self.assertGreater(len(names), 1)
        self.assertEqual(b"".join(staged[n] for n in names), first)
        for name in names:
            self.assertLessEqual(len(staged[name]), STAGED_PART_BYTES)
        self.assertEqual(execution["staged_parts"]["catalog.previous"], [
            {"name": n, "byte_count": len(staged[n]),
             "content_sha256": "sha256:" + hashlib.sha256(
                 staged[n]).hexdigest()} for n in names])

    def test_the_inputs_note_says_to_read_the_parts_in_order(self):
        first = _long(1500)
        staged, _ = self._drive_one_rejection(first)
        names = _parts_of(staged, "catalog.previous")
        note = staged[INPUTS_README].decode("utf-8")
        self.assertIn("At %d bytes and 1500 lines it is longer than one tool"
                      " output shows, so it is also here in %d parts: read"
                      " %s.md to %s.md in order, each whole; together they"
                      " are exactly catalog.previous.md."
                      % (len(first), len(names), names[0], names[-1]), note)

    def test_a_short_input_has_no_parts(self):
        staged, execution = self._drive_one_rejection(b"first result\n")
        self.assertFalse([n for n in staged if ".part" in n], staged)
        self.assertNotIn("staged_parts", execution)
        self.assertNotIn("longer than one tool output shows",
                         staged[INPUTS_README].decode("utf-8"))

    def test_the_engineer_is_told_of_the_parts(self):
        from intelligence.engineer import GOVERNED_READ_ONLY_CONSTRAINTS
        from intelligence.policy import ASSESSMENT_INSTRUCTIONS
        flat = ASSESSMENT_INSTRUCTIONS.replace("\n  ", " ")
        self.assertIn("is also there in parts, <name>.part1.md onward, which"
                      " .autobot/inputs/README.md names: have the session"
                      " read those parts in order", flat)
        self.assertTrue([c for c in GOVERNED_READ_ONLY_CONSTRAINTS
                         if "<name>.part1.md onward" in c])


if __name__ == "__main__":
    unittest.main()
