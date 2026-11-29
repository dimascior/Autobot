"""The scan tools read Autobot's records as Autobot writes them (scan design
phase 1, 2026-11-29).

The extractor and the verifier import nothing of Autobot. This test
imports both, and Autobot, and holds the three to the same rules: how a file
is cut into parts, how a review's judgment is read (the line, and DEC-25's
first-line rule), which tools are governed commands, which tables are
append-only. It also checks that the two tools agree on the lines naming a
review and the tokens naming a finding, and that every requirement file
names only checks the verifier knows.

    PYTHONPATH=src python -m pytest verification/scan/test_scan.py
"""

import hashlib
import importlib.util
import json
import os
import unittest

from intelligence import findings, problems, taskforce

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))


def _load(name):
    spec = importlib.util.spec_from_file_location(
        "scan_" + name, os.path.join(HERE, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


extract = _load("extract")
verify = _load("verify")


def _autobot_parts(name, data):
    return [{"name": n, "part_sha256": "sha256:" + hashlib.sha256(
        d).hexdigest(), "byte_count": len(d)}
        for n, d in taskforce.staged_parts(name, data)]


SAMPLES = {
    "within one part": b"x" * 16000,
    "one byte over": b"y" * 16001,
    "many short lines": b"".join(
        b"finding %05d: the catalog says so\n" % n for n in range(2000)),
    "a long line of two-byte characters": (
        u"é" * 9000 + u"\n" + u"a" * 100).encode("utf-8"),
    "a line longer than two parts": (u"€" * 12000).encode("utf-8"),
    "CRLF and an unended tail": b"".join(
        b"line %04d\r\n" % n for n in range(3000)) + b"tail",
    "lone CR line ends": b"\r".join(b"r%05d" % n for n in range(4000)),
}

REVIEWS = (
    "AUTOBOT_REVIEW: EXAMINED\nAUTOBOT_REVIEW_JUDGMENT: REJECT\n\nbody",
    "**AUTOBOT_REVIEW_JUDGMENT: ACCEPT_WITH_NOTES**\n",
    "REJECT\n\nThe synthesis ...",
    "## Overall assessment: ACCEPT_WITH_NOTES\n\ntext",
    "# Review\n\nREJECT",
    "The work is fine.\nAUTOBOT_REVIEW_JUDGMENT: ACCEPT",
    "AUTOBOT_REVIEW_JUDGMENT: REJECT\nAUTOBOT_REVIEW_JUDGMENT: ACCEPT",
    "",
)


class PartsTests(unittest.TestCase):

    def test_both_cuts_are_the_taskforces(self):
        for label, data in SAMPLES.items():
            with self.subTest(label):
                want = _autobot_parts("f", data)
                self.assertEqual(extract.rule_parts("f", data), want)
                self.assertEqual(verify.cut_parts("f", data), want)


class JudgmentTests(unittest.TestCase):

    def test_both_read_the_judgment_line_as_autobot_does(self):
        for text in REVIEWS:
            with self.subTest(text[:30]):
                want = findings.extract_review_judgment(text)
                got = extract.single_word(
                    extract._marked(text.encode("utf-8"),
                                    extract.JUDGMENT_MARK),
                    extract.JUDGMENTS)
                self.assertEqual(got, want)
                self.assertEqual(verify.judgment_of(text), want)

    def test_both_read_the_first_line_as_dec_25_does(self):
        for text in REVIEWS:
            with self.subTest(text[:30]):
                want = findings.legacy_review_judgment(text)
                self.assertEqual(extract.first_line_judgment(
                    text.encode("utf-8")), want)
                self.assertEqual(verify.judgment_on_first_line(text), want)


class ListTests(unittest.TestCase):

    def test_the_governed_tools_are_autobots(self):
        self.assertEqual(tuple(extract.GOVERNED_TOOLS),
                         tuple(problems.GOVERNED_COMMAND_TOOLS))
        self.assertEqual(tuple(verify.SHELL_TOOLS),
                         tuple(problems.GOVERNED_COMMAND_TOOLS))

    def test_both_tools_hold_the_same_continuity_rules(self):
        self.assertEqual(extract.STRICT_TABLES, verify.STRICT_TABLES)
        self.assertEqual(extract.SET_ONCE, verify.SET_ONCE)

    def test_the_contract_classes_are_autobots(self):
        from intelligence.proposals import CONTRACT_CLASSES
        self.assertEqual(tuple(extract.CONTRACT_CLASSES),
                         tuple(CONTRACT_CLASSES))
        self.assertEqual(tuple(verify.CONTRACT_KINDS),
                         tuple(CONTRACT_CLASSES))


class AgreementTests(unittest.TestCase):

    LINES = ("303583 was NONE in Review 4's show.",
             "Reviews 1,2,5: SQLite adjacency queries",
             "see .autobot/inputs/review_command_synthesis.5.md:12",
             "the fourth review asked", "Pilot 3's review rejected it",
             "the reviewer is given", "a review of 2026-11-01", "preview 4")

    def test_the_two_tools_find_the_same_review_names(self):
        for line in self.LINES:
            with self.subTest(line):
                self.assertEqual(
                    bool(extract.REVIEW_MENTION.search(line)),
                    verify.names_a_review(line))

    def test_the_two_tools_find_the_same_tokens(self):
        for text in ("C4 does not give a command for record 303583",
                     "command_synthesis.md:303 and cli.py:1006-1007",
                     "at 2026-11-29T05:29:51.590082Z, 20261129 rows",
                     "C10 and C15; records 305873 and 1234567"):
            with self.subTest(text):
                self.assertEqual(extract.tokens_in(text),
                                 verify.tokens_of(text))


class RequirementFileTests(unittest.TestCase):

    KNOWN = {"CONTRACT_MARK", "TERMINAL_CLAIM", "TERMINAL_EXACT_PATH",
             "REVISION_SELECTION", "INPUTS_AS_ACCEPTED", "INPUTS_READ",
             "CORRECTIONS_CARRIED", "STAGED_PARTS", "NOTE_MARK",
             "RESULT_NAMES_NO_REVIEW", "GATE_COVERAGE", "SESSION_IDENTITY",
             "REVIEW_JUDGMENT", "ARTIFACT_IN_STORE"}

    def test_each_file_names_a_commit_mechanism_tests_and_known_checks(self):
        folder = os.path.join(ROOT, ".verification", "requirements")
        names = sorted(n for n in os.listdir(folder) if n.endswith(".json"))
        self.assertTrue(names)
        for name in names:
            with self.subTest(name):
                with open(os.path.join(folder, name), encoding="utf-8") as fh:
                    doc = json.load(fh)
                self.assertEqual(doc["id"] + ".json", name)
                self.assertRegex(doc["commit"], r"^[0-9a-f]{40}$")
                self.assertTrue(doc["mechanism"] and doc["tests"])
                for p in doc["production"]:
                    self.assertIn(p["check"], self.KNOWN)
                    self.assertIn(p.get("era_basis", "attempt_created"), (
                        "attempt_created", "record_frozen",
                        "decision_created"))


if __name__ == "__main__":
    unittest.main()
