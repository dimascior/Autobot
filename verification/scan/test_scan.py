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

import contextlib
import hashlib
import importlib.util
import io
import itertools
import json
import os
import sqlite3
import sys
import tempfile
import unittest

from autobot.autoswarm_transport import AutoSwarmTransport
from intelligence import (closure, findings, outcomes, problems, routing,
                          runtime, taskforce)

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
auditor = _load("audit")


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


class RouteIdentityTests(unittest.TestCase):
    """D-TF-77: CONFIGURED, ASSIGNED and DELIVERED are one text, and the
    session's first governed command is EFFECTIVE."""

    SHA = "sha256:" + "c" * 64

    def _ri(self, result="DELIVERED", staged=None):
        return {"route": "luna-6-max", "result": result,
                "staged": [staged or self.SHA, 9033],
                "delivered": [[3, "sha256:" + "d" * 64, 0,
                               "sha256:" + "e" * 64, 9100]]
                if result == "DELIVERED" else []}

    def _session(self, decisions):
        return {"created_utc": "2026-12-02T10:00:00Z",
                "gate": {"admitted": [[i, v, "sha256:" + "f" * 64]
                                      for i, v in decisions]}}

    def _configured(self, sha=None):
        return {"luna-6-max": {"sha256": sha or self.SHA,
                               "characters": 9033}}

    def test_one_text_and_an_admitted_first_command_pass(self):
        verdict, notes = verify.route_identity(
            self._session([("t1", "ALLOW")]), self._ri(), self._configured())
        self.assertEqual(verdict, "PASS")
        self.assertTrue(notes["effective"]["protocol_followed"])
        self.assertEqual(notes["delivered"], ["sha256:" + "e" * 64])

    def test_refusals_before_the_first_admitted_command_are_counted(self):
        verdict, notes = verify.route_identity(
            self._session([("t1", "DENY"), ("t2", "DENY"), ("t3", "ALLOW")]),
            self._ri(), self._configured())
        self.assertEqual(verdict, "PASS")
        self.assertEqual(notes["effective"]["refusals_before_admitted"], 2)
        self.assertFalse(notes["effective"]["protocol_followed"])
        self.assertEqual(notes["effective"]["first_admitted"], "t3")

    def test_a_configured_text_other_than_the_assigned_one_fails(self):
        self.assertEqual(verify.route_identity(
            self._session([("t1", "ALLOW")]), self._ri(),
            self._configured("sha256:" + "0" * 64))[0], "FAIL")

    def test_an_undelivered_or_misfilled_text_fails(self):
        for result in ("MISSING", "MISFILLED"):
            self.assertEqual(verify.route_identity(
                self._session([("t1", "ALLOW")]), self._ri(result),
                self._configured())[0], "FAIL")

    def test_no_command_admitted_fails_and_none_tried_stays_open(self):
        self.assertEqual(verify.route_identity(
            self._session([("t1", "DENY")]), self._ri(),
            self._configured())[0], "FAIL")
        self.assertEqual(verify.route_identity(
            self._session([]), self._ri(), self._configured())[0], "OPEN")

    def test_without_a_launch_identity_it_stays_open(self):
        self.assertEqual(verify.route_identity(
            self._session([("t1", "ALLOW")]), self._ri(), None)[0], "OPEN")

    def test_a_route_that_stages_nothing_is_not_judged(self):
        self.assertEqual(verify.route_identity(
            self._session([]), self._ri("NOT_STAGED"), None),
            ("NOT_APPLICABLE", None))

    def test_the_launch_covering_the_session_is_the_newest_before_it(self):
        truth = {"launches.json": {"launches": [
            {"launch_id": "l1", "started_utc": "2026-12-02T09:00:00Z",
             "configuration": {"routes": {"luna-6-max": {"sha256": "a"}}}},
            {"launch_id": "l2", "started_utc": "2026-12-02T09:30:00Z",
             "configuration": {"routes": {"luna-6-max": {"sha256": "b"}}}},
            {"launch_id": "l3", "started_utc": "2026-12-02T11:00:00Z",
             "configuration": {"routes": {"luna-6-max": {"sha256": "c"}}}}]}}
        self.assertEqual(verify.configured_routes(
            truth, {"created_utc": "2026-12-02T10:00:00Z"}),
            {"luna-6-max": {"sha256": "b"}})
        self.assertIsNone(verify.configured_routes(
            {}, {"created_utc": "2026-12-02T10:00:00Z"}))


class OwnGateIdTests(unittest.TestCase):
    """D-TF-99: no id of a session's gates is another session's."""

    USED = ("HELIOS/1 DENY GATE_REJECTED\n" + json.dumps({
        "code": "GATE_REJECTED",
        "message": "GATE REJECTED: closest gate x.gate.json matched sha256"
                   " but failed validation:\n- correlation_id already used:"
                   " '20261203-review-001' has evidence in"
                   " 20261203-20261203-review-001.result.json.",
        "reject_reasons": ["correlation_id already used:"
                           " '20261203-review-001' has evidence in"
                           " 20261203-20261203-review-001.result.json. Give"
                           " this gate a new correlation_id.",
                           "expires_utc is in the past"]}))
    # As the gate wrote it: the quotes escaped inside the JSON.
    ESCAPED = USED.replace("'", "\\u0027")
    REASONS = (
        (USED, {"20261203-review-001"}),
        (ESCAPED, {"20261203-review-001"}),
        ("GATE REJECTED: closest gate y matched sha256 but failed"
         " validation:\n- correlation_id already used: '20261201-unit-004'"
         " has evidence in 20261201-unit-004.result.json\n- expired",
         {"20261201-unit-004"}),
        ("GATE REQUIRED\n  Tier : 1", set()), ("", set()), (None, set()))

    def test_both_tools_read_the_refused_ids_alike(self):
        for reason, want in self.REASONS:
            with self.subTest((reason or "")[:40]):
                self.assertEqual(
                    set(extract.REUSED_ID.findall(reason or "")), want)
                self.assertEqual(verify.ids_refused_as_used(reason), want)

    def _session(self, attempt, admitted=(), reused=(), decisions=1,
                 fills=None):
        return {"attempt_id": attempt, "gate": {
            "admitted": [["t", "ALLOW", "sha256:a"]] * decisions,
            "ids": {"admitted": list(admitted), "reused": list(reused)}},
            "route_instructions": {"fills": fills}}

    def _judge(self, *sessions):
        owners = verify.gate_id_owners({"sessions.json": {
            "sessions": list(sessions)}})
        return [verify.own_gate_ids(s, owners)[0] for s in sessions]

    def test_ids_of_its_own_pass(self):
        self.assertEqual(self._judge(
            self._session("at_1", ["autobot-wt-a-001"]),
            self._session("at_2", ["autobot-wt-b-001"])), ["PASS", "PASS"])

    def test_an_id_another_session_used_fails_the_later_session(self):
        # The proof's reviewers: refused "20261203-review-001", which an
        # earlier reviewer's gates had.
        self.assertEqual(self._judge(
            self._session("at_1", ["20261203-review-001"]),
            self._session("at_2", [], ["20261203-review-001"])),
            ["PASS", "FAIL"])

    def test_an_id_two_sessions_had_admitted_fails_both(self):
        self.assertEqual(self._judge(
            self._session("at_1", ["x-001"]),
            self._session("at_2", ["x-001"])), ["FAIL", "FAIL"])

    def test_its_own_id_used_twice_is_no_collision(self):
        self.assertEqual(self._judge(
            self._session("at_1", ["x-001"], ["x-001"])), ["PASS"])

    def test_a_session_with_no_decision_is_not_judged(self):
        self.assertEqual(self._judge(self._session("at_1", decisions=0)),
                         ["NOT_APPLICABLE"])

    def test_the_filled_beginning_must_be_the_sessions_own_worktree(self):
        workspace = "C:\\ws\\autobot-wt-own"
        for given, want in (("autobot-wt-own", "PASS"),
                            ("autobot-wt-other", "FAIL")):
            self.assertEqual(self._judge(self._session(
                "at_1", ["%s-001" % given],
                fills={"{workspace}": workspace, "{gate_ids}": given})),
                [want])

    def test_the_transport_fills_the_worktrees_name(self):
        from autobot.autoswarm_transport import AutoSwarmTransport
        self.assertIn("{gate_ids}", AutoSwarmTransport.SESSION_PLACEHOLDERS)

    def test_a_fault_feeds_the_check(self):
        at = verify.FAULT_FEEDS.index("OWN_GATE_IDS")
        _title, expected, doc, plant = verify.FAULTS[at]
        facts = {"sessions": [self._session("at_1", [], ["x-001"])]}
        plant(facts)
        self.assertEqual((expected, doc), ("FACT_MISMATCH", "sessions.json"))
        self.assertEqual(facts["sessions"][0]["gate"]["ids"]["reused"], [])


class DeclaredPartsTests(unittest.TestCase):
    """PROP-36 (D-TF-78): both tools read a part's mark as Autobot does,
    state the same chain from the same records, and the verifier's
    PART_CHAIN holds it."""

    P1, P2 = "pt_" + "a1" * 16, "pt_" + "b2" * 16

    def test_both_tools_read_part_marks_as_autobot_does(self):
        from intelligence import parts
        texts = ("AUTOBOT_PART %s DONE\nAUTOBOT_PART %s NOT_DONE: no source\n"
                 % (self.P1, self.P2),
                 "- `AUTOBOT_PART %s DONE`\n**AUTOBOT_PART %s NOT_DONE**"
                 % (self.P1, self.P2),
                 "AUTOBOT_PART %s DONEX\nAUTOBOT_PART %s NOT_DONE because"
                 % (self.P1, self.P2),
                 "AUTOBOT_PART %s NOT_DONE\nAUTOBOT_PART %s DONE: later"
                 % (self.P1, self.P1), "")
        for text in texts:
            want = parts.part_marks(text)
            for pid in (self.P1, self.P2):
                with self.subTest(text=text[:40], part=pid):
                    expected = (want.get(pid) or {}).get("mark")
                    data = text.encode("utf-8")
                    self.assertEqual(extract.part_mark(data, pid), expected)
                    self.assertEqual(verify.mark_of_part(data, pid), expected)

    def _fixture(self, shown_p2="missing"):
        """One unit with two declared parts, bound, assigned, run,
        accepted, and shown to one consumer."""
        from intelligence import parts
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(
            tmp, ignore_errors=True))
        result = ("result\nAUTOBOT_PART %s DONE\nAUTOBOT_PART %s NOT_DONE:"
                  " not reached\n" % (self.P1, self.P2)).encode("utf-8")
        address = "sha256:" + hashlib.sha256(result).hexdigest()
        objects = os.path.join(tmp, "store", "objects", address[7:9])
        os.makedirs(objects)
        with open(os.path.join(objects, address[7:]), "wb") as fh:
            fh.write(result)
        intel = sqlite3.connect(os.path.join(tmp, "intelligence.db"))
        for ddl in parts.DDL:
            intel.execute(ddl)
        intel.executescript(
            "CREATE TABLE orchestration_reasoning (orchestration_cycle_id"
            " INTEGER PRIMARY KEY, input_digest TEXT, application_results"
            " TEXT);"
            "CREATE TABLE project_assignments (assignment_id TEXT PRIMARY"
            " KEY, sequence_id TEXT, attempt_id TEXT, execution TEXT);"
            "CREATE TABLE orchestration_authority_bindings (binding_id TEXT"
            " PRIMARY KEY, node_id TEXT, binding_ordinal INTEGER,"
            " sequence_id TEXT, bound_utc TEXT);")
        intel.execute("INSERT INTO orchestration_reasoning VALUES (1,"
                      " 'dig_1', ?)", (json.dumps([{
                          "decision_id": "orc_1", "class": "CREATE_NODE",
                          "status": "CREATED",
                          "parts": [self.P1, self.P2]}]),))
        for n, pid in enumerate((self.P1, self.P2), 1):
            body = {"depends_on": [], "purpose": "item %d" % n}
            intel.execute(
                "INSERT INTO work_parts (part_id, orchestration_id,"
                " objective_id, node_id, node_key, name, ordinal,"
                " definition, definition_sha256, status,"
                " created_by_decision, created_by_reasoning, created_utc,"
                " updated_utc) VALUES (?, 'run_1', 'obj_1', 'nd_1',"
                " 'catalog', ?, ?, ?, ?, 'ACTIVE', 'orc_1', 'dig_1', 't0',"
                " 't0')", (pid, "item-%d" % n, n,
                           json.dumps(body, sort_keys=True),
                           "sha256:" + hashlib.sha256(json.dumps(
                               body, sort_keys=True, separators=(",", ":"))
                               .encode("utf-8")).hexdigest()))
            for event, binding, assignment in (
                    ("DECLARED", None, None), ("BOUND", "ob_1", None),
                    ("ASSIGNED", None, "asg_1")):
                intel.execute(
                    "INSERT INTO work_part_events (part_id, event,"
                    " decision_id, binding_id, sequence_id, assignment_id,"
                    " recorded_utc) VALUES (?, ?, ?, ?, ?, ?, 't1')",
                    (pid, event, "orc_1" if event == "DECLARED" else None,
                     binding, None if event == "DECLARED" else "sq_1",
                     assignment))
        intel.execute("INSERT INTO orchestration_authority_bindings VALUES"
                      " ('ob_1', 'nd_1', 1, 'sq_1', 't1')")
        intel.execute("INSERT INTO project_assignments VALUES ('asg_1',"
                      " 'sq_1', 'at_1', ?)", (json.dumps(
                          {"declared_parts": [self.P1, self.P2]}),))
        intel.execute("INSERT INTO project_assignments VALUES ('asg_2',"
                      " 'sq_2', 'at_2', ?)", (json.dumps({"parts_view": {
                          "units": [{"unit": "catalog", "sequence_id": "sq_1",
                                     "accepted": [self.P1] + (
                                         [self.P2] if shown_p2 == "accepted"
                                         else []),
                                     "missing": [self.P2]
                                     if shown_p2 == "missing" else [],
                                     "retired": [], "replaced": []}]}}),))
        intel.commit()
        intel.close()
        auth = sqlite3.connect(os.path.join(tmp, "autobot.db"))
        auth.executescript(
            "CREATE TABLE sequences (sequence_id TEXT PRIMARY KEY, state"
            " TEXT); CREATE TABLE attempts (attempt_id TEXT PRIMARY KEY,"
            " sequence_id TEXT, created_utc TEXT); CREATE TABLE"
            " attempt_artifacts (admission_id TEXT PRIMARY KEY, attempt_id"
            " TEXT, content_sha256 TEXT, admitted_utc TEXT);")
        auth.execute("INSERT INTO sequences VALUES ('sq_1', 'COMPLETED')")
        auth.execute("INSERT INTO attempts VALUES ('at_1', 'sq_1', 't2')")
        auth.execute("INSERT INTO attempt_artifacts VALUES ('ad_1', 'at_1',"
                     " ?, 't3')", (address,))
        auth.commit()
        auth.close()
        paths = {n: os.path.join(tmp, n) for n in extract.DATABASES}
        conns = {n: extract.open_snapshot(p) for n, p in paths.items()}
        for c in conns.values():
            self.addCleanup(c.close)
        stated = extract.Ledger(conns, extract.Rows(conns), extract.Store(
            os.path.join(tmp, "store")), tmp, None, {}).parts()
        snaps = {n: verify.Snapshot(p) for n, p in paths.items()}
        for s in snaps.values():
            self.addCleanup(s.conn.close)
        derived = verify.Derivation(snaps, verify.Store(
            os.path.join(tmp, "store")), tmp, None, {}).parts()
        return stated, derived

    def test_both_tools_state_the_same_chain_and_it_holds(self):
        stated, derived = self._fixture()
        out = []
        verify.diff(stated, derived, "parts.json", out)
        self.assertEqual(out, [])
        self.assertEqual(len(stated["parts"]), 2)
        checks = verify.part_checks({"parts.json": derived})
        self.assertEqual([c["checks"]["PART_CHAIN"] for c in checks],
                         ["PASS", "PASS"], checks)

    def test_a_consumer_shown_an_unproduced_part_accepted_fails(self):
        stated, derived = self._fixture(shown_p2="accepted")
        checks = {c["part_id"]: c for c in verify.part_checks(
            {"parts.json": derived})}
        self.assertEqual(checks[self.P1]["checks"]["PART_CHAIN"], "PASS")
        self.assertEqual(checks[self.P2]["checks"]["PART_CHAIN"], "FAIL")
        self.assertIn("does not mark it done", checks[self.P2]["problems"][0])

    def test_each_planted_parts_fault_differs_from_the_derivation(self):
        stated, derived = self._fixture()
        plants = [f for f in verify.FAULTS if f[2] == "parts.json"]
        self.assertEqual(len(plants), 4)
        for title, expected, _doc, plant in plants:
            with self.subTest(title):
                doc = json.loads(json.dumps(stated))
                plant(doc)
                out = []
                verify.diff(doc, derived, "parts.json", out)
                self.assertTrue(out, title)
                self.assertEqual(expected, "FACT_MISMATCH")


class LaunchIdentityTests(unittest.TestCase):
    """D-TF-80: a launch's recorded identities, read by both tools from the
    record the runtime writes, and re-derived from the configuration bytes
    the store holds; and the generations a scan names."""

    TEXT = "Read .autobot/GATE.md first.\r\nEvery command needs its gate.\n"
    CONFIG = {"authority": {"data_dir": "."},
              "routing": {"default": "luna", "routes": {
                  "luna": {"agent": "codex", "model": "gpt-6-luna",
                           "effort": "max",
                           "developer_instructions": TEXT},
                  "opus": {"agent": "claude", "model": "opus"}}}}

    def _fixture(self, routes=None, drop_object=False):
        from autobot import Store as AuthorityStore
        from intelligence import launch_identity
        from intelligence.planstore import PlanStore
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(
            tmp, ignore_errors=True))
        plan = PlanStore(os.path.join(tmp, "intelligence.db"))
        store = AuthorityStore(os.path.join(tmp, "store"))
        policy = routing.RoutingPolicy.from_config(self.CONFIG["routing"])
        identity, data = launch_identity.configuration(
            tmp, self.CONFIG, policy.instructions() if routes is None
            else routes)
        code = {"root": ROOT, "revision": "a" * 40, "tree": "b" * 40,
                "dirty": [], "diff_sha256": "sha256:" + "c" * 64}
        self.launch = launch_identity.record(
            plan, store, "2026-12-01T08:00:00Z", code,
            launch_identity.data_root(tmp, os.path.join(tmp, "autobot.db"),
                                      os.path.join(tmp, "intelligence.db"),
                                      store.root),
            identity, data, launch_identity.requirement_set(ROOT),
            command="engineer")
        plan.close()
        if drop_object:
            os.remove(os.path.join(tmp, "store", "objects",
                                   identity["effective_sha256"][7:9],
                                   identity["effective_sha256"][7:]))
        sqlite3.connect(os.path.join(tmp, "autobot.db")).close()
        paths = {n: os.path.join(tmp, n) for n in extract.DATABASES}
        conns = {n: extract.open_snapshot(p) for n, p in paths.items()}
        for c in conns.values():
            self.addCleanup(c.close)
        stated = extract.Ledger(conns, extract.Rows(conns), extract.Store(
            os.path.join(tmp, "store")), tmp, None, {}).launches()
        snaps = {n: verify.Snapshot(p) for n, p in paths.items()}
        for s in snaps.values():
            self.addCleanup(s.conn.close)
        derived = verify.Derivation(snaps, verify.Store(
            os.path.join(tmp, "store")), tmp, None, {}).launches()
        return stated, derived, policy

    def test_both_tools_state_the_same_launch_and_it_holds(self):
        stated, derived, _policy = self._fixture()
        out = []
        verify.diff(stated, derived, "launches.json", out)
        self.assertEqual(out, [])
        self.assertEqual(len(derived["launches"]), 1)
        launch = derived["launches"][0]
        self.assertEqual(launch["launch_id"], self.launch["launch_id"])
        self.assertTrue(launch["configuration_holds"])
        self.assertTrue(launch["routing_holds"])
        self.assertTrue(launch["requirements_hold"])
        checks = verify.launch_checks({"launches.json": derived})
        self.assertEqual(checks[0]["checks"]["LAUNCH_IDENTITY"], "PASS",
                         checks)

    def test_the_route_instructions_are_read_again_from_the_stored_bytes(self):
        stated, derived, policy = self._fixture()
        want = policy.instructions()
        self.assertEqual(list(want), ["luna"])
        for doc in (stated, derived):
            self.assertEqual(doc["launches"][0]["routes_from_configuration"],
                             want)
        self.assertEqual(want["luna"]["sha256"], "sha256:" + hashlib.sha256(
            self.TEXT.replace("\r\n", "\n").strip().encode("utf-8"))
            .hexdigest())

    def test_a_route_that_extends_another_is_read_as_the_policy_reads_it(
            self):
        # Work order 7: the browser research route extends the Luna route
        # and appends its own text. Both tools must compose it as the
        # routing policy does, or every launch that records it fails.
        extra = "Search the web.\r\nQuote each source exactly.\n"
        routes = dict(self.CONFIG["routing"]["routes"])
        routes["luna-browser"] = {"extends": "luna",
                                  "developer_instructions_extra": extra}
        self.CONFIG = dict(self.CONFIG, routing=dict(
            self.CONFIG["routing"], routes=routes))
        stated, derived, policy = self._fixture()
        want = policy.instructions()
        self.assertEqual(sorted(want), ["luna", "luna-browser"])
        composed = (self.TEXT.rstrip("\n") + "\n\n" + extra.strip("\n")) \
            .replace("\r\n", "\n").strip()
        self.assertEqual(want["luna-browser"]["sha256"], "sha256:"
                         + hashlib.sha256(composed.encode("utf-8"))
                         .hexdigest())
        for doc in (stated, derived):
            self.assertEqual(doc["launches"][0]["routes_from_configuration"],
                             want)
        out = []
        verify.diff(stated, derived, "launches.json", out)
        self.assertEqual(out, [])
        checks = verify.launch_checks({"launches.json": derived})
        self.assertEqual(checks[0]["checks"]["LAUNCH_IDENTITY"], "PASS",
                         checks)

    def test_recorded_route_instructions_not_the_configurations_fail(self):
        routes = {"luna": {"provider": "codex", "characters": 3,
                           "sha256": "sha256:" + "d" * 64}}
        _stated, derived, _policy = self._fixture(routes=routes)
        checks = verify.launch_checks({"launches.json": derived})
        self.assertEqual(checks[0]["checks"]["LAUNCH_IDENTITY"], "FAIL")
        self.assertIn("route instructions", checks[0]["problems"][0])

    def test_a_configuration_missing_from_the_store_fails(self):
        stated, derived, _policy = self._fixture(drop_object=True)
        out = []
        verify.diff(stated, derived, "launches.json", out)
        self.assertEqual(out, [])
        checks = verify.launch_checks({"launches.json": derived})
        self.assertEqual(checks[0]["checks"]["LAUNCH_IDENTITY"], "FAIL")
        self.assertIn("not in the store", checks[0]["problems"][0])

    def test_the_requirement_set_is_computed_alike_by_all_three(self):
        from intelligence import launch_identity
        folder = os.path.join(ROOT, ".verification", "requirements")
        mine = launch_identity.requirement_set(ROOT)
        theirs = extract.requirement_set(folder)
        own = verify.requirement_files(folder)
        self.assertTrue(mine["files"])
        self.assertEqual(theirs["files"], mine["files"])
        self.assertEqual(own["files"], mine["files"])
        self.assertEqual({theirs["set_sha256"], own["set_sha256"]},
                         {mine["set_sha256"]})
        self.assertEqual(os.path.normcase(extract.requirement_root(folder)),
                         os.path.normcase(os.path.normpath(ROOT)))

    def test_each_planted_launch_fault_differs_from_the_derivation(self):
        stated, derived, _policy = self._fixture()
        plants = [f for f in verify.FAULTS if f[2] == "launches.json"]
        self.assertEqual(len(plants), 3)
        for title, expected, _doc, plant in plants:
            with self.subTest(title):
                doc = json.loads(json.dumps(stated))
                plant(doc)
                out = []
                verify.diff(doc, derived, "launches.json", out)
                self.assertTrue(out, title)
                self.assertEqual(expected, "FACT_MISMATCH")

    def _generation(self, derived, data_root):
        folder = os.path.join(ROOT, ".verification", "requirements")
        newest = derived["launches"][-1]
        gen = {"schema": "scan-generation/v2", "data_root": data_root,
               "launch": {"launch_id": newest["launch_id"],
                          "started_utc": newest["started_utc"],
                          "code": {k: newest["code"].get(k) for k in (
                              "revision", "tree", "diff_sha256")}},
               "configuration": {
                   "effective_sha256": newest["configuration"][
                       "effective_sha256"],
                   "routing_sha256": newest["configuration"][
                       "routing_sha256"],
                   "address": newest["configuration_address"],
                   "holds": newest["configuration_holds"]},
               "requirements": dict(extract.requirement_set(folder),
                                    root=ROOT)}
        scan = {"requirements_root": ROOT, "requirements": [
            {"file": ".verification/requirements/" + n, "sha256": s,
             "id": n[:-5]} for n, s in gen["requirements"]["files"]]}
        return gen, {"scan.json": scan}

    def test_the_generation_names_the_newest_launch_and_requirement_set(self):
        _stated, derived, _policy = self._fixture()
        data_root = tempfile.gettempdir()
        gen, docs = self._generation(derived, data_root)
        truth = {"launches.json": derived}
        fails = verify.Failures()
        verify.check_generation_identities(gen, docs, truth, data_root, fails)
        self.assertEqual(fails.items, [])
        for change, where in (
                (lambda g, d: g["requirements"].update(
                    set_sha256="sha256:" + "e" * 64), "requirements"),
                (lambda g, d: d["scan.json"]["requirements"].pop(),
                 "requirements"),
                (lambda g, d: g["configuration"].update(holds=False),
                 "configuration"),
                (lambda g, d: g["launch"]["code"].update(tree="f" * 40),
                 "launch"),
                (lambda g, d: g.update(data_root=ROOT), "data_root")):
            with self.subTest(where):
                g, d = json.loads(json.dumps(gen)), json.loads(json.dumps(
                    docs))
                change(g, d)
                fails = verify.Failures()
                verify.check_generation_identities(g, d, truth, data_root,
                                                   fails)
                self.assertIn("GENERATION_MISMATCH", fails.codes())
                self.assertIn("generation.json:" + where,
                              [i["where"] for i in fails.items])

    def test_the_requirement_list_fault_is_caught(self):
        at = len(verify.FAULTS) - 1
        title, expected, doc, plant = verify.FAULTS[at]
        self.assertEqual((doc, expected, verify.FAULT_FEEDS[at]),
                         ("scan.json", "GENERATION_MISMATCH", "GENERATION"))
        _stated, derived, _policy = self._fixture()
        gen, docs = self._generation(derived, ROOT)
        plant(docs["scan.json"])
        fails = verify.Failures()
        verify.check_generation_identities(gen, docs, {
            "launches.json": derived}, ROOT, fails)
        self.assertIn("GENERATION_MISMATCH", fails.codes(), title)


class EnvironmentTests(unittest.TestCase):
    """D-TF-81: each env_mismatch halt read from the authority's records by
    both tools, the evidence the runtime recorded for it, and the
    Engineer's diagnosis read against it (the B26 run: no evidence, and a
    sandboxed provider named)."""

    PIN = "cpython-3.8.10-windows-x86_64"

    def _fixture(self, evidence=True, note=None, adopted=True,
                 diagnosed=False, launch_pin=None):
        from autobot import Store as AuthorityStore
        from intelligence import environment
        from intelligence.planstore import PlanStore
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(
            tmp, ignore_errors=True))
        store = AuthorityStore(os.path.join(tmp, "store"))
        record = {"acceptance_assertions": {
            "ids_and_environment_constraints": [{
                "assertion_id": "a1", "environment_constraint": {
                    "interpreter": {"implementations": ["cpython"],
                                    "versions": ["3.12.11"]}}}]}}
        capture = {"interpreter": {"implementation": "cpython",
                                   "version": "3.8.10"}}
        rec_addr = store.put(json.dumps(record).encode("utf-8"))
        cap_addr = store.put(json.dumps(capture).encode("utf-8"))
        reg_addr = store.put(json.dumps({
            "verifier_id": "v1", "closure": {
                "kind": "python", "interpreter_id": self.PIN}}).encode(
                    "utf-8"))
        auth = sqlite3.connect(os.path.join(tmp, "autobot.db"))
        auth.executescript(
            "CREATE TABLE transition_journal (seq INTEGER PRIMARY KEY,"
            " entry_hash TEXT, previous_hash TEXT, payload TEXT,"
            " appended_utc TEXT);"
            "CREATE TABLE sequences (sequence_id TEXT PRIMARY KEY, state"
            " TEXT, record_hash TEXT);"
            "CREATE TABLE records (record_hash TEXT PRIMARY KEY,"
            " content_address TEXT);"
            "CREATE TABLE attempts (attempt_id TEXT PRIMARY KEY,"
            " sequence_id TEXT, created_utc TEXT);"
            "CREATE TABLE attempt_environments (admission_id TEXT PRIMARY"
            " KEY, attempt_id TEXT, content_sha256 TEXT, admitted_utc"
            " TEXT);"
            "CREATE TABLE objects (object_id TEXT PRIMARY KEY, kind TEXT,"
            " content_address TEXT, minted_utc TEXT);")
        payload = json.dumps({
            "machine": "sequence", "subject_id": "sq_1", "rule": "t-s12",
            "from_state": "VERIFYING", "to_state": "HALTED",
            "facts": {"reason": "env_mismatch", "version": 4, "fence": 1}},
            sort_keys=True, separators=(",", ":"))
        auth.execute("INSERT INTO transition_journal VALUES (1, 'h1', NULL,"
                     " ?, '2026-11-30T13:50:00Z')", (payload,))
        auth.execute("INSERT INTO sequences VALUES ('sq_1', 'HALTED',"
                     " 'rh_1')")
        auth.execute("INSERT INTO records VALUES ('rh_1', ?)", (rec_addr,))
        auth.execute("INSERT INTO attempts VALUES ('at_1', 'sq_1', 't0')")
        auth.execute("INSERT INTO attempt_environments VALUES ('ad_1',"
                     " 'at_1', ?, 't1')", (cap_addr,))
        auth.execute("INSERT INTO objects VALUES ('ob_1',"
                     " 'VerifierRegistration', ?, 't0')", (reg_addr,))
        auth.commit()
        auth.close()
        plan = PlanStore(os.path.join(tmp, "intelligence.db"))
        if evidence:
            verdict, facts = environment.halt_evidence(
                record, capture, self.PIN, "env_mismatch", [
                    {"interpreter_id": self.PIN}])
            facts.update(sequence_id="sq_1", attempt_id="at_1")
            environment.record(plan, "2026-11-30T13:49:59.000Z",
                               environment.HALT, "at_1", verdict, facts)
            l_verdict, l_facts = environment.launch_check(
                launch_pin or self.PIN, [{"kind": "VerifierRegistration",
                                          "id": "v1",
                                          "interpreter_id": self.PIN}], [])
            environment.record(plan, "2026-11-30T13:47:00.000Z",
                               environment.LAUNCH, "ln_1", l_verdict,
                               l_facts)
            if diagnosed:
                # Work order 4: the runtime's own diagnosis of each.
                environment.record_diagnosis(
                    plan, "2026-11-30T13:50:00.000Z", environment.HALT,
                    "at_1")
                environment.record_diagnosis(
                    plan, "2026-11-30T13:47:01.000Z", environment.LAUNCH,
                    "ln_1")
        plan.close()
        if note is not None:
            # A raw connection: the fixture has no run or node rows for the
            # binding's foreign keys, which PlanStore's own connection checks.
            raw = sqlite3.connect(os.path.join(tmp, "intelligence.db"))
            raw.execute(
                "INSERT INTO orchestration_engineering_bindings"
                " (engineering_request_id, node_id, orchestration_id,"
                " question, resource_context, required_decision_shape,"
                " created_utc, route_metadata, adopted_utc) VALUES"
                " ('er_1', 'nd_1', 'run_1', 'q', ?, 'problem-diagnosis/v1',"
                " 't2', ?, ?)",
                (json.dumps({"kind": "verification", "sequence_id": "sq_1"}),
                 json.dumps({"verdict": "INSTRUCTION", "note": note}),
                 "2026-11-30T13:51:00Z" if adopted else None))
            raw.commit()
            raw.close()
        paths = {n: os.path.join(tmp, n) for n in extract.DATABASES}
        conns = {n: extract.open_snapshot(p) for n, p in paths.items()}
        for c in conns.values():
            self.addCleanup(c.close)
        stated = extract.Ledger(conns, extract.Rows(conns), extract.Store(
            os.path.join(tmp, "store")), tmp, None, {}).environment()
        snaps = {n: verify.Snapshot(p) for n, p in paths.items()}
        for s in snaps.values():
            self.addCleanup(s.conn.close)
        derived = verify.Derivation(snaps, verify.Store(
            os.path.join(tmp, "store")), tmp, None, {}).environment()
        return stated, derived

    def _checks(self, derived):
        return {(c["kind"], c["subject"]): c for c in
                verify.environment_checks({"environment.json": derived})}

    def test_the_b26_case_fails_both_readings(self):
        stated, derived = self._fixture(
            evidence=False, note="the sandboxed provider could not reach"
                                 " the local environment")
        out = []
        verify.diff(stated, derived, "environment.json", out)
        self.assertEqual(out, [])
        halt = derived["halts"][0]
        self.assertEqual(halt["verdict"], "INTERPRETER_MISMATCH")
        self.assertEqual(halt["captured"]["version"], "3.8.10")
        c = self._checks(derived)[("HALT", "sq_1")]
        self.assertEqual(c["checks"], {"ENVIRONMENT_EVIDENCE": "FAIL",
                                       "ENVIRONMENT_DIAGNOSIS": "FAIL"})
        self.assertIn("contradicts", c["problems"][-1])

    def test_recorded_evidence_and_a_diagnosis_naming_it_pass(self):
        stated, derived = self._fixture(
            note="the contract requires interpreter 3.12.11; the driver"
                 " ran 3.8.10")
        out = []
        verify.diff(stated, derived, "environment.json", out)
        self.assertEqual(out, [])
        checks = self._checks(derived)
        self.assertEqual(checks[("HALT", "sq_1")]["checks"], {
            "ENVIRONMENT_EVIDENCE": "PASS",
            "ENVIRONMENT_DIAGNOSIS": "PASS"})
        # Work order 4: a launch the runtime recorded no diagnosis of has
        # no diagnosis claim to read.
        self.assertEqual(checks[("LAUNCH", "ln_1")]["checks"],
                         {"ENVIRONMENT_EVIDENCE": "PASS",
                          "ENVIRONMENT_DIAGNOSIS": "OPEN"})
        self.assertEqual(derived["closure_pins"], [self.PIN])

    def test_a_diagnosis_not_yet_adopted_leaves_it_open(self):
        _stated, derived = self._fixture(note="pending", adopted=False)
        self.assertEqual(self._checks(derived)[("HALT", "sq_1")]["checks"][
            "ENVIRONMENT_DIAGNOSIS"], "OPEN")

    def test_the_runtimes_diagnoses_are_read_alike_and_pass(self):
        stated, derived = self._fixture(diagnosed=True)
        out = []
        verify.diff(stated, derived, "environment.json", out)
        self.assertEqual(out, [])
        launch = derived["launches"][0]["diagnosis"]
        self.assertEqual((launch["cause"], launch["bound"]), ("NONE", True))
        halt = derived["halts"][0]["runtime_diagnosis"]
        self.assertEqual((halt["cause"], halt["bound"]),
                         ("INTERPRETER", True))
        checks = self._checks(derived)
        self.assertEqual(checks[("LAUNCH", "ln_1")]["checks"][
            "ENVIRONMENT_DIAGNOSIS"], "PASS")
        self.assertEqual(checks[("HALT", "sq_1")]["checks"][
            "ENVIRONMENT_DIAGNOSIS"], "PASS")

    def test_a_launch_on_an_unpinned_interpreter_is_the_interpreter(self):
        _stated, derived = self._fixture(
            diagnosed=True, launch_pin="cpython-3.12.11-windows-x86_64")
        launch = derived["launches"][0]
        self.assertEqual((launch["verdict"], launch["diagnosis"]["cause"]),
                         ("CLOSURE_MISMATCH", "INTERPRETER"))
        self.assertEqual(self._checks(derived)[("LAUNCH", "ln_1")]["checks"],
                         {"ENVIRONMENT_EVIDENCE": "PASS",
                          "ENVIRONMENT_DIAGNOSIS": "PASS"})

    def test_a_runtime_diagnosis_that_disagrees_with_its_evidence_fails(self):
        _stated, derived = self._fixture(diagnosed=True)
        doc = json.loads(json.dumps(derived))
        doc["launches"][0]["diagnosis"]["cause"] = "INTERPRETER"
        doc["halts"][0]["runtime_diagnosis"]["bound"] = False
        checks = self._checks(doc)
        launch, halt = checks[("LAUNCH", "ln_1")], checks[("HALT", "sq_1")]
        self.assertEqual(launch["checks"]["ENVIRONMENT_DIAGNOSIS"], "FAIL")
        self.assertIn("the runtime's diagnosis says INTERPRETER; the"
                      " launch's facts give NONE", launch["problems"])
        self.assertEqual(halt["checks"]["ENVIRONMENT_DIAGNOSIS"], "FAIL")
        self.assertIn("the runtime's diagnosis is not of the recorded"
                      " evidence", halt["problems"])

    def test_the_three_read_constraints_and_names_alike(self):
        from intelligence import environment
        record = {"acceptance_assertions": {
            "ids_and_environment_constraints": [
                {"assertion_id": "a1", "environment_constraint": {
                    "interpreter": {"implementations": ["cpython"],
                                    "versions": ["3.8.10", "3.12.11"]}}},
                {"assertion_id": "a2", "environment_constraint": {}}]}}
        mine = environment.interpreter_constraints(record)
        self.assertEqual(extract.interpreter_constraints(record), mine)
        self.assertEqual(verify.env_constraints(record), mine)
        for text in ("Interpreter drift", "runs 3.12.11", "a sandbox", ""):
            self.assertEqual(
                extract.names_interpreter(text, mine, {"version": "3.9.1"}),
                verify.mentions_interpreter(text, mine,
                                            {"version": "3.9.1"}))

    def test_each_planted_environment_fault_differs(self):
        stated, derived = self._fixture(note="interpreter 3.12.11",
                                        diagnosed=True)
        plants = [f for f in verify.FAULTS if f[2] == "environment.json"]
        self.assertEqual(len(plants), 4)
        for title, expected, _doc, plant in plants:
            with self.subTest(title):
                doc = json.loads(json.dumps(stated))
                plant(doc)
                out = []
                verify.diff(doc, derived, "environment.json", out)
                self.assertTrue(out, title)
                self.assertEqual(expected, "FACT_MISMATCH")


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

    def test_a_named_requirement_folder_reaches_the_extractor(self):
        calls = []
        real = runner.run_step
        runner.run_step = lambda argv: calls.append(argv) or 0
        try:
            with tempfile.TemporaryDirectory() as tmp:
                scan = os.path.join(tmp, "s1")
                os.makedirs(scan)
                for extra in ([], ["--requirements", "R"]):
                    del calls[:]
                    self.assertEqual(runner.main(
                        ["--scan", scan, "--repo", "D"] + extra), 0)
                    extract_argv, verify_argv = calls
                    self.assertEqual(
                        extract_argv[extract_argv.index("--repo") + 1], "D")
                    if extra:
                        self.assertEqual(extract_argv[extract_argv.index(
                            "--requirements") + 1], "R")
                    else:
                        self.assertNotIn("--requirements", extract_argv)
                    # The verifier reads the folder the extraction states.
                    self.assertNotIn("--requirements", verify_argv)
        finally:
            runner.run_step = real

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


class TerminalScopeTests(unittest.TestCase):
    """Work order 5, section 16 (correction C11): the scope of D-TF-69's and
    D-TF-71's terminal readings.

    CONTRACT_MARK applies to the contracts that carry the terminal clause,
    governed READ_ONLY work (prompts.READ_ONLY_GOVERNED_CONTRACT). Source-
    modifying governed work is never lent a terminal and its contract has
    no terminal clause, so the four such units of 2026-12-02/03 read
    inconsistent only because the entry applied to every governed contract.

    TERMINAL_EXACT_PATH judges where a lent session looked for the lent
    terminal's note. A lent session that used no terminal at all never
    looked: it is named beside the row. Narrowing must hide no defect: a
    wrong path, a terminal of the session's own making and an addressed
    lent terminal without the note still fail."""

    LENT = [47338, "tlent00001"]
    EXACT = "C:\\w\\.autobot\\inputs\\TERMINAL.md"

    def _terminal(self, probes=(), lent_calls=0, created=(), reported=None,
                  lent=True):
        return {"lent": self.LENT if lent else None, "reported": reported,
                "lent_calls": lent_calls,
                "created": [[t, 10, "sha256:x"] for t in created],
                "probes": [[12, "sha256:p", [p], [p]] for p in probes]}

    def test_a_lent_session_that_used_no_terminal_is_not_judged(self):
        self.assertFalse(verify.terminal_used(self._terminal()))
        self.assertEqual(
            verify.terminal_exact_path(self._terminal(), True, "C:\\w"),
            ("NOT_APPLICABLE", {"terminal_unused": {"lent": self.LENT}}))

    def test_the_note_read_at_its_exact_path_passes(self):
        verdict, notes = verify.terminal_exact_path(
            self._terminal(probes=[self.EXACT], lent_calls=3,
                           reported=self.LENT), True, "C:\\w")
        self.assertEqual(verdict, "PASS")
        self.assertEqual(notes["terminal"]["probed"], [self.EXACT])

    def test_narrowing_hides_no_defect(self):
        """Each use of a terminal makes the session judged: a wrong path, a
        terminal it made itself, the lent one addressed, or a terminal
        reported, each without the note read at the exact path, fails."""
        for case in ({"probes": ["C:\\w\\.autobot\\TERMINAL.md"]},
                     {"probes": ["D:\\x\\.autobot\\inputs\\TERMINAL.md"]},
                     {"created": ["tmine00001"],
                      "reported": [47338, "tmine00001"]},
                     {"lent_calls": 4},
                     {"reported": self.LENT}):
            with self.subTest(case):
                terminal = self._terminal(**case)
                self.assertTrue(verify.terminal_used(terminal))
                self.assertEqual(verify.terminal_exact_path(
                    terminal, True, "C:\\w")[0], "FAIL")

    def test_nothing_lent_does_not_apply_and_an_unread_transcript_is_open(
            self):
        self.assertEqual(verify.terminal_exact_path(
            self._terminal(lent=False, probes=[self.EXACT]), True, "C:\\w"),
            ("NOT_APPLICABLE", {}))
        # An unreadable transcript cannot show the session unused.
        self.assertEqual(verify.terminal_exact_path(
            self._terminal(), False, "C:\\w"), ("OPEN", {}))

    def _sessions(self, rows):
        """(truth, checks) for sessions after the era: each row is (record
        finalization class, governed, prompt carries the mark, the
        session's TERMINAL_EXACT_PATH verdict, its notes)."""
        sessions, sequences, verdicts = [], [], []
        for n, (fclass, governed, marked, verdict, notes) in enumerate(
                rows, 1):
            sessions.append({
                "attempt_id": "at_%d" % n, "sequence_id": "sq_%d" % n,
                "created_utc": "2026-12-02T0%d:00:00Z" % n,
                "execution": {"revision_inputs": []},
                "terminal": {"lent": self.LENT if verdict else None}})
            sequences.append({"sequence_id": "sq_%d" % n, "record": {
                "frozen_utc": "2026-12-02T0%d:00:00Z" % n,
                "finalization_class": fclass,
                "evidence_requirements": ["COMMAND_GOVERNANCE"]
                if governed else [],
                "prompt_present": True,
                "prompt_marks": {"the directory your session starts in":
                                 marked}}})
            verdicts.append({"attempt_id": "at_%d" % n,
                             "checks": {"TERMINAL_EXACT_PATH":
                                        verdict or "NOT_APPLICABLE"},
                             "notes": notes or {}})
        truth = {"sequences.json": {"sequences": sequences},
                 "sessions.json": {"sessions": sessions},
                 "staging.json": {"stagings": []}}
        return truth, {"sessions": verdicts, "revisions": []}

    def _entry(self, production, rows):
        truth, checks = self._sessions(rows)
        (entry,) = verify.production({"production": [production]},
                                     {"start_utc": "2026-11-29T04:13:00Z"},
                                     truth, checks, None)
        return entry

    MARK = {"check": "CONTRACT_MARK", "era_basis": "record_frozen",
            "mark": "the directory your session starts in"}

    def test_the_contract_mark_applies_to_governed_read_only_contracts(self):
        rows = [("READ_ONLY", True, True, None, None),
                # The O18 and O19 builders: governed, source-modifying.
                ("SOURCE_MODIFYING", True, False, None, None),
                # Ungoverned read-only work has no terminal clause either.
                ("READ_ONLY", False, False, None, None)]
        before = self._entry(dict(self.MARK, applies_to="governed"), rows)
        self.assertEqual((before["era_consistent"], before["inconsistent"]),
                         ("FAIL", ["at_2"]))
        after = self._entry(dict(self.MARK, applies_to="governed_read_only"),
                            rows)
        self.assertEqual((after["era_consistent"], after["items"],
                          after["inconsistent"]), ("PASS", 1, []))

    def test_a_governed_read_only_contract_without_the_mark_still_fails(self):
        entry = self._entry(dict(self.MARK, applies_to="governed_read_only"),
                            [("READ_ONLY", True, True, None, None),
                             ("READ_ONLY", True, False, None, None)])
        self.assertEqual((entry["era_consistent"], entry["inconsistent"]),
                         ("FAIL", ["at_2"]))

    def test_an_unused_lent_terminal_is_named_beside_the_row(self):
        unused = {"terminal_unused": {"lent": self.LENT}}
        entry = self._entry(
            {"check": "TERMINAL_EXACT_PATH", "era_basis": "record_frozen",
             "applies_to": "lent"},
            [("READ_ONLY", True, True, "PASS", None),
             ("READ_ONLY", True, True, "NOT_APPLICABLE", unused)])
        self.assertEqual((entry["after"], entry["items_after"]), ("PASS", 1))
        self.assertEqual(entry["not_applicable_after"], 1)
        self.assertEqual(entry["not_applicable"],
                         [["at_2", {"unused": {"lent": self.LENT}}]])
        failing = self._entry(
            {"check": "TERMINAL_EXACT_PATH", "era_basis": "record_frozen",
             "applies_to": "lent"},
            [("READ_ONLY", True, True, "FAIL", None),
             ("READ_ONLY", True, True, "NOT_APPLICABLE", unused)])
        self.assertEqual(failing["after"], "FAIL")

    def test_the_rows_carry_the_scope_and_its_basis(self):
        folder = os.path.join(ROOT, ".verification", "requirements")
        for rid in ("D-TF-69", "D-TF-71"):
            with open(os.path.join(folder, rid + ".json"),
                      encoding="utf-8") as fh:
                doc = json.load(fh)
            (mark,) = [p for p in doc["production"]
                       if p["check"] == "CONTRACT_MARK"]
            self.assertEqual(mark["applies_to"], "governed_read_only", rid)
            self.assertIn("C11", mark["scope_basis"])
        exact = [p for p in doc["production"]
                 if p["check"] == "TERMINAL_EXACT_PATH"]
        self.assertEqual(len(exact), 1)
        self.assertIn("C11", exact[0]["scope_basis"])


class CarriedObjectiveTests(unittest.TestCase):
    """Work order 5, section 16: a row's items after its era, set apart by
    whether their objective began before the era (pilot 4, begun
    2026-11-28, was resumed on each tree from B23 to B25). The reading over
    every item after the era is unchanged; the items of objectives begun
    after it are read beside it."""

    START = "2026-11-29T04:13:00Z"

    def _entry(self, rows):
        """rows: (objective, objective begun, session created, verdict)."""
        sessions, sequences, verdicts, objectives = [], [], [], {}
        for n, (oid, begun, created, verdict) in enumerate(rows, 1):
            objectives[oid] = begun
            sessions.append({
                "attempt_id": "at_%d" % n, "sequence_id": "sq_%d" % n,
                "created_utc": created, "execution": {"revision_inputs": []},
                "terminal": {"lent": None}})
            sequences.append({"sequence_id": "sq_%d" % n, "record": {},
                              "objective_ids": [oid]})
            verdicts.append({"attempt_id": "at_%d" % n,
                             "checks": {"RESULT_NAMES_NO_REVIEW_X": verdict},
                             "notes": {}})
        truth = {"sequences.json": {"sequences": sequences},
                 "sessions.json": {"sessions": sessions},
                 "staging.json": {"stagings": []},
                 "objectives.json": {"objectives": [
                     {"objective_id": o, "created_utc": b}
                     for o, b in sorted(objectives.items())]}}
        (entry,) = verify.production(
            {"production": [{"check": "RESULT_NAMES_NO_REVIEW_X"}]},
            {"start_utc": self.START}, truth,
            {"sessions": verdicts, "revisions": []}, None)
        return entry

    def test_an_objective_begun_before_the_era_is_set_beside_the_reading(
            self):
        entry = self._entry([
            ("obj-pilot4", "2026-11-28T19:51:56Z", "2026-11-28T22:00:00Z",
             "FAIL"),
            ("obj-pilot4", "2026-11-28T19:51:56Z", "2026-11-29T16:00:00Z",
             "FAIL"),
            ("obj-later", "2026-12-01T05:00:00Z", "2026-12-01T06:00:00Z",
             "PASS"),
            ("obj-later", "2026-12-01T05:00:00Z", "2026-12-01T07:00:00Z",
             "PASS")])
        # Nothing hidden: the reading over every item after the era fails.
        self.assertEqual((entry["before"], entry["after"],
                          entry["items_after"]), ("FAIL", "FAIL", 3))
        self.assertEqual(entry["after_carried"], {
            "objectives": ["obj-pilot4"], "items": 1,
            "failing": [["at_2", None]]})
        self.assertEqual((entry["after_fresh"], entry["items_after_fresh"],
                          entry["failing_after_fresh"]), ("PASS", 2, []))

    def test_a_failure_in_a_fresh_objective_still_fails_beside_it(self):
        entry = self._entry([
            ("obj-pilot4", "2026-11-28T19:51:56Z", "2026-11-29T16:00:00Z",
             "PASS"),
            ("obj-later", "2026-12-01T05:00:00Z", "2026-12-01T06:00:00Z",
             "FAIL")])
        self.assertEqual((entry["after"], entry["after_fresh"]),
                         ("FAIL", "FAIL"))
        self.assertEqual(entry["failing_after_fresh"], [["at_2", None]])

    def test_without_a_carried_objective_the_entry_is_unchanged(self):
        entry = self._entry([
            ("obj-later", "2026-12-01T05:00:00Z", "2026-12-01T06:00:00Z",
             "PASS")])
        for key in ("after_carried", "after_fresh", "items_after_fresh",
                    "failing_after_fresh"):
            self.assertNotIn(key, entry)

    def test_an_item_of_no_known_objective_counts_as_fresh(self):
        self.assertEqual(verify.carried_apart(
            [("2026-12-01T00:00:00Z", "at_x", "FAIL", None)],
            lambda item_id: [], {}, self.START), {})
        self.assertEqual(verify.carried_apart(
            [("2026-12-01T00:00:00Z", "at_x", "FAIL", None)],
            lambda item_id: ["obj-unknown"], {}, self.START), {})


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
             "D-TF-75", "D-TF-76", "D-TF-79", "D-TF-77", "D-TF-80",
             "D-TF-82", "D-TF-83", "D-TF-84", "D-TF-85", "D-TF-86",
             "D-TF-87", "D-TF-88", "D-TF-89", "D-TF-92", "D-TF-94",
             "D-TF-98", "D-TF-99", "D-TF-96", "D-TF-97", "D-TF-100",
             "D-TF-101", "D-TF-95", "D-TF-102", "D-TF-103", "D-TF-104",
             "D-TF-105", "D-TF-106", "D-TF-107", "D-TF-108", "D-TF-109"])
        for text, rid, document, pointer in producer.CLAIMS:
            # C8 is the defect D-TF-70's row carries.
            self.assertTrue(text.startswith(
                "C8:" if rid == "D-TF-70" else rid + ":"), text)
            self.assertTrue(document.endswith(".json") and
                            pointer.startswith("/"), text)


class _PlanStore:
    """The plan store closure.fulfillment_of reads. Its ``conn`` is an SQLite
    connection with the plan store's row type (sqlite3.Row) over a proposals
    table with the plan store's own column names (planstore.py), so each of
    the rule's queries selects its own rows by its own filters: the refusal
    query, REJECTED proposals carrying a budget's note; the retirement
    query, APPLIED RETIRE_UNIT decisions, whose body is the one
    outcomes.record_unit_decision writes."""

    def __init__(self, rows=()):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.execute(
            "CREATE TABLE proposals (proposal_id TEXT PRIMARY KEY,"
            " class TEXT NOT NULL, objective_id TEXT, status TEXT NOT NULL,"
            " body TEXT NOT NULL, created_utc TEXT NOT NULL, note TEXT)")
        self.conn.executemany(
            "INSERT INTO proposals (proposal_id, class, objective_id, status,"
            " body, created_utc, note) VALUES (?, ?, ?, ?, ?, ?, ?)", rows)


# The run the fulfillment tests read: rows before it began are not its own.
_RUN = {"orchestration_id": "orch_1", "objective_id": "obj_1",
        "created_utc": "2026-12-01T09:00:00Z"}


def _refusal(pid="p", note="budget: max_contracts 16 reached",
             cls="REVISE_UNIT", status="REJECTED",
             at="2026-12-01T10:00:00Z", objective="obj_1"):
    """A proposal row: by default an ordinary budget refusal, a revision the
    contracts budget REJECTED with the note it writes."""
    return (pid, cls, objective, status, "{}", at, note)


def _retirement(pid="p_ret", outcome="O17", reason=None,
                status="APPLIED", at="2026-12-01T11:00:00Z",
                objective="obj_1"):
    """A RETIRE_UNIT decision row: by default APPLIED to a unit that waited
    to be staffed on a spent budget (O17), its body as
    outcomes.record_unit_decision writes it."""
    if reason is None:
        reason = outcomes.O17_BUDGET_WORDS % "attempts"
    body = {"class": "RETIRE_UNIT", "node_id": "n_u", "node_key": "u",
            "orchestration_id": "orch_1", "objective_id": objective,
            "outcome": outcome, "reason": reason, "sequence_id": None,
            "rationale": "the run's end state: %s" % reason,
            "decision": {}}
    return (pid, "RETIRE_UNIT", objective, status,
            json.dumps(body, sort_keys=True), at, None)


class FulfillmentTests(unittest.TestCase):
    """D-TF-75 (B26): the verifier's reading of a completed run's
    fulfillment, against the runtime's rule and record."""

    def _runtime(self, rows, retired=True, rejected=False, unreviewed=False,
                 blocked=False):
        return closure.fulfillment_of(
            _PlanStore(rows), dict(_RUN),
            [{"node_key": "u"}] if retired else [],
            [{"node_key": "v"}] if rejected else [],
            ["w"] if unreviewed else [], ["x"] if blocked else [])

    def test_the_verifier_reads_the_rule_as_the_runtime_does(self):
        for flags in itertools.product((False, True), repeat=5):
            retired, rejected, unreviewed, blocked, refused = flags
            with self.subTest(flags):
                runtime = self._runtime(
                    [_refusal()] if refused else [], retired, rejected,
                    unreviewed, blocked)
                self.assertEqual(verify.fulfillment_rule(
                    ["u"] if retired else [], ["v"] if rejected else [],
                    ["w"] if unreviewed else [], ["x"] if blocked else [],
                    ["p"] if refused else []), runtime["fulfillment"])

    def test_the_refusal_query_reads_ordinary_budget_refusals(self):
        rows = [_refusal("p_c"),
                _refusal("p_r", cls="RETRY_UNIT",
                         note="the objective's repairs budget is spent (4)",
                         at="2026-12-01T10:30:00Z"),
                # Not refusals of this run's budget: another reason, a
                # proposal the budget admitted, one from before the run
                # began, one of another objective.
                _refusal("p_other", note="the unit is not stuck"),
                _refusal("p_ok", status="APPLIED"),
                _refusal("p_old", at="2026-12-01T08:00:00Z"),
                _refusal("p_obj", objective="obj_2")]
        out = self._runtime(rows)
        self.assertEqual(out["fulfillment"], closure.LIMIT_EXHAUSTED)
        self.assertEqual([r["proposal_id"] for r in
                          out["basis"]["refused_for_budget"]],
                         ["p_c", "p_r"])
        self.assertEqual(self._runtime(rows[2:])["fulfillment"],
                         closure.COMPLETED_WITH_RETIRED_UNITS)

    def test_the_retirement_query_reads_o17_spent_budget_retirements(self):
        rows = [_retirement("p_o17"),
                # Not a spent budget: a unit retired while only busy, one
                # retired for another outcome, a refused retirement, one
                # from before the run began, one of another objective.
                _retirement("p_busy", reason="every session that could"
                                             " take it is busy"),
                _retirement("p_o6", outcome="O6"),
                _retirement("p_no", status="REJECTED"),
                _retirement("p_old", at="2026-12-01T08:00:00Z"),
                _retirement("p_obj", objective="obj_2")]
        out = self._runtime(rows)
        self.assertEqual(out["fulfillment"], closure.LIMIT_EXHAUSTED)
        self.assertEqual(out["basis"]["refused_for_budget"], [{
            "proposal_id": "p_o17", "class": "RETIRE_UNIT",
            "note": "waiting for staffing: " +
                    outcomes.O17_BUDGET_WORDS % "attempts"}])
        self.assertEqual(self._runtime(rows[1:])["fulfillment"],
                         closure.COMPLETED_WITH_RETIRED_UNITS)

    def test_refusals_come_before_retirements_in_the_record(self):
        out = self._runtime([_retirement("p_a", at="2026-12-01T09:30:00Z"),
                             _refusal("p_z", at="2026-12-01T10:00:00Z")])
        self.assertEqual([r["proposal_id"] for r in
                          out["basis"]["refused_for_budget"]],
                         ["p_z", "p_a"])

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

    # D-TF-89, D-TF-90: a run whose objective requires others records what
    # its own work came to apart (the first in production: the self-repair
    # proof's review objective, 2026-12-03T16:55:55Z).

    def _awaiting(self, fulfillment, own="FULFILLED", child=None):
        record = {"lifecycle": "COMPLETED", "fulfillment": fulfillment,
                  "basis": {"retired": [], "rejected": [], "unreviewed": [],
                            "no_command_units": [], "refused_for_budget": [],
                            "own_fulfillment": own,
                            "required_objectives": [{
                                "objective_id": "obj_c",
                                "fulfillment": child}]}}
        rows = [("orchestration_runs", ("orch_1", "2026-11-30T00:00:00Z",
                                        "2026-11-30T05:00:00Z")),
                ("orchestration_nodes", ("n_u", "", "TASK_CONTRACT",
                                         "RESEARCH", "COMPLETED")),
                ("meta", ("outcome:orch_1", json.dumps(record)))]
        with tempfile.TemporaryDirectory() as tmp:
            plan = _FrozenPlan(tmp, rows)
            try:
                (item,) = verify.fulfillment_items(_review_truth([]),
                                                   plan.snap)
            finally:
                plan.close()
        return item

    def test_work_done_awaits_a_required_objective(self):
        item = self._awaiting("AWAITING_REQUIRED_OBJECTIVES")
        self.assertEqual(item[2], "PASS", item)
        self.assertEqual((item[3]["own"], item[3]["derived"]),
                         ("FULFILLED", "AWAITING_REQUIRED_OBJECTIVES"))
        self.assertEqual(self._awaiting("FULFILLED")[2], "FAIL")

    def test_a_required_objective_fulfilled_by_then_holds_nothing(self):
        self.assertEqual(self._awaiting("FULFILLED", child="FULFILLED")[2],
                         "PASS")
        self.assertEqual(self._awaiting("AWAITING_REQUIRED_OBJECTIVES",
                                        child="FULFILLED")[2], "FAIL")

    def test_its_own_work_is_still_derived(self):
        item = self._awaiting("AWAITING_REQUIRED_OBJECTIVES",
                              own="LIMIT_EXHAUSTED")
        self.assertEqual(item[2], "FAIL")
        self.assertIn("its own work stated LIMIT_EXHAUSTED, derived"
                      " FULFILLED", item[3]["problems"])

    def test_the_three_readings_of_the_awaiting_rule_agree(self):
        for own in closure.FULFILLMENT_STATES[:-1]:
            for child in (None, "FULFILLED", "LIMIT_EXHAUSTED"):
                required = [{"objective_id": "c", "fulfillment": child}]
                with self.subTest(own=own, child=child):
                    self.assertEqual(
                        verify.awaiting_rule(own, required),
                        producer.awaiting_status(own, required))
                    self.assertEqual(
                        verify.awaiting_rule(own, required) ==
                        closure.AWAITING_REQUIRED_OBJECTIVES,
                        own == "FULFILLED" and child != "FULFILLED")
            self.assertEqual(verify.awaiting_rule(own, []), own)


def _as_dicts(rows):
    """_PlanStore's proposal rows as the scan tools read them."""
    keys = ("proposal_id", "class", "objective_id", "status", "body",
            "created_utc", "note")
    return [dict(zip(keys, r)) for r in rows]


class _Source:
    """What the package validator's closure check reads: the generation's
    copy of the plan store."""

    def __init__(self, intel):
        self.intel = intel


class O17BudgetRetirementTests(unittest.TestCase):
    """PROP-46 (DEC-56) in D-TF-75: a unit retired while it waited to be
    staffed on a spent budget (O17) was refused by that budget. The runtime
    (closure.fulfillment_of) reads the run as LIMIT_EXHAUSTED: the causal
    condition is a spent budget and the lifecycle cleanup a RETIRE_UNIT.
    The verifier, the package and its validator each read the same rows
    the same way."""

    BEGAN = _RUN["created_utc"]

    def _readings(self, rows, retired, rejected, unreviewed, blocked):
        runtime = closure.fulfillment_of(
            _PlanStore(rows), dict(_RUN),
            [{"node_key": "u"}] if retired else [],
            [{"node_key": "v"}] if rejected else [],
            ["w"] if unreviewed else [], ["x"] if blocked else [])
        props = _as_dicts(rows)
        ver = [e["proposal_id"]
               for e in verify.budget_exhaustion(props, self.BEGAN)]
        pkg = [p["proposal_id"]
               for p in producer.budget_refusals(props, self.BEGAN)]
        val = [pid for pid, _form in validator.budget_exhausted(props,
                                                                self.BEGAN)]
        r, j = ["u"] if retired else [], ["v"] if rejected else []
        w, x = ["w"] if unreviewed else [], ["x"] if blocked else []
        return runtime, {
            "verifier": (verify.fulfillment_rule(r, j, w, x, ver), ver),
            "package": (producer.fulfillment_status(True, r, j, pkg, w, x),
                        pkg),
            "validator": (validator.fulfillment_derived(False, r, j, val, w,
                                                        x), val)}

    def test_the_four_readers_agree_with_an_o17_dimension(self):
        for flags in itertools.product((False, True), repeat=6):
            retired, rejected, unreviewed, blocked, refused, o17 = flags
            rows = ([_refusal()] if refused else []) + \
                ([_retirement()] if o17 else [])
            runtime, readings = self._readings(rows, retired, rejected,
                                               unreviewed, blocked)
            ids = [r["proposal_id"]
                   for r in runtime["basis"]["refused_for_budget"]]
            for reader, (status, refused_ids) in sorted(readings.items()):
                with self.subTest(flags=flags, reader=reader):
                    self.assertEqual(status, runtime["fulfillment"])
                    self.assertEqual(refused_ids, ids)

    def test_a_unit_retired_on_a_spent_budget_alone_exhausts_the_limit(self):
        runtime, readings = self._readings([_retirement()], True, False,
                                           False, False)
        self.assertEqual(runtime["fulfillment"], closure.LIMIT_EXHAUSTED)
        for reader, (status, ids) in sorted(readings.items()):
            self.assertEqual((reader, status, ids),
                             (reader, "LIMIT_EXHAUSTED", ["p_ret"]))

    def test_each_reader_names_the_condition_and_the_cleanup(self):
        props = _as_dicts([_retirement("p_r", at="2026-12-01T09:30:00Z"),
                           _refusal("p_c")])
        want = [("p_c", "REFUSED_PROPOSAL", "BUDGET_EXHAUSTED", None),
                ("p_r", "O17_RETIREMENT", "BUDGET_EXHAUSTED", "RETIRE_UNIT")]
        self.assertEqual([(e["proposal_id"], e["form"],
                           e["causal_condition"], e["lifecycle_cleanup"])
                          for e in verify.budget_exhaustion(props,
                                                            self.BEGAN)],
                         want)
        self.assertEqual([(p["proposal_id"],) + tuple(
            producer.budget_form(p)[k] for k in (
                "form", "causal_condition", "lifecycle_cleanup"))
            for p in producer.budget_refusals(props, self.BEGAN)], want)
        self.assertEqual(validator.budget_exhausted(props, self.BEGAN),
                         [(w[0], w[1]) for w in want])

    def test_the_tools_read_the_words_the_runtime_writes(self):
        for budget in ("attempts", "outside_specialists"):
            words = outcomes.O17_BUDGET_WORDS % budget
            for module in (verify, producer, validator):
                self.assertEqual(module.O17_OUTCOME, "O17")
                self.assertIn(module.O17_SPENT, words)

    # The verifier's reading of the frozen rows (FULFILLMENT_RECORDED), with
    # faults planted in the O17 evidence and in the runtime's record of it.

    def _verified(self, body=None, status="APPLIED", record=None,
                  drop=False):
        base = json.loads(_retirement()[4])
        rows = [("orchestration_runs", ("orch_1", self.BEGAN,
                                        "2026-12-01T12:00:00Z")),
                ("orchestration_nodes", ("n_u", "", "TASK_CONTRACT",
                                         "RESEARCH", "CANCELLED"))]
        if not drop:
            rows.append(("proposals", (
                "p_ret", "RETIRE_UNIT", status, "obj_1", "n_u", None,
                json.dumps(dict(base, **(body or {})), sort_keys=True),
                "2026-12-01T11:00:00Z")))
        if record is None:
            # The runtime's own record of the evidence as it was written.
            record = closure.fulfillment_of(
                _PlanStore([_retirement()]), dict(_RUN), [{"node_key": "u"}],
                [], [], [])
        rows.append(("meta", ("outcome:orch_1", json.dumps(record))))
        with tempfile.TemporaryDirectory() as tmp:
            plan = _FrozenPlan(tmp, rows)
            try:
                (item,) = verify.fulfillment_items(_review_truth([]),
                                                   plan.snap)
            finally:
                plan.close()
        return item

    def test_the_evidence_as_written_passes(self):
        item = self._verified()
        self.assertEqual(item[2], "PASS", item)
        self.assertEqual(item[3]["derived"], "LIMIT_EXHAUSTED")
        self.assertEqual([(e["form"], e["lifecycle_cleanup"])
                          for e in item[3]["budget_exhaustion"]],
                         [("O17_RETIREMENT", "RETIRE_UNIT")])

    def test_a_planted_fault_in_the_o17_evidence_is_caught(self):
        record = closure.fulfillment_of(
            _PlanStore([_retirement()]), dict(_RUN), [{"node_key": "u"}],
            [], [], [])
        faults = {
            "the outcome altered": dict(body={"outcome": "O6"}),
            "the spent budget removed from the reason": dict(body={
                "reason": "every session that could take it is busy"}),
            "the retirement said refused": dict(status="REJECTED"),
            "the retirement removed": dict(drop=True),
            "the record drops the refusal": dict(record=dict(
                record, basis=dict(record["basis"],
                                   refused_for_budget=[]))),
            "the record reads it without O17": dict(record=dict(
                record, fulfillment="COMPLETED_WITH_RETIRED_UNITS",
                basis=dict(record["basis"], refused_for_budget=[])))}
        for title, plant in sorted(faults.items()):
            with self.subTest(title):
                item = self._verified(**plant)
                self.assertEqual(item[2], "FAIL", item)
                self.assertTrue(item[3]["problems"], item)

    # The package validator's closure check, with its own planted faults.

    def _closure_fails(self, plant=None):
        runtime = closure.fulfillment_of(
            _PlanStore([_retirement()]), dict(_RUN), [{"node_key": "u"}],
            [], [], [])
        docs = {
            "budget_and_closure.json": {
                "objective_id": "obj_1",
                "usage": {"contracts": 0, "repairs": 0},
                "limits": {"max_contracts": 16}},
            "fulfillment_status.json": {
                "objective_id": "obj_1", "fulfillment": "LIMIT_EXHAUSTED",
                "basis": {"refused_for_budget": ["p_ret"],
                          "budget_exhaustion": [{
                              "proposal_id": "p_ret",
                              "form": "O17_RETIREMENT",
                              "causal_condition": "BUDGET_EXHAUSTED",
                              "lifecycle_cleanup": "RETIRE_UNIT"}]},
                "agrees_with_the_runtime": True}}
        if plant is not None:
            plant(docs["fulfillment_status.json"])
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "intelligence.db")
            conn = sqlite3.connect(path)
            conn.executescript(
                "CREATE TABLE proposals (proposal_id TEXT PRIMARY KEY,"
                " class TEXT, objective_id TEXT, status TEXT, body TEXT,"
                " created_utc TEXT, note TEXT, sequence_id TEXT);"
                "CREATE TABLE orchestration_runs (orchestration_id TEXT"
                " PRIMARY KEY, objective_id TEXT, status TEXT,"
                " created_utc TEXT);"
                "CREATE TABLE objective_budgets (objective_id TEXT PRIMARY"
                " KEY, max_contracts INTEGER);"
                "CREATE TABLE objectives (objective_id TEXT PRIMARY KEY,"
                " status TEXT);"
                "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);")
            conn.execute("INSERT INTO proposals VALUES (?, ?, ?, ?, ?, ?, ?,"
                         " NULL)", _retirement())
            conn.execute("INSERT INTO orchestration_runs VALUES ('orch_1',"
                         " 'obj_1', 'COMPLETED', ?)", (self.BEGAN,))
            conn.execute("INSERT INTO objective_budgets VALUES ('obj_1', 16)")
            conn.execute("INSERT INTO objectives VALUES ('obj_1',"
                         " 'COMPLETE')")
            conn.execute("INSERT INTO meta VALUES ('outcome:orch_1', ?)",
                         (json.dumps(runtime),))
            conn.commit()
            conn.close()
            snap = verify.Snapshot(path)
            try:
                fails = validator.Fails()
                out = validator.check_closure(docs, _Source(snap), fails)
            finally:
                snap.conn.close()
        return out, fails

    def test_the_validator_derives_the_runtimes_reading(self):
        out, fails = self._closure_fails()
        self.assertEqual(fails.items, [])
        self.assertEqual(out["fulfillment"], "LIMIT_EXHAUSTED")
        self.assertEqual(out["recorded_by_the_runtime"], "LIMIT_EXHAUSTED")

    def _required(self, stated, record, related=("obj_c",)):
        """The validator's closure check of an objective that requires
        others: what the package states, what the run recorded, and the
        REQUIRED_BY relations of the copy."""
        docs = {
            "budget_and_closure.json": {
                "objective_id": "obj_1",
                "usage": {"contracts": 0, "repairs": 0},
                "limits": {"max_contracts": 16}},
            "fulfillment_status.json": dict({
                "objective_id": "obj_1", "own_fulfillment": "FULFILLED",
                "basis": {}, "agrees_with_the_runtime": True}, **stated)}
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "intelligence.db")
            conn = sqlite3.connect(path)
            conn.executescript(
                "CREATE TABLE proposals (proposal_id TEXT PRIMARY KEY,"
                " class TEXT, objective_id TEXT, status TEXT, body TEXT,"
                " created_utc TEXT, note TEXT, sequence_id TEXT);"
                "CREATE TABLE orchestration_runs (orchestration_id TEXT"
                " PRIMARY KEY, objective_id TEXT, status TEXT,"
                " created_utc TEXT, completed_utc TEXT);"
                "CREATE TABLE objective_budgets (objective_id TEXT PRIMARY"
                " KEY, max_contracts INTEGER);"
                "CREATE TABLE objectives (objective_id TEXT PRIMARY KEY,"
                " status TEXT);"
                "CREATE TABLE objective_relations (relation_id TEXT,"
                " parent_objective_id TEXT, child_objective_id TEXT,"
                " kind TEXT, created_utc TEXT);"
                "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);")
            conn.execute("INSERT INTO orchestration_runs VALUES ('orch_1',"
                         " 'obj_1', 'COMPLETED', ?, '2026-12-01T12:00:00Z')",
                         (self.BEGAN,))
            conn.execute("INSERT INTO objective_budgets VALUES ('obj_1', 16)")
            conn.execute("INSERT INTO objectives VALUES ('obj_1',"
                         " 'COMPLETE')")
            for child in related:
                conn.execute("INSERT INTO objective_relations VALUES (?,"
                             " 'obj_1', ?, 'REQUIRED_BY',"
                             " '2026-12-01T11:00:00Z')", ("or_" + child,
                                                          child))
            conn.execute("INSERT INTO meta VALUES ('outcome:orch_1', ?)",
                         (json.dumps(record),))
            conn.commit()
            conn.close()
            snap = verify.Snapshot(path)
            try:
                fails = validator.Fails()
                out = validator.check_closure(docs, _Source(snap), fails)
            finally:
                snap.conn.close()
        return out, fails

    AWAITING = {"lifecycle": "COMPLETED",
                "fulfillment": "AWAITING_REQUIRED_OBJECTIVES",
                "basis": {"own_fulfillment": "FULFILLED",
                          "required_objectives": [{
                              "objective_id": "obj_c",
                              "fulfillment": None}]}}

    def test_the_validator_reads_an_objective_that_awaits_another(self):
        out, fails = self._required(
            {"fulfillment": "AWAITING_REQUIRED_OBJECTIVES"}, self.AWAITING)
        self.assertEqual(fails.items, [])
        self.assertEqual((out["fulfillment"], out["own_fulfillment"]),
                         ("AWAITING_REQUIRED_OBJECTIVES", "FULFILLED"))

    def test_the_validator_catches_what_the_awaiting_rule_forbids(self):
        cases = {
            "said fulfilled": ({"fulfillment": "FULFILLED"}, self.AWAITING,
                               ("obj_c",)),
            "its own work changed": (
                {"fulfillment": "AWAITING_REQUIRED_OBJECTIVES",
                 "own_fulfillment": "LIMIT_EXHAUSTED"}, self.AWAITING,
                ("obj_c",)),
            "a requirement no relation names": (
                {"fulfillment": "AWAITING_REQUIRED_OBJECTIVES"},
                self.AWAITING, ()),
        }
        for title, (stated, record, related) in sorted(cases.items()):
            with self.subTest(title):
                _out, fails = self._required(stated, record, related)
                self.assertIn("DERIVATION_MISMATCH", fails.codes())

    def test_the_validators_planted_o17_faults_are_caught(self):
        planted = [f for f in validator.FAULTS if "O17" in f[0]]
        self.assertEqual(len(planted), 2)
        for title, expected, doc, plant in planted:
            with self.subTest(title):
                self.assertEqual(doc, "fulfillment_status.json")
                _out, fails = self._closure_fails(plant)
                self.assertIn(expected, fails.codes())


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

    def _engineering(self, states, status="ACTIVE", completed=None):
        truth = self._truth(status, ["COMPLETED"])
        truth["orchestration.json"]["runs"][0]["nodes"][0]["bindings"] = []
        truth["engineering.json"] = {"runs": [{
            "orchestration_id": "run_1", "work": [
                {"sequence_id": "sq_%d" % i, "state": s}
                for i, s in enumerate(states)]}]}
        return truth, _EndStateSnap(runs={"run_1": {
            "mode": "ENGINEER_ELEVATED", "completed_utc": completed,
            "created_utc": "2026-12-03T08:17:05Z"}})

    def test_a_run_whose_units_have_no_binding_is_dated_by_its_creation(self):
        """C15: the Engineer review proof's run, left ACTIVE at 11:35:42Z
        with its contracts finished, was dated by nothing and counted before
        D-TF-79's era; its failure came after it."""
        truth, snap = self._engineering(["COMPLETED", "ABANDONED"])
        (item,) = self._items(truth, snap)
        self.assertEqual(item[:3],
                         ("2026-12-03T08:17:05Z", "run_1", "FAIL"))

    def test_an_engineering_run_with_work_unfinished_is_not_read(self):
        """C15: the realization proof's design run, left ACTIVE by a launch
        that timed out at 23:08:15Z with its project in progress."""
        truth, snap = self._engineering(["COMPLETED", "EXECUTING"])
        self.assertEqual(self._items(truth, snap), [])

    def test_a_completed_engineering_run_passes(self):
        truth, snap = self._engineering(["COMPLETED"], "COMPLETED",
                                        "2026-12-03T12:06:11Z")
        (item,) = self._items(truth, snap)
        self.assertEqual(item[:3], ("2026-12-03T12:06:11Z", "run_1", "PASS"))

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


ROUTE_TEXT = ("You are on the Luna route.\n"
              "Write gate files in {gate_pending} and say \"bash\".\n"
              "Your directory is {workspace}; a path is C:\\a\\b.\n"
              "const out = await run({ cmd: cmd, max: 8000 });\n"
              "Again, the folder: {gate_pending}.")


def _rollout(cwd, *messages):
    """A Codex rollout: its session line, then one message line for each
    (role, text), as Codex writes them. A list of texts is one message of
    several content parts, which is how Codex writes its developer setup."""
    lines = [{"type": "session_meta", "payload": {"id": "s-1", "cwd": cwd}}]
    for role, text in messages:
        lines.append({"type": "response_item", "payload": {
            "type": "message", "role": role,
            "content": [{"type": "input_text", "text": part} for part in (
                text if isinstance(text, list) else [text])]}})
    lines.append({"type": "event_msg", "payload": {"type": "task_started"}})
    return "\n".join(json.dumps(line) for line in lines).encode(
        "utf-8") + b"\n"


@unittest.skipIf(runtime.tomllib is None, "no TOML reader to read the"
                 " session's configuration layer back")
class RouteInstructionsTests(unittest.TestCase):
    """B27: a Codex route's developer instructions, from the route recorded
    with an assignment to the developer message in the session's own
    rollout. Both tools read them as Autobot stages them (routing), fills
    them and hands them over (the transport's configuration layer)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = self.tmp.name
        self.workspace = os.path.join(root, "repo")
        self.worktree = os.path.join(
            self.workspace, AutoSwarmTransport.WORKTREE_PREFIX + "one")
        self.gate = os.path.join(root, "gate")
        self.pending = os.path.join(self.gate, "pending")
        os.makedirs(self.worktree)
        os.makedirs(self.pending)
        self.transport = AutoSwarmTransport(
            None, os.path.join(root, "home"), self.workspace,
            gate_root=self.gate)
        self.execution = self._recorded(ROUTE_TEXT)

    @staticmethod
    def _recorded(text, name="luna-6-max"):
        """An assignment's execution record with the route as the Taskforce
        records it, staging ``text``."""
        return {"route": {"name": name, "provider": "codex",
                          "provider_args": ["--sandbox", "workspace-write"]
                          + routing.instruction_arguments(text)}}

    def _given(self, execution=None, worktree=None):
        """The text Codex reads for a session launched in ``worktree``:
        Autobot's own filling, written as its own configuration layer and
        read back as Codex reads it, by a TOML reader."""
        worktree = worktree or self.worktree
        args = (execution or self.execution)["route"]["provider_args"]
        kept = self.transport._place_project_settings(
            "codex", self.transport._expand_session_args(args, worktree),
            worktree)
        self.assertEqual(kept, ["--sandbox", "workspace-write"])
        layer = os.path.join(worktree, *AutoSwarmTransport.PROJECT_LAYER)
        with open(layer, "rb") as fh:
            return runtime.tomllib.loads(fh.read().decode("utf-8"))[
                routing.INSTRUCTIONS_SETTING]

    def _both(self, execution, data, cwd):
        """The fact as each tool states it; the two must be one."""
        stated = extract.instruction_facts(execution, data, cwd)
        derived = verify.route_instructions(execution, data, cwd)
        self.assertEqual(stated, derived)
        self.assertEqual(json.loads(extract.canonical(stated)),
                         json.loads(verify.canon(derived)))
        return stated

    def test_the_tools_names_and_placeholders_are_autobots(self):
        self.assertEqual(extract.INSTRUCTIONS_SETTING,
                         routing.INSTRUCTIONS_SETTING)
        self.assertEqual(verify.ROUTE_TEXT_KEY, routing.INSTRUCTIONS_SETTING)
        self.assertIn(routing.INSTRUCTIONS_SETTING,
                      AutoSwarmTransport.PROJECT_LAYER_SETTINGS)
        self.assertEqual(extract.PLACEHOLDER.pattern,
                         routing._PLACEHOLDER.pattern)
        self.assertEqual(verify.BRACED_NAME.pattern,
                         routing._PLACEHOLDER.pattern)

    def test_both_read_the_staged_text_and_name_it_as_the_driver_does(self):
        name, recorded, text = extract.staged_instructions(self.execution)
        self.assertEqual((name, text), ("luna-6-max", ROUTE_TEXT))
        self.assertTrue(recorded)
        self.assertEqual(verify.route_text(self.execution),
                         ("luna-6-max", True, ROUTE_TEXT))
        # The identity the driver prints at start-up and puts in its
        # closing report is the one a scan states.
        identity = routing.instruction_identity(ROUTE_TEXT)
        facts = self._both(self.execution, None, "")
        self.assertEqual(facts["staged"],
                         [identity["sha256"], identity["characters"]])
        self.assertEqual(facts["placeholders"],
                         ["{gate_pending}", "{workspace}"])
        # No transcript yet (a session still running): open, not failed.
        self.assertEqual(facts["result"], "UNREADABLE")
        self.assertEqual(verify.ROUTE_VERDICTS[facts["result"]], "OPEN")

    def test_the_text_autobot_hands_over_is_delivered(self):
        # As Codex wrote it on 2026-11-30 (probe session 01a22d6c...): its
        # first developer message holds the configured instructions as one
        # content part, then its skills, permissions and collaboration mode.
        given = self._given()
        data = _rollout(self.worktree, ("developer", [
            given, "<skills_instructions>...</skills_instructions>",
            "<permissions instructions>...", "<collaboration_mode>..."]),
            ("developer", "<multi_agent_role>You are /root."),
            ("user", "The task."))
        facts = self._both(self.execution, data, self.worktree)
        self.assertEqual(facts["result"], "DELIVERED")
        self.assertEqual(facts["developer_messages"], 2)
        self.assertEqual([d[0] for d in facts["delivered"]], [2])
        self.assertEqual(facts["delivered"][0][2:], [
            0, "sha256:" + hashlib.sha256(given.encode("utf-8")).hexdigest(),
            len(given)])
        self.assertEqual(facts["fills"], {"{workspace}": self.worktree,
                                          "{gate_pending}": self.pending})
        self.assertEqual(verify.ROUTE_VERDICTS[facts["result"]], "PASS")

    def test_a_delivery_may_repeat_and_end_its_lines_another_way(self):
        # Codex sends its developer setup again after a compaction; a
        # transcript may hold CRLF; a directory may be spelled in another
        # case.
        given = self._given()
        data = _rollout(self.worktree, ("developer", given),
                        ("user", "The task."),
                        ("developer", given.replace("\n", "\r\n") + "\r\n"))
        facts = self._both(self.execution, data, self.worktree.upper())
        self.assertEqual(facts["result"], "DELIVERED")
        self.assertEqual([d[0] for d in facts["delivered"]], [2, 4])

    def test_what_is_not_the_staged_text_is_not_delivered(self):
        given = self._given()
        other = os.path.join(
            self.workspace, AutoSwarmTransport.WORKTREE_PREFIX + "two")
        os.makedirs(other)
        cases = {
            "the text only as a user message": (("user", given),),
            "another developer message": (
                ("developer", "<multi_agent_mode>off"),),
            "one word changed": (
                ("developer", given.replace("Luna", "Lima")),),
            "a line dropped": (
                ("developer", "\n".join(given.split("\n")[1:])),),
            "text added after it": (("developer", given + "\nAnd more."),),
            "run together with another part": (
                ("developer", [given + "<permissions instructions>..."]),),
            "one placeholder filled two ways": (
                ("developer", given.replace(self.pending, "C:\\elsewhere",
                                            1)),),
            "the placeholders left standing": (("developer", ROUTE_TEXT),),
        }
        for label, messages in cases.items():
            with self.subTest(label):
                facts = self._both(self.execution,
                                   _rollout(self.worktree, *messages),
                                   self.worktree)
                self.assertEqual(facts["result"], "MISSING")
                self.assertEqual(facts["delivered"], [])
                self.assertEqual(verify.ROUTE_VERDICTS[facts["result"]],
                                 "FAIL")
        with self.subTest("filled for another session's directory"):
            facts = self._both(
                self.execution, _rollout(self.worktree, (
                    "developer", self._given(worktree=other))),
                self.worktree)
            self.assertEqual(facts["result"], "MISFILLED")
            self.assertEqual(facts["fills"]["{workspace}"], other)
            self.assertEqual(verify.ROUTE_VERDICTS[facts["result"]], "FAIL")

    def test_a_route_that_stages_nothing_is_not_judged(self):
        data = _rollout(self.worktree, ("developer", "anything"))
        for execution in ({}, {"route": None}, {"route": {
                "name": "opus-4-6-1m",
                "provider_args": ["--dangerously-skip-permissions"]}},
                {"route": {"name": "luna-6-max", "provider_args": [
                    "-c", "model_reasoning_effort=\"high\"", "-c"]}}):
            with self.subTest(str(execution)[:40]):
                facts = self._both(execution, data, self.worktree)
                self.assertEqual(facts["result"], "NOT_STAGED")
                self.assertIsNone(facts["staged"])
                self.assertEqual(facts["developer_messages"], 1)
                self.assertNotIn(facts["result"], verify.ROUTE_VERDICTS)

    def test_an_argument_that_is_no_string_stays_open(self):
        for value in ("'a TOML literal string'", "", "42", "[1]",
                      "\"unended"):
            with self.subTest(value):
                execution = {"route": {"name": "luna-6-max", "provider_args": [
                    "-c", "developer_instructions=" + value]}}
                facts = self._both(execution, _rollout(self.worktree),
                                   self.worktree)
                self.assertEqual(facts["result"], "UNPARSED")
                self.assertEqual(verify.ROUTE_VERDICTS[facts["result"]],
                                 "OPEN")

    def test_a_text_without_placeholders_is_delivered_as_it_is(self):
        execution = self._recorded("Plain text.\nTwo lines.")
        facts = self._both(execution, _rollout(self.worktree, (
            "developer", self._given(execution))), self.worktree)
        self.assertEqual((facts["result"], facts["fills"]),
                         ("DELIVERED", {}))
        facts = self._both(execution, _rollout(self.worktree, (
            "developer", "Plain text.\nTwo lines!")), self.worktree)
        self.assertEqual(facts["result"], "MISSING")

    def test_the_configured_text_is_recognized(self):
        """The text config.toml ships for the Luna route, staged, filled and
        handed over by Autobot, is delivered by both tools' reading; with
        one character lost it is not."""
        from pathlib import Path
        policy = routing.RoutingPolicy.from_config(
            runtime._load_config(Path(ROOT))["routing"])
        staged = [r for r in policy.instructions()]
        self.assertTrue(staged)
        for name in staged:
            with self.subTest(name):
                route = policy.route(name)
                execution = {"route": {
                    "name": name, "provider": route["provider"],
                    "provider_args": list(route["provider_args"])}}
                args = execution["route"]["provider_args"]
                self.transport._place_project_settings(
                    "codex", self.transport._expand_session_args(
                        args, self.worktree), self.worktree)
                layer = os.path.join(self.worktree,
                                     *AutoSwarmTransport.PROJECT_LAYER)
                with open(layer, "rb") as fh:
                    given = runtime.tomllib.loads(fh.read().decode("utf-8"))[
                        routing.INSTRUCTIONS_SETTING]
                facts = self._both(execution, _rollout(self.worktree, (
                    "developer", given)), self.worktree)
                self.assertEqual(facts["result"], "DELIVERED")
                identity = policy.instructions()[name]
                self.assertEqual(facts["staged"], [identity["sha256"],
                                                   identity["characters"]])
                facts = self._both(execution, _rollout(self.worktree, (
                    "developer", given[:200] + given[201:])), self.worktree)
                self.assertEqual(facts["result"], "MISSING")

    def test_a_fault_feeds_the_check(self):
        self.assertEqual(len(verify.FAULTS), len(verify.FAULT_FEEDS))
        at = verify.FAULT_FEEDS.index("ROUTE_INSTRUCTIONS")
        _title, expected, doc, plant = verify.FAULTS[at]
        facts = {"sessions": [{"route_instructions": self._both(
            self.execution, _rollout(self.worktree), self.worktree)}]}
        self.assertEqual(facts["sessions"][0]["route_instructions"][
            "result"], "MISSING")
        plant(facts)
        self.assertEqual((doc, expected), ("sessions.json", "FACT_MISMATCH"))
        self.assertEqual(facts["sessions"][0]["route_instructions"][
            "result"], "DELIVERED")


class RequirementFileTests(unittest.TestCase):

    KNOWN = {"CONTRACT_MARK", "TERMINAL_CLAIM", "TERMINAL_EXACT_PATH",
             "REVISION_SELECTION", "INPUTS_AS_ACCEPTED", "INPUTS_READ",
             "CORRECTIONS_CARRIED", "STAGED_PARTS", "NOTE_MARK",
             "RESULT_NAMES_NO_REVIEW", "GATE_COVERAGE", "SESSION_IDENTITY",
             "REVIEW_JUDGMENT", "ARTIFACT_IN_STORE", "CORRECTIONS_LEDGER",
             "FULFILLMENT_RECORDED", "SCAN_LIFECYCLE", "ROUTE_INSTRUCTIONS",
             "PART_CHAIN", "ROUTE_IDENTITY", "LAUNCH_IDENTITY",
             "END_STATE_CONVERGED", "ENVIRONMENT_EVIDENCE",
             "ENVIRONMENT_DIAGNOSIS",
             "OWN_GATE_IDS"} | set(verify.MAIL_KINDS) | set(
                 verify.REALIZATION_KINDS) | set(verify.PUBLICATION_KINDS) \
        | set(verify.ENGINEERING_KINDS) | set(verify.SU_KINDS) \
        | set(verify.CH_KINDS) | set(verify.PE_KINDS) \
        | set(verify.SEAT_KINDS) | set(verify.DA_KINDS) \
        | set(verify.AU_KINDS) | set(verify.RS_KINDS)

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
                    self.assertIn(p.get("applies_to", "any"), (
                        "any", "governed", "lent", "revision", "staged",
                        # Correction C11 (work order 5, section 16).
                        "governed_read_only"))
                    self.assertIn(p.get("era_basis", "attempt_created"), (
                        "attempt_created", "record_frozen",
                        "decision_created", "run_completed",
                        "scan_requested", "launch_started", "halted",
                        "message_created",
                        # Work order 2026-12-02: each realization item is
                        # dated by its own subject.
                        "run_created", "cycle_recorded", "request_filed",
                        "finding_admitted", "candidate_created",
                        "candidate_decided", "relation_created",
                        # Work order 4: a wait at the publication boundary
                        # is dated by the instant its sequence was
                        # VERIFIED.
                        "sequence_verified",
                        # Work order 5: a standing grant or a self-update
                        # is dated by its record.
                        "event_recorded"))

    def test_a_row_naming_its_frozen_paths_keeps_every_authority_surface(
            self):
        """A row may name the paths its commit must not touch in place of
        the scan's default (all of src/autobot/ and src/contract_library/),
        with its basis, and never fewer than I-33's frozen authority
        surfaces (problems.FROZEN_AUTHORITY_PATHS): a commit that touches a
        surface still fails its mechanism."""
        folder = os.path.join(ROOT, ".verification", "requirements")
        named = []
        for name in sorted(n for n in os.listdir(folder)
                           if n.endswith(".json")):
            with open(os.path.join(folder, name), encoding="utf-8") as fh:
                doc = json.load(fh)
            if "frozen_paths" not in doc:
                continue
            named.append(name)
            with self.subTest(name):
                self.assertTrue(doc.get("frozen_paths_basis"))
                for surface in problems.FROZEN_AUTHORITY_PATHS:
                    self.assertTrue(any(
                        surface == p.rstrip("/") or
                        surface.startswith(p.rstrip("/") + "/")
                        for p in doc["frozen_paths"]), surface)
                touched = ["src/autobot/sequencer.py",
                           "src/autobot/schemas_chapter3/x.json",
                           "src/contract_library/__init__.py"]
                self.assertEqual(
                    [t for t in touched if any(
                        t.startswith(f) for f in doc["frozen_paths"])],
                    touched)
        # D-TF-99 (work order 5): the transport fills one more placeholder.
        # D-TF-102 (its commit is D-TF-103's to D-TF-105's too): the Git
        # adapter reads both paths of a renamed file.
        self.assertEqual(named, ["D-TF-102.json", "D-TF-103.json",
                                 "D-TF-104.json", "D-TF-105.json",
                                 "D-TF-82.json", "D-TF-83.json",
                                 "D-TF-99.json"])


class LiveFolderTests(unittest.TestCase):
    """The gate's decision folder is read live by both tools. A session
    still running writes to it between the two readings, so both read it as
    of one instant the scan states (the B26 production run: 14 of its first
    23 scans carried FACT_MISMATCH from one running session's folder)."""

    SESSION = "sess-1"
    AS_OF = "2026-12-01T03:44:50.300187Z"

    def _gate(self, tmp, stamps):
        folder = os.path.join(tmp, "evidence", "integrity", "sessions",
                              self.SESSION, "commands")
        os.makedirs(folder)
        for n, stamp in enumerate(stamps):
            doc = {"tool_use_id": "tool_%d" % n, "verdict": "ALLOW"}
            if stamp is not None:
                doc["timestamp_utc"] = stamp
            with open(os.path.join(folder, "tool_%d.decision.json" % n), "w",
                      encoding="utf-8") as fh:
                json.dump(doc, fh)
        return tmp

    def _ids(self, listing):
        return [row[0] for row in listing]

    def test_a_decision_stamped_after_the_scan_is_passed_over_by_both(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._gate(tmp, ["2026-12-01T03:44:49.9999999Z",
                                    "2026-12-01T03:44:50.3001870Z",
                                    "2026-12-01T03:44:50.3001871Z",
                                    "2026-12-01T03:45:10.0000000Z"])
            stated = extract.gate_folder(root, self.SESSION, self.AS_OF)
            derived = verify.gate_files(root, self.SESSION, self.AS_OF)
        self.assertEqual(self._ids(stated), ["tool_0", "tool_1"])
        self.assertEqual(stated, derived)

    def test_a_decision_written_between_the_two_readings_changes_neither(
            self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._gate(tmp, ["2026-12-01T03:44:40.0000000Z"])
            stated = extract.gate_folder(root, self.SESSION, self.AS_OF)
            # The session, still running, has a command admitted now.
            late = os.path.join(root, "evidence", "integrity", "sessions",
                                self.SESSION, "commands",
                                "tool_9.decision.json")
            with open(late, "w", encoding="utf-8") as fh:
                json.dump({"tool_use_id": "tool_9", "verdict": "ALLOW",
                           "timestamp_utc": "2026-12-01T03:44:58.1234567Z"},
                          fh)
            derived = verify.gate_files(root, self.SESSION, self.AS_OF)
            unbounded = verify.gate_files(root, self.SESSION)
        self.assertEqual(stated, derived)
        self.assertEqual(len(unbounded), 2, "the race, without the instant")

    def test_an_unstamped_decision_and_an_unstated_instant_bound_nothing(
            self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._gate(tmp, [None, "2026-12-01T09:00:00.0000000Z"])
            self.assertEqual(self._ids(extract.gate_folder(
                root, self.SESSION, self.AS_OF)), ["tool_0"])
            # A scan taken by tools that state no instant reads as before.
            self.assertEqual(len(extract.gate_folder(root, self.SESSION)), 2)
            self.assertEqual(len(verify.gate_files(root, self.SESSION)), 2)

    def test_instants_order_whatever_their_fraction(self):
        for tool in (extract, verify):
            key = tool.instant_key
            self.assertLess(key("2026-12-01T03:44:50Z"),
                            key("2026-12-01T03:44:50.1Z"))
            self.assertEqual(key("2026-12-01T03:44:50.3Z"),
                             key("2026-12-01T03:44:50.3000000Z"))
            self.assertLess(key("2026-12-01T03:44:50.300187Z"),
                            key("2026-12-01T03:44:50.3001871Z"))


# ------------------------------------------------------------ mail (D-TF-82)

def _mail_at(minutes):
    return "2026-12-01T%02d:%02d:00.000Z" % (10 + minutes // 60,
                                             minutes % 60)


class _MailWorld:
    """One run's mail made by the runtime's own router (D-TF-82): a
    session's question collected from its outbox; the Engineer's reading
    and its forward; the Delegator's reading and its answer, which reaches
    the asker; a notice to the run; a session launched later and given it
    at launch, reading it and answering it from its outbox while it runs
    (its read recorded from its transcript as it stood before the answer
    was collected, D-TF-83); the asker's read of the answer, shown by the
    transcript admitted at its end; and the Delegator acknowledging the
    later session's answer."""

    SESSIONS = (("at_inv", "sq_inv", "nd_inv", "research", "investigator",
                 "EXECUTING", "2026-12-01T09:00:00Z"),
                ("at_rev", "sq_rev", "nd_rev", "verification", "reviewer",
                 "EXECUTING", "2026-12-01T09:01:00Z"),
                ("at_late", "sq_late", "nd_late", "research", "investigator",
                 "SETTLED", "2026-12-01T10:30:00Z"))

    def __init__(self, tmp):
        from autobot import Store
        from intelligence import mail as mail_lib
        from intelligence.planstore import PlanStore
        self.mail = mail_lib
        self.tmp = tmp
        self.plan_path = os.path.join(tmp, "intelligence.db")
        self.auth_path = os.path.join(tmp, "autobot.db")
        self.store_root = os.path.join(tmp, "store")
        PlanStore(self.plan_path).close()
        raw = sqlite3.connect(self.plan_path)
        t0 = _mail_at(0)
        raw.execute("INSERT INTO objectives (objective_id, text, authored_by,"
                    " status, created_utc) VALUES ('obj_1', 'Survey.',"
                    " 'operator', 'ACTIVE', ?)", (t0,))
        raw.execute("INSERT INTO orchestration_runs (orchestration_id,"
                    " objective_id, mode, status, created_utc, created_by)"
                    " VALUES ('run_1', 'obj_1', 'ORCHESTRATOR_ELEVATED',"
                    " 'ACTIVE', ?, 'test')", (t0,))
        for n, (att, seq, node, cap, role, status, sel) in enumerate(
                self.SESSIONS):
            raw.execute("INSERT INTO orchestration_nodes (node_id,"
                        " orchestration_id, node_key, status, created_utc)"
                        " VALUES (?, 'run_1', ?, 'EXECUTING', ?)",
                        (node, node[3:], t0))
            raw.execute("INSERT INTO orchestration_authority_bindings"
                        " (binding_id, node_id, sequence_id, status,"
                        " bound_utc) VALUES (?, ?, ?, 'ACTIVE', ?)",
                        ("ob_%d" % n, node, seq, t0))
            raw.execute(
                "INSERT INTO project_assignments (assignment_id,"
                " specialist_id, sequence_id, attempt_ordinal, attempt_id,"
                " objective_id, capability, role, provider, selection_path,"
                " decided_by, selected_reason, standing_at_assignment,"
                " status, selected_utc) VALUES (?, 'sp_1', ?, 1, ?, 'obj_1',"
                " ?, ?, 'codex', 'RETAINED_SEAT', 'TASKFORCE', 'r',"
                " 'ESTABLISHED', ?, ?)",
                ("pa_%d" % n, seq, att, cap, role, status, sel))
        raw.commit()
        raw.close()
        auth = sqlite3.connect(self.auth_path)
        auth.execute("CREATE TABLE attempt_witnesses (attempt_id TEXT,"
                     " witness_kind TEXT, content_sha256 TEXT, admitted_utc"
                     " TEXT, admission_id INTEGER)")
        auth.commit()
        auth.close()
        self.store = Store(self.store_root)
        self.plan = PlanStore(self.plan_path)
        try:
            self._converse(mail_lib)
        finally:
            self.plan.close()

    def _row(self, mid):
        return self.plan.conn.execute("SELECT * FROM mail_messages WHERE"
                                      " message_id = ?", (mid,)).fetchone()

    def _read_by(self, router, role, box, ids, at, digest):
        rid, address = router.record_reasoning(at, role, box, digest, {
            "messages": [{"message_id": m,
                          "body_sha256": self._row(m)["body_sha256"]}
                         for m in ids]})
        router.observed_by_role(at, box, ids, rid, address)
        return rid

    def _converse(self, mail_lib):
        router = mail_lib.Router(self.plan, store=self.store)
        self.q1 = router.collect_outbox(_mail_at(0), "at_inv", "call_inv", [(
            "q.json", json.dumps({"type": "QUESTION", "to": "ENGINEER",
                                  "subject": "Scope",
                                  "body": "Should part 3 be its own"
                                          " unit?"}).encode("utf-8"))])[0][
            "message_id"]
        rid_e = self._read_by(router, "ENGINEER", "ENGINEER@obj_1", [self.q1],
                              _mail_at(1), "sha256:e1")
        self.fwd = router.forward(_mail_at(2), "ENGINEER@obj_1", self.q1,
                                  "ORCHESTRATOR@run_1",
                                  "a planning question",
                                  reasoning_id=rid_e)["message_id"]
        rid_o = self._read_by(router, "ORCHESTRATOR", "ORCHESTRATOR@run_1",
                              [self.fwd], _mail_at(3), "sha256:o1")
        self.ans = router.send(
            _mail_at(4), "ORCHESTRATOR@run_1", "ANSWER",
            "Keep part 3 in this unit.\nIt shares the catalog's \"seeds\".",
            in_reply_to=self.fwd, action="ANSWER",
            reasoning_id=rid_o)["messages"][0]
        sent = router.send(_mail_at(20), "ORCHESTRATOR@run_1", "NOTICE",
                           "The catalog is back.", scope="run",
                           target="run_1")
        self.notice = sent["notice_id"]
        self.copy_inv = sent["messages"][0]
        staged = router.project_inbox(_mail_at(21), "at_inv", "call_inv",
                                      mode="LIVE")
        router.session_delivered(_mail_at(21), "at_inv",
                                 staged["message_ids"])
        self.files_inv = dict(staged["files"])
        self.plan.conn.execute("UPDATE project_assignments SET status ="
                               " 'DISPATCHED' WHERE attempt_id = 'at_late'")
        router.deliver_at_launch(_mail_at(31), "at_late")
        staged = router.project_inbox(_mail_at(31), "at_late", "call_late",
                                      mode="LAUNCH")
        router.session_delivered(_mail_at(31), "at_late",
                                 staged["message_ids"])
        self.copy_late = staged["message_ids"][0]
        self.files_late = dict(staged["files"])
        answer_file = next(data for name, data in self.files_inv.items()
                           if name.endswith("-answer.json"))
        transcript = "\n".join(json.dumps(r) for r in (
            {"type": "session_meta", "id": "s-inv"},
            {"type": "function_call_output",
             "output": answer_file.decode("utf-8")})).encode("utf-8")
        self.transcript = self.store.put(transcript)
        auth = sqlite3.connect(self.auth_path)
        auth.execute("INSERT INTO attempt_witnesses VALUES ('at_inv',"
                     " 'obj-13', ?, ?, 1)", (self.transcript, _mail_at(40)))
        auth.commit()
        auth.close()
        router.observe_session_reads(_mail_at(40), "at_inv", transcript,
                                     self.transcript)
        # The later session reads the notice it was given at launch and
        # answers it while it runs. Its read is recorded from its transcript
        # as it stood before its outbox was collected (D-TF-83); the
        # transcript admitted at its end begins with those bytes.
        copy_file = next(data for name, data in self.files_late.items()
                         if name != mail_lib.INDEX_FILE)
        self.live_late = "".join(json.dumps(r) + "\n" for r in (
            {"timestamp": _mail_at(31), "type": "session_meta",
             "id": "s-late"},
            {"timestamp": _mail_at(43), "type": "function_call_output",
             "output": copy_file.decode("utf-8")})).encode("utf-8")
        router.observe_session_reads(_mail_at(44), "at_late",
                                     self.live_late, live=True)
        self.reply_late = router.collect_outbox(
            _mail_at(45), "at_late", "call_late", [(
                "r.json", json.dumps({
                    "type": "ANSWER", "in_reply_to": self.copy_late,
                    "body": "Seen; I start with the catalog."}).encode(
                        "utf-8"))])[0]["message_id"]
        transcript_late = self.live_late + (json.dumps({
            "timestamp": _mail_at(48), "type": "agent_message",
            "message": "The catalog part is done."}) + "\n").encode("utf-8")
        self.transcript_late = self.store.put(transcript_late)
        auth = sqlite3.connect(self.auth_path)
        auth.execute("INSERT INTO attempt_witnesses VALUES ('at_late',"
                     " 'obj-13', ?, ?, 2)", (self.transcript_late,
                                             _mail_at(52)))
        auth.commit()
        auth.close()
        rid_o2 = self._read_by(router, "ORCHESTRATOR", "ORCHESTRATOR@run_1",
                               [self.reply_late], _mail_at(50), "sha256:o2")
        router.close(_mail_at(50), self.reply_late, mail_lib.ACKNOWLEDGED,
                     "noted", actor="ORCHESTRATOR@run_1",
                     reasoning_id=rid_o2)

    SESSION_TIMES = {"sessions": [
        {"attempt_id": "at_inv", "created_utc": "2026-12-01T09:00:00Z"},
        {"attempt_id": "at_rev", "created_utc": "2026-12-01T09:01:00Z"},
        {"attempt_id": "at_late", "created_utc": "2026-12-01T10:31:00Z"}]}

    def copy(self, name):
        import shutil
        folder = os.path.join(self.tmp, name)
        os.makedirs(folder)
        for f in ("intelligence.db", "autobot.db"):
            shutil.copyfile(os.path.join(self.tmp, f),
                            os.path.join(folder, f))
        return folder

    def derived(self, folder=None):
        folder = folder or self.tmp
        snaps = {n: verify.Snapshot(os.path.join(folder, n))
                 for n in ("intelligence.db", "autobot.db")}
        try:
            d = object.__new__(verify.Derivation)
            d.intel, d.auth = snaps["intelligence.db"], snaps["autobot.db"]
            d.store = verify.Store(self.store_root)
            return d.mail()
        finally:
            for s in snaps.values():
                s.conn.close()

    def extracted(self):
        conns = {}
        for n in ("intelligence.db", "autobot.db"):
            conns[n] = sqlite3.connect(os.path.join(self.tmp, n))
            conns[n].row_factory = sqlite3.Row
        try:
            ledger = object.__new__(extract.Ledger)
            ledger.intel, ledger.auth = conns["intelligence.db"], \
                conns["autobot.db"]
            ledger.rows = extract.Rows(conns)
            ledger.store = extract.Store(self.store_root)
            return ledger.mail()
        finally:
            for c in conns.values():
                c.close()

    def checks(self, doc):
        return verify.mail_checks({"mail.json": doc,
                                   "sessions.json": self.SESSION_TIMES})

    def insert(self, conn, mailbox, sender, kind, body, objective="obj_1",
               run="run_1", in_reply_to=None, forward_of=None, binding=None):
        """A message written straight into a copy, chained as the router
        chains one (a fault the router itself would not make)."""
        last = conn.execute("SELECT message_id, ordinal FROM mail_messages"
                            " WHERE mailbox = ? ORDER BY ordinal DESC LIMIT"
                            " 1", (mailbox,)).fetchone()
        ordinal = (last[1] + 1) if last else 1
        body_sha = "sha256:" + hashlib.sha256(body.encode()).hexdigest()
        mid = self.mail.message_id(mailbox, ordinal, sender, kind,
                                   in_reply_to, body_sha)
        at = _mail_at(55)
        conn.execute(
            "INSERT INTO mail_messages (message_id, mailbox, ordinal,"
            " previous_message_id, sender, recipient, kind, in_reply_to,"
            " body, body_sha256, objective_id, orchestration_id,"
            " created_utc, status, status_utc, forward_of, sender_binding,"
            " requires_response) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
            " ?, 'ADMITTED', ?, ?, ?, 0)",
            (mid, mailbox, ordinal, last[0] if last else None, sender,
             mailbox, kind, in_reply_to, body, body_sha, objective, run, at,
             at, forward_of, json.dumps(binding) if binding else None))
        for status in ("CREATED", "ADMITTED"):
            conn.execute("INSERT INTO mail_events (message_id, status,"
                         " recorded_utc, actor) VALUES (?, ?, ?, ?)",
                         (mid, status, at, sender))
        return mid


class MailVerificationTests(unittest.TestCase):
    """D-TF-82: both tools state the same mail; a chain as the runtime made
    it passes every mail check; each planted fault is caught by the check
    it breaks."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.world = _MailWorld(cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_both_tools_state_the_same_mail(self):
        stated, derived = self.world.extracted(), self.world.derived()
        self.assertEqual(json.dumps(stated, sort_keys=True),
                         json.dumps(derived, sort_keys=True))
        self.assertEqual(len(derived["messages"]), 7)
        self.assertEqual(len(derived["forwards"]), 1)
        self.assertEqual(len(derived["deliveries"]), 3)
        self.assertEqual(len(derived["collections"]), 2)

    def test_the_chain_as_the_runtime_made_it_passes_every_check(self):
        items = self.world.checks(self.world.derived())
        failing = [(i["subject"], i["problems"]) for i in items
                   if "FAIL" in i["checks"].values()]
        self.assertEqual(failing, [])
        seen = {k for i in items for k, v in i["checks"].items()
                if v == "PASS"}
        self.assertEqual(seen, set(verify.MAIL_KINDS))

    def _caught(self, kind, sql=None, doc=None, store_put=None):
        w = self.world
        folder = w.copy("fault-%d" % len(os.listdir(w.tmp)))
        if sql is not None:
            conn = sqlite3.connect(os.path.join(folder, "intelligence.db"))
            try:
                sql(conn)
                conn.commit()
            finally:
                conn.close()
        derived = w.derived(folder)
        if doc is not None:
            doc(derived)
        items = w.checks(derived)
        return [i["problems"] for i in items
                if i["checks"].get(kind) == "FAIL"]

    def test_each_planted_mail_fault_is_caught(self):
        w = self.world
        late = _mail_at(30)

        def delivery_of(conn, mid):
            return conn.execute("SELECT * FROM mail_deliveries WHERE"
                                " message_id = ?", (mid,)).fetchone()

        def other_bytes(conn):
            data = json.dumps({"message_id": w.ans,
                               "body": "Something else."}).encode("utf-8")
            address = w.store.put(data)
            conn.execute("UPDATE mail_deliveries SET address = ?,"
                         " delivery_sha256 = ? WHERE message_id = ?",
                         (address, address, w.ans))

        def duplicate_delivery(conn):
            row = delivery_of(conn, w.ans)
            conn.execute("INSERT INTO mail_deliveries (delivery_id,"
                         " message_id, attempt_id, call_id, mode, file_name,"
                         " delivery_sha256, address, index_sha256,"
                         " index_address, staged_utc, delivered_utc) SELECT"
                         " 'md_dup', message_id, 'at_rev', call_id, mode,"
                         " file_name, delivery_sha256, address, index_sha256,"
                         " index_address, staged_utc, delivered_utc FROM"
                         " mail_deliveries WHERE delivery_id = ?", (row[0],))

        def false_read(conn):
            conn.execute("INSERT INTO mail_events (message_id, status,"
                         " recorded_utc, actor, evidence) VALUES (?,"
                         " 'OBSERVED_READ', ?, 'SESSION@at_inv', ?)",
                         (w.copy_inv, _mail_at(41), json.dumps(
                             {"transcript": w.transcript})))
            conn.execute("UPDATE mail_messages SET status = 'OBSERVED_READ'"
                         " WHERE message_id = ?", (w.copy_inv,))

        def read_in(conn, data, sha=None):
            """The later session's read said to be observed in ``data``."""
            row = conn.execute("SELECT event_id, evidence FROM mail_events"
                               " WHERE message_id = ? AND status ="
                               " 'OBSERVED_READ'", (w.copy_late,)).fetchone()
            evidence = json.loads(row[1])
            evidence["transcript_prefix"] = {
                "bytes": len(data), "sha256": sha or "sha256:" +
                hashlib.sha256(data).hexdigest()}
            conn.execute("UPDATE mail_events SET evidence = ? WHERE event_id"
                         " = ?", (json.dumps(evidence), row[0]))

        def other_prefix(conn):
            read_in(conn, w.live_late, "sha256:" + "d" * 64)

        faults = [
            ("altered content after routing", "MAIL_CHAIN",
             lambda c: c.execute("UPDATE mail_messages SET body = body ||"
                                 " ' (altered)' WHERE message_id = ?",
                                 (w.q1,)), None),
            ("sender spoofing", "MAIL_BINDING",
             lambda c: c.execute("UPDATE mail_messages SET sender ="
                                 " 'SESSION@at_rev' WHERE message_id = ?",
                                 (w.q1,)), None),
            ("wrong mailbox recipient", "MAIL_BINDING",
             lambda c: c.execute("UPDATE mail_messages SET mailbox ="
                                 " 'SESSION@at_ghost', recipient ="
                                 " 'SESSION@at_ghost' WHERE message_id = ?",
                                 (w.ans,)), None),
            ("duplicate message id", "MAIL_CHAIN", None,
             lambda d: d["messages"].append(dict(d["messages"][0]))),
            ("duplicate delivery", "MAIL_LIFECYCLE", duplicate_delivery,
             None),
            ("missing staging record", "MAIL_LIFECYCLE",
             lambda c: c.execute("DELETE FROM mail_deliveries WHERE"
                                 " message_id = ?", (w.ans,)), None),
            ("missing delivery", "MAIL_LIFECYCLE",
             lambda c: c.execute("DELETE FROM mail_events WHERE message_id ="
                                 " ? AND status = 'DELIVERED'", (w.ans,)),
             None),
            ("staged bytes different from admitted bytes", "MAIL_LIFECYCLE",
             other_bytes, None),
            ("false OBSERVED_READ", "MAIL_READ", false_read, None),
            ("reply linked to the wrong message", "MAIL_REPLY",
             lambda c: c.execute("UPDATE mail_messages SET in_reply_to = ?"
                                 " WHERE message_id = ?", (w.q1, w.ans)),
             None),
            ("lost forward provenance", "MAIL_FORWARD",
             lambda c: c.execute("DELETE FROM mail_forwards"), None),
            ("expired notice delivered as active", "MAIL_NOTICE",
             lambda c: (c.execute("UPDATE mail_notices SET expires_utc = ?",
                                  (late,)),
                        c.execute("UPDATE mail_notice_intervals SET end_utc"
                                  " = ?", (late,))), None),
            ("withdrawn notice delivered", "MAIL_NOTICE",
             lambda c: c.execute("UPDATE mail_notices SET closed_utc = ?,"
                                 " closed_status = 'WITHDRAWN'", (late,)),
             None),
            ("Engineer message routed to the Orchestrator without a forward"
             " record", "MAIL_FORWARD",
             lambda c: w.insert(c, "ORCHESTRATOR@run_1", "ENGINEER@obj_1",
                                "FORWARD", "Should part 3 be its own unit?",
                                forward_of=w.q1), None),
            ("Orchestrator message routed to the Engineer without"
             " provenance", "MAIL_FORWARD",
             lambda c: w.insert(c, "ENGINEER@obj_1", "ORCHESTRATOR@run_1",
                                "FORWARD", "Seen; I start with the catalog.",
                                run=None, forward_of=w.reply_late), None),
            ("session-to-session route admitted", "MAIL_POLICY",
             lambda c: w.insert(c, "SESSION@at_rev", "SESSION@at_inv",
                                "QUESTION", "Which seed?",
                                binding={"attempt_id": "at_inv"}), None),
            ("run mailbox surviving the wrong run", "MAIL_BINDING",
             lambda c: c.execute("UPDATE mail_messages SET orchestration_id"
                                 " = 'run_2' WHERE message_id = ?",
                                 (w.fwd,)), None),
            ("Engineer mailbox bound to the wrong objective", "MAIL_BINDING",
             lambda c: c.execute("UPDATE mail_messages SET objective_id ="
                                 " 'obj_2' WHERE message_id = ?", (w.q1,)),
             None),
            ("a message disposed of by another role", "MAIL_REPLY",
             lambda c: c.execute("UPDATE mail_events SET actor ="
                                 " 'ENGINEER@obj_1' WHERE message_id = ? AND"
                                 " status = 'ACKNOWLEDGED'",
                                 (w.reply_late,)), None),
            # D-TF-83.
            ("a live read in bytes the admitted transcript does not begin"
             " with", "MAIL_READ", other_prefix, None),
            ("a read recorded from a transcript cut before it", "MAIL_READ",
             lambda c: read_in(c, w.live_late[
                 :w.live_late.index(b"\n") + 1]), None),
            ("an answered message whose read was never recorded",
             "MAIL_ANSWER_READ",
             lambda c: c.execute("DELETE FROM mail_events WHERE message_id ="
                                 " ? AND status = 'OBSERVED_READ'",
                                 (w.copy_late,)), None),
        ]
        self.assertGreaterEqual(len(faults), 18)
        for title, kind, sql, doc in faults:
            with self.subTest(title):
                self.assertTrue(self._caught(kind, sql, doc), title)

    def test_the_matrix_plants_its_mail_faults_in_these_facts(self):
        derived = self.world.derived()
        planted = [f for f in verify.FAULTS if f[2] == "mail.json"]
        self.assertEqual(len(planted), 12)
        for title, code, _doc, plant in planted:
            with self.subTest(title):
                doc = json.loads(json.dumps(derived))
                plant(doc)
                self.assertNotEqual(json.dumps(doc, sort_keys=True),
                                    json.dumps(derived, sort_keys=True))
                self.assertEqual(code, "FACT_MISMATCH")


class _MailSource:
    """What the package validator's mail check reads: the generation's copy
    of the plan store and the scan's MAIL_* verdicts."""

    def __init__(self, intel, items):
        self.intel, self._items = intel, items

    def mail_items(self):
        return self._items


class PackageMailTests(unittest.TestCase):
    """D-TF-82 in a package: the producer states the objective's mail and
    traces both directions from the records; the validator derives the
    same from the generation's copy with its own code; each planted mail
    fault is caught."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.world = _MailWorld(cls.tmp.name)
        cls.doc = cls.world.derived()
        cls.items = cls.world.checks(cls.doc)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def stated(self, objective="obj_1", doc=None, items=None):
        return dict(producer.mail_document(
            doc or self.doc, self.items if items is None else items,
            objective), objective_id=objective)

    def validated(self, stated, folder=None, items=None):
        snap = verify.Snapshot(os.path.join(folder or self.world.tmp,
                                            "intelligence.db"))
        try:
            fails = validator.Fails()
            out = validator.check_mail({"mail.json": stated}, _MailSource(
                snap, self.items if items is None else items), fails)
        finally:
            snap.conn.close()
        return out, fails

    def test_both_directions_are_traced_from_the_records(self):
        w, doc = self.world, self.stated()
        self.assertEqual(doc["verdict"], "PASS")
        asked = doc["directions"][producer.ASKED]
        self.assertTrue(asked["shown"], asked["missing"])
        self.assertEqual((asked["question"], asked["forward_message"],
                          asked["reply"]), (w.q1, w.fwd, w.ans))
        noticed = doc["directions"][producer.NOTICED]
        self.assertTrue(noticed["shown"], noticed["missing"])
        self.assertEqual((noticed["notice"], noticed["copy"],
                          noticed["answer"]),
                         (w.notice, w.copy_late, w.reply_late))
        self.assertEqual(doc["counts"]["messages"], 7)
        self.assertEqual((doc["failing"], doc["unchecked"]), ([], []))
        self.assertTrue(all(r["checks"] for r in doc["messages"]))

    def test_the_validator_derives_the_same_mail(self):
        out, fails = self.validated(self.stated())
        self.assertEqual(fails.items, [])
        self.assertEqual(out["mail"], "PASS")
        self.assertEqual(out["directions"], {producer.ASKED: True,
                                             producer.NOTICED: True})

    def test_an_objective_without_mail_is_not_applicable(self):
        doc = self.stated("obj_none")
        self.assertEqual(doc["verdict"], "NOT_APPLICABLE")
        self.assertFalse(doc["directions"][producer.ASKED]["shown"])
        _out, fails = self.validated(doc)
        self.assertEqual(fails.items, [])

    def test_an_unacknowledged_answer_leaves_its_direction_unshown(self):
        w = self.world
        folder = w.copy("unacknowledged")
        conn = sqlite3.connect(os.path.join(folder, "intelligence.db"))
        try:
            conn.execute("DELETE FROM mail_events WHERE message_id = ? AND"
                         " status = 'ACKNOWLEDGED'", (w.reply_late,))
            conn.execute("DELETE FROM mail_actions WHERE message_id = ?",
                         (w.reply_late,))
            conn.execute("UPDATE mail_messages SET status = 'OBSERVED_READ'"
                         " WHERE message_id = ?", (w.reply_late,))
            conn.commit()
        finally:
            conn.close()
        doc = w.derived(folder)
        items = w.checks(doc)
        stated = self.stated(doc=doc, items=items)
        noticed = stated["directions"][producer.NOTICED]
        self.assertFalse(noticed["shown"])
        self.assertEqual(noticed["missing"],
                         ["the answer acknowledged by the Delegator"])
        self.assertTrue(stated["directions"][producer.ASKED]["shown"])
        self.assertIn(stated["verdict"], ("OPEN", "FAIL"))
        out, fails = self.validated(stated, folder=folder, items=items)
        self.assertEqual(fails.items, [])
        self.assertEqual(out["mail"], stated["verdict"])

    def test_each_planted_mail_fault_is_caught(self):
        planted = [f for f in validator.FAULTS if f[2] == "mail.json"]
        self.assertEqual(len(planted), 4)
        for title, expected, _doc, plant in planted:
            with self.subTest(title):
                stated = json.loads(json.dumps(self.stated()))
                plant(stated)
                self.assertNotEqual(json.dumps(stated, sort_keys=True),
                                    json.dumps(self.stated(),
                                               sort_keys=True))
                _out, fails = self.validated(stated)
                self.assertIn(expected, fails.codes())


class _RealizationWorld:
    """The three realizations and the boundary from a finding to an
    objective, made by the runtime's own driver (work order 2026-12-02):
    - a design objective (ENGINEER_ELEVATED, two design constraints): its
      design request, adopted by the planning cycle that planned it, and its
      unit assessed before admission; two findings of one problem, each
      proposed as an objective it REQUIRES (one MINTED, one LINKED to it),
      and a candidate resting on no finding (REFUSED); then completed, its
      fulfillment awaiting the objective it requires;
    - an orchestrated objective (ORCHESTRATOR_ELEVATED): the Delegator's
      unit, assessed READY before admission; a finding the Delegator takes
      as its stimulus and proposes as an objective it DISCOVERED;
    - a DIRECT objective with a design constraint (routed as declared, the
      finding recorded) and a finding no planner owns;
    - an objective that declares nothing, HELD."""

    CONSTRAINTS = ["Keep the identity scheme.", "No schema bump."]

    def __init__(self):
        import sys
        tests = os.path.join(ROOT, "tests", "autobot")
        if tests not in sys.path:
            sys.path.insert(0, tests)
        import test_realization_routes as routes
        from autobot.models import instant
        from intelligence import ContinuousDriver
        from intelligence.coordinator import \
            DeclaredRealizationCoordinatorPolicy
        from intelligence.orchestrator import DeterministicOrchestratorPolicy

        class Engineer(routes._DesignPolicy):
            """Plans each objective once; proposes each finding of the
            identity as an objective the design objective requires, and
            once a candidate resting on a finding that does not exist."""

            refused = False

            def plan(self, view):
                out = routes._DesignPolicy.plan(self, view)
                for f in view.findings:
                    if not str(f.get("statement") or "").startswith(
                            "the identity"):
                        continue
                    p = routes._base(view, "obj-design")
                    p.update({"class": "PROPOSE_OBJECTIVE",
                              "rationale": "outside this objective",
                              "candidate": {
                                  "proposed_text": "Make proposal identities"
                                                   " collision-free (%s)"
                                                   % f["statement"],
                                  "proposed_realization": "ENGINEER_ELEVATED",
                                  "design_constraints": [
                                      "Existing ids keep their values."],
                                  "target": {"component": "src/intelligence/"
                                                          "proposals_util.py",
                                             "requirements": ["D-TF-12"]},
                                  "scope_delta": "the collision is in the"
                                                 " identity library",
                                  "relation": "REQUIRED_BY",
                                  "finding_ids": [f["finding_id"]],
                                  "evidence_refs": []}})
                    out.append(p)
                    if not self.refused:
                        self.refused = True
                        q = json.loads(json.dumps(p))
                        q["candidate"].update(
                            proposed_text="A problem no finding shows",
                            target={"component": "src/elsewhere.py",
                                    "requirements": []},
                            finding_ids=["fd_" + "0" * 32])
                        out.append(q)
                return out

        class Delegator(DeterministicOrchestratorPolicy):
            """Creates the unit; proposes each finding of its run as an
            objective it discovered."""

            def __init__(self):
                DeterministicOrchestratorPolicy.__init__(self, [routes._UNIT])

            def interpret(self, view):
                decisions = list(DeterministicOrchestratorPolicy.interpret(
                    self, view))
                for f in view.findings:
                    decisions.append({
                        "class": "PROPOSE_OBJECTIVE",
                        "candidate": {
                            "proposed_text": "Map the gate's refusal text",
                            "proposed_realization": "ORCHESTRATOR_ELEVATED",
                            "design_constraints": [],
                            "target": {"component": "helios/gate_check.ps1",
                                       "requirements": []},
                            "scope_delta": "the gate is outside this run",
                            "relation": "DISCOVERED_BY",
                            "finding_ids": [f["finding_id"]],
                            "evidence_refs": []}})
                return decisions

        case = routes._Case(methodName="setUp")
        case.setUp()
        self.case = case
        plan, clock = case.plan, case.clock

        def now():
            return instant(clock.now())

        plan.add_objective("obj-design", "Design the identity.", "operator",
                           now(), constraints=list(self.CONSTRAINTS),
                           realization="ENGINEER_ELEVATED")
        plan.add_objective("obj-orch", "Map the authority.", "operator",
                           now(), realization="ORCHESTRATOR_ELEVATED")
        plan.add_objective("obj-direct", "Read the catalog.", "operator",
                           now(), constraints=["Read only."],
                           realization="DIRECT")
        plan.add_objective("obj-held", "Something undeclared.", "operator",
                           now())
        driver = ContinuousDriver(
            plan, case.rt.registry, case.rt.sequencer, case.rt.store,
            case.env, clock, Engineer(), routes._QuietTransport(), None,
            case.pool, case.dir / "autobot.db", repo_path=case.repo,
            repository_context="scan world",
            coordinator_policy=DeclaredRealizationCoordinatorPolicy(),
            orchestrator_policy=Delegator())
        case.driver = driver

        def sequence_of(objective_id):
            run = plan.active_orchestration_runs(objective_id)[0]
            node = plan.orchestration_nodes(run["orchestration_id"])[0]
            return (plan.authority_binding_for_node(node["node_id"]) or {}
                    ).get("sequence_id")

        for _ in range(3):
            driver.step()
            clock.advance(60)
            if sequence_of("obj-orch") and sequence_of("obj-direct"):
                break
        design = [r for r in plan.proposals_by_status("ADMITTED")
                  if r["objective_id"] == "obj-design"][0]["sequence_id"]
        case._finding(design, "the identity collides in the planner")
        case._finding(design, "the identity collides in the sequencer")
        case._finding(sequence_of("obj-orch"),
                      "the gate refuses without saying why")
        case._finding(sequence_of("obj-direct"), "the catalog has a gap")
        clock.advance(60)
        for _ in range(3):
            driver.step()
            clock.advance(60)
        plan.complete_objective("obj-design", now())
        clock.advance(60)
        driver.step()
        clock.advance(60)
        driver.step()
        driver.close()
        case.driver = None
        plan.close()
        case.rt.db.close()
        self.folder = str(case.dir)
        self.store_root = os.path.join(self.folder, "store")

    def cleanup(self):
        self.case.tmp.cleanup()

    def derived(self):
        snaps = {n: verify.Snapshot(os.path.join(self.folder, n))
                 for n in ("intelligence.db", "autobot.db")}
        try:
            d = object.__new__(verify.Derivation)
            d.intel, d.auth = snaps["intelligence.db"], snaps["autobot.db"]
            d.store = verify.Store(self.store_root)
            return d.realization()
        finally:
            for s in snaps.values():
                s.conn.close()

    def extracted(self):
        conns = {}
        for n in ("intelligence.db", "autobot.db"):
            conns[n] = sqlite3.connect(os.path.join(self.folder, n))
            conns[n].row_factory = sqlite3.Row
        try:
            ledger = object.__new__(extract.Ledger)
            ledger.intel, ledger.auth = conns["intelligence.db"], \
                conns["autobot.db"]
            ledger.rows = extract.Rows(conns)
            ledger.store = extract.Store(self.store_root)
            return ledger.realization()
        finally:
            for c in conns.values():
                c.close()


class RealizationVerificationTests(unittest.TestCase):
    """Work order 2026-12-02, phases 15 and 16: both tools state the same
    realization facts; the runtime's own records pass every reading; each
    fault of the work order's matrix fails the reading it names."""

    @classmethod
    def setUpClass(cls):
        cls.world = _RealizationWorld()

    @classmethod
    def tearDownClass(cls):
        cls.world.cleanup()

    def test_both_tools_state_the_same_realization(self):
        stated, derived = self.world.extracted(), self.world.derived()
        self.assertEqual(json.dumps(stated, sort_keys=True),
                         json.dumps(derived, sort_keys=True))
        routed = sorted((d["objective_id"], d["elevation_mode"])
                        for d in derived["decisions"])
        self.assertIn(("obj-design", "ENGINEER_ELEVATED"), routed)
        self.assertIn(("obj-orch", "ORCHESTRATOR_ELEVATED"), routed)
        self.assertIn(("obj-direct", "DIRECT"), routed)
        self.assertEqual([h["objective_id"] for h in derived["held_inputs"]],
                         ["obj-held"])
        decided = sorted((c["status"], c["created_by_role"],
                          c["parent_objective_id"], c["finding_ids"],
                          c["decision_note"])
                         for c in derived["candidates"])
        # The orchestrated child's unit is its parent's contract, which the
        # authority admits as the same sequence; the parent's finding on it
        # is the parent's Delegator's, so the child's Delegator is not shown
        # it and proposes nothing from it (phase 20 review).
        self.assertEqual([d[:3] for d in decided], [
            ("LINKED", "ENGINEER", "obj-design"),
            ("MINTED", "ENGINEER", "obj-design"),
            ("MINTED", "ORCHESTRATOR", "obj-orch"),
            ("REFUSED", "ENGINEER", "obj-design")], decided)
        self.assertIn("does not exist", decided[3][4])
        self.assertEqual(sorted(r["kind"] for r in derived["relations"]),
                         ["DISCOVERED_BY", "REQUIRED_BY"])
        owners = sorted(set(f["owner"]["owner_role"]
                            for f in derived["findings"] if f["owner"]))
        self.assertEqual(owners, ["ENGINEER", "NONE", "ORCHESTRATOR"])
        required = [r["child_objective_id"] for r in derived["relations"]
                    if r["kind"] == "REQUIRED_BY"]
        parent = [o for o in derived["outcomes"]
                  if o["objective_id"] == "obj-design"]
        self.assertEqual(len(parent), 1)
        self.assertEqual([r["objective_id"] for r in parent[0][
            "required_objectives"]], required)
        self.assertNotEqual(parent[0]["fulfillment"], "FULFILLED")

    def test_the_runtimes_records_pass_every_reading(self):
        items = verify.realization_checks(
            {"realization.json": self.world.derived()})
        failing = [(i["subject"], i["problems"]) for i in items
                   if "FAIL" in i["checks"].values()]
        self.assertEqual(failing, [])
        seen = set(k for i in items for k, v in i["checks"].items()
                   if v == "PASS")
        # No problem in this world recurs after its objective completed:
        # OBJECTIVE_RECURRENCE (D-TF-95) has nothing to read here.
        self.assertEqual(seen, set(verify.REALIZATION_KINDS) -
                         {"OBJECTIVE_RECURRENCE"})

    def test_a_candidates_constraints_are_read_against_its_route(self):
        """D-TF-108: the world's Engineer states one with ENGINEER_ELEVATED;
        a candidate that states none has nothing to read."""
        doc = self.world.derived()
        items = [i for i in verify.realization_checks(
            {"realization.json": doc})
            if "CANDIDATE_CONSTRAINTS" in i["checks"]]
        stating = [c["candidate_id"] for c in doc["candidates"]
                   if c["design_constraints"]]
        self.assertTrue(stating)
        self.assertLess(len(stating), len(doc["candidates"]))
        self.assertEqual(sorted(i["subject"] for i in items),
                         sorted(stating))
        verify._plant_constraints_unread(doc)
        bad = [i for i in verify.realization_checks(
            {"realization.json": doc})
            if i["checks"].get("CANDIDATE_CONSTRAINTS") == "FAIL"]
        self.assertEqual(len(bad), 1)
        self.assertIn("declares ORCHESTRATOR_ELEVATED",
                      bad[0]["problems"][0])

    def test_each_fault_of_the_work_orders_matrix_is_caught(self):
        results = verify.run_realization_matrix(
            {"realization.json": self.world.derived()})
        self.assertEqual(len(results), len(verify.REALIZATION_FAULTS))
        self.assertEqual(len(results), 18)
        for r in results:
            with self.subTest(r["fault"]):
                if r["fault"] == "a recurrence hidden behind a COMPLETE" \
                        " objective":
                    # No recurrence in this world to plant it in.
                    self.assertIsNone(r["caught"], r)
                else:
                    self.assertIs(r["caught"], True, r)

    def test_each_planted_facts_fault_differs_from_the_derivation(self):
        derived = self.world.derived()
        planted = [f for f in verify.FAULTS if f[2] == "realization.json"]
        self.assertEqual(len(planted), 10)
        for title, code, _doc, plant in planted:
            with self.subTest(title):
                doc = json.loads(json.dumps(derived))
                plant(doc)
                self.assertNotEqual(json.dumps(doc, sort_keys=True),
                                    json.dumps(derived, sort_keys=True))
                self.assertEqual(code, "FACT_MISMATCH")

    def test_a_decision_of_another_policy_is_bound_to_no_declaration(self):
        doc = self.world.derived()
        d = doc["decisions"][0]
        d.update(policy_id="production-coordinator/v1", input=None)
        items = verify.realization_checks({"realization.json": doc})
        mine = [i for i in items if i["subject"] == d["decision_id"]]
        self.assertEqual(mine[0]["checks"]["OBJECTIVE_REALIZATION"], "FAIL")

    def test_a_scan_before_the_mechanism_states_no_realization(self):
        before = {"objectives": [{"objective_id": "o"}],
                  "decisions": [{"decision_id": "cd", "input": None}],
                  "findings": [{"finding_id": "f", "owner": None}],
                  "design_requests": [{"shape": None}],
                  "sentinel_cycle": 7}
        self.assertFalse(verify.optional_doc_holds(
            "realization.json", {"realization.json": before}))
        self.assertTrue(verify.optional_doc_holds(
            "realization.json", {"realization.json": dict(
                before, held_inputs=[{"input_id": "held_x"}])}))
        self.assertTrue(verify.optional_doc_holds(
            "realization.json", {"realization.json": self.world.derived()}))


class _RealizationSource:
    """What the package validator's realization check reads: the
    generation's copies, the store, and the scan's realization verdicts."""

    def __init__(self, folder, items):
        self.intel = verify.Snapshot(os.path.join(folder, "intelligence.db"))
        self.auth = verify.Snapshot(os.path.join(folder, "autobot.db"))
        self.store = verify.Store(os.path.join(folder, "store"))
        self._items = items

    def realization_items(self):
        return self._items

    def close(self):
        self.intel.conn.close()
        self.auth.conn.close()


class PackageRealizationTests(unittest.TestCase):
    """The readings in a package: the producer states each objective's
    subjects with the verifier's verdicts, located in the facts, the
    verdicts and the rows they were read from; the validator derives the
    same from the generation's copy with the verifier's reader and its own
    choice of subjects; each planted fault is caught."""

    @classmethod
    def setUpClass(cls):
        cls.world = _RealizationWorld()
        cls.doc = cls.world.derived()
        cls.items = verify.realization_checks({"realization.json": cls.doc})

    @classmethod
    def tearDownClass(cls):
        cls.world.cleanup()

    def stated(self, objective="obj-design"):
        return dict(producer.realization_document(self.doc, self.items,
                                                  objective),
                    objective_id=objective)

    def validated(self, stated):
        src = _RealizationSource(self.world.folder, self.items)
        try:
            fails = validator.Fails()
            out = validator.check_realization({"realization.json": stated},
                                              src, fails)
        finally:
            src.close()
        return out, fails

    def test_each_objective_is_stated_and_derived_alike(self):
        for objective in ("obj-design", "obj-orch", "obj-direct",
                          "obj-held"):
            with self.subTest(objective):
                stated = self.stated(objective)
                out, fails = self.validated(stated)
                self.assertEqual(fails.items, [])
                self.assertEqual(out["realization"], stated["verdict"])
        design = self.stated("obj-design")
        self.assertEqual(design["verdict"], "PASS")
        verdicts = dict((k, r["verdict"])
                        for k, r in design["readings"].items())
        self.assertEqual(verdicts["ENGINEERING_ROUTE"], "PASS")
        self.assertEqual(verdicts["ENGINEERING_REASONING_APPLIED"], "PASS")
        self.assertEqual(verdicts["DESIGN_CONSTRAINTS"], "PASS")
        self.assertEqual(verdicts["ORCHESTRATION_ROUTE"], "NOT_APPLICABLE")
        self.assertEqual(verdicts["OBJECTIVE_RELATION"], "PASS")
        self.assertEqual(verdicts["OBJECTIVE_DEDUPLICATION"], "PASS")
        orch = self.stated("obj-orch")
        self.assertEqual(orch["readings"]["ORCHESTRATION_ROUTE"]["verdict"],
                         "PASS")
        self.assertEqual(orch["readings"]["ENGINEERING_ROUTE"]["verdict"],
                         "NOT_APPLICABLE")
        held = self.stated("obj-held")
        self.assertEqual(held["family"], ["obj-held"])
        self.assertEqual(len(held["realization"]["obj-held"]["held"]), 1)
        self.assertEqual(held["realization"]["obj-held"]["routed"], [])
        # The design objective's package reads the objective its findings
        # became as well: its decision and route are the same readings'.
        self.assertEqual(len(design["family"]), 2)
        child = [m for m in design["family"] if m != "obj-design"][0]
        self.assertEqual(design["realization"][child]["declared"],
                         "ENGINEER_ELEVATED")
        self.assertEqual([r[2] for r in design["realization"][child][
            "routed"]], ["ENGINEER_ELEVATED"])

    def test_each_item_is_located_and_its_row_resolves(self):
        snap = verify.Snapshot(os.path.join(self.world.folder,
                                            "intelligence.db"))
        try:
            design = self.stated("obj-design")
            seen = 0
            for kind, reading in design["readings"].items():
                self.assertEqual(reading["requirement_row"]["pointer"],
                                 "/rows[requirement=%s]"
                                 % reading["requirement"])
                for item in reading["items"]:
                    where = item["located"]
                    self.assertEqual(where["fact"]["document"],
                                     "facts/realization.json")
                    self.assertEqual(where["verdict"]["pointer"],
                                     "/realization[subject=%s]"
                                     % item["subject"])
                    source = where["source"]
                    if source is None:
                        continue
                    row = snap.by_key(source["table"],
                                      source["primary_key"])
                    self.assertIsNotNone(row, item["subject"])
                    self.assertEqual(verify.row_hash(row),
                                     source["row_sha256"])
                    seen += 1
            self.assertGreater(seen, 10)
        finally:
            snap.conn.close()

    def test_each_planted_realization_fault_is_caught(self):
        planted = [f for f in validator.FAULTS
                   if f[2] == "realization.json"]
        self.assertEqual(len(planted), 4)
        for title, expected, _doc, plant in planted:
            with self.subTest(title):
                stated = json.loads(json.dumps(self.stated()))
                plant(stated)
                self.assertNotEqual(json.dumps(stated, sort_keys=True),
                                    json.dumps(self.stated(),
                                               sort_keys=True))
                _out, fails = self.validated(stated)
                self.assertIn(expected, fails.codes())


def _candidate_fact(cid, parent, child, relation, when):
    """A promoted candidate as realization.json states one."""
    return {"candidate_id": cid, "parent_objective_id": parent,
            "originating_run_id": None, "originating_node_id": None,
            "originating_sequence_id": None, "originating_attempt_id": None,
            "finding_ids": [], "evidence_refs": [], "proposed_text": child,
            "proposed_realization": "DIRECT", "design_constraints": [],
            "constraints_sha256": verify.rz_constraint_sha([]),
            "target": {"component": child, "requirements": []},
            "scope_delta": "apart", "relation": relation,
            "created_by_role": "ENGINEER", "proposer_ref": "cycle:1",
            "content_digest": None, "dedup_key": "ock_" + cid,
            "status": "MINTED", "objective_id": child,
            "decision_note": "minted", "created_utc": when,
            "decided_utc": when, "source": None}


class PublicationTests(unittest.TestCase):
    """D-TF-92 (work order 4): each verified source-modifying unit of an
    orchestrated run, read by both tools from the authority's and the
    plan's records, and the five readings over it. The O18 resume's shape
    (the end state retired the verified unit and completed its run) fails
    them; a recorded wait passes them; a permit that publishes the same
    candidate passes PUBLICATION_WAIT_RESUME; each planted fault is
    caught."""

    T_VERIFIED = "2026-12-03T05:00:00.000Z"
    T_RECORDED = "2026-12-03T05:10:00.000Z"
    T_MOVED = "2026-12-03T05:30:00.000Z"
    T_GRANTED = "2026-12-03T06:00:00.000Z"
    T_PUBLISHED = "2026-12-03T06:00:05.000Z"
    TREE, OLD, NEW = "c" * 40, "a" * 40, "b" * 40

    def _fixture(self, retired=False, recorded=True, resumed=False,
                 mode="ORCHESTRATOR_ELEVATED", moved=None, declined=None):
        from autobot import Store as AuthorityStore
        from intelligence.planstore import PlanStore
        from intelligence.proposals_util import canonical_json_digest
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(
            tmp, ignore_errors=True))
        store = AuthorityStore(os.path.join(tmp, "store"))
        effect = {"target_ref": "refs/heads/main", "expected_old": self.OLD,
                  "new_value": self.NEW}
        art = store.put(json.dumps(effect).encode("utf-8"))
        rec = store.put(json.dumps({
            "finalization_class": "SOURCE_MODIFYING",
            "source_domain": {"target_ref": "refs/heads/main"}}).encode(
                "utf-8"))
        auth = sqlite3.connect(os.path.join(tmp, "autobot.db"))
        auth.executescript(
            "CREATE TABLE transition_journal (seq INTEGER PRIMARY KEY,"
            " entry_hash TEXT, previous_hash TEXT, payload TEXT,"
            " appended_utc TEXT);"
            "CREATE TABLE sequences (sequence_id TEXT PRIMARY KEY, state"
            " TEXT, record_hash TEXT);"
            "CREATE TABLE records (record_hash TEXT PRIMARY KEY,"
            " content_address TEXT);"
            "CREATE TABLE attempts (attempt_id TEXT PRIMARY KEY,"
            " sequence_id TEXT, state TEXT, created_utc TEXT);"
            "CREATE TABLE attempt_candidates (admission_id TEXT PRIMARY KEY,"
            " attempt_id TEXT, content_sha256 TEXT, finalization_class TEXT,"
            " candidate_tree TEXT, admitted_utc TEXT);"
            "CREATE TABLE attempt_artifacts (admission_id TEXT PRIMARY KEY,"
            " attempt_id TEXT, content_sha256 TEXT);"
            "CREATE TABLE attempt_verifications (verification_id TEXT"
            " PRIMARY KEY, attempt_id TEXT, assertion_id TEXT, outcome TEXT,"
            " receipt_sha256 TEXT);"
            "CREATE TABLE permit_state (sequence_id TEXT PRIMARY KEY,"
            " permitted_uses INTEGER, consumed_uses INTEGER, reserved_uses"
            " INTEGER, version INTEGER);"
            "CREATE TABLE effect_intents (intent_id TEXT PRIMARY KEY,"
            " sequence_id TEXT, attempt_id TEXT, target TEXT, expected_old"
            " TEXT, new_value TEXT, state TEXT, created_utc TEXT, effect_id"
            " TEXT, reservation_id TEXT);"
            "CREATE TABLE reservations (reservation_id TEXT PRIMARY KEY,"
            " state TEXT);")

        def journal(seq, payload, at):
            auth.execute("INSERT INTO transition_journal VALUES (?, ?, NULL,"
                         " ?, ?)", (seq, "h%d" % seq, json.dumps(
                             payload, sort_keys=True,
                             separators=(",", ":")), at))
        journal(1, {"machine": "sequence", "subject_id": "sq_1",
                    "rule": "t-s10", "from_state": "EVIDENCE_COMPLETE",
                    "to_state": "VERIFIED", "facts": {}}, self.T_VERIFIED)
        state = "VERIFIED"
        if resumed:
            journal(2, {"machine": "standing_permit_state",
                        "subject_id": "sq_1", "rule": "ch2:grant-permit",
                        "to_state": "GRANTED", "facts": {}}, self.T_GRANTED)
            journal(3, {"machine": "sequence", "subject_id": "sq_1",
                        "rule": "t-s15a", "from_state": "VERIFIED",
                        "to_state": "COMMITTING", "facts": {}},
                    self.T_PUBLISHED)
            auth.execute("INSERT INTO permit_state VALUES ('sq_1', 1, 1, 0,"
                         " 3)")
            journal(4, {"machine": "effect_intent", "subject_id": "in_1",
                        "rule": "t-i01", "from_state": "PENDING",
                        "to_state": "HAPPENED", "facts": {
                            "observation": "target_equals_new"}},
                    self.T_PUBLISHED)
            auth.execute("INSERT INTO effect_intents VALUES ('in_1', 'sq_1',"
                         " 'at_1', 'refs/heads/main', ?, ?, 'HAPPENED', ?,"
                         " 'eff-local-canonical-cas', 'rv_1')",
                         (self.OLD, self.NEW, self.T_PUBLISHED))
            auth.execute("INSERT INTO reservations VALUES ('rv_1',"
                         " 'CONSUMED')")
            state = "COMPLETED"
        auth.execute("INSERT INTO sequences VALUES ('sq_1', ?, 'rh_1')",
                     (state,))
        auth.execute("INSERT INTO records VALUES ('rh_1', ?)", (rec,))
        auth.execute("INSERT INTO attempts VALUES ('at_1', 'sq_1',"
                     " 'VERIFIED', '2026-12-03T04:00:00.000Z')")
        auth.execute("INSERT INTO attempt_candidates VALUES ('ad_1', 'at_1',"
                     " 'sha256:cand', 'SOURCE_MODIFYING', ?,"
                     " '2026-12-03T04:30:00.000Z')", (self.TREE,))
        auth.execute("INSERT INTO attempt_artifacts VALUES ('aa_1', 'at_1',"
                     " ?)", (art,))
        for n in (1, 2):
            auth.execute("INSERT INTO attempt_verifications VALUES (?,"
                         " 'at_1', ?, 'PASS', ?)",
                         ("av_%d" % n, "a%d" % n, "sha256:r%d" % n))
        auth.commit()
        auth.close()
        PlanStore(os.path.join(tmp, "intelligence.db")).close()
        plan = sqlite3.connect(os.path.join(tmp, "intelligence.db"))
        done = self.T_RECORDED if retired else None
        plan.execute("INSERT INTO objectives (objective_id, text,"
                     " authored_by, status, created_utc, completed_utc)"
                     " VALUES ('obj-pw', 'Fix it.', 'operator', ?,"
                     " '2026-12-03T03:00:00.000Z', ?)",
                     ("COMPLETE" if retired else "ACTIVE", done))
        plan.execute("INSERT INTO orchestration_runs (orchestration_id,"
                     " objective_id, mode, status, created_utc,"
                     " completed_utc, created_by) VALUES ('or_1', 'obj-pw',"
                     " ?, ?, '2026-12-03T03:00:01.000Z', ?, 'coordinator')",
                     (mode, "COMPLETED" if retired else "ACTIVE", done))
        plan.execute("INSERT INTO orchestration_nodes (node_id,"
                     " orchestration_id, node_key, realization_kind, status,"
                     " created_utc) VALUES ('nd_1', 'or_1', 'implement',"
                     " 'TASK_CONTRACT', ?, '2026-12-03T03:00:02.000Z')",
                     ("CANCELLED" if retired else
                      "COMPLETED" if resumed else "EXECUTING",))
        plan.execute("INSERT INTO orchestration_authority_bindings"
                     " (binding_id, node_id, binding_ordinal, sequence_id,"
                     " status, bound_utc, superseded_utc) VALUES ('ab_1',"
                     " 'nd_1', 1, 'sq_1', ?, '2026-12-03T03:30:00.000Z', ?)",
                     ("FAILED" if retired else
                      "COMPLETED" if resumed else "ACTIVE", done))
        if retired:
            plan.execute(
                "INSERT INTO proposals (proposal_id, cycle_id, class,"
                " objective_id, status, rationale, body, snapshot_entries,"
                " created_utc, origin_kind, origin_id) VALUES ('prop:r', 0,"
                " 'RETIRE_UNIT', 'obj-pw', 'APPLIED', 'end', ?, 0, ?,"
                " 'ORCHESTRATION_NODE', 'nd_1')",
                (json.dumps({"effect": {"by": "driver/end-state (DEC-36)"}}),
                 self.T_RECORDED))
        if recorded and not retired:
            entries = [["a1", "PASS", "sha256:r1"], ["a2", "PASS", "sha256:r2"]]
            unit = {"outcome": "O19" if mode == "ORCHESTRATOR_ELEVATED"
                    else None, "node_id": "nd_1", "node_key": "implement",
                    "sequence_id": "sq_1", "attempt_id": "at_1",
                    "candidate": {"tree": self.TREE, "commit": self.NEW},
                    "target": {"target_ref": "refs/heads/main",
                               "expected_old": self.OLD},
                    "verification": {"sha256": "sha256:" +
                                     canonical_json_digest(entries)},
                    "authority_requirement": "PUBLICATION_PERMIT",
                    "resolution_class": "AUTHORITY", "permits": []}
            plan.execute("INSERT INTO meta (key, value) VALUES (?, ?)", (
                "authority_wait:or_1:" + "1" * 32, json.dumps({
                    "orchestration_id": "or_1", "objective_id": "obj-pw",
                    "recorded_utc": self.T_RECORDED, "units": [unit]})))
        if moved is not None:
            # C47: the Taskforce's record that the target moved on.
            plan.execute(
                "INSERT INTO workforce_events (event_key, event_kind,"
                " subject_id, facts, recorded_utc) VALUES (?, ?, 'sq_1', ?,"
                " ?)", ("publication_target_moved:sq_1:at_1",
                        "publication_target_moved", json.dumps(
                            {k: v for k, v in moved.items()
                             if k != "recorded_utc"}, sort_keys=True),
                        moved["recorded_utc"]))
        if declined is not None:
            # C48: the operator's recorded refusal.
            plan.execute("INSERT INTO meta (key, value) VALUES (?, ?)", (
                "operator_declined:sq_1:at_1",
                json.dumps(declined, sort_keys=True)))
        plan.commit()
        plan.close()
        paths = {n: os.path.join(tmp, n) for n in extract.DATABASES}
        conns = {n: extract.open_snapshot(p) for n, p in paths.items()}
        for c in conns.values():
            self.addCleanup(c.close)
        stated = extract.Ledger(conns, extract.Rows(conns), extract.Store(
            os.path.join(tmp, "store")), tmp, None, {}).publication()
        snaps = {n: verify.Snapshot(p) for n, p in paths.items()}
        for s in snaps.values():
            self.addCleanup(s.conn.close)
        derived = verify.Derivation(snaps, verify.Store(
            os.path.join(tmp, "store")), tmp, None, {}).publication()
        out = []
        verify.diff(stated, derived, "publication.json", out)
        self.assertEqual(out, [])
        return stated, derived

    def _checks(self, derived):
        (item,) = verify.publication_checks({"publication.json": derived})
        return item

    def test_a_recorded_wait_passes_every_reading_it_has(self):
        _stated, derived = self._fixture()
        (w,) = derived["waits"]
        self.assertEqual((w["sequence_state"], w["candidate"]["tree"],
                          w["result_effect"]["new_value"]),
                         ("VERIFIED", self.TREE, self.NEW))
        item = self._checks(derived)
        self.assertEqual(item["checks"], {
            "PUBLICATION_WAIT_OUTCOME": "PASS",
            "PUBLICATION_WAIT_BINDING": "PASS",
            "PUBLICATION_WAIT_AUTHORITY": "PASS",
            "PUBLICATION_WAIT_CLOSURE": "PASS",
            "PUBLICATION_WAIT_RESUME": "NOT_APPLICABLE"}, item["problems"])
        self.assertEqual(item["interval"], [self.T_VERIFIED, None, None])

    def test_the_o18_resumes_retirement_fails_them(self):
        _stated, derived = self._fixture(retired=True, recorded=False)
        item = self._checks(derived)
        self.assertEqual(item["checks"], {
            "PUBLICATION_WAIT_OUTCOME": "FAIL",
            "PUBLICATION_WAIT_BINDING": "FAIL",
            "PUBLICATION_WAIT_AUTHORITY": "FAIL",
            "PUBLICATION_WAIT_CLOSURE": "FAIL",
            "PUBLICATION_WAIT_RESUME": "NOT_APPLICABLE"})
        self.assertTrue(any("the end state retired it" in p
                            for p in item["problems"]), item["problems"])

    def test_an_unrecorded_wait_is_open(self):
        _stated, derived = self._fixture(recorded=False)
        self.assertEqual(self._checks(derived)["checks"][
            "PUBLICATION_WAIT_OUTCOME"], "OPEN")

    def test_a_direct_wait_states_no_delegator_outcome(self):
        _stated, derived = self._fixture(mode="DIRECT")
        self.assertEqual(self._checks(derived)["checks"][
            "PUBLICATION_WAIT_OUTCOME"], "PASS")

    def test_a_permit_that_publishes_the_same_candidate_resumes_it(self):
        _stated, derived = self._fixture(resumed=True)
        item = self._checks(derived)
        self.assertEqual(item["interval"], [self.T_VERIFIED, self.T_GRANTED,
                                            "PERMIT"])
        self.assertEqual(item["checks"]["PUBLICATION_WAIT_RESUME"], "PASS",
                         item["problems"])
        self.assertEqual(item["checks"]["PUBLICATION_WAIT_AUTHORITY"],
                         "PASS", item["problems"])

    # C47 (2026-12-10): the Taskforce's record that the target moved on past
    # the candidate's base before its publication began.

    def _moved(self, observed=None):
        return {"attempt_id": "at_1", "target_ref": "refs/heads/main",
                "expected_old": self.OLD, "observed": observed or "d" * 40,
                "new_value": self.NEW, "recorded_utc": self.T_MOVED}

    def _retried(self, w):
        """The Delegator's retry, and the binding it replaced."""
        w["decisions"].append(["prop:" + "9" * 64, "RETRY_UNIT", "APPLIED",
                               self.T_GRANTED, None])
        w.update(binding_status="SUPERSEDED",
                 binding_superseded_utc=self.T_GRANTED)

    def test_both_tools_state_a_moved_target_alike(self):
        _stated, derived = self._fixture(moved=self._moved())
        (w,) = derived["waits"]
        self.assertEqual((w["target_moved"]["observed"],
                          w["target_moved"]["descends"]), ("d" * 40, None))
        # No repository read here holds the two commits: it does not hold.
        item = self._checks(derived)
        self.assertEqual(item["checks"]["PUBLICATION_WAIT_OUTCOME"], "FAIL")
        self.assertTrue(any("no repository read holds both" in p
                            for p in item["problems"]), item["problems"])

    def test_a_record_that_holds_ends_the_wait_before_the_retry(self):
        _stated, derived = self._fixture(moved=self._moved())
        (w,) = derived["waits"]
        w["target_moved"]["descends"] = True
        self._retried(w)
        item = self._checks(derived)
        self.assertEqual(item["interval"], [self.T_VERIFIED, self.T_MOVED,
                                            "TARGET"])
        self.assertEqual(item["checks"], {
            "PUBLICATION_WAIT_OUTCOME": "PASS",
            "PUBLICATION_WAIT_BINDING": "PASS",
            "PUBLICATION_WAIT_AUTHORITY": "PASS",
            "PUBLICATION_WAIT_CLOSURE": "PASS",
            "PUBLICATION_WAIT_RESUME": "NOT_APPLICABLE"}, item["problems"])

    def test_a_record_naming_the_base_itself_ends_nothing(self):
        _stated, derived = self._fixture(moved=self._moved(observed=self.OLD))
        (w,) = derived["waits"]
        w["target_moved"]["descends"] = False
        self._retried(w)
        item = self._checks(derived)
        self.assertEqual(item["interval"], [self.T_VERIFIED, None, None])
        self.assertEqual(
            (item["checks"]["PUBLICATION_WAIT_OUTCOME"],
             item["checks"]["PUBLICATION_WAIT_AUTHORITY"],
             item["checks"]["PUBLICATION_WAIT_BINDING"]),
            ("FAIL", "FAIL", "FAIL"), item["problems"])
        self.assertTrue(any("is the candidate's own base" in p
                            for p in item["problems"]), item["problems"])

    # C48 (2026-12-10): the operator's recorded refusal of the candidate.

    def _refusal(self, commit=None):
        return {"sequence_id": "sq_1", "attempt_id": "at_1",
                "candidate_commit": commit or self.NEW,
                "candidate_tree": self.TREE, "words": "Send it back",
                "reason": "its test drops PYTHONPATH",
                "given_through": "engineer --decline-publication",
                "recorded_utc": self.T_MOVED}

    def _revised(self, w):
        """The Delegator's revision, and the binding it replaced."""
        w["decisions"].append(["prop:" + "9" * 64, "REVISE_UNIT", "APPLIED",
                               self.T_GRANTED, None])
        w.update(binding_status="FAILED",
                 binding_superseded_utc=self.T_GRANTED)

    def test_both_tools_state_a_refusal_alike_and_it_ends_the_wait(self):
        _stated, derived = self._fixture(declined=self._refusal())
        (w,) = derived["waits"]
        self.assertEqual((w["declined"]["words"],
                          w["declined"]["candidate_commit"]),
                         ("Send it back", self.NEW))
        self._revised(w)
        item = self._checks(derived)
        self.assertEqual(item["interval"], [self.T_VERIFIED, self.T_MOVED,
                                            "OPERATOR"])
        self.assertEqual(item["checks"], {
            "PUBLICATION_WAIT_OUTCOME": "PASS",
            "PUBLICATION_WAIT_BINDING": "PASS",
            "PUBLICATION_WAIT_AUTHORITY": "PASS",
            "PUBLICATION_WAIT_CLOSURE": "PASS",
            "PUBLICATION_WAIT_RESUME": "NOT_APPLICABLE"}, item["problems"])

    def test_a_refusal_naming_another_commit_ends_nothing(self):
        _stated, derived = self._fixture(
            declined=self._refusal(commit="e" * 40))
        (w,) = derived["waits"]
        self._revised(w)
        item = self._checks(derived)
        self.assertEqual(item["interval"], [self.T_VERIFIED, None, None])
        self.assertEqual(
            (item["checks"]["PUBLICATION_WAIT_OUTCOME"],
             item["checks"]["PUBLICATION_WAIT_AUTHORITY"]),
            ("FAIL", "FAIL"), item["problems"])
        self.assertTrue(any("the operator declined it" in p
                            for p in item["problems"]), item["problems"])

    def test_git_says_whether_the_observed_commit_descends(self):
        import subprocess
        repo = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(
            repo, ignore_errors=True))

        def g(*args):
            return subprocess.run(
                ["git", "-c", "safe.directory=*", "-C", repo,
                 "-c", "user.name=t", "-c", "user.email=t@t"] + list(args),
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                check=True).stdout.decode("utf-8").strip()
        g("init", "-q")
        g("commit", "-q", "--allow-empty", "-m", "base")
        base = g("rev-parse", "HEAD")
        g("commit", "-q", "--allow-empty", "-m", "child")
        child = g("rev-parse", "HEAD")
        other = g("commit-tree", base + "^{tree}", "-m", "another line")
        for tool in (extract.descends, verify.pw_descends):
            with self.subTest(tool.__name__):
                self.assertEqual(
                    [tool([None, repo], base, child), tool([repo], child, base),
                     tool([repo], base, other), tool([repo], base, base),
                     tool([repo], base, "e" * 40)],
                    [True, False, False, False, None])

    def test_each_planted_semantic_fault_is_caught(self):
        for resumed in (False, True):
            _stated, derived = self._fixture(resumed=resumed)
            for m in verify.run_publication_matrix(
                    {"publication.json": derived}):
                with self.subTest(m["fault"], resumed=resumed):
                    self.assertTrue(m["caught"], m)

    def test_each_planted_fact_fault_differs(self):
        stated, derived = self._fixture(resumed=True)
        plants = [f for f in verify.FAULTS if f[2] == "publication.json"]
        self.assertEqual(len(plants), 6)
        for title, expected, _doc, plant in plants:
            with self.subTest(title):
                doc = json.loads(json.dumps(stated))
                plant(doc)
                out = []
                verify.diff(doc, derived, "publication.json", out)
                self.assertTrue(out, title)
                self.assertEqual(expected, "FACT_MISMATCH")

    def test_the_names_are_the_runtimes(self):
        from intelligence import driver, outcomes
        self.assertEqual(verify.PUBLICATION_RECORD_KINDS,
                         (driver.AUTHORITY_WAIT_KEY,
                          driver.AUTHORITY_SHOWN_KEY))
        self.assertEqual(verify.PUBLICATION_MODES, outcomes.WAITING_RUN_MODES)
        self.assertEqual(extract.PUBLICATION_RUN_MODES,
                         outcomes.WAITING_RUN_MODES)
        self.assertEqual((verify.PW_OUTCOME, verify.PW_AUTHORITY,
                          verify.PW_RESOLUTION),
                         ("O19", outcomes.PUBLICATION_PERMIT,
                          outcomes.AUTHORITY_RESOLUTION))
        self.assertEqual(verify.PW_PASSING, outcomes.PASSING_VERIFICATIONS)
        self.assertEqual((verify.PW_MOVED_KEY, extract.TARGET_MOVED_KEY),
                         (outcomes.TARGET_MOVED_KEY,
                          outcomes.TARGET_MOVED_KEY))
        self.assertEqual((verify.PW_DECLINED_KEY,
                          extract.OPERATOR_DECLINED_KEY),
                         (outcomes.OPERATOR_DECLINED_KEY,
                          outcomes.OPERATOR_DECLINED_KEY))
        text = 'notes {"target_ref": "r", "expected_old": "o",' \
               ' "new_value": "n"} more'
        self.assertEqual(verify.pw_effect(text), extract.stated_effect(text))
        self.assertEqual(verify.pw_effect(text)["new_value"],
                         outcomes.candidate_effect(text)["new_value"])

    def test_a_recorded_publication_is_settled(self):
        _stated, derived = self._fixture(resumed=True)
        (item,) = verify.effect_checks({"publication.json": derived})
        self.assertEqual(item["checks"], {"PUBLICATION_SETTLED": "PASS"},
                         item["problems"])
        self.assertEqual((item["subject"], item["when"]),
                         ("sq_1", self.T_PUBLISHED))
        _stated, derived = self._fixture()
        self.assertEqual(verify.effect_checks(
            {"publication.json": derived}), [])

    def test_each_planted_publication_fault_is_caught(self):
        _stated, derived = self._fixture(resumed=True)
        results = verify.run_effect_matrix({"publication.json": derived})
        self.assertEqual(len(results),
                         len(verify.PUBLICATION_EFFECT_FAULTS))
        for m in results:
            with self.subTest(m["fault"]):
                self.assertTrue(m["caught"], m)


class PublicationEffectTests(unittest.TestCase):
    """D-TF-104 (work order 5): the runtime's own interrupted and refused
    publications (tests/autobot/test_publication_authority.py), read alike
    by both tools."""

    def _world(self, name):
        sys.path.insert(0, os.path.join(ROOT, "tests", "autobot"))
        try:
            import test_publication_authority as worlds
        finally:
            sys.path.pop(0)
        cases = {"interrupted": worlds.InterruptedPublicationTests,
                 "refused": worlds.RefusedPublicationTests}
        case = cases[name]
        world = case([n for n in dir(case) if n.startswith("test_")][0])
        world.setUp()
        self.addCleanup(world.tearDown)
        return world, worlds

    def _read(self, world):
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(
            tmp, ignore_errors=True))
        paths = {}
        for name in extract.DATABASES:
            paths[name] = os.path.join(tmp, name)
            source = sqlite3.connect(str(world.dir / name))
            copy = sqlite3.connect(paths[name])
            source.backup(copy)
            copy.close()
            source.close()
        store = str(world.rt.store.root)
        conns = {n: extract.open_snapshot(p) for n, p in paths.items()}
        for c in conns.values():
            self.addCleanup(c.close)
        stated = extract.Ledger(conns, extract.Rows(conns), extract.Store(
            store), tmp, None, {}).publication()
        snaps = {n: verify.Snapshot(p) for n, p in paths.items()}
        for s in snaps.values():
            self.addCleanup(s.conn.close)
        derived = verify.Derivation(snaps, verify.Store(store), tmp, None,
                                    {}).publication()
        out = []
        verify.diff(stated, derived, "publication.json", out)
        self.assertEqual(out, [])
        (item,) = verify.effect_checks({"publication.json": derived})
        return item["checks"]["PUBLICATION_SETTLED"], item["problems"]

    def test_a_publication_left_open_fails_until_it_is_resumed(self):
        from unittest import mock
        for moved in (False, True):
            with self.subTest(moved=moved):
                world, worlds = self._world("interrupted")
                world._permitted()

                def killed(_sequencer, _intent, repo, moved=moved):
                    if moved:
                        worlds._git(repo, "update-ref", worlds.MAIN,
                                    world.sha_new, world.sha_old)
                    raise RuntimeError("killed")
                with mock.patch(worlds.CAS, side_effect=killed):
                    with self.assertRaises(RuntimeError):
                        world._sweep()
                verdict, problems = self._read(world)
                self.assertEqual(verdict, "FAIL")
                self.assertIn("nobody read what happened", problems[0])
                world._run_on()
                self.assertEqual(self._read(world), ("PASS", []))

    def test_a_refused_publication_is_settled(self):
        import test_reviewed_publication as reviewed
        world, _worlds = self._world("refused")
        fix, _other = world._moved(reviewed._complete_when_done)
        self.assertEqual(world._state(fix), "COMMITTING")
        self.assertEqual(self._read(world), ("PASS", []))

    def test_the_names_are_the_runtimes(self):
        from autobot import git_executor
        from intelligence import outcomes
        self.assertEqual(verify.PE_EFFECT, git_executor.EFFECT_ID)
        self.assertEqual(extract.PUBLICATION_EFFECT, git_executor.EFFECT_ID)
        self.assertEqual(outcomes.PUBLICATION_EFFECT, git_executor.EFFECT_ID)
        self.assertEqual(verify.PE_TRIES, outcomes.PUBLICATION_TRIES)


class SeatEvidenceTests(unittest.TestCase):
    """D-TF-106 (work order 5): the Taskforce's seats and what each decision
    that gave one rests on, read alike by both tools; a result its review had
    rejected by then earns none."""

    T = ["2026-12-03T09:%02d:00.000Z" % k for k in range(60)]

    def _fixture(self, judgment="ACCEPT", reviewed_at=10):
        """Three qualifying demonstrations of one specialist on three units;
        the first one's result reviewed, accepted at T[reviewed_at]; its seat
        retained on it at T[20] and established on all three at T[30]."""
        from intelligence.planstore import PlanStore
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(
            tmp, ignore_errors=True))
        auth = sqlite3.connect(os.path.join(tmp, "autobot.db"))
        auth.execute("CREATE TABLE transition_journal (seq INTEGER PRIMARY"
                     " KEY, entry_hash TEXT, previous_hash TEXT, payload"
                     " TEXT, appended_utc TEXT)")
        auth.execute("INSERT INTO transition_journal VALUES (1, 'h1', NULL,"
                     " ?, ?)", (json.dumps({
                         "machine": "sequence", "subject_id": "sq_r",
                         "rule": sorted(extract.ACCEPTANCE_RULES)[0],
                         "from_state": "VERIFIED", "to_state": "ACCEPTED"}),
                         self.T[reviewed_at]))
        auth.commit()
        auth.close()
        PlanStore(os.path.join(tmp, "intelligence.db")).close()
        plan = sqlite3.connect(os.path.join(tmp, "intelligence.db"))

        def assignment(aid, sid, node, role, execution):
            plan.execute(
                "INSERT INTO project_assignments (assignment_id,"
                " specialist_id, sequence_id, attempt_ordinal, attempt_id,"
                " capability, role, provider, selection_path, decided_by,"
                " selected_reason, standing_at_assignment, execution, status,"
                " selected_utc, orchestration_node_id) VALUES (?, 'sp_1', ?,"
                " 1, ?, 'architecture', ?, 'codex', 'OUTSIDE_SPECIALIST',"
                " 'TASKFORCE', '{}', 'OUTSIDE', ?, 'SETTLED', ?, ?)",
                (aid, sid, "at" + sid[2:], role,
                 json.dumps(execution) if execution else None, self.T[1],
                 node))
        for n in (1, 2, 3):
            assignment("asg_%d" % n, "sq_%d" % n, "nd_%d" % n, "builder",
                       None)
            plan.execute(
                "INSERT INTO capability_demonstrations (demonstration_id,"
                " specialist_id, assignment_id, standing, capability, role,"
                " environment, system_domains, sequence_id, attempt_id,"
                " task_contract_id, record_hash, contract_digest,"
                " verification_refs, evidence_refs, criteria, outcome,"
                " observed_findings, recorded_utc) VALUES (?, 'sp_1', ?,"
                " 'OUTSIDE', 'architecture', 'builder', 'e', '[]', ?, ?,"
                " 'tc', ?, 'cd', '[]', '{}', '{}', 'QUALIFYING', '[]', ?)",
                ("dem_%d" % n, "asg_%d" % n, "sq_%d" % n, "at_%d" % n,
                 "sha256:rec%d" % n, self.T[2 + n]))
        assignment("asg_r", "sq_r", "nd_r", "reviewer", {
            "review": {"verdict": "EXAMINED", "judgment": judgment}})
        plan.execute(
            "INSERT INTO proposals (proposal_id, cycle_id, class,"
            " objective_id, status, rationale, body, snapshot_entries,"
            " created_utc, sequence_id) VALUES ('prop:r', 0,"
            " 'REQUEST_REVIEW', 'obj', 'ADMITTED', 'r', ?, 0, ?, 'sq_r')",
            (json.dumps({"review_of": {"record_hash": "sha256:rec1"}}),
             self.T[6]))
        plan.execute(
            "INSERT INTO taskforce_seats (seat_id, membership_id,"
            " specialist_id, capability, role, status, created_utc,"
            " retained_since_utc, updated_utc) VALUES ('seat_1', 'mb_1',"
            " 'sp_1', 'architecture', 'builder', 'ESTABLISHED', ?, ?, ?)",
            (self.T[20], self.T[20], self.T[30]))
        for did, kind, ids, at in (("rd_1", "RETAIN", ["dem_1"], 20),
                                   ("rd_2", "ESTABLISH",
                                    ["dem_1", "dem_2", "dem_3"], 30)):
            plan.execute(
                "INSERT INTO retention_decisions (decision_id, kind,"
                " specialist_id, seat_id, capability, role,"
                " demonstration_ids, rationale, decided_by, decided_utc)"
                " VALUES (?, ?, 'sp_1', 'seat_1', 'architecture', 'builder',"
                " ?, 'r', 'planner', ?)", (did, kind, json.dumps(ids),
                                           self.T[at]))
        plan.commit()
        plan.close()
        paths = {n: os.path.join(tmp, n) for n in extract.DATABASES}
        conns = {n: extract.open_snapshot(p) for n, p in paths.items()}
        for c in conns.values():
            self.addCleanup(c.close)
        ledger = extract.Ledger(conns, extract.Rows(conns), extract.Store(
            os.path.join(tmp, "store")), tmp, None, {})
        ledger.journal()
        stated = ledger.seats()
        snaps = {n: verify.Snapshot(p) for n, p in paths.items()}
        for s in snaps.values():
            self.addCleanup(s.conn.close)
        d = verify.Derivation(snaps, verify.Store(
            os.path.join(tmp, "store")), tmp, None, {})
        d.journal()
        derived = d.seats()
        out = []
        verify.diff(stated, derived, "seats.json", out)
        self.assertEqual(out, [])
        return stated, {"seats.json": derived}

    def _verdicts(self, truth):
        return {c["kind"]: c["checks"]["SEAT_EVIDENCE"]
                for c in verify.seat_checks(truth)}

    def test_seats_given_on_accepted_work_pass(self):
        stated, truth = self._fixture()
        self.assertEqual(self._verdicts(truth), {"RETAIN": "PASS",
                                                 "ESTABLISH": "PASS"})
        self.assertEqual([s["status"] for s in stated["seats"]],
                         ["ESTABLISHED"])
        first = stated["demonstrations"][0]
        self.assertEqual((first["unit"], first["judgments"]),
                         ("node:nd_1", [["sq_r", "ACCEPT", self.T[10]]]))

    def test_a_result_its_review_had_rejected_earns_no_seat(self):
        _stated, truth = self._fixture("REJECT")
        self.assertEqual(self._verdicts(truth), {"RETAIN": "FAIL",
                                                 "ESTABLISH": "FAIL"})
        self.assertIn("its review sq_r had rejected", verify.seat_checks(
            truth)[0]["problems"][0])

    def test_a_rejection_after_the_decision_is_not_held_against_it(self):
        _stated, truth = self._fixture("REJECT", reviewed_at=25)
        self.assertEqual(self._verdicts(truth), {"RETAIN": "PASS",
                                                 "ESTABLISH": "FAIL"})

    def test_each_planted_semantic_fault_is_caught(self):
        _stated, truth = self._fixture()
        results = verify.run_seat_matrix(truth)
        self.assertEqual(len(results), len(verify.SEAT_FAULTS))
        for m in results:
            with self.subTest(m["fault"]):
                self.assertTrue(m["caught"], m)

    def test_each_planted_fact_fault_differs(self):
        stated, truth = self._fixture()
        plants = [f for f in verify.FAULTS if f[2] == "seats.json"]
        self.assertEqual(len(plants), 2)
        for title, expected, _doc, plant in plants:
            with self.subTest(title):
                doc = json.loads(json.dumps(stated))
                plant(doc)
                out = []
                verify.diff(doc, truth["seats.json"], "seats.json", out)
                self.assertTrue(out, title)
                self.assertEqual(expected, "FACT_MISMATCH")

    def test_a_scan_made_before_the_document_lacks_nothing(self):
        _stated, truth = self._fixture()
        self.assertFalse(verify.optional_doc_holds("seats.json", truth))

    def test_the_threshold_is_the_runtimes(self):
        from intelligence import runtime
        source = open(runtime.__file__, encoding="utf-8").read()
        self.assertIn("established_threshold = %d" % verify.SEAT_THRESHOLD,
                      source)


class AnswerTests(unittest.TestCase):
    """D-TF-109 (work order 5): every decision of a recorded Delegator
    answer has one result, and a malformed one a refusal with its reason;
    written by the runtime's own functions and read alike by both tools."""

    T = "2026-12-03T18:30:00.000Z"
    BAD = {"class": "ADD_EDGE", "source_node": "a", "target_node": "b",
           "dependency_kind": "AFTER"}

    def _fixture(self, decisions):
        from intelligence.orchestrator import (OrchestrationApplicator,
                                               mark_malformed)
        from intelligence.planstore import PlanStore
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(
            tmp, ignore_errors=True))
        plan = PlanStore(os.path.join(tmp, "intelligence.db"))
        recorded = mark_malformed(decisions)
        plan.record_orchestration_reasoning(
            "digest", "opus-orchestrator/v1",
            json.dumps(recorded, sort_keys=True), self.T, objectives=["obj"])
        plan.persist_orchestration_application(
            "digest", OrchestrationApplicator(plan).apply(recorded, self.T))
        plan.close()
        sqlite3.connect(os.path.join(tmp, "autobot.db")).close()
        paths = {n: os.path.join(tmp, n) for n in extract.DATABASES}
        conns = {n: extract.open_snapshot(p) for n, p in paths.items()}
        for c in conns.values():
            self.addCleanup(c.close)
        stated = extract.Ledger(conns, extract.Rows(conns), extract.Store(
            os.path.join(tmp, "store")), tmp, None, {}).reasoning()
        snaps = {n: verify.Snapshot(p) for n, p in paths.items()}
        for s in snaps.values():
            self.addCleanup(s.conn.close)
        derived = verify.Derivation(snaps, verify.Store(
            os.path.join(tmp, "store")), tmp, None, {}).reasoning()
        out = []
        verify.diff(stated, derived, "reasoning.json", out)
        self.assertEqual(out, [])
        return stated, {"reasoning.json": derived}

    def _verdicts(self, truth):
        return [c["checks"]["DECISIONS_ANSWERED"]
                for c in verify.answer_checks(truth)]

    def test_a_malformed_decision_is_refused_and_the_reading_passes(self):
        stated, truth = self._fixture([self.BAD, {"class": "COMPLETE_RUN"}])
        (answer,) = stated["orchestration_reasoning"]
        self.assertEqual((answer["decisions"], answer["applied"],
                          answer["malformed"], answer["malformed_refused"]),
                         (2, 2, 1, 1))
        self.assertEqual(self._verdicts(truth), ["PASS"])

    def test_an_answer_that_decides_nothing_has_nothing_to_read(self):
        _stated, truth = self._fixture([])
        self.assertEqual(self._verdicts(truth), [])

    def test_each_planted_fault_is_caught(self):
        stated, truth = self._fixture([self.BAD])
        results = verify.run_answer_matrix(truth)
        self.assertEqual(len(results), len(verify.ANSWER_FAULTS))
        for m in results:
            with self.subTest(m["fault"]):
                self.assertTrue(m["caught"], m)
        (plant,) = [f for f in verify.FAULTS if f[0] ==
                    "an answer's malformed decision unstated"]
        doc = json.loads(json.dumps(stated))
        plant[3](doc)
        out = []
        verify.diff(doc, truth["reasoning.json"], "reasoning.json", out)
        self.assertTrue(out)


class SelfUpdateTests(unittest.TestCase):
    """D-TF-96 and D-TF-97 (work order 5): the standing objective's scope
    and receipts, a standing grant and its publication, a self-update and
    the deployed version's effect record, written by the runtime's own
    functions and read alike by both tools; the four readings pass on the
    runtime's records, and each planted fault is caught."""

    T = ["2026-12-03T09:%02d:00.000Z" % k for k in range(60)]
    CHANGED = ["src/intelligence/candidates.py",
               "src/intelligence/test_candidate_recurrence.py"]

    def _git(self, root, *args):
        import subprocess
        return subprocess.run(["git", "-C", root] + list(args),
                              capture_output=True, text=True,
                              check=True).stdout.strip()

    def _fixture(self):
        from intelligence import candidates, ownership, problems
        from intelligence.coordinator import (
            CoordinatorService, DeclaredRealizationCoordinatorPolicy)
        from intelligence.findings import admit_finding
        from intelligence.planstore import PlanStore
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(
            tmp, ignore_errors=True))
        repo = os.path.join(tmp, "repo")
        os.makedirs(repo)
        self._git(repo, "init", "-q", "-b", "main")
        with open(os.path.join(repo, "a.txt"), "w") as fh:
            fh.write("a\n")
        self._git(repo, "add", "a.txt")
        self._git(repo, "-c", "user.email=t@test.invalid", "-c",
                  "user.name=t", "commit", "-q", "-m", "a")
        old = self._git(repo, "rev-parse", "HEAD")
        os.makedirs(os.path.join(repo, "src", "intelligence"))
        for name in self.CHANGED:
            with open(os.path.join(repo, *name.split("/")), "w") as fh:
                fh.write("x = 1\n")
            self._git(repo, "add", name)
        self._git(repo, "-c", "user.email=t@test.invalid", "-c",
                  "user.name=t", "commit", "-q", "-m", "fix")
        new = self._git(repo, "rev-parse", "HEAD")
        auth = sqlite3.connect(os.path.join(tmp, "autobot.db"))
        auth.executescript(
            "CREATE TABLE transition_journal (seq INTEGER PRIMARY KEY,"
            " payload TEXT, appended_utc TEXT);"
            "CREATE TABLE permit_state (sequence_id TEXT PRIMARY KEY,"
            " permitted_uses INTEGER, consumed_uses INTEGER, reserved_uses"
            " INTEGER, version INTEGER);"
            "CREATE TABLE effect_intents (intent_id TEXT PRIMARY KEY,"
            " effect_id TEXT, intent_class TEXT, state TEXT, sequence_id"
            " TEXT, attempt_id TEXT, created_utc TEXT, target TEXT,"
            " expected_old TEXT, new_value TEXT, version INTEGER);")
        auth.execute("INSERT INTO transition_journal VALUES (1, ?, ?)", (
            json.dumps({"machine": "standing_permit_state",
                        "rule": "ch2:grant-permit", "subject_id": "sq_fix"}),
            self.T[12]))
        auth.execute("INSERT INTO permit_state VALUES ('sq_fix', 1, 1, 0,"
                     " 2)")
        auth.execute("INSERT INTO effect_intents VALUES ('in_1', 'ef_1',"
                     " 'LOCAL_CAS', 'HAPPENED', 'sq_fix', 'at_fix', ?,"
                     " 'refs/heads/main', ?, ?, 2)", (self.T[13], old, new))
        auth.commit()
        auth.close()

        class _Clock:
            def now(self):
                import datetime
                return datetime.datetime(2026, 12, 3, 9, 1, 0)

        plan = PlanStore(os.path.join(tmp, "intelligence.db"))
        problems.ensure_standing_objective(plan, self.T[1])
        scope = problems.standing_scope_record(repo)
        digest = problems.record_standing_scope(plan, scope, self.T[2])
        plan.add_objective("obj-review", "Review it.", "operator", self.T[3],
                           realization="ENGINEER_ELEVATED")
        CoordinatorService(plan, DeclaredRealizationCoordinatorPolicy(),
                           _Clock()).admit_objective("obj-review", self.T[3])
        cycle = plan.open_cycle(self.T[4], 0, None)
        with plan.transaction() as cur:
            cur.execute(
                "INSERT INTO proposals (proposal_id, cycle_id, class,"
                " objective_id, status, rationale, body, snapshot_entries,"
                " created_utc, sequence_id) VALUES ('prop:sq_rv', ?,"
                " 'INVESTIGATE', 'obj-review', 'ADMITTED', 'r', '{}', 0, ?,"
                " 'sq_rv')", (cycle, self.T[4]))
        finding = admit_finding(plan, {
            "attempt_id": "at_rv", "sequence_id": "sq_rv",
            "role": "investigator", "finding_class": "implementation_defect",
            "affected_component": "src/intelligence/candidates.py",
            "significance": "high", "confidence": "high",
            "relation_to_requirement": "outside",
            "statement": "a LINK to a COMPLETE objective hides a recurrence"},
            self.T[5])
        ownership.assign_owners(plan, self.T[5])
        candidates.propose(plan, {
            "parent_objective_id": "obj-review", "finding_ids": [finding],
            "evidence_refs": [], "proposed_text": "Fix the recurrence rule.",
            "proposed_realization": "ORCHESTRATOR_ELEVATED",
            "design_constraints": [],
            "target": {"component": "src/intelligence/candidates.py",
                       "requirements": ["D-TF-95"]},
            "scope_delta": "Autobot's own code",
            "relation": candidates.REQUIRED_BY}, "ENGINEER",
            "ENGINEER@obj-review", self.T[6])
        (entry,) = candidates.admit_candidates(plan, self.T[7])
        fix = entry["objective_id"]
        self.assertTrue(entry.get("standing_receipt"))
        cycle = plan.open_cycle(self.T[8], 0, None)
        with plan.transaction() as cur:
            cur.execute(
                "INSERT INTO proposals (proposal_id, cycle_id, class,"
                " objective_id, status, rationale, body, snapshot_entries,"
                " created_utc, sequence_id) VALUES ('prop:sq_fix', ?,"
                " 'CREATE_TASK', ?, 'ADMITTED', 'f', '{}', 0, ?, 'sq_fix')",
                (cycle, fix, self.T[8]))
            plan.emit_workforce_event(
                cur, "standing_permit:sq_fix", "standing_permit", "sq_fix",
                {"objective_id": fix, "left": 2, "basis":
                 entry["standing_receipt"], "scope_sha256": digest,
                 "attempt_id": "at_fix", "target_ref": "refs/heads/main",
                 "expected_old": old, "new_value": new,
                 "changed_paths": list(self.CHANGED),
                 "rule": "DEC-35/DEC-40; work order 5 standing scope"},
                self.T[12])
            cur.execute(
                "INSERT INTO orchestration_runs (orchestration_id,"
                " objective_id, mode, status, created_utc, completed_utc,"
                " created_by) VALUES ('or_fix', ?, 'ORCHESTRATOR_ELEVATED',"
                " 'COMPLETED', ?, ?, 'coordinator')",
                (fix, self.T[8], self.T[20]))
            cur.execute("INSERT INTO meta (key, value) VALUES"
                        " ('outcome:or_fix', ?)", (json.dumps(
                            {"fulfillment": "FULFILLED"}),))
            plan.emit_workforce_event(
                cur, "self_update:" + new, "self_update", new,
                {"from": old, "to": new, "commits": [new],
                 "tests": ["tests/autobot/test_objective_candidates.py"],
                 "received": []}, self.T[25])
            plan.emit_workforce_event(
                cur, "self_update_effective:" + new, "self_update_effective",
                new, {"revision": new, "from": old, "commits": [new],
                      "tests": ["tests/autobot/test_objective_candidates.py"],
                      "passed": True, "summary": "12 passed"}, self.T[31])
        plan.close()
        paths = {n: os.path.join(tmp, n) for n in extract.DATABASES}
        conns = {n: extract.open_snapshot(p) for n, p in paths.items()}
        for c in conns.values():
            self.addCleanup(c.close)
        stated = extract.Ledger(conns, extract.Rows(conns), extract.Store(
            os.path.join(tmp, "store")), tmp, None, {}).self_update()
        snaps = {n: verify.Snapshot(p) for n, p in paths.items()}
        for s in snaps.values():
            self.addCleanup(s.conn.close)
        derived = verify.Derivation(snaps, verify.Store(
            os.path.join(tmp, "store")), tmp, None, {}).self_update()
        out = []
        verify.diff(stated, derived, "self_update.json", out)
        self.assertEqual(out, [])
        launches = {"launches": [
            {"launch_id": "ln_before", "started_utc": self.T[0],
             "code": {"revision": old}},
            {"launch_id": "ln_after", "started_utc": self.T[30],
             "code": {"revision": new}}]}
        return stated, {"self_update.json": derived,
                        "launches.json": launches}

    def test_both_tools_read_the_scope_receipts_grants_and_deployment(self):
        stated, truth = self._fixture()
        self.assertEqual(stated["standing"]["status"], "ACTIVE")
        self.assertEqual(len(stated["receipts"]), 1)
        self.assertEqual(stated["scope"]["scope_sha256"],
                         stated["receipts"][0]["scope_sha256"])
        (grant,) = stated["grants"]
        self.assertEqual(grant["permit"]["permitted_uses"], 1)
        self.assertEqual(len(grant["intents"]), 1)
        # What Git says the granted commit changes (D-TF-102).
        self.assertEqual(grant["changes"], self.CHANGED)
        self.assertEqual(stated["refusals"], [])
        self.assertEqual([e["kind"] for e in stated["deployments"]],
                         ["self_update", "self_update_effective"])

    def test_the_runtimes_records_pass_every_reading(self):
        _stated, truth = self._fixture()
        readings = {}
        for item in verify.self_update_checks(truth):
            for kind, value in item["checks"].items():
                readings.setdefault(kind, []).append(value)
                self.assertEqual(value, "PASS", item["problems"])
        self.assertEqual(sorted(readings), sorted(verify.SU_KINDS))

    def test_a_deployment_no_launch_ran_yet_is_open(self):
        _stated, truth = self._fixture()
        truth["launches.json"]["launches"].pop()
        (deployment,) = [i for i in verify.self_update_checks(truth)
                         if i["kind"] == "deployment"]
        self.assertEqual(deployment["checks"]["SELF_UPDATE_DEPLOYMENT"],
                         "OPEN")
        self.assertEqual(deployment["checks"]["SELF_UPDATE_EFFECTIVE"],
                         "FAIL")

    def test_each_planted_semantic_fault_is_caught(self):
        _stated, truth = self._fixture()
        results = verify.run_self_update_matrix(truth)
        self.assertEqual(len(results), len(verify.SELF_UPDATE_FAULTS))
        for m in results:
            with self.subTest(m["fault"]):
                self.assertTrue(m["caught"], m)

    def test_each_planted_fact_fault_differs(self):
        stated, truth = self._fixture()
        plants = [f for f in verify.FAULTS if f[2] == "self_update.json"]
        self.assertEqual(len(plants), 3)
        for title, expected, _doc, plant in plants:
            with self.subTest(title):
                doc = json.loads(json.dumps(stated))
                plant(doc)
                out = []
                verify.diff(doc, truth["self_update.json"],
                            "self_update.json", out)
                self.assertTrue(out, title)
                self.assertEqual(expected, "FACT_MISMATCH")

    def test_a_grant_made_before_the_rule_is_read_from_git(self):
        """It names no path; what its commit changes is read all the same."""
        _stated, truth = self._fixture()
        (grant,) = truth["self_update.json"]["grants"]
        del grant["facts"]["changed_paths"]
        (item,) = [i for i in verify.self_update_checks(truth)
                   if i["kind"] == "grant"]
        self.assertEqual(item["checks"], {"SELF_UPDATE_PUBLICATION": "PASS"})
        grant["changes"] = ["src/autobot/sequencer.py"]
        (item,) = [i for i in verify.self_update_checks(truth)
                   if i["kind"] == "grant"]
        self.assertEqual(item["checks"], {"SELF_UPDATE_PUBLICATION": "FAIL"})
        self.assertIn("(I-33)", item["problems"][0])

    def test_the_tools_read_changed_paths_as_the_runtime_does(self):
        """A renamed file is both its paths, in all three."""
        from autobot.git_adapter import changed_paths
        with tempfile.TemporaryDirectory() as tmp:
            repo = os.path.join(tmp, "repo")
            os.makedirs(repo)
            self._git(repo, "init", "-q", "-b", "main")
            commits = []
            for path in ("outside.txt", "inside.txt"):
                if commits:
                    self._git(repo, "mv", "outside.txt", path)
                else:
                    with open(os.path.join(repo, path), "w") as fh:
                        fh.write("one line\n" * 40)
                    self._git(repo, "add", path)
                self._git(repo, "-c", "user.email=t@test.invalid", "-c",
                          "user.name=t", "commit", "-q", "-m", path)
                commits.append(self._git(repo, "rev-parse", "HEAD"))
            old, new = commits
            both = ["inside.txt", "outside.txt"]
            self.assertEqual(changed_paths(repo, old, new), both)
            self.assertEqual(extract.paths_changed([None, repo], old, new),
                             both)
            self.assertEqual(verify.su_paths(
                [None, repo], {"expected_old": old, "new_value": new}), both)
            self.assertIsNone(extract.paths_changed([tmp], old, new))
            self.assertIsNone(verify.su_paths(
                [repo], {"expected_old": old, "new_value": "c" * 40}))

    def test_without_a_standing_objective_nothing_is_read(self):
        self.assertEqual(verify.self_update_checks({}), [])
        self.assertEqual(verify.self_update_checks(
            {"self_update.json": {"standing": None, "scope": None,
                                  "scopes": [], "receipts": [],
                                  "candidates": [], "grants": [],
                                  "deployments": [], "received": []}}), [])


class _ChangeSource:
    """What the package validator's change check reads of a scan."""

    def __init__(self, intel, auth, store, items):
        self.intel, self.auth, self.store = intel, auth, store
        self._items = items

    def change_items(self):
        return self._items


class _AuthoritySource(_ChangeSource):
    """What the package validator's self-deployment check reads of a
    scan."""

    def __init__(self, intel, auth, store, items, launches):
        _ChangeSource.__init__(self, intel, auth, store, items)
        self._launches = launches

    def self_update_items(self):
        return self._items

    def launches(self):
        return self._launches


class ChangeReviewTests(unittest.TestCase):
    """D-TF-100 and D-TF-101 (work order 5): the runtime's own driven runs
    (tests/autobot/test_reviewed_publication.py), read alike by both tools;
    the three readings on the runtime's records; each planted fault caught;
    and the package's document with its validation."""

    def _world(self, received, scripts, left=3, permit=False):
        sys.path.insert(0, os.path.join(ROOT, "tests", "autobot"))
        try:
            from test_reviewed_publication import _World
        finally:
            sys.path.pop(0)
        world = _World()
        world.setUp()
        self.addCleanup(world.tearDown)
        if received:
            world._standing()
        world._start(scripts(world), left=left)
        if permit:
            world.rt.sequencer.grant_permit(
                world._binding("implement")["sequence_id"],
                permitted_uses=1)
            world.driver.run_until_stable(max_steps=64, end_state=True)
        return world

    @staticmethod
    def _scripts(judgment, verdict="EXAMINED"):
        def scripts(world):
            from test_stuck_units import _result, _review
            return {"builder": [_result(world._effect())],
                    "reviewer": [_review(verdict, judgment)]}
        return scripts

    def _read(self, world):
        """(facts, truth, snapshots, store): the copies of the world's two
        databases read by each tool."""
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(
            tmp, ignore_errors=True))
        paths = {}
        for name in extract.DATABASES:
            paths[name] = os.path.join(tmp, name)
            source = sqlite3.connect(str(world.dir / name))
            copy = sqlite3.connect(paths[name])
            source.backup(copy)
            copy.close()
            source.close()
        store = str(world.rt.store.root)
        conns = {n: extract.open_snapshot(p) for n, p in paths.items()}
        for c in conns.values():
            self.addCleanup(c.close)
        ledger = extract.Ledger(conns, extract.Rows(conns),
                                extract.Store(store), tmp, None, {})
        ledger.journal()
        stated = ledger.changes()
        snaps = {n: verify.Snapshot(p) for n, p in paths.items()}
        for s in snaps.values():
            self.addCleanup(s.conn.close)
        d = verify.Derivation(snaps, verify.Store(store), tmp, None, {})
        d.journal()
        truth = {"changes.json": d.changes(),
                 "self_update.json": d.self_update(),
                 "sequences.json": {"sequences": snaps["autobot.db"].rows(
                     "SELECT sequence_id, record_hash FROM sequences")}}
        out = []
        verify.diff(stated, truth["changes.json"], "changes.json", out)
        self.assertEqual(out, [])
        return stated, truth, snaps, d.store

    @staticmethod
    def _values(truth):
        return {(i["kind"], k): v for i in verify.change_checks(truth)
                for k, v in i["checks"].items()}

    ALL = {("run", "CHANGE_REVIEW"): "PASS",
           ("review", "REVIEW_BEFORE_PUBLICATION"): "PASS",
           ("grant", "SELF_UPDATE_REVIEWED"): "PASS"}

    def test_the_runtimes_records_pass_every_reading(self):
        world = self._world(True, self._scripts("ACCEPT"))
        _stated, truth, _snaps, _store = self._read(world)
        self.assertEqual(self._values(truth), self.ALL,
                         verify.change_checks(truth))
        (run,) = truth["changes.json"]["runs"]
        (change,) = run["recorded"]["changes"]
        self.assertEqual((change[0], change[2], change[3], change[5]),
                         ("implement", "ACCEPTED", True, "ACCEPT"))
        (review,) = truth["changes.json"]["reviews"]
        self.assertEqual((review["before_publication"],
                          review["waits_for_acceptance"],
                          review["commit_shown"]), (True, False, True))

    def test_the_record_a_review_before_publication_reviews_is_named(self):
        """v16: its contract has no edge to the record it reviews, so the
        older readings of reviews (judgments, corrections, revisions) saw
        none of these reviews; its proposal names the record."""
        world = self._world(True, self._scripts("ACCEPT"))
        _stated, truth, snaps, store = self._read(world)
        (review,) = truth["changes.json"]["reviews"]
        marks = {"prompt": [], "note": []}
        conns = {n: extract.open_snapshot(s.path) for n, s in snaps.items()}
        for c in conns.values():
            self.addCleanup(c.close)
        ledger = extract.Ledger(conns, extract.Rows(conns),
                                extract.Store(str(world.rt.store.root)),
                                str(world.dir), None, marks)
        d = verify.Derivation(snaps, store, str(world.dir), None, marks)
        for tool in (ledger, d):
            tool.journal()
            tool.objectives()
        named = {}
        for seq in extract.fetch(conns["autobot.db"],
                                 "SELECT * FROM sequences"):
            one, _attempts = ledger.sequence(seq, {})
            other, _attempts = d.sequence(seq, {})
            for key in ("review_of", "before_publication"):
                self.assertEqual(one["record"].get(key),
                                 other["record"].get(key))
            named[seq["sequence_id"]] = (one["record"]["review_of"],
                                         one["record"].get(
                                             "before_publication"))
        self.assertEqual(named.pop(review["sequence_id"]),
                         ([review["reviews_record"]], True))
        for sequence_id, (of, before) in named.items():
            self.assertEqual((of, before), ([], None), sequence_id)

    def test_a_rejected_candidate_leaves_no_grant_to_read(self):
        world = self._world(True, self._scripts("REJECT"))
        _stated, truth, _snaps, _store = self._read(world)
        self.assertEqual(truth["self_update.json"]["grants"], [])
        # The change was retired with the run's end, so none is governed.
        self.assertEqual(self._values(truth), {
            ("run", "CHANGE_REVIEW"): "NOT_APPLICABLE",
            ("review", "REVIEW_BEFORE_PUBLICATION"): "PASS"})

    def test_a_rejected_published_change_is_read_as_recorded(self):
        world = self._world(False, self._scripts("REJECT"), left=None,
                            permit=True)
        _stated, truth, _snaps, _store = self._read(world)
        self.assertEqual(self._values(truth),
                         {("run", "CHANGE_REVIEW"): "PASS"})
        (run,) = truth["changes.json"]["runs"]
        self.assertEqual(run["recorded"]["fulfillment"],
                         "COMPLETED_WITH_REJECTED_WORK")
        # As every run was recorded before the rule: FULFILLED, no policy.
        run["recorded"] = {"fulfillment": "FULFILLED",
                           "own_fulfillment": None,
                           "completion_policy": None, "changes": []}
        (item,) = verify.change_checks(truth)
        self.assertEqual(item["checks"], {"CHANGE_REVIEW": "FAIL"})
        self.assertEqual(len(item["problems"]), 2)

    def test_each_planted_semantic_fault_is_caught(self):
        world = self._world(True, self._scripts("ACCEPT"))
        _stated, truth, _snaps, _store = self._read(world)
        results = verify.run_change_matrix(truth)
        self.assertEqual(len(results), len(verify.CHANGE_FAULTS))
        for m in results:
            with self.subTest(m["fault"]):
                self.assertTrue(m["caught"], m)

    def test_each_planted_fact_fault_differs(self):
        world = self._world(True, self._scripts("ACCEPT"))
        stated, truth, _snaps, _store = self._read(world)
        plants = [f for f in verify.FAULTS if f[2] == "changes.json"]
        self.assertEqual(len(plants), 2)
        for title, expected, _doc, plant in plants:
            with self.subTest(title):
                doc = json.loads(json.dumps(stated))
                plant(doc)
                out = []
                verify.diff(doc, truth["changes.json"], "changes.json", out)
                self.assertTrue(out, title)
                self.assertEqual(expected, "FACT_MISMATCH")

    def test_a_wait_at_the_boundary_ends_at_the_review_that_rejects(self):
        wait = {"verified_utc": "2026-12-03T10:00:00.000Z", "permit": None,
                "left_verified_utc": None}
        rejected = "2026-12-03T10:30:00.000Z"
        self.assertEqual(verify.pw_interval(wait),
                         (wait["verified_utc"], None, None))
        self.assertEqual(verify.pw_interval(wait, (rejected,)),
                         (wait["verified_utc"], rejected, "REVIEW"))

    def test_a_scan_made_before_the_rule_lacks_nothing(self):
        world = self._world(False, self._scripts("ACCEPT"), left=None,
                            permit=True)
        _stated, truth, _snaps, _store = self._read(world)
        self.assertTrue(verify.optional_doc_holds("changes.json", truth))
        for run in truth["changes.json"]["runs"]:
            run["recorded"]["completion_policy"] = None
        self.assertFalse(verify.optional_doc_holds("changes.json", truth))

    def _package(self, world):
        stated, truth, snaps, store = self._read(world)
        items = verify.change_checks(truth)
        from test_stuck_units import OBJECTIVE
        doc = producer.change_document(stated, items, OBJECTIVE)
        source = _ChangeSource(snaps["intelligence.db"], snaps["autobot.db"],
                               store, items)
        return doc, source, items, stated, OBJECTIVE

    def test_the_package_states_the_readings_and_validates(self):
        world = self._world(True, self._scripts("ACCEPT"))
        doc, source, _items, _stated, _oid = self._package(world)
        self.assertEqual({k: r["verdict"] for k, r in
                          doc["readings"].items()},
                         {k: "PASS" for k in verify.CH_KINDS})
        fails = validator.Fails()
        out = validator.check_changes({"change_review.json": doc}, source,
                                      fails)
        self.assertEqual(fails.items, [])
        self.assertEqual(out["changes"], "PASS")
        planted = [f for f in validator.FAULTS
                   if f[2] == "change_review.json"]
        self.assertEqual(len(planted), 4)
        for title, expected, _doc, plant in planted:
            with self.subTest(title):
                bad = json.loads(json.dumps(doc))
                plant(bad)
                fails = validator.Fails()
                validator.check_changes({"change_review.json": bad}, source,
                                        fails)
                self.assertIn(expected, fails.codes())

    # -- the authority record (work order 5, section 23) --------------------

    def _authority(self, world):
        """The package's self-deployment document of a driven world whose
        launch froze a configuration, and what the validator reads."""
        from intelligence import launch_identity
        identity, data = launch_identity.configuration(
            str(world.dir), {"deployment": {"self_update": True},
                             "routing": {"routes": {}}}, {})
        launch_identity.record(
            world.plan, world.rt.store, "2020-01-01T00:00:00Z",
            {"root": ROOT, "revision": "a" * 40, "tree": "b" * 40,
             "dirty": [], "diff_sha256": "sha256:" + "c" * 64},
            launch_identity.data_root(
                str(world.dir), str(world.dir / "autobot.db"),
                str(world.dir / "intelligence.db"), str(world.rt.store.root)),
            identity, data, launch_identity.requirement_set(ROOT),
            command="engineer")
        _stated, truth, snaps, store = self._read(world)
        conns = {n: extract.open_snapshot(s.path) for n, s in snaps.items()}
        for c in conns.values():
            self.addCleanup(c.close)
        ledger = extract.Ledger(conns, extract.Rows(conns), extract.Store(
            str(world.rt.store.root)), str(world.dir), None,
            {"prompt": [], "note": []})
        ledger.journal()
        ledger.objectives()
        doc = ledger.self_update()
        g = object.__new__(producer.Generation)
        g.conns, g.rows = conns, producer.X.Rows(conns)
        g.store = producer.X.Store(str(world.rt.store.root))
        g.facts = {
            "launches.json": ledger.launches(),
            "publication.json": ledger.publication(),
            "sequences.json": {"sequences": [
                ledger.sequence(s, {})[0] for s in extract.fetch(
                    conns["autobot.db"], "SELECT * FROM sequences")]}}
        package = object.__new__(producer.Package)
        package.g = g
        items = verify.self_update_checks({
            "self_update.json": truth["self_update.json"],
            "launches.json": g.facts["launches.json"]})
        body = producer.self_update_document(
            doc, items, producer.authority_records(
                doc, package.authority_sources(doc)))
        return body, _AuthoritySource(
            snaps["intelligence.db"], snaps["autobot.db"], store, items,
            g.facts["launches.json"])

    def test_the_package_states_each_grants_authority(self):
        world = self._world(True, self._scripts("ACCEPT"))
        body, source = self._authority(world)
        (record,) = body["authority"]
        by = record["configured_by"]
        self.assertEqual((by["standing_objective"]["objective_id"],
                          by["standing_objective"]["authored_by"]),
                         ("obj-standing-engineering", "operator"))
        self.assertEqual((by["launch"]["revision"],
                          by["launch"]["self_update"]), ("a" * 40, True))
        self.assertEqual(by["scope_sha256"], body["scope_sha256"])
        self.assertTrue(by["scope_recorded_utc"])
        terms = record["scope"]
        self.assertEqual((terms["eligible_refs"],
                          terms["publications_per_driver_start"],
                          terms["review"]),
                         (["refs/heads/main"], 3,
                          "review-before-publication/v1"))
        self.assertIn("src/autobot/sequencer.py", terms["excluded_paths"])
        self.assertEqual(record["received"]["receipt_id"], "sr_1")
        self.assertEqual(record["review"]["judgment"], "ACCEPT")
        self.assertEqual((record["permit"]["permitted_uses"],
                          record["permit"]["consumed_uses"],
                          record["remaining"]), (1, 1, 2))
        (effect,) = record["effects"]
        self.assertEqual((effect["state"], effect["target"],
                          effect["expected_old"], effect["new_value"]),
                         ("HAPPENED", "refs/heads/main", world.sha_old,
                          world.sha_new))
        self.assertTrue(record["candidate"]["receipt_sha256"])
        # The journal from the grant on: the permit, its one use, the
        # publication, what the branch showed, and the acceptance after it
        # (an intent is made inside the COMMITTING entry).
        self.assertEqual(
            [(e["machine"], e["to_state"]) for e in record["journal"]],
            [("standing_permit_state", "GRANTED"),
             ("permit_reservation", "RESERVED"),
             ("sequence", "COMMITTING"), ("effect_intent", "HAPPENED"),
             ("permit_reservation", "CONSUMED"), ("sequence", "COMMITTED"),
             ("sequence", "ACCEPTED"),
             ("sequence", "DEPENDENCIES_RELEASED"),
             ("sequence", "COMPLETED")])
        self.assertEqual([e["observation"] for e in record["journal"]
                          if e["machine"] == "effect_intent"],
                         ["target_equals_new"])
        self.assertIn((record["acceptance"][0], "ACCEPTED"),
                      [(e["seq"], e["to_state"]) for e in record["journal"]])
        fails = validator.Fails()
        out = validator.check_self_update({"self_deployment.json": body},
                                          source, fails)
        self.assertEqual(fails.items, [])
        self.assertEqual(out["authority_records"], 1)
        planted = [f for f in validator.FAULTS
                   if f[2] == "self_deployment.json"]
        self.assertEqual(len(planted), 6)
        for title, expected, _doc, plant in planted:
            with self.subTest(title):
                bad = json.loads(json.dumps(body))
                plant(bad)
                fails = validator.Fails()
                validator.check_self_update({"self_deployment.json": bad},
                                            source, fails)
                self.assertIn(expected, fails.codes())

    def test_without_a_grant_there_is_no_authority_record(self):
        world = self._world(True, self._scripts("REJECT"))
        body, source = self._authority(world)
        self.assertEqual(body["authority"], [])
        fails = validator.Fails()
        out = validator.check_self_update({"self_deployment.json": body},
                                          source, fails)
        self.assertEqual(fails.items, [])
        self.assertEqual(out["authority_records"], 0)

    def test_the_launch_in_force_is_the_newest_started_by_then(self):
        rows = [{"launch_id": "a", "started_utc": "2026-12-03T01:00:00Z"},
                {"launch_id": "b", "started_utc": "2026-12-03T03:00:00Z"}]
        for when, want in (("2026-12-03T02:00:00Z", "a"),
                           ("2026-12-03T03:00:00Z", "b"),
                           ("2026-12-03T09:00:00Z", "b")):
            self.assertEqual(producer.launch_in_force(rows, when)[
                "launch_id"], want)
        self.assertIsNone(producer.launch_in_force(
            rows, "2026-12-03T00:00:00Z"))

    def test_the_package_reads_the_fulfillment_the_reviews_give(self):
        world = self._world(False, self._scripts("REJECT"), left=None,
                            permit=True)
        _doc, source, items, stated, oid = self._package(world)
        left = producer.change_left(stated, items, oid)
        self.assertEqual(left, {"policy": "change-review/v1",
                                "rejected": ["implement"],
                                "unreviewed": []})
        self.assertEqual(validator.change_left_derived(source, oid), left)
        self.assertEqual(producer.fulfillment_status(
            True, [], bool(left["rejected"]), [], left["unreviewed"], []),
            "COMPLETED_WITH_REJECTED_WORK")
        self.assertIsNone(producer.change_left(stated, items, "obj-other"))

    def test_the_tools_name_the_runtimes_rules(self):
        from autobot.work_profile import (
            WORK_PROFILES, default_finalization_class)
        from intelligence import closure, problems
        self.assertEqual(verify.CH_POLICY, closure.CHANGE_REVIEW_POLICY)
        self.assertEqual(producer.CHANGE_POLICY,
                         closure.CHANGE_REVIEW_POLICY)
        self.assertEqual(verify.CH_RULE, problems.REVIEW_BEFORE_PUBLICATION)
        changing = sorted(p for p in WORK_PROFILES
                          if default_finalization_class(p) ==
                          "SOURCE_MODIFYING")
        self.assertEqual(sorted(verify.CH_PROFILES), changing)
        self.assertEqual(sorted(extract.CHANGE_PROFILES), changing)
        sample = {"fulfillment": "FULFILLED", "basis": {
            "completion_policy": verify.CH_POLICY, "change_review": {
                "changes": [{"node_key": "n", "sequence_id": "sq_1",
                             "state": "ACCEPTED", "required": True,
                             "review_sequence_id": "sq_r",
                             "judgment": "ACCEPT"}]}}}
        self.assertEqual(verify.ch_stated(sample),
                         extract.stated_change_outcome(sample))


class RecurrenceReadingTests(unittest.TestCase):
    """D-TF-95 (work order 5, section 14), the reading alone: a candidate
    equal to a problem whose objective is COMPLETE recurs when one of its
    findings came after the completion, and is then minted as the problem's
    next objective with its record; a LINK there hides the recurrence;
    findings that predate the completion reuse the completed result."""

    KEY = "ock_" + "4" * 32

    def _doc(self, status, objective_id, finding_at, records=()):
        prior = "obj-cand-" + "4" * 16
        return {
            "objectives": [
                {"objective_id": "obj-parent", "status": "ACTIVE",
                 "completed_utc": None, "authored_by": "operator",
                 "realization": "ENGINEER_ELEVATED", "constraints": []},
                {"objective_id": prior, "status": "COMPLETE",
                 "completed_utc": "2026-12-03T05:00:00.000Z",
                 "authored_by": "candidate:oc_1",
                 "realization": "ORCHESTRATOR_ELEVATED", "constraints": []}],
            "findings": [
                {"finding_id": "f1", "admitted_utc": "2026-12-03T01:00:00Z",
                 "owner": {"owner_role": "ENGINEER", "owner": "ENGINEER@p",
                           "objective_id": "obj-parent"}},
                {"finding_id": "f2", "admitted_utc": finding_at,
                 "owner": {"owner_role": "ENGINEER", "owner": "ENGINEER@p",
                           "objective_id": "obj-parent"}}],
            "candidates": [
                {"candidate_id": "oc_1", "dedup_key": self.KEY,
                 "status": "MINTED", "objective_id": prior,
                 "parent_objective_id": "obj-parent", "finding_ids": ["f1"],
                 "decided_utc": "2026-12-03T02:00:00.000Z",
                 "created_utc": "2026-12-03T02:00:00.000Z",
                 "relation": "DISCOVERED_BY"},
                {"candidate_id": "oc_2", "dedup_key": self.KEY,
                 "status": status, "objective_id": objective_id,
                 "parent_objective_id": "obj-parent", "finding_ids": ["f2"],
                 "decided_utc": "2026-12-03T07:00:00.000Z",
                 "created_utc": "2026-12-03T07:00:00.000Z",
                 "relation": "DISCOVERED_BY"}],
            "relations": [], "recurrences": list(records)}

    def _reading(self, doc):
        promoted = [c for c in doc["candidates"]
                    if c["status"] in ("MINTED", "LINKED")]
        objectives = dict((o["objective_id"], o) for o in doc["objectives"])
        findings = dict((f["finding_id"], f) for f in doc["findings"])
        prior = "obj-cand-" + "4" * 16
        out = {}
        for c in promoted[1:]:
            o = objectives[prior]
            later = sorted((findings[f]["admitted_utc"], f)
                           for f in c["finding_ids"]
                           if findings[f]["admitted_utc"] > o["completed_utc"])
            out[c["candidate_id"]] = later
        return out

    def test_the_reading_names_the_recurrence_and_its_objective(self):
        """The rule's pieces, as the verifier states them: the earliest
        finding after the completion, and the next objective's id."""
        doc = self._doc("MINTED", "obj-cand-" + "4" * 16 + "-r2",
                        "2026-12-03T06:00:00.000Z")
        self.assertEqual(self._reading(doc)["oc_2"],
                         [("2026-12-03T06:00:00.000Z", "f2")])
        self.assertIn("OBJECTIVE_RECURRENCE", verify.REALIZATION_KINDS)
        self.assertIn("a recurrence hidden behind a COMPLETE objective",
                      [f[0] for f in verify.REALIZATION_FAULTS])

    def test_recurrence_records_are_read_by_both_tools(self):
        self.assertEqual(extract.RECURRENCE_COLUMNS,
                         verify.RECURRENCE_COLUMNS)
        self.assertIn("objective_recurrences",
                      extract.STRICT_TABLES["intelligence.db"])
        self.assertIn("objective_recurrences",
                      verify.STRICT_TABLES["intelligence.db"])


class EngineeringReviewTests(unittest.TestCase):
    """D-TF-94 (work order 5): an engineering objective's work and reviews,
    read by both tools from the plan's and the authority's records, and the
    two readings over its run. The record each run carries is the one the
    runtime's engineer_run_outcome writes; the realization proof's shape
    (three REJECT reviews, recorded FULFILLED with no review governing)
    fails both; a record the runtime writes under engineering-review/v1
    passes both; each planted fault is caught."""

    T0 = "2026-12-03T08:00:00.000Z"
    T_DONE = "2026-12-03T10:00:00.000Z"

    def _at(self, k):
        return "2026-12-03T08:%02d:00.000Z" % k

    def _work(self, judgments):
        """The query.tasks rows of the fixture's objective."""
        rows = []
        for i, judgment in enumerate(judgments, 1):
            rows.append({"class": "CREATE_TASK", "proposal_id": "prop:d%d" % i,
                         "sequence_id": "sq_d%d" % i,
                         "record_hash": "rh_d%d" % i, "state": "COMPLETED",
                         "provenance": {}, "attempts": [
                             {"attempt_id": "at_d%d" % i,
                              "state": "VERIFIED"}]})
            rows.append({"class": "REQUEST_REVIEW",
                         "proposal_id": "prop:r%d" % i,
                         "sequence_id": "sq_r%d" % i,
                         "record_hash": "rh_r%d" % i, "state": "COMPLETED",
                         "reviews_record": "rh_d%d" % i,
                         "review_verdict": "EXAMINED",
                         "review_judgment": judgment, "provenance": {},
                         "attempts": [{"attempt_id": "at_r%d" % i,
                                       "state": "VERIFIED"}]})
        return rows

    def _fixture(self, judgments, recorded="policy"):
        """One design per review, each later design proposed in the Engineer
        cycle that consumed the previous review's finding. ``recorded``:
        "policy" (the runtime's own record), "historical" (FULFILLED, no
        policy: the realization proof's) or None."""
        from unittest import mock
        from intelligence import closure
        from intelligence.planstore import PlanStore
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(
            tmp, ignore_errors=True))
        auth = sqlite3.connect(os.path.join(tmp, "autobot.db"))
        auth.executescript(
            "CREATE TABLE sequences (sequence_id TEXT PRIMARY KEY, state"
            " TEXT, record_hash TEXT);"
            "CREATE TABLE attempts (attempt_id TEXT PRIMARY KEY,"
            " sequence_id TEXT, state TEXT, created_utc TEXT);")
        PlanStore(os.path.join(tmp, "intelligence.db")).close()
        plan = sqlite3.connect(os.path.join(tmp, "intelligence.db"))
        plan.execute("INSERT INTO objectives (objective_id, text,"
                     " authored_by, status, created_utc, completed_utc)"
                     " VALUES ('obj-er', 'Design it.', 'operator',"
                     " 'COMPLETE', ?, ?)", (self.T0, self.T_DONE))
        plan.execute("INSERT INTO orchestration_runs (orchestration_id,"
                     " objective_id, mode, status, created_utc,"
                     " completed_utc, created_by) VALUES ('or_er', 'obj-er',"
                     " 'ENGINEER_ELEVATED', 'COMPLETED', ?, ?,"
                     " 'coordinator')", (self.T0, self.T_DONE))
        for i, judgment in enumerate(judgments, 1):
            cycle = 10 * i
            for kind, cls, body, k in (
                    ("d", "CREATE_TASK", {}, 2 * i),
                    ("r", "REQUEST_REVIEW",
                     {"review_of": {"record_hash": "rh_d%d" % i}}, 2 * i + 1)):
                plan.execute(
                    "INSERT INTO proposals (proposal_id, cycle_id, class,"
                    " objective_id, status, rationale, body,"
                    " snapshot_entries, created_utc, sequence_id) VALUES"
                    " (?, ?, ?, 'obj-er', 'ADMITTED', 'r', ?, 0, ?, ?)",
                    ("prop:%s%d" % (kind, i), cycle, cls, json.dumps(body),
                     self._at(k), "sq_%s%d" % (kind, i)))
                auth.execute("INSERT INTO sequences VALUES (?, 'COMPLETED',"
                             " ?)", ("sq_%s%d" % (kind, i),
                                     "rh_%s%d" % (kind, i)))
                auth.execute("INSERT INTO attempts VALUES (?, ?, 'VERIFIED',"
                             " ?)", ("at_%s%d" % (kind, i),
                                     "sq_%s%d" % (kind, i), self._at(k)))
            plan.execute(
                "INSERT INTO project_assignments (assignment_id,"
                " specialist_id, sequence_id, attempt_ordinal, attempt_id,"
                " capability, role, provider, selection_path, decided_by,"
                " selected_reason, standing_at_assignment, execution, status,"
                " selected_utc) VALUES (?, 'sp_rev', ?, 1, ?, 'verification',"
                " 'reviewer', 'codex', 'RETAINED_SEAT', 'TASKFORCE', 'r',"
                " 'ESTABLISHED', ?, 'SETTLED', ?)",
                ("asg_r%d" % i, "sq_r%d" % i, "at_r%d" % i, json.dumps(
                    {"review": {"verdict": "EXAMINED",
                                "judgment": judgment}}), self._at(2 * i + 1)))
            if i < len(judgments):
                plan.execute(
                    "INSERT INTO findings (finding_id, attempt_id,"
                    " sequence_id, role, finding_class, affected_component,"
                    " evidence_refs, significance, confidence,"
                    " relation_to_requirement, admitted_utc,"
                    " consumed_in_cycle) VALUES (?, ?, ?, 'reviewer',"
                    " 'design_gap', 'design', '[]', 'MATERIAL', 'HIGH',"
                    " 'WITHIN_REQUIREMENT', ?, ?)",
                    ("fnd_r%d" % i, "at_r%d" % i, "sq_r%d" % i,
                     self._at(2 * i + 1), 10 * (i + 1)))
        auth.commit()
        auth.close()
        plan.commit()
        plan.close()
        if recorded is not None:
            store = PlanStore(os.path.join(tmp, "intelligence.db"))
            run = {"orchestration_id": "or_er", "objective_id": "obj-er",
                   "created_utc": self.T0}
            if recorded == "policy":
                with mock.patch("intelligence.query.tasks",
                                return_value=self._work(judgments)):
                    value = closure.engineer_run_outcome(store, object(), run)
            else:
                value = {"lifecycle": "COMPLETED", "fulfillment": "FULFILLED",
                         "basis": {"retired": [], "rejected": [],
                                   "unreviewed": [], "no_command_units": [],
                                   "refused_for_budget": []}}
            store.conn.execute("INSERT INTO meta (key, value) VALUES (?, ?)",
                               ("outcome:or_er", json.dumps(value)))
            store.conn.commit()
            store.close()
        paths = {n: os.path.join(tmp, n) for n in extract.DATABASES}
        conns = {n: extract.open_snapshot(p) for n, p in paths.items()}
        for c in conns.values():
            self.addCleanup(c.close)
        stated = extract.Ledger(conns, extract.Rows(conns), extract.Store(
            os.path.join(tmp, "store")), tmp, None, {}).engineering()
        snaps = {n: verify.Snapshot(p) for n, p in paths.items()}
        for s in snaps.values():
            self.addCleanup(s.conn.close)
        derived = verify.Derivation(snaps, verify.Store(
            os.path.join(tmp, "store")), tmp, None, {}).engineering()
        out = []
        verify.diff(stated, derived, "engineering.json", out)
        self.assertEqual(out, [])
        return stated, derived

    def _checks(self, derived):
        (item,) = verify.engineering_checks({"engineering.json": derived})
        return item

    def test_both_tools_read_the_work_and_reviews_alike(self):
        _stated, derived = self._fixture(["REJECT", "ACCEPT"])
        (run,) = derived["runs"]
        self.assertEqual([(w["class"], w["cycle_id"], w["record_hash"],
                           w["review_of"], (w["review"] or {}).get(
                               "judgment")) for w in run["work"]],
                         [("CREATE_TASK", 10, "rh_d1", None, None),
                          ("REQUEST_REVIEW", 10, "rh_r1", "rh_d1", "REJECT"),
                          ("CREATE_TASK", 20, "rh_d2", None, None),
                          ("REQUEST_REVIEW", 20, "rh_r2", "rh_d2", "ACCEPT")])
        self.assertEqual(run["review_findings"],
                         {"sq_r1": [["fnd_r1", 20]], "sq_r2": []})

    def test_a_revision_accepted_under_the_policy_passes_both(self):
        _stated, derived = self._fixture(["REJECT", "ACCEPT"])
        item = self._checks(derived)
        self.assertEqual(item["checks"], {
            "ENGINEERING_REVIEW_CURRENT": "PASS",
            "ENGINEERING_FULFILLMENT": "PASS",
            "ENGINEERING_CLOSURE": "NOT_APPLICABLE"}, item["problems"])
        self.assertEqual(item["derived"]["fulfillment"], "FULFILLED")

    def test_a_rejected_design_recorded_under_the_policy_passes_both(self):
        _stated, derived = self._fixture(["REJECT", "REJECT", "REJECT"])
        item = self._checks(derived)
        self.assertEqual(item["checks"], {
            "ENGINEERING_REVIEW_CURRENT": "PASS",
            "ENGINEERING_FULFILLMENT": "PASS",
            "ENGINEERING_CLOSURE": "NOT_APPLICABLE"}, item["problems"])
        self.assertEqual(item["derived"]["fulfillment"],
                         "COMPLETED_WITH_REJECTED_WORK")

    def test_the_realization_proofs_record_fails_both(self):
        _stated, derived = self._fixture(["REJECT", "REJECT", "REJECT"],
                                         recorded="historical")
        item = self._checks(derived)
        self.assertEqual(item["checks"], {
            "ENGINEERING_REVIEW_CURRENT": "FAIL",
            "ENGINEERING_FULFILLMENT": "FAIL",
            "ENGINEERING_CLOSURE": "NOT_APPLICABLE"})
        self.assertTrue(any("recorded FULFILLED; the reviews give"
                            " COMPLETED_WITH_REJECTED_WORK" in p
                            for p in item["problems"]), item["problems"])

    def test_work_with_no_review_is_not_applicable(self):
        _stated, derived = self._fixture([], recorded=None)
        (run,) = derived["runs"]
        self.assertEqual(run["work"], [])
        self.assertEqual(set(self._checks(derived)["checks"].values()),
                         {"NOT_APPLICABLE"})

    def test_each_planted_semantic_fault_is_caught(self):
        caught = {}
        closed = self._closed()
        closed["waits"] = []
        for derived in (self._fixture(["REJECT", "ACCEPT"])[1],
                        self._fixture(["REJECT", "REJECT"])[1],
                        {"runs": [closed]}):
            for m in verify.run_engineering_matrix(
                    {"engineering.json": derived}):
                with self.subTest(m["fault"]):
                    self.assertIn(m["caught"], (True, None), m)
                if m["caught"]:
                    caught[m["fault"]] = True
        self.assertEqual(sorted(caught),
                         sorted(f[0] for f in verify.ENGINEERING_FAULTS))

    def test_each_planted_fact_fault_differs(self):
        stated, derived = self._fixture(["REJECT", "ACCEPT"])
        plants = [f for f in verify.FAULTS if f[2] == "engineering.json"]
        self.assertEqual(len(plants), 2)
        for title, expected, _doc, plant in plants:
            with self.subTest(title):
                doc = json.loads(json.dumps(stated))
                plant(doc)
                out = []
                verify.diff(doc, derived, "engineering.json", out)
                self.assertTrue(out, title)
                self.assertEqual(expected, "FACT_MISMATCH")

    def test_the_runtime_and_this_reading_derive_the_same_designs(self):
        from intelligence import closure
        from intelligence.planstore import PlanStore
        for judgments in (["ACCEPT"], ["REJECT"], ["REJECT", "ACCEPT"],
                          ["REJECT", "REJECT", "REJECT"]):
            with self.subTest(judgments=judgments):
                _stated, derived = self._fixture(judgments, recorded=None)
                (run,) = derived["runs"]
                _required, mine = verify.er_designs(run)
                tmp = tempfile.mkdtemp()
                self.addCleanup(lambda t=tmp: __import__("shutil").rmtree(
                    t, ignore_errors=True))
                # The runtime's derivation over the same facts, from the
                # same plan rows the fixture wrote (findings, cycles).
                store = PlanStore(os.path.join(tmp, "p.db"))
                for f_sid, found in run["review_findings"].items():
                    for fid, cycle in found:
                        store.conn.execute(
                            "INSERT INTO findings (finding_id, attempt_id,"
                            " sequence_id, role, finding_class,"
                            " affected_component, evidence_refs,"
                            " significance, confidence,"
                            " relation_to_requirement, admitted_utc,"
                            " consumed_in_cycle) VALUES (?, 'at', ?, 'r',"
                            " 'c', 'a', '[]', 's', 'c', 'w', 't', ?)",
                            (fid, f_sid, cycle))
                for w in run["work"]:
                    store.conn.execute(
                        "INSERT OR IGNORE INTO cycles (cycle_id, started_utc,"
                        " snapshot_entries, status) VALUES (?, 't', 0,"
                        " 'CLOSED')", (w["cycle_id"],))
                    store.conn.execute(
                        "INSERT INTO proposals (proposal_id, cycle_id, class,"
                        " objective_id, status, rationale, body,"
                        " snapshot_entries, created_utc) VALUES (?, ?, ?,"
                        " 'obj-er', 'ADMITTED', 'r', '{}', 0, 't')",
                        (w["proposal_id"], w["cycle_id"], w["class"]))
                state = closure.engineering_review_state(
                    store, self._work(judgments))
                store.close()
                theirs = [{"sequence_id": d["sequence_id"],
                           "current": d["current"], "state": d["state"],
                           "superseded_by": d["superseded_by"],
                           "review_sequence_id": (d["review"] or {}).get(
                               "sequence_id"),
                           "judgment": (d["review"] or {}).get("judgment")}
                          for d in state["designs"]]
                self.assertEqual(mine, theirs)

    def test_the_names_are_the_runtimes(self):
        from intelligence import closure, proposals
        from intelligence.prompts import ACCEPTING_JUDGMENTS
        self.assertEqual(verify.ER_POLICY, closure.ENGINEERING_REVIEW_POLICY)
        self.assertEqual(verify.ER_ACCEPTING, tuple(ACCEPTING_JUDGMENTS))
        self.assertEqual(verify.ER_GIVEN_UP, closure.GIVEN_UP_STATES)
        self.assertEqual(verify.ER_CLASSES, proposals.CONTRACT_CLASSES)
        self.assertEqual(extract.ENGINEERING_CLASSES,
                         proposals.CONTRACT_CLASSES)
        self.assertEqual(verify.ER_REPAIRS_SPENT, closure.REPAIRS_SPENT)
        self.assertEqual(extract.REPAIRS_SPENT_NOTE, closure.REPAIRS_SPENT)
        sample = {"fulfillment": "FULFILLED", "basis": {
            "completion_policy": verify.ER_POLICY, "engineering_review": {
                "designs": [{"sequence_id": "sq_d1", "current": True,
                             "state": "ACCEPTED", "superseded_by": None,
                             "review": {"sequence_id": "sq_r1",
                                        "judgment": "ACCEPT"}}]}}}
        self.assertEqual(verify.er_stated(sample),
                         extract.stated_engineering_outcome(sample))

    # D-TF-98: the Engineer review proof's shape. Draft 1's review examined
    # nothing and reported a finding; draft 2's proposal names it; draft 2
    # is reviewed and rejected; draft 3 names that review's finding, and its
    # reviews are NOT_EXAMINED, then REJECT.

    def _proof(self, waits=(), status="ACTIVE", completed=None):
        def design(n, cycle, named=()):
            return {"proposal_id": "prop:d%d" % n, "class": "CREATE_TASK",
                    "status": "ADMITTED", "cycle_id": cycle,
                    "sequence_id": "sq_d%d" % n, "state": "COMPLETED",
                    "record_hash": "rh_d%d" % n, "review_of": None,
                    "provenance_findings": list(named), "review": None}

        def review(n, of, cycle, verdict, judgment):
            return {"proposal_id": "prop:r%d" % n, "class": "REQUEST_REVIEW",
                    "status": "ADMITTED", "cycle_id": cycle,
                    "sequence_id": "sq_r%d" % n, "state": "COMPLETED",
                    "record_hash": "rh_r%d" % n, "review_of": "rh_d%d" % of,
                    "provenance_findings": [],
                    "review": {"verdict": verdict, "judgment": judgment,
                               "attempt_id": "at_r%d" % n}}
        return {"orchestration_id": "or_er", "objective_id": "obj-er",
                "objective_status": status, "run_status": status,
                "run_created_utc": self.T0, "run_completed_utc": completed,
                "work": [design(1, 76),
                         review(1, 1, 76, "NOT_EXAMINED", "REJECT"),
                         design(2, 82, ["fnd_r1"]),
                         review(2, 2, 82, "EXAMINED", "REJECT"),
                         design(3, 88, ["fnd_r2"]),
                         review(3, 3, 88, "NOT_EXAMINED", None),
                         review(4, 3, 94, "NOT_EXAMINED", None),
                         review(5, 3, 97, "EXAMINED", "REJECT")],
                "review_findings": {"sq_r1": [["fnd_r1", 82]],
                                    "sq_r2": [["fnd_r2", 88]],
                                    "sq_r3": [["fnd_gate", 94]],
                                    "sq_r4": [["fnd_gate2", 97]],
                                    "sq_r5": [["fnd_r5", 100]]},
                "waits": [list(w) for w in waits], "refused_for_budget": [],
                "recorded": None, "recorded_source": None}

    WAIT = ("prop:w1", 100, "2026-12-03T11:35:42Z", "WAITING")

    def _rows(self, run):
        """The run's work as the runtime reads it (query.tasks rows)."""
        return [{"class": w["class"], "proposal_id": w["proposal_id"],
                 "sequence_id": w["sequence_id"],
                 "record_hash": w["record_hash"], "state": w["state"],
                 "reviews_record": w["review_of"],
                 "review_verdict": (w["review"] or {}).get("verdict"),
                 "review_judgment": (w["review"] or {}).get("judgment"),
                 "provenance": {"findings": w["provenance_findings"]},
                 "attempts": []} for w in run["work"]]

    def _runtime(self, run):
        """What the runtime records for the run, over the same facts."""
        from unittest import mock
        from intelligence import closure
        from intelligence.planstore import PlanStore
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(
            tmp, ignore_errors=True))
        store = PlanStore(os.path.join(tmp, "p.db"))
        for sid, found in run["review_findings"].items():
            for fid, cycle in found:
                store.conn.execute(
                    "INSERT INTO findings (finding_id, attempt_id,"
                    " sequence_id, role, finding_class, affected_component,"
                    " evidence_refs, significance, confidence,"
                    " relation_to_requirement, admitted_utc,"
                    " consumed_in_cycle) VALUES (?, 'at', ?, 'r', 'c', 'a',"
                    " '[]', 's', 'c', 'w', 't', ?)", (fid, sid, cycle))
        for w in run["work"]:
            store.conn.execute(
                "INSERT OR IGNORE INTO cycles (cycle_id, started_utc,"
                " snapshot_entries, status) VALUES (?, 't', 0, 'CLOSED')",
                (w["cycle_id"],))
            store.conn.execute(
                "INSERT INTO proposals (proposal_id, cycle_id, class,"
                " objective_id, status, rationale, body, snapshot_entries,"
                " created_utc) VALUES (?, ?, ?, 'obj-er', 'ADMITTED', 'r',"
                " '{}', 0, 't')",
                (w["proposal_id"], w["cycle_id"], w["class"]))
        with mock.patch("intelligence.query.tasks",
                        return_value=self._rows(run)):
            value = closure.engineer_run_outcome(
                store, object(), {"orchestration_id": "or_er",
                                  "objective_id": "obj-er",
                                  "created_utc": self.T0})
        store.close()
        return value

    def test_a_replaced_design_is_replaced_for_both_readers(self):
        run = self._proof()
        _required, designs = verify.er_designs(run)
        self.assertEqual(
            [(d["sequence_id"], d["current"], d["state"], d["superseded_by"])
             for d in designs],
            [("sq_d1", False, "UNREVIEWED", "sq_d2"),
             ("sq_d2", False, "REJECTED", "sq_d3"),
             ("sq_d3", True, "REJECTED", None)])
        theirs = [{"sequence_id": d["sequence_id"], "current": d["current"],
                   "state": d["state"], "superseded_by": d["superseded_by"],
                   "review_sequence_id": (d["review"] or {}).get(
                       "sequence_id"),
                   "judgment": (d["review"] or {}).get("judgment")}
                  for d in self._runtime(run)["basis"]["engineering_review"][
                      "designs"]]
        self.assertEqual(designs, theirs)

    def test_the_wait_a_replaced_design_held_open_fails_at_the_wait(self):
        run = self._proof([self.WAIT])
        (item,) = verify.engineering_checks({"engineering.json": {
            "runs": [run]}})
        self.assertEqual((item["subject"], item["when"], item["checks"]),
                         ("prop:w1", "2026-12-03T11:35:42Z",
                          {"ENGINEERING_CLOSURE": "FAIL"}))
        self.assertIn("sq_d1", item["problems"][0])

    def test_a_wait_the_work_still_needed_is_not_judged(self):
        # A wait before more work, a project with work unfinished, and a
        # current design nobody examined: the closure check held them for
        # its own reasons.
        early = self._proof([("prop:w0", 90, "2026-12-03T10:40:00Z",
                              "CLOSED")])
        unfinished = self._proof([self.WAIT])
        unfinished["work"][-1]["state"] = "EXECUTING"
        unexamined = self._proof([self.WAIT])
        unexamined["work"][-1]["review"].update(verdict="NOT_EXAMINED",
                                                judgment=None)
        for run in (early, unfinished, unexamined):
            self.assertEqual(verify.engineering_checks(
                {"engineering.json": {"runs": [run]}}), [])

    def _closed(self):
        run = self._proof([self.WAIT[:3] + ("CLOSED",)], "COMPLETED",
                          "2026-12-03T13:00:00Z")
        run["recorded"] = verify.er_stated(self._runtime(run))
        return run

    def test_closing_the_project_afterwards_passes(self):
        run = self._closed()
        self.assertEqual(run["recorded"]["fulfillment"],
                         "COMPLETED_WITH_REJECTED_WORK")
        held, closed = verify.engineering_checks({"engineering.json": {
            "runs": [run]}})
        self.assertEqual(held["checks"], {"ENGINEERING_CLOSURE": "FAIL"})
        self.assertEqual((closed["subject"], closed["checks"]), (
            "or_er", {"ENGINEERING_REVIEW_CURRENT": "PASS",
                      "ENGINEERING_FULFILLMENT": "PASS",
                      "ENGINEERING_CLOSURE": "PASS"}), closed["problems"])
        items = verify.engineering_items({"engineering": [held, closed]},
                                         "ENGINEERING_CLOSURE")
        self.assertEqual([(w, s, v) for w, s, v, _p in items],
                         [("2026-12-03T11:35:42Z", "prop:w1", "FAIL"),
                          ("2026-12-03T13:00:00Z", "or_er", "PASS")])

    def test_the_held_open_fault_is_caught(self):
        run = self._closed()
        run["waits"] = []
        for m in verify.run_engineering_matrix({"engineering.json": {
                "runs": [run]}}):
            if m["expected"] == "ENGINEERING_CLOSURE":
                self.assertTrue(m["caught"], m)
                self.assertEqual(m["feeds"], "ENGINEERING_CLOSURE")

    # The package of an engineering objective states the fulfillment its
    # reviews give. The first package of the proof above derived FULFILLED
    # from its one unit, the Engineer's, beside a runtime record that said
    # COMPLETED_WITH_REJECTED_WORK.

    LEFT = {"policy": "engineering-review/v1", "rejected": ["sq_d3"],
            "unreviewed": [], "given_up": []}

    def test_the_package_reads_the_fulfillment_the_reviews_give(self):
        from unittest import mock
        run = self._closed()
        items = verify.engineering_checks({"engineering.json": {
            "runs": [run]}})
        left = producer.engineering_left({"runs": [run]}, items, "obj-er")
        self.assertEqual(left, self.LEFT)
        self.assertEqual(producer.fulfillment_status(
            True, left["given_up"], bool(left["rejected"]), [],
            left["unreviewed"], []), "COMPLETED_WITH_REJECTED_WORK")
        with mock.patch.object(validator, "engineering_derived",
                               return_value={"runs": [run]}):
            self.assertEqual(validator.engineering_left_derived(
                None, "obj-er"), left)
        # Another objective's, and a run recorded under no such policy.
        self.assertIsNone(producer.engineering_left(
            {"runs": [run]}, items, "obj-other"))
        plain = dict(run, recorded=dict(run["recorded"],
                                        completion_policy=None))
        self.assertIsNone(producer.engineering_left(
            {"runs": [plain]}, items, "obj-er"))

    def _package_closure(self, run, doc):
        """The validator's closure check of a package of ``run``'s
        objective whose fulfillment_status.json is ``doc``."""
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "intelligence.db")
            conn = sqlite3.connect(path)
            conn.executescript(
                "CREATE TABLE proposals (proposal_id TEXT PRIMARY KEY,"
                " class TEXT, objective_id TEXT, status TEXT, body TEXT,"
                " created_utc TEXT, note TEXT, sequence_id TEXT);"
                "CREATE TABLE orchestration_runs (orchestration_id TEXT"
                " PRIMARY KEY, objective_id TEXT, status TEXT,"
                " created_utc TEXT);"
                "CREATE TABLE objective_budgets (objective_id TEXT PRIMARY"
                " KEY, max_contracts INTEGER);"
                "CREATE TABLE objectives (objective_id TEXT PRIMARY KEY,"
                " status TEXT);"
                "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);")
            conn.execute("INSERT INTO orchestration_runs VALUES ('or_er',"
                         " 'obj-er', 'COMPLETED', ?)", (self.T0,))
            conn.execute("INSERT INTO objective_budgets VALUES ('obj-er', 8)")
            conn.execute("INSERT INTO objectives VALUES ('obj-er',"
                         " 'COMPLETE')")
            conn.execute("INSERT INTO meta VALUES ('outcome:or_er', ?)",
                         (json.dumps(self._runtime(run)),))
            conn.commit()
            conn.close()
            snap = verify.Snapshot(path)
            try:
                fails = validator.Fails()
                with mock.patch.object(validator, "engineering_derived",
                                       return_value={"runs": [run]}):
                    out = validator.check_closure({
                        "budget_and_closure.json": {
                            "objective_id": "obj-er",
                            "usage": {"contracts": 0, "repairs": 0},
                            "limits": {"max_contracts": 8}},
                        "fulfillment_status.json": doc}, _Source(snap), fails)
            finally:
                snap.conn.close()
        return out, fails

    def test_the_validator_reads_the_fulfillment_the_reviews_give(self):
        run = self._closed()
        good = {"objective_id": "obj-er",
                "fulfillment": "COMPLETED_WITH_REJECTED_WORK",
                "basis": {"refused_for_budget": [], "budget_exhaustion": [],
                          "engineering_review": json.loads(
                              json.dumps(self.LEFT))},
                "agrees_with_the_runtime": True}
        out, fails = self._package_closure(run, good)
        self.assertEqual(fails.items, [])
        self.assertEqual(out["fulfillment"], "COMPLETED_WITH_REJECTED_WORK")
        _out, fails = self._package_closure(run, dict(
            good, fulfillment="FULFILLED", agrees_with_the_runtime=False))
        self.assertIn("DERIVATION_MISMATCH", fails.codes())
        ((_title, expected, doc, plant),) = [
            f for f in validator.FAULTS
            if f[0] == "an engineering objective's rejected design dropped"]
        self.assertEqual(doc, "fulfillment_status.json")
        plant(good)
        _out, fails = self._package_closure(run, good)
        self.assertIn(expected, fails.codes())


class RelationObservationTests(unittest.TestCase):
    """D-TF-90 (work order 4, section 8): a post-era observation, made
    deterministically by the runtime itself. Production's only relation
    (or_fc94c55f…, DISCOVERED_BY) was created at 19:03:55Z on 2026-12-02,
    before D-TF-90's era (f0c3c6e, 19:18:08Z), by a run on bb37901; no run
    on code that holds f0c3c6e has created one, so the reading after the era
    is OPEN. Here the Coordinator routes a parent, the Delegator's finding
    becomes a REQUIRED_BY candidate admitted deterministically after the
    era, the parent completes awaiting its child, and the child completes
    fulfilled. Both tools read it alike, OBJECTIVE_RELATION passes, and
    D-TF-90's own production reading over it is after PASS."""

    ERA = "2026-12-02T19:18:08Z"

    def test_a_required_relation_made_after_the_era_reads_after_pass(self):
        import datetime
        from autobot.models import instant
        from intelligence import candidates, closure, ownership
        from intelligence.coordinator import (
            CoordinatorService, DeclaredRealizationCoordinatorPolicy)
        from intelligence.findings import admit_finding
        from intelligence.planstore import PlanStore

        class Clock:
            def __init__(self):
                self.at = datetime.datetime(2026, 12, 3, 7, 0, 0)

            def now(self):
                self.at += datetime.timedelta(seconds=1)
                return self.at

        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(
            tmp, ignore_errors=True))
        sqlite3.connect(os.path.join(tmp, "autobot.db")).close()
        plan = PlanStore(os.path.join(tmp, "intelligence.db"))
        clock = Clock()

        def now():
            return instant(clock.now())

        def route(oid):
            return CoordinatorService(
                plan, DeclaredRealizationCoordinatorPolicy(),
                clock).admit_objective(oid, now())["run"]

        def complete(run, outcome):
            at = now()
            with plan.transaction() as cur:
                plan.complete_orchestration_run(cur, run["orchestration_id"],
                                                at)
                cur.execute("INSERT INTO meta (key, value) VALUES (?, ?)",
                            (closure.OUTCOME_KEY + run["orchestration_id"],
                             json.dumps(outcome, sort_keys=True)))
            plan.complete_objective(run["objective_id"], at)

        plan.add_objective("obj-parent", "Map the authority plane.",
                           "operator", now(),
                           realization="ORCHESTRATOR_ELEVATED")
        parent = route("obj-parent")
        with plan.transaction() as cur:
            plan.create_orchestration_node(
                cur, "nd_map", parent["orchestration_id"], "map", now(),
                realization_kind="TASK_CONTRACT", capability="research")
            cur.execute("INSERT INTO orchestration_authority_bindings"
                        " (binding_id, node_id, sequence_id, status,"
                        " bound_utc) VALUES ('ab_map', 'nd_map', 'sq_map',"
                        " 'COMPLETED', ?)", (now(),))
        finding = admit_finding(plan, {
            "attempt_id": "at_map", "sequence_id": "sq_map",
            "role": "investigator", "finding_class": "implementation_defect",
            "affected_component": "src/intelligence/proposals_util.py",
            "significance": "high", "confidence": "high",
            "relation_to_requirement": "outside",
            "statement": "the identity digest collides"}, now())
        ownership.assign_owners(plan, now())
        candidates.propose(plan, {
            "parent_objective_id": "obj-parent", "finding_ids": [finding],
            "evidence_refs": [], "proposed_text": "Fix the identity digest.",
            "proposed_realization": "DIRECT", "design_constraints": [],
            "target": {"component": "src/intelligence/proposals_util.py",
                       "requirements": ["D-TF-12"]},
            "scope_delta": "the digest is outside the parent's scope",
            "relation": candidates.REQUIRED_BY},
            "ORCHESTRATOR", "ORCHESTRATOR@" + parent["orchestration_id"],
            now())
        (admitted,) = candidates.admit_candidates(plan, now())
        self.assertEqual(admitted["status"], candidates.MINTED)
        child_id = admitted["objective_id"]
        # The parent's own work is done; it awaits the child it requires.
        awaiting = closure.fulfillment_of(plan, dict(parent), [], [], [], [])
        self.assertEqual(awaiting["fulfillment"],
                         closure.AWAITING_REQUIRED_OBJECTIVES)
        complete(parent, awaiting)
        child = route(child_id)
        complete(child, closure.fulfillment_of(plan, dict(child), [], [], [],
                                               []))
        self.assertEqual(candidates.objective_fulfillment(
            plan, "obj-parent")["fulfillment"], closure.FULFILLED)
        plan.close()

        paths = {n: os.path.join(tmp, n) for n in extract.DATABASES}
        conns = {n: extract.open_snapshot(p) for n, p in paths.items()}
        for c in conns.values():
            self.addCleanup(c.close)
        stated = extract.Ledger(conns, extract.Rows(conns), extract.Store(
            os.path.join(tmp, "store")), tmp, None, {}).realization()
        snaps = {n: verify.Snapshot(p) for n, p in paths.items()}
        for s in snaps.values():
            self.addCleanup(s.conn.close)
        derived = verify.Derivation(snaps, verify.Store(
            os.path.join(tmp, "store")), tmp, None, {}).realization()
        out = []
        verify.diff(stated, derived, "realization.json", out)
        self.assertEqual(out, [])
        (relation,) = derived["relations"]
        self.assertEqual(relation["kind"], "REQUIRED_BY")
        self.assertGreater(relation["created_utc"], self.ERA)
        items = verify.realization_checks({"realization.json": derived})
        (reading,) = [i for i in items
                      if "OBJECTIVE_RELATION" in i["checks"]]
        self.assertEqual(reading["checks"]["OBJECTIVE_RELATION"], "PASS",
                         reading["problems"])
        doc = {"id": "D-TF-90", "production": [
            {"check": "OBJECTIVE_RELATION", "era_basis": "relation_created"}]}
        (entry,) = verify.production(
            doc, {"start_utc": self.ERA},
            {"realization.json": derived,
             "sequences.json": {"sequences": []},
             "sessions.json": {"sessions": []},
             "staging.json": {"stagings": []}},
            {"sessions": [], "realization": items}, None)
        self.assertEqual((entry["before"], entry["after"],
                          entry["items_after"]), ("OPEN", "PASS", 1))


class StrictReadTests(unittest.TestCase):
    """A read that cannot be made is not a read of nothing (work order 5,
    section 29): only a table that is not there reads as empty. The
    packager's query of the assignments named a column they do not have, and
    assignments.json was empty in every package, unseen."""

    def setUp(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(
            tmp, ignore_errors=True))
        path = os.path.join(tmp, "x.db")
        conn = sqlite3.connect(path)
        conn.execute("CREATE TABLE t (a TEXT)")
        conn.execute("INSERT INTO t VALUES ('1')")
        conn.commit()
        conn.close()
        self.conn, self.snap = extract.open_snapshot(path), verify.Snapshot(
            path)
        self.addCleanup(self.conn.close)
        self.addCleanup(self.snap.conn.close)

    def _reads(self, sql):
        return (lambda: extract.fetch(self.conn, sql),
                lambda: self.snap.rows(sql))

    def test_a_table_that_is_not_there_reads_as_nothing(self):
        for read in self._reads("SELECT * FROM absent ORDER BY b"):
            self.assertEqual(read(), [])
        for read in self._reads("SELECT * FROM t ORDER BY a"):
            self.assertEqual(read(), [{"a": "1"}])

    def test_a_column_that_is_not_there_stops_the_tool(self):
        for sql in ("SELECT * FROM t ORDER BY b", "SELECT b FROM t",
                    "SELECT * FROM t WHERE"):
            for read in self._reads(sql):
                with self.assertRaises(sqlite3.OperationalError):
                    read()


class PackageAssignmentTests(unittest.TestCase):
    """assignments.json: every assignment of the objective's sequences and no
    other, each as the generation's copy has it (work order 5, section 29)."""

    T = "2026-12-04T00:00:00.000Z"

    def setUp(self):
        from intelligence.planstore import PlanStore
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(
            tmp, ignore_errors=True))
        sqlite3.connect(os.path.join(tmp, "autobot.db")).close()
        plan = PlanStore(os.path.join(tmp, "intelligence.db"))
        plan.conn.execute("PRAGMA foreign_keys = OFF")
        for n, (oid, sid) in enumerate((("obj-a", "sq_1"), ("obj-a", "sq_2"),
                                        ("obj-b", "sq_3"))):
            if n != 1:
                plan.add_objective(oid, "Do %s." % oid, "operator", self.T)
            plan.conn.execute(
                "INSERT INTO proposals (proposal_id, cycle_id, class,"
                " objective_id, status, rationale, body, snapshot_entries,"
                " created_utc, sequence_id) VALUES (?, 0, 'CREATE_TASK', ?,"
                " 'ADMITTED', 'r', '{}', 0, ?, ?)",
                ("prop:%d" % n, oid, self.T, sid))
        for n, (sid, ordinal) in enumerate((("sq_2", 1), ("sq_1", 2),
                                            ("sq_1", 1), ("sq_3", 1))):
            plan.conn.execute(
                "INSERT INTO project_assignments (assignment_id,"
                " specialist_id, sequence_id, attempt_ordinal, attempt_id,"
                " capability, role, provider, selection_path, decided_by,"
                " selected_reason, standing_at_assignment, execution, status,"
                " outcome, selected_utc) VALUES (?, 'sp_1', ?, ?, ?,"
                " 'research', 'investigator', 'codex', 'RETAINED_SEAT',"
                " 'TASKFORCE', '{}', 'ESTABLISHED', '{}', 'SETTLED',"
                " 'VERIFIED_ACCEPTED', ?)",
                ("asg_%d" % n, sid, ordinal, "at_%d" % n, self.T))
        plan.close()
        paths = {n: os.path.join(tmp, n) for n in extract.DATABASES}
        self.g = object.__new__(producer.Generation)
        self.g.conns = {n: extract.open_snapshot(p) for n, p in paths.items()}
        self.g.rows = extract.Rows(self.g.conns)
        self.src = object.__new__(validator.Sources)
        self.src.snaps = {n: validator.V.Snapshot(p)
                          for n, p in paths.items()}
        self.src.intel = self.src.snaps["intelligence.db"]
        self.src.auth = self.src.snaps["autobot.db"]
        self.src.store = validator.V.Store(os.path.join(tmp, "store"))
        for c in list(self.g.conns.values()) + [
                s.conn for s in self.src.snaps.values()]:
            self.addCleanup(c.close)

    def _doc(self, sequences=("sq_1", "sq_2")):
        return {"objective_id": "obj-a",
                "assignments": producer.assignments_of(self.g, sequences)}

    def _problems(self, doc, check=None):
        fails = validator.Fails()
        (check or validator.check_assignments)(
            {"assignments.json": json.loads(json.dumps(doc))}, self.src,
            fails)
        return [i["where"] for i in fails.items]

    def test_every_assignment_of_the_objective_is_stated(self):
        doc = self._doc()
        self.assertEqual([(a["assignment_id"], a["sequence_id"],
                           a["attempt_ordinal"]) for a in doc["assignments"]],
                         [("asg_2", "sq_1", 1), ("asg_1", "sq_1", 2),
                          ("asg_0", "sq_2", 1)])
        self.assertEqual(self._problems(doc), [])
        self.assertEqual(self._problems(doc, validator.check_locators), [])

    def test_an_empty_list_over_real_assignments_is_caught(self):
        self.assertEqual(self._problems({"objective_id": "obj-a",
                                         "assignments": []}),
                         ["assignments"])

    def test_another_objectives_assignment_is_caught(self):
        self.assertEqual(self._problems(self._doc(("sq_1", "sq_2", "sq_3"))),
                         ["assignments"])

    def test_an_assignment_stated_otherwise_is_caught(self):
        doc = self._doc()
        doc["assignments"][1]["specialist_id"] = "sp_2"
        self.assertEqual(self._problems(doc),
                         ["assignments[asg_1]/specialist_id"])

    def test_an_assignment_stated_twice_is_caught(self):
        doc = self._doc()
        doc["assignments"].append(doc["assignments"][0])
        self.assertEqual(self._problems(doc), ["assignments"])

    def test_the_planted_faults_are_caught(self):
        plants = [f for f in validator.FAULTS if f[2] == "assignments.json"]
        self.assertEqual(len(plants), 2)
        for title, code, _doc, plant in plants:
            with self.subTest(title):
                doc = json.loads(json.dumps(self._doc()))
                plant(doc)
                fails = validator.Fails()
                validator.check_assignments({"assignments.json": doc},
                                            self.src, fails)
                self.assertIn(code, fails.codes())


class _ObservationCase(unittest.TestCase):
    """A post-era observation, made deterministically by the runtime itself
    (work order 5, section 25), of a rule that production has had no occasion
    to apply since its era: both tools read the record alike, its check
    passes, and the row's own production reading over it is after PASS."""

    ERA = "2026-12-03T20:17:58.968Z"

    def setUp(self):
        import datetime
        from autobot.models import instant
        from intelligence.planstore import PlanStore

        class Clock:
            at = datetime.datetime(2026, 12, 4, 1, 0, 0)

            def now(self):
                self.at += datetime.timedelta(seconds=1)
                return self.at

        self.tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(
            self.tmp, ignore_errors=True))
        self.auth = sqlite3.connect(os.path.join(self.tmp, "autobot.db"))
        self.auth.row_factory = sqlite3.Row
        self.addCleanup(self.auth.close)
        self.plan = PlanStore(os.path.join(self.tmp, "intelligence.db"))
        self.addCleanup(self.plan.close)
        self.clock = Clock()
        self.now = lambda: instant(self.clock.now())

    def _tools(self):
        """(the extractor's ledger, the verifier's derivation) over what the
        runtime wrote; its own handles are closed first, so it is all on
        disk."""
        self.auth.commit()
        self.auth.close()
        self.plan.close()
        paths = {n: os.path.join(self.tmp, n) for n in extract.DATABASES}
        conns = {n: extract.open_snapshot(p) for n, p in paths.items()}
        snaps = {n: verify.Snapshot(p) for n, p in paths.items()}
        for c in list(conns.values()) + [s.conn for s in snaps.values()]:
            self.addCleanup(c.close)
        store = os.path.join(self.tmp, "store")
        return (extract.Ledger(conns, extract.Rows(conns), extract.Store(
                    store), self.tmp, None, {}),
                verify.Derivation(snaps, verify.Store(store), self.tmp, None,
                                  {}))

    def _after_the_era(self, requirement, check, basis, truth, checks):
        """The row's own production reading: nothing before its era, and the
        one record after it PASS."""
        truth = dict({"sequences.json": {"sequences": []},
                      "sessions.json": {"sessions": []},
                      "staging.json": {"stagings": []}}, **truth)
        (entry,) = verify.production(
            {"id": requirement, "production": [
                {"check": check, "era_basis": basis}]},
            {"start_utc": self.ERA}, truth, dict(checks, sessions=[]), None)
        self.assertEqual((entry["before"], entry["after"],
                          entry["items_after"]), ("OPEN", "PASS", 1))


class ConstraintObservationTests(_ObservationCase):
    """D-TF-108: the runtime is given one candidate with design constraints
    on each route. It refuses the one whose planner reads none, and records
    nothing of it; it admits the one declared ENGINEER_ELEVATED with them."""

    def test_design_constraints_reach_only_the_engineer(self):
        from intelligence import candidates, ownership
        from intelligence.coordinator import (
            CoordinatorService, DeclaredRealizationCoordinatorPolicy)
        from intelligence.findings import admit_finding
        plan, now = self.plan, self.now
        plan.add_objective("obj-parent", "Map the authority plane.",
                           "operator", now(),
                           realization="ORCHESTRATOR_ELEVATED")
        run = CoordinatorService(
            plan, DeclaredRealizationCoordinatorPolicy(),
            self.clock).admit_objective("obj-parent", now())["run"]
        with plan.transaction() as cur:
            plan.create_orchestration_node(
                cur, "nd_map", run["orchestration_id"], "map", now(),
                realization_kind="TASK_CONTRACT", capability="research")
            cur.execute("INSERT INTO orchestration_authority_bindings"
                        " (binding_id, node_id, sequence_id, status,"
                        " bound_utc) VALUES ('ab_map', 'nd_map', 'sq_map',"
                        " 'COMPLETED', ?)", (now(),))
        finding = admit_finding(plan, {
            "attempt_id": "at_map", "sequence_id": "sq_map",
            "role": "investigator", "finding_class": "implementation_defect",
            "affected_component": "src/intelligence/proposals_util.py",
            "significance": "high", "confidence": "high",
            "relation_to_requirement": "outside",
            "statement": "the identity digest collides"}, now())
        ownership.assign_owners(plan, now())
        rule = "Existing ids keep their values."

        def propose(realization):
            return candidates.propose(plan, {
                "parent_objective_id": "obj-parent",
                "finding_ids": [finding], "evidence_refs": [],
                "proposed_text": "Make the identity collision-free.",
                "proposed_realization": realization,
                "design_constraints": [rule],
                "target": {"component": "src/intelligence/proposals_util.py",
                           "requirements": ["D-TF-12"]},
                "scope_delta": "the digest is outside the parent's scope",
                "relation": candidates.DISCOVERED_BY}, "ORCHESTRATOR",
                "ORCHESTRATOR@" + run["orchestration_id"], now())

        for other in ("ORCHESTRATOR_ELEVATED", "DIRECT"):
            with self.assertRaises(candidates.CandidateError) as refused:
                propose(other)
            self.assertIn("is declared ENGINEER_ELEVATED",
                          str(refused.exception))
        propose("ENGINEER_ELEVATED")
        (admitted,) = candidates.admit_candidates(plan, now())
        self.assertEqual(admitted["status"], candidates.MINTED)
        ledger, derivation = self._tools()
        stated, derived = ledger.realization(), derivation.realization()
        out = []
        verify.diff(stated, derived, "realization.json", out)
        self.assertEqual(out, [])
        (candidate,) = derived["candidates"]
        self.assertEqual((candidate["proposed_realization"],
                          candidate["design_constraints"]),
                         ("ENGINEER_ELEVATED", [rule]))
        (made,) = [o for o in derived["objectives"]
                   if o["objective_id"] == admitted["objective_id"]]
        self.assertEqual((made["realization"], made["constraints"]),
                         ("ENGINEER_ELEVATED", [rule]))
        items = verify.realization_checks({"realization.json": derived})
        (reading,) = [i for i in items
                      if "CANDIDATE_CONSTRAINTS" in i["checks"]]
        self.assertEqual(reading["checks"]["CANDIDATE_CONSTRAINTS"], "PASS",
                         reading["problems"])
        self._after_the_era("D-TF-108", "CANDIDATE_CONSTRAINTS",
                            "candidate_created",
                            {"realization.json": derived},
                            {"realization": items})


class RecurrenceObservationTests(_ObservationCase):
    """D-TF-95: a problem is reported, its objective completes, and it is
    reported again. The admission makes the problem's next objective with a
    record that it came back; both tools read that alike, and a package
    states the record and loses it nowhere."""

    ERA = "2026-12-03T21:57:49.845Z"

    def setUp(self):
        _ObservationCase.setUp(self)
        from intelligence import candidates, ownership
        from intelligence.coordinator import (
            CoordinatorService, DeclaredRealizationCoordinatorPolicy)
        from intelligence.findings import admit_finding
        plan, now = self.plan, self.now
        plan.add_objective("obj-parent", "Map the authority plane.",
                           "operator", now(),
                           realization="ORCHESTRATOR_ELEVATED")
        run = CoordinatorService(
            plan, DeclaredRealizationCoordinatorPolicy(),
            self.clock).admit_objective("obj-parent", now())["run"]
        with plan.transaction() as cur:
            plan.create_orchestration_node(
                cur, "nd_map", run["orchestration_id"], "map", now(),
                realization_kind="TASK_CONTRACT", capability="research")
            cur.execute("INSERT INTO orchestration_authority_bindings"
                        " (binding_id, node_id, sequence_id, status,"
                        " bound_utc) VALUES ('ab_map', 'nd_map', 'sq_map',"
                        " 'COMPLETED', ?)", (now(),))

        def report(statement):
            finding = admit_finding(plan, {
                "attempt_id": "at_map", "sequence_id": "sq_map",
                "role": "investigator",
                "finding_class": "implementation_defect",
                "affected_component": "src/intelligence/cli.py",
                "significance": "high", "confidence": "high",
                "relation_to_requirement": "outside",
                "statement": statement}, now())
            ownership.assign_owners(plan, now())
            candidates.propose(plan, {
                "parent_objective_id": "obj-parent",
                "finding_ids": [finding], "evidence_refs": [],
                "proposed_text": "Narrow the flag.",
                "proposed_realization": "DIRECT", "design_constraints": [],
                "target": {"component": "src/intelligence/cli.py",
                           "requirements": []},
                "scope_delta": "the flag is outside the parent's scope",
                "relation": candidates.DISCOVERED_BY}, "ORCHESTRATOR",
                "ORCHESTRATOR@" + run["orchestration_id"], now())
            (admitted,) = candidates.admit_candidates(plan, now())
            return finding, admitted

        _finding, self.first = report("the flag grants too much")
        plan.complete_objective(self.first["objective_id"], now())
        self.again, self.second = report("the flag still grants too much")
        ledger, derivation = self._tools()
        self.stated = ledger.realization()
        self.derived = derivation.realization()
        self.items = verify.realization_checks(
            {"realization.json": self.derived})

    def test_the_return_is_made_visible_and_read_alike(self):
        self.assertEqual((self.second["status"], self.second["objective_id"]),
                         ("MINTED", self.first["objective_id"] + "-r2"))
        out = []
        verify.diff(self.stated, self.derived, "realization.json", out)
        self.assertEqual(out, [])
        (record,) = self.derived["recurrences"]
        self.assertEqual((record["prior_objective_id"], record["finding_id"],
                          record["objective_id"], record["candidate_id"]),
                         (self.first["objective_id"], self.again,
                          self.second["objective_id"],
                          self.second["candidate_id"]))
        (reading,) = [i for i in self.items
                      if "OBJECTIVE_RECURRENCE" in i["checks"]]
        self.assertEqual(reading["checks"]["OBJECTIVE_RECURRENCE"], "PASS",
                         reading["problems"])
        self._after_the_era("D-TF-95", "OBJECTIVE_RECURRENCE",
                            "candidate_decided",
                            {"realization.json": self.derived},
                            {"realization": self.items})

    def test_a_hidden_return_is_caught(self):
        (hidden,) = [m for m in verify.run_realization_matrix(
            {"realization.json": self.derived}) if m["fault"] ==
            "a recurrence hidden behind a COMPLETE objective"]
        self.assertIs(hidden["caught"], True, hidden)

    def test_a_return_recorded_wrongly_or_not_at_all_fails(self):
        def failing(doc):
            return [i["problems"] for i in verify.realization_checks(
                {"realization.json": doc})
                if i["checks"].get("OBJECTIVE_RECURRENCE") == "FAIL"]
        doc = json.loads(json.dumps(self.derived))
        doc["recurrences"] = []
        self.assertEqual(len(failing(doc)), 1)
        self.assertIn("0 recurrence record(s)", failing(doc)[0][0])
        doc = json.loads(json.dumps(self.derived))
        doc["recurrences"][0]["finding_id"] = "fnd:other"
        self.assertEqual(len(failing(doc)), 1)

    def test_the_package_states_the_return_and_loses_it_nowhere(self):
        oid = self.second["objective_id"]
        family = producer.objective_family(self.derived, oid)
        doc = producer.candidate_records(self.derived, family)
        self.assertEqual([r["candidate_id"] for r in doc["recurrences"]],
                         [self.second["candidate_id"]])
        src = _RealizationSource(self.tmp, self.items)
        self.addCleanup(src.close)

        def differing(stated):
            fails = validator.Fails()
            validator.check_realization_records({
                "coordinator_decisions.json": {"objective_id": oid,
                                               "family": family},
                "objective_candidates.json": stated}, src, fails)
            return [i["where"] for i in fails.items
                    if i["where"].startswith("objective_candidates")]

        self.assertEqual(differing(doc), [])
        (plant,) = [f for f in validator.FAULTS
                    if f[0] == "a recurrence's record dropped"]
        dropped = json.loads(json.dumps(doc))
        plant[3](dropped)
        self.assertEqual(differing(dropped),
                         ["objective_candidates.json/recurrences"])


class SeatObservationTests(_ObservationCase):
    """D-TF-106: the Taskforce is asked to give a seat on a design its review
    rejected, and on one its review accepted. It refuses the first and
    records no decision of it; it gives the second."""

    def _work(self, n, judgment):
        """Design n of specialist sp_1, demonstrated, and its review."""
        plan = self.plan.conn

        def assignment(aid, sid, role, execution):
            plan.execute(
                "INSERT INTO project_assignments (assignment_id,"
                " specialist_id, sequence_id, attempt_ordinal, attempt_id,"
                " capability, role, provider, selection_path, decided_by,"
                " selected_reason, standing_at_assignment, execution, status,"
                " selected_utc) VALUES (?, 'sp_1', ?, 1, ?, 'architecture',"
                " ?, 'codex', 'OUTSIDE_SPECIALIST', 'PROJECT_MANAGER', '{}',"
                " 'OUTSIDE', ?, 'SETTLED', ?)",
                (aid, sid, "at" + sid[2:], role,
                 json.dumps(execution) if execution else None, self.now()))

        assignment("asg_d%d" % n, "sq_d%d" % n, "builder", None)
        plan.execute(
            "INSERT INTO capability_demonstrations (demonstration_id,"
            " specialist_id, assignment_id, standing, capability, role,"
            " environment, system_domains, sequence_id, attempt_id,"
            " task_contract_id, record_hash, contract_digest,"
            " verification_refs, evidence_refs, criteria, outcome,"
            " observed_findings, recorded_utc) VALUES (?, 'sp_1', ?,"
            " 'OUTSIDE', 'architecture', 'builder', 'e', '[]', ?, ?, 'tc', ?,"
            " 'cd', '[]', '{}', '{}', 'QUALIFYING', '[]', ?)",
            ("dem_%d" % n, "asg_d%d" % n, "sq_d%d" % n, "at_d%d" % n,
             "sha256:d%d" % n, self.now()))
        assignment("asg_r%d" % n, "sq_r%d" % n, "reviewer", {
            "review": {"verdict": "EXAMINED", "judgment": judgment}})
        plan.execute(
            "INSERT INTO proposals (proposal_id, cycle_id, class,"
            " objective_id, status, rationale, body, snapshot_entries,"
            " created_utc, sequence_id) VALUES (?, 0, 'REQUEST_REVIEW',"
            " 'obj', 'ADMITTED', 'r', ?, 0, ?, ?)",
            ("prop:r%d" % n, json.dumps({"review_of": {
                "record_hash": "sha256:d%d" % n}}), self.now(),
             "sq_r%d" % n))
        for sid, record in (("sq_d%d" % n, "sha256:d%d" % n),
                            ("sq_r%d" % n, "sha256:r%d" % n)):
            self.auth.execute("INSERT INTO sequences VALUES (?, 'COMPLETED',"
                              " ?)", (sid, record))
        self.auth.execute(
            "INSERT INTO transition_journal VALUES (?, ?, ?, ?, ?)",
            (n, "h%d" % n, "h%d" % (n - 1) if n > 1 else None, json.dumps({
                "machine": "sequence", "subject_id": "sq_r%d" % n,
                "rule": sorted(extract.ACCEPTANCE_RULES)[0],
                "from_state": "VERIFIED", "to_state": "ACCEPTED"}),
             self.now()))

    def test_a_seat_is_given_only_on_work_its_review_accepted(self):
        from unittest import mock
        from intelligence import facts, workforce
        self.auth.execute("CREATE TABLE transition_journal (seq INTEGER"
                          " PRIMARY KEY, entry_hash TEXT, previous_hash TEXT,"
                          " payload TEXT, appended_utc TEXT)")
        self.auth.execute("CREATE TABLE sequences (sequence_id TEXT, state"
                          " TEXT, record_hash TEXT)")
        plan = self.plan.conn
        plan.execute("PRAGMA foreign_keys = OFF")
        plan.execute("INSERT INTO specialists VALUES ('sp_1', 'opus-counsel',"
                     " 'claude', NULL, '{}', '[]', 'catalog', 'ACTIVE', ?,"
                     " ?)", (self.now(), self.now()))
        self._work(1, "REJECT")
        self._work(2, "ACCEPT_WITH_NOTES")
        self.auth.commit()
        roster = workforce.TaskforceRoster(self.plan, None)
        roster.hold_reader = lambda demo: facts.demonstration_hold(
            self.plan, self.auth, None, demo)

        def retain(demonstration):
            return roster.retain("sp_1", "architecture", "builder",
                                 [demonstration], "verified design work",
                                 self.now())

        # No session's command log is part of this fixture (DEC-41's hold
        # reads it); the judgment of the work's review is.
        with mock.patch("intelligence.facts.commands_of", return_value=None):
            refused, given = retain("dem_1"), retain("dem_2")
        self.assertEqual(refused["status"], "REJECTED")
        self.assertIn("does not count toward a seat: its review sq_r1"
                      " rejected it", refused["note"])
        self.assertEqual((given["status"], given["seat"]["status"]),
                         ("APPLIED", "RETAINED"))
        ledger, derivation = self._tools()
        ledger.journal()
        derivation.journal()
        stated, derived = ledger.seats(), derivation.seats()
        out = []
        verify.diff(stated, derived, "seats.json", out)
        self.assertEqual(out, [])
        self.assertEqual([(c["kind"], c["demonstration_ids"])
                          for c in derived["decisions"]],
                         [("RETAIN", ["dem_2"])])
        (reading,) = checks = verify.seat_checks({"seats.json": derived})
        self.assertEqual(reading["checks"]["SEAT_EVIDENCE"], "PASS",
                         reading["problems"])
        self._after_the_era("D-TF-106", "SEAT_EVIDENCE", "event_recorded",
                            {"seats.json": derived}, {"seats": checks})


class RelationReadingTests(unittest.TestCase):
    """OBJECTIVE_RELATION over a chain of REQUIRED_BY objectives (the phase
    20 review's correction): a completion that awaited what it required did
    its own work in full, so once that is fulfilled it counts as fulfilled
    for the objective that requires it in turn."""

    T0, T1, T2, T3 = ("2026-12-02T10:00:00Z", "2026-12-02T11:00:00Z",
                      "2026-12-02T12:00:00Z", "2026-12-02T13:00:00Z")

    def _doc(self, parent_basis_child, parent_fulfillment):
        rel = []
        for parent, child in (("obj-p", "obj-c"), ("obj-c", "obj-g")):
            rel.append({"relation_id": verify.rz_relation_id(
                parent, child, "REQUIRED_BY"),
                "parent_objective_id": parent, "child_objective_id": child,
                "kind": "REQUIRED_BY", "candidate_id": "oc_" + child,
                "created_utc": self.T0, "source": None})
        return {"objectives": [{"objective_id": o, "realization": "DIRECT",
                                "constraints": [], "text_sha256": None,
                                "authored_by": "operator",
                                "status": "COMPLETE", "source": None}
                               for o in ("obj-p", "obj-c", "obj-g")],
                "candidates": [
                    _candidate_fact("oc_obj-c", "obj-p", "obj-c",
                                    "REQUIRED_BY", self.T0),
                    _candidate_fact("oc_obj-g", "obj-c", "obj-g",
                                    "REQUIRED_BY", self.T0)],
                "relations": rel,
                "outcomes": [
                    {"orchestration_id": "run_c", "objective_id": "obj-c",
                     "fulfillment": "AWAITING_REQUIRED_OBJECTIVES",
                     "required_objectives": [{"objective_id": "obj-g",
                                              "fulfillment": None}],
                     "completed_utc": self.T1},
                    {"orchestration_id": "run_g", "objective_id": "obj-g",
                     "fulfillment": "FULFILLED", "required_objectives": [],
                     "completed_utc": self.T2},
                    {"orchestration_id": "run_p", "objective_id": "obj-p",
                     "fulfillment": parent_fulfillment,
                     "required_objectives": [{"objective_id": "obj-c",
                                              "fulfillment":
                                                  parent_basis_child}],
                     "completed_utc": self.T3}]}

    def _relation_problems(self, doc):
        return [p for i in verify.realization_checks(
            {"realization.json": doc})
            if "OBJECTIVE_RELATION" in i["checks"] for p in i["problems"]]

    def test_a_child_that_awaited_its_own_child_counts_once_that_is_done(
            self):
        self.assertEqual(self._relation_problems(
            self._doc("FULFILLED", "FULFILLED")), [])

    def test_a_basis_that_says_otherwise_fails(self):
        problems = self._relation_problems(self._doc(None, "FULFILLED"))
        self.assertTrue(any("run_p's basis records obj-c None" in p
                            for p in problems), problems)


class RealizationRuleTests(unittest.TestCase):
    """The verifier restates the runtime's realization rules; here the two
    are held equal on the cases that decide them."""

    def test_the_names_are_the_runtimes(self):
        from intelligence import (candidates, design, ownership, proposals,
                                  realization)
        self.assertEqual(verify.RZ_MODES, realization.MODES)
        self.assertEqual(verify.RZ_POLICY, realization.POLICY_ID)
        self.assertEqual(verify.RZ_INPUT_SHAPE, realization.INPUT_SHAPE)
        self.assertEqual(verify.RZ_DESIGN_SHAPE, design.DESIGN_REQUEST_SHAPE)
        self.assertEqual(verify.RZ_RELATIONS, candidates.RELATIONS)
        self.assertEqual(verify.RZ_PROPOSERS, candidates.PROPOSERS)
        self.assertEqual(verify.RZ_MAX_DEPTH, candidates.MAX_DEPTH)
        self.assertEqual(verify.RZ_PROBLEM_ROLE,
                         problems.PROBLEM_FINDING_ROLE)
        self.assertEqual(verify.RZ_AWAITING,
                         closure.AWAITING_REQUIRED_OBJECTIVES)
        self.assertEqual(verify.RZ_FULFILLED, closure.FULFILLED)
        self.assertEqual(verify.RZ_CONTRACT_CLASSES,
                         tuple(proposals.CONTRACT_CLASSES))
        self.assertEqual((ownership.ENGINEER, ownership.ORCHESTRATOR),
                         verify.RZ_PROPOSERS)
        self.assertEqual(extract.EXECUTION_IDENTITY_KEYS,
                         verify.EXECUTION_IDENTITY_KEYS)
        for key in proposals.ROUTING_FIELDS + proposals.SPECIALIST_FIELDS:
            self.assertIn(key, verify.EXECUTION_IDENTITY_KEYS)

    def test_the_route_rule_is_the_coordinators(self):
        from intelligence import realization
        for mode in (None, "DIRECT", "ENGINEER_ELEVATED",
                     "ORCHESTRATOR_ELEVATED", "SOMETHING"):
            for constraints in ([], ["a"]):
                frozen = {"realization": mode, "constraints": constraints,
                          "constraints_sha256":
                              realization.constraint_set_sha256(constraints)}
                runtime_mode, found = realization.validate(frozen)
                mine, expected = verify.rz_route(frozen)
                self.assertEqual(mine, runtime_mode)
                self.assertEqual(sorted(expected), sorted(
                    (f["kind"], f["consequence"]) for f in found))

    def test_identities_are_computed_alike(self):
        from intelligence import candidates, realization
        for constraints in ([], ["a"], ["b", "a"], ["é ü"]):
            self.assertEqual(verify.rz_constraint_sha(constraints),
                             realization.constraint_set_sha256(constraints))
        self.assertEqual(verify.rz_constraints(["x", 3]),
                         realization.constraints_of(
                             {"constraints": json.dumps(["x", 3])}))
        for target, text in (({"component": "Src\\A.py/", "requirements":
                               ["R2", " R1", "R2"]}, "Fix it"),
                             ({}, "  Fix   the THING "),
                             (None, "x")):
            candidate = {"target": target, "proposed_text": text,
                         "proposed_realization": "DIRECT",
                         "design_constraints": ["c"]}
            self.assertEqual(verify.rz_dedup_key(candidate),
                             candidates.dedup_key(candidate))
        self.assertEqual(verify.rz_relation_id("p", "c", "REQUIRED_BY"),
                         "or_" + candidates._digest(
                             {"parent": "p", "child": "c",
                              "kind": "REQUIRED_BY"})[:32])


class RequirementBytesTests(unittest.TestCase):
    """A package reads each requirement file where its generation read it,
    and only as it was read (the mail proof's re-scan read the series
    checkout's rows; the live root holds none of D-TF-74 and later)."""

    def test_the_generations_root_and_recorded_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            tools = os.path.join(tmp, "tools")
            repo = os.path.join(tmp, "repo")
            rel = ".verification/requirements/D-TF-1.json"
            for root, body in ((tools, b'{"id": "D-TF-1"}'),
                               (repo, b'{"id": "other"}')):
                os.makedirs(os.path.join(root, ".verification",
                                         "requirements"))
                with open(os.path.join(root, *rel.split("/")), "wb") as fh:
                    fh.write(body)
            sha = "sha256:" + hashlib.sha256(b'{"id": "D-TF-1"}').hexdigest()
            gen = {"requirements": {"root": tools,
                                    "files": [["D-TF-1.json", sha]]}}
            self.assertEqual(producer.requirement_bytes(gen, repo, rel),
                             b'{"id": "D-TF-1"}')
            # A generation that names no root read the repository's.
            self.assertEqual(producer.requirement_bytes({}, repo, rel),
                             b'{"id": "other"}')
            # A file changed since the scan read it is refused.
            gen["requirements"]["files"] = [["D-TF-1.json",
                                             "sha256:" + "0" * 64]]
            with self.assertRaises(SystemExit):
                producer.requirement_bytes(gen, repo, rel)


class FulfillmentAuditTests(unittest.TestCase):
    """audit.py (work order 5, section 24): what an objective's lifecycle
    says and what its work came to are kept apart, objective by objective."""

    def test_each_word_follows_the_evidence(self):
        def word(status="COMPLETE", standing=False, waits=(),
                 record="FULFILLED", derived=None, contradicted=False,
                 children=()):
            return auditor.semantic(status, standing, list(waits), record,
                                    derived or record, contradicted,
                                    list(children))
        self.assertEqual(word(), "FULFILLED")
        self.assertEqual(word("ACTIVE", standing=True), "STANDING")
        self.assertEqual(word("ACTIVE"), "OPEN")
        self.assertEqual(word("ACTIVE", waits=["w"]), "WAITING_AT_AUTHORITY")
        # A completed lifecycle alone says nothing of the work.
        self.assertEqual(word(record=None, derived="FULFILLED"),
                         "NOT_RECORDED")
        # The reviews that govern the work outrank a FULFILLED record; a
        # record that already says what they say stands.
        self.assertEqual(word(contradicted=True),
                         "NOT_FULFILLED_BY_ITS_REVIEWS")
        self.assertEqual(word(record="COMPLETED_WITH_REJECTED_WORK",
                              contradicted=True), "REJECTED")
        self.assertEqual(word(derived="LIMIT_EXHAUSTED"), "RECORD_DISPUTED")
        for record, said in auditor.BY_RECORD.items():
            self.assertEqual(word(record=record), said)
        awaiting = "AWAITING_REQUIRED_OBJECTIVES"
        self.assertEqual(word(record=awaiting, children=["OPEN"]),
                         "AWAITING")
        self.assertEqual(word(record=awaiting, children=[
            "FULFILLED", "REJECTED"]), "AWAITING")
        self.assertEqual(word(record=awaiting, children=[
            "FULFILLED", "FULFILLED_SINCE"]), "FULFILLED_SINCE")
        self.assertEqual(word(record=awaiting), "AWAITING")

    def test_the_words_cover_the_runtimes_records(self):
        for state in closure.FULFILLMENT_STATES:
            said = auditor.semantic("COMPLETE", False, [], state, state,
                                    False, [])
            self.assertIn(said, auditor.SEMANTIC, state)

    ROW = ".verification/requirements/D-TF-70.json"

    def _world(self, tmp, parent=("AWAITING_REQUIRED_OBJECTIVES", "FULFILLED"),
               child="FULFILLED", row_sha=None, rows=()):
        """A scan's folder: a parent (run orch_1, reviewed unit u) that
        requires a child (run orch_2) and an objective completed before
        fulfillment was recorded (run orch_3), a standing objective and one
        waiting at the authority (run orch_4); and the reconciliation
        ``rows`` of one requirement file, read at ``row_sha``."""
        facts = _review_truth([(1, "ACCEPT", "2026-11-30T01:30:00Z", [])])
        facts["sequences.json"]["sequences"][0].update(
            state="COMPLETED", unit=["node", "r"])
        facts["sequences.json"]["sequences"].append({
            "sequence_id": "sq_w", "attempts": [], "state": "VERIFIED",
            "acceptance": None, "unit": ["node", "fix"]})

        def run(rid, oid, status="COMPLETED"):
            return {"orchestration_id": rid, "objective_id": oid,
                    "status": status, "decisions": [], "nodes": []}
        facts["orchestration.json"]["runs"] += [
            run("orch_2", "obj_2"), run("orch_3", "obj_3"),
            run("orch_4", "obj_4", "ACTIVE")]

        def objective(oid, at, status="COMPLETE", sequences=()):
            return {"objective_id": oid, "status": status, "created_utc": at,
                    "completed_utc": at if status == "COMPLETE" else None,
                    "authored_by": "operator",
                    "sequences": [[s, ["binding"]] for s in sequences]}
        facts["objectives.json"] = {"generation": "gen:sha256:1",
                                    "objectives": [
            objective("obj_1", "2026-11-30T00:00:00Z", sequences=["sq_r1"]),
            objective("obj_2", "2026-11-30T00:30:00Z"),
            objective("obj_3", "2026-11-29T00:00:00Z"),
            objective("obj_4", "2026-11-30T02:00:00Z", "ACTIVE", ["sq_w"]),
            objective("obj_s", "2026-11-28T00:00:00Z", "ACTIVE")]}
        facts["realization.json"] = {
            "standing_objective": "obj_s",
            "objectives": [{"objective_id": "obj_1", "constraints": ["c"],
                            "realization": "ENGINEER_ELEVATED"},
                           {"objective_id": "obj_2", "constraints": [],
                            "realization": "DIRECT"}],
            "decisions": [{"objective_id": "obj_1", "policy_id": "p",
                           "elevation_mode": "ENGINEER_ELEVATED"},
                          {"objective_id": "obj_2", "policy_id": "p",
                           "elevation_mode": "DIRECT"},
                          {"objective_id": "obj_3", "policy_id": "p",
                           "elevation_mode": "ORCHESTRATOR_ELEVATED"}],
            "runs": [{"orchestration_id": "orch_1", "mode":
                      "ENGINEER_ELEVATED",
                      "created_utc": "2026-11-30T00:00:00Z"}],
            "relations": [{"parent_objective_id": "obj_1",
                           "child_objective_id": "obj_2",
                           "kind": "REQUIRED_BY"}]}
        facts["publication.json"] = {"waits": [
            {"objective_id": "obj_4", "node_key": "fix",
             "sequence_id": "sq_w", "run_status": "ACTIVE",
             "binding_status": "ACTIVE", "sequence_state": "VERIFIED"}],
            "effects": [{"sequence_id": "sq_r1", "state": "HAPPENED",
                         "new_value": "a" * 40, "target": "refs/heads/main"}]}

        def outcome(fulfillment, own=None, required=()):
            basis = {"retired": [], "rejected": [], "unreviewed": [],
                     "no_command_units": [], "refused_for_budget": []}
            if own:
                basis.update(own_fulfillment=own, required_objectives=[
                    {"objective_id": r, "fulfillment": None}
                    for r in required])
            return json.dumps({"lifecycle": "COMPLETED", "basis": basis,
                               "fulfillment": fulfillment})
        held = [("orchestration_runs", (r, "2026-11-30T00:00:00Z",
                                        "2026-11-30T05:00:00Z"))
                for r in ("orch_1", "orch_2", "orch_3")]
        held.append(("meta", ("outcome:orch_1", outcome(
            parent[0], parent[1], ["obj_2"]))))
        if child:
            held.append(("meta", ("outcome:orch_2", outcome(child))))
        scan, copies = os.path.join(tmp, "scan-1"), os.path.join(tmp, "copy")
        for folder in (os.path.join(scan, "facts"),
                       os.path.join(scan, "verdicts"), copies):
            os.makedirs(folder)
        _FrozenPlan(copies, held).close()
        facts["scan.json"] = {
            "sources": {"intelligence.db": {
                "path": os.path.join(copies, "intelligence.db")}},
            "requirements": [{"id": "D-TF-70", "file": self.ROW}]}
        facts["generation.json"] = {"requirements": {"root": ROOT, "files": [
            ["D-TF-70.json", row_sha or verify.hash_path(
                os.path.join(ROOT, *self.ROW.split("/")))]]}}
        for name, doc in facts.items():
            with open(os.path.join(scan, "facts", name), "w",
                      encoding="utf-8") as fh:
                json.dump(doc, fh)
        for name, doc in (("objectives.json", {"engineering": [],
                                               "changes": []}),
                          ("reconciliation.json", {"rows": list(rows)})):
            with open(os.path.join(scan, "verdicts", name), "w",
                      encoding="utf-8") as fh:
                json.dump(doc, fh)
        return scan

    @staticmethod
    def _row(rid="D-TF-70", mechanism="PASS", fix="PASS", proof="PASS",
             evidence=()):
        return {"requirement": rid, "mechanism": mechanism, "fix_shown": fix,
                "independent_proof": proof, "commit": "a" * 40,
                "era": {"start_utc": "2026-11-29T04:13:00Z", "basis": "b"},
                "production_evidence": list(evidence)}

    # A failure after the era that belongs to an objective begun before it.
    CARRIED = {"check": "REVISION_SELECTION", "before": "FAIL",
               "after": "FAIL", "items_before": 3, "items_after": 11,
               "after_fresh": "PASS", "items_after_fresh": 8,
               "after_carried": {"objectives": ["obj_old"], "items": 3,
                                 "failing": [["at_old", None]]},
               "failing_after": [["at_old", None]],
               "failing_after_fresh": []}

    def test_each_current_verdict_follows_the_scans_reading(self):
        new = dict(self.CARRIED, after_fresh="FAIL",
                   failing_after_fresh=[["at_new", None]])
        plain = {"check": "X", "before": "OPEN", "after": "FAIL",
                 "failing_after": [["at_new", None]]}
        for want, row in (
                ("PASS", self._row()),
                ("PASS_FOR_NEW_WORK", self._row(fix="FAIL", evidence=[
                    self.CARRIED])),
                ("FAIL", self._row(fix="FAIL", evidence=[new])),
                ("FAIL", self._row(fix="FAIL", evidence=[self.CARRIED,
                                                         plain])),
                ("FAIL", self._row(fix="FAIL", evidence=[
                    {"check": "CONTRACT_MARK", "era_consistent": "FAIL"}])),
                ("OPEN", self._row(fix="OPEN")),
                ("FAIL", self._row(mechanism="FAIL")),
                ("FAIL", self._row(proof="OPEN")),
                ("FAIL", {"requirement": "D-TF-1", "missing": True})):
            self.assertEqual(auditor.current_of(row), want, row)
            self.assertIn(want, auditor.CURRENT)

    def test_a_row_that_is_no_pass_needs_its_reason(self):
        rows = {"rows": [
            self._row("D-TF-109"),
            self._row("D-TF-70", fix="FAIL", evidence=[self.CARRIED]),
            self._row("D-TF-108", fix="OPEN")]}
        docs = {"D-TF-70": {"requirement": "It asks.", "production": [
            {"check": "REVISION_SELECTION", "applies_to": "revision"}]}}
        with self.assertRaises(SystemExit) as raised:
            auditor.requirement_rows(rows, docs, {"D-TF-70": "old work"})
        self.assertEqual(str(raised.exception),
                         "refused: no reason stated for D-TF-108")
        out = auditor.requirement_rows(rows, docs, {
            "D-TF-70": "old work", "D-TF-108": "none proposed",
            "D-TF-109": "unused"})
        self.assertEqual([(r["requirement"], r["current"], r["reason"])
                          for r in out], [
            ("D-TF-70", "PASS_FOR_NEW_WORK", "old work"),
            ("D-TF-108", "OPEN", "none proposed"),
            ("D-TF-109", "PASS", None)])
        (check,) = out[0]["checks"]
        self.assertEqual((check["scope"], check["before"], check["after"],
                          check["after_for_new_work"],
                          check["carried_objectives"], check["failing_now"]),
                         ("revision", "FAIL", "FAIL", "PASS", ["obj_old"],
                          []))
        self.assertEqual(out[0]["asks"], "It asks.")
        # With no reasons file, the rows are stated without them.
        self.assertEqual(len(auditor.requirement_rows(rows, docs)), 3)

    def test_the_reconciliation_is_written_beside_the_audit(self):
        with tempfile.TemporaryDirectory() as tmp:
            scan = self._world(tmp, rows=[self._row(
                fix="FAIL", evidence=[self.CARRIED])])
            out = os.path.join(tmp, "out")
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(auditor.main(
                    ["--scan", scan, "--out", out]), 0)
            with open(os.path.join(out, "requirement_reconciliation.json"),
                      encoding="utf-8") as fh:
                doc = json.load(fh)
            with open(os.path.join(out, "requirement_reconciliation.md"),
                      encoding="utf-8") as fh:
                text = fh.read()
        (row,) = doc["requirements"]
        self.assertEqual((row["requirement"], row["current"],
                          row["era_start_utc"]),
                         ("D-TF-70", "PASS_FOR_NEW_WORK",
                          "2026-11-29T04:13:00Z"))
        self.assertTrue(row["asks"])
        self.assertEqual(doc["current"], {"PASS_FOR_NEW_WORK": 1})
        self.assertIn("REVISION_SELECTION: FAIL (3) then FAIL (11);"
                      " new work PASS", text)

    def test_a_requirement_file_changed_since_the_scan_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            scan = self._world(tmp, row_sha="sha256:" + "0" * 64)
            with self.assertRaises(SystemExit) as raised:
                auditor.reconcile(scan)
        self.assertEqual(str(raised.exception), "refused: %s is not the file"
                         " the scan read" % self.ROW)

    def test_each_objective_is_stated_from_the_scan_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            scan = self._world(tmp)
            out = os.path.join(tmp, "out")
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(auditor.main(
                    ["--scan", scan, "--out", out]), 0)
            with open(os.path.join(out, "fulfillment_audit.json"),
                      encoding="utf-8") as fh:
                doc = json.load(fh)
            with open(os.path.join(out, "fulfillment_audit.md"),
                      encoding="utf-8") as fh:
                text = fh.read()
        self.assertEqual([(e["objective_id"], e["lifecycle"], e["semantic"])
                          for e in doc["objectives"]], [
            ("obj_s", "ACTIVE", "STANDING"),
            ("obj_3", "COMPLETE", "NOT_RECORDED"),
            ("obj_1", "COMPLETE", "FULFILLED_SINCE"),
            ("obj_2", "COMPLETE", "FULFILLED"),
            ("obj_4", "ACTIVE", "WAITING_AT_AUTHORITY")])
        by_id = {e["objective_id"]: e for e in doc["objectives"]}
        one = by_id["obj_1"]
        self.assertEqual((one["declared"], one["planned_by"], one["units"],
                          one["reviews"], one["newest_review"],
                          one["published"], one["relations"], one["own"]),
                         ("ENGINEER_ELEVATED", "Engineer.Planning",
                          {"r": ["COMPLETED"]}, [["r", "ACCEPT"]],
                          ["r", "ACCEPT"],
                          [["r", "HAPPENED", "a" * 40, "refs/heads/main"]],
                          [["requires", "obj_2"]], "FULFILLED"))
        self.assertEqual(by_id["obj_2"]["relations"],
                         [["required by", "obj_1"]])
        self.assertEqual((by_id["obj_3"]["declared"],
                          by_id["obj_3"]["recorded"],
                          by_id["obj_3"]["derived"]),
                         (None, None, "FULFILLED"))
        self.assertEqual(by_id["obj_4"]["waits"], [["fix", "sq_w"]])
        self.assertEqual(doc["semantic"]["FULFILLED"], 1)
        self.assertIn("| `obj_3` | undeclared; routed ORCHESTRATOR_ELEVATED"
                      " | the Delegator |", text)
        self.assertIn("none (derived FULFILLED; newest review none)", text)
        for oid in by_id:
            self.assertIn("`%s`" % oid, text)

    def test_a_required_objective_not_fulfilled_leaves_it_awaiting(self):
        for child in (None, "LIMIT_EXHAUSTED"):
            with tempfile.TemporaryDirectory() as tmp:
                doc = auditor.audit(self._world(tmp, child=child))
            by_id = {e["objective_id"]: e for e in doc["objectives"]}
            self.assertEqual(by_id["obj_1"]["semantic"], "AWAITING", child)

    def test_a_record_the_verifier_does_not_derive_is_disputed(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = auditor.audit(self._world(tmp, child="LIMIT_EXHAUSTED"))
        by_id = {e["objective_id"]: e for e in doc["objectives"]}
        # Nothing in the frozen plan store refused obj_2 a budget.
        self.assertEqual(by_id["obj_2"]["semantic"], "RECORD_DISPUTED")
        self.assertIn("stated LIMIT_EXHAUSTED, derived FULFILLED",
                      by_id["obj_2"]["record_problems"])


class SealedPackageTests(unittest.TestCase):
    """validate.py --check-sealed: a sealed package read again against its
    manifest, writing nothing, as a copy taken from Git is read to show the
    commit holds the package byte for byte."""

    def test_a_sealed_package_holds_and_each_change_is_named(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, data in (("a.json", b'{"x": 1}\n'),
                               ("b.txt", b"a log line\r\n")):
                with open(os.path.join(tmp, name), "wb") as fh:
                    fh.write(data)
            validator.seal(tmp)
            self.assertEqual(validator.check_sealed(tmp), [])
            printed = io.StringIO()
            with contextlib.redirect_stdout(printed):
                self.assertEqual(validator.main(["--check-sealed", tmp]), 0)
            self.assertIn("HOLDS (2 files)", printed.getvalue())
            # A line end changed is a different file.
            with open(os.path.join(tmp, "b.txt"), "wb") as fh:
                fh.write(b"a log line\n")
            self.assertEqual(validator.check_sealed(tmp),
                             ["b.txt differs from the manifest"])
            os.remove(os.path.join(tmp, "a.json"))
            with open(os.path.join(tmp, "c.json"), "wb") as fh:
                fh.write(b"{}")
            self.assertEqual(validator.check_sealed(tmp), [
                "a.json is missing", "b.txt differs from the manifest",
                "c.json is not in the manifest"])
            with open(os.path.join(tmp, "manifest.sha256"), "w") as fh:
                fh.write("0" * 64 + "  manifest.json\n")
            self.assertIn("manifest.sha256 does not name manifest.json's"
                          " hash", validator.check_sealed(tmp))
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(validator.main(["--check-sealed", tmp]), 1)

    def test_an_unsealed_folder_is_said_to_be_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            found = validator.check_sealed(tmp)
            self.assertEqual(len(found), 1)
            self.assertTrue(found[0].startswith("the package is not sealed"))

    def test_a_file_in_a_subfolder_is_sealed_and_read_by_its_path(self):
        """A package may keep files in a subfolder (B23's objects/): each is
        sealed and read again by its path from the package."""
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "objects"))
            for name, data in (("a.json", b"{}"),
                               (os.path.join("objects", "ab12"), b"bytes")):
                with open(os.path.join(tmp, name), "wb") as fh:
                    fh.write(data)
            validator.seal(tmp)
            with open(os.path.join(tmp, "manifest.json"),
                      encoding="utf-8") as fh:
                self.assertEqual(sorted(json.load(fh)["files"]),
                                 ["a.json", "objects/ab12"])
            self.assertEqual(validator.check_sealed(tmp), [])
            with open(os.path.join(tmp, "objects", "ab12"), "wb") as fh:
                fh.write(b"other bytes")
            self.assertEqual(validator.check_sealed(tmp),
                             ["objects/ab12 differs from the manifest"])
            os.remove(os.path.join(tmp, "objects", "ab12"))
            self.assertEqual(validator.check_sealed(tmp),
                             ["objects/ab12 is missing"])


def _au_facts():
    """One consistent set of work order 6's facts: an operator permit and a
    standing one, each with its request, a review bound to an obligation, a
    seat-support change with its trigger, an established seat on three
    units of work, and two assignments."""
    v = verify
    seq, att = "sq_" + "1" * 32, "at_" + "1" * 32
    seq2, att2 = "sq_" + "2" * 32, "at_" + "2" * 32
    old, new, new2 = "a" * 40, "b" * 40, "9" * 40
    tree, tree2 = "c" * 40, "8" * 40
    deleg = "sha256:" + "d" * 64

    def request(sid, aid, commit, tr, paths):
        q = {"sequence_id": sid, "attempt_id": aid, "candidate_commit": commit,
             "candidate_tree": tr, "repository_id": "autobot",
             "root_commits": ["0" * 40], "target_ref": "refs/heads/main",
             "expected_old": old, "delegation_id": "dg_x",
             "delegation_hash": deleg, "review": None}
        q["request_id"] = "pq_" + v.au_digest(q)[:32]
        q.update(changed_paths=paths, recorded_utc="2026-12-04T01:00:00.000Z",
                 objective_id="obj-x", requested_by={},
                 git={"tree": tr, "parent": old,
                      "changed_paths": list(paths)})
        return q

    q1 = request(seq, att, new, tree, ["docs/notes/a.md"])
    q2 = request(seq2, att2, new2, tree2, ["src/intelligence/x.py"])
    keys = ("sequence_id", "attempt_id", "candidate_commit", "candidate_tree",
            "repository_id", "root_commits", "target_ref", "expected_old")
    word = {"words": "Yes, publish it"}
    aid = "oa_" + v.au_digest({"word": word, "entries": [
        {k: q1[k] for k in keys}]})[:32]
    entry = dict({k: q1[k] for k in keys}, objective_id="obj-x",
                 permitted_uses=1, entry_id="oe_" + v.au_digest(
                     {"authorization": aid, "sequence": seq})[:32],
                 authorization_id=aid)
    allowance = {"allowance_id": "pa_" + "3" * 32,
                 "root_commits": ["0" * 40], "target_ref": "refs/heads/main",
                 "delegation_hash": deleg, "permitted_uses": 3,
                 "established_utc": "2026-12-04T00:00:00.000Z"}

    def permit(q, kind, source):
        return dict({k: q[k] for k in keys if k != "root_commits"},
                    permit_id="pp_" + v.au_digest({"request": q[
                        "request_id"], "source": [kind, source]})[:32],
                    request_id=q["request_id"], source_kind=kind,
                    source_id=source, permitted_uses=1,
                    derived_utc="2026-12-04T02:00:00.000Z", derivation={
                        "checks": {"review": {"policy_result": {
                            "policy_id": v.AU_TWO, "result": "SATISFIED",
                            "slots": [{"reviewer": "sp_r1",
                                       "judgment": "ACCEPT",
                                       "state": "ACCEPTED"},
                                      {"reviewer": "sp_r2",
                                       "judgment": "ACCEPT",
                                       "state": "ACCEPTED"}]}}}})

    p1 = permit(q1, "OPERATOR_AUTHORIZATION", entry["entry_id"])
    p2 = permit(q2, "STANDING_ALLOWANCE", allowance["allowance_id"])
    obligation = {"kind": "ReviewObligation", "reviewed_record_hash":
                  "sha256:" + "e" * 64, "review_policy": v.AU_TWO,
                  "independence_slot": 1, "required_capability":
                  "verification", "required_role": "reviewer",
                  "purpose": "p", "subject": "git-revision"}
    obligation["obligation_id"] = "ro_" + hashlib.sha256(json.dumps(
        obligation, sort_keys=True, ensure_ascii=False,
        separators=(",", ":")).encode("utf-8")).hexdigest()[:32]
    pair = ["sp_a", "architecture", "builder"]
    trigger = {"kind": "DEMONSTRATION_INVALIDATED", "before": "1" * 64,
               "after": "2" * 64, "affected_pairs": [pair],
               "status": "PENDING", "application": None,
               "created_utc": "2026-12-04T03:00:00.000Z"}
    trigger["trigger_id"] = "trg:" + hashlib.sha256(json.dumps(
        {"kind": trigger["kind"], "before": trigger["before"],
         "after": trigger["after"], "affected": [pair]}, sort_keys=True,
        ensure_ascii=False, separators=(",", ":")).encode(
            "utf-8")).hexdigest()
    authority = {
        "allowances": [allowance],
        "authorizations": [{"authorization_id": aid, "operator_word": word,
                            "entry_count": 1, "entries": [entry],
                            "recorded_utc": "2026-12-04T01:30:00.000Z"}],
        "requests": [q1, q2], "permits": [p1, p2], "evaluations": [],
        "permit_state": [
            {"sequence_id": s, "permitted_uses": 1, "consumed_uses": 1,
             "reserved_uses": 0, "granted_utc": "2026-12-04T02:00:00.000Z"}
            for s in (seq, seq2)],
        "intents": [{"sequence_id": q["sequence_id"], "attempt_id": q[
            "attempt_id"], "state": "HAPPENED", "target": "refs/heads/main",
            "expected_old": old, "new_value": q["candidate_commit"]}
            for q in (q1, q2)],
        "delegations": {deleg: {"delegation_id": "dg_x", "allowed_paths": [
            "docs", "src/autobot", "src/intelligence"]}},
        "verified_attempts": {seq: att, seq2: att2},
        "reviews": [{"sequence_id": "sq_" + "4" * 32, "obligation":
                     obligation, "proposal_obligation": obligation,
                     "reviews_record": obligation["reviewed_record_hash"],
                     "grounding": {"result": v.AU_VALID},
                     "review": {"verdict": "EXAMINED", "judgment": "ACCEPT"},
                     "selected_utc": "2026-12-04T00:30:00.000Z"}],
        "run_policy_results": [],
        "support_changes": [{"event_key": "seat_support_changed:ts_a:x",
                             "seat_id": "ts_a",
                             "recorded_utc": "2026-12-04T03:00:00.000Z",
                             "facts": {"trigger_id": trigger["trigger_id"],
                                       "lost": ["dem:2"], "counted": [
                                           "dem:1"], "count": 1,
                                       "threshold": 3, "demoted": True,
                                       "support": [
                                           {"demonstration_id": "dem:1",
                                            "support": "SUPPORTED",
                                            "counts": True},
                                           {"demonstration_id": "dem:2",
                                            "support": "REJECTED_BY_REVIEW",
                                            "counts": False}]}}],
        "support_triggers": [trigger],
        "support_demotions": [{"seat_id": "ts_a"}],
        "occupancy": [
            {"assignment_id": "asg_1", "status": "COLLECTED",
             "sequence_state": "VERIFIED", "binding_status": "BOUND",
             "place": "WAITING_AUTHORITY",
             "selected_utc": "2026-12-04T00:10:00.000Z"},
            {"assignment_id": "asg_2", "status": "EXECUTING",
             "sequence_state": "EXECUTING", "binding_status": "BOUND",
             "place": "CURRENT_OCCUPANCY",
             "selected_utc": "2026-12-04T00:20:00.000Z"}],
        "retries": [{"proposal_id": "prop:" + "5" * 64, "node_id": "nd_1",
                     "created_utc": "2026-12-04T05:00:00.000Z",
                     "replaced_sequence": "sq_" + "6" * 32,
                     "replaced_contract": "sha256:" + "7" * 64,
                     "next_sequence": "sq_" + "8" * 32,
                     "next_contract": "sha256:" + "7" * 64}]}
    demos = [{"demonstration_id": "dem:1", "specialist_id": "sp_a",
              "capability": "architecture", "role": "builder",
              "outcome": "QUALIFYING", "unit": "node:1", "sequence_id": "s1",
              "recorded_utc": "2026-11-28T00:00:00.000Z",
              "judgments": [["sq_r", "ACCEPT", "2026-11-28T01:00:00.000Z"]]},
             {"demonstration_id": "dem:2", "specialist_id": "sp_a",
              "capability": "architecture", "role": "builder",
              "outcome": "QUALIFYING", "unit": "node:2", "sequence_id": "s2",
              "recorded_utc": "2026-11-28T00:00:00.000Z",
              "judgments": [["sq_q", "REJECT", "2026-11-28T01:00:00.000Z"]]}]
    demos += [{"demonstration_id": "dem:%d" % n, "specialist_id": "sp_b",
               "capability": "verification", "role": "reviewer",
               "outcome": "QUALIFYING", "unit": "node:b%d" % n,
               "sequence_id": "sb%d" % n,
               "recorded_utc": "2026-11-28T00:00:00.000Z", "judgments": []}
              for n in (3, 4, 5)]
    seats = {"seats": [{"seat_id": "ts_b", "specialist_id": "sp_b",
                        "capability": "verification", "role": "reviewer",
                        "status": "ESTABLISHED",
                        "retained_since_utc": "2026-11-28T00:00:00.000Z"}],
             "decisions": [], "demonstrations": demos}
    return {"authority.json": authority, "seats.json": seats,
            "authority_reground": {"sq_" + "4" * 32: {"result": v.AU_VALID}}}


class AuthorityReadingTests(unittest.TestCase):
    """Work order 6, section 35: the new readings on their own facts."""

    def test_consistent_facts_pass_every_reading(self):
        items = verify.authority_checks(_au_facts())
        failing = [(i["subject"], i["problems"]) for i in items
                   if "FAIL" in i["checks"].values()]
        self.assertEqual(failing, [])
        self.assertEqual(sorted({k for i in items for k in i["checks"]}),
                         sorted(verify.AU_KINDS))

    def test_every_planted_fault_is_caught(self):
        matrix = verify.run_authority_matrix(_au_facts())
        self.assertEqual(len(matrix), len(verify.AU_FAULTS))
        missed = [m["fault"] for m in matrix if not m["caught"]]
        self.assertEqual(missed, [])

    def test_a_permit_counter_with_no_permit_fails_its_reading(self):
        facts = _au_facts()
        facts["authority.json"]["permits"] = []
        items = verify.authority_items(
            {"authority": verify.authority_checks(facts)},
            "PUBLICATION_PERMIT_DERIVATION")
        self.assertEqual({item[2] for item in items}, {"FAIL"})

    def test_the_scope_rule_names_only_what_a_delegation_names(self):
        self.assertEqual(verify.au_scope(
            ["src/autobot/sequencer.py", "src/intelligence/a.py", "tests/x"],
            ["src/autobot", "src/intelligence"]),
            (["tests/x"], ["src/autobot/sequencer.py"]))
        self.assertEqual(verify.au_scope(["src/autobot/sequencer.py"],
                                         ["src/autobot/sequencer.py"]),
                         ([], []))

    def test_an_assignment_has_one_place(self):
        place = verify.oc_place
        self.assertEqual([place("EXECUTING", None, None),
                          place("COLLECTED", "VERIFIED", "BOUND"),
                          place("COLLECTED", "VERIFIED", "SUPERSEDED"),
                          place("COLLECTED", "COMPLETED", "BOUND"),
                          place("SETTLED", "COMPLETED", None)],
                         ["CURRENT_OCCUPANCY", "WAITING_AUTHORITY",
                          "STRANDED_HISTORICAL", "SETTLED_HISTORY",
                          "SETTLED_HISTORY"])

    def test_the_verifiers_own_grounding_reads_the_bytes(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            def git(*args):
                return subprocess.run(["git", "-C", tmp] + list(args),
                                      capture_output=True, text=True
                                      ).stdout.strip()
            git("init", "-q", "-b", "main")
            with open(os.path.join(tmp, "n.md"), "wb") as fh:
                fh.write(b"alpha\nbeta\n")
            git("add", "n.md")
            git("-c", "user.email=t@test.invalid", "-c", "user.name=t",
                "commit", "-q", "-m", "c")
            rev = git("rev-parse", "HEAD")
            self.assertEqual(len(rev), 40)

            def text(quote, findings="[]"):
                return ("AUTOBOT_REVIEW_EVIDENCE_BEGIN\n" + json.dumps(
                    {"observations": [{"observation_id": "o1", "quote": quote,
                                       "locator": {"domain": "git",
                                                   "object": "n.md",
                                                   "location": "L2"}}]})
                    + "\nAUTOBOT_REVIEW_EVIDENCE_END\nAUTOBOT_FINDINGS_BEGIN\n"
                    + findings + "\nAUTOBOT_FINDINGS_END\n")
            self.assertEqual(verify.rg_ground(text("beta"), rev, tmp)[
                "result"], verify.AU_VALID)
            self.assertEqual(verify.rg_ground(text("gamma"), rev, tmp)[
                "result"], "REVIEW_EVIDENCE_MISMATCH")
            self.assertEqual(verify.rg_ground(
                text("beta", '[{"statement": "x"}]'), rev, tmp)["result"],
                "REVIEW_EVIDENCE_MISMATCH")
            self.assertEqual(verify.rg_ground("no block", rev, tmp)[
                "result"], "REVIEW_EVIDENCE_ABSENT")


class AuthorityFactsReadTests(unittest.TestCase):
    """Work order 6: the extractor and the verifier read a runtime's real
    authority records alike. Launch A2's end scan failed here: the extractor
    read a delegation with a call its store does not have (`get`, not
    `read`), and no test had run the extractor over a real request."""

    def _world(self):
        sys.path.insert(0, os.path.join(ROOT, "tests", "autobot"))
        try:
            from test_publication_requests import _World
        finally:
            sys.path.pop(0)
        world = _World()
        world.setUp()
        self.addCleanup(world.tearDown)
        return world

    def _read(self, world):
        """(the extractor's facts, the verifier's facts, the verifier): the
        copies of the world's two databases, its store and its Git
        repository, read by each tool."""
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(
            tmp, ignore_errors=True))
        paths = {}
        for name in extract.DATABASES:
            paths[name] = os.path.join(tmp, name)
            source = sqlite3.connect(str(world.dir / name))
            copy = sqlite3.connect(paths[name])
            source.backup(copy)
            copy.close()
            source.close()
        store, repo = str(world.rt.store.root), str(world.repo)
        conns = {n: extract.open_snapshot(p) for n, p in paths.items()}
        for c in conns.values():
            self.addCleanup(c.close)
        stated = extract.Ledger(conns, extract.Rows(conns),
                                extract.Store(store), repo, None,
                                {}).authority()
        snaps = {n: verify.Snapshot(p) for n, p in paths.items()}
        for s in snaps.values():
            self.addCleanup(s.conn.close)
        d = verify.Derivation(snaps, verify.Store(store), repo, None, {})
        return stated, d.authority(), d

    def test_a_published_request_reads_alike_by_both_tools(self):
        world = self._world()
        fix = world._verified_waiting()
        world._authorize(fix)
        world._run_on()
        stated, derived, d = self._read(world)
        out = []
        verify.diff(stated, derived, "authority.json", out)
        self.assertEqual(out, [])
        (request,) = derived["requests"]
        (permit,) = derived["permits"]
        self.assertEqual((permit["request_id"], permit["source_kind"]),
                         (request["request_id"], "OPERATOR_AUTHORIZATION"))
        self.assertTrue(derived["delegations"][request["delegation_hash"]][
            "allowed_paths"])
        truth = {"authority.json": derived,
                 "authority_reground": d.reground(derived)}
        failing = [(i["subject"], i["problems"])
                   for i in verify.authority_checks(truth)
                   if "FAIL" in i["checks"].values()]
        self.assertEqual(failing, [])


class ResearchReadingTests(unittest.TestCase):
    """Work order 7, phase 24: a research question's real records, made by
    the research fabric in a driven world, are read alike by the extractor
    and the verifier; every research reading passes on them; and every
    research fault planted into a copy is caught."""

    def _world(self):
        sys.path.insert(0, os.path.join(ROOT, "tests", "autobot"))
        try:
            import test_research_fabric as rfw
        finally:
            sys.path.pop(0)
        world = rfw._ResearchCase()
        world.setUp()
        self.addCleanup(world.tearDown)
        world._good("librarian")
        world._git_answer("historian")
        world._drive(rfw._Delegator([rfw._request()],
                                    rfw._after_research()), {}, halt=False)
        return world

    def _read(self, world):
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(
            tmp, ignore_errors=True))
        paths = {}
        for name in extract.DATABASES:
            paths[name] = os.path.join(tmp, name)
            source = sqlite3.connect(str(world.dir / name))
            copy = sqlite3.connect(paths[name])
            source.backup(copy)
            copy.close()
            source.close()
        store, repo = str(world.rt.store.root), str(world.repo)
        conns = {n: extract.open_snapshot(p) for n, p in paths.items()}
        for c in conns.values():
            self.addCleanup(c.close)
        stated = extract.Ledger(conns, extract.Rows(conns),
                                extract.Store(store), repo, None,
                                {}).research()
        snaps = {n: verify.Snapshot(p) for n, p in paths.items()}
        for s in snaps.values():
            self.addCleanup(s.conn.close)
        d = verify.Derivation(snaps, verify.Store(store), repo, None, {})
        derived = d.research()
        return stated, derived, {
            "research.json": derived,
            "research_reground": verify.rs_reground(derived, repo)}

    def test_a_question_reads_alike_and_every_reading_passes(self):
        stated, derived, truth = self._read(self._world())
        out = []
        verify.diff(stated, derived, "research.json", out)
        self.assertEqual(out, [])
        items = verify.research_checks(truth)
        failing = [(i["subject"], i["problems"]) for i in items
                   if "FAIL" in i["checks"].values()]
        self.assertEqual(failing, [])
        kinds = {k for i in items for k in i["checks"]}
        for kind in ("RESEARCH_QUESTION", "RESEARCH_BUDGET",
                     "SESSION_CONTEXT_PROFILE", "REVIEW_PACKET",
                     "EVIDENCE_REFERENCE", "RESEARCH_STREAM_INDEPENDENCE",
                     "RESEARCH_ROUTE", "CORROBORATION",
                     "RESEARCH_PACKET_FRESHNESS", "RESEARCH_FANOUT",
                     "RESEARCH_CONSUMPTION",
                     "RESEARCH_CONTEXT_EFFECTIVENESS",
                     "RESEARCH_TERMINAL_ISOLATION"):
            self.assertIn(kind, kinds)
        self.assertEqual(sorted(verify.RS_KINDS), sorted(
            k for _t, ks, _p in verify.RS_FAULTS for k in ks))

    def test_every_planted_research_fault_is_caught(self):
        _stated, _derived, truth = self._read(self._world())
        matrix = verify.run_research_matrix(truth)
        self.assertEqual(len(matrix), len(verify.RS_FAULTS))
        self.assertEqual([m["fault"] for m in matrix
                          if m["caught"] is False], [])
        planted = {m["expected"] for m in matrix if m["caught"]}
        for kind in ("RESEARCH_QUESTION", "RESEARCH_BUDGET",
                     "REVIEW_PACKET", "EVIDENCE_REFERENCE",
                     "RESEARCH_STREAM_INDEPENDENCE", "CORROBORATION",
                     "RESEARCH_FANOUT", "RESEARCH_CONSUMPTION",
                     "RESEARCH_TERMINAL_ISOLATION"):
            self.assertIn(kind, planted)

    def test_a_snapshot_and_web_evidence_are_read_and_checked(self):
        """The world above has no snapshot and no web evidence: here they
        are made by hand on the verifier's own facts."""
        sys.path.insert(0, os.path.join(ROOT, "src"))
        try:
            from intelligence import research_fabric as rf
        finally:
            sys.path.pop(0)
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(
            tmp, ignore_errors=True))
        live = os.path.join(tmp, "intelligence.db")
        db = sqlite3.connect(live)
        db.execute("CREATE TABLE objectives (objective_id TEXT, status"
                   " TEXT)")
        db.execute("INSERT INTO objectives VALUES ('o1', 'ACTIVE')")
        db.commit()
        db.close()
        sources = [{"database": "intelligence.db", "path": live,
                    "sha256_before": verify.hash_path(live),
                    "sha256_after": verify.hash_path(live),
                    "stable": True}]
        copies = [{"database": "intelligence.db",
                   "sha256": verify.hash_path(live),
                   "bytes": os.path.getsize(live)}]
        payload = {"kind": "ResearchSnapshot", "rule": rf.RULE,
                   "sources": sources, "copies": copies,
                   "taken_from_utc": "t", "taken_until_utc": "t",
                   "lease": "x", "generation": "g"}
        sid = rf.snapshot_id_of(payload)
        stored = dict(payload, directory=tmp, copies=[dict(
            copies[0], path=live)])
        doc = {"snapshots": [{"snapshot_id": sid, "payload": stored,
                              "created_utc": "t",
                              "copies_now": [{"database": "intelligence.db",
                                              "exists": True,
                                              "sha256": verify.hash_path(
                                                  live)}]}]}
        items = verify.research_checks({"research.json": doc})
        self.assertEqual([(i["subject"], i["checks"]) for i in items],
                         [(sid, {"RESEARCH_DATABASE_SNAPSHOT": "PASS"})])
        self.assertEqual(verify.rs_ground(
            {"surface": "DATABASE", "evidence_id": "e1",
             "locator": {"snapshot_id": sid, "database": "intelligence.db",
                         "table": "objectives", "key": {"objective_id": "o1"},
                         "field": "status"}, "quote": "ACTIVE"},
            tmp, None, {sid: stored}, None), "VALID")
        web = {"surface": "WEB", "evidence_id": "e1",
               "locator": {"url": "https://example.org/a",
                           "retrieved_utc": "2026-12-04T00:00Z",
                           "category": "primary"}, "quote": "a statement"}
        self.assertEqual(verify.rs_ground(web, tmp, None, {}, None),
                         "EXTERNAL")
        self.assertEqual(verify._rs_quality(web), "EXTERNAL_PRIMARY")
        self.assertEqual(verify._rs_freshness(web, None, None,
                                              "2026-12-20T00:00Z")["state"],
                         "FRESH")
        self.assertEqual(verify._rs_freshness(web, None, None,
                                              "2027-02-20T00:00Z")["state"],
                         "STALE")
        changed = dict(doc["snapshots"][0], copies_now=[{
            "database": "intelligence.db", "exists": True,
            "sha256": "sha256:" + "e" * 64}])
        items = verify.research_checks({"research.json": {
            "snapshots": [changed]}})
        self.assertEqual(items[0]["checks"],
                         {"RESEARCH_DATABASE_SNAPSHOT": "FAIL"})
        # Written by another connection during the copy: in WAL mode the
        # main file's bytes may not move, its data_version does.
        written = dict(doc["snapshots"][0], payload=dict(stored, sources=[
            dict(sources[0], data_version=[1, 2])]))
        items = verify.research_checks({"research.json": {
            "snapshots": [written]}})
        self.assertEqual(items[0]["checks"],
                         {"RESEARCH_DATABASE_SNAPSHOT": "FAIL"})
        self.assertTrue(any("another connection" in p
                            for p in items[0]["problems"]))

    def test_a_file_changed_since_it_was_cited_reads_alike(self):
        """Both tools say whether a cited file is still the same at the
        revision the session was given, with the same blob id."""
        import subprocess
        sys.path.insert(0, os.path.join(ROOT, "src"))
        try:
            from intelligence import research_fabric as rf
        finally:
            sys.path.pop(0)
        tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(
            tmp, ignore_errors=True))

        def git(*args):
            return subprocess.run(
                ["git", "-C", tmp, "-c", "user.email=t@test.invalid", "-c",
                 "user.name=t"] + list(args), capture_output=True,
                text=True, check=True).stdout.strip()
        git("init", "-q")
        with open(os.path.join(tmp, "a.txt"), "w", newline="\n") as fh:
            fh.write("one\n")
        git("add", "a.txt")
        git("commit", "-q", "-m", "A")
        first = git("rev-parse", "HEAD")
        with open(os.path.join(tmp, "a.txt"), "w", newline="\n") as fh:
            fh.write("two\n")
        git("commit", "-q", "-am", "B")
        second = git("rev-parse", "HEAD")
        git("rm", "-q", "a.txt")
        git("commit", "-q", "-m", "C")
        third = git("rev-parse", "HEAD")
        ev = {"surface": "SOURCE", "evidence_id": "e1",
              "locator": {"commit": first, "path": "a.txt", "lines": "L1"},
              "quote": "one"}
        for revision, state in ((first, "CURRENT"), (second, "CHANGED_SINCE"),
                                (third, "REMOVED_SINCE")):
            mine = verify._rs_freshness(ev, revision, None, "t", tmp)
            theirs = rf.freshness(ev, {"repo_path": tmp,
                                       "revision": revision})
            self.assertEqual(mine["state"], state)
            self.assertEqual(mine, theirs)
        # Cited at a commit the session's revision does not descend from.
        newer = dict(ev, locator=dict(ev["locator"], commit=second),
                     quote="two")
        mine = verify._rs_freshness(newer, first, None, "t", tmp)
        self.assertEqual(mine["state"], "IMMUTABLE")
        self.assertEqual(mine, rf.freshness(newer, {"repo_path": tmp,
                                                    "revision": first}))


class AuthorityPackageTests(unittest.TestCase):
    """Work order 6, section 36: what a package states of one objective's
    authority facts, and that the validator's rule picks the same part."""

    def _part(self):
        facts = _au_facts()
        doc = facts["authority.json"]
        operator = doc["requests"][0]["sequence_id"]
        scope = {"objective_id": "obj-x", "sequences": [operator],
                 "runs": [], "assignments": ["asg_1"]}
        return facts, doc, scope

    def test_the_package_states_the_objectives_part_and_its_readings(self):
        facts, doc, scope = self._part()
        part = producer.authority_facts(doc, scope)
        self.assertEqual(part, validator.authority_part(doc, scope))
        self.assertEqual(
            ([q["request_id"] for q in part["requests"]],
             [p["source_kind"] for p in part["permits"]],
             len(part["authorizations"]), part["allowances"],
             [a["assignment_id"] for a in part["occupancy"]]),
            ([doc["requests"][0]["request_id"]], ["OPERATOR_AUTHORIZATION"],
             1, [], ["asg_1"]))
        body = producer.authority_document(
            "obj-x", part, verify.authority_checks(facts))
        self.assertEqual(body["verdict"], "PASS")
        kinds = set(s["kind"] for s in body["subjects"])
        # The other sequence's request and its standing permit are not this
        # objective's; seat support is the organization's and is kept.
        self.assertNotIn("DELEGATION_PUBLICATION_SCOPE", kinds)
        self.assertTrue({"PUBLICATION_REQUEST", "SEAT_CURRENT_SUPPORT",
                         "STEWARDSHIP_TRIGGER"} <= kinds)
        self.assertNotIn(doc["requests"][1]["request_id"],
                         [s["subject"] for s in body["subjects"]])
        self.assertEqual(
            (body["readings"]["PUBLICATION_REQUEST"]["requirement"],
             body["readings"]["PUBLICATION_REQUEST"]["verdict"],
             body["readings"]["DELEGATION_PUBLICATION_SCOPE"]["verdict"]),
            ("D-TF-110", "PASS", "NOT_APPLICABLE"))

    def test_a_failing_reading_fails_the_document(self):
        facts, doc, scope = self._part()
        doc["permits"] = [p for p in doc["permits"]
                          if p["source_kind"] != "OPERATOR_AUTHORIZATION"]
        part = producer.authority_facts(doc, scope)
        body = producer.authority_document(
            "obj-x", part, verify.authority_checks(facts))
        self.assertEqual(
            (body["readings"]["PUBLICATION_PERMIT_DERIVATION"]["verdict"],
             body["verdict"]), ("FAIL", "FAIL"))


if __name__ == "__main__":
    unittest.main()
