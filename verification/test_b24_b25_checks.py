"""The v2 tools read B24 and B25 as Autobot writes them (2026-11-29, the
operator's "Yes, extend it").

The extractor and the verifier import nothing of Autobot. This test
imports both tools and Autobot, so the three are held to one rule. Each
tool's cut of a file into parts is ``taskforce.staged_parts`` byte for
byte. Their marks are the texts the governed contract and the inputs note
carry. The two find the same lines naming a review.

    PYTHONPATH=src python -m pytest verification/test_b24_b25_checks.py
"""

import hashlib
import importlib.util
import os
import unittest

from intelligence import prompts, taskforce

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(name):
    spec = importlib.util.spec_from_file_location(
        name, os.path.join(ROOT, "verification", name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


verify = _load("b23_verify")
extract = _load("b23_extract")


def _autobot(name, data):
    return [{"name": n, "part_sha256": "sha256:" + hashlib.sha256(
        d).hexdigest(), "byte_count": len(d)}
        for n, d in taskforce.staged_parts(name, data)]


SAMPLES = {
    "within one part": b"x" * 16000,
    "one byte over": b"y" * 16001,
    "many short lines": b"".join(
        b"finding %05d: the catalog says so\n" % n for n in range(2000)),
    "a line longer than a part, two-byte characters": (
        u"é" * 9000 + u"\n" + u"a" * 100).encode("utf-8"),
    "a line longer than two parts, three-byte characters": (
        u"€" * 12000).encode("utf-8"),
    "CRLF lines and an unended tail": b"".join(
        b"line %04d\r\n" % n for n in range(3000)) + b"tail without end",
    "lone CR line ends": b"\r".join(b"r%05d" % n for n in range(4000)),
    "parts filled exactly": (b"z" * 7999 + b"\n") * 4,
}


class CutTests(unittest.TestCase):

    def test_the_verifiers_cut_is_the_taskforces(self):
        for label, data in SAMPLES.items():
            with self.subTest(label):
                self.assertEqual(verify.cut_parts("f", data),
                                 _autobot("f", data))

    def test_the_extractors_cut_is_the_taskforces(self):
        for label, data in SAMPLES.items():
            with self.subTest(label):
                self.assertEqual(extract.rule_parts("f", data),
                                 _autobot("f", data))


class _NoEffects:
    """The ledger as inputs_note reads it: no predecessor changed the
    repository."""

    def execute(self, *args):
        return self

    def fetchone(self):
        return None


class _Taskforce:
    ro = _NoEffects()


def _note(with_inputs):
    previous = b"".join(b"claim %04d: stated\n" % n for n in range(1500))
    earlier = [{"kind": "previous", "name": "command_synthesis.previous",
                "sequence_id": "sq_2", "attempt_id": "at_2",
                "reviewed_by": "review_command_synthesis",
                "judgment": "REJECT", "bytes": previous},
               {"kind": "review", "name": "review_command_synthesis.6",
                "sequence_id": "sq_3", "judgment": "REJECT",
                "bytes": b"review\n"}]
    inputs = [{"name": "record_and_trace", "sequence_id": "sq_1",
               "attempt_id": "at_1", "bytes": b"result\n"}] \
        if with_inputs else []
    parts = {"command_synthesis.previous": taskforce.staged_parts(
        "command_synthesis.previous", previous)}
    return taskforce.Taskforce.inputs_note(
        _Taskforce(), {"execution": "{}"}, inputs, earlier=earlier,
        parts=parts), previous


class MarkTests(unittest.TestCase):

    def test_the_b24_mark_is_the_governed_contracts_text(self):
        self.assertIn(verify.B24_MARK.decode("ascii"),
                      prompts.TERMINAL_BRIDGE_RULES)
        self.assertEqual(verify.B24_MARK, extract.B24_CONTRACT)

    def test_the_b25_marks_are_the_notes_text_in_both_variants(self):
        with_inputs, _ = _note(True)
        without, _ = _note(False)
        self.assertIn(verify.B25_MARK, with_inputs)
        self.assertIn(verify.B25_WITH_INPUTS, with_inputs)
        self.assertIn(verify.B25_MARK, without)
        self.assertNotIn(verify.B25_WITH_INPUTS, without)
        self.assertEqual(verify.B25_MARK.decode("ascii"), extract.B25_RULE)

    def test_the_parts_sentence_is_read_with_its_numbers(self):
        note, previous = _note(True)
        (line,) = [l for l in note.decode("utf-8").splitlines()
                   if "together they are exactly"
                      " command_synthesis.previous.md." in l]
        m = verify.PARTS_SENTENCE.search(line)
        cut = taskforce.staged_parts("command_synthesis.previous", previous)
        self.assertEqual(
            [int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4),
             m.group(5)],
            [len(previous), verify.count_lines(previous), len(cut),
             cut[0][0], cut[-1][0]])


class ReviewNameTests(unittest.TestCase):

    NAMED = ("303583 was NONE in Review 4's show.",
             "Reviews 4 and 5 asked for the capture time.",
             "see .autobot/inputs/review_command_synthesis.5.md:12",
             "the fourth review asked for it",
             "Review #6 found the arithmetic",
             "(review-2)")
    NOT_NAMED = ("C10 repeats the comparison Pilot 3's review rejected.",
                 "Your result's reviewer is given your result.",
                 "a review of 2026-11-01's re-test",
                 "the preview 4 lines long",
                 "it reviewed 3 files",
                 "the review_command_synthesis unit")

    def test_both_tools_find_a_line_that_names_a_review(self):
        for line in self.NAMED:
            with self.subTest(line):
                self.assertTrue(verify.review_names(line))
                self.assertTrue(extract.REVIEW_MENTION.findall(line))

    def test_neither_finds_one_in_a_line_that_names_none(self):
        for line in self.NOT_NAMED:
            with self.subTest(line):
                self.assertFalse(verify.review_names(line))
                self.assertFalse(extract.REVIEW_MENTION.findall(line))


if __name__ == "__main__":
    unittest.main()
