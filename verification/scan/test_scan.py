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
import itertools
import json
import os
import sqlite3
import tempfile
import unittest

from intelligence import closure, findings, outcomes, problems, taskforce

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
runner = _load("run")
producer = _load("package")
validator = _load("validate")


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

    def test_the_three_bound_lists_are_one(self):
        # A generation's bounds (B26): the extractor, the verifier and the
        # driver's supervisor read the same tables.
        from intelligence import scan_supervisor
        self.assertEqual(extract.BOUND_TABLES, verify.GENERATION_TABLES)
        self.assertEqual(extract.BOUND_TABLES, scan_supervisor.BOUND_TABLES)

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


class CommitTestCallTests(unittest.TestCase):
    """A requirement's tests run on its commit and its parent: those under
    tests/autobot where their regression runs, the scan tools' own from the
    tree's root (they were run from tests/autobot, could not be found, and
    read NOT_RUN on both sides)."""

    IDS = ["tests/autobot/test_launch_identity.py::RecordTests::test_x",
           "verification/scan/test_scan.py::LaunchIdentityTests::test_y",
           "tests/autobot/test_route_identity.py::AssignedIdentityTests::t"]

    def test_autobot_tests_run_in_tests_autobot_without_the_prefix(self):
        argv, cwd = verify.test_call("R", "tests/autobot/test_launch_identity"
                                          ".py", self.IDS, "py")
        self.assertEqual(cwd, os.path.join("R", "tests", "autobot"))
        self.assertEqual(argv[:4], ["py", "-m", "pytest",
                                    "test_launch_identity.py::RecordTests::"
                                    "test_x"])
        self.assertNotIn("test_route_identity.py::AssignedIdentityTests::t",
                         argv)

    def test_scan_tests_run_from_the_trees_root_as_written(self):
        argv, cwd = verify.test_call("R", "verification/scan/test_scan.py",
                                     self.IDS, "py")
        self.assertEqual(cwd, "R")
        self.assertEqual(argv[3], self.IDS[1])
        self.assertEqual(len([a for a in argv if "::" in a]), 1)

    def test_each_outcome_is_read_back_from_the_verbose_log(self):
        log = ("verification/scan/test_scan.py::LaunchIdentityTests::test_y"
               " PASSED\ntest_launch_identity.py::RecordTests::test_x"
               " FAILED\n").encode("utf-8")
        self.assertEqual(verify.test_outcomes(log, self.IDS[:2]), {
            self.IDS[0]: "FAILED", self.IDS[1]: "PASSED"})


class BoundedTestCallTests(unittest.TestCase):
    """A requirement's test call is stopped when it does not end. D-TF-79's
    defect is a driver loop that never ends, so two of its tests never end
    on its parent: the verifier waited there without limit, and with it
    every generation taken with --run-tests."""

    PYTHON = verify.sys.executable
    ENV = dict(os.environ, PYTHONUNBUFFERED="1")
    IDS = ["tests/autobot/test_unended_runs.py::A::test_one",
           "tests/autobot/test_unended_runs.py::B::test_two",
           "tests/autobot/test_quiet_driver.py::C::test_three"]

    def test_a_call_that_ends_is_returned_whole(self):
        output, stopped = verify.bounded_call(
            [self.PYTHON, "-c", "print('done')"], None, self.ENV, 60)
        self.assertEqual((output.strip(), stopped), (b"done", False))

    def test_a_call_that_does_not_end_is_stopped_with_what_it_wrote(self):
        output, stopped = verify.bounded_call(
            [self.PYTHON, "-c",
             "import time; print('before'); time.sleep(600)"],
            None, self.ENV, 2)
        self.assertTrue(stopped)
        self.assertEqual(output.strip(), b"before")

    def test_each_test_left_without_an_outcome_reads_failed(self):
        log = (b"test_unended_runs.py::A::test_one PASSED [ 50%]\n"
               b"test_unended_runs.py::B::test_two ")
        lines = verify.stopped_lines(
            log, "tests/autobot/test_unended_runs.py", self.IDS, 180)
        self.assertEqual(lines, "\ntest_unended_runs.py::B::test_two FAILED"
                                " (no outcome in 180 s: the call was"
                                " stopped)\n")
        self.assertEqual(
            verify.test_outcomes(log + lines.encode("utf-8"), self.IDS),
            {self.IDS[0]: "PASSED", self.IDS[1]: "FAILED",
             self.IDS[2]: "NOT_RUN"})

    def test_a_file_whose_tests_all_ended_gets_no_line(self):
        log = (b"test_unended_runs.py::A::test_one PASSED [ 50%]\n"
               b"test_unended_runs.py::B::test_two FAILED [100%]\n")
        self.assertEqual(verify.stopped_lines(
            log, "tests/autobot/test_unended_runs.py", self.IDS, 180), "")


class FreezeTests(unittest.TestCase):
    """Phase 2: a copy the driver took between its steps is a
    holder-boundary freeze only when its request's guard holds, and the
    two tools say so independently."""

    LEASE = {"lease_key": "driver", "holder": "chief-engineer",
             "acquired_utc": "2026-11-29T20:00:00Z",
             "expires_utc": "2026-11-29T21:00:00Z"}
    HEAD = [5194, "sha256:" + "a" * 64, "2026-11-29T21:35:49Z"]

    def _request(self, **guard):
        base = {"holder": "chief-engineer",
                "journal_head_seen": [5194, "sha256:" + "a" * 64],
                "data_version": {"intelligence.db": [3, 3],
                                 "autobot.db": [7, 7]}}
        base.update(guard)
        return {"reason": "boundary", "guard": base}

    def test_both_tools_classify_a_copy_alike(self):
        cases = {
            "no lease": (None, None, "lease-absent"),
            "no lease, a request": (None, self._request(), "lease-absent"),
            "a lease, no request": (self.LEASE, None, "online"),
            "the holder's guarded copy": (self.LEASE, self._request(),
                                          "holder-boundary"),
            "another holder": (self.LEASE, self._request(holder="other"),
                               "online"),
            "no holder": (self.LEASE, self._request(holder=None), "online"),
            "another journal head": (self.LEASE, self._request(
                journal_head_seen=[5193, "sha256:" + "a" * 64]), "online"),
            "a database moved": (self.LEASE, self._request(data_version={
                "intelligence.db": [3, 4], "autobot.db": [7, 7]}), "online"),
            "a database missing": (self.LEASE, self._request(data_version={
                "intelligence.db": [3, 3]}), "online"),
        }
        for label, (lease, request, want) in cases.items():
            with self.subTest(label):
                self.assertEqual(extract.freeze_of(lease, request,
                                                   self.HEAD)[0], want)
                self.assertEqual(verify.freeze_class(lease, request,
                                                     self.HEAD), want)


class RunnerLockTests(unittest.TestCase):
    """The driver's probe and the runner's lock are one lock."""

    def test_the_supervisor_sees_the_runners_lock(self):
        import tempfile
        from intelligence import scan_supervisor
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, runner.LOCK)
            self.assertEqual(runner.LOCK, scan_supervisor.LOCK)
            self.assertFalse(scan_supervisor.lock_held(path))
            held = runner.Lock(path)
            self.assertTrue(held.take(0))
            try:
                self.assertTrue(scan_supervisor.lock_held(path))
                self.assertFalse(runner.Lock(path).take(0))
            finally:
                held.release()
            self.assertFalse(scan_supervisor.lock_held(path))

    def test_the_previous_scan_is_the_newest_still_there(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            for sid in ("s1", "s2"):
                os.makedirs(os.path.join(tmp, sid, "facts"))
            with open(os.path.join(tmp, "index.jsonl"), "w",
                      encoding="utf-8") as fh:
                for sid in ("s1", "s2", "gone", "s3"):
                    fh.write(json.dumps({"scan_id": sid}) + "\n")
            self.assertEqual(runner.previous_scan(tmp, "s3"),
                             os.path.join(tmp, "s2"))
            self.assertEqual(runner.previous_scan(tmp, "s2"),
                             os.path.join(tmp, "s1"))

    def test_a_half_written_index_line_is_passed_over(self):
        # A verifier that stopped mid-line leaves no reason to scan nothing.
        with tempfile.TemporaryDirectory() as tmp:
            for sid in ("s1", "s2"):
                os.makedirs(os.path.join(tmp, sid, "facts"))
            with open(os.path.join(tmp, "index.jsonl"), "w",
                      encoding="utf-8") as fh:
                fh.write(json.dumps({"scan_id": "s1",
                                     "generation_id": "gen:1"}) + "\n")
                fh.write("7\n\n")
                fh.write('{"scan_id": "s9", "gene')
            self.assertEqual(runner.previous_scan(tmp, "s2"),
                             os.path.join(tmp, "s1"))
            self.assertEqual(extract.previous_generation(tmp, "s2"),
                             ("s1", "gen:1"))
            self.assertEqual(verify.index_previous(
                os.path.join(tmp, "s2"))["scan_id"], "s1")


def _review_truth(reviews):
    """The verifier's truth for one unit ``u`` (node n_u) and its review
    unit ``r`` (n_r): ``reviews`` is [(binding ordinal, judgment, accepted
    utc, finding ids)], one binding of the review unit each."""
    sequences, sessions, docs, bindings = [], [], [], []
    for ordinal, judgment, at, found in reviews:
        sid, aid = "sq_r%d" % ordinal, "at_r%d" % ordinal
        sequences.append({"sequence_id": sid, "attempts": [aid],
                          "acceptance": [ordinal, "h", "t-s14", at]})
        sessions.append({"attempt_id": aid, "sequence_id": sid,
                         "state": "VERIFIED",
                         "artifact": {"content_sha256": "sha256:%d" % ordinal},
                         "result": {"examined": "EXAMINED",
                                    "judgment": judgment}})
        docs.append({"sequence_id": sid,
                     "findings": [{"finding_id": f} for f in found]})
        bindings.append({"binding_ordinal": ordinal, "sequence_id": sid,
                         "bound_utc": "2026-11-30T0%d:00:00Z" % ordinal})
    run = {"orchestration_id": "orch_1", "objective_id": "obj_1",
           "status": "COMPLETED", "decisions": [],
           "nodes": [{"node_id": "n_u", "node_key": "u",
                      "organizational_role": "investigator",
                      "status": "COMPLETED", "reviews": [], "bindings": []},
                     {"node_id": "n_r", "node_key": "r",
                      "organizational_role": "reviewer",
                      "status": "COMPLETED", "reviews": ["n_u"],
                      "bindings": bindings}]}
    return {"sequences.json": {"sequences": sequences},
            "sessions.json": {"sessions": sessions},
            "reviews.json": {"reviews": docs},
            "orchestration.json": {"runs": [run]}}


_PLAN_TABLES = """
CREATE TABLE proposals (proposal_id TEXT PRIMARY KEY, class TEXT,
    status TEXT, objective_id TEXT, origin_id TEXT, note TEXT, body TEXT,
    created_utc TEXT);
CREATE TABLE findings (finding_id TEXT PRIMARY KEY, sequence_id TEXT,
    statement TEXT);
CREATE TABLE orchestration_nodes (node_id TEXT PRIMARY KEY,
    description TEXT, realization_kind TEXT, work_profile TEXT,
    status TEXT);
CREATE TABLE orchestration_runs (orchestration_id TEXT PRIMARY KEY,
    created_utc TEXT, completed_utc TEXT);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
"""


class _FrozenPlan:
    """A frozen plan store holding only the columns the B26 readings use,
    opened as the verifier opens a copy."""

    def __init__(self, tmp, rows):
        path = os.path.join(tmp, "intelligence.db")
        conn = sqlite3.connect(path)
        conn.executescript(_PLAN_TABLES)
        for table, values in rows:
            conn.execute("INSERT INTO %s VALUES (%s)" % (
                table, ",".join("?" * len(values))), values)
        conn.commit()
        conn.close()
        self.snap = verify.Snapshot(path)

    def close(self):
        self.snap.conn.close()


_STATEMENTS = {"f1": "The count conflates two things.",
               "f2": "The capture times lack dates.",
               "f3": "Record 303583 is cited without its query.",
               "f9": "A note on wording."}


def _ledger(found):
    """The runtime's ledger entries for findings of review unit ``r``."""
    return [{"finding_id": f, "review_key": "r", "review_binding": b,
             "review_sequence_id": "sq_r%d" % b, "finding_class": "gap",
             "significance": "high", "statement": _STATEMENTS[f],
             "follow_up": ""} for b, f in found]


class CorrectionsLedgerTests(unittest.TestCase):
    """D-TF-74 (C8, B26): the verifier's reading of a revision's recorded
    correction ledger, against what the runtime records."""

    REVIEWS = [(1, "REJECT", "2026-11-30T01:30:00Z", ["f1", "f2"]),
               (2, "REJECT", "2026-11-30T02:30:00Z", ["f3"])]
    WORDS = "Read the catalog again."

    def _items(self, reviews, body, description):
        truth = _review_truth(reviews)
        truth["orchestration.json"]["runs"][0]["decisions"] = [{
            "proposal_id": "p_rev", "origin_id": "n_u", "status": "APPLIED",
            "created_utc": "2026-11-30T03:00:00Z"}]
        rows = [("proposals", ("p_rev", "REVISE_UNIT", "APPLIED", "obj_1",
                               "n_u", None, json.dumps(body),
                               "2026-11-30T03:00:00Z")),
                ("orchestration_nodes", ("n_u", description, "TASK_CONTRACT",
                                         "RESEARCH", "PENDING"))]
        rows += [("findings", (f, "sq_r%d" % r[0], _STATEMENTS[f]))
                 for r in reviews for f in r[3]]
        with tempfile.TemporaryDirectory() as tmp:
            plan = _FrozenPlan(tmp, rows)
            try:
                return verify.corrections_ledger_items(truth, plan.snap)
            finally:
                plan.close()

    def _revision(self, found):
        ledger = _ledger(found)
        instruction = self.WORDS + "\n\n" + outcomes.render_ledger(ledger)
        body = {"decision": {"description": self.WORDS},
                "effect": {"corrections": outcomes.ledger_provenance(
                    ledger, self.WORDS, instruction)}}
        return body, instruction

    def test_the_runtimes_ledger_is_the_verifiers(self):
        body, instruction = self._revision([(1, "f1"), (1, "f2"), (2, "f3")])
        (item,) = self._items(self.REVIEWS, body, instruction)
        self.assertEqual(item[2], "PASS", item)
        self.assertEqual(item[3]["expected"], 3)

    def test_a_revision_without_a_ledger_fails(self):
        (item,) = self._items(self.REVIEWS, {"decision": {
            "description": self.WORDS}, "effect": {}}, self.WORDS)
        self.assertEqual(item[2], "FAIL")
        self.assertEqual(item[3]["problems"], ["no ledger recorded"])

    def test_a_ledger_missing_a_review_fails(self):
        body, instruction = self._revision([(1, "f1"), (1, "f2")])
        (item,) = self._items(self.REVIEWS, body, instruction)
        self.assertEqual(item[2], "FAIL")
        self.assertIn("the ledger is not the verifier's", item[3]["problems"])

    def test_an_instruction_without_its_ledger_fails(self):
        body, _ = self._revision([(1, "f1"), (1, "f2"), (2, "f3")])
        (item,) = self._items(self.REVIEWS, body, self.WORDS)
        self.assertEqual(item[2], "FAIL")
        self.assertIn("the instruction the unit holds", item[3]["problems"])
        self.assertIn("the instruction omits 3 correction(s)",
                      item[3]["problems"])

    def test_an_accepting_reviews_notes_are_no_corrections(self):
        reviews = [(1, "REJECT", "2026-11-30T01:30:00Z", ["f1"]),
                   (2, "ACCEPT_WITH_NOTES", "2026-11-30T02:30:00Z", ["f9"])]
        body, instruction = self._revision([(1, "f1")])
        (item,) = self._items(reviews, body, instruction)
        self.assertEqual(item[2], "PASS", item)

    def test_both_digest_a_ledger_alike(self):
        ledger = _ledger([(1, "f1"), (2, "f3")])
        recorded = outcomes.ledger_provenance(ledger, "w", "i")
        self.assertEqual(recorded["corrections_sha256"], verify.digest(
            verify.canon(recorded["corrections"]).encode("utf-8")))

    def _nothing_to_carry(self):
        """A revision's record as the runtime writes it when no rejecting
        review came before: its words alone, and an empty ledger."""
        return {"decision": {"description": self.WORDS},
                "effect": {"corrections": outcomes.ledger_provenance(
                    [], self.WORDS, self.WORDS)}}, self.WORDS

    def test_a_revision_after_no_rejection_is_not_applicable(self):
        # The B26 production run's three revisions of 2026-11-30T13:51Z:
        # they followed halts, not reviews, and read as PASS with 0 expected.
        body, instruction = self._nothing_to_carry()
        for reviews in ([], [(1, "ACCEPT", "2026-11-30T01:30:00Z", ["f9"])]):
            (item,) = self._items(reviews, body, instruction)
            self.assertEqual(item[2], "NOT_APPLICABLE", item)
            self.assertEqual(item[3]["expected"], 0)

    def test_an_empty_ledger_with_a_wrong_record_still_fails(self):
        body, _ = self._nothing_to_carry()
        (item,) = self._items([], body, "Another instruction.")
        self.assertEqual(item[2], "FAIL")
        self.assertEqual(item[3]["problems"],
                         ["the instruction the unit holds"])

    def _evidence(self, reviews, body, description):
        """The requirement row's entry for CORRECTIONS_LEDGER over one
        revision made after the era began."""
        truth = _review_truth(reviews)
        truth["staging.json"] = {"stagings": []}
        truth["orchestration.json"]["runs"][0]["decisions"] = [{
            "proposal_id": "p_rev", "origin_id": "n_u", "status": "APPLIED",
            "created_utc": "2026-11-30T03:00:00Z"}]
        rows = [("proposals", ("p_rev", "REVISE_UNIT", "APPLIED", "obj_1",
                               "n_u", None, json.dumps(body),
                               "2026-11-30T03:00:00Z")),
                ("orchestration_nodes", ("n_u", description, "TASK_CONTRACT",
                                         "RESEARCH", "PENDING"))]
        rows += [("findings", (f, "sq_r%d" % r[0], _STATEMENTS[f]))
                 for r in reviews for f in r[3]]
        with tempfile.TemporaryDirectory() as tmp:
            plan = _FrozenPlan(tmp, rows)
            try:
                (entry,) = verify.production(
                    {"production": [{"check": "CORRECTIONS_LEDGER"}]},
                    {"start_utc": "2026-11-30T00:00:00Z"}, truth,
                    {"sessions": [], "revisions": []}, None,
                    snaps={"intelligence.db": plan.snap})
                return entry
            finally:
                plan.close()

    def test_nothing_to_carry_is_kept_apart_from_the_passes(self):
        body, instruction = self._nothing_to_carry()
        entry = self._evidence([], body, instruction)
        # No applicable revision after the era: the fix is not shown.
        self.assertEqual((entry["after"], entry["items_after"]), ("OPEN", 0))
        self.assertEqual(entry["not_applicable_after"], 1)
        self.assertEqual(entry["failing_after"], [])

    def test_a_carried_ledger_is_the_pass_the_row_counts(self):
        body, instruction = self._revision([(1, "f1"), (1, "f2"), (2, "f3")])
        entry = self._evidence(self.REVIEWS, body, instruction)
        self.assertEqual((entry["after"], entry["items_after"]), ("PASS", 1))
        self.assertNotIn("not_applicable", entry)


class FaultMatrixTests(unittest.TestCase):
    """The fault matrix plants one change in a fact a check reads; the
    end-state check (D-TF-79) reads each run's status."""

    def _plant(self):
        title, code, doc, plant = verify.FAULTS[
            verify.FAULT_FEEDS.index("END_STATE_CONVERGED")]
        self.assertEqual((code, doc), ("FACT_MISMATCH", "orchestration.json"))
        return plant

    def test_every_fault_names_the_check_it_feeds(self):
        self.assertEqual(len(verify.FAULTS), len(verify.FAULT_FEEDS))

    def test_a_runs_status_is_planted_either_way(self):
        plant = self._plant()
        for before, after in (("ACTIVE", "COMPLETED"),
                              ("COMPLETED", "ACTIVE")):
            facts = {"runs": [{"status": "PLANNED"}, {"status": before}]}
            plant(facts)
            self.assertEqual([r["status"] for r in facts["runs"]],
                             ["PLANNED", after])

    def test_a_ledger_without_such_a_run_has_nothing_to_plant_it_in(self):
        with self.assertRaises(StopIteration):
            self._plant()({"runs": [{"status": "PLANNED"}]})

    USED = "a session said to have used its lent terminal, or not to have"

    def _used(self):
        """The fault in the fact TERMINAL_CLAIM reads to tell a replaced
        terminal from one never found: the calls to the lent terminal."""
        (at,) = [n for n, f in enumerate(verify.FAULTS) if f[0] == self.USED]
        title, code, doc, plant = verify.FAULTS[at]
        self.assertEqual((code, doc, verify.FAULT_FEEDS[at]),
                         ("FACT_MISMATCH", "sessions.json", "TERMINAL_CLAIM"))
        return plant

    def test_a_lent_terminals_use_is_planted_either_way(self):
        plant = self._used()
        for before, after in ((0, 9), (26, 0)):
            facts = {"sessions": [
                {"terminal": {"lent": None, "lent_calls": 0}},
                {"terminal": {"lent": [47338, "tlent00001"],
                              "lent_calls": before}}]}
            plant(facts)
            self.assertEqual([s["terminal"]["lent_calls"]
                              for s in facts["sessions"]], [0, after])

    def test_a_ledger_that_lent_no_terminal_has_no_session_to_plant_it_in(
            self):
        with self.assertRaises(StopIteration):
            self._used()({"sessions": [
                {"terminal": {"lent": None, "lent_calls": 0}}]})


class TerminalClaimTests(unittest.TestCase):
    """TERMINAL_CLAIM (D-TF-69, D-TF-71): the terminal a session reports
    against the one it was lent. A session that used its lent terminal and
    then reports one it made itself took the contract's fallback, which the
    runtime accepts: the claim does not apply to it, and it is named beside
    the row (the B26 production run's three replacements read as failures
    of the fix). A session that never addressed its lent terminal did not
    find it: the defect the two requirements were written against."""

    LENT = [47338, "tlent00001"]

    def _terminal(self, result, reported=None, created=(), lent_calls=0):
        return {"lent": self.LENT, "result": result, "reported": reported,
                "lent_calls": lent_calls,
                "created": [[t, 10, "sha256:x"] for t in created]}

    def test_the_lent_terminal_reported_passes(self):
        self.assertEqual(verify.terminal_claim(self._terminal(
            "MATCH", self.LENT, lent_calls=4)), ("PASS", None))

    def test_a_terminal_the_session_did_not_make_fails(self):
        # Another session's terminal, or one read from the wrong file.
        self.assertEqual(verify.terminal_claim(self._terminal(
            "MISMATCH", [47338, "tother0001"], lent_calls=4)),
            ("FAIL", None))
        self.assertEqual(verify.terminal_claim(self._terminal(
            "MISMATCH", [47338, "tother0001"], created=["tmine00001"],
            lent_calls=4)), ("FAIL", None))

    def test_a_reported_replacement_of_its_own_making_is_not_judged(self):
        verdict, replaced = verify.terminal_claim(self._terminal(
            "MISMATCH", [47338, "tmine00001"], created=["tmine00001"],
            lent_calls=26))
        self.assertEqual(verdict, "NOT_APPLICABLE")
        self.assertEqual(replaced, {"lent": self.LENT,
                                    "reported": [47338, "tmine00001"],
                                    "lent_calls": 26})

    def test_a_lent_terminal_never_addressed_was_not_replaced(self):
        # The defect of D-TF-69 and D-TF-71: the session did not find the
        # terminal lent to it, made one of its own and reported that.
        self.assertEqual(verify.terminal_claim(self._terminal(
            "MISMATCH", [47338, "tmine00001"], created=["tmine00001"],
            lent_calls=0)), ("FAIL", None))
        facts = self._terminal("MISMATCH", [47338, "tmine00001"],
                               created=["tmine00001"])
        del facts["lent_calls"]
        self.assertEqual(verify.terminal_claim(facts), ("FAIL", None))

    def test_nothing_reported_stays_open_and_nothing_lent_does_not_apply(
            self):
        self.assertEqual(verify.terminal_claim(self._terminal(
            "OPEN", None, created=["tmine00001"], lent_calls=4)),
            ("OPEN", None))
        self.assertEqual(verify.terminal_claim(
            {"lent": None, "result": "NOT_LENT", "reported": None,
             "lent_calls": 0, "created": []}), ("NOT_APPLICABLE", None))

    def _row(self, claims):
        """The requirement row's entry for TERMINAL_CLAIM over sessions
        that were lent a terminal after the era began."""
        sessions, sequences, verdicts = [], [], []
        for n, (verdict, replaced) in enumerate(claims, 1):
            sessions.append({
                "attempt_id": "at_%d" % n, "sequence_id": "sq_%d" % n,
                "created_utc": "2026-11-30T0%d:00:00Z" % n,
                "execution": {"revision_inputs": []},
                "terminal": {"lent": self.LENT}})
            sequences.append({"sequence_id": "sq_%d" % n, "record": {}})
            verdicts.append({
                "attempt_id": "at_%d" % n,
                "checks": {"TERMINAL_CLAIM": verdict},
                "notes": {"terminal_replaced": replaced} if replaced
                else {}})
        (entry,) = verify.production(
            {"production": [{"check": "TERMINAL_CLAIM",
                             "applies_to": "lent"}]},
            {"start_utc": "2026-11-29T00:00:00Z"},
            {"sequences.json": {"sequences": sequences},
             "sessions.json": {"sessions": sessions},
             "staging.json": {"stagings": []}},
            {"sessions": verdicts, "revisions": []}, None)
        return entry

    def test_a_replacement_is_named_beside_the_row_not_in_its_verdict(self):
        replaced = {"lent": self.LENT, "reported": [47338, "tmine00001"],
                    "lent_calls": 26}
        entry = self._row([("PASS", None), ("NOT_APPLICABLE", replaced),
                           ("NOT_APPLICABLE", None)])
        self.assertEqual((entry["after"], entry["items_after"]), ("PASS", 1))
        self.assertEqual(entry["not_applicable_after"], 1)
        self.assertEqual(entry["not_applicable"], [["at_2", replaced]])

    def test_a_real_mismatch_still_fails_the_row(self):
        replaced = {"lent": self.LENT, "reported": [47338, "tmine00001"],
                    "lent_calls": 26}
        entry = self._row([("FAIL", None), ("NOT_APPLICABLE", replaced)])
        self.assertEqual((entry["after"], entry["items_after"]), ("FAIL", 1))
        self.assertEqual(entry["not_applicable_after"], 1)


class TerminalUsageTests(unittest.TestCase):
    """D-TF-71's document in the proof package (terminal_usage.json): the
    producer's verdict for a session and the validator's own, held to one
    table. The document read the exact path only as written with forward
    slashes, and failed a reported replacement and a session with no
    report: nine of the B26 production objective's eleven sessions, of
    which the verifier's own checks fail none."""

    LENT = [47338, "tlent00001"]
    MINE = [47338, "tmine00001"]
    OTHER = [47338, "tother0001"]

    def _both(self, reported, stated, created=(), used=3, exact=True,
              names=True, lent=True):
        """(the producer's verdict, the validator's) for one session."""
        pair = self.LENT if lent else None
        made = [[t, 10, "sha256:x"] for t in created]
        probe = [12, "sha256:p", [".autobot\\inputs\\TERMINAL.md"],
                 [".autobot\\inputs\\TERMINAL.md"]]
        facts = {"lent": pair, "reported": reported, "stated": stated,
                 "created": made, "lent_calls": used,
                 "probes": [probe] if exact else []}
        ours, why = producer.terminal_usage_verdict(
            facts, producer.exact_probes(facts["probes"]),
            [{"output_names_the_lent_terminal": names}] if exact else [])
        self.assertEqual(why is not None, ours in ("NOT_APPLICABLE", "OPEN"))
        theirs = validator.terminal_usage_derived(
            {"port": pair[0], "terminal_id": pair[1]} if pair else {},
            {"port": reported[0], "terminal_id": reported[1]}
            if reported else {}, stated, made, used, exact and names)
        return ours, theirs

    def test_the_lent_terminal_read_reported_and_stated_passes(self):
        self.assertEqual(self._both(self.LENT, self.LENT), ("PASS", "PASS"))

    def test_either_separator_and_any_case_name_the_exact_path(self):
        def probe(*within):
            return [5, "sha256:p", list(within), list(within)]
        exact = [probe(".autobot\\inputs\\TERMINAL.md"),
                 probe(".autobot/inputs/TERMINAL.md"),
                 probe("C:\\w\\.autobot\\inputs\\terminal.md")]
        other = [probe(".autobot\\TERMINAL.md"), probe("inputs\\TERMINAL.md"),
                 # Named, but outside the session's directory.
                 [9, "sha256:p", ["D:\\x\\.autobot\\inputs\\TERMINAL.md"], []]]
        self.assertEqual(producer.exact_probes(exact + other), exact)
        self.assertEqual(producer.exact_probes(None), [])

    def test_a_used_lent_terminal_replaced_by_one_it_made_is_not_judged(self):
        self.assertEqual(self._both(self.MINE, self.MINE,
                                    created=["tmine00001"], used=26),
                         ("NOT_APPLICABLE", "NOT_APPLICABLE"))

    def test_a_lent_terminal_never_addressed_was_not_replaced(self):
        self.assertEqual(self._both(self.MINE, self.MINE,
                                    created=["tmine00001"], used=0),
                         ("FAIL", "FAIL"))

    def test_a_replacement_that_never_read_the_file_back_fails(self):
        for missing in ({"exact": False}, {"names": False}):
            self.assertEqual(self._both(self.MINE, self.MINE,
                                        created=["tmine00001"], used=5,
                                        **missing), ("FAIL", "FAIL"))

    def test_a_terminal_the_session_did_not_make_fails(self):
        self.assertEqual(self._both(self.OTHER, self.OTHER, used=5),
                         ("FAIL", "FAIL"))
        self.assertEqual(self._both(self.OTHER, self.OTHER,
                                    created=["tmine00001"], used=5),
                         ("FAIL", "FAIL"))

    def test_a_spare_terminal_beside_the_lent_one_fails(self):
        self.assertEqual(self._both(self.LENT, self.LENT,
                                    created=["tmine00001"]), ("FAIL", "FAIL"))

    def test_the_result_must_state_the_terminal_reported(self):
        self.assertEqual(self._both(self.LENT, self.MINE), ("FAIL", "FAIL"))
        self.assertEqual(self._both(self.LENT, None), ("FAIL", "FAIL"))
        self.assertEqual(self._both(self.MINE, self.LENT,
                                    created=["tmine00001"], used=5),
                         ("FAIL", "FAIL"))

    def test_no_report_is_open_and_no_lent_terminal_is_not_judged(self):
        self.assertEqual(self._both(None, None), ("OPEN", "OPEN"))
        self.assertEqual(self._both(self.MINE, self.MINE,
                                    created=["tmine00001"], lent=False),
                         ("NOT_APPLICABLE", "NOT_APPLICABLE"))

    def test_the_documents_verdict_counts_only_the_sessions_judged(self):
        for verdicts, whole in (
                ([], "OPEN"), (["NOT_APPLICABLE", "OPEN"], "OPEN"),
                (["PASS", "NOT_APPLICABLE", "OPEN"], "PASS"),
                (["PASS", "FAIL", "NOT_APPLICABLE"], "FAIL")):
            self.assertEqual(producer.terminal_document_verdict(verdicts),
                             whole)
            self.assertEqual(validator.terminal_document_verdict(verdicts),
                             whole)


class PackageFulfillmentTests(unittest.TestCase):
    """D-TF-75 in the proof package: the producer's and the validator's
    reading of the rule, held to the runtime's (closure.fulfillment_of),
    to the verifier's and to each other. Both counted only a refused
    contract as a budget's refusal. The B26 production run retired its
    synthesis after the repairs budget had refused its revision and its
    retry: the package read COMPLETED_WITH_RETIRED_UNITS where the run had
    recorded LIMIT_EXHAUSTED, and validated."""

    BEGAN = "2026-11-30T08:02:20Z"

    @staticmethod
    def _proposal(note, created="2026-11-30T09:00:00Z", status="REJECTED"):
        return {"proposal_id": "prop:x", "class": "REVISE_UNIT",
                "status": status, "note": note, "created_utc": created}

    def test_a_repair_the_budget_refused_is_a_budgets_refusal(self):
        counted = [
            self._proposal(closure.REPAIRS_SPENT + ": REVISE_UNIT is refused"
                           " for the rest of the run"),
            self._proposal("budget: max_contracts 16 reached"),
            # SQLite's LIKE, which the runtime asks with, ignores case.
            self._proposal("Budget: in another case")]
        others = [
            self._proposal("3 unfinished"),
            self._proposal("budget: before the run began",
                           created="2026-11-29T00:00:00Z"),
            self._proposal("budget: but not refused", status="APPLIED"),
            self._proposal(None)]
        self.assertEqual(producer.budget_refusals(counted + others,
                                                  self.BEGAN), counted)

    def test_the_tools_read_the_notes_the_runtime_writes(self):
        self.assertEqual(producer.BUDGET_NOTES, validator.BUDGET_NOTES)
        self.assertEqual(producer.BUDGET_NOTES, verify.BUDGET_NOTES)
        self.assertEqual(closure.REPAIRS_SPENT.lower(),
                         producer.BUDGET_NOTES[1])

    def test_the_three_readings_of_the_rule_agree(self):
        for retired, rejected, refused in itertools.product(
                (False, True), repeat=3):
            ours = producer.fulfillment_status(True, retired, rejected,
                                               refused)
            with self.subTest(retired=retired, rejected=rejected,
                              refused=refused):
                self.assertEqual(ours, validator.fulfillment_derived(
                    False, retired, rejected, refused))
                self.assertEqual(ours, verify.fulfillment_rule(
                    retired, rejected, [], [], refused))

    def test_retired_work_a_budget_refused_is_limit_exhausted(self):
        self.assertEqual(producer.fulfillment_status(True, True, True, True),
                         "LIMIT_EXHAUSTED")
        self.assertEqual(producer.fulfillment_status(True, False, True, True),
                         "LIMIT_EXHAUSTED")
        self.assertEqual(producer.fulfillment_status(True, True, False,
                                                     False),
                         "COMPLETED_WITH_RETIRED_UNITS")
        self.assertEqual(producer.fulfillment_status(True, False, False,
                                                     True), "FULFILLED")

    def test_an_open_run_is_not_terminated_whatever_else(self):
        self.assertEqual(producer.fulfillment_status(False, True, True, True),
                         "NOT_TERMINATED")
        self.assertEqual(validator.fulfillment_derived(True, True, True,
                                                       True),
                         "NOT_TERMINATED")


class PackageClaimTests(unittest.TestCase):
    """What a package claims is worded for any objective. The claims named
    Pilot 4, whose package was the first; in the package of the B26
    production run they read "pilot 4's revision instructions omitted
    corrections" beside that run's own documents, and D-TF-79 had none."""

    def test_no_claim_names_an_objective(self):
        for text, _rid, _document, _pointer in producer.CLAIMS:
            self.assertNotIn("pilot", text.lower(), text)

    def test_each_claim_names_its_requirement_and_a_package_document(self):
        self.assertEqual(
            [rid for _text, rid, _document, _pointer in producer.CLAIMS],
            ["D-TF-71", "D-TF-72", "D-TF-73", "D-TF-70", "D-TF-74",
             "D-TF-75", "D-TF-76", "D-TF-79"])
        for text, rid, document, pointer in producer.CLAIMS:
            # C8 is the defect D-TF-70's row carries.
            self.assertTrue(text.startswith(
                "C8:" if rid == "D-TF-70" else rid + ":"), text)
            self.assertTrue(document.endswith(".json") and
                            pointer.startswith("/"), text)


class _Refusals:
    """A plan store whose refusal query answers ``rows``."""

    def __init__(self, rows):
        self.rows = rows
        self.conn = self

    def execute(self, sql, args=()):
        return self

    def fetchall(self):
        return self.rows


class FulfillmentTests(unittest.TestCase):
    """D-TF-75 (B26): the verifier's reading of a completed run's
    fulfillment, against the runtime's rule and record."""

    def test_the_verifier_reads_the_rule_as_the_runtime_does(self):
        for flags in itertools.product((False, True), repeat=5):
            retired, rejected, unreviewed, blocked, refused = flags
            with self.subTest(flags):
                runtime = closure.fulfillment_of(
                    _Refusals([{"proposal_id": "p", "class": "REVISE_UNIT",
                                "note": "budget: max_contracts",
                                "created_utc": "t"}] if refused else []),
                    {"objective_id": "obj_1", "created_utc": ""},
                    [{"node_key": "u"}] if retired else [],
                    [{"node_key": "v"}] if rejected else [],
                    ["w"] if unreviewed else [], ["x"] if blocked else [])
                self.assertEqual(verify.fulfillment_rule(
                    ["u"] if retired else [], ["v"] if rejected else [],
                    ["w"] if unreviewed else [], ["x"] if blocked else [],
                    ["p"] if refused else []), runtime["fulfillment"])

    def _items(self, record):
        truth = _review_truth([(1, "REJECT", "2026-11-30T01:30:00Z",
                                ["f1"])])
        retire = {"orchestration_id": "orch_1", "node_key": "u",
                  "effect": {"retired_with": ["r"]}}
        rows = [("orchestration_runs", ("orch_1", "2026-11-30T00:00:00Z",
                                        "2026-11-30T05:00:00Z")),
                ("orchestration_nodes", ("n_u", "", "TASK_CONTRACT",
                                         "RESEARCH", "CANCELLED")),
                ("proposals", ("p_ret", "RETIRE_UNIT", "APPLIED", "obj_1",
                               "n_u", None, json.dumps(retire),
                               "2026-11-30T04:00:00Z")),
                ("proposals", ("p_ref", "REVISE_UNIT", "REJECTED", "obj_1",
                               "n_u", "budget: max_contracts 18 reached",
                               "{}", "2026-11-30T03:00:00Z")),
                ("proposals", ("p_old", "REVISE_UNIT", "REJECTED", "obj_1",
                               "n_u", "budget: an earlier run's", "{}",
                               "2026-11-29T23:00:00Z"))]
        if record is not None:
            rows.append(("meta", ("outcome:orch_1", json.dumps(record))))
        with tempfile.TemporaryDirectory() as tmp:
            plan = _FrozenPlan(tmp, rows)
            try:
                return verify.fulfillment_items(truth, plan.snap)
            finally:
                plan.close()

    RECORD = {"lifecycle": "COMPLETED", "fulfillment": "LIMIT_EXHAUSTED",
              "basis": {"retired": ["u", "r"], "rejected": ["u"],
                        "unreviewed": [], "no_command_units": [],
                        "refused_for_budget": [{"proposal_id": "p_ref"}]}}

    def test_a_record_the_verifier_derives_passes(self):
        (item,) = self._items(self.RECORD)
        self.assertEqual(item[2], "PASS", item)
        self.assertEqual(item[3]["refused_for_budget"], ["p_ref"])

    def test_a_completed_run_without_a_record_fails(self):
        (item,) = self._items(None)
        self.assertEqual(item[2], "FAIL")
        self.assertEqual(item[3]["problems"], ["no fulfillment record"])
        self.assertEqual(item[3]["derived"], "LIMIT_EXHAUSTED")

    def test_a_record_claiming_fulfillment_fails(self):
        (item,) = self._items(dict(self.RECORD, fulfillment="FULFILLED"))
        self.assertEqual(item[2], "FAIL")
        self.assertIn("stated FULFILLED, derived LIMIT_EXHAUSTED",
                      item[3]["problems"])


class _EndStateSnap:
    """What end_state_items reads of a snapshot: the driver lease and the
    run rows."""

    def __init__(self, lease=None, runs=None):
        self.lease, self.runs = lease, runs or {}

    def one(self, sql, args=()):
        return self.lease

    def by_key(self, table, key):
        return self.runs.get(key.get("orchestration_id"))


class EndStateTests(unittest.TestCase):
    """D-TF-79: a run whose units are all done or retired, with nothing in
    flight and no driver, has been completed by an end state."""

    def _truth(self, status, node_states, session_state="EVIDENCE_COMPLETE"):
        nodes = [{"status": s, "bindings": [{
            "sequence_id": "sq_%d" % i, "superseded_utc": None,
            "bound_utc": "2026-12-01T01:0%dZ" % i}]}
            for i, s in enumerate(node_states)]
        return {"orchestration.json": {"runs": [{
            "orchestration_id": "run_1", "status": status, "nodes": nodes,
            "source": {"primary_key": {"orchestration_id": "run_1"}}}]},
            "sessions.json": {"sessions": [{"sequence_id": "sq_0",
                                            "state": session_state}]}}

    def _items(self, truth, snap=None):
        return verify.end_state_items(
            truth, {"intelligence.db": snap or _EndStateSnap()})

    def test_a_done_run_left_active_with_nothing_in_flight_fails(self):
        items = self._items(self._truth("ACTIVE", ["COMPLETED", "CANCELLED"]))
        self.assertEqual([i[2] for i in items], ["FAIL"])
        self.assertEqual(items[0][0], "2026-12-01T01:01Z")

    def test_a_completed_run_passes_dated_by_its_completion(self):
        snap = _EndStateSnap(runs={"run_1": {
            "completed_utc": "2026-12-01T09:00:00Z"}})
        items = self._items(self._truth("COMPLETED", ["COMPLETED"]), snap)
        self.assertEqual(items[0][:3],
                         ("2026-12-01T09:00:00Z", "run_1", "PASS"))

    def test_a_session_in_flight_or_a_held_lease_leaves_it_open(self):
        self.assertEqual(self._items(self._truth(
            "ACTIVE", ["COMPLETED"], "RUNNING"))[0][2], "OPEN")
        self.assertEqual(self._items(self._truth(
            "ACTIVE", ["COMPLETED"]), _EndStateSnap(lease={"holder": "x"}))[
                0][2], "OPEN")

    def test_a_run_with_a_unit_still_to_do_is_not_read(self):
        self.assertEqual(self._items(self._truth(
            "ACTIVE", ["COMPLETED", "PENDING"])), [])


class ScanLifecycleTests(unittest.TestCase):
    """D-TF-76 (B26): the verifier's reading of the scans the driver's
    --verify supervisor requested."""

    CODE = {"revision": "a" * 40, "tree": "b" * 40}

    def _items(self, requests, index):
        with tempfile.TemporaryDirectory() as tmp:
            for name, request in requests.items():
                os.makedirs(os.path.join(tmp, name))
                with open(os.path.join(tmp, name, "request.json"), "w",
                          encoding="utf-8") as fh:
                    json.dump(request, fh)
            with open(os.path.join(tmp, "index.jsonl"), "w",
                      encoding="utf-8") as fh:
                for entry in index:
                    fh.write(json.dumps(entry) + "\n")
            return {i[1]: i for i in verify.scan_lifecycle_items(tmp)}

    def _request(self, reason, ending=None, previous=None, **extra):
        request = {"requested_by": "intelligence.scan_supervisor",
                   "reason": reason, "ending": ending, "code": self.CODE,
                   "previous": previous or {"scan_id": None,
                                            "generation_id": None},
                   "requested_utc": "2026-11-30T00:00:00Z"}
        request.update(extra)
        return request

    def test_a_run_from_start_to_end_passes(self):
        items = self._items({
            "s1": self._request("start"),
            "s2": self._request("end", ending="stable", previous={
                "scan_id": "s1", "generation_id": "gen:1"})},
            [{"scan_id": "s1", "generation_id": "gen:1"},
             {"scan_id": "s2", "generation_id": "gen:2"}])
        self.assertEqual([items["s1"][2], items["s2"][2]], ["PASS", "PASS"])

    def test_an_end_scan_without_its_ending_fails(self):
        items = self._items({"s1": self._request("end")}, [])
        self.assertIn("an ending belongs to the end scan alone",
                      items["s1"][3]["problems"])

    def test_a_previous_generation_the_index_does_not_hold_fails(self):
        items = self._items({"s2": self._request("boundary", previous={
            "scan_id": "s1", "generation_id": "gen:other"})},
            [{"scan_id": "s1", "generation_id": "gen:1"},
             {"scan_id": "s2", "generation_id": "gen:2"}])
        self.assertEqual(items["s2"][2], "FAIL")

    def test_code_without_its_tree_fails_and_hand_scans_are_not_read(self):
        items = self._items({
            "s1": self._request("start", code={"revision": "a" * 40}),
            "hand": dict(self._request("start"), requested_by="run.py")}, [])
        self.assertEqual(items["s1"][3]["problems"], ["no commit or tree"])
        self.assertNotIn("hand", items)


class _Facts:
    """A generation that holds only the facts the package's Objective
    reads: one objective, one run."""

    def __init__(self, nodes, decisions, sequences):
        self.facts = {
            "objectives.json": {"objectives": [
                {"objective_id": "obj-1", "sequences": []}]},
            "orchestration.json": {"runs": [
                {"objective_id": "obj-1", "nodes": nodes,
                 "decisions": decisions}]},
            "sequences.json": {"sequences": sequences},
            "sessions.json": {"sessions": []},
            "staging.json": {"stagings": []},
            "reviews.json": {"reviews": []}}


class RevisedUnitTests(unittest.TestCase):
    """The proof package's revision documents are about one unit: a node a
    decision names that another node reviews. The B26 production run's
    decisions named four nodes (three investigators retried after an
    interpreter halt, then the synthesis revised after its review); the
    package took the first node named, which nothing reviews, and its
    revision, review and citation documents came out empty."""

    @staticmethod
    def _node(key, sequences):
        return {"node_id": "nd_" + key, "node_key": key,
                "bindings": [{"sequence_id": s, "binding_ordinal": n}
                             for n, s in enumerate(sequences, 1)]}

    @staticmethod
    def _decision(key, when):
        return {"origin_id": "nd_" + key, "created_utc": when}

    def _objective(self, decisions, reviews=("sq_syn1",)):
        nodes = [self._node("search", ["sq_s1", "sq_s2"]),
                 self._node("synthesis", ["sq_syn1", "sq_syn2"]),
                 self._node("review", ["sq_r1"])]
        sequences = [{"sequence_id": s, "record_hash": "h_" + s, "record": {}}
                     for s in ("sq_s1", "sq_s2", "sq_syn1", "sq_syn2")]
        sequences.append({"sequence_id": "sq_r1", "record_hash": "h_sq_r1",
                          "record": {"review_of": ["h_" + s
                                                   for s in reviews]}})
        return producer.Objective(_Facts(nodes, decisions, sequences),
                                  "obj-1")

    def test_the_unit_is_the_reviewed_node_a_decision_names(self):
        o = self._objective([
            self._decision("search", "2026-11-30T13:47:36Z"),
            self._decision("synthesis", "2026-12-01T01:06:36Z")])
        self.assertEqual(o.unit["node_key"], "synthesis")
        self.assertEqual(o.reviewer["node_key"], "review")
        self.assertEqual(o.units_named, ["search", "synthesis"])

    def test_with_several_reviewed_nodes_it_is_the_newest_decisions(self):
        o = self._objective([
            self._decision("synthesis", "2026-11-30T13:47:36Z"),
            self._decision("search", "2026-12-01T01:06:36Z")],
            reviews=("sq_syn1", "sq_s2"))
        self.assertEqual(o.unit["node_key"], "search")
        self.assertEqual(o.reviewer["node_key"], "review")

    def test_with_no_reviewed_node_named_it_is_the_first_named(self):
        o = self._objective([
            self._decision("search", "2026-11-30T13:47:36Z")])
        self.assertEqual(o.unit["node_key"], "search")
        self.assertIsNone(o.reviewer)

    def test_with_no_decision_there_is_no_unit(self):
        o = self._objective([])
        self.assertIsNone(o.unit)
        self.assertIsNone(o.reviewer)
        self.assertEqual(o.units_named, [])


class _PackageFiles:
    """The validator's reading of the files a package carries."""

    package_bytes = validator.Sources.package_bytes

    def __init__(self, folder):
        self.package = folder


class RegressionRecordTests(unittest.TestCase):
    """The package reads a regression run from its own log; the validator
    reads the log again."""

    LOG = ("2026-11-30T00:05:00Z\n" + "a" * 40 + "\n" + "b" * 40 + "\n"
           "Python 3.8.10 (tags/v3.8.10:3d8993a, May  3 2021) [MSC v.1928]\n"
           "...F.F\n"
           "FAILED test_x.py::T::test_known\n"
           "FAILED test_x.py::T::test_new\n"
           "2 failed, 3 passed, 1 warning in 12.50s (0:00:12)\n")

    def test_a_new_failure_is_named_and_the_log_read_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            log, known, out = (os.path.join(tmp, n) for n in (
                "b0123.output", "known.txt", "package"))
            os.makedirs(out)
            with open(log, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(self.LOG)
            with open(known, "w", encoding="utf-8", newline="\n") as fh:
                fh.write("test_x.py::T::test_known\n")
            record = producer.regression_record(
                "regression-x.log=" + log, None, known, out)
            self.assertEqual(record["log"]["file"], "regression-x.log")
            self.assertEqual((record["commit"], record["tree"]),
                             ("a" * 40, "b" * 40))
            self.assertEqual(record["counts"], {"failed": 2, "passed": 3})
            self.assertEqual(record["elapsed_seconds"], 12.5)
            self.assertEqual(record["new_failures"],
                             ["test_x.py::T::test_new"])
            self.assertEqual(record["verdict"], "FAIL")
            files = _PackageFiles(out)
            fails = validator.Fails()
            validator.check_regression(
                {"regression_summary.json": {"runs": [record]}}, files, fails)
            self.assertEqual(fails.items, [])
            record["failed"].pop()
            validator.check_regression(
                {"regression_summary.json": {"runs": [record]}}, files, fails)
            self.assertIn("DERIVATION_MISMATCH", fails.codes())


class RequirementFileTests(unittest.TestCase):

    KNOWN = {"CONTRACT_MARK", "TERMINAL_CLAIM", "TERMINAL_EXACT_PATH",
             "REVISION_SELECTION", "INPUTS_AS_ACCEPTED", "INPUTS_READ",
             "CORRECTIONS_CARRIED", "STAGED_PARTS", "NOTE_MARK",
             "RESULT_NAMES_NO_REVIEW", "GATE_COVERAGE", "SESSION_IDENTITY",
             "REVIEW_JUDGMENT", "ARTIFACT_IN_STORE", "CORRECTIONS_LEDGER",
             "FULFILLMENT_RECORDED", "SCAN_LIFECYCLE", "END_STATE_CONVERGED"}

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
                        "decision_created", "run_completed",
                        "scan_requested"))


if __name__ == "__main__":
    unittest.main()
