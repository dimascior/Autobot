"""The Research Fabric (work order 7): research questions fanned out to
research streams, their packets, grounding, corroboration and consumption.

Unit tests read the module's pure parts; driven tests run a question through
the scripted world of test_stuck_units: the Delegator asks REQUEST_RESEARCH,
each stream's unit is admitted, staffed with its own specialist, launched
with its context profile, and its packet is collected, grounded and read.
"""

import json
import os
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path

import support
from autobot.models import instant

from intelligence import PlanStore, SpecialistPool
from intelligence import research_fabric as rf
from intelligence import research_query
from intelligence.orchestrator import (
    OrchestrationDecisionError,
    validate_orchestration_decision,
)
from intelligence.orchestrator_policy import (
    ORCHESTRATOR_SYSTEM_PROMPT,
    _render_orchestrator_view,
)

import test_stuck_units as world
from test_stuck_units import _Delegator, _complete_when_done, _result

OBJECTIVE = world.OBJECTIVE


def _request(key="rq", streams=("documentation", "history"), **extra):
    decision = {"class": "REQUEST_RESEARCH", "question_key": key,
                "question": "Where does the admission rule live?",
                "subquestions": [{"key": "q1", "text": "Which file holds"
                                  " the rule?"},
                                 {"key": "q2", "text": "Which commit added"
                                  " it?"}],
                "streams": list(streams)}
    decision.update(extra)
    return decision


def _row(request, qid="rq_test"):
    canonical = rf.validate_request(request)
    return {"question_id": qid, "request": canonical}


def _packet_text(qid, answers, evidence, **extra):
    claims = []
    for n, (key, position, claim, refs) in enumerate(answers, 1):
        claims.append({"claim_id": "c%d" % n,
                       "subquestion_id": "%s:%s" % (qid, key),
                       "position": position, "statement": claim,
                       "claim_kind": "OBSERVED", "confidence": "HIGH",
                       "evidence_refs": list(refs),
                       "sources": list(refs) or ["none"]})
    body = {"evidence": evidence, "contradictions": [], "unknowns": [],
            "follow_up_queries": []}
    body.update(extra)
    return "Research report.\n%s\n%s\n%s\n%s\n%s\n%s\n" % (
        rf.CLAIMS_BEGIN, json.dumps(claims), rf.CLAIMS_END,
        rf.PACKET_BEGIN, json.dumps(body), rf.PACKET_END)


def _git(path, *args):
    proc = subprocess.run(["git", "-C", str(path)] + list(args),
                          capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr)
    return proc.stdout.strip()


def _source(eid, commit, path, lines, quote):
    return {"evidence_id": eid, "surface": rf.SOURCE,
            "locator": {"commit": commit, "path": path, "lines": lines},
            "quote": quote}


def _packet_row(stream_id, question_row, answers, evidence, grounding):
    packet, problems = rf.parse_packet(
        _packet_text(question_row["question_id"], answers, evidence),
        question_row, stream_id)
    return {"packet_id": "rp_%s" % stream_id, "stream_id": stream_id,
            "payload": packet, "grounding": grounding}


def _g(eid, surface, obj, result=rf.VALID, quality=None, fresh=None):
    return {"evidence_id": eid, "surface": surface, "object": obj,
            "result": result, "quality": quality or rf.quality_class(
                {"surface": surface, "locator": {}}),
            "freshness": fresh or {"state": "IMMUTABLE"}}


class IdentityTests(unittest.TestCase):
    """The question's identity is its intent; budgets are its own."""

    def test_the_same_intent_is_the_same_question(self):
        a = rf.validate_request(_request())
        b = rf.validate_request(_request(
            question="  where does the   admission rule live? "))
        pa = rf.question_payload("obj", "run", a, "rb_x")
        pb = rf.question_payload("obj", "run", b, "rb_x")
        self.assertEqual(rf.question_id_of(pa), rf.question_id_of(pb))

    def test_other_streams_or_another_run_is_another_question(self):
        a = rf.validate_request(_request())
        b = rf.validate_request(_request(streams=["documentation"]))
        ids = {rf.question_id_of(rf.question_payload("obj", run, r, "rb"))
               for r in (a, b) for run in ("run1", "run2")}
        self.assertEqual(len(ids), 4)

    def test_the_catalog_names_thirteen_streams_ten_internal(self):
        self.assertEqual(len(rf.resolve_streams("all")), 13)
        self.assertEqual(len(rf.resolve_streams(["internal"])), 10)
        self.assertEqual(rf.resolve_streams(["browser"]),
                         ["rs-web_primary", "rs-web_technical",
                          "rs-web_field"])
        roles = {s["role"] for s in rf.STREAMS}
        self.assertEqual(len(roles), 13, "one role per stream")

    def test_a_malformed_request_is_refused_as_a_decision(self):
        for bad in (_request(question=""), _request(subquestions=[]),
                    _request(streams=["nowhere"]),
                    _request(question_key="Not A Key")):
            with self.assertRaises(OrchestrationDecisionError):
                validate_orchestration_decision(bad)

    def test_the_delegator_is_told_how_to_ask(self):
        self.assertIn("REQUEST_RESEARCH", ORCHESTRATOR_SYSTEM_PROMPT)
        self.assertIn("web_primary", ORCHESTRATOR_SYSTEM_PROMPT)

    def test_a_packet_contract_is_deterministic_per_question_and_stream(self):
        row = _row(_request())
        a = rf.packet_contract(row, "rs-documentation")
        self.assertEqual(a, rf.packet_contract(row, "rs-documentation"))
        self.assertNotEqual(a, rf.packet_contract(row, "rs-history"))
        self.assertIn("rq_test:q1", a)
        web = rf.packet_contract(row, "rs-web_field")
        self.assertIn("never a local path", web)
        self.assertNotIn("never a local path", a)


class ProfileTests(unittest.TestCase):
    """A profile says what exists and how to query it; a browser stream's
    names nothing of this machine."""

    CATALOG = {"repositories": [{"name": "autobot", "path": "C:/repo",
                                 "head": "abc"}],
               "query_recipes": [{"recipe_id": "objective", "version": 1,
                                  "purpose": "find objective"}],
               "available_clis": [{"name": "python", "path": "C:/py.exe"}],
               "running_code": {"commit": "abc", "tree": "def"}}
    SNAPSHOT = {"copies": [{"database": "intelligence.db",
                            "path": "C:/snap/intelligence.db",
                            "sha256": "sha256:00"}],
                "taken_from_utc": "t", "taken_until_utc": "t", "lease": "x"}

    def test_an_internal_profile_names_its_resources(self):
        payload = rf.profile_payload("rs-state", "rc_x", self.CATALOG,
                                     "snap_1")
        text = rf.render_profile(payload, self.CATALOG,
                                 self.SNAPSHOT).decode("utf-8")
        for part in ("C:/snap/intelligence.db", "find objective", "abc",
                     "research_query.py"):
            self.assertIn(part, text)

    def test_a_browser_profile_names_nothing_local(self):
        payload = rf.profile_payload("rs-web_field", "rc_x", self.CATALOG,
                                     "snap_1")
        text = rf.render_profile(payload, self.CATALOG,
                                 self.SNAPSHOT).decode("utf-8")
        self.assertNotIn("C:/", text)
        self.assertIn("EXTERNAL evidence", text)

    def test_the_same_inputs_are_the_same_profile(self):
        a = rf.profile_payload("rs-source", "rc_x", self.CATALOG, "snap_1")
        b = rf.profile_payload("rs-source", "rc_x", dict(self.CATALOG),
                               "snap_1")
        self.assertEqual(rf.profile_id_of(a), rf.profile_id_of(b))
        c = rf.profile_payload("rs-source", "rc_x", self.CATALOG, "snap_2")
        self.assertNotEqual(rf.profile_id_of(a), rf.profile_id_of(c))


class PacketTests(unittest.TestCase):
    """A packet is parsed from the claims block the research verifier reads
    and the packet block; each reference is grounded against its source."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name) / "repo"
        self.sha_old, self.sha_new = support.init_git_repo(self.repo)
        self.row = _row(_request())
        self.ctx = {"repo_path": str(self.repo), "now":
                    "2026-12-04T12:00:00Z"}

    def tearDown(self):
        self.tmp.cleanup()

    def _ground(self, evidence):
        packet, _ = rf.parse_packet(_packet_text(
            "rq_test", [("q1", rf.SUPPORTS, "it is there", ["e1"])],
            [evidence]), self.row, "rs-source")
        return rf.ground_packet(packet, self.ctx)[0]

    def test_a_quote_at_its_locator_is_valid(self):
        g = self._ground(_source("e1", self.sha_new,
                                 "docs/architecture/chapter1/two.txt", "L1",
                                 "two"))
        self.assertEqual((g["result"], g["quality"]),
                         (rf.VALID, rf.Q_SOURCE))

    def test_a_wrong_quote_is_a_mismatch(self):
        g = self._ground(_source("e1", self.sha_new,
                                 "docs/architecture/chapter1/two.txt", "L1",
                                 "three"))
        self.assertEqual(g["result"], rf.MISMATCH)

    def test_a_missing_artifact_is_missing(self):
        g = self._ground(_source("e1", self.sha_old,
                                 "docs/architecture/chapter1/two.txt", "L1",
                                 "two"))
        self.assertEqual(g["result"], rf.MISSING)

    def test_a_git_reference_names_a_commit_and_what_it_changed(self):
        good = self._ground({"evidence_id": "e1", "surface": rf.GIT,
                             "locator": {"commit": self.sha_new,
                                         "parent": self.sha_old,
                                         "path": "docs/architecture/"
                                                 "chapter1/two.txt"},
                             "quote": "commit B"})
        bad = self._ground({"evidence_id": "e1", "surface": rf.GIT,
                            "locator": {"commit": self.sha_new,
                                        "path": "docs/architecture/"
                                                "chapter1/one.txt"}})
        self.assertEqual((good["result"], bad["result"]),
                         (rf.VALID, rf.MISMATCH))

    def test_web_evidence_keeps_its_provenance_and_is_external(self):
        g = self._ground({"evidence_id": "e1", "surface": rf.WEB,
                          "locator": {"url": "https://example.org/doc",
                                      "title": "Doc", "publisher": "Org",
                                      "published": "2026-01-01",
                                      "retrieved_utc": "2026-12-04T10:00Z",
                                      "category": "primary"},
                          "quote": "the documented behavior"})
        self.assertEqual((g["result"], g["quality"]),
                         (rf.EXTERNAL, rf.Q_WEB_PRIMARY))
        self.assertEqual(g["provenance"]["url"], "https://example.org/doc")
        self.assertTrue(g["excerpt_sha256"].startswith("sha256:"))
        self.assertEqual(g["freshness"]["state"], "FRESH")

    def test_web_evidence_goes_stale(self):
        g = self._ground({"evidence_id": "e1", "surface": rf.WEB,
                          "locator": {"url": "https://example.org/doc",
                                      "retrieved_utc": "2026-09-01T00:00Z"},
                          "quote": "x"})
        self.assertEqual(g["freshness"]["state"], "STALE")

    def test_a_web_reference_without_retrieval_date_is_malformed(self):
        g = self._ground({"evidence_id": "e1", "surface": rf.WEB,
                          "locator": {"url": "https://example.org/doc"},
                          "quote": "x"})
        self.assertEqual(g["result"], rf.MALFORMED)

    def test_two_snapshots_that_disagree_ground_differently(self):
        snaps = {}
        for name, value in (("a", "ACTIVE"), ("b", "COMPLETE")):
            d = Path(self.tmp.name) / name
            d.mkdir()
            db = sqlite3.connect(str(d / "intelligence.db"))
            db.execute("CREATE TABLE objectives (objective_id TEXT, status"
                       " TEXT)")
            db.execute("INSERT INTO objectives VALUES ('o1', ?)", (value,))
            db.commit()
            db.close()
            path = str(d / "intelligence.db")
            snaps["snap_" + name] = {"copies": [{
                "database": "intelligence.db", "path": path,
                "sha256": rf.file_sha256(path)}]}
        self.ctx["snapshots"] = snaps
        results = []
        for sid in ("snap_a", "snap_b"):
            results.append(self._ground({
                "evidence_id": "e1", "surface": rf.DATABASE,
                "locator": {"snapshot_id": sid, "database": "intelligence.db",
                            "table": "objectives",
                            "key": {"objective_id": "o1"},
                            "field": "status"},
                "quote": "ACTIVE"})["result"])
        self.assertEqual(results, [rf.VALID, rf.MISMATCH])

    def test_a_changed_snapshot_copy_grounds_nothing(self):
        d = Path(self.tmp.name) / "c"
        d.mkdir()
        path = str(d / "intelligence.db")
        db = sqlite3.connect(path)
        db.execute("CREATE TABLE objectives (objective_id TEXT, status TEXT)")
        db.commit()
        db.close()
        self.ctx["snapshots"] = {"snap_c": {"copies": [{
            "database": "intelligence.db", "path": path,
            "sha256": "sha256:" + "0" * 64}]}}
        g = self._ground({"evidence_id": "e1", "surface": rf.DATABASE,
                          "locator": {"snapshot_id": "snap_c",
                                      "database": "intelligence.db",
                                      "table": "objectives",
                                      "key": {"objective_id": "o1"},
                                      "field": "status"}, "quote": "x"})
        self.assertEqual(g["result"], rf.MISMATCH)

    def _commit_change(self):
        """A third commit: one.txt changes and two.txt is removed."""
        folder = self.repo / "docs" / "architecture" / "chapter1"
        (folder / "one.txt").write_text("uno\n", encoding="utf-8")
        _git(self.repo, "rm", "-q", "docs/architecture/chapter1/two.txt")
        _git(self.repo, "add", "docs/architecture/chapter1/one.txt")
        _git(self.repo, "commit", "-q", "-m", "commit C")
        return _git(self.repo, "rev-parse", "HEAD")

    def test_a_file_changed_or_removed_since_it_was_cited_is_marked(self):
        sha_later = self._commit_change()
        self.ctx["revision"] = sha_later
        changed = self._ground(_source("e1", self.sha_old,
                                       "docs/architecture/chapter1/one.txt",
                                       "L1", "one"))
        removed = self._ground(_source("e1", self.sha_new,
                                       "docs/architecture/chapter1/two.txt",
                                       "L1", "two"))
        # The quote still holds at the commit it names; what changed is
        # that the file is different now.
        self.assertEqual((changed["result"], changed["freshness"]["state"]),
                         (rf.VALID, "CHANGED_SINCE"))
        self.assertEqual(removed["freshness"]["state"], "REMOVED_SINCE")
        self.ctx["revision"] = self.sha_new
        same = self._ground(_source("e1", self.sha_old,
                                    "docs/architecture/chapter1/one.txt",
                                    "L1", "one"))
        self.assertEqual(same["freshness"]["state"], "CURRENT")
        self.assertTrue(same["freshness"]["blob"])
        # A commit the session's revision does not descend from is not
        # compared: there is no "since" along one line of history.
        later = self._ground(_source("e1", sha_later,
                                     "docs/architecture/chapter1/one.txt",
                                     "L1", "uno"))
        self.assertEqual((later["result"], later["freshness"]["state"]),
                         (rf.VALID, "IMMUTABLE"))
        self.assertTrue(later["freshness"]["blob"])

    def test_a_packet_names_its_problems_and_unknown_subquestions(self):
        packet, problems = rf.parse_packet(
            "no blocks at all", self.row, "rs-source")
        self.assertEqual(packet["responses"], [])
        self.assertEqual(len(problems), 2)
        packet, problems = rf.parse_packet(_packet_text(
            "rq_other", [("q1", rf.SUPPORTS, "x", [])], []), self.row,
            "rs-source")
        self.assertIn("names no subquestion", problems[0])

    def test_completeness_counts_answers_resting_on_grounded_evidence(self):
        packet, _ = rf.parse_packet(_packet_text(
            "rq_test", [("q1", rf.SUPPORTS, "it is there", ["e1"]),
                        ("q2", rf.SUPPORTS, "and so is this", ["e2"])],
            [_source("e1", self.sha_new, "docs/architecture/chapter1/two.txt",
                     "L1", "two"),
             _source("e2", self.sha_new, "docs/architecture/chapter1/two.txt",
                     "L1", "not there")]), self.row, "rs-source")
        grounding = rf.ground_packet(packet, self.ctx)
        done = rf.completeness(packet, self.row, grounding)
        self.assertEqual((done["subquestions"], done["answered"],
                          done["answered_with_grounded_evidence"],
                          done["evidence_grounded"], done["score"]),
                         (2, 2, 1, 1, 0.5))

    def test_the_research_verifier_reads_the_same_claims_block(self):
        from intelligence.production_seed import RESEARCH_CHECK_SCRIPT
        text = _packet_text("rq_test", [("q1", rf.SUPPORTS, "x", ["e1"])],
                            [])
        ns = {"__name__": "check"}
        exec(compile(RESEARCH_CHECK_SCRIPT, "verify.py", "exec"), ns)
        claims, problem = ns["claims_block"](ns["texts_of"](
            text.encode("utf-8")))
        self.assertIsNone(problem)
        self.assertEqual(ns["problems_of"](claims), [])


class CorroborationTests(unittest.TestCase):
    """Agreement counts grounded evidence over distinct surfaces and
    sources, never raw votes; disagreement is kept with its evidence."""

    def setUp(self):
        self.row = _row(_request(streams=["all"]))

    def _view(self, rows, **kw):
        return rf.build_view(self.row, rows, **kw)[1]

    def _support(self, stream, eid, surface, obj, position=rf.SUPPORTS,
                 result=rf.VALID, quality=None, key="q1"):
        return _packet_row(stream, self.row,
                           [(key, position, "%s says so" % stream, [eid])],
                           [{"evidence_id": eid, "surface": surface,
                             "locator": {}, "quote": "q"}],
                           [_g(eid, surface, obj, result, quality)])

    def _q1(self, view):
        return view["subquestions"][0]

    def test_one_stream_is_a_single_stream(self):
        view = self._view([self._support("rs-source", "e1", rf.SOURCE,
                                         "source:a.py")])
        self.assertEqual(self._q1(view)["state"], rf.SINGLE_STREAM)

    def test_the_same_object_from_five_streams_is_not_diverse(self):
        rows = [self._support(s, "e1", rf.DOCUMENT, "document:README.md")
                for s in ("rs-documentation", "rs-history", "rs-source",
                          "rs-tester", "rs-challenge")]
        entry = self._q1(self._view(rows))
        self.assertEqual((entry["state"], len(entry[
            "distinct_source_objects"])), (rf.CORROBORATED, 1))

    def test_different_surfaces_and_sources_are_multi_surface(self):
        rows = [self._support("rs-source", "e1", rf.SOURCE, "source:a.py"),
                self._support("rs-state", "e1", rf.DATABASE, "db:x"),
                self._support("rs-tester", "e1", rf.TEST, "test:t.py")]
        entry = self._q1(self._view(rows))
        self.assertEqual(entry["state"], rf.MULTI_SURFACE_CORROBORATED)
        self.assertEqual(entry["distinct_evidence_surfaces"],
                         [rf.DATABASE, rf.SOURCE, rf.TEST])

    def test_one_stream_against_several_is_contested_and_kept(self):
        rows = [self._support("rs-source", "e1", rf.SOURCE, "source:a.py"),
                self._support("rs-documentation", "e1", rf.DOCUMENT,
                              "document:b.md"),
                self._support("rs-challenge", "e1", rf.TEST, "test:t.py",
                              position=rf.CONTRADICTS)]
        entry = self._q1(self._view(rows))
        self.assertEqual(entry["state"], rf.CONTESTED)
        self.assertEqual(entry["contradicting_streams"], ["rs-challenge"])
        self.assertEqual(entry["dominant"]["position"], rf.SUPPORTS)
        self.assertEqual(entry["contradicting"]["streams"],
                         ["rs-challenge"])

    def test_better_evidence_is_named_when_fewer_streams_hold_it(self):
        rows = [self._support("rs-documentation", "e1", rf.DOCUMENT,
                              "document:a.md"),
                self._support("rs-requirements", "e1", rf.DOCUMENT,
                              "document:b.md"),
                self._support("rs-tester", "e1", rf.TEST, "test:t.py",
                              position=rf.CONTRADICTS)]
        entry = self._q1(self._view(rows))
        self.assertEqual(entry["support_best_quality"], rf.Q_DOCUMENT)
        self.assertEqual(entry["contradiction_best_quality"], rf.Q_TEST)
        self.assertGreater(entry["contradiction_quality_score"], 0)

    def test_ungrounded_support_counts_for_nothing(self):
        rows = [self._support("rs-source", "e1", rf.SOURCE, "source:a.py",
                              result=rf.MISMATCH)]
        entry = self._q1(self._view(rows))
        self.assertEqual(entry["state"], rf.INSUFFICIENT_EVIDENCE)
        self.assertEqual(entry["ungrounded"][0]["stream_id"], "rs-source")

    def test_web_only_support_is_marked_for_local_corroboration(self):
        web = [self._support(s, "e1", rf.WEB, "web:https://e.org/%s" % s,
                             result=rf.EXTERNAL)
               for s in ("rs-web_primary", "rs-web_field")]
        entry = self._q1(self._view(web))
        self.assertTrue(entry["external_only"])
        local = web + [self._support("rs-source", "e1", rf.SOURCE,
                                     "source:a.py")]
        self.assertFalse(self._q1(self._view(local))["external_only"])

    def test_same_model_provenance_is_carried_and_shown(self):
        view = self._view([self._support("rs-source", "e1", rf.SOURCE,
                                         "source:a.py")],
                          shared_model={"model": "gpt-6-luna"})
        text = rf.render_view("cv_x", view)
        self.assertIn("gpt-6-luna", text)
        self.assertIn("not votes", text)

    def test_two_versions_of_one_file_and_a_changed_file_are_flagged(self):
        def row(stream, obj, fresh):
            return _packet_row(stream, self.row,
                               [("q1", rf.SUPPORTS, "%s says so" % stream,
                                 ["e1"])],
                               [{"evidence_id": "e1", "surface": rf.SOURCE,
                                 "locator": {}, "quote": "q"}],
                               [_g("e1", rf.SOURCE, obj, fresh=fresh)])
        view = self._view([
            row("rs-source", "source:a.py",
                {"state": "CURRENT", "blob": "a" * 40}),
            row("rs-tester", "source:a.py",
                {"state": "CURRENT", "blob": "b" * 40}),
            row("rs-history", "source:b.py",
                {"state": "CHANGED_SINCE", "blob": "c" * 40})])
        self.assertEqual(view["versions_differ"], ["source:a.py"])
        self.assertEqual(view["changed_sources"], ["source:b.py"])
        text = rf.render_view("cv_x", view)
        self.assertIn("CHANGED SINCE CITED", text)
        self.assertIn("CITED AT DIFFERENT VERSIONS", text)

    def test_a_restarted_streams_two_packets_count_as_one_stream(self):
        first = self._support("rs-source", "e1", rf.SOURCE, "source:a.py")
        second = dict(self._support("rs-source", "e1", rf.SOURCE,
                                    "source:b.py"),
                      packet_id="rp_rs-source-again")
        entry = self._q1(self._view([first, second]))
        self.assertEqual((entry["state"], entry["supporting_streams"]),
                         (rf.SINGLE_STREAM, ["rs-source"]))

    def test_the_view_is_rebuilt_identically(self):
        rows = [self._support("rs-source", "e1", rf.SOURCE, "source:a.py"),
                self._support("rs-state", "e1", rf.DATABASE, "db:x")]
        first = rf.build_view(self.row, rows)
        second = rf.build_view(self.row, list(reversed(rows)))
        self.assertEqual(first[0], second[0])
        self.assertEqual(rf.digest(first[1]), rf.digest(second[1]))

    def test_the_compact_view_has_its_sections(self):
        rows = [self._support("rs-source", "e1", rf.SOURCE, "source:a.py"),
                self._support("rs-history", "e1", rf.GIT, "git:abc"),
                self._support("rs-web_primary", "e1", rf.WEB,
                              "web:https://e.org", result=rf.EXTERNAL,
                              quality=rf.Q_WEB_PRIMARY)]
        text = rf.render_view("cv_x", self._view(rows))
        for section in ("MULTI-SURFACE CORROBORATED",
                        "CURRENT SOURCE EVIDENCE", "RELEVANT COMMITS",
                        "EXTERNAL PRIMARY EVIDENCE", "Packets"):
            self.assertIn(section, text)


class QueryRecipeTests(unittest.TestCase):
    """The recipes are versioned, standard-library only and read-only."""

    def test_every_recipe_is_listed_with_its_version(self):
        entries = research_query.catalog_entries()
        self.assertGreaterEqual(len(entries), 20)
        self.assertTrue(all(e["version"] >= 1 for e in entries))
        names = {e["recipe_id"] for e in entries}
        for name in ("objective", "run", "node", "sequence", "attempt",
                     "session", "review", "publication-request", "permit",
                     "seat", "demonstration", "requirement", "correction",
                     "source", "history", "introduced", "package",
                     "generation", "resource", "chronology",
                     "known-regression"):
            self.assertIn(name, names)

    def test_the_excerpt_recipe_gives_a_quote_the_grounding_accepts(self):
        """A stream copies the excerpt's locator and quote: it grounds
        VALID, and its line numbers are the file's own."""
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            _sha_old, sha_new = support.init_git_repo(repo)
            folder = repo / "docs" / "notes"
            folder.mkdir(parents=True)
            (folder / "list.md").write_text(
                "# A list\n1. `first` item\n2. **second** item\n3. third\n",
                encoding="utf-8")
            _git(repo, "add", "docs/notes/list.md")
            _git(repo, "commit", "-q", "-m", "a list")
            head = _git(repo, "rev-parse", "HEAD")
            here = os.getcwd()
            os.chdir(str(repo))
            try:
                (row,) = research_query.run_recipe(
                    "excerpt", ["docs/notes/list.md", "2", "3"])
                (missing,) = research_query.run_recipe(
                    "excerpt", ["docs/notes/list.md", "4", "9", head])
            finally:
                os.chdir(here)
            self.assertEqual(row["locator"], {
                "commit": head, "path": "docs/notes/list.md",
                "lines": "L2-L3"})
            self.assertEqual(row["quote"],
                             "1. `first` item\n2. **second** item")
            self.assertEqual(row["numbered"][0], "L2: 1. `first` item")
            self.assertIn("error", missing)
            packet, _ = rf.parse_packet(_packet_text(
                "rq_test", [("q1", rf.SUPPORTS, "it is listed", ["e1"])],
                [{"evidence_id": "e1", "surface": rf.DOCUMENT,
                  "locator": row["locator"], "quote": row["quote"]}]),
                _row(_request()), "rs-documentation")
            (g,) = rf.ground_packet(packet, {"repo_path": str(repo)})
            self.assertEqual(g["result"], rf.VALID)
            del sha_new

    def test_a_database_recipe_reads_the_snapshot_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = sqlite3.connect(os.path.join(tmp, "intelligence.db"))
            db.execute("CREATE TABLE objectives (objective_id TEXT, text"
                       " TEXT, status TEXT, created_utc TEXT, completed_utc"
                       " TEXT)")
            db.execute("INSERT INTO objectives VALUES ('o1', 'map it',"
                       " 'ACTIVE', 't', NULL)")
            db.commit()
            db.close()
            rows = research_query.run_recipe("objective", ["o1"], tmp)
            self.assertEqual(rows[0]["status"], "ACTIVE")
            with self.assertRaises(SystemExit):
                research_query.run_recipe("objective", ["o1"], None)


class ReplayTests(unittest.TestCase):
    """A packet recorded again for the same attempt is the same packet; a
    new attempt of the stream (its session restarted) is a new one."""

    def test_a_replayed_packet_is_recorded_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            plan = PlanStore(os.path.join(tmp, "plan.db"))
            try:
                row = _row(_request())
                packet, _ = rf.parse_packet(_packet_text(
                    "rq_test", [("q1", rf.SUPPORTS, "x", ["e1"])],
                    [_source("e1", "abc", "a.py", "L1", "x")]), row,
                    "rs-source")
                att = {"attempt_id": "at_1", "sequence_id": "sq_1"}
                ids = {rf.record_packet(plan, packet, [], row, None, att,
                                        "asg_1", "s1", {}, now)
                       for now in ("2026-12-04T12:00:00Z",
                                   "2026-12-04T12:05:00Z")}
                self.assertEqual(len(ids), 1)
                self.assertEqual(len(rf.packets(plan, "rq_test")), 1)
                again = rf.record_packet(
                    plan, packet, [], row, None,
                    dict(att, attempt_id="at_2"), "asg_2", "s2", {},
                    "2026-12-04T12:10:00Z")
                self.assertNotIn(again, ids)
                self.assertEqual(len(rf.packets(plan, "rq_test")), 2)
            finally:
                plan.close()


class _ResearchTransport(world._Transport):
    """Scripted sessions; a research stream's result is built from the
    newest research question, so it can name its subquestion ids; and the
    files staged for each call are kept."""

    def __init__(self, plan_of):
        world._Transport.__init__(self)
        self.plan_of = plan_of
        self.staged = {}
        self.answers = {}

    def stage_inputs(self, call_id, files):
        self.staged[call_id] = dict(files)

    def collect(self, call_id):
        role = self.sessions[call_id]["record"]["role"]
        if role in rf.STREAMS_BY_ROLE and role in self.answers:
            row = rf.questions(self.plan_of())[-1]
            answer = self.answers[role]
            if callable(answer):
                answer = answer(row)
            return answer
        return world._Transport.collect(self, call_id)


class _ResearchCase(world._Case):
    """The stuck-units world with the thirteen research streams in the
    catalog, one specialist each."""

    def setUp(self):
        world._Case.setUp(self)
        for stream in rf.STREAMS:
            self.pool.register(rf.CAPABILITY, stream["role"], "fake",
                               handle="research-%s" % stream["name"])
        self.sha_old, self.sha_new = _git(self.repo, "rev-parse",
                                          "main"), _git(self.repo,
                                                        "rev-parse", "HEAD")
        self.transport = _ResearchTransport(lambda: self.plan)

    def _answer(self, role, answers_fn):
        self.transport.answers[role] = lambda row: _result(
            _packet_text(row["question_id"], *answers_fn(row))
            .encode("utf-8"))

    def _good(self, role, position=rf.SUPPORTS, quote="two"):
        self._answer(role, lambda row: (
            [("q1", position, "%s: two.txt holds it" % role, ["e1"]),
             ("q2", rf.INCONCLUSIVE, "not looked at", [])],
            [_source("e1", self.sha_new,
                     "docs/architecture/chapter1/two.txt", "L1", quote)]))

    def _git_answer(self, role):
        self._answer(role, lambda row: (
            [("q1", rf.SUPPORTS, "commit B added two.txt", ["e1"]),
             ("q2", rf.SUPPORTS, "commit B", ["e1"])],
            [{"evidence_id": "e1", "surface": rf.GIT,
              "locator": {"commit": self.sha_new, "parent": self.sha_old,
                          "path": "docs/architecture/chapter1/two.txt"},
              "quote": "commit B"}]))

    def _question(self):
        return rf.questions(self.plan)[-1]


def _retire_stuck(view):
    """Retire a research unit that cannot move."""
    for outcome in view.unit_outcomes:
        if "RETIRE_UNIT" in outcome["permits"]:
            return [{"class": "RETIRE_UNIT", "node_key": outcome["node_key"],
                     "rationale": "the stream failed; the run can do"
                                  " without it"}]
    return []


def _after_research(then=None):
    """Complete the run once every unit is done or retired."""
    def answer(view):
        return (then(view) if then else []) or _complete_when_done(view)
    return answer


class FanOutDrivenTests(_ResearchCase):
    """A question becomes one unit, sequence, attempt, assignment and
    session per stream, staffed with that stream's own specialist."""

    def test_two_streams_two_sessions_one_view_consumed(self):
        self._good("librarian")
        self._git_answer("historian")
        delegator = _Delegator([_request()], _after_research())
        self._drive(delegator, {}, halt=False)
        question = self._question()
        units = rf.units(self.plan, question["question_id"])
        self.assertEqual(sorted(u["stream_id"] for u in units),
                         ["rs-documentation", "rs-history"])
        sequences = [self.plan.authority_binding_for_node(u["node_id"])[
            "sequence_id"] for u in units]
        assignments = [dict(r) for r in self.plan.conn.execute(
            "SELECT * FROM project_assignments WHERE sequence_id IN (?, ?)",
            sequences)]
        self.assertEqual(len({a["call_id"] for a in assignments}), 2)
        handles = {json.loads(r["route"]).get("handle") or r["specialist_id"]
                   for r in self.plan.conn.execute(
                       "SELECT * FROM specialists WHERE specialist_id IN"
                       " (?, ?)", [a["specialist_id"] for a in assignments])}
        self.assertEqual(len(handles), 2)
        packets = rf.packets(self.plan, question["question_id"])
        self.assertEqual(len(packets), 2)
        self.assertTrue(all(p["session_id"] for p in packets))
        view = rf.latest_view(self.plan, question["question_id"])
        entry = view["payload"]["subquestions"][0]
        self.assertEqual(entry["state"], rf.MULTI_SURFACE_CORROBORATED,
                         json.dumps(entry, indent=1)[:2000])
        seen = [v for v in delegator.views if v.research.get("views")]
        self.assertTrue(seen, "the Delegator was shown the view")
        consumed = rf.consumptions(self.plan, question["question_id"])
        self.assertIn("ORCHESTRATOR", {c["consumer"] for c in consumed})
        self.assertEqual(self._run()["status"], "COMPLETED", self._snapshot())

    def test_each_session_gets_its_profile_and_recipes_and_no_terminal(self):
        self._good("librarian")
        self._git_answer("historian")
        self._drive(_Delegator([_request()], _after_research()), {},
                    halt=False)
        staged = [files for files in self.transport.staged.values()
                  if rf.CONTEXT_FILE in files]
        self.assertEqual(len(staged), 2)
        for files in staged:
            self.assertIn(rf.RECIPES_FILE, files)
            self.assertNotIn("TERMINAL.md", files)
        launches = [dict(r) for r in self.plan.conn.execute(
            "SELECT * FROM research_launches")]
        self.assertEqual(len(launches), 2)
        self.assertEqual(len({l["profile_id"] for l in launches}), 2)
        held = [r for r in self.plan.conn.execute(
            "SELECT * FROM codeapi_terminals WHERE holder_attempt IS NOT"
            " NULL").fetchall()] if self.plan.conn.execute(
            "SELECT name FROM sqlite_master WHERE name ="
            " 'codeapi_terminals'").fetchone() else []
        self.assertEqual(held, [])

    def test_the_report_shows_research_beside_the_engineering_budget(self):
        self._good("librarian")
        self._git_answer("historian")
        self._drive(_Delegator([_request()], _after_research()), {},
                    halt=False)
        rep = rf.report(self.plan, self.driver.taskforce.roster,
                        [OBJECTIVE])
        entry = rep["objectives"][OBJECTIVE]
        (q,) = entry["questions"]
        self.assertEqual((q["streams_requested"], q["packets"]), (2, 2))
        self.assertGreaterEqual(q["consumed_by"]["ORCHESTRATOR"], 1)
        self.assertEqual(entry["engineering_budget"]["used"]["contracts"],
                         0)
        self.assertEqual((rep["capacity"]["INTERNAL"]["capacity"],
                          rep["capacity"]["BROWSER"]["capacity"]), (10, 3))
        self.assertEqual(sorted(rep["streams"]),
                         ["rs-documentation", "rs-history"])
        lines = rf.report_lines(rep)
        self.assertTrue(any(line.startswith("Research capacity")
                            for line in lines), lines)
        (past,) = rf.history(self.plan, OBJECTIVE)
        self.assertEqual(past["consumed_by"], ["ORCHESTRATOR"])

    def test_a_unit_planned_after_the_view_is_assessed_with_it(self):
        self._good("librarian")
        self._git_answer("historian")

        def follow(view):
            keys = {n["node_key"] for n in view.nodes}
            if view.research.get("views") and "use-it" not in keys:
                return [world._unit("use-it", "Write down what the research"
                                              " found, with its sources."),
                        world._review_of("use-it-review", "use-it")]
            return []
        self._drive(_Delegator([_request()], _after_research(follow)),
                    {"investigator": [_result()],
                     "reviewer": [world._review()]}, halt=False)
        consumed = rf.consumptions(self.plan)
        self.assertEqual({c["consumer"] for c in consumed},
                         {"ENGINEER", "ORCHESTRATOR"}, self._snapshot())
        engineer = [c for c in consumed if c["consumer"] == "ENGINEER"]
        self.assertTrue(all(c["reasoning_record"].startswith("assessment:")
                            for c in engineer))
        self.assertTrue(self.plan.conn.execute(
            "SELECT 1 FROM meta WHERE key = ?",
            (engineer[0]["reasoning_record"],)).fetchone())

    def test_the_challenge_stream_gets_the_reduced_framing(self):
        row = _row(_request(streams=["challenge", "source"]))
        reduced = rf.profile_payload("rs-challenge", "rc_x", {}, None)
        full = rf.profile_payload("rs-source", "rc_x", {}, None)
        self.assertEqual(reduced["framing"], rf.REDUCED)
        self.assertEqual(reduced["known_environment_behavior"], [])
        self.assertTrue(full["known_environment_behavior"])
        self.assertNotIn("Your method", rf.unit_description(
            dict(row, question_id="rq_t"), "rs-challenge"))

    def test_thirteen_streams_run_at_once(self):
        for stream in rf.STREAMS:
            self._good(stream["role"])
        self._drive(_Delegator([_request(streams=["all"])],
                               _after_research()), {}, halt=False)
        question = self._question()
        self.assertEqual(len(rf.units(self.plan, question["question_id"])),
                         13)
        self.assertEqual(len(rf.packets(self.plan,
                                        question["question_id"])), 13)
        calls = {e["call_id"] for e in self.transport.launch_log}
        self.assertGreaterEqual(len(calls), 13)

    def test_the_same_request_again_is_the_same_question(self):
        self._good("librarian")
        self._git_answer("historian")
        again = lambda view: [_request()] if not rf.packets(
            self.plan, self._question()["question_id"]) else []
        self._drive(_Delegator([_request()], _after_research(again)), {},
                    halt=False)
        self.assertEqual(len(rf.questions(self.plan)), 1)
        applied = self._applied("REQUEST_RESEARCH")
        self.assertIn("EXISTS", {a["status"] for a in applied})


class BudgetDrivenTests(_ResearchCase):
    """Research spends its own budget; the engineering budget is never
    spent on it."""

    def test_research_leaves_the_engineering_budget_untouched(self):
        self._good("librarian")
        self._git_answer("historian")
        self._drive(_Delegator([_request()], _after_research()), {},
                    halt=False, budget={"max_contracts": 1,
                                        "max_attempts": 1})
        used = self.plan.budget_usage(OBJECTIVE)
        self.assertEqual((used["contracts"], used["attempts"]), (0, 0))
        research = rf.budget_usage(self.plan, OBJECTIVE)
        self.assertEqual((research["questions"], research["packets"]),
                         (1, 2))

    def test_an_exhausted_research_budget_refuses_and_engineering_goes_on(
            self):
        self._good("librarian")
        self._git_answer("historian")
        now = instant(self.clock.now())
        second = _request(key="rq2", question="Who calls the rule?")
        plan = [_request(), second, world._unit("map", "Map the rule.")]
        self.transport.scripts = {"investigator": [_result()]}

        def answer(view):
            return _complete_when_done(view)
        delegator = _Delegator(plan, answer)
        original = rf.DEFAULT_BUDGET["max_questions"]
        rf.DEFAULT_BUDGET["max_questions"] = 1
        try:
            self._drive(delegator, {"investigator": [_result()]},
                        halt=False)
        finally:
            rf.DEFAULT_BUDGET["max_questions"] = original
        refused = [a for a in self._applied("REQUEST_RESEARCH")
                   if a["status"] == "REFUSED"]
        self.assertEqual(len(refused), 1)
        self.assertIn("research budget", refused[0]["reason"])
        self.assertIn("map", self._nodes())
        self.assertEqual(self._nodes()["map"]["status"], "COMPLETED")
        del now


def _retry_research(view):
    """RETRY_UNIT for the first stuck research unit that permits it, then
    complete the run once everything is done or retired."""
    for outcome in view.unit_outcomes:
        if "RETRY_UNIT" in outcome["permits"]:
            return [{"class": "RETRY_UNIT", "node_key": outcome["node_key"],
                     "rationale": "the evidence pipeline lost a witness"}]
    return _complete_when_done(view)


class ResearchRetryBudgetTests(_ResearchCase):
    """C39: a research unit's retry is a research attempt. Every sequence a
    research unit has had stays out of the engineering budget, its retry
    spends no repair, and the research budget alone limits it."""

    def _flaky(self, role):
        """The stream's first session lacks its governance witness (its
        attempt halts once the evidence window passes); its retry reports a
        good packet."""
        calls = []

        def answer(row):
            calls.append(row["question_id"])
            if len(calls) == 1:
                return _result(governed=False)
            return _result(_packet_text(
                row["question_id"],
                [("q1", rf.SUPPORTS, "two.txt holds it", ["e1"])],
                [_source("e1", self.sha_new,
                         "docs/architecture/chapter1/two.txt", "L1",
                         "two")]).encode("utf-8"))
        self.transport.answers[role] = answer

    def _retries(self):
        return [a for a in self._applied("RETRY_UNIT")]

    def test_a_retried_stream_spends_no_engineering_budget(self):
        self._flaky("librarian")
        self._git_answer("historian")
        self._drive(_Delegator([_request()], _retry_research), {},
                    budget={"max_contracts": 1, "max_attempts": 1,
                            "max_repairs": 1})
        retries = self._retries()
        self.assertEqual([r["status"] for r in retries], ["APPLIED"],
                         self._snapshot())
        unit = [u for u in rf.units(self.plan, self._question()[
            "question_id"]) if u["stream_id"] == "rs-documentation"][0]
        bindings = self.plan.authority_bindings_for_node(unit["node_id"])
        self.assertEqual(len(bindings), 2, self._snapshot())
        self.assertTrue({b["sequence_id"] for b in bindings}
                        <= rf.research_sequences(self.plan))
        used = self.plan.budget_usage(OBJECTIVE)
        self.assertEqual((used["contracts"], used["attempts"],
                          used["outside_specialists"], used["repairs"]),
                         (0, 0, 0, 0), self._snapshot())
        self.assertEqual(rf.research_attempts_left(
            self.plan, OBJECTIVE, unit["question_id"], unit["stream_id"]),
            rf.DEFAULT_BUDGET["max_research_attempts"] - 2)

    def test_spent_repairs_do_not_stop_a_research_retry(self):
        self._flaky("librarian")
        self._git_answer("historian")
        self._drive(_Delegator([_request()], _retry_research), {},
                    budget={"max_repairs": 0})
        self.assertEqual([r["status"] for r in self._retries()],
                         ["APPLIED"], self._snapshot())

    def test_the_research_budget_limits_a_research_retry(self):
        self._flaky("librarian")
        self._git_answer("historian")
        original = rf.DEFAULT_BUDGET["max_research_attempts"]
        rf.DEFAULT_BUDGET["max_research_attempts"] = 1
        try:
            self._drive(_Delegator([_request()], _after_research(
                _retry_then_retire)), {}, budget={"max_repairs": 5})
        finally:
            rf.DEFAULT_BUDGET["max_research_attempts"] = original
        refused = [r for r in self._retries() if r["status"] == "REFUSED"]
        self.assertTrue(refused, self._snapshot())
        self.assertIn("research budget allows this stream no further",
                      refused[0]["reason"])
        self.assertEqual(self.plan.budget_usage(OBJECTIVE)["repairs"], 0)


def _retry_then_retire(view):
    """RETRY_UNIT a stuck unit once; once that was refused, retire it."""
    refused = {r.get("node_key") for r in view.refusals or []}
    for outcome in view.unit_outcomes:
        if outcome["node_key"] in refused and \
                "RETIRE_UNIT" in outcome["permits"]:
            return [{"class": "RETIRE_UNIT", "node_key": outcome["node_key"],
                     "rationale": "no research attempt is left"}]
        if "RETRY_UNIT" in outcome["permits"]:
            return [{"class": "RETRY_UNIT", "node_key": outcome["node_key"],
                     "rationale": "the evidence pipeline lost a witness"}]
    return []


class UngroundedSubquestionTests(unittest.TestCase):
    """C44: the research checker fails a result any claim of which cites no
    source, so a stream is told to give no claim for a subquestion none of
    its sources speaks to, and a browser stream that a subquestion only
    this machine's records answer is not its own."""

    def test_a_stream_gives_no_claim_without_a_source(self):
        row = _row(_request())
        for stream_id in ("rs-documentation", "rs-web_primary"):
            contract = rf.packet_contract(row, stream_id)
            self.assertIn("fails the whole result when any claim cites no"
                          " source", contract)
            self.assertIn("gets no claim: name it, and why, under unknowns",
                          contract)
            description = rf.unit_description(dict(row, question_id="rq_t"),
                                              stream_id)
            self.assertIn("gets no answer: name it under unknowns",
                          description)
            self.assertNotIn("Answer every subquestion", description)

    def test_a_browser_stream_leaves_local_subquestions_to_the_others(self):
        row = _row(_request())
        web = rf.packet_contract(row, "rs-web_field")
        self.assertIn("is not a web question", web)
        self.assertNotIn("is not a web question",
                         rf.packet_contract(row, "rs-history"))


class _TimedTransport(_ResearchTransport):
    """Records the clock at every session start."""

    def __init__(self, plan_of, clock):
        _ResearchTransport.__init__(self, plan_of)
        self.clock = clock
        self.started = []

    def launch_manifest(self, manifest_address, manifest, *,
                        manifest_bytes=None):
        self.started.append(self.clock.now())
        return _ResearchTransport.launch_manifest(
            self, manifest_address, manifest, manifest_bytes=manifest_bytes)


class StartSpacingTests(_ResearchCase):
    """C43: with [taskforce] start_spacing_seconds, sessions start at least
    that far apart, and the loop waits for the READY work it held back
    instead of ending."""

    def _run_spaced(self, spacing, streams):
        from intelligence import ContinuousDriver
        from intelligence.coordinator import DeterministicCoordinatorPolicy
        self.transport = _TimedTransport(lambda: self.plan, self.clock)
        for stream in rf.STREAMS:
            self._good(stream["role"])
        now = instant(self.clock.now())
        self.plan.add_objective(OBJECTIVE, "Map the authority plane.",
                                "operator", now)
        runner = world._PassRunner()
        runner.sequencer = self.rt.sequencer
        self.driver = ContinuousDriver(
            self.plan, self.rt.registry, self.rt.sequencer, self.rt.store,
            self.env, self.clock, world._Engineer(), self.transport,
            runner, self.pool, self.dir / "autobot.db", repo_path=self.repo,
            repository_context="start spacing test",
            coordinator_policy=DeterministicCoordinatorPolicy(
                mode="ORCHESTRATOR_ELEVATED"),
            orchestrator_policy=_Delegator(
                [_request(streams=list(streams))], _after_research()),
            start_spacing_seconds=spacing)
        return self.driver.run(max_wall_seconds=3600, poll_seconds=15,
                               sleep=lambda s: self.clock.advance(s))

    def test_sessions_start_the_spacing_apart_and_the_run_completes(self):
        closing = self._run_spaced(30, ("documentation", "history",
                                        "source"))
        starts = self.transport.started
        self.assertEqual(len(starts), 3, self._snapshot())
        gaps = [(b - a).total_seconds() for a, b in zip(starts, starts[1:])]
        self.assertTrue(all(g >= 30 for g in gaps), gaps)
        self.assertTrue(closing["stable"], closing.get("timed_out"))
        self.assertEqual(self._run()["status"], "COMPLETED",
                         self._snapshot())
        self.assertEqual(len(rf.packets(self.plan, self._question()[
            "question_id"])), 3)

    def test_without_a_spacing_every_session_starts_in_one_sweep(self):
        self._run_spaced(0, ("documentation", "history", "source"))
        starts = self.transport.started
        self.assertEqual(len(starts), 3)
        self.assertEqual(len(set(starts)), 1, starts)


class PartialFanOutTests(_ResearchCase):
    """A stream that reports nothing usable is visible; the view is built
    from the packets that came, and the run is not held open by research."""

    def test_a_failed_stream_is_missing_and_the_run_completes(self):
        self._good("librarian")
        self.transport.answers["historian"] = dict(
            _result(b"the session gave up"), outcome="failed")
        self._drive(_Delegator([_request()], _after_research(
            _retire_stuck)), {}, halt=True)
        question = self._question()
        self.assertEqual([p["stream_id"] for p in rf.packets(
            self.plan, question["question_id"])], ["rs-documentation"])
        view = rf.latest_view(self.plan, question["question_id"])
        self.assertEqual([m["stream_id"] for m in view["payload"][
            "streams_missing"]], ["rs-history"])
        self.assertEqual(self._run()["status"], "COMPLETED",
                         self._snapshot())

    def test_a_failed_browser_stream_is_missing_and_the_run_completes(self):
        self._good("librarian")
        self.transport.answers["browser_primary"] = dict(
            _result(b"the search found nothing usable"), outcome="failed")
        self._drive(_Delegator([_request(streams=["documentation",
                                                  "web_primary"])],
                               _after_research(_retire_stuck)), {},
                    halt=True)
        question = self._question()
        self.assertEqual([p["stream_id"] for p in rf.packets(
            self.plan, question["question_id"])], ["rs-documentation"])
        view = rf.latest_view(self.plan, question["question_id"])
        self.assertEqual([m["stream_id"] for m in view["payload"][
            "streams_missing"]], ["rs-web_primary"])
        self.assertEqual(self._run()["status"], "COMPLETED",
                         self._snapshot())

    def test_a_malformed_packet_is_kept_with_its_problems(self):
        self.transport.answers["librarian"] = _result(b"no packet here")
        self._git_answer("historian")
        self._drive(_Delegator([_request()], _after_research()), {},
                    halt=True)
        rows = {p["stream_id"]: p for p in rf.packets(
            self.plan, self._question()["question_id"])}
        if "rs-documentation" in rows:
            self.assertTrue(rows["rs-documentation"]["telemetry"][
                "problems"])


class RestartTests(_ResearchCase):
    """A new driver on the same ledgers reads the same question and view."""

    def test_a_restart_rebuilds_the_same_view(self):
        self._good("librarian")
        self._git_answer("historian")
        self._drive(_Delegator([_request()], _after_research()), {},
                    halt=False)
        qid = self._question()["question_id"]
        before = rf.latest_view(self.plan, qid)
        view_id, view, digest = rf.rebuild_view(
            self.plan, self.driver.ro, qid, instant(self.clock.now()))
        self.assertEqual((view_id, digest),
                         (before["view_id"], before["view_digest"]))
        self.assertEqual(len(rf.views(self.plan, qid)),
                         len({v["view_id"] for v in rf.views(self.plan,
                                                             qid)}))


class SnapshotTests(unittest.TestCase):
    """A research snapshot is a frozen copy with its identity; research
    reads it, never the live file."""

    def test_a_snapshot_records_sources_copies_and_bounds(self):
        with tempfile.TemporaryDirectory() as tmp:
            live = os.path.join(tmp, "intelligence.db")
            db = sqlite3.connect(live)
            db.execute("CREATE TABLE t (k TEXT, v TEXT)")
            db.execute("INSERT INTO t VALUES ('a', '1')")
            db.commit()
            db.close()
            plan = PlanStore(os.path.join(tmp, "plan.db"))
            try:
                sid, payload = rf.take_snapshot(
                    plan, {"intelligence.db": live},
                    os.path.join(tmp, "snaps"), "2026-12-04T12:00:00Z")
                self.assertTrue(sid.startswith("snap_"))
                copy = payload["copies"][0]
                self.assertTrue(os.path.isfile(copy["path"]))
                self.assertEqual(rf.file_sha256(copy["path"]),
                                 copy["sha256"])
                self.assertTrue(payload["sources"][0]["stable"])
                db = sqlite3.connect(live)
                db.execute("UPDATE t SET v = '2'")
                db.commit()
                db.close()
                snap_db = sqlite3.connect(copy["path"])
                self.assertEqual(snap_db.execute(
                    "SELECT v FROM t").fetchone()[0], "1")
                snap_db.close()
                self.assertEqual(rf.snapshot(plan, sid)["copies"][0][
                    "sha256"], copy["sha256"])
            finally:
                plan.close()


    def test_a_wal_database_is_copied_as_a_standalone_file(self):
        """The live databases run in WAL mode: the copy holds what is still
        in the -wal file, is a single file, and the recipes read it."""
        with tempfile.TemporaryDirectory() as tmp:
            live = os.path.join(tmp, "intelligence.db")
            writer = sqlite3.connect(live)
            try:
                writer.execute("PRAGMA journal_mode=WAL")
                writer.execute("CREATE TABLE objectives (objective_id TEXT,"
                               " text TEXT, status TEXT, created_utc TEXT,"
                               " completed_utc TEXT)")
                writer.execute("INSERT INTO objectives VALUES ('o1', 'map"
                               " it', 'ACTIVE', 't', NULL)")
                writer.commit()
                self.assertTrue(os.path.exists(live + "-wal"))
                plan = PlanStore(os.path.join(tmp, "plan.db"))
                try:
                    _sid, payload = rf.take_snapshot(
                        plan, {"intelligence.db": live},
                        os.path.join(tmp, "snaps"), "2026-12-04T12:00:00Z")
                finally:
                    plan.close()
            finally:
                writer.close()
            source, copy = payload["sources"][0], payload["copies"][0]
            self.assertTrue(source["stable"])
            self.assertEqual(len(set(source["data_version"])), 1)
            check = sqlite3.connect("file:%s?mode=ro" % copy["path"].replace(
                "\\", "/"), uri=True)
            try:
                self.assertEqual(check.execute(
                    "PRAGMA journal_mode").fetchone()[0], "delete")
            finally:
                check.close()
            rows = research_query.run_recipe(
                "objective", ["o1"], os.path.dirname(copy["path"]))
            self.assertEqual(rows[0]["status"], "ACTIVE")
            self.assertFalse(os.path.exists(copy["path"] + "-wal"))
            self.assertEqual(rf.file_sha256(copy["path"]), copy["sha256"])

    def test_a_missing_database_is_named_and_the_rest_is_copied(self):
        with tempfile.TemporaryDirectory() as tmp:
            live = os.path.join(tmp, "intelligence.db")
            db = sqlite3.connect(live)
            db.execute("CREATE TABLE t (k TEXT)")
            db.commit()
            db.close()
            plan = PlanStore(os.path.join(tmp, "plan.db"))
            try:
                sid, payload = rf.take_snapshot(
                    plan, {"intelligence.db": live,
                           "autobot.db": os.path.join(tmp, "absent.db")},
                    os.path.join(tmp, "snaps"), "2026-12-04T12:00:00Z")
                self.assertEqual([c["database"] for c in payload["copies"]],
                                 ["intelligence.db"])
                self.assertEqual([s["database"] for s in payload["sources"]
                                  if s.get("missing")], ["autobot.db"])
                text = rf.render_profile(
                    rf.profile_payload("rs-state", "rc_x", {}, sid), {},
                    payload).decode("utf-8")
                self.assertIn("autobot.db: not available", text)
            finally:
                plan.close()


class ConfigTests(unittest.TestCase):
    """The repository's configuration names thirteen stream specialists, one
    per research role, and a browser route of its own (phases 3 and 4)."""

    def setUp(self):
        from intelligence.routing import RoutingPolicy
        from intelligence.runtime import _load_config
        self.config = _load_config(Path(__file__).resolve().parents[2])
        self.routing = RoutingPolicy.from_config(self.config["routing"])

    def test_each_stream_has_its_own_specialist_and_route(self):
        offered = {}
        for handle, spec in self.config["specialists"].items():
            for offer in spec.get("offers") or []:
                capability, _sep, role = offer.partition(":")
                if capability == rf.CAPABILITY and role in rf.STREAMS_BY_ROLE:
                    offered.setdefault(role, []).append(
                        (handle, spec.get("route")))
        self.assertEqual(sorted(offered), sorted(rf.STREAMS_BY_ROLE))
        for role, holders in offered.items():
            self.assertEqual(len(holders), 1, role)
            browser = rf.STREAMS_BY_ROLE[role]["kind"] == rf.BROWSER
            self.assertEqual(holders[0][1], "luna-6-max-browser"
                             if browser else None, role)

    def test_only_the_browser_route_searches_the_web(self):
        luna = self.routing.route("luna-6-max")
        web = self.routing.route("luna-6-max-browser")
        self.assertIn('web_search="disabled"', luna["provider_args"])
        self.assertIn('web_search="live"', web["provider_args"])
        self.assertNotIn('web_search="disabled"', web["provider_args"])
        self.assertEqual((web["provider"], web["model"], web["effort"]),
                         (luna["provider"], luna["model"], luna["effort"]))


class RenderTests(unittest.TestCase):
    """The Delegator's prompt carries the research section."""

    def test_the_research_section_is_rendered(self):
        from intelligence.orchestrator import OrchestratorPlanningView
        view = OrchestratorPlanningView(
            objectives=[{"objective_id": "o", "text": "t",
                         "status": "ACTIVE"}], projects=[],
            taskforce_state={},
            research={"views": [{"view_id": "cv_1", "text": "QUESTION rq"}],
                      "capacity": {"INTERNAL": {"capacity": 10, "free": 9},
                                   "BROWSER": {"capacity": 3, "free": 3}},
                      "budget": {"limits": {"max_questions": 3,
                                            "max_packets": 39},
                                 "used": {"questions": 1, "packets": 2}}})
        text = _render_orchestrator_view(view)
        self.assertIn("## Research", text)
        self.assertIn("internal streams: 9 of 10 sessions free", text)
        self.assertIn("QUESTION rq", text)


if __name__ == "__main__":
    unittest.main()
