"""Versioned read-only query recipes for research sessions (work order 7,
phase 6).

This file is staged, byte for byte, into a research session's inputs
(``.autobot/inputs/research_query.py``) and runs there with the standard
library only: the session's own checkout may predate this module. Every
recipe reads; none writes. Database recipes read the frozen research
snapshot (``--snapshot DIR``), never the live databases. Git recipes read
the repository the session runs in.

    <interpreter> research_query.py list
    <interpreter> research_query.py <recipe> [ARGS] --snapshot DIR [--limit N]

Each recipe prints JSON: {"recipe", "version", "args", "rows"}.
"""

import argparse
import json
import os
import sqlite3
import subprocess
import sys

RECIPES_VERSION = "research-recipes/v2"

RECIPES = [
    # (recipe_id, version, surface, purpose, args)
    ("objective", 1, "DATABASE", "find objective: by id or words in its"
     " text", "TEXT"),
    ("run", 1, "DATABASE", "find run: by run id or objective id", "ID"),
    ("node", 1, "DATABASE", "find node: by node id, node key or run id",
     "ID"),
    ("sequence", 1, "DATABASE", "find sequence: by sequence id (state,"
     " record)", "ID"),
    ("attempt", 1, "DATABASE", "find attempt: by attempt id or sequence id",
     "ID"),
    ("session", 1, "DATABASE", "find session: the assignment and execution"
     " of an attempt or sequence", "ID"),
    ("review", 1, "DATABASE", "find review: review verdicts, judgments and"
     " grounding of a sequence or objective", "ID"),
    ("publication-request", 1, "DATABASE", "find publication request: by"
     " sequence id", "ID"),
    ("permit", 1, "DATABASE", "find permit: publication permits and permit"
     " state of a sequence", "ID"),
    ("seat", 1, "DATABASE", "find seat: by seat id, specialist or"
     " capability", "TEXT"),
    ("demonstration", 1, "DATABASE", "find demonstration: by specialist,"
     " capability or sequence", "TEXT"),
    ("finding", 1, "DATABASE", "find findings: by objective, sequence or"
     " words", "TEXT"),
    ("chronology", 1, "RUNTIME", "find runtime chronology: the journal of a"
     " sequence, in order", "ID"),
    ("requirement", 1, "DOCUMENT", "find requirement: a D-TF row at a"
     " revision", "ID [REV]"),
    ("correction", 1, "DOCUMENT", "find correction: a C-n entry of the"
     " correction register at a revision", "ID [REV]"),
    ("source", 1, "SOURCE", "find source implementation: git grep at a"
     " revision", "PATTERN [REV]"),
    ("history", 1, "GIT", "find history for path: commits that changed a"
     " path", "PATH [REV]"),
    ("introduced", 1, "GIT", "find commit introducing behavior: commits"
     " that added or removed a string", "TEXT [REV]"),
    ("package", 1, "VERIFICATION", "find package proving claim: sealed"
     " packages whose documents mention words", "TEXT [REV]"),
    ("generation", 1, "VERIFICATION", "find latest production generation:"
     " the newest scans named in the scan index", "[INDEX]"),
    ("known-regression", 1, "TEST", "find known regression: whether a test"
     " is in a package's known-failure list", "TEXT [REV]"),
    ("resource", 1, "DOCUMENT", "find sister-repository interface: the"
     " research catalog's entries matching words", "TEXT"),
    ("excerpt", 1, "SOURCE", "quote a file exactly: its lines START to END"
     " at a revision, numbered, with the locator and the exact quote to"
     " cite", "PATH START END [REV]"),
]


def _git(*args):
    proc = subprocess.run(["git", "-c", "safe.directory=*"] + list(args),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return proc.returncode, proc.stdout.decode("utf-8", "replace")


def _db(snapshot, name):
    if not snapshot:
        sys.exit("this recipe reads the research snapshot: give --snapshot")
    path = os.path.join(snapshot, name)
    if not os.path.isfile(path):
        sys.exit("no %s in %s" % (name, snapshot))
    db = sqlite3.connect("file:%s?mode=ro" % path.replace("\\", "/"),
                         uri=True)
    db.row_factory = sqlite3.Row
    return db


def _q(db, query, params=(), limit=50):
    try:
        rows = db.execute(query + " LIMIT %d" % int(limit), params).fetchall()
    except sqlite3.Error as exc:
        return [{"error": str(exc)}]
    out = []
    for row in rows:
        item = {}
        for key in row.keys():
            value = row[key]
            if isinstance(value, str) and len(value) > 2000:
                value = value[:2000] + "...(%d chars)" % len(value)
            item[key] = value
        out.append(item)
    return out


def excerpt(path, start, end, rev=None):
    """The exact lines START to END of PATH at REV (default HEAD), numbered,
    with the locator and the quote a packet cites: copied, never retyped,
    so the quote is the file's own text."""
    rev = rev or "HEAD"
    code, full = _git("rev-parse", "--verify", rev + "^{commit}")
    if code != 0:
        return [{"error": "no commit %r" % rev}]
    commit = full.strip()
    code, out = _git("show", "%s:%s" % (commit, path))
    if code != 0:
        return [{"error": "%s is not at %s" % (path, commit[:12])}]
    lines = out.splitlines()
    try:
        first, last = int(start), int(end)
    except (TypeError, ValueError):
        return [{"error": "START and END are line numbers"}]
    if first < 1 or last < first or last > len(lines):
        return [{"error": "lines %s-%s are not there (%d lines)"
                          % (start, end, len(lines))}]
    chosen = lines[first - 1:last]
    return [{"locator": {"commit": commit, "path": path,
                         "lines": "L%d-L%d" % (first, last)},
             "quote": "\n".join(chosen),
             "numbered": ["L%d: %s" % (first + i, text)
                          for i, text in enumerate(chosen)]}]


def run_recipe(recipe, args, snapshot=None, limit=50):
    a = (args + [None, None])
    first, second = a[0], a[1]
    like = "%%%s%%" % (first or "")
    if recipe == "excerpt":
        rest = (list(args) + [None, None, None, None])[:4]
        return excerpt(*rest)
    if recipe == "objective":
        db = _db(snapshot, "intelligence.db")
        return _q(db, "SELECT objective_id, status, created_utc,"
                      " completed_utc, substr(text, 1, 400) AS text FROM"
                      " objectives WHERE objective_id = ? OR text LIKE ?"
                      " ORDER BY created_utc", (first, like), limit)
    if recipe == "run":
        db = _db(snapshot, "intelligence.db")
        return _q(db, "SELECT * FROM orchestration_runs WHERE"
                      " orchestration_id = ? OR objective_id = ? ORDER BY"
                      " created_utc", (first, first), limit)
    if recipe == "node":
        db = _db(snapshot, "intelligence.db")
        return _q(db, "SELECT node_id, orchestration_id, node_key, title,"
                      " status, work_profile, capability,"
                      " organizational_role, created_utc FROM"
                      " orchestration_nodes WHERE node_id = ? OR node_key = ?"
                      " OR orchestration_id = ? ORDER BY created_utc",
                  (first, first, first), limit)
    if recipe == "sequence":
        db = _db(snapshot, "autobot.db")
        return _q(db, "SELECT * FROM sequences WHERE sequence_id = ?",
                  (first,), limit)
    if recipe == "attempt":
        db = _db(snapshot, "autobot.db")
        return _q(db, "SELECT * FROM attempts WHERE attempt_id = ? OR"
                      " sequence_id = ? ORDER BY rowid", (first, first),
                  limit)
    if recipe == "session":
        db = _db(snapshot, "intelligence.db")
        return _q(db, "SELECT * FROM project_assignments WHERE"
                      " sequence_id = ? OR execution LIKE ? ORDER BY"
                      " rowid", (first, like), limit)
    if recipe == "review":
        db = _db(snapshot, "intelligence.db")
        return _q(db, "SELECT assignment_id, sequence_id, specialist_id,"
                      " objective_id, status, execution FROM"
                      " project_assignments WHERE (sequence_id = ? OR"
                      " objective_id = ?) AND execution LIKE '%\"review\"%'"
                      " ORDER BY rowid", (first, first), limit)
    if recipe == "publication-request":
        db = _db(snapshot, "autobot.db")
        return _q(db, "SELECT * FROM publication_requests WHERE"
                      " sequence_id = ? OR request_id = ?", (first, first),
                  limit)
    if recipe == "permit":
        db = _db(snapshot, "autobot.db")
        return (_q(db, "SELECT * FROM publication_permits WHERE"
                       " sequence_id = ?", (first,), limit)
                + _q(db, "SELECT * FROM permit_state WHERE sequence_id = ?",
                     (first,), limit))
    if recipe == "seat":
        db = _db(snapshot, "intelligence.db")
        return _q(db, "SELECT * FROM taskforce_seats WHERE seat_id = ? OR"
                      " specialist_id = ? OR capability = ? ORDER BY"
                      " rowid", (first, first, first), limit)
    if recipe == "demonstration":
        db = _db(snapshot, "intelligence.db")
        return _q(db, "SELECT * FROM capability_demonstrations WHERE"
                      " specialist_id = ? OR capability = ? OR sequence_id"
                      " = ? ORDER BY rowid", (first, first, first), limit)
    if recipe == "finding":
        db = _db(snapshot, "intelligence.db")
        return _q(db, "SELECT finding_id, finding_class, affected_component,"
                      " substr(statement, 1, 400) AS statement,"
                      " significance, admitted_utc FROM findings WHERE"
                      " finding_id = ? OR statement LIKE ? ORDER BY"
                      " admitted_utc", (first, like), limit)
    if recipe == "chronology":
        db = _db(snapshot, "autobot.db")
        return _q(db, "SELECT seq, appended_utc, payload FROM"
                      " transition_journal WHERE payload LIKE ? ORDER BY"
                      " seq", (like,), limit)
    if recipe in ("requirement", "correction", "source", "history",
                  "introduced", "package", "known-regression"):
        rev = second or "HEAD"
        if recipe == "requirement":
            code, out = _git("show", "%s:.verification/requirements/%s.json"
                             % (rev, first))
            return [{"revision": rev, "found": code == 0, "text": out}]
        if recipe == "correction":
            code, out = _git("show", "%s:.verification/corrections/"
                                     "README.md" % rev)
            lines = out.splitlines()
            hits = [i for i, line in enumerate(lines)
                    if line.startswith("#") and first in line]
            return [{"revision": rev, "line": i + 1,
                     "text": "\n".join(lines[i:i + 40])} for i in hits]
        if recipe == "source":
            code, out = _git("grep", "-n", "-I", "-e", first, rev, "--",
                             "src", "tests", "verification")
            return [{"hit": line} for line in out.splitlines()[:limit]]
        if recipe == "history":
            code, out = _git("log", "--format=%H %P %aI %s", "-n",
                             str(limit), rev, "--", first)
            return [{"commit": line} for line in out.splitlines()]
        if recipe == "introduced":
            code, out = _git("log", "--format=%H %aI %s", "-S", first,
                             "-n", str(limit), rev)
            return [{"commit": line} for line in out.splitlines()]
        if recipe == "package":
            code, out = _git("grep", "-l", "-I", "-i", "-e", first, rev,
                             "--", ".verification")
            return [{"document": line} for line in out.splitlines()[:limit]]
        if recipe == "known-regression":
            code, out = _git("grep", "-n", "-e", first, rev, "--",
                             ".verification/*known-failures*.txt")
            return [{"hit": line} for line in out.splitlines()[:limit]]
    if recipe == "generation":
        index = first
        if not index or not os.path.isfile(index):
            return [{"error": "give the scan index path the catalog names"}]
        with open(index, "r", encoding="utf-8", errors="replace") as fh:
            lines = [line for line in fh if line.strip()]
        out = []
        for line in lines[-int(limit):]:
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return out
    if recipe == "resource":
        db = _db(snapshot, "intelligence.db")
        rows = _q(db, "SELECT catalog_id, payload FROM research_catalogs"
                      " ORDER BY created_utc DESC", (), 1)
        if not rows or "payload" not in rows[0]:
            return []
        try:
            catalog = json.loads(rows[0]["payload"])
        except ValueError:
            return []
        hits = []
        for key in ("repositories", "known_interfaces", "available_clis",
                    "documentation_roots"):
            for entry in catalog.get(key) or []:
                if (first or "").lower() in json.dumps(entry).lower():
                    hits.append({"kind": key, "entry": entry})
        return hits[:limit]
    return [{"error": "unknown recipe %r" % recipe}]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("recipe")
    parser.add_argument("args", nargs="*")
    parser.add_argument("--snapshot", default=None)
    parser.add_argument("--limit", type=int, default=50)
    opts = parser.parse_args(argv)
    if opts.recipe == "list":
        print(json.dumps({"version": RECIPES_VERSION, "recipes": [
            {"recipe_id": r[0], "version": r[1], "surface": r[2],
             "purpose": r[3], "args": r[4]} for r in RECIPES]}, indent=1))
        return 0
    rows = run_recipe(opts.recipe, opts.args, opts.snapshot, opts.limit)
    version = {r[0]: r[1] for r in RECIPES}.get(opts.recipe)
    print(json.dumps({"recipe": opts.recipe, "version": version,
                      "args": opts.args, "rows": rows}, indent=1,
                     default=str))
    return 0


def catalog_entries():
    """The recipe inventory as the research catalog records it."""
    return [{"recipe_id": r[0], "version": r[1], "surface": r[2],
             "purpose": r[3], "args": r[4], "set": RECIPES_VERSION}
            for r in RECIPES]


if __name__ == "__main__":
    sys.exit(main())
