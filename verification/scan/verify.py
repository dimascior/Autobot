"""Verification scan: the verifier (scan design phase 1, 2026-11-29).

A second implementation, on purpose. It imports nothing of Autobot and
nothing of extract.py. It works from the sources a scan names: the snapshot
copies, the content store, the worktrees still on disk, the gate's evidence
folder and git. From them it re-derives, by its own reading, every fact the
scan's facts/ state, and compares the two. A fact that differs is a failure
with a reason code. Then:

- it runs the check catalog over every session, unit, decision and
  reasoning record;
- it computes each requirement file's row (mechanism, production evidence
  by era, independent proof);
- with --previous, it compares the scan with the one before it
  (continuity);
- with --matrix, it plants one fault at a time into a copy of the facts,
  and each must be caught for its reason.

It writes verdicts/, summary.txt and the manifest, and appends a line to the
scans' index.

    python verification/scan/verify.py --scan <scan folder>
        --repo C:/Users/dimas/swarm-coordinator
        [--previous <scan folder>] [--matrix] [--run-tests]
"""

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
from datetime import datetime, timezone
from urllib.request import pathname2url

# v3 (B27): the route's developer instructions are re-derived for each
# session and checked against its transcript (ROUTE_INSTRUCTIONS).
# v4 (D-TF-80): launches.json re-derived; LAUNCH_IDENTITY; the generation's
# data root, launch, configuration and requirement set checked; the
# requirement files read in the checkout the scan names for them.
# v5 (D-TF-81): environment.json re-derived; ENVIRONMENT_EVIDENCE and
# ENVIRONMENT_DIAGNOSIS.
# v7 (work order 2026-12-02): realization.json re-derived; the readings
# OBJECTIVE_REALIZATION to OBJECTIVE_RELATION.
VERIFIER_ID = "scan-verifier/v9"
DATABASES = ("intelligence.db", "autobot.db")
# A generation's bounds, read independently of the extractor (B26): the
# same tables, MAX(rowid) and COUNT(*), and the authority journal head.
GENERATION_TABLES = {
    "autobot.db": ("transition_journal", "records", "sequences", "attempts",
                   "attempt_receipts", "attempt_verifications",
                   "attempt_artifacts", "instance_lease"),
    "intelligence.db": ("objectives", "proposals", "findings",
                        "workforce_events", "planning_events", "cycles",
                        "orchestration_runs", "orchestration_nodes",
                        "orchestration_authority_bindings",
                        "orchestration_reasoning", "project_assignments",
                        "driver_lease"),
}
ACCEPTING_RULES = ("t-s14", "t-s20")
CONTRACT_KINDS = ("CREATE_TASK", "INVESTIGATE", "REQUEST_REVIEW")
SHELL_TOOLS = ("Bash", "PowerShell", "shell", "exec_command",
               "shell_command", "local_shell")
REFUSAL_WORDS = ("GATE REQUIRED", "GATE REJECTED")
JUDGMENT_WORDS = ("ACCEPT", "ACCEPT_WITH_NOTES", "REJECT")
JUDGMENT_LINE = re.compile(
    r"^[\s*`>]*AUTOBOT_REVIEW_JUDGMENT\s*:(.*?)[\s*`>]*$")
EXAMINED_LINE = re.compile(r"^[\s*`>]*AUTOBOT_REVIEW\s*:(.*?)[\s*`>]*$")
TERMINAL_LINE = re.compile(r"^[\s*`>]*AUTOBOT_TERMINAL\s*:(.*?)[\s*`>]*$")
JOURNAL_DOMAIN = b"autobot/journal/transition/v1\n"
ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"
PART_BYTES = 16000
ORDINALS = ("first", "second", "third", "fourth", "fifth", "sixth",
            "seventh", "eighth", "ninth", "tenth")
PARTS_SENTENCE = re.compile(
    r"At (\d+) bytes and (\d+) lines it is longer than one tool output"
    r" shows, so it is also here in (\d+) parts: read (\S+)\.md to (\S+)\.md"
    r" in order")
FROZEN_PATHS = ("src/autobot/", "src/contract_library/")
STRICT_TABLES = {
    "autobot.db": ("records", "objects", "declarations", "transition_journal",
                   "attempt_witnesses", "attempt_artifacts",
                   "attempt_verifications", "attempt_receipts",
                   "released_edges", "attempt_attestations",
                   "attempt_environments", "attempt_candidates",
                   "duplicate_admissions"),
    "intelligence.db": ("coordinator_decisions", "capability_demonstrations",
                        "retention_decisions", "seat_history",
                        # PROP-36 (D-TF-78): append-only by construction.
                        "work_part_events", "decomposition_projections",
                        # D-TF-80, D-TF-81: INSERT OR IGNORE only.
                        "launch_identities", "environment_evidence",
                        # Work order 2026-12-02: INSERT OR IGNORE only.
                        "coordinator_inputs", "admission_findings",
                        "planning_design_inputs", "finding_ownership",
                        "finding_stimuli", "objective_relations",
                        # Work order 5: append-only by construction.
                        "standing_receipts", "objective_recurrences")}
SET_ONCE = {
    ("intelligence.db", "findings"): ("consumed_in_cycle",),
    ("intelligence.db", "planning_events"): ("consumed_in_cycle",),
    ("intelligence.db", "workforce_events"): ("consumed_in_cycle",),
    ("intelligence.db", "orchestration_reasoning"): ("application_results",),
    # Work order 2026-12-02: a unit's disposition is written once
    # (design.record_unit_disposition updates only a NULL row).
    ("intelligence.db", "engineering_unit_assessments"): (
        "proposal_id", "proposal_status"),
}
# What a frozen contract (and each of its roles) never names: who executes
# it and on what (proposals.ROUTING_FIELDS, SPECIALIST_FIELDS).
EXECUTION_IDENTITY_KEYS = ("provider", "model", "specialist",
                           "specialist_id", "specialist_handle", "handle",
                           "seat_id", "staffing")
FACT_DOCS = ("scan.json", "objectives.json", "sequences.json",
             "sessions.json", "staging.json", "reviews.json",
             "orchestration.json", "reasoning.json", "journal.json",
             "continuity.json", "objects.json")
# Fact documents a scan from before their mechanism does not have: missing
# is a failure only when the snapshot holds what they would state.
OPTIONAL_DOCS = ("parts.json", "launches.json", "environment.json",
                 "mail.json", "realization.json", "publication.json",
                 "engineering.json", "self_update.json", "changes.json",
                 "seats.json", "authority.json", "research.json")
VERDICTS =("PASS", "FAIL", "OPEN", "NOT_APPLICABLE")


# ------------------------------------------------------------------ basics

def digest(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def canon(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False)


def row_hash(row):
    return digest(canon(row).encode("utf-8"))


def read_json(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))


def write_json(path, doc):
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh, sort_keys=True, indent=1, ensure_ascii=False)
        fh.write("\n")


def parse(text, default=None):
    if not text:
        return default
    try:
        value = json.loads(text)
    except (TypeError, ValueError):
        return default
    return default if value is None else value


def hash_path(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return "sha256:" + h.hexdigest()


def utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def to_utc(stamp):
    return datetime.fromisoformat(stamp.strip()).astimezone(
        timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def git_out(repo, *args, binary=False):
    done = subprocess.run(
        ["git", "-c", "safe.directory=" + repo.replace("\\", "/"), "-C",
         repo] + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if done.returncode != 0:
        return None
    return done.stdout if binary else done.stdout.decode("utf-8", "replace")


def addr(value):
    value = str(value or "")
    return value if value.startswith("sha256:") else "sha256:" + value


def entry_hash(payload_text, previous):
    body = '{"payload":' + payload_text
    if previous is not None:
        body += ',"previous":' + json.dumps(previous)
    return digest(JOURNAL_DOMAIN + (body + "}").encode("utf-8"))


def status_of(flags):
    flags = [f for f in flags if f is not None]
    if not flags:
        return "OPEN"
    return "PASS" if all(flags) else "FAIL"


class Failures:
    def __init__(self):
        self.items = []

    def add(self, code, where, detail=""):
        self.items.append({"code": code, "where": where,
                           "detail": str(detail)[:400]})

    def codes(self):
        return sorted({f["code"] for f in self.items})


def diff(stated, derived, path, out, limit=12):
    """The paths at which two JSON values differ, at most ``limit``."""
    if len(out) >= limit:
        return
    if isinstance(stated, dict) and isinstance(derived, dict):
        for k in sorted(set(stated) | set(derived)):
            if k not in stated or k not in derived:
                out.append("%s.%s: present on one side only" % (path, k))
            else:
                diff(stated[k], derived[k], "%s.%s" % (path, k), out, limit)
    elif isinstance(stated, list) and isinstance(derived, list):
        if len(stated) != len(derived):
            out.append("%s: %d items stated, %d re-derived" % (
                path, len(stated), len(derived)))
        for i, (a, b) in enumerate(zip(stated, derived)):
            diff(a, b, "%s[%d]" % (path, i), out, limit)
    elif canon(stated) != canon(derived):
        out.append("%s: stated %s, re-derived %s" % (
            path, canon(stated)[:120], canon(derived)[:120]))


# ---------------------------------------------------- external sources

class Snapshot:
    def __init__(self, path):
        self.path = path
        self.conn = sqlite3.connect(
            "file:" + pathname2url(os.path.abspath(path)) +
            "?mode=ro&immutable=1", uri=True)
        self.conn.row_factory = sqlite3.Row
        self.pk_cache = {}

    def rows(self, sql, args=()):
        try:
            found = self.conn.execute(sql, args).fetchall()
        except sqlite3.OperationalError as exc:
            # Only a table that is not there reads as nothing; a column that
            # is not there is a wrong query, and stops the verifier.
            if "no such table" not in str(exc):
                raise
            return []
        out = []
        for r in found:
            row = {}
            for k in r.keys():
                v = r[k]
                if isinstance(v, (bytes, bytearray, memoryview)):
                    v = {"$bytes_hex": bytes(v).hex()}
                row[k] = v
            out.append(row)
        return out

    def one(self, sql, args=()):
        found = self.rows(sql, args)
        return found[0] if found else None

    def pk(self, table):
        if table not in self.pk_cache:
            info = self.conn.execute(
                "PRAGMA table_info(%s)" % table).fetchall()
            self.pk_cache[table] = [n for _, n in sorted(
                (r["pk"], r["name"]) for r in info if r["pk"])]
        return self.pk_cache[table]

    def ref(self, database, table, row):
        return {"database": database, "table": table,
                "primary_key": {c: row.get(c) for c in self.pk(table)},
                "row_sha256": row_hash(row)}

    def by_key(self, table, key):
        if not re.match(r"^[a-z_]+$", table) or not key or not all(
                re.match(r"^[a-z_]+$", k) for k in key):
            return None
        names = sorted(key)
        return self.one("SELECT * FROM %s WHERE %s" % (
            table, " AND ".join("%s = ?" % k for k in names)),
            tuple(key[k] for k in names))


class Store:
    def __init__(self, root):
        self.root = root
        self.cache = {}
        self.read_set = set()

    def get(self, address):
        if not address:
            return None
        address = addr(address)
        self.read_set.add(address)
        if address in self.cache:
            return self.cache[address]
        hexpart = address[7:]
        path = os.path.join(self.root, "objects", hexpart[:2], hexpart)
        data = None
        if os.path.isfile(path):
            with open(path, "rb") as fh:
                data = fh.read()
            if digest(data) != address:
                data = None
        self.cache[address] = data
        return data


# --------------------------------------------------- the verifier's reading

def byte_lines(data):
    at = 0
    for number, raw in enumerate(data.split(b"\n"), 1):
        yield number, at, raw
        at += len(raw) + 1


def judgment_of(text):
    values = [m.group(1).strip().strip("*`.").strip().upper()
              for m in (JUDGMENT_LINE.match(l) for l in text.splitlines())
              if m]
    if not values or len(set(values)) != 1 or values[0] not in \
            JUDGMENT_WORDS:
        return None
    return values[0]


def examined_of(text):
    values = [m.group(1).strip().strip("*`.").strip().upper()
              for m in (EXAMINED_LINE.match(l) for l in text.splitlines())
              if m]
    if not values or len(set(values)) != 1 or values[0] not in (
            "EXAMINED", "NOT_EXAMINED"):
        return None
    return values[0]


def terminal_of(text):
    values = []
    for line in text.splitlines():
        m = TERMINAL_LINE.match(line)
        if not m:
            continue
        parts = [p.strip("`*.,") for p in m.group(1).split()]
        if len(parts) == 2 and parts[0].isdigit() and \
                0 < int(parts[0]) < 65536 and \
                re.match(r"^t[0-9a-z]{4,32}$", parts[1]):
            values.append([int(parts[0]), parts[1]])
        else:
            values.append(None)
    if not values or None in values or len(set(map(tuple, values))) != 1:
        return None
    return values[0]


def fold_text(text):
    return re.sub(r"\s+", " ", re.sub(r"[^\x00-\x7f]", "", text)).strip()


def lines_for(data):
    out = set()
    for line in data.decode("utf-8", "replace").splitlines():
        line = fold_text(line)
        if len(line) >= 12:
            out.add(line)
    return sorted(out)


def text_of(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(text_of(v) for v in value)
    if isinstance(value, dict):
        for key in ("text", "output", "content", "stdout"):
            if key in value:
                return text_of(value[key])
    return ""


def flat(text):
    return re.sub(r"\\+", lambda m: "\\", text)


def terminal_paths(text):
    text = flat(text)
    out = set()
    low = text.lower()
    at = low.find("terminal.md")
    while at >= 0:
        start = at
        while start > 0 and text[start - 1] not in " \t\r\n'\"`(){}[],;|<>":
            start -= 1
        out.add(text[start:at + len("terminal.md")])
        at = low.find("terminal.md", at + 1)
    return sorted(out)


def under(path, cwd):
    p = path.replace("/", "\\")
    if "\\" not in p:
        return False
    if not re.match(r"^[A-Za-z]:\\", p):
        return True
    base = cwd.replace("/", "\\").rstrip("\\").lower() + "\\"
    return bool(cwd) and p.lower().startswith(base)


def read_transcript(data):
    """The verifier's own reading of a session transcript: its metadata,
    tool calls (with names), outputs by call id, and every event in order
    (calls, outputs, the commands the harness ran)."""
    meta, calls, results, events = None, [], {}, []
    for number, offset, raw in byte_lines(data):
        try:
            item = json.loads(raw.decode("utf-8"))
        except ValueError:
            continue
        if not isinstance(item, dict):
            continue
        pos = [number, digest(raw)]
        body = item.get("payload")
        body = body if isinstance(body, dict) else {}
        if meta is None:
            if item.get("type") == "session_meta":
                meta = {"format": "codex-rollout",
                        "session_id": body.get("id") or
                        body.get("session_id"), "cwd": body.get("cwd")}
            elif item.get("sessionId") and item.get("cwd"):
                meta = {"format": "claude-session",
                        "session_id": item["sessionId"], "cwd": item["cwd"]}
        kind = body.get("type")
        if kind in ("custom_tool_call", "function_call", "local_shell_call"):
            source = body["input"] if "input" in body else \
                body.get("arguments") if "arguments" in body else \
                body.get("action")
            calls.append((pos, body.get("call_id"), body.get("name") or (
                "local_shell" if kind == "local_shell_call" else None),
                text_of(source)))
            events.append(("call", pos, calls[-1][3]))
        elif kind in ("custom_tool_call_output", "function_call_output",
                      "local_shell_call_output"):
            results[body.get("call_id")] = (pos, text_of(body.get("output")))
            events.append(("output", pos, results[body.get("call_id")][1]))
        elif kind in ("exec_command_end", "item_completed"):
            run = body if kind == "exec_command_end" else body.get("item")
            if isinstance(run, dict) and (
                    kind == "exec_command_end" or
                    run.get("type") == "CommandExecution"):
                command = run.get("command")
                events.append(("exec", pos, text_of(run.get("stdout")) or
                               text_of(run.get("aggregated_output")),
                               " ".join(str(c) for c in command)
                               if isinstance(command, list)
                               else text_of(command),
                               run.get("id") or run.get("call_id")))
        msg = item.get("message")
        if isinstance(msg, dict) and isinstance(msg.get("content"), list):
            for part in msg["content"]:
                if not isinstance(part, dict):
                    continue
                if part.get("type") == "tool_use":
                    calls.append((pos, part.get("id"), part.get("name"),
                                  json.dumps(part.get("input"),
                                             ensure_ascii=False)))
                    events.append(("call", pos, calls[-1][3]))
                elif part.get("type") == "tool_result":
                    results[part.get("tool_use_id")] = (
                        pos, text_of(part.get("content")))
                    events.append(("output", pos, results[
                        part.get("tool_use_id")][1]))
    return meta, calls, results, events


def terminal_claim(terminal):
    """TERMINAL_CLAIM for one session's terminal facts, as (verdict, the
    replacement or None). The session reported the terminal it was lent
    (PASS), another one (FAIL), or none yet (OPEN).

    A session that addressed the terminal lent to it and then reports one it
    created itself took the contract's fallback ("the lent one is busy or
    gone"): it made one and said so, and the runtime retires the lent one on
    that report (terminals.report). The claim does not apply to it. The scan
    cannot tell whether the replacement was needed (one of the B26
    production run's three was of a terminal that still worked), so such a
    session is neither passed nor failed: it is counted and named beside the
    row.

    A session that never addressed its lent terminal replaced nothing: it
    could not know that terminal busy or gone, it did not find it. That is
    the defect D-TF-69 and D-TF-71 were written against (ten sessions made
    a terminal of their own and reported it), and it fails as before."""
    result = terminal.get("result")
    reported = terminal.get("reported") or []
    own = {c[0] for c in terminal.get("created") or []}
    used = terminal.get("lent_calls") or 0
    if result == "MISMATCH" and used and len(reported) > 1 \
            and reported[1] in own:
        return "NOT_APPLICABLE", {"lent": terminal.get("lent"),
                                  "reported": reported, "lent_calls": used}
    return {"MATCH": "PASS", "MISMATCH": "FAIL",
            "OPEN": "OPEN"}.get(result, "NOT_APPLICABLE"), None


def terminal_used(terminal):
    """Whether a session used a terminal at all (correction C11): it read a
    TERMINAL.md (a probe), addressed the terminal lent to it, created one of
    its own, or reported one. A lent session that did none of these never
    looked for the lent terminal's note, so where it would have looked is
    not in its record. One that did any of them is judged on the exact path:
    a session that made a terminal of its own without reading the note is
    the defect D-TF-69 and D-TF-71 were written against."""
    return bool(terminal.get("probes") or terminal.get("lent_calls") or
                terminal.get("created") or terminal.get("reported"))


def terminal_exact_path(terminal, readable, cwd):
    """TERMINAL_EXACT_PATH for one session, as (verdict, notes): whether a
    session lent a terminal read the lent terminal's note at its exact path,
    .autobot/inputs/TERMINAL.md under the directory it started in.

    NOT_APPLICABLE when nothing was lent, and (work order 5, section 16,
    correction C11) when the session was lent one and used no terminal at
    all (``terminal_used``): its record holds no place it looked for the
    note, so it is named beside the row (notes ``terminal_unused``). OPEN
    when the transcript cannot be read."""
    if not terminal["lent"]:
        return "NOT_APPLICABLE", {}
    if not readable:
        return "OPEN", {}
    if not terminal_used(terminal):
        return "NOT_APPLICABLE", {"terminal_unused": {
            "lent": terminal["lent"]}}
    probed = sorted({p for pr in terminal["probes"] for p in pr[2]})
    exact = any(p.replace("/", "\\").lower().endswith(
        ".autobot\\inputs\\terminal.md") and under(p, cwd or "")
        for p in probed)
    return ("PASS" if exact else "FAIL"), {"terminal": {
        "lent": terminal["lent"], "reported": terminal["reported"],
        "probed": probed}}


def terminals_created(events):
    created, pending = [], False
    for event in events:
        kind, pos, text = event[0], event[1], event[2]
        if kind == "call":
            if "/term/create" in flat(text):
                pending = True
            continue
        if kind == "exec" and "/term/create" not in flat(event[3]):
            continue
        if kind == "output" and not pending:
            continue
        m = re.search(r"(?m)^\s*id\s*:\s*(t[0-9a-z]{4,32})\s*\r?\n\s*"
                      r"shell\s*:", text) or re.search(
            r'"id"\s*:\s*"(t[0-9a-z]{4,32})"\s*,\s*"shell"\s*:', text)
        if not m:
            continue
        pending = False
        if m.group(1) not in [c[0] for c in created]:
            created.append([m.group(1), pos[0], pos[1]])
    return created


# The route's developer instructions (B27), read the verifier's own way.
# The route recorded with an assignment stages them as one configuration
# argument, their braced names unfilled; a Codex session's rollout holds what
# it was given as developer messages.
ROUTE_TEXT_KEY = "developer_instructions"
BRACED_NAME = re.compile(r"\{[A-Za-z0-9_\-]+\}")
# The check's verdict for each result a session's fact can state; a route
# that stages nothing (NOT_STAGED) is not judged.
ROUTE_VERDICTS = {"DELIVERED": "PASS", "MISSING": "FAIL", "MISFILLED": "FAIL",
                  "UNREADABLE": "OPEN", "UNPARSED": "OPEN"}


def developer_texts(data):
    """[line number, line hash, the text of each content part] of each
    developer message in a Codex rollout, in order. One such message
    carries several parts; the configured instructions are one of them."""
    out = []
    for number, _at, raw in byte_lines(data):
        try:
            item = json.loads(raw.decode("utf-8"))
        except ValueError:
            continue
        if not isinstance(item, dict) or item.get("type") != "response_item":
            continue
        body = item.get("payload")
        if not isinstance(body, dict):
            continue
        if body.get("type") == "message" and body.get("role") == "developer":
            said = body.get("content")
            if not isinstance(said, list):
                said = [said]
            out.append([number, digest(raw), [text_of(p) for p in said]])
    return out


def route_text(ex):
    """From the route an assignment recorded: its name, whether it stages
    developer instructions, and their text (None when the argument is not
    one string)."""
    route = ex.get("route")
    if not isinstance(route, dict):
        route = {}
    args = route.get("provider_args")
    if not isinstance(args, list):
        args = []
    staged, value = False, None
    for at in range(1, len(args)):
        if args[at - 1] not in ("-c", "--config") or \
                not isinstance(args[at], str):
            continue
        key, _eq, rest = args[at].partition("=")
        if key.strip() == ROUTE_TEXT_KEY:
            staged, value = True, parse(rest.strip())
    return route.get("name"), staged, value if isinstance(value, str) \
        else None


def as_filled(template, text):
    """Whether ``text`` is ``template`` with every braced name replaced by
    one line of text, the same replacement wherever a name stands; and by
    what. None when it is not, and when a braced name is still there."""
    names, parts, at = {}, [], 0
    for m in BRACED_NAME.finditer(template):
        parts.append(re.escape(template[at:m.start()]))
        if m.group(0) in names:
            parts.append("(?P=" + names[m.group(0)] + ")")
        else:
            names[m.group(0)] = "g%d" % len(names)
            parts.append("(?P<" + names[m.group(0)] + ">[^\\r\\n]+?)")
        at = m.end()
    parts.append(re.escape(template[at:]))
    found = re.fullmatch("".join(parts), text)
    if found is None:
        return None
    values = dict((name, found.group(group)) for name, group in names.items())
    for value in values.values():
        if BRACED_NAME.fullmatch(value):
            return None
    return values


def one_folder(a, b):
    return a.replace("/", "\\").rstrip("\\").lower() == \
        b.replace("/", "\\").rstrip("\\").lower()


def route_instructions(ex, data, cwd):
    """One session's instructions fact, derived here: what its route staged
    and which developer messages of its transcript are that text filled."""
    name, staged, text = route_text(ex)
    messages = developer_texts(data) if data else []
    out = {"route": name, "staged": None, "placeholders": [],
           "developer_messages": len(messages), "delivered": [],
           "fills": None, "result": None}
    if not staged:
        out["result"] = "NOT_STAGED"
    elif text is None:
        out["result"] = "UNPARSED"
    else:
        out["staged"] = [digest(text.encode("utf-8", "replace")), len(text)]
        out["placeholders"] = sorted(set(BRACED_NAME.findall(text)))
        if data is None:
            out["result"] = "UNREADABLE"
            return out
        for number, line_hash, parts in messages:
            for index in range(len(parts)):
                said = parts[index]
                values = as_filled(text, said.replace("\r\n", "\n").replace(
                    "\r", "\n").strip())
                if values is None:
                    continue
                out["delivered"].append([number, line_hash, index, digest(
                    said.encode("utf-8", "replace")), len(said)])
                if out["fills"] is None:
                    out["fills"] = values
        if not out["delivered"]:
            out["result"] = "MISSING"
        elif cwd and "{workspace}" in out["fills"] and not one_folder(
                out["fills"]["{workspace}"], cwd):
            out["result"] = "MISFILLED"
        else:
            out["result"] = "DELIVERED"
    return out


def part_number(name):
    m = re.search(r"\.part(\d+)(?:\.md)?$", name or "")
    return (int(m.group(1)) if m else 0, name or "")


def cut_parts(name, data, limit=PART_BYTES):
    """Its own reading of D-TF-72's rule, by byte offsets."""
    if len(data) <= limit:
        return []
    ends = [m.end() for m in re.finditer(rb"\r\n|\r|\n", data)]
    if not ends or ends[-1] != len(data):
        ends.append(len(data))
    spans, start, line_start = [], 0, 0
    for end in ends:
        if end - line_start > limit:
            if line_start > start:
                spans.append((start, line_start))
            at = line_start
            while end - at > limit:
                cut = at + limit
                while cut > at and (data[cut] & 0xC0) == 0x80:
                    cut -= 1
                if cut == at:
                    cut = at + limit
                spans.append((at, cut))
                at = cut
            start = at
        elif end - start > limit:
            spans.append((start, line_start))
            start = line_start
        line_start = end
    if start < len(data):
        spans.append((start, len(data)))
    return [{"name": "%s.part%d" % (name, n), "part_sha256": digest(
        data[a:b]), "byte_count": b - a} for n, (a, b) in enumerate(spans, 1)]


def mark_of_part(data, part_id):
    """PROP-36: the mark a result's last AUTOBOT_PART line gives one part,
    DONE, NOT_DONE or None, read line by line (the verifier's own
    reading of the line the contract asks for)."""
    if not data:
        return None
    found = None
    for raw in data.decode("utf-8", "replace").splitlines():
        line = raw.lstrip(" \t>*`-").rstrip(" \t`*")
        pieces = line.split(None, 2)
        if len(pieces) < 3 or pieces[0] != "AUTOBOT_PART" or \
                pieces[1] != part_id:
            continue
        for word in ("NOT_DONE", "DONE"):
            if not pieces[2].startswith(word):
                continue
            tail = pieces[2][len(word):]
            if not tail.strip(" \t") or tail.lstrip(" \t").startswith(":"):
                found = word
            break
    return found


def names_a_review(text):
    """Its own reading of a line naming a review of the unit."""
    low = text.lower()
    at = low.find("review")
    while at >= 0:
        before = low[at - 1] if at else " "
        if not (before.isalnum() or before == "_"):
            j = at + len("review")
            if low.startswith("s", j):
                j += 1
            if low.startswith("_command_synthesis", j):
                j += len("_command_synthesis")
            while j < len(low) and low[j] in " ._#-":
                j += 1
            k = j
            while k < len(low) and "0" <= low[k] <= "9":
                k += 1
            if 1 <= k - j <= 2:
                return True
        at = low.find("review", at + 1)
    return any(re.search(r"\b%s\s+review\b" % w, low) for w in ORDINALS)


def judgment_on_first_line(text):
    """Its own reading of DEC-25's rule for reviews collected before the
    judgment line: the first non-empty line, when it is one judgment word,
    alone or after a heading's label."""
    for line in text.splitlines():
        line = line.strip().lstrip("#").strip().strip("*`>_").strip()
        if line:
            word = line.rsplit(":", 1)[-1].strip().strip("*`._").strip()
            return word.upper() if word.upper() in JUDGMENT_WORDS else None
    return None


def tokens_of(text):
    text = text or ""
    found = set(re.findall(r"\bC\d{1,3}\b", text))
    found |= set(re.findall(r"(?<![\w.])\d{6}(?!\w)", text))
    found |= set(re.findall(r"[\w./\\-]+\.(?:md|py|json|txt|log)[:#]\d+",
                            text))
    return sorted(found)


def count_lines(data):
    if not data:
        return 0
    return data.count(b"\n") + (0 if data.endswith(b"\n") else 1)


def staged_names(execution):
    out = []
    for i in execution.get("predecessor_inputs") or []:
        if i.get("given_to"):
            out.append(("given", "%s.given.%s" % (i["given_to"],
                                                  i.get("workstream")), i))
        else:
            out.append(("predecessor", i.get("workstream"), i))
    for i in execution.get("revision_inputs") or []:
        out.append((i.get("kind"), i.get("name"), i))
    return out


def worktrees_on_disk(repo):
    out = {}
    for name in sorted(os.listdir(repo)):
        inputs = os.path.join(repo, name, ".autobot", "inputs")
        readme = os.path.join(inputs, "README.md")
        if not (name.startswith("autobot-wt-") and os.path.isfile(readme)):
            continue
        files = {}
        for entry in os.listdir(inputs):
            path = os.path.join(inputs, entry)
            if os.path.isfile(path):
                files[entry] = [hash_path(path), os.path.getsize(path)]
        out[hash_path(readme)] = (name, files)
    return out


def instant_key(text):
    """A UTC instant as text that orders: its seconds, then its fraction
    padded to nine digits."""
    base, _, fraction = (text or "").strip().rstrip("Z").partition(".")
    return "%s.%s" % (base, (fraction + "0" * 9)[:9])


def gate_files(gate_root, session_id, as_of=None):
    """A session's decision files in the gate's folder, read live. A
    decision stamped after ``as_of`` (the scan's own instant for such
    sources) was written after the scan was taken: the verifier passes
    over it as the extractor did, so a session still running makes no
    difference between the two readings."""
    if not session_id or not gate_root:
        return None
    folder = os.path.join(gate_root, "evidence", "integrity", "sessions",
                          session_id, "commands")
    if not os.path.isdir(folder):
        return None
    out = []
    for name in sorted(n for n in os.listdir(folder)
                       if n.endswith(".decision.json")):
        with open(os.path.join(folder, name), "rb") as fh:
            raw = fh.read()
        d = parse(raw.decode("utf-8-sig", "replace"), {})
        stamped = d.get("timestamp_utc")
        if as_of and stamped and instant_key(stamped) > instant_key(as_of):
            continue
        out.append([d.get("tool_use_id"), d.get("verdict"), digest(raw)])
    return out


USED_ID = "correlation_id already used: '"


def ids_refused_as_used(reason):
    """The correlation ids a decision's reason says the gate had evidence
    for (D-TF-99): read from the refusal's own list (the HELIOS/1 JSON
    after its first line), or, in the older form, from its lines."""
    text = reason or ""
    _head, _sep, body = text.partition("\n")
    stated = parse(body, None)
    said = stated.get("reject_reasons") or [] if isinstance(stated, dict) \
        else text.splitlines()
    out = set()
    for line in said:
        line = str(line).strip()
        if line.startswith("- "):
            line = line[2:]
        if line.startswith(USED_ID):
            out.add(line[len(USED_ID):].split("'", 1)[0])
    return out


# ------------------------------------------------------------ derivation

class Derivation:
    """Every fact, from the snapshots, the store, the worktrees, the gate's
    folder and git only, in the shape the scan's facts state them."""

    def __init__(self, snaps, store, repo, gate_root, marks, as_of=None):
        self.intel, self.auth = snaps["intelligence.db"], snaps["autobot.db"]
        self.store, self.repo, self.gate_root = store, repo, gate_root
        self.marks = marks
        # The scan's instant for sources read live (scan.json).
        self.as_of = as_of
        self.disk = worktrees_on_disk(repo)

    def pref(self, table, row):
        return self.intel.ref("intelligence.db", table, row)

    def aref(self, table, row):
        return self.auth.ref("autobot.db", table, row)

    def journal(self):
        entries = self.auth.rows("SELECT seq, entry_hash, previous_hash,"
                                 " payload, appended_utc FROM"
                                 " transition_journal ORDER BY seq")
        previous, broken = None, None
        for e in entries:
            if e["previous_hash"] != previous or \
                    entry_hash(e["payload"], previous) != e["entry_hash"]:
                broken = e["seq"]
                break
            previous = e["entry_hash"]
        accepted = {}
        for e in entries:
            p = parse(e["payload"], {})
            if p.get("machine") == "sequence" and p.get("rule") in \
                    ACCEPTING_RULES and p.get("subject_id") not in accepted:
                accepted[p["subject_id"]] = [e["seq"], e["entry_hash"],
                                             p["rule"], e["appended_utc"]]
        self.accepted = accepted
        return {"count": len(entries), "chain_ok": broken is None,
                "broken_at": broken,
                "head": [entries[-1]["seq"], entries[-1]["entry_hash"],
                         entries[-1]["appended_utc"]] if entries else None,
                "chain": [[e["seq"], e["entry_hash"]] for e in entries],
                "accepted_by": accepted}

    def objectives(self):
        claims = {}
        sources = (
            ("proposal", "SELECT objective_id, sequence_id FROM proposals"
                         " WHERE class IN ('CREATE_TASK', 'INVESTIGATE',"
                         " 'REQUEST_REVIEW') AND sequence_id IS NOT NULL"),
            ("assignment", "SELECT objective_id, sequence_id FROM"
                           " project_assignments"),
            ("binding", "SELECT r.objective_id AS objective_id,"
                        " b.sequence_id AS sequence_id FROM"
                        " orchestration_runs r, orchestration_nodes n,"
                        " orchestration_authority_bindings b WHERE"
                        " n.orchestration_id = r.orchestration_id AND"
                        " b.node_id = n.node_id"))
        for via, sql in sources:
            for r in self.intel.rows(sql):
                if r["sequence_id"]:
                    claims.setdefault(r["objective_id"], {}).setdefault(
                        r["sequence_id"], set()).add(via)
        out = []
        for o in self.intel.rows("SELECT * FROM objectives ORDER BY"
                                 " created_utc, objective_id"):
            mine = claims.get(o["objective_id"], {})
            out.append({
                "objective_id": o["objective_id"], "status": o["status"],
                "authored_by": o["authored_by"],
                "created_utc": o["created_utc"],
                "completed_utc": o["completed_utc"],
                "text_sha256": digest((o["text"] or "").encode("utf-8")),
                "source": self.pref("objectives", o),
                "sequences": [[s, sorted(mine[s])] for s in sorted(mine)],
                "runs": [r["orchestration_id"] for r in self.intel.rows(
                    "SELECT orchestration_id FROM orchestration_runs WHERE"
                    " objective_id = ? ORDER BY created_utc,"
                    " orchestration_id", (o["objective_id"],))]})
        known = {o["objective_id"] for o in out}
        self.objective_of = {}
        for oid, seqs in claims.items():
            for s in seqs:
                self.objective_of.setdefault(s, set()).add(oid)
        orphans = [r["sequence_id"] for r in self.auth.rows(
            "SELECT sequence_id FROM sequences ORDER BY sequence_id")
            if not (self.objective_of.get(r["sequence_id"], set()) & known)]
        return {"objectives": out, "orphan_sequences": orphans,
                "unknown_objective_claims": sorted(
                    oid or "(none)" for oid in claims if oid not in known)}

    def unit_map(self):
        unit = {}
        for p in self.intel.rows("SELECT * FROM proposals WHERE class IN"
                                 " ('CREATE_TASK', 'INVESTIGATE',"
                                 " 'REQUEST_REVIEW') AND sequence_id IS NOT"
                                 " NULL ORDER BY created_utc, proposal_id"):
            if p["sequence_id"] not in unit:
                unit[p["sequence_id"]] = ["proposal", p["proposal_id"]]
            ws = self.intel.one("SELECT workstream_key FROM"
                                " project_workstreams WHERE proposal_id = ?",
                                (p["proposal_id"],))
            if ws:
                unit[p["sequence_id"]] = ["workstream", ws["workstream_key"]]
        for b in self.intel.rows(
                "SELECT b.sequence_id AS sequence_id, n.node_key AS node_key"
                " FROM orchestration_authority_bindings b JOIN"
                " orchestration_nodes n ON n.node_id = b.node_id"):
            if b["sequence_id"]:
                unit[b["sequence_id"]] = ["node", b["node_key"]]
        return unit

    def sequence(self, seq, unit):
        rec = self.auth.one("SELECT * FROM records WHERE record_hash = ?",
                            (seq["record_hash"],))
        record = None
        if rec:
            data = self.store.get(rec["content_address"])
            body = parse(data.decode("utf-8"), {}) if data else {}
            prompt = ((body.get("specification_inputs") or {}).get(
                "name_to_exact_byte_sha256") or {}).get("specialist_prompt")
            pdata = self.store.get(prompt) if prompt else None
            record = {
                "record_hash": rec["record_hash"],
                "content_address": rec["content_address"],
                "frozen_utc": rec["frozen_utc"],
                "body_present": data is not None,
                "evidence_requirements": sorted(
                    body.get("evidence_requirements") or []),
                "finalization_class": body.get("finalization_class"),
                "prompt": prompt, "prompt_present": pdata is not None,
                "prompt_marks": {m: bool(pdata) and m.encode("utf-8") in pdata
                                 for m in self.marks["prompt"]},
                "review_of": [e.get("target") for e in
                              body.get("predecessors") or []
                              if e.get("edge_id") == "review-of"],
                "predecessors": sorted(e.get("target") for e in
                                       body.get("predecessors") or []),
                "objective_sha256": digest(
                    (body.get("objective") or "").encode("utf-8")),
                "source": self.aref("records", rec)}
        proposal = self.intel.one(
            "SELECT * FROM proposals WHERE sequence_id = ? AND class IN"
            " ('CREATE_TASK', 'INVESTIGATE', 'REQUEST_REVIEW') AND status ="
            " 'ADMITTED' ORDER BY created_utc LIMIT 1", (seq["sequence_id"],))
        if record is not None and not record["review_of"]:
            # D-TF-101: a review made before publication has no frozen edge
            # to the record it reviews (the edge would wait for what it must
            # come before); its admitted proposal names the record.
            body = parse((proposal or {}).get("body"), {})
            of = body.get("review_of") if isinstance(body, dict) else None
            if isinstance(of, dict) and of.get("before_publication") and \
                    of.get("record_hash"):
                record["review_of"] = [of["record_hash"]]
                record["before_publication"] = True
        attempts = self.auth.rows("SELECT * FROM attempts WHERE sequence_id"
                                  " = ? ORDER BY created_utc, rowid",
                                  (seq["sequence_id"],))
        return {
            "sequence_id": seq["sequence_id"], "state": seq["state"],
            "record_hash": seq["record_hash"],
            "current_attempt_id": seq.get("current_attempt_id"),
            "source": self.aref("sequences", seq),
            "objective_ids": sorted(self.objective_of.get(
                seq["sequence_id"], ())),
            "unit": unit.get(seq["sequence_id"]), "record": record,
            "proposal": {"proposal_id": proposal["proposal_id"],
                         "class": proposal["class"],
                         "objective_id": proposal["objective_id"],
                         "source": self.pref("proposals", proposal)}
            if proposal else None,
            "acceptance": self.accepted.get(seq["sequence_id"]),
            "attempts": [a["attempt_id"] for a in attempts]}, attempts

    def session(self, att):
        aid = att["attempt_id"]
        call = self.auth.one("SELECT * FROM attempt_calls WHERE attempt_id"
                             " = ?", (aid,))
        wits = self.auth.rows("SELECT * FROM attempt_witnesses WHERE"
                              " attempt_id = ? ORDER BY admitted_utc,"
                              " admission_id", (aid,))
        trans = [w for w in wits if w["witness_kind"] == "obj-13"]
        arts = self.auth.rows("SELECT * FROM attempt_artifacts WHERE"
                              " attempt_id = ? ORDER BY admitted_utc,"
                              " admission_id", (aid,))
        verifs = self.auth.rows("SELECT * FROM attempt_verifications WHERE"
                                " attempt_id = ? ORDER BY assertion_id",
                                (aid,))
        receipts = self.auth.rows("SELECT * FROM attempt_receipts WHERE"
                                  " attempt_id = ? ORDER BY admitted_utc,"
                                  " admission_id", (aid,))
        assignment = self.intel.one("SELECT * FROM project_assignments WHERE"
                                    " attempt_id = ?", (aid,))
        ex = parse((assignment or {}).get("execution"), {}) or {}
        art = arts[-1] if arts else None
        result = self.store.get(art["content_sha256"]) if art else None
        data, why = None, "no transcript admitted"
        if trans:
            data = self.store.get(trans[-1]["content_sha256"])
            why = None
            if data is None:
                why = "not in the store"
            elif data[:4] == ZSTD_MAGIC:
                data, why = None, \
                    "zstd-compressed: no standard-library reader"
        meta, calls, results, events = read_transcript(data) if data \
            else (None, [], {}, [])
        decisions, allowed_ids, refused_ids = [], set(), set()
        for w in wits:
            if w["witness_kind"] != "obj-12":
                continue
            raw = self.store.get(w["content_sha256"])
            d = parse(raw.decode("utf-8-sig", "replace"), {}) if raw else {}
            decisions.append([d.get("tool_use_id"), d.get("verdict"),
                              w["content_sha256"]])
            if d.get("verdict") == "ALLOW" and d.get("correlation_id"):
                allowed_ids.add(d["correlation_id"])
            refused_ids.update(ids_refused_as_used(d.get("reason")))
        native = (call or {}).get("native_session_id")
        cwd = (meta or {}).get("cwd") or ""
        lent = ex.get("terminal")
        lent_t = [lent.get("port"), lent.get("terminal_id")] if lent else None
        rep = (ex.get("terminal_report") or {}).get("reported")
        rep_t = [rep.get("port"), rep.get("terminal_id")] if rep else None
        probes, lent_calls = [], 0
        for pos, call_id, name, text in calls:
            f = flat(text)
            if "terminal.md" in f.lower():
                paths = terminal_paths(f)
                probes.append([pos[0], pos[1], paths,
                               sorted(p for p in paths if under(p, cwd))])
            if lent_t and ("/term/" + lent_t[1] + "/") in f:
                lent_calls += 1
        shells = [(pos, call_id, name) for pos, call_id, name, _ in calls
                  if name in SHELL_TOOLS]
        execs = [e for e in events if e[0] == "exec" and e[4]]
        governed = [[p[0], p[1], c, n] for p, c, n in shells] + [
            [e[1][0], e[1][1], e[4], "CommandExecution"] for e in execs]
        refusals = [[c, any(w in (results.get(c) or (None, ""))[1]
                            for w in REFUSAL_WORDS)] for _, c, _ in shells] + [
            [e[4], any(w in e[2] for w in REFUSAL_WORDS)] for e in execs]
        if not lent_t:
            claim = "NOT_LENT"
        elif not rep_t:
            claim = "OPEN"
        else:
            claim = "MATCH" if lent_t == rep_t else "MISMATCH"
        rtext = result.decode("utf-8", "replace") if result is not None \
            else None
        session = {
            "attempt_id": aid, "sequence_id": att["sequence_id"],
            "state": att["state"], "created_utc": att["created_utc"],
            "source": self.aref("attempts", att),
            "call": {"call_id": call["call_id"], "role": call.get("role"),
                     "provider": call.get("provider"),
                     "native_session_id": native,
                     "source": self.aref("attempt_calls", call)}
            if call else None,
            "witnesses": {
                "obj-11": [w["content_sha256"] for w in wits
                           if w["witness_kind"] == "obj-11"],
                "obj-12": len(decisions),
                "obj-13": trans[-1]["content_sha256"] if trans else None,
                "transcript_session": trans[-1]["native_session_id"]
                if trans else None},
            "artifact": {"content_sha256": art["content_sha256"],
                         "present": result is not None,
                         "source": self.aref("attempt_artifacts", art)}
            if art else None,
            "verifications": [[v["assertion_id"], v["outcome"],
                               self.store.get(v["receipt_sha256"])
                               is not None] for v in verifs],
            "receipt": {"completeness": receipts[-1]["completeness"],
                        "content_sha256": receipts[-1]["content_sha256"],
                        "source": self.aref("attempt_receipts",
                                            receipts[-1])}
            if receipts else None,
            "assignment": {"assignment_id": assignment["assignment_id"],
                           "status": assignment["status"],
                           "source": self.pref("project_assignments",
                                               assignment)}
            if assignment else None,
            "transcript": {"readable": data is not None, "reason": why,
                           "format": (meta or {}).get("format"),
                           "session_id": (meta or {}).get("session_id"),
                           "cwd": (meta or {}).get("cwd"),
                           "tool_calls": len(calls),
                           "governed_calls": governed},
            "gate": {"admitted": decisions,
                     "folder": gate_files(self.gate_root, native,
                                          self.as_of),
                     "ids": {"admitted": sorted(allowed_ids),
                             "reused": sorted(refused_ids)},
                     "refusals_shown": refusals},
            "terminal": {"lent": lent_t, "reported": rep_t,
                         "stated": terminal_of(rtext) if rtext is not None
                         else None,
                         "result": claim, "probes": probes,
                         "lent_calls": lent_calls,
                         "created": terminals_created(events)},
            "result": {
                "judgment": judgment_of(rtext) if rtext is not None
                else None,
                "examined": examined_of(rtext) if rtext is not None
                else None,
                "judgment_first_line": judgment_on_first_line(rtext)
                if rtext is not None else None,
                "review_mentions": [[n, digest(raw)] for n, _, raw in
                                    byte_lines(result) if names_a_review(
                                        raw.decode("utf-8", "replace"))]
                if result is not None else None},
            "execution": {
                "recorded_review": (ex.get("review") or {}).get("judgment"),
                "recorded_verdict": (ex.get("review") or {}).get("verdict"),
                "recorded_rule": (ex.get("review") or {}).get(
                    "judgment_rule"),
                "revision_inputs": [
                    [i.get("name"), i.get("kind"), i.get("sequence_id"),
                     i.get("attempt_id"), i.get("content_sha256"),
                     i.get("judgment")]
                    for i in ex.get("revision_inputs") or []]
                if ex.get("revision_inputs") is not None else None},
            "route_instructions": route_instructions(ex, data, cwd)}
        staging = None
        if ex.get("inputs_note") or staged_names(ex):
            staging = self.staging(ex, calls, results, events, decisions,
                                   aid)
        return session, staging

    def staging(self, ex, calls, results, events, decisions, aid):
        note_address = ex.get("inputs_note")
        note = self.store.get(note_address) if note_address else None
        lines = list(byte_lines(note)) if note else []
        recorded = ex.get("staged_parts") or {}
        tree = self.disk.get(addr(note_address)) if note_address else None
        execs = [e for e in events if e[0] == "exec"]
        seen = fold_text("\n".join([t for _, t in results.values()] +
                                   [e[2] for e in execs]))
        files = []
        for kind, name, e in staged_names(ex):
            data = self.store.get(e.get("content_sha256")) or b""
            fname = "%s.md" % name
            parts = [p.get("name", "") + ".md"
                     for p in recorded.get(name) or []]
            entry = next(({"byte_offset": o, "line_sha256": digest(raw)}
                          for _, o, raw in lines
                          if raw.decode("utf-8", "replace").startswith(
                              "- " + fname)), None)
            marker = ("together they are exactly %s." % fname).encode(
                "utf-8")
            pline = next(({"byte_offset": o, "line_sha256": digest(raw)}
                          for _, o, raw in lines if marker in raw), None)
            want = lines_for(data)
            reads, texts = [], []
            for pos, call_id, _, text in calls:
                f = flat(text)
                named = [p for p in parts if p in f]
                if fname not in f and not named:
                    continue
                res = results.get(call_id)
                texts.append(res[1] if res else "")
                reads.append([pos[0], pos[1], res[0][0] if res else None,
                              res[0][1] if res else None,
                              sorted(v for t, v, _ in decisions
                                     if t == call_id and v), named])
            for x in execs:
                f = flat(x[3])
                named = [p for p in parts if p in f]
                if fname not in f and not named:
                    continue
                texts.append(x[2])
                reads.append([x[1][0], x[1][1], x[1][0], x[1][1],
                              sorted(v for t, v, _ in decisions
                                     if t == x[4] and v), named])
            named_text = fold_text("\n".join(texts))
            noted = recorded.get(name)
            files.append({
                "name": fname, "kind": kind,
                "content_sha256": e.get("content_sha256"),
                "sequence_id": e.get("sequence_id"),
                "attempt_id": e.get("attempt_id"),
                "judgment": e.get("judgment"),
                "byte_count": len(data), "line_count": count_lines(data),
                "needs_parts": len(data) > PART_BYTES,
                "parts_by_rule": cut_parts(name, data),
                "parts_recorded": [{"name": p.get("name"),
                                    "part_sha256": p.get("content_sha256"),
                                    "byte_count": p.get("byte_count")}
                                   for p in noted]
                if noted is not None else None,
                "parts_on_disk": sorted(
                    ([f, a, n] for f, (a, n) in tree[1].items()
                     if f.startswith(name + ".part")),
                    key=lambda x: part_number(x[0])) if tree else None,
                "note_line": entry, "note_parts_line": pline,
                "reads": reads,
                "parts_read": sorted({p for r in reads for p in r[5]},
                                     key=part_number),
                "lines_total": len(want),
                "lines_seen_in_its_reads": sum(1 for l in want
                                               if l in named_text),
                "lines_seen_in_any_output": sum(1 for l in want
                                                if l in seen)})
        return {"attempt_id": aid, "inputs_note": note_address,
                "note_present": note is not None,
                "note_marks": {m: bool(note) and m.encode("utf-8") in note
                               for m in self.marks["note"]},
                "files": files, "recorded_part_names": sorted(recorded),
                "worktree": tree[0] if tree else None}

    def findings(self, sequence_id):
        out = []
        for f in self.intel.rows("SELECT * FROM findings WHERE sequence_id ="
                                 " ? ORDER BY admitted_utc, finding_id",
                                 (sequence_id,)):
            words = "\n".join(str(f.get(k) or "") for k in (
                "statement", "suggested_follow_up", "affected_component"))
            out.append({"finding_id": f["finding_id"],
                        "finding_class": f["finding_class"],
                        "significance": f["significance"],
                        "admitted_utc": f["admitted_utc"],
                        "tokens": tokens_of(words),
                        "phrases": {ph: ph in words
                                    for ph in self.marks["phrases"]},
                        "source": self.pref("findings", f)})
        return out

    def orchestration(self):
        runs = []
        for run in self.intel.rows("SELECT * FROM orchestration_runs ORDER BY"
                                   " created_utc, orchestration_id"):
            rid = run["orchestration_id"]
            nodes = self.intel.rows("SELECT * FROM orchestration_nodes WHERE"
                                    " orchestration_id = ? ORDER BY"
                                    " created_utc, rowid", (rid,))
            edges = self.intel.rows("SELECT * FROM orchestration_edges WHERE"
                                    " orchestration_id = ? ORDER BY rowid",
                                    (rid,))
            out = []
            for n in nodes:
                inbound = [e for e in edges
                           if e["target_node_id"] == n["node_id"]]
                rev = [e for e in inbound if e["dependency_kind"] ==
                       "REVIEW_OF"] or inbound[:1]
                bindings = self.intel.rows(
                    "SELECT * FROM orchestration_authority_bindings WHERE"
                    " node_id = ? ORDER BY binding_ordinal, rowid",
                    (n["node_id"],))
                out.append({
                    "node_id": n["node_id"], "node_key": n["node_key"],
                    "organizational_role": n.get("organizational_role"),
                    "status": n["status"],
                    "source": self.pref("orchestration_nodes", n),
                    "reviews": [e["source_node_id"] for e in rev]
                    if (n.get("organizational_role") or "").lower() ==
                    "reviewer" else [],
                    "bindings": [{
                        "binding_id": b["binding_id"],
                        "binding_ordinal": b["binding_ordinal"],
                        "sequence_id": b["sequence_id"],
                        "status": b["status"], "bound_utc": b["bound_utc"],
                        "superseded_utc": b.get("superseded_utc"),
                        "source": self.pref(
                            "orchestration_authority_bindings", b)}
                        for b in bindings]})
            node_ids = {n["node_id"] for n in nodes}
            decisions = []
            for p in self.intel.rows("SELECT * FROM proposals WHERE class ="
                                     " 'REVISE_UNIT' ORDER BY created_utc,"
                                     " proposal_id"):
                if p.get("origin_id") not in node_ids:
                    continue
                body = parse(p["body"], {})
                words = (body.get("decision") or {}).get("description") or ""
                decisions.append({
                    "proposal_id": p["proposal_id"],
                    "origin_id": p["origin_id"], "status": p["status"],
                    "created_utc": p["created_utc"],
                    "replaced_sequence": (body.get("effect") or {}).get(
                        "replaced_sequence"),
                    "description_sha256": digest(words.encode("utf-8")),
                    "description_tokens": tokens_of(words),
                    "description_phrases": {ph: ph in words
                                            for ph in self.marks["phrases"]},
                    "source": self.pref("proposals", p)})
            runs.append({"orchestration_id": rid,
                         "objective_id": run["objective_id"],
                         "status": run["status"],
                         "source": self.pref("orchestration_runs", run),
                         "nodes": out,
                         "edges": [[e["edge_id"], e["source_node_id"],
                                    e["target_node_id"],
                                    e["dependency_kind"]] for e in edges],
                         "decisions": decisions})
        return runs

    def reasoning(self):
        known = {p["proposal_id"] for p in self.intel.rows(
            "SELECT proposal_id FROM proposals")}
        cycles = []
        for r in self.intel.rows("SELECT * FROM cycle_reasoning ORDER BY"
                                 " cycle_id"):
            listed = parse(r["proposals"], [])
            ids = []
            if isinstance(listed, list):
                for p in listed:
                    pid = p if isinstance(p, str) else (
                        p.get("proposal_id") if isinstance(p, dict) else None)
                    if pid and pid not in ids:
                        ids.append(pid)
            ids.sort()
            cycles.append({
                "cycle_id": r["cycle_id"], "policy_id": r["policy_id"],
                "input_digest": r["input_digest"],
                "recorded_utc": r["recorded_utc"],
                "proposals_listed": len(listed)
                if isinstance(listed, list) else None,
                "proposal_ids": ids,
                "proposal_ids_known": [i for i in ids if i in known],
                "source": self.pref("cycle_reasoning", r)})
        orch = []
        for r in self.intel.rows("SELECT * FROM orchestration_reasoning ORDER"
                                 " BY orchestration_cycle_id"):
            dec = parse(r["decisions"], [])
            app = parse(r["application_results"], None)
            is_dec, is_app = isinstance(dec, list), isinstance(app, list)
            applied = sorted(a["proposal_id"] for a in app
                             if isinstance(a, dict) and a.get("proposal_id")) \
                if is_app else None
            orch.append({
                "orchestration_cycle_id": r["orchestration_cycle_id"],
                "policy_id": r["policy_id"],
                "input_digest": r["input_digest"],
                "recorded_utc": r["recorded_utc"],
                "decisions": len(dec) if is_dec else None,
                "decision_classes": sorted(str(d.get("class")) for d in dec
                                           if isinstance(d, dict))
                if is_dec else None,
                "applied": len(app) if is_app else None,
                "applied_classes": sorted(str(a.get("class")) for a in app
                                          if isinstance(a, dict) and
                                          a.get("class")) if is_app else None,
                "applied_proposals": applied,
                "applied_proposals_known": [p for p in applied or []
                                            if p in known],
                "malformed": sum(1 for d in dec if isinstance(d, dict) and
                                 d.get("malformed")) if is_dec else None,
                "malformed_refused": sum(
                    1 for a in app if isinstance(a, dict) and
                    a.get("malformed") and a.get("status") == "REFUSED" and
                    a.get("reason")) if is_app else None,
                "source": self.pref("orchestration_reasoning", r)})
        coord = [{"decision_id": r["decision_id"],
                  "objective_id": r["objective_id"],
                  "elevation_mode": r["elevation_mode"],
                  "created_utc": r["created_utc"],
                  "source": self.pref("coordinator_decisions", r)}
                 for r in self.intel.rows("SELECT * FROM coordinator_decisions"
                                          " ORDER BY created_utc,"
                                          " decision_id")]
        steward = [{"key": {k: r.get(k) for k in self.intel.pk(
                        "stewardship_reasoning")},
                    "source": self.pref("stewardship_reasoning", r)}
                   for r in self.intel.rows("SELECT * FROM"
                                            " stewardship_reasoning")]
        return {"cycle_reasoning": cycles, "orchestration_reasoning": orch,
                "coordinator_decisions": coord,
                "stewardship_reasoning": steward}

    def realization(self):
        """The realization facts (work order 2026-12-02), on this verifier's
        own reading of the plan store: the extractor's realization.json,
        re-derived."""
        I = self.intel

        def sha_text(text):
            return digest((text or "").encode("utf-8"))

        objectives = []
        for o in I.rows("SELECT * FROM objectives ORDER BY objective_id"):
            constraints = parse(o.get("constraints"), []) or []
            objectives.append({
                "objective_id": o["objective_id"],
                "realization": o.get("realization"),
                "constraints": constraints,
                "constraints_sha256": digest(canon(constraints).encode(
                    "utf-8")),
                "text_sha256": sha_text(o["text"]),
                "authored_by": o["authored_by"], "status": o["status"],
                # D-TF-95: a recurrence is read against the completion.
                "completed_utc": o.get("completed_utc"),
                "source": self.pref("objectives", o)})
        by_decision, held = {}, []
        for r in I.rows("SELECT * FROM coordinator_inputs ORDER BY"
                        " recorded_utc, input_id"):
            entry = {"input_id": r["input_id"],
                     "objective_id": r["objective_id"],
                     "input_digest": r["input_digest"],
                     "input": parse(r["input_json"], None),
                     "input_sha256": hashlib.sha256(
                         (r["input_json"] or "").encode("utf-8")).hexdigest(),
                     "context": parse(r["context_json"], None),
                     "recorded_utc": r["recorded_utc"],
                     "source": self.pref("coordinator_inputs", r)}
            if r["decision_id"]:
                by_decision[r["decision_id"]] = entry
            else:
                held.append(entry)
        decisions = [{"decision_id": d["decision_id"],
                      "objective_id": d["objective_id"],
                      "policy_id": d["policy_id"],
                      "elevation_mode": d["elevation_mode"],
                      "input_digest": d["input_digest"],
                      "created_utc": d["created_utc"],
                      "input": by_decision.get(d["decision_id"]),
                      "source": self.pref("coordinator_decisions", d)}
                     for d in I.rows("SELECT * FROM coordinator_decisions"
                                     " ORDER BY created_utc, decision_id")]
        admission = []
        for a in I.rows("SELECT * FROM admission_findings ORDER BY"
                        " recorded_utc, admission_finding_id"):
            admission.append({k: a[k] for k in (
                "admission_finding_id", "objective_id", "decision_id",
                "kind", "consequence", "input_digest", "recorded_utc")})
            admission[-1]["source"] = self.pref("admission_findings", a)
        runs = [{"orchestration_id": r["orchestration_id"],
                 "objective_id": r["objective_id"], "mode": r["mode"],
                 "status": r["status"], "created_utc": r["created_utc"],
                 "completed_utc": r.get("completed_utc"),
                 "coordinator_decision_id": r["coordinator_decision_id"],
                 "source": self.pref("orchestration_runs", r)}
                for r in I.rows("SELECT * FROM orchestration_runs ORDER BY"
                                " created_utc, orchestration_id")]
        objective_of_run = dict((r["orchestration_id"], r["objective_id"])
                                for r in runs)
        cycles_named = set()
        requests = []
        reasoning_nodes = set(
            n["node_id"] for n in I.rows(
                "SELECT node_id FROM orchestration_nodes WHERE"
                " realization_kind = 'ENGINEER_REASONING'"))
        for b in I.rows("SELECT * FROM orchestration_engineering_bindings"
                        " ORDER BY created_utc, engineering_request_id"):
            if b["node_id"] not in reasoning_nodes:
                continue
            node = I.one("SELECT status FROM orchestration_nodes WHERE"
                         " node_id = ?", (b["node_id"],)) or {}
            context = parse(b["resource_context"], {}) or {}
            decision = b["engineering_decision_id"]
            if decision and str(decision).startswith("cycle:"):
                cycles_named.add(int(str(decision)[len("cycle:"):]))
            requests.append({
                "request_id": b["engineering_request_id"],
                "node_id": b["node_id"],
                "orchestration_id": b["orchestration_id"],
                "objective_id": objective_of_run.get(b["orchestration_id"]),
                "shape": b["required_decision_shape"],
                "constraints": parse(b["constraints"], []) or [],
                "constraints_sha256": context.get("constraints_sha256"),
                "realization": context.get("realization"),
                "decision_id": decision,
                "content_sha256": b["content_sha256"],
                "adopted_utc": b["adopted_utc"],
                "created_utc": b["created_utc"],
                "node_status": node.get("status"),
                "outputs": [[o["output_kind"], o["engineering_decision_id"],
                             o["content_sha256"]] for o in I.rows(
                    "SELECT * FROM orchestration_node_outputs WHERE node_id"
                    " = ? ORDER BY accepted_utc, output_id",
                    (b["node_id"],))],
                "source": self.pref("orchestration_engineering_bindings", b)})
        planning = []
        for p in I.rows("SELECT * FROM planning_design_inputs ORDER BY"
                        " cycle_id, objective_id"):
            cycles_named.add(p["cycle_id"])
            planning.append({
                "cycle_id": p["cycle_id"], "objective_id": p["objective_id"],
                "realization": p["realization"],
                "constraints": parse(p["constraints_json"], []) or [],
                "constraints_sha256": p["constraints_sha256"],
                "design_request_id": p["design_request_id"],
                "recorded_utc": p["recorded_utc"],
                "source": self.pref("planning_design_inputs", p)})
        assessments = []
        for u in I.rows("SELECT * FROM engineering_unit_assessments ORDER BY"
                        " cycle_id, unit_id"):
            cycles_named.add(u["cycle_id"])
            seq = I.one("SELECT sequence_id FROM proposals WHERE proposal_id"
                        " = ?", (u["proposal_id"],)) if u["proposal_id"] \
                else None
            entry = {k: u[k] for k in (
                "unit_id", "cycle_id", "objective_id", "orchestration_id",
                "proposal_class", "part_id", "verdict",
                "seeded_guidance_sha256", "proposal_id", "proposal_status",
                "recorded_utc")}
            entry["sequence_id"] = (seq or {}).get("sequence_id")
            entry["source"] = self.pref("engineering_unit_assessments", u)
            assessments.append(entry)
        cycles = []
        for cid in sorted(cycles_named):
            c = I.one("SELECT * FROM cycle_reasoning WHERE cycle_id = ?",
                      (cid,))
            if c is None:
                cycles.append({"cycle_id": cid, "recorded": False})
                continue
            proposed = parse(c["proposals"], []) or []
            # As the runtime hashes them (design.adopt_requests).
            content = json.dumps(proposed, sort_keys=True, default=str)
            cycles.append({
                "cycle_id": cid, "recorded": True,
                "input_digest": c["input_digest"],
                "recorded_utc": c["recorded_utc"],
                "proposals_sha256": "sha256:" + hashlib.sha256(
                    content.encode("utf-8")).hexdigest(),
                "proposals": [[p.get("class"), p.get("objective_id")]
                              for p in proposed if isinstance(p, dict)],
                "source": self.pref("cycle_reasoning", c)})
        decided = dict((d["objective_id"], d["elevation_mode"])
                       for d in decisions)
        proposals = []
        for p in I.rows("SELECT * FROM proposals ORDER BY created_utc,"
                        " proposal_id"):
            if p["objective_id"] not in decided:
                continue
            contract = parse(p["candidate"], None)
            named = set()
            if isinstance(contract, dict):
                named.update(k for k in contract
                             if k in EXECUTION_IDENTITY_KEYS)
                for role in (contract.get("roles") or {}).values():
                    if isinstance(role, dict):
                        named.update(k for k in role
                                     if k in EXECUTION_IDENTITY_KEYS)
            assessed = []
            if p["origin_kind"] == "ORCHESTRATION_NODE" and p["origin_id"]:
                for a in I.rows(
                        "SELECT * FROM orchestration_engineering_bindings"
                        " WHERE node_id = ? AND required_decision_shape ="
                        " 'research-assessment/v1' AND adopted_utc IS NOT"
                        " NULL ORDER BY adopted_utc, engineering_request_id",
                        (p["origin_id"],)):
                    assessed.append([a["engineering_request_id"],
                                     (parse(a["route_metadata"], {}) or {}
                                      ).get("verdict"), a["adopted_utc"]])
            proposals.append({
                "proposal_id": p["proposal_id"],
                "objective_id": p["objective_id"],
                "cycle_id": p["cycle_id"], "class": p["class"],
                "status": p["status"], "sequence_id": p["sequence_id"],
                "origin_kind": p["origin_kind"], "origin_id": p["origin_id"],
                "created_utc": p["created_utc"],
                "execution_identity_keys": sorted(named),
                "assessed": assessed,
                "source": self.pref("proposals", p)})
        orchestration = [[r["input_digest"], parse(r["objectives"], []) or [],
                          r["recorded_utc"]]
                         for r in I.rows("SELECT input_digest, objectives,"
                                         " recorded_utc FROM"
                                         " orchestration_reasoning ORDER BY"
                                         " orchestration_cycle_id")]
        owner_rows = dict((r["finding_id"], r) for r in I.rows(
            "SELECT * FROM finding_ownership"))
        stimuli = {}
        for s in I.rows("SELECT * FROM finding_stimuli ORDER BY recorded_utc,"
                        " finding_id, planner"):
            stimuli.setdefault(s["finding_id"], []).append(
                [s["planner"], s["reasoning_ref"]])
        findings = []
        for f in I.rows("SELECT * FROM findings ORDER BY admitted_utc,"
                        " finding_id"):
            o = owner_rows.get(f["finding_id"])
            findings.append({
                "finding_id": f["finding_id"],
                "sequence_id": f["sequence_id"],
                "attempt_id": f.get("attempt_id"), "role": f["role"],
                "admitted_utc": f["admitted_utc"],
                "consumed_in_cycle": f["consumed_in_cycle"],
                "owner": None if o is None else {
                    "owner_role": o["owner_role"], "owner": o["owner"],
                    "objective_id": o["objective_id"],
                    "orchestration_id": o["orchestration_id"],
                    "route": o["route"], "assigned_utc": o["assigned_utc"],
                    "source": self.pref("finding_ownership", o)},
                "stimuli": stimuli.get(f["finding_id"], []),
                "source": self.pref("findings", f)})
        bindings = sorted([[b["sequence_id"], b["node_id"],
                            b["orchestration_id"]] for b in I.rows(
            "SELECT b.sequence_id AS sequence_id, b.node_id AS node_id,"
            " n.orchestration_id AS orchestration_id FROM"
            " orchestration_authority_bindings b, orchestration_nodes n"
            " WHERE n.node_id = b.node_id AND b.sequence_id IS NOT NULL")],
            key=lambda x: (x[0], x[1]))
        claims = sorted([[p["sequence_id"], p["objective_id"],
                          p["origin_kind"], p["created_utc"]] for p in I.rows(
            "SELECT sequence_id, objective_id, origin_kind, created_utc FROM"
            " proposals WHERE sequence_id IS NOT NULL")],
            key=lambda x: (x[0], x[3] or "", x[1], x[2] or ""))
        meta = dict((r["key"], r["value"]) for r in I.rows(
            "SELECT key, value FROM meta WHERE key IN"
            " ('orchestration_sentinel_cycle',"
            " 'standing_engineering_objective')"))
        candidates = []
        for c in I.rows("SELECT * FROM objective_candidates ORDER BY"
                        " created_utc, candidate_id"):
            entry = {k: c[k] for k in (
                "candidate_id", "parent_objective_id", "originating_run_id",
                "originating_node_id", "originating_sequence_id",
                "originating_attempt_id", "proposed_text",
                "proposed_realization", "constraints_sha256", "scope_delta",
                "relation", "created_by_role", "proposer_ref",
                "content_digest", "dedup_key", "status", "objective_id",
                "decision_note", "created_utc", "decided_utc")}
            entry["finding_ids"] = parse(c["finding_ids"], []) or []
            entry["evidence_refs"] = parse(c["evidence_refs"], []) or []
            entry["design_constraints"] = parse(
                c["design_constraints"], []) or []
            entry["target"] = parse(c["target"], {}) or {}
            entry["source"] = self.pref("objective_candidates", c)
            candidates.append(entry)
        relations = []
        for r in I.rows("SELECT * FROM objective_relations ORDER BY"
                        " created_utc, relation_id"):
            entry = {k: r[k] for k in (
                "relation_id", "parent_objective_id", "child_objective_id",
                "kind", "candidate_id", "created_utc")}
            entry["source"] = self.pref("objective_relations", r)
            relations.append(entry)
        related = set(r["parent_objective_id"] for r in relations) | set(
            r["child_objective_id"] for r in relations)
        outcomes = []
        for r in runs:
            if r["status"] != "COMPLETED" or r["objective_id"] not in related:
                continue
            row = I.one("SELECT value FROM meta WHERE key = ?",
                        ("outcome:" + r["orchestration_id"],))
            outcome = parse((row or {}).get("value"), None) or {}
            outcomes.append({
                "orchestration_id": r["orchestration_id"],
                "objective_id": r["objective_id"],
                "fulfillment": outcome.get("fulfillment"),
                "required_objectives": (outcome.get("basis") or {}).get(
                    "required_objectives") or [],
                "completed_utc": r["completed_utc"]})
        sentinel = meta.get("orchestration_sentinel_cycle")
        return {"objectives": objectives, "decisions": decisions,
                "held_inputs": held, "admission_findings": admission,
                "runs": runs, "design_requests": requests,
                "planning_inputs": planning, "unit_assessments": assessments,
                "cycles": cycles, "proposals": proposals,
                "orchestration_objectives": orchestration,
                "findings": findings, "bindings": bindings,
                "sequence_claims": claims,
                "sentinel_cycle": int(sentinel) if sentinel else None,
                "standing_objective": meta.get(
                    "standing_engineering_objective"),
                "candidates": candidates, "relations": relations,
                "outcomes": outcomes,
                # D-TF-95 (work order 5, section 14).
                "recurrences": [
                    dict({k: r.get(k) for k in RECURRENCE_COLUMNS},
                         source=self.pref("objective_recurrences", r))
                    for r in (I.rows("SELECT * FROM objective_recurrences"
                                     " ORDER BY rowid")
                              if I.one("SELECT name FROM sqlite_master WHERE"
                                       " type = 'table' AND name ="
                                       " 'objective_recurrences'")
                              else [])]}

    def continuity(self):
        out = {}
        snaps = {"intelligence.db": self.intel, "autobot.db": self.auth}
        tables = [(db, t, ()) for db, names in STRICT_TABLES.items()
                  for t in names] + [(db, t, c) for (db, t), c in
                                     SET_ONCE.items()]
        for db, table, set_once in tables:
            snap = snaps[db]
            try:
                found = snap.conn.execute(
                    "SELECT rowid AS _rowid, * FROM %s" % table).fetchall()
            except sqlite3.OperationalError as exc:
                if "no such table" not in str(exc):
                    raise
                continue
            cols = snap.pk(table)
            rows = []
            for r in found:
                row = {}
                for k in r.keys():
                    if k == "_rowid":
                        continue
                    v = r[k]
                    if isinstance(v, (bytes, bytearray, memoryview)):
                        v = {"$bytes_hex": bytes(v).hex()}
                    row[k] = v
                key = {c: row[c] for c in cols} if cols else {
                    "rowid": r["_rowid"]}
                fixed = {k: v for k, v in row.items() if k not in set_once}
                rows.append([canon(key), row_hash(fixed),
                             {c: row.get(c) for c in set_once}])
            rows.sort(key=lambda x: x[0])
            out["%s:%s" % (db, table)] = {"key": cols or ["rowid"],
                                          "set_once": list(set_once),
                                          "rows": rows}
        return out

    def parts(self):
        """PROP-36 (D-TF-78), re-derived on the verifier's own reading: each
        declared part, its declaration, events, bindings, sequence states,
        assignments, result marks and what consumers were shown."""
        rows = self.intel.rows("SELECT * FROM work_parts ORDER BY part_id")
        if not rows:
            return {"parts": [], "projections": []}
        cycles = self.intel.rows(
            "SELECT orchestration_cycle_id, input_digest, application_results"
            " FROM orchestration_reasoning ORDER BY orchestration_cycle_id")
        digests = {c["input_digest"] for c in cycles}
        declared_in = {}
        for c in cycles:
            for res in parse(c["application_results"], []) or []:
                if not isinstance(res, dict):
                    continue
                if res.get("parts"):
                    declared_in.setdefault(res.get("decision_id"), [
                        c["orchestration_cycle_id"], sorted(res["parts"]),
                        "CREATE"])
                restated = (res.get("effect") or {}).get("parts") \
                    if isinstance(res.get("effect"), dict) else None
                if restated:
                    declared_in.setdefault(res.get("proposal_id"), [
                        c["orchestration_cycle_id"], sorted(restated),
                        "REVISE"])
        log = {}
        for e in self.intel.rows("SELECT * FROM work_part_events ORDER BY"
                                 " event_id"):
            log.setdefault(e["part_id"], []).append([
                e["event"], e["decision_id"], e["binding_id"],
                e["sequence_id"], e["assignment_id"]])
        views = {}
        for a in self.intel.rows("SELECT assignment_id, execution FROM"
                                 " project_assignments ORDER BY"
                                 " assignment_id"):
            pv = (parse(a["execution"], {}) or {}).get("parts_view") or {}
            for unit in pv.get("units") or []:
                for state in ("accepted", "missing", "retired", "replaced"):
                    for pid in unit.get(state) or []:
                        views.setdefault(pid, []).append([
                            a["assignment_id"], unit.get("sequence_id"),
                            state])
        out = []
        for p in rows:
            pid = p["part_id"]
            bindings, states, assigned, results = [], [], [], []
            for b in self.intel.rows(
                    "SELECT * FROM orchestration_authority_bindings WHERE"
                    " node_id = ? ORDER BY binding_ordinal, rowid",
                    (p["node_id"],)):
                seq = b["sequence_id"]
                bindings.append([b["binding_ordinal"], b["binding_id"], seq,
                                 b["bound_utc"]])
                state = self.auth.one("SELECT state FROM sequences WHERE"
                                      " sequence_id = ?", (seq,))
                states.append([seq, (state or {}).get("state")])
                for a in self.intel.rows(
                        "SELECT assignment_id, attempt_id, execution FROM"
                        " project_assignments WHERE sequence_id = ? ORDER BY"
                        " assignment_id", (seq,)):
                    listed = (parse(a["execution"], {}) or {}).get(
                        "declared_parts") or []
                    assigned.append([a["assignment_id"], seq, a["attempt_id"],
                                     pid in listed])
                for att in self.auth.rows(
                        "SELECT attempt_id FROM attempts WHERE sequence_id = ?"
                        " ORDER BY created_utc, attempt_id", (seq,)):
                    last = self.auth.rows(
                        "SELECT content_sha256 FROM attempt_artifacts WHERE"
                        " attempt_id = ? ORDER BY admitted_utc, admission_id",
                        (att["attempt_id"],))
                    if last:
                        address = last[-1]["content_sha256"]
                        results.append([att["attempt_id"], seq, address,
                                        mark_of_part(self.store.get(address),
                                                     pid)])
            definition = parse(p["definition"], {})
            out.append({
                "part_id": pid, "name": p["name"], "node_id": p["node_id"],
                "node_key": p["node_key"],
                "orchestration_id": p["orchestration_id"],
                "status": p["status"], "ordinal": p["ordinal"],
                "definition_sha256": p["definition_sha256"],
                "definition_holds": digest(canon(definition).encode("utf-8"))
                == p["definition_sha256"],
                "declared_by": p["created_by_decision"],
                "declaration": declared_in.get(p["created_by_decision"]),
                "reasoning_recorded": p["created_by_reasoning"] in digests,
                "supersedes": p["supersedes_part_id"],
                "superseded_by": p["superseded_by_part_id"],
                "events": log.get(pid, []), "bindings": bindings,
                "sequences": states, "assignments": assigned,
                "results": results, "shown": sorted(views.get(pid, [])),
                "source": self.pref("work_parts", p)})
        projections = []
        for r in self.intel.rows("SELECT * FROM decomposition_projections"
                                 " ORDER BY recorded_utc, projection_id"):
            projections.append({
                "projection_id": r["projection_id"],
                "orchestration_id": r["orchestration_id"],
                "verdict": r["verdict"],
                "new_units": parse(r["new_units"], []),
                "need": parse(r["need"], {}),
                "headroom": parse(r["headroom"], {}),
                "source": self.pref("decomposition_projections", r)})
        return {"parts": out, "projections": projections}

    def mail(self):
        """D-TF-82, re-derived on the verifier's own reading: every message
        with its events, its body hashed again and its id digested again;
        the sessions and runs the mailboxes belong to; every delivery with
        the staged bytes and the inbox index read again from the store;
        every collected outbox file read again; the forwards, actions,
        notices with their intervals, and the roles' reasoning records read
        again; for a message its session is said to have read, what the
        session's own admitted transcript shows, in the bytes the read
        names; and for a message its session answered, what that transcript
        showed when the answer was collected (D-TF-83)."""
        sessions = {}
        for r in self.intel.rows(
                "SELECT pa.attempt_id, pa.assignment_id, pa.sequence_id,"
                " pa.objective_id, pa.capability, pa.role, pa.selected_utc,"
                " b.node_id, n.orchestration_id FROM project_assignments pa"
                " LEFT JOIN orchestration_authority_bindings b ON"
                " b.sequence_id = pa.sequence_id LEFT JOIN orchestration_nodes"
                " n ON n.node_id = b.node_id WHERE pa.attempt_id IS NOT NULL"
                " ORDER BY pa.selected_utc, pa.assignment_id"):
            if r["attempt_id"] not in sessions:
                sessions[r["attempt_id"]] = r
        runs = {r["orchestration_id"]: r["objective_id"]
                for r in self.intel.rows("SELECT orchestration_id,"
                                         " objective_id FROM"
                                         " orchestration_runs")}
        witnesses, texts = {}, {}

        def witness(attempt_id):
            if attempt_id not in witnesses:
                found = self.auth.rows(
                    "SELECT content_sha256 FROM attempt_witnesses WHERE"
                    " attempt_id = ? AND witness_kind = 'obj-13' ORDER BY"
                    " admitted_utc, admission_id", (attempt_id,))
                address = addr(found[-1]["content_sha256"]) if found else None
                witnesses[attempt_id] = (address, self.store.get(address)
                                         if address else None)
            return witnesses[attempt_id]

        def text_of(attempt_id, upto=None):
            """The session's transcript as text, or its first ``upto``
            bytes as text."""
            if (attempt_id, upto) not in texts:
                data = witness(attempt_id)[1]
                texts[(attempt_id, upto)] = mail_text(
                    data[:upto] if data is not None and upto is not None
                    else data)
            return texts[(attempt_id, upto)]

        messages = []
        for r in self.intel.rows("SELECT * FROM mail_messages ORDER BY"
                                 " mailbox, ordinal"):
            events = [[e["status"], e["recorded_utc"], e["actor"],
                       parse(e["evidence"], None)]
                      for e in self.intel.rows(
                          "SELECT * FROM mail_events WHERE message_id = ?"
                          " ORDER BY event_id", (r["message_id"],))]
            body = r["body"] or ""
            read = answered = None
            box_kind, _sep, box_id = str(r["mailbox"]).partition("@")
            if box_kind == "SESSION" and "OBSERVED_READ" in [
                    e[0] for e in events]:
                said = [e[3] for e in events if e[0] == "OBSERVED_READ"][0]
                named = said.get("transcript_prefix") \
                    if isinstance(said, dict) else None
                address, data = witness(box_id)
                prefix = None
                if isinstance(named, dict):
                    # D-TF-83: the read names the bytes it was observed in;
                    # the admitted transcript must begin with them.
                    length = named.get("bytes")
                    begins = data is not None and isinstance(length, int) \
                        and 0 <= length <= len(data) and \
                        digest(data[:length]) == addr(named.get("sha256"))
                    prefix = {"bytes": length, "sha256": named.get("sha256"),
                              "holds": begins}
                    text = text_of(box_id, length) if begins else None
                else:
                    text = text_of(box_id)
                seen, total = mail_seen(body, text)
                read = {"transcript": address, "prefix": prefix,
                        "id_seen": text is not None and
                        r["message_id"] in text,
                        "lines_seen": seen, "lines_total": total}
            answered_at = [e for e in events if e[0] == "RESPONDED"]
            if box_kind == "SESSION" and answered_at:
                # D-TF-83: the transcript as the provider had written it
                # when the session's answer was collected.
                status, when, _actor, ev = answered_at[0]
                address, data = witness(box_id)
                upto = mail_upto(data, when)
                text = text_of(box_id, len(upto)) if upto is not None \
                    else None
                seen, total = mail_seen(body, text)
                answered = {"reply": ev.get("reply")
                            if isinstance(ev, dict) else None,
                            "until": when, "transcript": address,
                            "bytes": None if upto is None else len(upto),
                            "id_seen": text is not None and
                            r["message_id"] in text,
                            "lines_seen": seen, "lines_total": total}
            messages.append({
                "message_id": r["message_id"], "mailbox": r["mailbox"],
                "ordinal": r["ordinal"],
                "previous_message_id": r["previous_message_id"],
                "sender": r["sender"], "recipient": r["recipient"],
                "kind": r["kind"], "scope": r["scope"],
                "notice_id": r["notice_id"],
                "in_reply_to": r["in_reply_to"],
                "forward_of": r.get("forward_of"),
                "body_sha256": r["body_sha256"],
                "body_holds": digest(body.encode("utf-8")) ==
                r["body_sha256"],
                "id_holds": mail_id(r) == r["message_id"],
                "objective_id": r["objective_id"],
                "orchestration_id": r["orchestration_id"],
                "requires_response": bool(r.get("requires_response")),
                "created_utc": r["created_utc"], "status": r["status"],
                "sender_binding": parse(r.get("sender_binding"), None),
                "origin": parse(r.get("origin"), None),
                "events": events, "read": read, "answered_read": answered,
                "source": self.pref("mail_messages", r)})
        deliveries = []
        for r in self.intel.rows("SELECT * FROM mail_deliveries ORDER BY"
                                 " staged_utc, delivery_id"):
            data = self.store.get(r["address"]) if r["address"] else None
            index = self.store.get(r["index_address"]) \
                if r["index_address"] else None
            shown = parse(data.decode("utf-8", "replace"), {}) \
                if data is not None else {}
            listed = parse(index.decode("utf-8", "replace"), {}) \
                if index is not None else {}
            if not isinstance(shown, dict):
                shown = {}
            if not isinstance(listed, dict):
                listed = {}
            pairs = [[m.get("message_id"), m.get("sha256")]
                     for m in listed.get("messages") or []
                     if isinstance(m, dict)]
            deliveries.append({
                "delivery_id": r["delivery_id"],
                "message_id": r["message_id"], "attempt_id": r["attempt_id"],
                "call_id": r["call_id"], "mode": r["mode"],
                "file_name": r["file_name"],
                "delivery_sha256": r["delivery_sha256"],
                "bytes_hold": data is not None and digest(data) ==
                r["delivery_sha256"],
                "file_message_id": shown.get("message_id"),
                "file_body_sha256": digest(shown["body"].encode("utf-8"))
                if isinstance(shown.get("body"), str) else None,
                "index_sha256": r["index_sha256"],
                "index_holds": index is not None and digest(index) ==
                r["index_sha256"],
                "index_lists": [r["message_id"], r["delivery_sha256"]]
                in pairs,
                "staged_utc": r["staged_utc"],
                "delivered_utc": r["delivered_utc"],
                "source": self.pref("mail_deliveries", r)})
        collections = []
        for r in self.intel.rows("SELECT * FROM mail_collections ORDER BY"
                                 " collected_utc, collection_id"):
            data = self.store.get(r["address"]) if r["address"] else None
            sent = parse(data.decode("utf-8-sig", "replace"), {}) \
                if data is not None else {}
            if not isinstance(sent, dict):
                sent = {}
            collections.append({
                "collection_id": r["collection_id"],
                "attempt_id": r["attempt_id"], "call_id": r["call_id"],
                "file_name": r["file_name"], "file_sha256": r["file_sha256"],
                "bytes_hold": data is not None and digest(data) ==
                r["file_sha256"],
                "file_body_sha256": digest(sent["body"].encode("utf-8"))
                if isinstance(sent.get("body"), str) else None,
                "verdict": r["verdict"], "reason": r["reason"],
                "message_id": r["message_id"],
                "collected_utc": r["collected_utc"],
                "source": self.pref("mail_collections", r)})
        forwards = []
        for r in self.intel.rows("SELECT * FROM mail_forwards ORDER BY"
                                 " created_utc, forward_id"):
            entry = {k: r[k] for k in (
                "forward_id", "original_message_id", "original_sender",
                "original_recipient", "original_body_sha256", "forwarded_by",
                "destination", "reason", "forward_message_id",
                "reasoning_id", "created_utc")}
            entry["source"] = self.pref("mail_forwards", r)
            forwards.append(entry)
        actions = []
        for r in self.intel.rows("SELECT * FROM mail_actions ORDER BY"
                                 " created_utc, action_id"):
            entry = {k: r[k] for k in (
                "action_id", "message_id", "mailbox", "actor",
                "reasoning_id", "action", "outgoing_message_id",
                "content_sha256", "recipient", "reason", "created_utc")}
            entry["effect"] = parse(r["effect"], None)
            entry["source"] = self.pref("mail_actions", r)
            actions.append(entry)
        notices = []
        for r in self.intel.rows("SELECT * FROM mail_notices ORDER BY"
                                 " created_utc, notice_id"):
            entry = {k: r[k] for k in (
                "notice_id", "sender", "scope", "target", "objective_id",
                "orchestration_id", "body_sha256", "created_utc",
                "expires_utc", "closed_utc", "closed_status")}
            entry["intervals"] = [
                [i["start_utc"], i["end_utc"], i["kind"]]
                for i in self.intel.rows(
                    "SELECT * FROM mail_notice_intervals WHERE notice_id = ?"
                    " ORDER BY start_utc", (r["notice_id"],))]
            entry["source"] = self.pref("mail_notices", r)
            notices.append(entry)
        reasoning = []
        for r in self.intel.rows("SELECT * FROM mail_reasoning ORDER BY"
                                 " recorded_utc, reasoning_id"):
            data = self.store.get(r["address"])
            record = parse(data.decode("utf-8", "replace"), {}) \
                if data is not None else {}
            if not isinstance(record, dict):
                record = {}
            reasoning.append({
                "reasoning_id": r["reasoning_id"],
                "input_digest": r["input_digest"], "role": r["role"],
                "mailbox": r["mailbox"], "address": r["address"],
                "message_ids": parse(r["message_ids"], []),
                "record_present": data is not None,
                "record_names": [[m.get("message_id"), m.get("body_sha256")]
                                 for m in record.get("messages") or []
                                 if isinstance(m, dict)],
                "recorded_utc": r["recorded_utc"],
                "source": self.pref("mail_reasoning", r)})
        return {"messages": messages, "deliveries": deliveries,
                "collections": collections, "forwards": forwards,
                "actions": actions, "notices": notices,
                "reasoning": reasoning,
                "sessions": [{k: s[k] for k in (
                    "attempt_id", "assignment_id", "sequence_id",
                    "objective_id", "orchestration_id", "node_id",
                    "capability", "role", "selected_utc")}
                    for _a, s in sorted(sessions.items())] if messages
                else [],
                "runs": [[k, runs[k]] for k in sorted(runs)] if messages
                else []}

    def launches(self):
        """D-TF-80, re-derived on the verifier's own reading: each launch's
        recorded identities, its configuration's bytes from the store
        hashed again, the routing section and the route instructions read
        again from them, and the requirement set's digest again."""
        table = self.intel.one("SELECT name FROM sqlite_master WHERE type ="
                               " 'table' AND name = 'launch_identities'")
        if table is None:
            return {"launches": []}
        out = []
        for r in self.intel.rows("SELECT * FROM launch_identities ORDER BY"
                                 " started_utc, launch_id"):
            identity = parse(r["configuration"], {})
            reqs = parse(r["requirements"], {})
            data = self.store.get(r["configuration_address"])
            config = parse(data.decode("utf-8", "replace"), None) \
                if data is not None else None
            is_config = isinstance(config, dict)
            out.append({
                "launch_id": r["launch_id"], "started_utc": r["started_utc"],
                "command": r["command"], "code": parse(r["code"], {}),
                "data": parse(r["data"], {}), "configuration": identity,
                "configuration_address": r["configuration_address"],
                "requirements": reqs,
                "configuration_present": data is not None,
                "configuration_holds": data is not None
                and digest(data) == identity.get("effective_sha256"),
                "routing_holds": is_config and digest(canon(
                    config.get("routing") or {}).encode("utf-8"))
                == identity.get("routing_sha256"),
                "routes_from_configuration": configured_instructions(config)
                if is_config else None,
                "requirements_hold": digest(canon(
                    reqs.get("files") or []).encode("utf-8"))
                == reqs.get("set_sha256"),
                "source": self.pref("launch_identities", r)})
        return {"launches": out}

    def environment(self):
        """D-TF-81, re-derived on the verifier's own reading: each
        env_mismatch halt from the journal, the record's constraints and
        the capture; the evidence recorded for it; the diagnoses asked for
        it; the launches' evidence; the registered closures' pins."""
        def has(snap, table):
            return snap.one("SELECT name FROM sqlite_master WHERE type ="
                            " 'table' AND name = ?", (table,)) is not None

        evidence = {}
        if has(self.intel, "environment_evidence"):
            for r in self.intel.rows("SELECT * FROM environment_evidence"):
                evidence[r["evidence_id"]] = r
        # Work order 4: the runtime's own diagnosis of each piece of
        # evidence, the first recorded for it.
        diagnosed = {}
        if has(self.intel, "environment_diagnoses"):
            for r in sorted(self.intel.rows(
                    "SELECT * FROM environment_diagnoses"),
                    key=lambda r: (r["recorded_utc"], r["diagnosis_id"])):
                diagnosed.setdefault(r["evidence_id"], r)

        def diagnosis(eid):
            r = diagnosed.get(eid)
            if r is None:
                return None
            body = parse(r["diagnosis"], {})
            body = body if isinstance(body, dict) else {}
            ev = evidence.get(eid)
            return {"diagnosis_id": r["diagnosis_id"], "cause": r["cause"],
                    "statement": body.get("statement"),
                    "differs": body.get("differs") or [],
                    "bound": ev is not None and body.get(
                        "evidence_sha256") == digest(
                            (ev["facts"] or "").encode("utf-8")),
                    "source": self.pref("environment_diagnoses", r)}
        asked = {}
        if has(self.intel, "orchestration_engineering_bindings"):
            for b in self.intel.rows(
                    "SELECT * FROM orchestration_engineering_bindings ORDER"
                    " BY engineering_request_id"):
                ctx = parse(b["resource_context"], {})
                if isinstance(ctx, dict) and ctx.get("kind") == \
                        "verification" and ctx.get("sequence_id"):
                    asked.setdefault(ctx["sequence_id"], []).append(b)
        pins = []
        if has(self.auth, "objects"):
            for kind in ("VerifierRegistration", "TransformRegistration"):
                for o in self.auth.rows("SELECT content_address FROM objects"
                                        " WHERE kind = ? ORDER BY minted_utc",
                                        (kind,)):
                    data = self.store.get(o["content_address"])
                    closure = (parse(data.decode("utf-8", "replace"), {})
                               if data else {}).get("closure") or {}
                    if closure.get("kind") == "python" and \
                            closure.get("interpreter_id"):
                        pins.append(closure["interpreter_id"])
        halts = []
        entries = self.auth.rows(
            "SELECT seq, payload, appended_utc FROM transition_journal"
            " ORDER BY seq") if has(self.auth, "transition_journal") else []
        for e in entries:
            p = parse(e["payload"], {})
            if p.get("machine") != "sequence" or p.get("rule") != "t-s12" \
                    or (p.get("facts") or {}).get("reason") != \
                    "env_mismatch":
                continue
            sid = p.get("subject_id")
            seq = self.auth.one("SELECT record_hash FROM sequences WHERE"
                                " sequence_id = ?", (sid,)) or {}
            rec = self.auth.one("SELECT content_address FROM records WHERE"
                                " record_hash = ?",
                                (seq.get("record_hash"),)) or {}
            data = self.store.get(rec.get("content_address"))
            record = parse(data.decode("utf-8", "replace"), {}) \
                if data else {}
            captures = self.auth.rows(
                "SELECT ae.attempt_id, ae.content_sha256, ae.admitted_utc,"
                " ae.admission_id FROM attempt_environments ae, attempts a"
                " WHERE a.attempt_id = ae.attempt_id AND a.sequence_id = ?",
                (sid,))
            cap = max(captures, key=lambda c: (c["admitted_utc"],
                                               c["admission_id"])) \
                if captures else {}
            data = self.store.get(cap.get("content_sha256"))
            interp = (parse(data.decode("utf-8", "replace"), {})
                      if data else {}).get("interpreter") or {}
            captured = {"implementation": interp.get("implementation"),
                        "version": interp.get("version")}
            required = env_constraints(record)
            admitted = all(
                (not c["implementations"]
                 or captured["implementation"] in c["implementations"])
                and (not c["versions"] or captured["version"] in c["versions"])
                for c in required)
            verdict = "INTERPRETER_MISMATCH" if required and not admitted \
                else "OTHER_MISMATCH"
            attempt_id = cap.get("attempt_id")
            eid = "ev_" + digest(canon({"kind": "HALT", "subject":
                                        attempt_id}).encode("utf-8"))[7:39]
            ev = evidence.get(eid)
            ev_facts = parse(ev["facts"], {}) if ev else {}
            diagnoses = []
            for b in asked.get(sid, []):
                meta = parse(b["route_metadata"], {}) \
                    if b["adopted_utc"] else {}
                diagnoses.append({
                    "request_id": b["engineering_request_id"],
                    "adopted": bool(b["adopted_utc"]),
                    "verdict": meta.get("verdict"),
                    "names_interpreter": mentions_interpreter(
                        meta.get("note"), required, captured)
                    if b["adopted_utc"] else None})
            halts.append({
                "sequence_id": sid, "journal_seq": e["seq"],
                "halted_utc": e["appended_utc"], "attempt_id": attempt_id,
                "required": required, "captured": captured,
                "verdict": verdict,
                "evidence": None if ev is None else {
                    "evidence_id": eid, "verdict": ev["verdict"],
                    "required": ev_facts.get("required"),
                    "captured": ev_facts.get("captured"),
                    "source": self.pref("environment_evidence", ev)},
                "runtime_diagnosis": diagnosis(eid),
                "diagnoses": diagnoses})
        launches = []
        for eid in sorted(evidence):
            r = evidence[eid]
            if r["kind"] != "LAUNCH":
                continue
            f = parse(r["facts"], {})
            launches.append({
                "evidence_id": eid, "launch_id": r["subject"],
                "recorded_utc": r["recorded_utc"], "verdict": r["verdict"],
                "live": f.get("live"),
                "pins": sorted(p.get("interpreter_id")
                               for p in f.get("closure_pins") or []),
                "refusing": f.get("closures_refusing_live") or [],
                "excluded": f.get("contracts_requiring_another_interpreter")
                or [],
                "diagnosis": diagnosis(eid),
                "source": self.pref("environment_evidence", r)})
        return {"halts": halts, "launches": launches,
                "closure_pins": sorted(pins)}


    def publication(self):
        """D-TF-92, re-derived on the verifier's own reading: each unit of
        an orchestrated run (ORCHESTRATOR_ELEVATED or DIRECT) bound to a
        sequence the journal shows VERIFIED whose verified attempt froze a
        SOURCE_MODIFYING candidate, with what authority, the plan and the
        store hold of it; and the runtime's wait records."""
        def has(snap, table):
            return snap.one("SELECT name FROM sqlite_master WHERE type ="
                            " 'table' AND name = ?", (table,)) is not None

        records = []
        for r in sorted(self.intel.rows("SELECT * FROM meta"),
                        key=lambda r: r["key"]):
            key = r["key"] or ""
            if not key.startswith(PUBLICATION_RECORD_KINDS):
                continue
            body = parse(r["value"], {})
            body = body if isinstance(body, dict) else {}
            records.append({
                "key": key,
                "kind": "WAIT" if key.startswith(PUBLICATION_RECORD_KINDS[0])
                else "SHOWN",
                "orchestration_id": body.get("orchestration_id"),
                "objective_id": body.get("objective_id"),
                "recorded_utc": body.get("recorded_utc"),
                "input_digest": body.get("input_digest"),
                "units": [pw_unit(u) for u in body.get("units") or []],
                "source": self.pref("meta", r)})
        effects = self.effects() if has(self.auth, "effect_intents") else []
        if not (has(self.intel, "orchestration_runs") and
                has(self.auth, "attempt_candidates")):
            return {"waits": [], "records": records, "effects": effects}
        # C47: Git is read for a moved target in the repository the standing
        # scope names, then in the scan's own.
        scope_meta = self.intel.one("SELECT value FROM meta WHERE key = ?",
                                    (SU_SCOPE_META,)) \
            if has(self.intel, "meta") else None
        scope_value = parse(scope_meta["value"], {}) if scope_meta else {}
        held_by = [((scope_value if isinstance(scope_value, dict) else {})
                    .get("repository") or {}).get("path"), self.repo]
        moved_rows = {r["event_key"]: r for r in self.intel.rows(
            "SELECT * FROM workforce_events WHERE event_key LIKE ?",
            (PW_MOVED_KEY + "%",))} if has(self.intel, "workforce_events") \
            else {}
        # C48: the operator's recorded refusals, by key.
        declined_rows = {r["key"]: r for r in self.intel.rows(
            "SELECT * FROM meta") if (r["key"] or "").startswith(
                PW_DECLINED_KEY)} if has(self.intel, "meta") else {}
        verified, left, granted = {}, {}, {}
        for e in self.auth.rows("SELECT seq, payload, appended_utc FROM"
                                " transition_journal ORDER BY seq"):
            if "VERIFIED" not in (e["payload"] or "") and \
                    "grant-permit" not in (e["payload"] or ""):
                continue
            p = parse(e["payload"], {})
            sid = p.get("subject_id")
            if p.get("machine") == "sequence" and \
                    p.get("to_state") == "VERIFIED":
                verified.setdefault(sid, e["appended_utc"])
            elif p.get("machine") == "sequence" and \
                    p.get("from_state") == "VERIFIED" and sid in verified:
                left.setdefault(sid, e["appended_utc"])
            elif p.get("machine") == "standing_permit_state" and \
                    p.get("rule") == "ch2:grant-permit":
                granted.setdefault(sid, e["appended_utc"])
        runs = [r for r in self.intel.rows(
            "SELECT * FROM orchestration_runs ORDER BY created_utc,"
            " orchestration_id") if r.get("mode") in PUBLICATION_MODES]
        waits = []
        for run in runs:
            obj = self.intel.one("SELECT status, completed_utc FROM objectives"
                                 " WHERE objective_id = ?",
                                 (run["objective_id"],)) or {}
            for n in self.intel.rows(
                    "SELECT * FROM orchestration_nodes WHERE"
                    " orchestration_id = ? ORDER BY created_utc, rowid",
                    (run["orchestration_id"],)):
                for b in self.intel.rows(
                        "SELECT * FROM orchestration_authority_bindings WHERE"
                        " node_id = ? ORDER BY binding_ordinal, rowid",
                        (n["node_id"],)):
                    sid = b.get("sequence_id")
                    if not sid or sid not in verified:
                        continue
                    seq = self.auth.one("SELECT * FROM sequences WHERE"
                                        " sequence_id = ?", (sid,))
                    attempts = self.auth.rows(
                        "SELECT rowid AS r, attempt_id, state, created_utc"
                        " FROM attempts WHERE sequence_id = ? ORDER BY rowid",
                        (sid,))
                    done = [a for a in attempts if a["state"] == "VERIFIED"]
                    att = done[-1] if done else None
                    cand = self.auth.one(
                        "SELECT * FROM attempt_candidates WHERE attempt_id"
                        " = ?", (att["attempt_id"],)) if att else None
                    if seq is None or cand is None or \
                            cand.get("finalization_class") != \
                            "SOURCE_MODIFYING":
                        continue
                    arts = self.auth.rows(
                        "SELECT rowid AS r, content_sha256 FROM"
                        " attempt_artifacts WHERE attempt_id = ?",
                        (att["attempt_id"],))
                    art = max(arts, key=lambda a: a["r"]) if arts else None
                    data = self.store.get(art["content_sha256"]) if art \
                        else None
                    rec = self.auth.one("SELECT content_address FROM records"
                                        " WHERE record_hash = ?",
                                        (seq["record_hash"],)) or {}
                    rdata = self.store.get(rec.get("content_address"))
                    record = parse(rdata.decode("utf-8", "replace"), {}) \
                        if rdata else {}
                    record = record if isinstance(record, dict) else {}
                    permit = self.auth.one("SELECT * FROM permit_state WHERE"
                                           " sequence_id = ?", (sid,))
                    decisions = []
                    for p in self.intel.rows(
                            "SELECT * FROM proposals WHERE origin_id = ?"
                            " ORDER BY created_utc, proposal_id",
                            (n["node_id"],)):
                        if p["class"] not in PW_DECISIONS:
                            continue
                        body = parse(p["body"], {})
                        effect = (body if isinstance(body, dict) else {}
                                  ).get("effect") or {}
                        decisions.append([p["proposal_id"], p["class"],
                                          p["status"], p["created_utc"],
                                          effect.get("by")])
                    intents = self.auth.rows(
                        "SELECT * FROM effect_intents WHERE sequence_id = ?",
                        (sid,))
                    intents.sort(key=lambda i: (i["created_utc"] or "",
                                                i["intent_id"]))
                    row = moved_rows.get("%s%s:%s" % (PW_MOVED_KEY, sid,
                                                      att["attempt_id"]))
                    moved = None
                    if row is not None:
                        mf = parse(row["facts"], {})
                        mf = mf if isinstance(mf, dict) else {}
                        moved = {
                            "event_key": row["event_key"],
                            "recorded_utc": row["recorded_utc"],
                            "attempt_id": mf.get("attempt_id"),
                            "target_ref": mf.get("target_ref"),
                            "expected_old": mf.get("expected_old"),
                            "observed": mf.get("observed"),
                            "new_value": mf.get("new_value"),
                            "descends": pw_descends(
                                held_by, mf.get("expected_old"),
                                mf.get("observed")),
                            "source": self.pref("workforce_events", row)}
                    drow = declined_rows.get("%s%s:%s" % (
                        PW_DECLINED_KEY, sid, att["attempt_id"]))
                    declined = None
                    if drow is not None:
                        dv = parse(drow["value"], {})
                        dv = dv if isinstance(dv, dict) else {}
                        declined = {
                            "key": drow["key"],
                            "recorded_utc": dv.get("recorded_utc"),
                            "sequence_id": dv.get("sequence_id"),
                            "attempt_id": dv.get("attempt_id"),
                            "candidate_commit": dv.get("candidate_commit"),
                            "candidate_tree": dv.get("candidate_tree"),
                            "words": dv.get("words"),
                            "reason": dv.get("reason"),
                            "given_through": dv.get("given_through"),
                            "source": self.pref("meta", drow)}
                    waits.append({
                        "node_id": n["node_id"], "node_key": n["node_key"],
                        "node_status": n["status"],
                        "orchestration_id": run["orchestration_id"],
                        "run_mode": run["mode"], "run_status": run["status"],
                        "run_completed_utc": run.get("completed_utc"),
                        "objective_id": run["objective_id"],
                        "objective_status": obj.get("status"),
                        "objective_completed_utc": obj.get("completed_utc"),
                        "binding_id": b["binding_id"],
                        "binding_ordinal": b["binding_ordinal"],
                        "binding_status": b["status"],
                        "binding_superseded_utc": b.get("superseded_utc"),
                        "sequence_id": sid, "sequence_state": seq["state"],
                        "verified_utc": verified[sid],
                        "left_verified_utc": left.get(sid),
                        "attempt_id": att["attempt_id"],
                        "attempts": [[a["attempt_id"], a["state"],
                                      a["created_utc"]] for a in attempts],
                        "candidate": {
                            "admission_id": cand["admission_id"],
                            "receipt_sha256": cand["content_sha256"],
                            "tree": cand.get("candidate_tree"),
                            "admitted_utc": cand["admitted_utc"]},
                        "result_effect": pw_effect(
                            data.decode("utf-8", "replace") if data else ""),
                        "record_target": (record.get("source_domain") or {}
                                          ).get("target_ref"),
                        "verifications": sorted(
                            [v["assertion_id"], v["outcome"],
                             v["receipt_sha256"]] for v in self.auth.rows(
                                "SELECT * FROM attempt_verifications WHERE"
                                " attempt_id = ?", (att["attempt_id"],))),
                        "permit": None if permit is None else {
                            "permitted_uses": permit["permitted_uses"],
                            "consumed_uses": permit["consumed_uses"],
                            "reserved_uses": permit["reserved_uses"],
                            "granted_utc": granted.get(sid)},
                        "intents": [[i["intent_id"], i["attempt_id"],
                                     i.get("target"), i.get("expected_old"),
                                     i.get("new_value"), i["state"],
                                     i["created_utc"]] for i in intents],
                        "decisions": decisions,
                        "target_moved": moved,
                        "declined": declined,
                        "source": self.pref(
                            "orchestration_authority_bindings", b)})
        return {"waits": waits, "records": records, "effects": effects}

    def effects(self):
        """D-TF-104, re-derived on the verifier's own reading: each
        publication begun, as authority's rows and journal have it."""
        tables = {name: {r["name"] for r in snap.rows(
            "SELECT name FROM sqlite_master WHERE type = 'table'")}
            for name, snap in (("auth", self.auth), ("intel", self.intel))}
        said = {}
        for e in self.auth.rows("SELECT payload FROM transition_journal"
                                " ORDER BY seq"):
            if "effect_intent" not in (e["payload"] or ""):
                continue
            p = parse(e["payload"], {})
            seen = (p.get("facts") or {}).get("observation") if isinstance(
                p, dict) and p.get("machine") == "effect_intent" else None
            if seen:
                said[p.get("subject_id")] = seen
        uses = {r["reservation_id"]: r["state"] for r in self.auth.rows(
            "SELECT * FROM reservations")} \
            if "reservations" in tables["auth"] else {}
        status = {}
        if "orchestration_authority_bindings" in tables["intel"]:
            for b in self.intel.rows("SELECT * FROM"
                                     " orchestration_authority_bindings ORDER"
                                     " BY rowid"):
                status[b["sequence_id"]] = b["status"]
        seqs = {s["sequence_id"]: s for s in self.auth.rows(
            "SELECT * FROM sequences")}
        return [{"intent_id": i["intent_id"],
                 "sequence_id": i["sequence_id"],
                 "attempt_id": i["attempt_id"], "target": i.get("target"),
                 "expected_old": i.get("expected_old"),
                 "new_value": i.get("new_value"), "state": i["state"],
                 "created_utc": i["created_utc"],
                 "observation": said.get(i["intent_id"]),
                 "reservation": uses.get(i.get("reservation_id")),
                 "sequence_state": (seqs.get(i["sequence_id"]) or {}).get(
                     "state"),
                 "replaced": status.get(i["sequence_id"]) in (
                     "FAILED", "SUPERSEDED"),
                 "source": self.aref("effect_intents", i)}
                for i in self.auth.rows("SELECT * FROM effect_intents ORDER"
                                        " BY rowid")
                if i.get("effect_id") == PE_EFFECT]

    def engineering(self):
        """D-TF-94, re-derived on the verifier's own reading: each
        ENGINEER_ELEVATED run with its objective's contract work, the
        findings of its reviews, the budget's refusals since the run began
        and the outcome the runtime recorded for it."""
        def has(snap, table):
            return snap.one("SELECT name FROM sqlite_master WHERE type ="
                            " 'table' AND name = ?", (table,)) is not None

        if not has(self.intel, "orchestration_runs"):
            return {"runs": []}
        proposals = self.intel.rows("SELECT * FROM proposals ORDER BY"
                                    " created_utc, rowid")
        said = {}
        for a in self.intel.rows("SELECT sequence_id, execution FROM"
                                 " project_assignments ORDER BY sequence_id,"
                                 " attempt_ordinal"):
            execution = parse(a["execution"], {})
            r = execution.get("review") if isinstance(execution, dict) \
                else None
            if isinstance(r, dict):
                said[a["sequence_id"]] = r
        found = {}
        for f in self.intel.rows("SELECT finding_id, sequence_id,"
                                 " consumed_in_cycle FROM findings ORDER BY"
                                 " finding_id"):
            found.setdefault(f["sequence_id"], []).append(
                [f["finding_id"], f["consumed_in_cycle"]])
        seqs = {s["sequence_id"]: s for s in self.auth.rows(
            "SELECT sequence_id, state, record_hash FROM sequences")}
        last = {}
        for a in self.auth.rows("SELECT sequence_id, attempt_id FROM attempts"
                                " ORDER BY rowid"):
            last[a["sequence_id"]] = a["attempt_id"]
        outcomes = {m["key"]: m for m in self.intel.rows(
            "SELECT * FROM meta WHERE key LIKE 'outcome:%'")}
        objectives = {o["objective_id"]: o for o in self.intel.rows(
            "SELECT objective_id, status FROM objectives")}
        runs = []
        for run in self.intel.rows("SELECT * FROM orchestration_runs ORDER BY"
                                   " created_utc, orchestration_id"):
            if run["mode"] != ER_MODE:
                continue
            oid = run["objective_id"]
            work, findings = [], {}
            waits = [[p["proposal_id"], p["cycle_id"], p["created_utc"],
                      p["status"]] for p in proposals
                     if p["objective_id"] == oid and p["class"] == ER_WAIT]
            for p in proposals:
                if p["objective_id"] != oid or p["class"] not in ER_CLASSES \
                        or p["status"] not in ER_STATUSES:
                    continue
                body = parse(p["body"], {})
                body = body if isinstance(body, dict) else {}
                sid = p["sequence_id"]
                seq = seqs.get(sid) if sid else None
                review = None
                if p["class"] == "REQUEST_REVIEW" and sid:
                    if sid in said:
                        review = {"verdict": said[sid].get("verdict")
                                  or "NOT_STATED",
                                  "judgment": said[sid].get("judgment"),
                                  "attempt_id": last.get(sid)}
                    findings[sid] = list(found.get(sid) or [])
                review_of = body.get("review_of")
                prov = body.get("provenance")
                named = (prov.get("findings") or []) \
                    if isinstance(prov, dict) else []
                work.append({
                    "proposal_id": p["proposal_id"], "class": p["class"],
                    "status": p["status"], "cycle_id": p["cycle_id"],
                    "sequence_id": sid,
                    "state": seq["state"] if seq else None,
                    "record_hash": seq["record_hash"] if seq else None,
                    "review_of": review_of.get("record_hash")
                    if isinstance(review_of, dict) else None,
                    "provenance_findings": sorted(
                        f for f in named if isinstance(f, str)),
                    "review": review,
                    "source": self.pref("proposals", p)})
            start = run["created_utc"] or ""
            refused = sorted(
                (p for p in proposals
                 if p["objective_id"] == oid and p["status"] == "REJECTED"
                 and (p["created_utc"] or "") >= start
                 and ((p["note"] or "").lower().startswith("budget:")
                      or (p["note"] or "").lower().startswith(
                          ER_REPAIRS_SPENT.lower()))),
                key=lambda p: (p["created_utc"] or "", p["proposal_id"]))
            meta = outcomes.get("outcome:" + run["orchestration_id"])
            runs.append({
                "orchestration_id": run["orchestration_id"],
                "objective_id": oid,
                "objective_status": (objectives.get(oid) or {}).get("status"),
                "run_status": run["status"],
                "run_created_utc": run["created_utc"],
                "run_completed_utc": run.get("completed_utc"),
                "work": work, "review_findings": findings,
                "waits": waits,
                "refused_for_budget": [p["proposal_id"] for p in refused],
                "recorded": er_stated(parse(meta["value"], None))
                if meta else None,
                "recorded_source": self.pref("meta", meta)
                if meta else None})
        return {"runs": runs}

    def seats(self):
        """D-TF-106, re-derived on the verifier's own reading: the seats,
        the workforce decisions, and the demonstrations they rest on (and
        every qualifying one) with the judgments of exactly their records."""
        tables = {r["name"] for r in self.intel.rows(
            "SELECT name FROM sqlite_master WHERE type = 'table'")}
        if not {"retention_decisions", "capability_demonstrations",
                "taskforce_seats"} <= tables:
            return {"seats": [], "decisions": [], "demonstrations": []}
        stated, where = {}, {}
        for a in self.intel.rows("SELECT * FROM project_assignments ORDER BY"
                                 " sequence_id, attempt_ordinal"):
            where[a["assignment_id"]] = a
            execution = parse(a["execution"], {})
            review = execution.get("review") if isinstance(
                execution, dict) else None
            if isinstance(review, dict):
                stated[a["sequence_id"]] = review
        of_record = {}
        for p in self.intel.rows("SELECT * FROM proposals ORDER BY"
                                 " created_utc, rowid"):
            sid = p["sequence_id"]
            if p["class"] != "REQUEST_REVIEW" or not sid or \
                    sid not in self.accepted:
                continue
            body = parse(p["body"], {})
            of = body.get("review_of") if isinstance(body, dict) else None
            record = of.get("record_hash") if isinstance(of, dict) else of
            review = stated.get(sid) or {}
            if record and review.get("verdict") == "EXAMINED" and \
                    review.get("judgment"):
                of_record.setdefault(record, {})[sid] = [
                    sid, review["judgment"], self.accepted[sid][3]]
        decisions = []
        for c in self.intel.rows("SELECT * FROM retention_decisions ORDER BY"
                                 " decided_utc, rowid"):
            ids = parse(c["demonstration_ids"], [])
            decisions.append({
                "decision_id": c["decision_id"], "kind": c["kind"],
                "specialist_id": c["specialist_id"],
                "seat_id": c["seat_id"], "capability": c["capability"],
                "role": c["role"],
                "demonstration_ids": ids if isinstance(ids, list) else [],
                "decided_by": c["decided_by"],
                "decided_utc": c["decided_utc"],
                "source": self.pref("retention_decisions", c)})
        named = set()
        for c in decisions:
            named.update(c["demonstration_ids"])
        demonstrations = []
        for d in self.intel.rows("SELECT * FROM capability_demonstrations"
                                 " ORDER BY recorded_utc, rowid"):
            if not (d["outcome"] == "QUALIFYING" or
                    d["demonstration_id"] in named):
                continue
            a = where.get(d["assignment_id"]) or {}
            if a.get("orchestration_node_id"):
                unit = "node:" + a["orchestration_node_id"]
            elif a.get("workstream_id"):
                unit = "workstream:" + a["workstream_id"]
            else:
                unit = "sequence:" + str(d["sequence_id"])
            demonstrations.append({
                "demonstration_id": d["demonstration_id"],
                "specialist_id": d["specialist_id"],
                "capability": d["capability"], "role": d["role"],
                "outcome": d["outcome"], "recorded_utc": d["recorded_utc"],
                "sequence_id": d["sequence_id"],
                "attempt_id": d["attempt_id"],
                "record_hash": d["record_hash"], "unit": unit,
                "judgments": sorted(
                    (of_record.get(d["record_hash"]) or {}).values(),
                    key=lambda j: (instant_key(j[2]), j[0])),
                "source": self.pref("capability_demonstrations", d)})
        return {"seats": [{
            "seat_id": s["seat_id"], "specialist_id": s["specialist_id"],
            "capability": s["capability"], "role": s["role"],
            "status": s["status"],
            "retained_since_utc": s["retained_since_utc"],
            "source": self.pref("taskforce_seats", s)}
            for s in self.intel.rows("SELECT * FROM taskforce_seats ORDER BY"
                                     " seat_id")],
            "decisions": decisions, "demonstrations": demonstrations}

    def authority(self):
        """Work order 6 (D-TF-110 to D-TF-119), re-derived on the verifier's
        own reading of the snapshots, the store and Git: the publication
        authority's rows, the permit counters and publication intents, the
        delegations requests and allowances bind, each review bound to an
        obligation, each completed run's recorded policy results, each
        seat-support change with its trigger and demotion, and each
        assignment's place. A table a ledger does not have (one written
        before work order 6's schema 11) reads as empty."""
        names = {
            snap: {r["name"] for r in getattr(self, snap).rows(
                "SELECT name FROM sqlite_master WHERE type = 'table'")}
            for snap in ("auth", "intel")}

        def read(snap, sql):
            if re.search(r"\bFROM\s+(\w+)", sql).group(1) not in names[snap]:
                return []
            return [dict(r) for r in getattr(self, snap).rows(sql)]

        def table(sql):
            return read("auth", sql)

        def plan(sql):
            return read("intel", sql)

        def json_fields(row, names, ref):
            out = dict(row)
            for name, default in names:
                value = parse(row.get(name), default)
                out[name] = default if value is None else value
            out["source"] = ref
            return out

        def line(*args):
            text = git_out(self.repo, *args)
            return text.strip() if text is not None else None

        allowances = [json_fields(r, (("root_commits", []), ("validity", {}),
                                      ("configuration", {}),
                                      ("established_by", {})),
                                  self.aref("publication_allowances", r))
                      for r in table("SELECT * FROM publication_allowances"
                                     " ORDER BY established_utc,"
                                     " allowance_id")]
        by_auth = {}
        for r in table("SELECT * FROM operator_authorization_entries ORDER"
                       " BY entry_id"):
            by_auth.setdefault(r["authorization_id"], []).append(json_fields(
                r, (("root_commits", []),),
                self.aref("operator_authorization_entries", r)))
        authorizations = []
        for r in table("SELECT * FROM operator_authorizations ORDER BY"
                       " recorded_utc, authorization_id"):
            a = json_fields(r, (("operator_word", {}),),
                            self.aref("operator_authorizations", r))
            a["entries"] = by_auth.get(r["authorization_id"], [])
            authorizations.append(a)
        requests = []
        for r in table("SELECT * FROM publication_requests ORDER BY"
                       " recorded_utc, request_id"):
            q = json_fields(r, (("root_commits", []), ("changed_paths", []),
                                ("review", None), ("requested_by", {})),
                            self.aref("publication_requests", r))
            if q["review"] == []:
                q["review"] = None
            diff = git_out(self.repo, "diff", "--name-only", "--no-renames",
                           q["expected_old"], q["candidate_commit"])
            q["git"] = {"tree": line("rev-parse",
                                     q["candidate_commit"] + "^{tree}"),
                        "parent": line("rev-parse",
                                       q["candidate_commit"] + "^"),
                        "changed_paths": None if diff is None else sorted(
                            x.strip() for x in diff.splitlines()
                            if x.strip())}
            requests.append(q)
        permits = [json_fields(r, (("derivation", {}),),
                               self.aref("publication_permits", r))
                   for r in table("SELECT * FROM publication_permits ORDER BY"
                                  " derived_utc, permit_id")]
        evaluations = [json_fields(r, (("reasons", []),),
                                   self.aref("publication_evaluations", r))
                       for r in table("SELECT * FROM publication_evaluations"
                                      " ORDER BY evaluated_utc,"
                                      " evaluation_id")]
        first_grant = {}
        for e in table("SELECT seq, payload FROM transition_journal ORDER BY"
                       " seq"):
            p = parse(e["payload"], {}) or {}
            if p.get("rule") == "ch2:grant-permit" and \
                    p.get("subject_id") not in first_grant:
                first_grant[p.get("subject_id")] = [e["seq"],
                                                    p.get("recorded_utc")]
        counters = []
        for r in table("SELECT * FROM permit_state ORDER BY sequence_id"):
            c = dict(r, source=self.aref("permit_state", r))
            c["granted_seq"], c["granted_utc"] = first_grant.get(
                r["sequence_id"]) or [None, None]
            counters.append(c)
        intents = [{k: r.get(k) for k in (
            "intent_id", "sequence_id", "attempt_id", "state", "target",
            "expected_old", "new_value", "reservation_id", "created_utc")}
            for r in table("SELECT * FROM effect_intents WHERE effect_id ="
                           " 'eff-local-canonical-cas' ORDER BY rowid")]
        hashes = {q["delegation_hash"] for q in requests} | {
            a["delegation_hash"] for a in allowances}
        delegations = {}
        for h in sorted(hashes):
            row = self.auth.one("SELECT content_address FROM objects WHERE"
                                " object_hash = ?", (h,))
            data = self.store.get(row["content_address"]) if row else None
            payload = parse(data.decode("utf-8"), {}) if data else {}
            payload = payload or {}
            delegations[h] = {"delegation_id": payload.get("delegation_id"),
                              "allowed_paths": sorted(
                                  (payload.get("allowed_scope") or {}).get(
                                      "paths") or [])}
        results = {}
        for r in table("SELECT attempt_id, content_sha256 FROM"
                       " attempt_artifacts ORDER BY rowid"):
            results.setdefault(r["attempt_id"], []).append(
                r["content_sha256"])
        review_of = {}
        for p in plan("SELECT sequence_id, body FROM proposals WHERE class ="
                      " 'REQUEST_REVIEW' AND status = 'ADMITTED' AND"
                      " sequence_id IS NOT NULL ORDER BY created_utc,"
                      " rowid"):
            body = parse(p["body"], {}) or {}
            review_of[p["sequence_id"]] = body.get("review_of") or {}
        reviews = []
        for a in plan("SELECT * FROM project_assignments ORDER BY rowid"):
            execution = parse(a["execution"], {}) or {}
            if not isinstance(execution, dict) or \
                    not execution.get("review_obligation"):
                continue
            of = review_of.get(a["sequence_id"]) or {}
            reviews.append({
                "assignment_id": a["assignment_id"],
                "sequence_id": a["sequence_id"],
                "attempt_id": a["attempt_id"],
                "specialist_id": a["specialist_id"],
                "obligation": execution["review_obligation"],
                "grounding": execution.get("review_grounding"),
                "review": execution.get("review"),
                "candidate_review": execution.get("candidate_review"),
                "source_revision": execution.get("source_revision"),
                "reviews_record": of.get("record_hash"),
                "proposal_obligation": of.get("obligation"),
                "result_addresses": results.get(a["attempt_id"], []),
                "selected_utc": a.get("selected_utc"),
                "source": self.pref("project_assignments", a)})
        completed = {r["orchestration_id"]: r["completed_utc"] for r in plan(
            "SELECT orchestration_id, completed_utc FROM orchestration_runs")}
        run_results = []
        for m in plan("SELECT key, value FROM meta WHERE key LIKE"
                      " 'outcome:%' ORDER BY key"):
            recorded = parse(m["value"], {}) or {}
            run = m["key"].split(":", 1)[1]
            for ch in (((recorded.get("basis") or {}).get("change_review")
                        or {}).get("changes") or []):
                if not ch.get("policy_result"):
                    continue
                run_results.append({"run": run,
                                    "node_key": ch.get("node_key"),
                                    "record_hash": ch.get("record_hash"),
                                    "review_policy": ch.get("review_policy"),
                                    "state": ch.get("state"),
                                    "policy_result": ch["policy_result"],
                                    "completed_utc": completed.get(run)})
        changes = [{"event_key": e["event_key"], "seat_id": e["subject_id"],
                    "facts": parse(e["facts"], {}) or {},
                    "recorded_utc": e["recorded_utc"],
                    "source": self.pref("workforce_events", e)}
                   for e in plan("SELECT * FROM workforce_events WHERE"
                                 " event_kind = 'seat_support_changed' ORDER"
                                 " BY event_id")]
        answered = {r["trigger_id"]: r for r in plan(
            "SELECT * FROM stewardship_reasoning ORDER BY recorded_utc,"
            " rowid")}
        triggers = []
        for t in plan("SELECT * FROM stewardship_triggers WHERE origin ="
                      " 'support-reconciliation' ORDER BY created_utc,"
                      " rowid"):
            r = answered.get(t["trigger_id"]) or {}
            triggers.append({
                "trigger_id": t["trigger_id"], "kind": t["trigger_kind"],
                "status": t["status"],
                "before": t["before_demonstration_digest"],
                "after": t["after_demonstration_digest"],
                "affected_pairs": parse(t["affected_pairs"], []),
                "created_utc": t["created_utc"],
                "decisions": parse(r.get("decisions"), None),
                "application": parse(r.get("application"), None),
                "source": self.pref("stewardship_triggers", t)})
        demotions = [{"seat_id": h["seat_id"], "from": h["from_status"],
                      "to": h["to_status"], "recorded_utc": h["recorded_utc"],
                      "source": self.pref("seat_history", h)}
                     for h in plan("SELECT * FROM seat_history WHERE cause ="
                                   " 'support_below_threshold' ORDER BY"
                                   " history_id")]
        state_of = {r["sequence_id"]: r["state"] for r in table(
            "SELECT sequence_id, state FROM sequences")}
        newest_verified = {}
        for r in table("SELECT attempt_id, sequence_id FROM attempts WHERE"
                       " state = 'VERIFIED' ORDER BY rowid"):
            newest_verified[r["sequence_id"]] = r["attempt_id"]
        bound = {}
        for b in plan("SELECT sequence_id, status FROM"
                      " orchestration_authority_bindings WHERE sequence_id IS"
                      " NOT NULL ORDER BY bound_utc, rowid"):
            bound[b["sequence_id"]] = b["status"]
        occupancy = []
        for a in plan("SELECT assignment_id, sequence_id, status,"
                      " selected_utc FROM project_assignments ORDER BY"
                      " rowid"):
            occupancy.append({
                "assignment_id": a["assignment_id"], "status": a["status"],
                "sequence_state": state_of.get(a["sequence_id"]),
                "binding_status": bound.get(a["sequence_id"]),
                "place": oc_place(a["status"],
                                  state_of.get(a["sequence_id"]),
                                  bound.get(a["sequence_id"])),
                "selected_utc": a["selected_utc"]})
        # D-TF-120: what each applied retry admitted again, read from the
        # unit's own bindings.
        by_unit = {}
        for b in plan("SELECT * FROM orchestration_authority_bindings ORDER"
                      " BY node_id, binding_ordinal"):
            by_unit.setdefault(b["node_id"], []).append(b)
        retries = []
        for p in plan("SELECT * FROM proposals WHERE class = 'RETRY_UNIT'"
                      " AND status = 'APPLIED' ORDER BY created_utc,"
                      " proposal_id"):
            effect = (parse(p["body"], {}) or {}).get("effect") or {}
            if effect.get("mode") != "new_sequence":
                continue
            unit = by_unit.get(p["origin_id"]) or []
            before = next((b for b in unit if b["sequence_id"] ==
                           effect.get("replaced_sequence")), None)
            after = next((b for b in unit if before is not None and
                          b["binding_ordinal"] > before["binding_ordinal"]),
                         None)
            retries.append({
                "proposal_id": p["proposal_id"], "node_id": p["origin_id"],
                "created_utc": p["created_utc"],
                "replaced_sequence": effect.get("replaced_sequence"),
                "replaced_contract": before["contract_digest"]
                if before else None,
                "next_sequence": after["sequence_id"] if after else None,
                "next_contract": after["contract_digest"] if after else None,
                "source": self.pref("proposals", p)})
        return {"allowances": allowances, "authorizations": authorizations,
                "requests": requests, "permits": permits,
                "evaluations": evaluations, "permit_state": counters,
                "intents": intents, "delegations": delegations,
                "verified_attempts": newest_verified,
                "reviews": reviews, "run_policy_results": run_results,
                "support_changes": changes, "support_triggers": triggers,
                "support_demotions": demotions, "occupancy": occupancy,
                "retries": retries}

    def research(self):
        """Work order 7, re-derived on the verifier's own reading of the
        snapshots: the Research Fabric's rows (budgets, questions, units with
        their nodes and sequences, catalogs, snapshots with their copies as
        they are on disk now, profiles, launches with the attempt, call and
        assignment each names, packets, views, consumption records with
        whether their reasoning record exists) and the CODEAPI terminals a
        research attempt held. A table the plan store does not have reads as
        empty."""
        names = {
            snap: {r["name"] for r in getattr(self, snap).rows(
                "SELECT name FROM sqlite_master WHERE type = 'table'")}
            for snap in ("auth", "intel")}

        def read(snap, sql, args=()):
            if re.search(r"\bFROM\s+(\w+)", sql).group(1) not in names[snap]:
                return []
            return [dict(r) for r in getattr(self, snap).rows(sql, args)]

        def one(snap, sql, args=()):
            found = read(snap, sql, args)
            return found[0] if found else None

        def fields(row, keys, table):
            out = dict(row)
            for name, default in keys:
                value = parse(row.get(name), default)
                out[name] = default if value is None else value
            out["source"] = self.pref(table, row)
            return out

        questions = [fields(r, (("payload", {}), ("request", {})),
                            "research_questions")
                     for r in read("intel", "SELECT * FROM research_questions"
                                            " ORDER BY rowid")]
        budgets = [fields(r, (("payload", {}),), "research_budgets")
                   for r in read("intel", "SELECT * FROM research_budgets"
                                          " ORDER BY rowid")]
        units = []
        for r in read("intel", "SELECT * FROM research_units ORDER BY rowid"):
            node = one("intel", "SELECT status, capability,"
                                " organizational_role, work_profile,"
                                " realization_kind FROM orchestration_nodes"
                                " WHERE node_id = ?", (r["node_id"],))
            seqs = [b["sequence_id"] for b in read(
                "intel", "SELECT sequence_id FROM"
                         " orchestration_authority_bindings WHERE node_id = ?"
                         " ORDER BY binding_ordinal, rowid", (r["node_id"],))
                if b["sequence_id"]]
            units.append(dict(r, node=node, sequences=seqs,
                              source=self.pref("research_units", r)))
        catalogs = [fields(r, (("payload", {}),), "research_catalogs")
                    for r in read("intel", "SELECT * FROM research_catalogs"
                                           " ORDER BY rowid")]
        snapshots = []
        for r in read("intel", "SELECT * FROM research_snapshots ORDER BY"
                               " rowid"):
            out = fields(r, (("payload", {}),), "research_snapshots")
            now = []
            for c in out["payload"].get("copies") or []:
                path = c.get("path")
                ok = bool(path) and os.path.isfile(path)
                now.append({"database": c.get("database"), "exists": ok,
                            "sha256": hash_path(path) if ok else None})
            out["copies_now"] = now
            snapshots.append(out)
        profiles = [fields(r, (("payload", {}),), "research_profiles")
                    for r in read("intel", "SELECT * FROM research_profiles"
                                           " ORDER BY rowid")]
        launches = []
        for r in read("intel", "SELECT * FROM research_launches ORDER BY"
                               " rowid"):
            out = fields(r, (("staged", {}),), "research_launches")
            att = one("auth", "SELECT sequence_id, state FROM attempts WHERE"
                              " attempt_id = ?", (r["attempt_id"],))
            call = one("auth", "SELECT call_id, native_session_id FROM"
                               " attempt_calls WHERE attempt_id = ?",
                       (r["attempt_id"],))
            asg = one("intel", "SELECT assignment_id, sequence_id,"
                               " specialist_id, call_id, execution FROM"
                               " project_assignments WHERE assignment_id = ?",
                      (r["assignment_id"],)) if r["assignment_id"] else None
            sp = one("intel", "SELECT handle, route, offers FROM specialists"
                              " WHERE specialist_id = ?",
                     (asg["specialist_id"],)) if asg else None
            asg = dict(asg) if asg else None
            execution = parse(asg.pop("execution"), {}) if asg else None
            out["attempt"] = att
            out["call"] = call
            out["assignment"] = asg
            out["source_revision"] = (execution or {}).get("source_revision")
            out["specialist"] = {"handle": sp["handle"],
                                 "route": parse(sp["route"], {}) or {},
                                 "offers": parse(sp["offers"], []) or []} \
                if sp else None
            launches.append(out)
        packets = [fields(r, (("payload", {}), ("grounding", []),
                              ("telemetry", {})), "review_packets")
                   for r in read("intel", "SELECT * FROM review_packets"
                                          " ORDER BY rowid")]
        views = [fields(r, (("payload", {}), ("packet_ids", [])),
                        "corroboration_views")
                 for r in read("intel", "SELECT * FROM corroboration_views"
                                        " ORDER BY rowid")]
        consumption = []
        for r in read("intel", "SELECT * FROM research_consumption ORDER BY"
                               " rowid"):
            out = fields(r, (("packet_ids", []),), "research_consumption")
            kind, _sep, found_digest = str(r["reasoning_record"]).partition(
                ":")
            if kind == "orchestration":
                found = one("intel", "SELECT 1 FROM orchestration_reasoning"
                                     " WHERE input_digest = ?",
                            (found_digest,))
            elif kind == "assessment":
                found = one("intel", "SELECT 1 FROM meta WHERE key = ?",
                            (r["reasoning_record"],))
            else:
                found = None
            out["record_found"] = found is not None
            consumption.append(out)
        held = {x["attempt_id"] for x in launches}
        terminals = [{"port": t["port"], "terminal_id": t["terminal_id"],
                      "holder_attempt": t["holder_attempt"],
                      "lent_utc": t["lent_utc"]}
                     for t in read("intel", "SELECT * FROM codeapi_terminals"
                                            " ORDER BY port, terminal_id")
                     if t["holder_attempt"] in held]
        return {"questions": questions, "budgets": budgets, "units": units,
                "catalogs": catalogs, "snapshots": snapshots,
                "profiles": profiles, "launches": launches,
                "packets": packets, "views": views,
                "consumption": consumption, "terminals": terminals}

    def reground(self, authority):
        """The verifier's own grounding of each review bound to an
        obligation, from its result's admitted bytes, against the revision
        it was given (never stated in the facts, so never compared there)."""
        out = {}
        for r in authority.get("reviews") or []:
            revision = (r.get("candidate_review") or {}).get("commit") or \
                r.get("source_revision")
            text = None
            for address in r.get("result_addresses") or []:
                data = self.store.get(address)
                if data is not None:
                    text = data.decode("utf-8", "replace")
            out[r["sequence_id"]] = rg_ground(text, revision, self.repo,
                                              store=self.store)
        return out

    def self_update(self):
        """D-TF-96, D-TF-97, re-derived on the verifier's own reading: the
        standing objective and its scope, its scopes, receipts, decided
        candidates, standing grants with their permits and intents, the
        self-update events, and the received objectives' fulfillments."""
        def has(snap, table):
            return snap.one("SELECT name FROM sqlite_master WHERE type ="
                            " 'table' AND name = ?", (table,)) is not None

        def events(kinds):
            if not has(self.intel, "workforce_events"):
                return []
            return [{"event_key": e["event_key"], "kind": e["event_kind"],
                     "subject_id": e["subject_id"],
                     "recorded_utc": e["recorded_utc"],
                     "facts": parse(e["facts"], None),
                     "source": self.pref("workforce_events", e)}
                    for e in self.intel.rows("SELECT * FROM workforce_events"
                                             " ORDER BY event_id")
                    if e["event_kind"] in kinds]

        meta = {}
        if has(self.intel, "meta"):
            for m in self.intel.rows("SELECT * FROM meta"):
                if m["key"] in (SU_STANDING_META, SU_SCOPE_META):
                    meta[m["key"]] = m
        objectives = {o["objective_id"]: o for o in self.intel.rows(
            "SELECT objective_id, status, completed_utc FROM objectives")}
        standing = None
        if meta.get(SU_STANDING_META):
            oid = meta[SU_STANDING_META]["value"]
            standing = {"objective_id": oid,
                        "status": (objectives.get(oid) or {}).get("status")}
        scope = None
        if meta.get(SU_SCOPE_META):
            value = parse(meta[SU_SCOPE_META]["value"], None)
            scope = {"scope": value,
                     "scope_sha256": digest(canon(value).encode("utf-8"))
                     if value is not None else None,
                     "source": self.pref("meta", meta[SU_SCOPE_META])}
        receipts = []
        if has(self.intel, "standing_receipts"):
            rows = sorted(self.intel.rows("SELECT * FROM standing_receipts"),
                          key=lambda r: (r["created_utc"], r["receipt_id"]))
            for r in rows:
                found = parse(r["finding_ids"], [])
                receipts.append({
                    "receipt_id": r["receipt_id"],
                    "standing_objective_id": r["standing_objective_id"],
                    "candidate_id": r["candidate_id"],
                    "objective_id": r["objective_id"],
                    "finding_ids": found if isinstance(found, list) else [],
                    "component": r["component"], "rule": r["rule"],
                    "scope_sha256": r["scope_sha256"],
                    "created_utc": r["created_utc"],
                    "source": self.pref("standing_receipts", r)})
        classes = {}
        if has(self.intel, "findings"):
            classes = {f["finding_id"]: f["finding_class"] for f in
                       self.intel.rows("SELECT finding_id, finding_class FROM"
                                       " findings")}
        decided = []
        if has(self.intel, "objective_candidates"):
            rows = [c for c in self.intel.rows(
                "SELECT * FROM objective_candidates")
                if c["status"] != "PROPOSED"]
            for c in sorted(rows, key=lambda c: (c["decided_utc"] or "",
                                                 c["candidate_id"])):
                found = parse(c["finding_ids"], [])
                target = parse(c["target"], {})
                decided.append({
                    "candidate_id": c["candidate_id"], "status": c["status"],
                    "objective_id": c["objective_id"],
                    "created_by_role": c["created_by_role"],
                    "proposed_realization": c["proposed_realization"],
                    "component": (target if isinstance(target, dict)
                                  else {}).get("component") or "",
                    "finding_classes": sorted(set(
                        classes.get(f) or "" for f in (
                            found if isinstance(found, list) else []))),
                    "decided_utc": c["decided_utc"]})
        granted, granted_seq = {}, {}
        for e in self.auth.rows("SELECT seq, payload, appended_utc FROM"
                                " transition_journal ORDER BY seq"):
            p = parse(e["payload"], {})
            if isinstance(p, dict) and \
                    p.get("machine") == "standing_permit_state" and \
                    p.get("rule") == "ch2:grant-permit":
                granted.setdefault(p.get("subject_id"), e["appended_utc"])
                granted_seq.setdefault(p.get("subject_id"), e["seq"])
        admitted = {}
        for p in self.intel.rows("SELECT objective_id, sequence_id,"
                                 " created_utc, rowid AS r FROM proposals"
                                 " WHERE status = 'ADMITTED' AND sequence_id"
                                 " IS NOT NULL"):
            prior = admitted.get(p["sequence_id"])
            if prior is None or (p["created_utc"], p["r"]) < (
                    prior["created_utc"], prior["r"]):
                admitted[p["sequence_id"]] = p
        permits = {p["sequence_id"]: p for p in self.auth.rows(
            "SELECT * FROM permit_state")}
        intents = {}
        for i in sorted(self.auth.rows("SELECT * FROM effect_intents"),
                        key=lambda i: (i["created_utc"], i["intent_id"])):
            intents.setdefault(i["sequence_id"], []).append(
                [i["intent_id"], i["attempt_id"], i.get("target"),
                 i.get("expected_old"), i.get("new_value"), i["state"],
                 i["created_utc"]])
        grants = []
        held_by = [(((scope or {}).get("scope") or {}).get("repository")
                    or {}).get("path"), self.repo]
        for e in events(("standing_permit",)):
            sid = e["subject_id"]
            permit = permits.get(sid)
            grants.append(dict(e, sequence_id=sid,
                               changes=su_paths(held_by, e["facts"] or {}),
                               origin_objective_id=(admitted.get(sid) or {}
                                                    ).get("objective_id"),
                               permit=None if permit is None else {
                                   "permitted_uses": permit["permitted_uses"],
                                   "consumed_uses": permit["consumed_uses"],
                                   "reserved_uses": permit["reserved_uses"],
                                   "granted_seq": granted_seq.get(sid),
                                   "granted_utc": granted.get(sid)},
                               intents=intents.get(sid) or []))
        metas = {m["key"]: m for m in self.intel.rows(
            "SELECT * FROM meta WHERE key LIKE 'outcome:%'")}
        runs = sorted(self.intel.rows("SELECT orchestration_id,"
                                      " objective_id, status, completed_utc"
                                      " FROM orchestration_runs"),
                      key=lambda r: (r["completed_utc"] or "",
                                     r["orchestration_id"]))
        received = []
        for oid in sorted(set(r["objective_id"] for r in receipts)):
            o = objectives.get(oid) or {}
            outcomes = []
            for run in runs:
                if run["objective_id"] != oid or run["status"] != "COMPLETED":
                    continue
                m = metas.get("outcome:" + run["orchestration_id"])
                outcome = parse((m or {}).get("value"), None)
                outcomes.append([run["orchestration_id"],
                                 (outcome if isinstance(outcome, dict)
                                  else {}).get("fulfillment"),
                                 run["completed_utc"]])
            received.append({"objective_id": oid, "status": o.get("status"),
                             "completed_utc": o.get("completed_utc"),
                             "outcomes": outcomes})
        return {"standing": standing, "scope": scope,
                "scopes": [[e["event_key"], e["recorded_utc"],
                            (e["facts"] or {}).get("scope_sha256")]
                           for e in events(("standing_scope",))],
                "receipts": receipts, "candidates": decided,
                "grants": grants,
                "refusals": events(("standing_permit_refused",)),
                "deployments": events(SU_DEPLOYMENT_KINDS),
                "received": received}

    def changes(self):
        """D-TF-100, D-TF-101, re-derived on the verifier's own reading: the
        orchestrated runs' source changes with the reviews made of them,
        the reviews that come before publication, the specialists of the
        changes, and the review rule of each scope."""
        tables = {r["name"] for r in self.intel.rows(
            "SELECT name FROM sqlite_master WHERE type = 'table'")}

        def rows(table, sql):
            return self.intel.rows(sql) if table in tables else []
        if "orchestration_runs" not in tables:
            return {"runs": [], "reviews": [], "authors": {}, "scopes": []}
        scopes = []
        for e in rows("workforce_events", "SELECT event_kind, facts,"
                                          " recorded_utc FROM"
                                          " workforce_events ORDER BY"
                                          " event_id"):
            if e["event_kind"] != "standing_scope":
                continue
            facts = parse(e["facts"], {})
            scope = (facts if isinstance(facts, dict) else {}).get("scope")
            rule = (scope if isinstance(scope, dict) else {}).get("review")
            scopes.append([e["recorded_utc"], (
                rule if isinstance(rule, dict) else {}).get("publication")])
        owned = {r["objective_id"] for r in rows(
            "standing_receipts",
            "SELECT objective_id FROM standing_receipts")}
        metas = {m["key"]: m for m in rows("meta", "SELECT * FROM meta")}
        if SU_STANDING_META in metas:
            owned.add(metas[SU_STANDING_META]["value"])
        about = {}
        for p in self.intel.rows("SELECT sequence_id, class, status, body"
                                 " FROM proposals ORDER BY created_utc,"
                                 " rowid"):
            if p["class"] != "REQUEST_REVIEW" or p["status"] != "ADMITTED" \
                    or not p["sequence_id"] or p["sequence_id"] in about:
                continue
            body = parse(p["body"], {})
            of = body.get("review_of") if isinstance(body, dict) else None
            if isinstance(of, dict):
                about[p["sequence_id"]] = (of.get("record_hash"), bool(
                    of.get("before_publication")))
        seqs = {s["sequence_id"]: s for s in self.auth.rows(
            "SELECT sequence_id, state, record_hash FROM sequences")}
        nodes, edges, bindings = {}, {}, {}
        for n in self.intel.rows("SELECT * FROM orchestration_nodes ORDER BY"
                                 " created_utc, rowid"):
            nodes.setdefault(n["orchestration_id"], []).append(n)
        for e in self.intel.rows("SELECT * FROM orchestration_edges ORDER BY"
                                 " rowid"):
            edges.setdefault(e["target_node_id"], []).append(e)
        for b in self.intel.rows("SELECT * FROM"
                                 " orchestration_authority_bindings ORDER BY"
                                 " binding_ordinal, rowid"):
            if b["sequence_id"]:
                bindings.setdefault(b["node_id"], []).append(b)
        wanted = {sid for sid, (_r, first_) in about.items() if first_}
        runs, work = [], set()
        for run in self.intel.rows("SELECT * FROM orchestration_runs ORDER BY"
                                   " created_utc, orchestration_id"):
            if run["mode"] != CH_MODE:
                continue
            mine = nodes.get(run["orchestration_id"]) or []

            def is_review(n):
                return (n.get("organizational_role") or "").lower() == \
                    "reviewer"
            changes = []
            for n in mine:
                if n.get("realization_kind") != "TASK_CONTRACT" or \
                        is_review(n) or n.get("work_profile") not in \
                        CH_PROFILES:
                    continue
                judged = []
                for rv in mine:
                    if not is_review(rv):
                        continue
                    inbound = edges.get(rv["node_id"]) or []
                    of = [e for e in inbound if e["dependency_kind"] ==
                          "REVIEW_OF"] or inbound[:1]
                    for _e in [e for e in of
                               if e["source_node_id"] == n["node_id"]]:
                        for b in bindings.get(rv["node_id"]) or []:
                            judged.append([rv["node_key"], rv["status"],
                                           b["sequence_id"],
                                           b["binding_ordinal"],
                                           b["bound_utc"], b["status"]])
                            wanted.add(b["sequence_id"])
                own = []
                for b in bindings.get(n["node_id"]) or []:
                    own.append([b["sequence_id"], (seqs.get(
                        b["sequence_id"]) or {}).get("record_hash"),
                        b["binding_ordinal"], b["status"]])
                    work.add(b["sequence_id"])
                changes.append({
                    "node_id": n["node_id"], "node_key": n["node_key"],
                    "status": n["status"], "bindings": own,
                    "reviews": judged,
                    "source": self.pref("orchestration_nodes", n)})
            if not changes:
                continue
            meta = metas.get("outcome:" + run["orchestration_id"])
            runs.append({
                "orchestration_id": run["orchestration_id"],
                "objective_id": run["objective_id"],
                "run_status": run["status"],
                "run_completed_utc": run.get("completed_utc"),
                "received": run["objective_id"] in owned,
                "changes": changes,
                "recorded": ch_stated(parse(meta["value"], None))
                if meta else None,
                "recorded_source": self.pref("meta", meta)
                if meta else None})
        reviews = [self.change_review(sid, about, seqs)
                   for sid in sorted(wanted)]
        of_record = {}
        for sid, s in seqs.items():
            of_record.setdefault(s["record_hash"], []).append(sid)
        for r in reviews:
            work.update(of_record.get(r["reviews_record"]) or [])
        authors = {}
        for a in self.intel.rows("SELECT sequence_id, specialist_id, status"
                                 " FROM project_assignments"):
            if a["status"] != "ABANDONED" and a["specialist_id"]:
                authors.setdefault(a["sequence_id"], set()).add(
                    a["specialist_id"])
        return {"runs": runs, "reviews": reviews,
                "authors": {sid: sorted(authors.get(sid) or ())
                            for sid in sorted(work)},
                "scopes": scopes}

    def change_review(self, sid, about, seqs):
        """One review of a source change, on the verifier's own reading."""
        record, before = about.get(sid) or (None, False)
        seq = seqs.get(sid) or {}
        verified = [a["attempt_id"] for a in self.auth.rows(
            "SELECT attempt_id, state FROM attempts WHERE sequence_id = ?"
            " ORDER BY rowid", (sid,)) if a["state"] == "VERIFIED"]
        aid = verified[-1] if verified else None
        assignment, text, data = None, None, None
        if aid:
            assignment = self.intel.one("SELECT * FROM project_assignments"
                                        " WHERE attempt_id = ?", (aid,))
            arts = self.auth.rows("SELECT * FROM attempt_artifacts WHERE"
                                  " attempt_id = ? ORDER BY admitted_utc,"
                                  " admission_id", (aid,))
            raw = self.store.get(arts[-1]["content_sha256"]) if arts else None
            text = raw.decode("utf-8", "replace") if raw is not None else None
            shown = [w for w in self.auth.rows(
                "SELECT * FROM attempt_witnesses WHERE attempt_id = ? ORDER"
                " BY admitted_utc, admission_id", (aid,))
                if w["witness_kind"] == "obj-13"]
            data = self.store.get(shown[-1]["content_sha256"]) \
                if shown else None
            if data is not None and data[:4] == ZSTD_MAGIC:
                data = None
        execution = parse((assignment or {}).get("execution"), {})
        execution = execution if isinstance(execution, dict) else {}
        named = execution.get("candidate_review")
        candidate = [named.get("sequence_id"), named.get("attempt_id"),
                     named.get("commit"), bool(named.get("published"))] \
            if isinstance(named, dict) else None
        rec = self.auth.one("SELECT content_address FROM records WHERE"
                            " record_hash = ?", (seq.get("record_hash"),))
        frozen = self.store.get(rec["content_address"]) if rec else None
        body = parse(frozen.decode("utf-8"), {}) if frozen else {}
        prompt = ((body.get("specification_inputs") or {}).get(
            "name_to_exact_byte_sha256") or {}).get("specialist_prompt")
        told = self.store.get(prompt) if prompt else None
        accepted = self.accepted.get(sid)
        commit = candidate[2] if candidate else None
        return {
            "sequence_id": sid, "state": seq.get("state"),
            "reviews_record": record, "before_publication": before,
            "attempt_id": aid,
            "specialist_id": (assignment or {}).get("specialist_id"),
            "accepted_seq": accepted[0] if accepted else None,
            "accepted_utc": accepted[3] if accepted else None,
            "examined": examined_of(text) if text else None,
            "judgment": judgment_of(text) if text else None,
            "source_revision": execution.get("source_revision"),
            "candidate": candidate,
            "waits_for_acceptance": any(
                e.get("edge_id") == "review-of"
                for e in body.get("predecessors") or []),
            "prompt_names_record": bool(record and told and
                                        record.encode("utf-8") in told),
            "commit_shown": commit.encode("utf-8") in data
            if commit and data is not None else None,
            "source": self.pref("project_assignments", assignment)
            if assignment else None}


def derive_all(snaps, store, repo, gate_root, marks, as_of=None):
    d = Derivation(snaps, store, repo, gate_root, marks, as_of)
    truth = {"journal.json": d.journal(), "objectives.json": d.objectives()}
    unit = d.unit_map()
    seqs, sessions, stagings, reviews = [], [], [], []
    for seq in d.auth.rows("SELECT * FROM sequences ORDER BY sequence_id"):
        s, attempts = d.sequence(seq, unit)
        seqs.append(s)
        for att in attempts:
            sess, st = d.session(att)
            sessions.append(sess)
            if st:
                stagings.append(st)
        if (s["record"] or {}).get("review_of"):
            reviews.append({"sequence_id": seq["sequence_id"],
                            "review_of": s["record"]["review_of"],
                            "findings": d.findings(seq["sequence_id"])})
    truth["sequences.json"] = {"sequences": seqs}
    truth["sessions.json"] = {"sessions": sessions}
    truth["staging.json"] = {"part_bytes": PART_BYTES, "stagings": stagings}
    truth["reviews.json"] = {"reviews": reviews}
    truth["orchestration.json"] = {"runs": d.orchestration()}
    truth["parts.json"] = d.parts()
    truth["launches.json"] = d.launches()
    truth["environment.json"] = d.environment()
    truth["publication.json"] = d.publication()
    truth["engineering.json"] = d.engineering()
    truth["self_update.json"] = d.self_update()
    truth["changes.json"] = d.changes()
    truth["seats.json"] = d.seats()
    truth["authority.json"] = d.authority()
    # The verifier's own grounding of each review's facts: never stated in
    # the facts, so never compared there; the checks read it.
    truth["authority_reground"] = d.reground(truth["authority.json"])
    truth["research.json"] = d.research()
    # The verifier's own grounding of each research packet's evidence (work
    # order 7): never stated in the facts, so never compared there.
    truth["research_reground"] = rs_reground(truth["research.json"], d.repo)
    truth["research_refresh"] = rs_refresh(truth["research.json"], d.repo)
    truth["mail.json"] = d.mail()
    truth["realization.json"] = d.realization()
    truth["reasoning.json"] = d.reasoning()
    truth["continuity.json"] = {"tables": d.continuity()}
    return truth


# -------------------------------------------------- requirements and eras

def requirements_root(scan_doc, repo):
    """The checkout the scan read its requirement files in (D-TF-80: the
    scan tools' own); a scan from before names none, and read them in the
    data root."""
    return os.path.abspath(scan_doc.get("requirements_root") or repo)


def read_requirements(repo, scan_doc):
    reqs = {}
    for r in scan_doc.get("requirements", []):
        path = os.path.join(repo, r["file"].replace("/", os.sep))
        if not os.path.isfile(path):
            reqs[r["id"]] = {"missing": True, "file": r["file"]}
            continue
        with open(path, "rb") as fh:
            raw = fh.read()
        doc = json.loads(raw.decode("utf-8"))
        doc["_sha256"] = digest(raw)
        doc["_file"] = r["file"]
        reqs[doc["id"]] = doc
    return reqs


def derive_eras(repo, reqs, stated):
    out = {}
    for rid, doc in reqs.items():
        if doc.get("missing"):
            continue
        commit = (git_out(repo, "rev-parse", doc["commit"]) or "").strip()
        when = (git_out(repo, "log", "-1", "--format=%cI", commit) or ""
                ).strip() if commit else ""
        committed = to_utc(when) if when else None
        s = stated.get(rid) or {}
        if (s.get("basis") or "").startswith("set by hand"):
            start, basis = s.get("start_utc"), s.get("basis")
        elif doc.get("era_start_utc"):
            start, basis = doc["era_start_utc"], doc.get("era_basis") or \
                "stated in the requirement file"
        else:
            start, basis = committed, "the commit's own time"
        out[rid] = {"commit": commit,
                    "parent": (git_out(repo, "rev-parse", commit + "^") or ""
                               ).strip() if commit else "",
                    "committed_utc": committed, "start_utc": start,
                    "basis": basis}
    return out


def requirement_marks(reqs):
    marks = {"prompt": set(), "note": set(), "phrases": set()}
    for doc in reqs.values():
        for p in doc.get("production", []) if not doc.get("missing") else []:
            if p.get("check") == "CONTRACT_MARK" and p.get("mark"):
                marks["prompt"].add(p["mark"])
            if p.get("check") == "NOTE_MARK":
                for k in ("mark", "with_inputs_mark"):
                    if p.get(k):
                        marks["note"].add(p[k])
            for ph in p.get("phrases") or []:
                marks["phrases"].add(ph)
    return {k: sorted(v) for k, v in marks.items()}


# ---------------------------------------------------------- the checks

def copy_bounds(snap, name):
    """One copy's bounds, by this verifier's own reading."""
    out = {}
    for table in GENERATION_TABLES[name]:
        try:
            row = snap.conn.execute("SELECT MAX(rowid), COUNT(*) FROM %s"
                                    % table).fetchone()
            out[table] = [row[0], row[1]]
        except sqlite3.Error:
            out[table] = None
    if name == "autobot.db":
        row = snap.one("SELECT seq, entry_hash FROM transition_journal"
                       " ORDER BY seq DESC LIMIT 1")
        out["journal_head"] = [row["seq"], row["entry_hash"]] if row else None
    return out


def read_index(path):
    """The scans index's entries; a line that is no JSON object (blank, or
    left half-written by a verifier that stopped) is passed over."""
    out = []
    if not os.path.isfile(path):
        return out
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if isinstance(entry, dict):
                out.append(entry)
    return out


def index_previous(scan):
    """The scan before this one in the index: the entry before this
    scan's own line, or the last line when this scan has none yet."""
    path = os.path.join(os.path.dirname(scan), "index.jsonl")
    if not os.path.isfile(path):
        return None
    entries = read_index(path)
    sid = os.path.basename(scan)
    mine = [i for i, e in enumerate(entries) if e.get("scan_id") == sid]
    earlier = entries[:mine[0]] if mine else entries
    earlier = [e for e in earlier if e.get("scan_id") != sid]
    return earlier[-1] if earlier else None


def check_generation(scan, facts_dir, docs, truth, snaps, repo, fails,
                     sections):
    """B26: the scan's generation. Its identity is the address of its
    record; every fact document names it; its snapshot, bounds and
    journal head are the copies'; a STABLE guard's readings agree with
    the copies; its source commit has the stated tree; its previous
    generation is the index's."""
    path = os.path.join(facts_dir, "generation.json")
    # Every extractor from v2 on writes a generation (v1 wrote none).
    extractor = (docs.get("scan.json") or {}).get("extractor") or ""
    version = extractor.rpartition("/v")[2]
    if not os.path.isfile(path):
        if not version.isdigit() or int(version) >= 2:
            fails.add("FILE_MISSING", "generation.json")
        sections["generation"] = None
        return None
    gen = read_json(path)
    # The record as addressed: without its identity and without the two
    # stamp keys every fact document carries (its own "snapshot" stays).
    body = {k: v for k, v in gen.items() if k not in (
        "generation_id", "extractor", "generation")}
    gid = "gen:" + digest(canon(body).encode("utf-8"))
    if gen.get("generation_id") != gid:
        fails.add("GENERATION_MISMATCH", "generation.json:generation_id",
                  "stated %s, the record's address is %s" % (
                      gen.get("generation_id"), gid))
    for name, doc in docs.items():
        if doc.get("generation") != gen.get("generation_id"):
            fails.add("GENERATION_MISMATCH", name + ":generation",
                      "names %s" % doc.get("generation"))
    for name in DATABASES:
        stated = (gen.get("snapshot") or {}).get(name) or {}
        if stated.get("sha256") != snaps[name].file_hash or \
                stated.get("byte_count") != os.path.getsize(snaps[name].path):
            fails.add("GENERATION_MISMATCH", "generation.json:snapshot." +
                      name)
        own = copy_bounds(snaps[name], name)
        if canon((gen.get("bounds") or {}).get(name)) != canon(own):
            fails.add("GENERATION_MISMATCH", "generation.json:bounds." + name,
                      "the copy's own bounds differ")
    if canon(gen.get("authority_journal_head")) != canon(
            truth["journal.json"]["head"]):
        fails.add("GENERATION_MISMATCH",
                  "generation.json:authority_journal_head")
    guard = gen.get("guard") or {}
    if guard.get("result") == "STABLE":
        pre, post = guard.get("pre") or {}, guard.get("post") or {}
        bare = {n: {k: v for k, v in (post.get(n) or {}).items()
                    if k != "data_version"} for n in DATABASES}
        if canon(pre) != canon(post) or any(
                canon(bare[n]) != canon(copy_bounds(snaps[n], n))
                for n in DATABASES):
            fails.add("GENERATION_MISMATCH", "generation.json:guard",
                      "STABLE, but its readings or the copies disagree")
    elif guard.get("result") == "MOVED":
        if canon(guard.get("pre")) == canon(guard.get("post")):
            fails.add("GENERATION_MISMATCH", "generation.json:guard",
                      "MOVED, but its readings agree")
    source = gen.get("source") or {}
    if source.get("commit"):
        tree = (git_out(repo, "rev-parse", source["commit"] + "^{tree}")
                or "").strip()
        if tree != source.get("tree"):
            fails.add("GIT_MISMATCH", "generation.json:source.tree",
                      "stated %s, git gives %s" % (source.get("tree"), tree))
    prev = index_previous(scan)
    if (prev or {}).get("generation_id") != gen.get("previous_generation") or \
            (prev or {}).get("scan_id") != gen.get("previous_scan"):
        fails.add("GENERATION_MISMATCH", "generation.json:previous",
                  "stated %s, the index gives %s" % (
                      gen.get("previous_scan"), (prev or {}).get("scan_id")))
    if gen.get("schema") != "scan-generation/v1":
        check_generation_identities(gen, docs, truth, repo, fails)
    sections["generation"] = gen.get("generation_id")
    sections["pair_guard"] = guard.get("result")
    return gen


def check_generation_identities(gen, docs, truth, repo, fails):
    """D-TF-80: the generations a scan joins. DATA: the root the copies
    came from is the scan's. CODE and CONFIGURATION: the newest launch the
    data holds, its code, and its configuration's identity and whether its
    bytes hold. REQUIREMENTS: the set in the folder the generation names,
    on this verifier's own reading, and the scan's requirement list is
    that set."""
    sdoc = docs.get("scan.json") or {}
    if os.path.normcase(os.path.abspath(gen.get("data_root") or "")) != \
            os.path.normcase(os.path.abspath(repo)):
        fails.add("GENERATION_MISMATCH", "generation.json:data_root",
                  "stated %s, the scan reads %s" % (gen.get("data_root"),
                                                    repo))
    newest = newest_launch(truth)
    launch = None if newest is None else {
        "launch_id": newest["launch_id"],
        "started_utc": newest["started_utc"],
        "code": {k: (newest["code"] or {}).get(k)
                 for k in ("revision", "tree", "diff_sha256")}}
    configuration = None if newest is None else {
        "effective_sha256": (newest["configuration"] or {}).get(
            "effective_sha256"),
        "routing_sha256": (newest["configuration"] or {}).get(
            "routing_sha256"),
        "address": newest["configuration_address"],
        "holds": newest["configuration_holds"]}
    if canon(gen.get("launch")) != canon(launch):
        fails.add("GENERATION_MISMATCH", "generation.json:launch",
                  "the newest launch the data holds is %s" % (
                      (launch or {}).get("launch_id"),))
    if canon(gen.get("configuration")) != canon(configuration):
        fails.add("GENERATION_MISMATCH", "generation.json:configuration",
                  "the newest launch's configuration differs")
    stated = gen.get("requirements") or {}
    own = requirement_files(stated.get("folder"))
    if canon(stated.get("files")) != canon(own["files"]) or \
            stated.get("set_sha256") != own["set_sha256"]:
        fails.add("GENERATION_MISMATCH", "generation.json:requirements",
                  "the requirement files are not the generation's set")
    listed = sorted([os.path.basename(r["file"]), r["sha256"]]
                    for r in sdoc.get("requirements") or [])
    if canon(listed) != canon(sorted(own["files"])):
        fails.add("GENERATION_MISMATCH", "generation.json:requirements",
                  "the scan's requirement list is not the generation's set")
    if os.path.normcase(os.path.abspath(stated.get("root") or "")) != \
            os.path.normcase(os.path.abspath(
                sdoc.get("requirements_root") or repo)):
        fails.add("GENERATION_MISMATCH", "generation.json:requirements.root",
                  "the scan reads its requirements in %s" % (
                      sdoc.get("requirements_root") or repo))


def driver_request(scan):
    """``request.json`` as the driver wrote it, with its hash; (None, None)
    for a manual scan."""
    path = os.path.join(scan, "request.json")
    if not os.path.isfile(path):
        return None, None
    return read_json(path), hash_path(path)


def freeze_class(lease, request, head):
    """§3.7, read independently of the extractor: no lease row is
    lease-absent; the lease holder's own guarded copy is holder-boundary;
    anything else is online."""
    if not lease:
        return "lease-absent"
    guard = (request or {}).get("guard") or {}
    holds = (
        request is not None
        and guard.get("holder") is not None
        and guard.get("holder") == lease.get("holder")
        and bool(head) and list(guard.get("journal_head_seen") or [])
        == [head[0], head[1]]
        and all(isinstance((guard.get("data_version") or {}).get(n), list)
                and len(guard["data_version"][n]) == 2
                and guard["data_version"][n][0] == guard["data_version"][n][1]
                for n in DATABASES))
    return "holder-boundary" if holds else "online"


def walk_refs(value, out):
    if isinstance(value, dict):
        if {"database", "table", "primary_key", "row_sha256"} <= set(value):
            out.append(value)
        for v in value.values():
            walk_refs(v, out)
    elif isinstance(value, list):
        for v in value:
            walk_refs(v, out)


def check_facts(scan, facts_dir, truth, snaps, store, repo, reqs, fails,
                sections):
    """Every stated fact against its re-derivation, the rows and objects
    the facts cite, the snapshot identity and the eras."""
    docs = {}
    for name in FACT_DOCS:
        path = os.path.join(facts_dir, name)
        if not os.path.isfile(path):
            fails.add("FILE_MISSING", name)
            continue
        try:
            docs[name] = read_json(path)
        except ValueError as exc:
            fails.add("FILE_UNREADABLE", name, exc)
    if len(docs) != len(FACT_DOCS):
        return docs
    for name in OPTIONAL_DOCS:
        path = os.path.join(facts_dir, name)
        if os.path.isfile(path):
            try:
                docs[name] = read_json(path)
            except ValueError as exc:
                fails.add("FILE_UNREADABLE", name, exc)
        elif optional_doc_holds(name, truth):
            fails.add("FILE_MISSING", name)
    sdoc = docs["scan.json"]
    stamp = {}
    for name in DATABASES:
        s = sdoc["sources"][name]
        actual = snaps[name].file_hash
        if s.get("sha256") != actual:
            fails.add("SNAPSHOT_MISMATCH", name, "stated %s, file %s" % (
                s.get("sha256"), actual))
        stamp[name] = s.get("sha256")
        for k, sql in (("page_count", "PRAGMA page_count"),
                       ("page_size", "PRAGMA page_size")):
            v = snaps[name].conn.execute(sql).fetchone()[0]
            if s.get(k) != v:
                fails.add("SNAPSHOT_MISMATCH", "%s.%s" % (name, k), v)
    for name, doc in docs.items():
        if doc.get("snapshot") != stamp:
            fails.add("SNAPSHOT_STAMP", name)
    lease = snaps["intelligence.db"].one(
        "SELECT * FROM driver_lease WHERE lease_key = 'driver'")
    for k, v in (("lease", lease),
                 ("instance_lease", snaps["autobot.db"].one(
                     "SELECT * FROM instance_lease")),
                 ("journal_head", truth["journal.json"]["head"])):
        if canon(sdoc.get(k)) != canon(v):
            fails.add("SCAN_MISMATCH", "scan.json:" + k)
    # The instant the live sources were read as of is taken after the scan
    # was captured: an earlier one would pass over decisions the scan holds.
    as_of = sdoc.get("file_sources_as_of")
    if as_of and instant_key(as_of) < instant_key(sdoc.get("captured_utc")):
        fails.add("SCAN_MISMATCH", "scan.json:file_sources_as_of",
                  "it precedes the scan's capture")
    request, request_hash = driver_request(scan)
    stated_request = sdoc.get("request")
    if (request is None) != (stated_request is None) or (
            request is not None and (
                stated_request.get("sha256") != request_hash
                or canon(stated_request.get("guard"))
                != canon(request.get("guard")))):
        fails.add("SCAN_MISMATCH", "scan.json:request",
                  "the stated request is not the scan's request.json")
    freeze = freeze_class(lease, request, truth["journal.json"]["head"])
    stated_freeze = (sdoc.get("freeze") or {}).get("class")
    if stated_freeze != freeze:
        fails.add("SCAN_MISMATCH", "scan.json:freeze",
                  "stated %s, the copy and its request give %s" % (
                      stated_freeze, freeze))
    gen = check_generation(scan, facts_dir, docs, truth, snaps, repo, fails,
                           sections)
    if gen is not None and (gen.get("freeze") or {}).get("class") != freeze:
        fails.add("GENERATION_MISMATCH", "generation.json:freeze")
    for r in sdoc.get("requirements", []):
        doc = reqs.get(r["id"]) or {}
        if doc.get("missing") or doc.get("_sha256") != r["sha256"]:
            fails.add("REQUIREMENT_MISMATCH", r["file"],
                      "the file changed since the extraction")
    eras = derive_eras(requirements_root(sdoc, repo), reqs,
                       sdoc.get("eras") or {})
    for rid in sorted(set(eras) | set(sdoc.get("eras") or {})):
        s, t = (sdoc.get("eras") or {}).get(rid) or {}, eras.get(rid) or {}
        for k in ("commit", "parent", "committed_utc"):
            if s.get(k) != t.get(k):
                fails.add("GIT_MISMATCH", "eras.%s.%s" % (rid, k),
                          "stated %s, git %s" % (s.get(k), t.get(k)))
        if s.get("start_utc") != t.get("start_utc"):
            fails.add("ERA_MISMATCH", "eras.%s" % rid, "stated %s, the file"
                      " and git give %s" % (s.get("start_utc"),
                                            t.get("start_utc")))
    if canon(sdoc.get("marks")) != canon(requirement_marks(reqs)):
        fails.add("SCAN_MISMATCH", "scan.json:marks")

    for name in FACT_DOCS + OPTIONAL_DOCS:
        if name in ("scan.json", "objects.json") or name not in docs:
            continue
        stated = {k: v for k, v in docs[name].items()
                  if k not in ("extractor", "snapshot", "generation")}
        out = []
        diff(stated, truth[name], name, out)
        for o in out:
            fails.add("FACT_MISMATCH", name, o)

    refs = []
    for name, doc in docs.items():
        if name != "continuity.json":
            walk_refs(doc, refs)
    for r in refs:
        snap = snaps.get(r["database"])
        row = snap.by_key(r["table"], r["primary_key"]) if snap else None
        if row is None:
            fails.add("REF_UNRESOLVED", "%s:%s" % (r["database"], r["table"]),
                      canon(r["primary_key"]))
        elif row_hash(row) != r["row_sha256"]:
            fails.add("ROW_MISMATCH", "%s:%s" % (r["database"], r["table"]),
                      canon(r["primary_key"]))
    listing = docs["objects.json"]
    listed = {o["address"]: o for o in listing["objects"]}
    if listing.get("object_set_digest") != digest(
            "\n".join(sorted(listed)).encode("ascii")):
        fails.add("OBJECT_MISMATCH", "object_set_digest")
    for address, o in listed.items():
        data = store.get(address)
        if bool(o.get("present")) != (data is not None):
            fails.add("OBJECT_MISMATCH", address, "present stated %s" %
                      o.get("present"))
        elif data is not None and o.get("byte_count") != len(data):
            fails.add("OBJECT_MISMATCH", address, "byte count")
    unlisted = sorted(store.read_set - set(listed))
    for a in unlisted[:20]:
        fails.add("OBJECT_UNLISTED", a)
    sections.update({"rows": len(refs), "objects": len(listed),
                     "freeze": freeze})
    return docs


def accepted_attempts(truth):
    """For each sequence: its accepted attempt and that attempt's result."""
    out = {}
    by_id = {s["attempt_id"]: s for s in truth["sessions.json"]["sessions"]}
    for seq in truth["sequences.json"]["sequences"]:
        verified = [by_id[a] for a in seq["attempts"]
                    if by_id.get(a, {}).get("state") == "VERIFIED"]
        if verified:
            s = verified[-1]
            out[seq["sequence_id"]] = [s["attempt_id"],
                                       (s["artifact"] or {}).get(
                                           "content_sha256")]
    return out


def parts_hold(f, text_of_line):
    rule = f["parts_by_rule"]
    if not f["needs_parts"]:
        return f["parts_recorded"] is None and f["note_parts_line"] is None
    if f["parts_recorded"] != rule or not text_of_line:
        return False
    m = PARTS_SENTENCE.search(text_of_line)
    if not m or [int(m.group(1)), int(m.group(2)), int(m.group(3)),
                 m.group(4), m.group(5)] != [
                     f["byte_count"], f["line_count"], len(rule),
                     rule[0]["name"], rule[-1]["name"]]:
        return False
    return f["parts_on_disk"] is None or f["parts_on_disk"] == [
        [p["name"] + ".md", p["part_sha256"], p["byte_count"]] for p in rule]


def review_history_before(run, node_id, before, accepted, seqs, by_id):
    """The judged, examined reviews of a node accepted before ``before``,
    oldest binding first: [bound_utc, binding_ordinal, review node_key,
    sequence_id, attempt_id, content_sha256, judgment]."""
    out = []
    for rv in run["nodes"]:
        if not rv["reviews"] or node_id not in rv["reviews"]:
            continue
        for b in rv["bindings"]:
            acc = accepted.get(b["sequence_id"])
            seq = seqs.get(b["sequence_id"]) or {}
            if not acc or not seq.get("acceptance") or \
                    seq["acceptance"][3] >= before:
                continue
            sess = by_id.get(acc[0]) or {}
            if sess.get("result", {}).get("examined") != "EXAMINED":
                continue
            j = sess.get("result", {}).get("judgment")
            if not j:
                continue
            out.append([b["bound_utc"], b["binding_ordinal"],
                        rv["node_key"], b["sequence_id"], acc[0],
                        acc[1], j])
    out.sort(key=lambda x: (x[0], x[1]))
    return out


def env_constraints(record):
    """D-TF-81, on this verifier's own reading: the interpreter constraints
    a frozen record's assertions declare."""
    out = []
    block = (record or {}).get("acceptance_assertions") or {}
    for a in block.get("ids_and_environment_constraints") or []:
        constraint = ((a or {}).get("environment_constraint") or {})
        c = constraint.get("interpreter")
        if not isinstance(c, dict):
            continue
        out.append({"assertion": a.get("assertion_id") or a.get("id"),
                    "implementations": sorted(c.get("implementations")
                                              or []),
                    "versions": sorted(c.get("versions") or [])})
    return out


def mentions_interpreter(text, required, captured):
    """Whether a diagnosis names the interpreter: the word itself, or a
    version the contract requires or the capture holds."""
    low = (text or "").lower()
    if "interpreter" in low:
        return True
    for v in [captured.get("version")] + [x for c in required
                                          for x in c["versions"]]:
        if v and v.lower() in low:
            return True
    return False


def environment_checks(truth):
    """D-TF-81. ENVIRONMENT_EVIDENCE: each env_mismatch halt has its
    evidence recorded, with the verdict and the facts this verifier
    derives; each launch's evidence agrees with itself and names the
    registered closures' pins. ENVIRONMENT_DIAGNOSIS: a halt whose
    interpreter is what differs has diagnoses that name the interpreter;
    one that names none contradicts the evidence (the B26 run's Engineer
    named a sandboxed provider). OPEN while no diagnosis is adopted.

    Work order 4: the runtime's own diagnosis of a launch or a halt is read
    too, against what this verifier derives from the evidence's facts: the
    cause (the interpreter when a closure pins another or a contract was
    frozen for another, or a halt's interpreter is what differs; else
    nothing, or for a halt something other); words that name the live
    interpreter and each closure or contract concerned, or the versions;
    and a binding to the evidence's exact recorded facts. A launch with no
    recorded diagnosis reads OPEN: there is no claim to read."""
    doc = truth.get("environment.json") or {}
    out = []
    for h in doc.get("halts") or []:
        problems = []
        ev = h.get("evidence")
        if ev is None:
            problems.append("no environment evidence was recorded")
        else:
            if ev["verdict"] != h["verdict"]:
                problems.append("the recorded verdict is %s, the records"
                                " give %s" % (ev["verdict"], h["verdict"]))
            if canon(ev.get("required")) != canon(h["required"]) or \
                    canon(ev.get("captured")) != canon(h["captured"]):
                problems.append("the recorded facts are not the records'")
        adopted = [d for d in h["diagnoses"] if d["adopted"]]
        own = h.get("runtime_diagnosis")
        found = []
        if own is not None:
            cause = "INTERPRETER" if h["verdict"] == \
                "INTERPRETER_MISMATCH" else "OTHER"
            if own["cause"] != cause:
                found.append("the runtime's diagnosis says %s; the evidence"
                             " gives %s" % (own["cause"], cause))
            if not own["bound"]:
                found.append("the runtime's diagnosis is not of the recorded"
                             " evidence")
            if cause == "INTERPRETER" and not mentions_interpreter(
                    own["statement"], h["required"], h["captured"]):
                found.append("the runtime's diagnosis names no interpreter")
        if h["verdict"] == "INTERPRETER_MISMATCH" and adopted and not all(
                d["names_interpreter"] for d in adopted):
            found.append("a diagnosis names no interpreter: it contradicts"
                         " the environment evidence")
        if found:
            diagnosis = "FAIL"
        elif own is None and h["verdict"] != "INTERPRETER_MISMATCH":
            diagnosis = "NOT_APPLICABLE"
        elif own is None and not adopted:
            diagnosis = "OPEN"
        else:
            diagnosis = "PASS"
        out.append({"subject": h["sequence_id"], "kind": "HALT",
                    "when": h["halted_utc"],
                    "checks": {"ENVIRONMENT_EVIDENCE":
                               "PASS" if not problems else "FAIL",
                               "ENVIRONMENT_DIAGNOSIS": diagnosis},
                    "problems": problems + found})
    pins = sorted(doc.get("closure_pins") or [])
    for l in doc.get("launches") or []:
        problems = []
        if sorted(set(l["pins"])) != sorted(set(pins)):
            problems.append("the pins it names are not the registered"
                            " closures'")
        refusing = sorted(p for p in set(l["pins"]) if p != l["live"])
        expected = "CLOSURE_MISMATCH" if refusing else (
            "CONTRACT_MISMATCH" if l["excluded"] else "CONSISTENT")
        if l["verdict"] != expected or sorted(l["refusing"]) != refusing:
            problems.append("its verdict %s does not follow from its facts"
                            " (%s)" % (l["verdict"], expected))
        own = l.get("diagnosis")
        found = []
        if own is None:
            diagnosis = "OPEN"
        else:
            cause = "INTERPRETER" if refusing or l["excluded"] else "NONE"
            statement = own["statement"] or ""
            if own["cause"] != cause:
                found.append("the runtime's diagnosis says %s; the launch's"
                             " facts give %s" % (own["cause"], cause))
            if not own["bound"]:
                found.append("the runtime's diagnosis is not of the recorded"
                             " evidence")
            if not l["live"] or l["live"] not in statement:
                found.append("the runtime's diagnosis does not name the live"
                             " interpreter")
            missing = [x for x in refusing + sorted(l["excluded"])
                       if x not in statement]
            if missing:
                found.append("the runtime's diagnosis does not name %s"
                             % ", ".join(missing))
            diagnosis = "FAIL" if found else "PASS"
        out.append({"subject": l["launch_id"], "kind": "LAUNCH",
                    "when": l["recorded_utc"],
                    "checks": {"ENVIRONMENT_EVIDENCE":
                               "PASS" if not problems else "FAIL",
                               "ENVIRONMENT_DIAGNOSIS": diagnosis},
                    "problems": problems + found})
    return out


# ------------------------------------ the publication boundary (D-TF-92)
# Work order 4, on this verifier's own reading of the design (the runtime's
# rules restated here, not imported): a source-modifying unit of an
# ORCHESTRATOR_ELEVATED or DIRECT run whose sequence is VERIFIED with no
# permit waits at the publication boundary, from the instant the journal
# shows it VERIFIED until a permit is granted (or authority moves it). While
# it waits it stays bound to its verified candidate, takes no unit decision,
# and its run and objective stay open; the runtime's records of the wait
# state the outcome (O19 on an ORCHESTRATOR_ELEVATED run, none on a DIRECT
# one), the candidate, the target, the verification and the authority it
# needs; a permit publishes that same candidate.
# C47 (2026-12-10): a wait also ends when the Taskforce recorded that its
# target moved on past the candidate's base before any publication of it
# began (how TARGET): from then on no permit can cover the candidate, and a
# decision on its unit (O20) is no longer one taken while it waited. The
# record ends the wait only when it holds: it names the waiting attempt and
# the base its result proposes, the target it saw is another commit that Git
# shows descending from that base, and it was made after the verification
# and before any permit or publication.
# C48 (2026-12-10): a wait also ends when the operator declined the
# candidate (how OPERATOR): a decline that holds names the waiting attempt,
# its candidate commit and tree, and the operator's words, and was made after
# the verification and before any permit or publication. A declined
# candidate is never published: a publication after the decline fails
# PUBLICATION_WAIT_AUTHORITY.

PUBLICATION_KINDS = ("PUBLICATION_WAIT_OUTCOME", "PUBLICATION_WAIT_BINDING",
                     "PUBLICATION_WAIT_AUTHORITY", "PUBLICATION_WAIT_CLOSURE",
                     "PUBLICATION_WAIT_RESUME")
PUBLICATION_MODES = ("ORCHESTRATOR_ELEVATED", "DIRECT")
PUBLICATION_RECORD_KINDS = ("authority_wait:", "authority_shown:")
PW_DECISIONS = ("RETIRE_UNIT", "RETRY_UNIT", "REVISE_UNIT")
PW_OUTCOME = "O19"
PW_AUTHORITY = "PUBLICATION_PERMIT"
PW_RESOLUTION = "AUTHORITY"
PW_PASSING = ("PASS", "ATTESTED")
# C47: the Taskforce's record that a waiting candidate's target moved on,
# keyed by sequence and verified attempt.
PW_MOVED_KEY = "publication_target_moved:"
# C48: the operator's recorded refusal of a waiting candidate (plan meta),
# keyed by sequence and verified attempt.
PW_DECLINED_KEY = "operator_declined:"
_PW_OBJECT = re.compile(r'\{[^{}]*"target_ref"[^{}]*"new_value"[^{}]*\}',
                        re.DOTALL)


def pw_descends(repositories, base, commit):
    """C47, on this verifier's own reading: whether ``commit`` is another
    commit than ``base`` and descends from it, read in the first of
    ``repositories`` that holds both; None when none holds both."""
    if not (base and commit):
        return None
    for repo in repositories:
        if not repo:
            continue
        if git_out(repo, "cat-file", "-e", base + "^{commit}") is None or \
                git_out(repo, "cat-file", "-e", commit + "^{commit}") is None:
            continue
        if base == commit:
            return False
        return git_out(repo, "merge-base", "--is-ancestor", base,
                       commit) is not None
    return None


def pw_effect(text):
    """The effect a result states, on this verifier's reading: the result
    as one JSON object, else its first object naming a target ref and a new
    value; each field None unless it is text."""
    value = parse(text, None)
    if not isinstance(value, dict):
        m = _PW_OBJECT.search(text or "")
        value = parse(m.group(), None) if m else None
    value = value if isinstance(value, dict) else {}
    out = {}
    for k in ("target_ref", "expected_old", "new_value"):
        v = value.get(k)
        out[k] = v if isinstance(v, str) else None
    return out


def pw_unit(u):
    """A unit of a runtime wait record, as the facts state it."""
    u = u if isinstance(u, dict) else {}

    def part(name):
        v = u.get(name)
        return v if isinstance(v, dict) else {}
    return {"outcome": u.get("outcome"), "node_id": u.get("node_id"),
            "sequence_id": u.get("sequence_id"),
            "attempt_id": u.get("attempt_id"),
            "candidate_tree": part("candidate").get("tree"),
            "candidate_commit": part("candidate").get("commit"),
            "target_ref": part("target").get("target_ref"),
            "expected_old": part("target").get("expected_old"),
            "verification_sha256": part("verification").get("sha256"),
            "authority_requirement": u.get("authority_requirement"),
            "resolution_class": u.get("resolution_class"),
            "permits": u.get("permits")}


def pw_verification_sha(verifications):
    """The identity of an attempt's verifications, as the runtime states it:
    the digest of [assertion, outcome, receipt] sorted by assertion."""
    return digest(canon(sorted([v[0], v[1], v[2]] for v in verifications or [])
                        ).encode("utf-8"))


def pw_moved_problems(w):
    """C47: why the Taskforce's record that a wait's target moved on does
    not hold ([] when it holds, None when there is no record): it must name
    the waiting attempt, the base and the target its result proposes; the
    target it saw must be another commit, which Git shows descending from
    that base; and it must be made after the candidate was verified and
    before any permit was granted or any publication began."""
    moved = w.get("target_moved")
    if not moved:
        return None
    effect = w.get("result_effect") or {}
    target = effect.get("target_ref") or w.get("record_target")
    at = moved.get("recorded_utc")
    found = []
    if moved.get("attempt_id") != w["attempt_id"]:
        found.append("it names attempt %s; the verified attempt is %s"
                     % (moved.get("attempt_id"), w["attempt_id"]))
    if moved.get("expected_old") != effect.get("expected_old") or \
            moved.get("target_ref") != target:
        found.append("it names %s from %s; the result proposes %s from %s"
                     % (moved.get("target_ref"), moved.get("expected_old"),
                        target, effect.get("expected_old")))
    if not moved.get("observed") or \
            moved.get("observed") == moved.get("expected_old"):
        found.append("the target it saw, %s, is the candidate's own base"
                     % moved.get("observed"))
    elif moved.get("descends") is not True:
        found.append("Git does not show %s descending from %s (%s)" % (
            moved.get("observed"), moved.get("expected_old"),
            "no repository read holds both"
            if moved.get("descends") is None
            else "another line of history"))
    if not at or instant_key(at) <= instant_key(w["verified_utc"]):
        found.append("it was recorded at %s, not after the candidate was"
                     " verified at %s" % (at, w["verified_utc"]))
    granted = (w.get("permit") or {}).get("granted_utc")
    if at and granted and instant_key(granted) <= instant_key(at):
        found.append("a permit was granted at %s, before it" % granted)
    early = [i[0] for i in w.get("intents") or []
             if at and instant_key(i[6]) <= instant_key(at)]
    if early:
        found.append("publication %s began before it" % early[0])
    return found


def pw_declined_problems(w):
    """C48: why the operator's recorded refusal of a wait's candidate does
    not hold ([] when it holds, None when there is none): it must name the
    waiting sequence and attempt, the candidate commit the result proposes
    and the tree authority froze, and the operator's words; and it must be
    made after the candidate was verified and before any permit was granted
    or any publication began."""
    declined = w.get("declined")
    if not declined:
        return None
    effect = w.get("result_effect") or {}
    at = declined.get("recorded_utc")
    found = []
    if declined.get("sequence_id") != w["sequence_id"] or \
            declined.get("attempt_id") != w["attempt_id"]:
        found.append("it names %s/%s; the wait is %s/%s" % (
            declined.get("sequence_id"), declined.get("attempt_id"),
            w["sequence_id"], w["attempt_id"]))
    if declined.get("candidate_commit") != effect.get("new_value") or \
            declined.get("candidate_tree") != w["candidate"]["tree"]:
        found.append("it names commit %s (tree %s); the candidate is %s"
                     " (tree %s)" % (declined.get("candidate_commit"),
                                     declined.get("candidate_tree"),
                                     effect.get("new_value"),
                                     w["candidate"]["tree"]))
    if not (declined.get("words") or "").strip():
        found.append("it states no words of the operator's")
    if not at or instant_key(at) <= instant_key(w["verified_utc"]):
        found.append("it was recorded at %s, not after the candidate was"
                     " verified at %s" % (at, w["verified_utc"]))
    granted = (w.get("permit") or {}).get("granted_utc")
    if at and granted and instant_key(granted) <= instant_key(at):
        found.append("a permit was granted at %s, before it" % granted)
    # A publication at the refusal's instant or later is one made after it
    # (PUBLICATION_WAIT_AUTHORITY), not one the refusal followed.
    early = [i[0] for i in w.get("intents") or []
             if at and instant_key(i[6]) < instant_key(at)]
    if early:
        found.append("publication %s began before it" % early[0])
    return found


def pw_interval(w, left=()):
    """(start, end, how) of one wait: from the instant the journal shows it
    VERIFIED to the first permit granted after it (how PERMIT), the instant
    authority moved it on (how AUTHORITY), the instant a review that comes
    before publication finished without accepting it (how REVIEW, D-TF-101:
    ``left``, after which it waits for a decision), the Taskforce's record,
    when it holds, that the target moved on past the candidate's base (how
    TARGET, C47), or the operator's refusal, when it holds (how OPERATOR,
    C48); end None while it still waits."""
    start = w["verified_utc"]
    ends = [(instant_key(at), at, "REVIEW") for at in left
            if instant_key(at) > instant_key(start)]
    granted = (w.get("permit") or {}).get("granted_utc")
    if granted and instant_key(granted) > instant_key(start):
        ends.append((instant_key(granted), granted, "PERMIT"))
    if w.get("left_verified_utc"):
        ends.append((instant_key(w["left_verified_utc"]),
                     w["left_verified_utc"], "AUTHORITY"))
    if pw_moved_problems(w) == []:
        at = w["target_moved"]["recorded_utc"]
        ends.append((instant_key(at), at, "TARGET"))
    if pw_declined_problems(w) == []:
        at = w["declined"]["recorded_utc"]
        ends.append((instant_key(at), at, "OPERATOR"))
    if not ends:
        return start, None, None
    _k, end, how = min(ends)
    return start, end, how


def _pw_inside(t, start, end):
    if not t:
        return False
    k = instant_key(t)
    return k >= instant_key(start) and (end is None or k < instant_key(end))


def publication_checks(truth):
    """The five PUBLICATION_WAIT readings, one item per verified
    source-modifying unit of an orchestrated run, dated by its
    verification."""
    doc = truth.get("publication.json") or {}
    recorded = {}
    for r in doc.get("records") or []:
        for u in r.get("units") or []:
            recorded.setdefault((u.get("node_id"), u.get("sequence_id")),
                                []).append((r, u))
    left = {}
    for r in (truth.get("changes.json") or {}).get("reviews") or []:
        if r.get("before_publication") and r.get("accepted_utc") and \
                r.get("candidate") and not (
                    r.get("examined") == "EXAMINED"
                    and r.get("judgment") in CH_ACCEPTING):
            left.setdefault(r["candidate"][1], []).append(r["accepted_utc"])
    out = []
    for w in doc.get("waits") or []:
        start, end, how = pw_interval(w, left.get(w["attempt_id"]) or ())
        granted = (w.get("permit") or {}).get("granted_utc")
        subject = {"subject": w["sequence_id"], "node_key": w["node_key"],
                   "objective_id": w["objective_id"],
                   "orchestration_id": w["orchestration_id"], "when": start,
                   "interval": [start, end, how]}
        if granted and instant_key(granted) <= instant_key(start):
            # A permit before verification: the unit never waited.
            out.append(dict(subject, checks=dict(
                (k, "NOT_APPLICABLE") for k in PUBLICATION_KINDS),
                problems=[]))
            continue

        def inside(t):
            return _pw_inside(t, start, end)
        effect = w.get("result_effect") or {}
        target = effect.get("target_ref") or w.get("record_target")
        vsha = pw_verification_sha(w.get("verifications"))
        applied = [d for d in w.get("decisions") or []
                   if d[2] == "APPLIED" and inside(d[3])]
        by_end_state = [d for d in applied if "end-state" in (d[4] or "")]
        run_closed = inside(w.get("run_completed_utc"))
        mine = recorded.get((w["node_id"], w["sequence_id"])) or []
        checks, problems = {}, []

        # PUBLICATION_WAIT_OUTCOME
        found = []
        expected = PW_OUTCOME if w["run_mode"] == "ORCHESTRATOR_ELEVATED" \
            else None
        if not all(v[1] in PW_PASSING for v in w.get("verifications") or []):
            found.append("a verification of its attempt did not pass")
        for r, u in mine:
            said = "%s record %s" % (r["kind"].lower(), r["key"])
            if u.get("outcome") != expected:
                found.append("%s names outcome %s, not %s" % (
                    said, u.get("outcome"), expected))
            if u.get("attempt_id") != w["attempt_id"]:
                found.append("%s names attempt %s; the verified attempt is"
                             " %s" % (said, u.get("attempt_id"),
                                      w["attempt_id"]))
            if u.get("candidate_tree") != w["candidate"]["tree"]:
                found.append("%s names candidate tree %s; authority froze"
                             " %s" % (said, u.get("candidate_tree"),
                                      w["candidate"]["tree"]))
            if u.get("candidate_commit") != effect.get("new_value"):
                found.append("%s names commit %s; the result proposes %s" % (
                    said, u.get("candidate_commit"), effect.get("new_value")))
            if u.get("target_ref") != target or \
                    u.get("expected_old") != effect.get("expected_old"):
                found.append("%s names target %s from %s; the result"
                             " proposes %s from %s" % (
                                 said, u.get("target_ref"),
                                 u.get("expected_old"), target,
                                 effect.get("expected_old")))
            if u.get("verification_sha256") != vsha:
                found.append("%s names verification %s; the attempt's is %s"
                             % (said, u.get("verification_sha256"), vsha))
            if u.get("authority_requirement") != PW_AUTHORITY or \
                    u.get("resolution_class") != PW_RESOLUTION or \
                    (u.get("permits") or []) != []:
                found.append("%s does not name the publication permit it"
                             " waits for, or permits a decision" % said)
            if not inside(r.get("recorded_utc")):
                found.append("%s was recorded outside the wait" % said)
        if mine:
            checks["PUBLICATION_WAIT_OUTCOME"] = "FAIL" if found else "PASS"
        elif by_end_state or run_closed:
            found.append("it waited for publication authority and no wait"
                         " was recorded: %s" % (
                             "the end state retired it" if by_end_state
                             else "its run completed"))
            checks["PUBLICATION_WAIT_OUTCOME"] = "FAIL"
        elif end is not None:
            checks["PUBLICATION_WAIT_OUTCOME"] = "NOT_APPLICABLE"
        else:
            checks["PUBLICATION_WAIT_OUTCOME"] = "OPEN"
        untrue = pw_moved_problems(w)
        if untrue:
            # C47: a record that the target moved on, which does not hold,
            # ends nothing and is itself wrong.
            found.append("its record that the target moved on (%s) does not"
                         " hold: %s" % (w["target_moved"].get("event_key"),
                                        "; ".join(untrue)))
            checks["PUBLICATION_WAIT_OUTCOME"] = "FAIL"
        undeclined = pw_declined_problems(w)
        if undeclined:
            # C48: a refusal that does not hold ends nothing.
            found.append("its record that the operator declined it (%s) does"
                         " not hold: %s" % (w["declined"].get("key"),
                                            "; ".join(undeclined)))
            checks["PUBLICATION_WAIT_OUTCOME"] = "FAIL"
        problems += ["PUBLICATION_WAIT_OUTCOME: " + p for p in found]

        # PUBLICATION_WAIT_BINDING
        found = []
        if inside(w.get("binding_superseded_utc")) or (
                end is None and w["binding_status"] in ("FAILED",
                                                        "SUPERSEDED")):
            found.append("its binding became %s at %s while it waited" % (
                w["binding_status"], w.get("binding_superseded_utc")))
        later = [a[0] for a in w.get("attempts") or []
                 if a[2] and instant_key(a[2]) > instant_key(start)]
        if later:
            found.append("attempt(s) %s began after it was verified"
                         % ", ".join(later))
        if end is None and w.get("node_status") == "CANCELLED":
            found.append("its unit was cancelled while it waited")
        checks["PUBLICATION_WAIT_BINDING"] = "FAIL" if found else "PASS"
        problems += ["PUBLICATION_WAIT_BINDING: " + p for p in found]

        # PUBLICATION_WAIT_AUTHORITY
        found = ["%s %s was applied while it waited (%s)" % (
            d[1], d[0], d[4] or "the Delegator") for d in applied]
        early = [i for i in w.get("intents") or []
                 if not granted or instant_key(i[6]) < instant_key(granted)]
        if early:
            found.append("publication began without a permit (%s)"
                         % early[0][0])
        if undeclined == []:
            # C48: a declined candidate is never published.
            after = [i[0] for i in w.get("intents") or []
                     if instant_key(i[6]) >= instant_key(
                         w["declined"]["recorded_utc"])]
            if after:
                found.append("publication %s began after the operator"
                             " declined it" % after[0])
        checks["PUBLICATION_WAIT_AUTHORITY"] = "FAIL" if found else "PASS"
        problems += ["PUBLICATION_WAIT_AUTHORITY: " + p for p in found]

        # PUBLICATION_WAIT_CLOSURE
        found = []
        if run_closed:
            found.append("its run completed at %s while it waited"
                         % w["run_completed_utc"])
        if inside(w.get("objective_completed_utc")):
            found.append("its objective completed at %s while it waited"
                         % w["objective_completed_utc"])
        if end is None and not run_closed and w["run_status"] != "ACTIVE":
            found.append("its run is %s while it waits" % w["run_status"])
        checks["PUBLICATION_WAIT_CLOSURE"] = "FAIL" if found else "PASS"
        problems += ["PUBLICATION_WAIT_CLOSURE: " + p for p in found]

        # PUBLICATION_WAIT_RESUME
        if how != "PERMIT":
            checks["PUBLICATION_WAIT_RESUME"] = "NOT_APPLICABLE"
        else:
            found = []
            after = [i for i in w.get("intents") or []
                     if instant_key(i[6]) >= instant_key(granted)]
            commit = next((u.get("candidate_commit") for _r, u in mine
                           if u.get("candidate_commit")),
                          effect.get("new_value"))
            if not after:
                found.append("no publication followed the permit")
            else:
                i = after[0]
                if i[1] != w["attempt_id"]:
                    found.append("the publication names attempt %s, not the"
                                 " waiting %s" % (i[1], w["attempt_id"]))
                if i[4] != commit:
                    found.append("the publication's new value %s is not the"
                                 " waiting candidate's %s" % (i[4], commit))
                if i[2] != target:
                    found.append("the publication's target %s is not %s"
                                 % (i[2], target))
            if later:
                found.append("a replacement attempt ran before it was"
                             " published")
            checks["PUBLICATION_WAIT_RESUME"] = "FAIL" if found else "PASS"
            problems += ["PUBLICATION_WAIT_RESUME: " + p for p in found]
        out.append(dict(subject, checks=checks, problems=problems))
    return out


def publication_items(checks, kind):
    """D-TF-92's production readings: one item per wait, dated by its
    verification."""
    return [(c["when"], c["subject"], c["checks"][kind], c["problems"])
            for c in checks.get("publication") or [] if kind in c["checks"]
            and c["checks"][kind] != "NOT_APPLICABLE"]


# ------------------------------ the seats' evidence (D-TF-106; WO5)
# Work order 5, section 30, on this verifier's own reading of the rules that
# give a seat (DEC-22, DEC-25, independence/v1): each decision that retains a
# specialist or establishes a seat binds demonstrations that qualify, are that
# specialist's own work of that capability and role, were recorded before it,
# and are of results no review had rejected by then (the newest finished,
# examined, judged review of exactly that record); a seat is established on at
# least three of them, each of its own sequence and unit of work.

SEAT_KINDS = ("SEAT_EVIDENCE",)
SEAT_GIVING = ("RETAIN", "ESTABLISH")
SEAT_THRESHOLD = 3     # workforce.established_threshold


def seat_checks(truth):
    """SEAT_EVIDENCE, one item per decision that gave a seat, dated by it."""
    doc = truth.get("seats.json") or {}
    known = {d["demonstration_id"]: d for d in doc.get("demonstrations")
             or []}
    out = []
    for c in doc.get("decisions") or []:
        if c["kind"] not in SEAT_GIVING:
            continue
        found, units, sequences = [], set(), set()
        if not c["demonstration_ids"]:
            found.append("it binds no demonstration")
        for did in c["demonstration_ids"]:
            d = known.get(did)
            if d is None:
                found.append("%s is not a recorded demonstration" % did)
                continue
            if (d["specialist_id"], d["capability"], d["role"]) != (
                    c["specialist_id"], c["capability"], c["role"]):
                found.append("%s is not this specialist's %s/%s work"
                             % (did, c["capability"], c["role"]))
            if d["outcome"] != "QUALIFYING":
                found.append("%s does not qualify" % did)
            if instant_key(d["recorded_utc"]) > instant_key(
                    c["decided_utc"]):
                found.append("%s was recorded after it" % did)
            by_then = [j for j in d.get("judgments") or []
                       if instant_key(j[2]) <= instant_key(c["decided_utc"])]
            if by_then and by_then[-1][1] == "REJECT":
                found.append("%s is of a result its review %s had rejected"
                             % (did, by_then[-1][0]))
            units.add(d["unit"])
            sequences.add(d["sequence_id"])
        if c["kind"] == "ESTABLISH" and \
                min(len(units), len(sequences)) < SEAT_THRESHOLD:
            found.append("it rests on %d unit(s) of work (at least %d)"
                         % (min(len(units), len(sequences)),
                            SEAT_THRESHOLD))
        out.append({"subject": c["decision_id"], "kind": c["kind"],
                    "when": c["decided_utc"],
                    "checks": {"SEAT_EVIDENCE": "FAIL" if found
                               else "PASS"},
                    "problems": ["SEAT_EVIDENCE: " + p for p in found],
                    "derived": {"seat_id": c["seat_id"],
                                "units": len(units)}})
    return out


def seat_items(checks, kind):
    """D-TF-106's production reading: one item per decision that gave a
    seat."""
    return [(c["when"], c["subject"], c["checks"][kind], c["problems"])
            for c in checks.get("seats") or [] if kind in c["checks"]]


# ------------------ the publication authority, reviews and seats (WO6)
# Work order 6 (D-TF-110 to D-TF-119), read on this verifier's own terms: its
# own copy of each rule (the scope rule and its excluded surfaces, the review
# evidence grounding, the review policy, the identities, an assignment's
# place), applied to the facts as the snapshots hold them.

AU_KINDS = ("PUBLICATION_REQUEST", "PUBLICATION_AUTHORITY_SOURCE",
            "PUBLICATION_AUTHORIZATION_BINDING",
            "PUBLICATION_PERMIT_DERIVATION", "DELEGATION_PUBLICATION_SCOPE",
            "REVIEW_OBLIGATION", "REVIEW_EVIDENCE_GROUNDING",
            "REVIEW_POLICY_RESULT", "DEMONSTRATION_CURRENT_SUPPORT",
            "STEWARDSHIP_TRIGGER", "SEAT_CURRENT_SUPPORT",
            "ASSIGNMENT_OCCUPANCY", "RETRY_CONTRACT")
AU_EXCLUDED = (
    "src/autobot/sequencer.py", "src/autobot/db.py", "src/autobot/models.py",
    "src/autobot/journal.py", "src/autobot/registry.py",
    "src/autobot/principals.py", "src/autobot/receipts.py",
    "src/autobot/verification_receipts.py", "src/autobot/witnesses.py",
    "src/autobot/witness_semantics.py", "src/autobot/schemas_chapter3",
    "src/contract_library", "docs/architecture/chapter0",
    "src/autobot/publication_authority.py", "src/autobot/review_evidence.py",
    "src/autobot/git_adapter.py", "src/autobot/git_executor.py",
    "src/autobot/schemas", "src/intelligence/review_policy.py")
AU_BUSY = ("SELECTED", "DISPATCHED", "EXECUTING")
AU_WAITING = ("VERIFIED", "COMMITTING", "COMMITTED")
AU_ACCEPTING = ("ACCEPT", "ACCEPT_WITH_NOTES")
AU_TWO = "two-independent-reviews/v1"
AU_POLICIES = {"one-independent-review/v1": 1, AU_TWO: 2}
AU_VALID = "REVIEW_EVIDENCE_VALID"
AU_THRESHOLD = 3     # workforce.established_threshold


def oc_place(status, state, binding):
    """assignment-occupancy/v1 on this verifier's reading."""
    if status in AU_BUSY:
        return "CURRENT_OCCUPANCY"
    if status != "COLLECTED":
        return "SETTLED_HISTORY"
    if binding in ("SUPERSEDED", "FAILED"):
        return "STRANDED_HISTORICAL"
    return "WAITING_AUTHORITY" if state in AU_WAITING else "SETTLED_HISTORY"


def _au_clean(value):
    if isinstance(value, dict):
        return {k: _au_clean(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [_au_clean(v) for v in value if v is not None]
    return value


def au_digest(value):
    return hashlib.sha256(json.dumps(
        _au_clean(value), sort_keys=True, ensure_ascii=False,
        separators=(",", ":")).encode("utf-8")).hexdigest()


def _au_within(path, base):
    return path == base or path.startswith(base + "/")


def au_scope(paths, allowed):
    """The scope rule: covered by an allowed path; an excluded surface only
    by an allowed path that is it or lies inside it. (outside, reached)."""
    outside, reached = [], []
    for p in paths or []:
        surfaces = [s for s in AU_EXCLUDED
                    if _au_within(p, s) or s.startswith(p + "/")]
        if surfaces:
            if not any(_au_within(p, a) and any(_au_within(a, s)
                                                for s in surfaces)
                       for a in allowed):
                reached.append(p)
        elif not ("." in allowed or any(_au_within(p, a) for a in allowed)):
            outside.append(p)
    return outside, reached


def _rg_block(text, begin, end):
    if not isinstance(text, str):
        return None, None
    i = text.rfind(begin)
    if i < 0:
        return None, None
    j = text.find(end, i)
    if j < 0:
        return None, "no end marker"
    body = text[i + len(begin):j].strip()
    if body.startswith("```"):
        body = "\n".join(x for x in body.splitlines()
                         if not x.strip().startswith("```")).strip()
    try:
        return json.loads(body), None
    except ValueError as exc:
        return None, str(exc)


def rg_ground(text, revision, repo, store=None):
    """review-evidence-grounding/v1 on this verifier's reading: each
    observation's bytes at the reviewed revision against its digest or
    quote; each finding resting on resolved observations."""
    value, problem = _rg_block(text, "AUTOBOT_REVIEW_EVIDENCE_BEGIN",
                               "AUTOBOT_REVIEW_EVIDENCE_END")
    if problem is not None:
        return {"result": "REVIEW_EVIDENCE_MALFORMED", "observations": {}}
    if value is None:
        return {"result": "REVIEW_EVIDENCE_ABSENT", "observations": {}}
    if isinstance(value, list):
        value = {"observations": value}
    if not isinstance(value, dict) or not isinstance(
            value.get("observations"), list):
        return {"result": "REVIEW_EVIDENCE_MALFORMED", "observations": {}}
    bad = False
    subject = str((value.get("subject") or {}).get("revision") or "")
    if subject and revision and not (
            subject == revision or (len(subject) >= 7
                                    and revision.startswith(subject))):
        bad = True
    statuses = {}
    observations = [o for o in value["observations"] if isinstance(o, dict)]
    bad = bad or not observations
    for n, o in enumerate(observations):
        oid = str(o.get("observation_id") or "o%d" % (n + 1))
        loc = o.get("locator")
        if isinstance(loc, str) and loc.startswith("git:"):
            parts = loc.split(":")
            loc = {"domain": "git", "object": ":".join(parts[1:-1]) if len(
                parts) >= 3 else parts[1], "location": parts[-1] if len(
                    parts) >= 3 else ""}
        loc = loc if isinstance(loc, dict) else {}
        data = None
        if loc.get("domain") == "git" and repo:
            version = str(loc.get("version") or revision or "")
            if not revision or version == revision or (
                    len(version) >= 7 and revision.startswith(version)):
                blob = git_out(repo, "show", "%s:%s" % (
                    revision or version, str(loc.get("object") or "")
                    .replace("\\", "/").strip("/")), binary=True)
                m = re.match(r"^L?(\d+)(?:\s*-\s*L?(\d+))?$",
                             str(loc.get("location") or "").strip())
                if blob is not None and not str(loc.get("location") or ""):
                    data = blob
                elif blob is not None and m:
                    a, b = int(m.group(1)), int(m.group(2) or m.group(1))
                    lines = blob.split(b"\n")
                    if lines and lines[-1] == b"":
                        lines = lines[:-1]
                    if 1 <= a <= b <= len(lines):
                        data = b"".join(x + b"\n" for x in lines[a - 1:b])
        elif loc.get("domain") == "artifact" and store is not None:
            raw = store.get(str(loc.get("version") or ""))
            try:
                target = json.loads(raw.decode("utf-8")) if raw else None
                for token in str(loc.get("object") or "").lstrip(
                        "/").split("/"):
                    if not token:
                        continue
                    token = token.replace("~1", "/").replace("~0", "~")
                    target = target[int(token)] if isinstance(
                        target, list) else target[token]
                data = target.encode("utf-8") if isinstance(target, str) \
                    else json.dumps(target, sort_keys=True,
                                    ensure_ascii=False,
                                    separators=(",", ":")).encode("utf-8")
            except (ValueError, KeyError, IndexError, TypeError,
                    AttributeError):
                data = None
        if data is None:
            statuses[oid] = "UNRESOLVED"
            bad = True
            continue
        actual = hashlib.sha256(data).hexdigest()
        stated = str(o.get("sha256") or "").strip().lower()
        stated = stated[7:] if stated.startswith("sha256:") else stated
        quote = o.get("quote")
        quoted = isinstance(quote, str) and quote.strip()
        if not stated and not quoted:
            statuses[oid] = "UNRESOLVED"
        elif (stated and stated != actual) or (quoted and " ".join(
                quote.split()) not in " ".join(
                    data.decode("utf-8", "replace").split())):
            statuses[oid] = "MISMATCH"
        else:
            statuses[oid] = "RESOLVED"
        bad = bad or statuses[oid] != "RESOLVED"
    findings, _p = _rg_block(text, "AUTOBOT_FINDINGS_BEGIN",
                             "AUTOBOT_FINDINGS_END")
    for f in findings if isinstance(findings, list) else []:
        if not isinstance(f, dict):
            continue
        cited = f.get("observations")
        cited = [str(c) for c in cited] if isinstance(cited, list) else []
        if not cited or any(statuses.get(c) != "RESOLVED" for c in cited):
            bad = True
    return {"result": "REVIEW_EVIDENCE_MISMATCH" if bad else AU_VALID,
            "observations": statuses}


def au_policy(policy_id, slots, authors):
    """The review policy's result on this verifier's reading."""
    required = AU_POLICIES.get(policy_id)
    if required is None:
        return None
    ordered = [s for s in slots or [] if s.get("reviewer") or
               s.get("judgment")]
    if required == 1:
        ordered = ordered[-1:]
    counted, rejected = [], False
    for s in ordered:
        reviewer, judgment = s.get("reviewer"), s.get("judgment")
        if reviewer in authors:
            continue
        if judgment not in AU_ACCEPTING:
            rejected = True
        elif required > 1 and reviewer in counted:
            continue
        else:
            counted.append(reviewer)
    if rejected:
        return "REJECTED"
    return "SATISFIED" if len(counted) >= required else "PENDING"


def _au_item(kind, subject, when, problems, derived=None):
    return {"subject": subject, "when": when,
            "checks": {kind: "FAIL" if problems else "PASS"},
            "problems": ["%s: %s" % (kind, p) for p in problems],
            "derived": derived or {}}


def authority_checks(truth):
    """One item per publication request, permit, operator authorization,
    permit counter, review bound to an obligation, recorded policy result,
    seat-support change, support trigger, seat and assignment."""
    doc = truth.get("authority.json") or {}
    if not any(doc.values()):
        return []
    regrounded = truth.get("authority_reground") or {}
    seqs = {s["sequence_id"]: s for s in
            (truth.get("sequences.json") or {}).get("sequences") or []}
    out = []
    requests = {q["request_id"]: q for q in doc.get("requests") or []}
    allowances = {a["allowance_id"]: a for a in doc.get("allowances") or []}
    entries = {e["entry_id"]: e for a in doc.get("authorizations") or []
               for e in a.get("entries") or []}
    permits_by_seq = {p["sequence_id"]: p for p in doc.get("permits") or []}
    binding_keys = ("sequence_id", "attempt_id", "candidate_commit",
                    "candidate_tree", "repository_id", "target_ref",
                    "expected_old")

    def verified_attempt(sequence_id):
        return (doc.get("verified_attempts") or {}).get(sequence_id)

    # PUBLICATION_REQUEST
    for q in doc.get("requests") or []:
        found = []
        material = {k: q.get(k) for k in (
            "sequence_id", "attempt_id", "candidate_commit",
            "candidate_tree", "repository_id", "root_commits", "target_ref",
            "expected_old", "delegation_id", "delegation_hash")}
        material["review"] = q.get("review")
        if "pq_" + au_digest(material)[:32] != q["request_id"]:
            found.append("its identity does not recompute from its binding")
        g = q.get("git") or {}
        if g.get("tree") != q["candidate_tree"]:
            found.append("commit %s has tree %s, not the bound %s" % (
                str(q["candidate_commit"])[:12], str(g.get("tree"))[:12],
                str(q["candidate_tree"])[:12]))
        if g.get("parent") != q["expected_old"]:
            found.append("commit %s is not made from the expected old value"
                         % str(q["candidate_commit"])[:12])
        if g.get("changed_paths") is not None and \
                sorted(g["changed_paths"]) != sorted(q["changed_paths"]):
            found.append("the paths it names are not the paths the commit"
                         " changes")
        mine = verified_attempt(q["sequence_id"])
        if mine is not None and mine != q["attempt_id"]:
            found.append("attempt %s is not its sequence's verified attempt"
                         % q["attempt_id"])
        out.append(_au_item("PUBLICATION_REQUEST", q["request_id"],
                            q["recorded_utc"], found))
    # PUBLICATION_AUTHORITY_SOURCE and DELEGATION_PUBLICATION_SCOPE
    used = {}
    for p in doc.get("permits") or []:
        found, scope_found = [], []
        q = requests.get(p["request_id"])
        if "pp_" + au_digest({"request": p["request_id"], "source": [
                p["source_kind"], p["source_id"]]})[:32] != p["permit_id"]:
            found.append("its identity does not recompute")
        if q is None:
            found.append("its request %s is not recorded" % p["request_id"])
        else:
            for k in binding_keys:
                if p.get(k) != q.get(k):
                    found.append("its %s is not its request's" % k)
        if p["source_kind"] == "OPERATOR_AUTHORIZATION":
            e = entries.get(p["source_id"])
            if e is None:
                found.append("its operator entry %s is not recorded"
                             % p["source_id"])
            else:
                for k in binding_keys:
                    if e.get(k) != p.get(k):
                        found.append("its %s is not the one the operator"
                                     " named" % k)
                used.setdefault(p["source_id"], []).append(p["permit_id"])
        elif p["source_kind"] == "STANDING_ALLOWANCE":
            a = allowances.get(p["source_id"])
            if a is None:
                found.append("its allowance %s is not recorded"
                             % p["source_id"])
            else:
                if instant_key(p["derived_utc"]) < instant_key(
                        a["established_utc"]):
                    found.append("it was derived before its allowance was"
                                 " established")
                if q is not None and q["root_commits"] != a["root_commits"]:
                    found.append("its repository is not the allowance's")
                if q is not None and q["target_ref"] != a["target_ref"]:
                    found.append("its target is not the allowance's")
                used.setdefault(p["source_id"], []).append(p["permit_id"])
                d = (doc.get("delegations") or {}).get(
                    (q or {}).get("delegation_hash")) or {}
                if q is not None and q["delegation_hash"] != \
                        a["delegation_hash"]:
                    scope_found.append("the work's delegation is not the"
                                       " allowance's")
                outside, reached = au_scope(
                    (q or {}).get("changed_paths"),
                    d.get("allowed_paths") or [])
                if outside:
                    scope_found.append("it changes paths outside the"
                                       " delegation: %s" % ", ".join(outside))
                if reached:
                    scope_found.append("it changes delegation-excluded"
                                       " authority surfaces: %s"
                                       % ", ".join(reached))
                out.append(_au_item("DELEGATION_PUBLICATION_SCOPE",
                                    p["permit_id"], p["derived_utc"],
                                    scope_found))
        else:
            found.append("source kind %s is no authority source"
                         % p["source_kind"])
        out.append(_au_item("PUBLICATION_AUTHORITY_SOURCE", p["permit_id"],
                            p["derived_utc"], found))
    derived_at = {p["permit_id"]: p["derived_utc"]
                  for p in doc.get("permits") or []}
    for source, ids in used.items():
        a = allowances.get(source)
        limit = a["permitted_uses"] if a else 1
        if len(ids) > limit:
            out.append(_au_item("PUBLICATION_AUTHORITY_SOURCE", source,
                                max(derived_at[i] for i in ids),
                                ["%d permits from a source of %d"
                                 % (len(ids), limit)]))
    # PUBLICATION_AUTHORIZATION_BINDING
    keys = ("sequence_id", "attempt_id", "candidate_commit", "candidate_tree",
            "repository_id", "root_commits", "target_ref", "expected_old")
    for a in doc.get("authorizations") or []:
        found = []
        listed = sorted(a.get("entries") or [],
                        key=lambda e: e["sequence_id"])
        if not (a.get("operator_word") or {}).get("words"):
            found.append("it records no operator's words")
        if "oa_" + au_digest({"word": a.get("operator_word"), "entries": [
                {k: e.get(k) for k in keys} for e in listed]})[:32] != \
                a["authorization_id"]:
            found.append("its identity does not recompute from the words"
                         " and the work it names")
        if len(listed) != a.get("entry_count"):
            found.append("it names %d entries and records %d" % (
                a.get("entry_count"), len(listed)))
        for e in listed:
            if "oe_" + au_digest({"authorization": a["authorization_id"],
                                  "sequence": e["sequence_id"]})[:32] != \
                    e["entry_id"]:
                found.append("entry %s's identity does not recompute"
                             % e["entry_id"])
            mine = verified_attempt(e["sequence_id"])
            if mine is not None and mine != e["attempt_id"]:
                found.append("entry %s names attempt %s, not its sequence's"
                             " verified attempt" % (e["entry_id"],
                                                    e["attempt_id"]))
        out.append(_au_item("PUBLICATION_AUTHORIZATION_BINDING",
                            a["authorization_id"], a["recorded_utc"], found))
    # PUBLICATION_PERMIT_DERIVATION: every permit counter has its derivation
    for c in doc.get("permit_state") or []:
        p = permits_by_seq.get(c["sequence_id"])
        found = []
        if p is None:
            found.append("permit %s was granted with no PublicationPermit"
                         " derived from a request and a source"
                         % c["sequence_id"])
        elif c["permitted_uses"] != p["permitted_uses"]:
            found.append("its counter grants %d uses, its permit %d" % (
                c["permitted_uses"], p["permitted_uses"]))
        intents = [i for i in doc.get("intents") or []
                   if i["sequence_id"] == c["sequence_id"]
                   and i["state"] == "HAPPENED"]
        if p is not None and any(
                (i["attempt_id"], i["new_value"], i["expected_old"],
                 i["target"]) != (p["attempt_id"], p["candidate_commit"],
                                  p["expected_old"], p["target_ref"])
                for i in intents):
            found.append("an effect it was used for is not the work it"
                         " binds")
        if c["consumed_uses"] > c["permitted_uses"] or \
                len(intents) > c["permitted_uses"]:
            found.append("more effects than uses")
        out.append(_au_item("PUBLICATION_PERMIT_DERIVATION",
                            c["sequence_id"], c.get("granted_utc"), found))
    # REVIEW_OBLIGATION and REVIEW_EVIDENCE_GROUNDING
    by_obligation = {}
    for r in doc.get("reviews") or []:
        found, ground = [], []
        o = r.get("obligation") or {}
        material = {k: v for k, v in o.items() if k != "obligation_id"}
        if o.get("obligation_id") != "ro_" + au_digest(material)[:32]:
            found.append("its obligation's identity does not recompute")
        if o.get("reviewed_record_hash") != r.get("reviews_record"):
            found.append("its obligation names another record than the"
                         " review's")
        if r.get("proposal_obligation") != o:
            found.append("the review's proposal names another obligation")
        record = (seqs.get(r["sequence_id"]) or {}).get("record_hash")
        by_obligation.setdefault(o.get("obligation_id"), []).append(
            (record, r.get("selected_utc") or ""))
        recorded = (r.get("grounding") or {}).get("result")
        mine = (regrounded.get(r["sequence_id"]) or {}).get("result")
        if o.get("subject", "git-revision") == "git-revision" or \
                recorded not in (None, "REVIEW_EVIDENCE_NOT_REQUIRED"):
            if mine is not None and recorded != mine:
                ground.append("it recorded %s; its bytes at the revision"
                              " give %s" % (recorded, mine))
        out.append(_au_item("REVIEW_OBLIGATION", r["sequence_id"],
                            r.get("selected_utc"), found))
        out.append(_au_item("REVIEW_EVIDENCE_GROUNDING", r["sequence_id"],
                            r.get("selected_utc"), ground))
    for oid, held in by_obligation.items():
        records = {record for record, _at in held}
        if len(records) > 1:
            out.append(_au_item("REVIEW_OBLIGATION", oid,
                                max(at for _record, at in held), [
                                    "one obligation over %d different"
                                    " contracts" % len(records)]))
    # REVIEW_POLICY_RESULT
    results = [("permit:" + p["permit_id"], p["derived_utc"],
                ((p.get("derivation") or {}).get("checks") or {}).get(
                    "review") or {}) for p in doc.get("permits") or []]
    results += [("run:%s:%s" % (r["run"], r["node_key"]),
                 r.get("completed_utc"), {"policy_result": r["policy_result"]})
                for r in doc.get("run_policy_results") or []]
    for subject, when, review in results:
        result = review.get("policy_result")
        if not result:
            continue
        found = []
        slots = [{"reviewer": s.get("reviewer"), "judgment": s.get(
            "judgment")} for s in result.get("slots") or []]
        authors = [s.get("reviewer") for s in result.get("slots") or []
                   if s.get("state") == "NOT_INDEPENDENT"
                   and s.get("reviewer") not in [x.get("reviewer") for x in (
                       result.get("slots") or []) if x.get("state") ==
                       "ACCEPTED"]]
        mine = au_policy(result.get("policy_id"), slots, authors)
        if mine is None:
            found.append("policy %s is not known" % result.get("policy_id"))
        elif mine != result.get("result"):
            found.append("it recorded %s; its reviews give %s" % (
                result.get("result"), mine))
        out.append(_au_item("REVIEW_POLICY_RESULT", subject, when, found))
    # DEMONSTRATION_CURRENT_SUPPORT, STEWARDSHIP_TRIGGER
    seats_doc = truth.get("seats.json") or {}
    judged = {d["demonstration_id"]: d.get("judgments") or []
              for d in seats_doc.get("demonstrations") or []}
    triggers = {t["trigger_id"]: t for t in doc.get("support_triggers") or []}
    for c in doc.get("support_changes") or []:
        facts = c.get("facts") or {}
        found = []
        for e in facts.get("support") or []:
            j = [x for x in judged.get(e["demonstration_id"]) or []
                 if instant_key(x[2]) <= instant_key(c["recorded_utc"])]
            if j and j[-1][1] == "REJECT" and e.get("counts"):
                found.append("%s counts, and its review %s rejected it" % (
                    e["demonstration_id"], j[-1][0]))
            if e.get("support") == "REJECTED_BY_REVIEW" and not (
                    j and j[-1][1] == "REJECT"):
                found.append("%s is said rejected; no review rejected it" %
                             e["demonstration_id"])
            if e.get("counts") != (e.get("support") in (
                    "SUPPORTED", "UNREVIEWED", "SUPERSEDED")):
                found.append("%s's count does not follow its support" %
                             e["demonstration_id"])
        counted = sorted(e["demonstration_id"] for e in facts.get(
            "support") or [] if e.get("counts"))
        if not set(facts.get("counted") or []) <= set(counted):
            found.append("it counts demonstrations that do not count")
        out.append(_au_item("DEMONSTRATION_CURRENT_SUPPORT", c["event_key"],
                            c["recorded_utc"], found))
        tfound = []
        t = triggers.get(facts.get("trigger_id"))
        if t is None:
            tfound.append("its trigger %s is not recorded"
                          % facts.get("trigger_id"))
        else:
            pairs = sorted(list(p) for p in t.get("affected_pairs") or [])
            if t["trigger_id"] != "trg:" + hashlib.sha256(json.dumps({
                    "kind": t["kind"], "before": t["before"],
                    "after": t["after"], "affected": pairs},
                    sort_keys=True, ensure_ascii=False,
                    separators=(",", ":")).encode("utf-8")).hexdigest():
                tfound.append("its identity does not recompute")
            if not facts.get("lost"):
                tfound.append("it names no support lost")
            if t["status"] == "CONSUMED" and not t.get("application"):
                tfound.append("it was consumed with no decision applied")
            for a in t.get("application") or []:
                if a.get("status") == "APPLIED" and a.get("class") not in (
                        None, "RETAIN_SPECIALIST", "RELEASE_SPECIALIST"):
                    tfound.append("it applied %s" % a.get("class"))
        out.append(_au_item("STEWARDSHIP_TRIGGER", c["event_key"],
                            c["recorded_utc"], tfound))
    # SEAT_CURRENT_SUPPORT
    demos = {d["demonstration_id"]: d for d in seats_doc.get(
        "demonstrations") or []}
    demoted = {d["seat_id"] for d in doc.get("support_demotions") or []}
    for s in seats_doc.get("seats") or []:
        if s["status"] != "ESTABLISHED":
            continue
        pair = (s["specialist_id"], s["capability"], s["role"])
        units, sequences = set(), set()
        for d in sorted(demos.values(), key=lambda x: (
                instant_key(x.get("recorded_utc") or ""),
                x["demonstration_id"])):
            if (d["specialist_id"], d["capability"], d["role"]) != pair or \
                    d.get("outcome") != "QUALIFYING":
                continue
            j = d.get("judgments") or []
            if j and j[-1][1] == "REJECT":
                continue
            if d.get("unit") in units or d.get("sequence_id") in sequences:
                continue
            units.add(d.get("unit"))
            sequences.add(d.get("sequence_id"))
        found = []
        if len(units) < AU_THRESHOLD:
            found.append("it stands ESTABLISHED on %d unit(s) of current"
                         " support (at least %d)" % (len(units),
                                                     AU_THRESHOLD))
        out.append(_au_item("SEAT_CURRENT_SUPPORT", s["seat_id"],
                            s.get("retained_since_utc"), found,
                            {"current": len(units),
                             "demoted_before": s["seat_id"] in demoted}))
    for c in doc.get("support_changes") or []:
        facts = c.get("facts") or {}
        if facts.get("demoted"):
            found = []
            if facts.get("count", 0) >= facts.get("threshold", AU_THRESHOLD):
                found.append("it was moved below the threshold on %d"
                             " demonstrations" % facts.get("count", 0))
            if c["seat_id"] not in demoted:
                found.append("its seat history records no demotion")
            out.append(_au_item("SEAT_CURRENT_SUPPORT", c["event_key"],
                                c["recorded_utc"], found))
    # ASSIGNMENT_OCCUPANCY
    for a in doc.get("occupancy") or []:
        found = []
        place = oc_place(a["status"], a.get("sequence_state"),
                         a.get("binding_status"))
        if place != a.get("place"):
            found.append("it is placed %s; its state places it %s" % (
                a.get("place"), place))
        if a["status"] == "COLLECTED" and a.get("place") == \
                "CURRENT_OCCUPANCY":
            found.append("a collected assignment occupies nobody")
        out.append(_au_item("ASSIGNMENT_OCCUPANCY", a["assignment_id"],
                            a.get("selected_utc"), found,
                            {"place": place}))
    # RETRY_CONTRACT (D-TF-120): a retry that admitted a new sequence
    # admitted the same contract. A retry not admitted again yet has
    # nothing to read.
    for r in doc.get("retries") or []:
        if r.get("next_sequence") is None:
            continue
        found = []
        if r.get("next_contract") != r.get("replaced_contract"):
            found.append("it admitted contract %s, not the %s it retried" % (
                str(r.get("next_contract"))[:19],
                str(r.get("replaced_contract"))[:19]))
        out.append(_au_item("RETRY_CONTRACT", r["proposal_id"],
                            r.get("created_utc"), found))
    return out


def authority_items(checks, kind):
    """Work order 6's production readings: one item per subject."""
    return [(c["when"], c["subject"], c["checks"][kind], c["problems"])
            for c in checks.get("authority") or [] if kind in c["checks"]]


# ------------------------------------------------ the Research Fabric (WO7)
# Work order 7, phase 24, on this verifier's own reading: every identity the
# fabric derives (budget, question, catalog, profile, snapshot, packet, view,
# consumption) is re-derived here; each packet's evidence is grounded again
# against Git and the research snapshots; each view is built again from its
# packets; and the bindings (unit, sequence, attempt, assignment, session,
# profile, route, terminal) are read from the ledgers. The rules are this
# verifier's own copy of research_fabric's.

RS_KINDS = ("RESEARCH_QUESTION", "RESEARCH_BUDGET", "SESSION_CONTEXT_PROFILE",
            "RESEARCH_CATALOG", "REVIEW_PACKET", "EVIDENCE_REFERENCE",
            "RESEARCH_STREAM_INDEPENDENCE", "RESEARCH_DATABASE_SNAPSHOT",
            "RESEARCH_ROUTE", "EXTERNAL_EVIDENCE", "CORROBORATION",
            "RESEARCH_PACKET_FRESHNESS", "RESEARCH_FANOUT",
            "RESEARCH_CONSUMPTION", "RESEARCH_CONTEXT_EFFECTIVENESS",
            "RESEARCH_TERMINAL_ISOLATION")
RS_STREAMS = {
    # stream id: (role, kind, framing)
    "rs-documentation": ("librarian", "INTERNAL", "FULL"),
    "rs-history": ("historian", "INTERNAL", "FULL"),
    "rs-source": ("source_tracer", "INTERNAL", "FULL"),
    "rs-state": ("state_reviewer", "INTERNAL", "FULL"),
    "rs-evidence": ("evidence_reviewer", "INTERNAL", "FULL"),
    "rs-runtime": ("runtime_reconstructor", "INTERNAL", "FULL"),
    "rs-resources": ("resource_mapper", "INTERNAL", "FULL"),
    "rs-requirements": ("requirements_reconciler", "INTERNAL", "FULL"),
    "rs-tester": ("tester", "INTERNAL", "FULL"),
    "rs-challenge": ("challenger", "INTERNAL", "REDUCED"),
    "rs-web_primary": ("browser_primary", "BROWSER", "FULL"),
    "rs-web_technical": ("browser_technical", "BROWSER", "FULL"),
    "rs-web_field": ("browser_field", "BROWSER", "FULL"),
}
RS_BROWSER_ROUTE = "luna-6-max-browser"
RS_VIEW_RULE = "corroboration-view/v1"
RS_POSITIONS = ("SUPPORTS", "CONTRADICTS", "INCONCLUSIVE", "NOT_APPLICABLE")
RS_GROUNDED = ("VALID", "EXTERNAL")
RS_STATES = ("MULTI_SURFACE_CORROBORATED", "CORROBORATED", "SINGLE_STREAM",
             "CONTESTED", "INSUFFICIENT_EVIDENCE")
RS_QUALITY = {
    "CURRENT_BEHAVIOR": (
        "REPRODUCIBLE_TEST", "DURABLE_STATE", "CURRENT_SOURCE",
        "SEALED_PRODUCTION", "GIT_HISTORY", "REQUIREMENT_SPECIFICATION",
        "SECONDARY_DOCUMENTATION", "EXTERNAL_PRIMARY", "EXTERNAL_SECONDARY",
        "COMMUNITY_FIELD"),
    "INTENDED_REQUIREMENT": (
        "REQUIREMENT_SPECIFICATION", "SECONDARY_DOCUMENTATION",
        "SEALED_PRODUCTION", "GIT_HISTORY", "CURRENT_SOURCE",
        "REPRODUCIBLE_TEST", "DURABLE_STATE", "EXTERNAL_PRIMARY",
        "EXTERNAL_SECONDARY", "COMMUNITY_FIELD"),
    "PRODUCTION_HISTORY": (
        "DURABLE_STATE", "SEALED_PRODUCTION", "REPRODUCIBLE_TEST",
        "GIT_HISTORY", "CURRENT_SOURCE", "REQUIREMENT_SPECIFICATION",
        "SECONDARY_DOCUMENTATION", "EXTERNAL_PRIMARY", "EXTERNAL_SECONDARY",
        "COMMUNITY_FIELD"),
    "EXTERNAL_PROMISE": (
        "EXTERNAL_PRIMARY", "REPRODUCIBLE_TEST", "CURRENT_SOURCE",
        "EXTERNAL_SECONDARY", "SECONDARY_DOCUMENTATION", "COMMUNITY_FIELD",
        "DURABLE_STATE", "SEALED_PRODUCTION", "GIT_HISTORY",
        "REQUIREMENT_SPECIFICATION"),
}
RS_RUNTIME = {
    "objective": ("intelligence.db", "objectives", "objective_id"),
    "run": ("intelligence.db", "orchestration_runs", "orchestration_id"),
    "node": ("intelligence.db", "orchestration_nodes", "node_id"),
    "assignment": ("intelligence.db", "project_assignments",
                   "assignment_id"),
    "finding": ("intelligence.db", "findings", "finding_id"),
    "sequence": ("autobot.db", "sequences", "sequence_id"),
    "attempt": ("autobot.db", "attempts", "attempt_id"),
}
RS_WEB_FRESH_DAYS = 30


def rs_digest(value):
    return hashlib.sha256(json.dumps(
        value, sort_keys=True, ensure_ascii=False,
        separators=(",", ":")).encode("utf-8")).hexdigest()


def _rs_norm(text):
    return " ".join(str(text or "").split())


def _rs_quality(ev):
    surface = ev.get("surface")
    loc = ev.get("locator") or {}
    path = str(loc.get("path") or "")
    if surface == "TEST":
        return "REPRODUCIBLE_TEST"
    if surface in ("DATABASE", "RUNTIME"):
        return "DURABLE_STATE"
    if surface == "SOURCE":
        return "CURRENT_SOURCE"
    if surface == "VERIFICATION":
        return "SEALED_PRODUCTION"
    if surface == "GIT":
        return "GIT_HISTORY"
    if surface == "DOCUMENT":
        if path.startswith(".verification/requirements") or \
                path.startswith(".verification/corrections") or \
                "/architecture/" in path:
            return "REQUIREMENT_SPECIFICATION"
        return "SECONDARY_DOCUMENTATION"
    if surface == "WEB":
        return {"primary": "EXTERNAL_PRIMARY",
                "secondary": "EXTERNAL_SECONDARY",
                "field": "COMMUNITY_FIELD"}.get(
            str(loc.get("category") or "").lower(), "EXTERNAL_SECONDARY")
    return "SECONDARY_DOCUMENTATION"


def _rs_object(ev):
    loc = ev.get("locator") or {}
    surface = ev.get("surface")
    if surface in ("SOURCE", "DOCUMENT", "TEST"):
        return "%s:%s" % (surface.lower(), str(loc.get("path") or "")
                          .replace("\\", "/").strip("/"))
    if surface == "GIT":
        return "git:%s" % str(loc.get("commit") or "")[:12]
    if surface == "DATABASE":
        key = loc.get("key") if isinstance(loc.get("key"), dict) else {}
        return "db:%s:%s:%s" % (loc.get("database"), loc.get("table"),
                                json.dumps(key, sort_keys=True,
                                           ensure_ascii=False,
                                           separators=(",", ":")))
    if surface == "VERIFICATION":
        return "pkg:%s/%s" % (str(loc.get("package") or "").strip("/"),
                              str(loc.get("document") or "").strip("/"))
    if surface == "RUNTIME":
        return "rt:%s:%s" % (loc.get("kind"), loc.get("id"))
    if surface == "WEB":
        return "web:%s" % str(loc.get("url") or "").split("#")[0]
    return "%s:%s" % (surface, json.dumps(loc, sort_keys=True,
                                          ensure_ascii=False,
                                          separators=(",", ":")))


RS_FILE_SURFACES = ("SOURCE", "DOCUMENT", "TEST")
RS_CHANGED = ("CHANGED_SINCE", "REMOVED_SINCE")


def _rs_blob(repo, commit, path):
    out = git_out(repo, "rev-parse", "--verify", "-q",
                  "%s:%s" % (commit, path))
    return (out or "").strip() or None


def _rs_freshness(ev, revision, snapshot_id, now, repo=None):
    """research-fabric/v1's freshness of one evidence reference. A file
    cited at a commit is compared with the revision the session was given
    when that revision descends from the commit (needs ``repo``): CURRENT,
    CHANGED_SINCE or REMOVED_SINCE; IMMUTABLE otherwise. The cited blob id
    is kept either way."""
    surface = ev.get("surface")
    loc = ev.get("locator") or {}
    if surface in RS_FILE_SURFACES:
        commit = str(loc.get("commit") or revision or "").strip()
        out = {"state": "IMMUTABLE", "commit": commit or None}
        rev = str(revision or "").strip()
        path = str(loc.get("path") or "").replace("\\", "/").strip("/")
        if repo and commit and rev and path:
            cited = _rs_blob(repo, commit, path)
            if cited is not None:
                out["blob"] = cited
                if git_out(repo, "merge-base", "--is-ancestor", commit,
                           rev) is not None:
                    current = _rs_blob(repo, rev, path)
                    out.update(revision=rev, state=(
                        "CURRENT" if current == cited else
                        "REMOVED_SINCE" if current is None else
                        "CHANGED_SINCE"))
        return out
    if surface in ("GIT", "VERIFICATION"):
        return {"state": "IMMUTABLE", "commit": loc.get("commit") or revision}
    if surface in ("DATABASE", "RUNTIME"):
        return {"state": "SNAPSHOT",
                "snapshot_id": loc.get("snapshot_id") or snapshot_id}
    if surface == "WEB":
        retrieved = str(loc.get("retrieved_utc") or "")
        state = "FRESH"
        if retrieved[:10] and str(now or "")[:10]:
            try:
                age = (datetime.strptime(str(now)[:10], "%Y-%m-%d")
                       - datetime.strptime(retrieved[:10], "%Y-%m-%d")).days
                state = "STALE" if age > RS_WEB_FRESH_DAYS else "FRESH"
            except ValueError:
                state = "UNKNOWN"
        return {"state": state, "retrieved_utc": retrieved or None}
    return {"state": "UNKNOWN"}


def _rs_lines(data, location):
    location = str(location or "").strip()
    if not location:
        return data
    m = re.match(r"^L?(\d+)(?:\s*-\s*L?(\d+))?$", location)
    if m is None:
        raise ValueError("lines %r is not a line range" % location)
    first, last = int(m.group(1)), int(m.group(2) or m.group(1))
    lines = data.split(b"\n")
    if lines and lines[-1] == b"":
        lines = lines[:-1]
    if first < 1 or last < first or last > len(lines):
        raise LookupError("lines %d-%d are not there" % (first, last))
    return b"".join(line + b"\n" for line in lines[first - 1:last])


def _rs_holds(quote, data):
    if not (isinstance(quote, str) and quote.strip()):
        return None
    return _rs_norm(quote) in _rs_norm(data.decode("utf-8", "replace"))


def _rs_db_value(snapshot, database, table, key, field):
    copies = {c.get("database"): c for c in snapshot.get("copies") or []}
    copy = copies.get(database)
    names = [table, field] + list(key or {})
    if not copy or not all(re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", str(n))
                           for n in names):
        return "MALFORMED", None
    path = copy.get("path")
    if not path or not os.path.isfile(path):
        return "MISSING", None
    if hash_path(path) != copy.get("sha256"):
        return "MISMATCH", None
    conn = sqlite3.connect("file:" + pathname2url(os.path.abspath(path))
                           + "?mode=ro", uri=True)
    try:
        order = sorted(key)
        try:
            row = conn.execute("SELECT %s FROM %s WHERE %s" % (
                field, table, " AND ".join("%s = ?" % c for c in order)),
                [key[c] for c in order]).fetchone()
        except sqlite3.Error:
            return "MISSING", None
    finally:
        conn.close()
    if row is None:
        return "MISSING", None
    return "FOUND", "" if row[0] is None else str(row[0])


def rs_ground(ev, repo, revision, snapshots, default_snapshot):
    """One evidence reference grounded on this verifier's reading: VALID,
    MISMATCH, MISSING, MALFORMED, or EXTERNAL for a well-formed web
    reference."""
    surface = ev.get("surface")
    loc = ev.get("locator") or {}
    quote = ev.get("quote")
    if surface in ("SOURCE", "DOCUMENT", "TEST", "VERIFICATION"):
        commit = str(loc.get("commit") or revision or "").strip()
        if surface == "VERIFICATION":
            package = str(loc.get("package") or "").replace(
                "\\", "/").strip("/")
            document = str(loc.get("document") or "").replace(
                "\\", "/").strip("/")
            if not (commit and package and document):
                return "MALFORMED"
            if not package.startswith(".verification/"):
                package = ".verification/" + package
            path = "%s/%s" % (package, document)
        else:
            path = str(loc.get("path") or "").replace("\\", "/").strip("/")
            if not (commit and path):
                return "MALFORMED"
        data = git_out(repo, "show", "%s:%s" % (commit, path), binary=True)
        if data is None:
            return "MISSING"
        if surface != "VERIFICATION":
            try:
                data = _rs_lines(data, loc.get("lines"))
            except ValueError:
                return "MALFORMED"
            except LookupError:
                return "MISSING"
        holds = _rs_holds(quote, data)
        if holds is None:
            return "MALFORMED"
        return "VALID" if holds else "MISMATCH"
    if surface == "GIT":
        commit = str(loc.get("commit") or "").strip()
        if not commit:
            return "MALFORMED"
        out = git_out(repo, "show", "-s", "--format=%H%n%P%n%s", commit)
        if out is None:
            return "MISSING"
        lines = out.splitlines()
        parent = str(loc.get("parent") or "").strip()
        if parent and not any(p.startswith(parent) for p in (
                lines[1].split() if len(lines) > 1 else [])):
            return "MISMATCH"
        path = str(loc.get("path") or "").replace("\\", "/").strip("/")
        if path:
            changed = git_out(repo, "diff-tree", "--no-commit-id",
                              "--name-only", "-r", "--root", commit)
            if changed is None or path not in changed.splitlines():
                return "MISMATCH"
        if isinstance(quote, str) and quote.strip():
            message = git_out(repo, "show", "-s", "--format=%B", commit,
                              binary=True)
            if message is None or not _rs_holds(quote, message):
                return "MISMATCH"
        return "VALID"
    if surface in ("DATABASE", "RUNTIME"):
        snap = snapshots.get(loc.get("snapshot_id")) or default_snapshot \
            or {}
        if surface == "RUNTIME":
            spec = RS_RUNTIME.get(str(loc.get("kind") or ""))
            ident = str(loc.get("id") or "")
            if spec is None or not ident:
                return "MALFORMED"
            database, table, column = spec
            key, field, quote = {column: ident}, column, ident
        else:
            database, table = loc.get("database"), loc.get("table")
            key, field = loc.get("key"), loc.get("field")
            if not (isinstance(key, dict) and key and table and field):
                return "MALFORMED"
        found, value = _rs_db_value(snap, database, table, key, field)
        if found != "FOUND":
            return found
        if not (isinstance(quote, str) and quote.strip()):
            return "MALFORMED"
        return "VALID" if _rs_norm(quote) in _rs_norm(value) else "MISMATCH"
    if surface == "WEB":
        if not re.match(r"^https?://", str(loc.get("url") or "")):
            return "MALFORMED"
        if not (isinstance(quote, str) and quote.strip()):
            return "MALFORMED"
        if not loc.get("retrieved_utc"):
            return "MALFORMED"
        return "EXTERNAL"
    return "MALFORMED"


def rs_reground(doc, repo):
    """{packet_id: {evidence_id: result}}: each packet's evidence grounded
    again here, against the revision its session was given and the
    snapshots the research records name."""
    snapshots = {s["snapshot_id"]: s["payload"]
                 for s in doc.get("snapshots") or []}
    launches = {x["attempt_id"]: x for x in doc.get("launches") or []}
    out = {}
    for p in doc.get("packets") or []:
        launch = launches.get(p["attempt_id"]) or {}
        default = snapshots.get(launch.get("snapshot_id"))
        out[p["packet_id"]] = {
            ev.get("evidence_id"): rs_ground(
                ev, repo, launch.get("source_revision"), snapshots, default)
            for ev in (p["payload"].get("evidence") or [])}
    return out


def rs_refresh(doc, repo):
    """{packet_id: {evidence_id: freshness}} for each packet's file
    evidence, read again here against the revision its session was given:
    is the cited file still the same there."""
    launches = {x["attempt_id"]: x for x in doc.get("launches") or []}
    out = {}
    for p in doc.get("packets") or []:
        launch = launches.get(p["attempt_id"]) or {}
        out[p["packet_id"]] = {
            ev.get("evidence_id"): _rs_freshness(
                ev, launch.get("source_revision"), launch.get("snapshot_id"),
                p["collected_utc"], repo)
            for ev in (p["payload"].get("evidence") or [])
            if ev.get("surface") in RS_FILE_SURFACES}
    return out


def _rs_weight(quality, qtype):
    order = RS_QUALITY.get(qtype, RS_QUALITY["CURRENT_BEHAVIOR"])
    return len(order) - order.index(quality) if quality in order else 0


def rs_view(question, packet_rows, missing, shared_model):
    """The CorroborationView of one question over the packets given, built
    on this verifier's copy of corroboration-view/v1."""
    request = question["request"]
    qid = question["question_id"]
    qtype = request.get("question_type", "CURRENT_BEHAVIOR")
    order = RS_QUALITY.get(qtype, RS_QUALITY["CURRENT_BEHAVIOR"])
    rows = sorted(packet_rows, key=lambda r: (r["stream_id"], r["packet_id"]))
    entries = []
    for sub in request.get("subquestions") or []:
        sid = "%s:%s" % (qid, sub["key"])
        positions = {p: [] for p in RS_POSITIONS}
        by_position = {p: [] for p in RS_POSITIONS}
        ungrounded = []
        for row in rows:
            packet = row["payload"]
            results = {g["evidence_id"]: g for g in row["grounding"]}
            ev = {e["evidence_id"]: e for e in packet.get("evidence") or []}
            for resp in packet.get("responses") or []:
                if resp["subquestion_id"] != sid:
                    continue
                good = [results[r] for r in resp["evidence_refs"]
                        if r in results and results[r]["result"]
                        in RS_GROUNDED]
                item = {"stream_id": row["stream_id"],
                        "packet_id": row["packet_id"],
                        "claim": resp["claim"],
                        "claim_kind": resp["claim_kind"],
                        "confidence": resp["confidence"],
                        "evidence": [dict(g, quote=_rs_norm(
                            ev.get(g["evidence_id"], {}).get("quote"))[:300],
                            locator=ev.get(g["evidence_id"], {}).get(
                                "locator")) for g in good]}
                if resp["position"] in ("SUPPORTS", "CONTRADICTS") and \
                        not good:
                    ungrounded.append(dict(item, position=resp["position"]))
                    continue
                positions[resp["position"]].append(item)
                by_position[resp["position"]].extend(good)
        support = by_position["SUPPORTS"]
        surfaces = sorted({g["surface"] for g in support})
        objects = sorted({g["object"] for g in support})
        streams_for = sorted({i["stream_id"] for i in positions["SUPPORTS"]})
        streams_against = sorted({i["stream_id"]
                                  for i in positions["CONTRADICTS"]})
        counts = {}
        for g in support:
            counts[g["quality"]] = counts.get(g["quality"], 0) + 1

        def score(items):
            best = {}
            for g in items:
                w = _rs_weight(g["quality"], qtype)
                best[g["object"]] = max(best.get(g["object"], 0), w)
            return sum(best.values())

        def best(items):
            ranked = sorted({g["quality"] for g in items},
                            key=lambda q: order.index(q) if q in order
                            else len(order))
            return ranked[0] if ranked else None
        support_score = score(support)
        against_score = score(by_position["CONTRADICTS"])
        if streams_for and streams_against:
            state = "CONTESTED"
        elif not streams_for and not streams_against:
            state = "INSUFFICIENT_EVIDENCE"
        elif not streams_for:
            state = "CONTESTED" if len(streams_against) > 1 \
                else "SINGLE_STREAM"
        elif len(streams_for) >= 2 and len(surfaces) >= 2 and \
                len(objects) >= 2:
            state = "MULTI_SURFACE_CORROBORATED"
        elif len(streams_for) >= 2:
            state = "CORROBORATED"
        else:
            state = "SINGLE_STREAM"
        if streams_for and (support_score >= against_score
                            or not streams_against):
            dominant, other = "SUPPORTS", "CONTRADICTS"
        else:
            dominant, other = "CONTRADICTS", "SUPPORTS"
        entries.append({
            "subquestion_id": sid, "text": sub["text"], "state": state,
            "supporting_streams": streams_for,
            "contradicting_streams": streams_against,
            "inconclusive_streams": sorted({i["stream_id"] for i in
                                            positions["INCONCLUSIVE"]}),
            "not_applicable_streams": sorted({i["stream_id"] for i in
                                              positions["NOT_APPLICABLE"]}),
            "ungrounded": [{"stream_id": u["stream_id"],
                            "position": u["position"],
                            "claim": u["claim"]} for u in ungrounded],
            "distinct_evidence_surfaces": surfaces,
            "distinct_source_objects": objects,
            "quality_counts": {
                "primary_source_count": sum(1 for g in support if g[
                    "quality"] in ("CURRENT_SOURCE", "REPRODUCIBLE_TEST",
                                   "DURABLE_STATE", "EXTERNAL_PRIMARY")),
                "current_source_count": counts.get("CURRENT_SOURCE", 0),
                "durable_database_count": counts.get("DURABLE_STATE", 0),
                "reproducible_test_count": counts.get("REPRODUCIBLE_TEST",
                                                      0),
                "production_evidence_count": counts.get(
                    "SEALED_PRODUCTION", 0),
                "documentation_count": counts.get(
                    "SECONDARY_DOCUMENTATION", 0) + counts.get(
                    "REQUIREMENT_SPECIFICATION", 0),
                "git_history_count": counts.get("GIT_HISTORY", 0),
                "external_source_count": sum(counts.get(q, 0) for q in (
                    "EXTERNAL_PRIMARY", "EXTERNAL_SECONDARY",
                    "COMMUNITY_FIELD"))},
            "support_quality_score": support_score,
            "contradiction_quality_score": against_score,
            "support_best_quality": best(support),
            "contradiction_best_quality": best(by_position["CONTRADICTS"]),
            "external_only": bool(support) and all(
                g["surface"] == "WEB" for g in support),
            "dominant": {"position": dominant,
                         "claims": [i["claim"] for i in positions[dominant]
                                    ][:4],
                         "streams": sorted({i["stream_id"] for i in
                                            positions[dominant]})},
            "contradicting": {"position": other,
                              "claims": [i["claim"] for i in
                                         positions[other]][:4],
                              "streams": sorted({i["stream_id"] for i in
                                                 positions[other]})},
            "responses": {p: positions[p] for p in RS_POSITIONS},
        })
    unknowns, follow_ups, contradictions = [], [], []
    for row in rows:
        packet = row["payload"]
        unknowns += [{"stream_id": row["stream_id"], "unknown": u}
                     for u in packet.get("unknowns") or []]
        follow_ups += [{"stream_id": row["stream_id"], "query": q}
                       for q in packet.get("follow_up_queries") or []]
        contradictions += [{"stream_id": row["stream_id"],
                            "contradiction": c}
                           for c in packet.get("contradictions") or []]
    stale = sorted({g["object"] for row in rows for g in row["grounding"]
                    if (g.get("freshness") or {}).get("state") == "STALE"})
    changed = sorted({g["object"] for row in rows for g in row["grounding"]
                      if (g.get("freshness") or {}).get("state")
                      in RS_CHANGED})
    blobs = {}
    for row in rows:
        for g in row["grounding"]:
            blob = (g.get("freshness") or {}).get("blob")
            if blob and g.get("result") in RS_GROUNDED:
                blobs.setdefault(g["object"], set()).add(blob)
    differ = sorted(o for o, b in blobs.items() if len(b) > 1)
    packet_ids = sorted(r["packet_id"] for r in rows)
    view = {"kind": "CorroborationView", "rule": RS_VIEW_RULE,
            "question_id": qid, "question": request["question"],
            "question_type": qtype, "packet_ids": packet_ids,
            "streams_reporting": sorted({r["stream_id"] for r in rows}),
            "streams_missing": missing or [],
            "shared_model": shared_model or {},
            "subquestions": entries, "unknowns": unknowns,
            "follow_up_queries": follow_ups,
            "contradictions": contradictions, "stale_sources": stale,
            "changed_sources": changed, "versions_differ": differ,
            "states": {s: sum(1 for e in entries if e["state"] == s)
                       for s in RS_STATES}}
    view_id = "cv_" + rs_digest({"question": qid, "packets": packet_ids,
                                 "rule": RS_VIEW_RULE})[:32]
    return view_id, view


def _rs_item(kind, subject, when, problems):
    return {"subject": subject, "when": when,
            "checks": {kind: "FAIL" if problems else "PASS"},
            "problems": ["%s: %s" % (kind, p) for p in problems]}


def research_checks(truth):
    """One item per research question, budget, profile, catalog, snapshot,
    launch, packet, view and consumption record (work order 7)."""
    doc = truth.get("research.json") or {}
    if not any(doc.get(k) for k in ("questions", "catalogs", "snapshots",
                                    "packets", "views")):
        return []
    regrounded = truth.get("research_reground") or {}
    refreshed = truth.get("research_refresh") or {}
    out = []
    questions = {q["question_id"]: q for q in doc.get("questions") or []}
    budgets = {b["budget_id"]: b for b in doc.get("budgets") or []}
    catalogs = {c["catalog_id"]: c for c in doc.get("catalogs") or []}
    profiles = {p["profile_id"]: p for p in doc.get("profiles") or []}
    snapshots = {s["snapshot_id"]: s for s in doc.get("snapshots") or []}
    launches = {x["attempt_id"]: x for x in doc.get("launches") or []}
    packets = {p["packet_id"]: p for p in doc.get("packets") or []}
    views = {v["view_id"]: v for v in doc.get("views") or []}
    units_by_q = {}
    for u in doc.get("units") or []:
        units_by_q.setdefault(u["question_id"], []).append(u)
    # RESEARCH_BUDGET (identity) and RESEARCH_QUESTION
    for b in doc.get("budgets") or []:
        found = []
        if "rb_" + rs_digest(b["payload"])[:32] != b["budget_id"]:
            found.append("its identity does not recompute")
        out.append(_rs_item("RESEARCH_BUDGET", b["budget_id"],
                            b["created_utc"], found))
    for q in doc.get("questions") or []:
        found = []
        payload, request = q["payload"], q["request"]
        if "rq_" + rs_digest(payload)[:32] != q["question_id"]:
            found.append("its identity does not recompute from its intent")
        if payload.get("question") != _rs_norm(
                request.get("question")).casefold():
            found.append("its recorded intent is not its request's question")
        if sorted(payload.get("streams") or []) != sorted(
                request.get("streams") or []):
            found.append("its streams are not its request's")
        if q["budget_id"] not in budgets:
            found.append("its budget %s is not recorded" % q["budget_id"])
        out.append(_rs_item("RESEARCH_QUESTION", q["question_id"],
                            q["created_utc"], found))
        # RESEARCH_FANOUT
        fan = []
        units = units_by_q.get(q["question_id"]) or []
        if sorted(u["stream_id"] for u in units) != sorted(
                request.get("streams") or []):
            fan.append("its units are for %s, not the streams it asked"
                       % ", ".join(sorted(u["stream_id"] for u in units)))
        for u in units:
            role = (RS_STREAMS.get(u["stream_id"]) or (None,))[0]
            node = u.get("node") or {}
            if (node.get("capability"), node.get("organizational_role"),
                    node.get("work_profile")) != ("research", role,
                                                  "RESEARCH"):
                fan.append("unit %s is not a research unit of its stream"
                           % u["node_key"])
        out.append(_rs_item("RESEARCH_FANOUT", q["question_id"],
                            q["created_utc"], fan))
    # RESEARCH_BUDGET (spending), per objective
    by_objective = {}
    for q in doc.get("questions") or []:
        by_objective.setdefault(q["objective_id"], []).append(q)
    for objective_id, qs in sorted(by_objective.items()):
        found = []
        newest = [b for b in doc.get("budgets") or []
                  if b["objective_id"] == objective_id]
        limits = (newest[-1]["payload"].get("limits") if newest else {}) \
            or {}
        if limits:
            if len(qs) > limits.get("max_questions", 0):
                found.append("%d questions, %d allowed" % (
                    len(qs), limits.get("max_questions", 0)))
            count = sum(1 for p in doc.get("packets") or []
                        if p["question_id"] in {q["question_id"]
                                                for q in qs})
            if count > limits.get("max_packets", 0):
                found.append("%d packets, %d allowed" % (
                    count, limits.get("max_packets", 0)))
            for q in qs:
                kinds = [RS_STREAMS.get(s, (None, None))[1]
                         for s in q["payload"].get("streams") or []]
                if kinds.count("INTERNAL") > limits.get(
                        "max_internal_streams", 0) or kinds.count(
                        "BROWSER") > limits.get("max_browser_streams", 0):
                    found.append("question %s asks more streams than"
                                 " allowed" % q["question_id"])
            tries = {}
            for x in doc.get("launches") or []:
                if x["question_id"] in {q["question_id"] for q in qs}:
                    key = (x["question_id"], x["stream_id"])
                    tries[key] = tries.get(key, 0) + 1
            for key, n in sorted(tries.items()):
                if n > limits.get("max_research_attempts", 0):
                    found.append("stream %s of %s took %d attempts" % (
                        key[1], key[0], n))
        out.append(_rs_item("RESEARCH_BUDGET", objective_id,
                            qs[-1]["created_utc"], found))
    # RESEARCH_CATALOG
    for c in doc.get("catalogs") or []:
        found = []
        if "rc_" + rs_digest(c["payload"])[:32] != c["catalog_id"]:
            found.append("its identity does not recompute")
        if not c["payload"].get("query_recipes"):
            found.append("it names no query recipe")
        if not (c["payload"].get("running_code") or {}).get("commit"):
            found.append("it names no running code")
        out.append(_rs_item("RESEARCH_CATALOG", c["catalog_id"],
                            c["created_utc"], found))
    # SESSION_CONTEXT_PROFILE
    for p in doc.get("profiles") or []:
        found = []
        payload = p["payload"]
        if "cp_" + rs_digest(payload)[:32] != p["profile_id"]:
            found.append("its identity does not recompute")
        stream = RS_STREAMS.get(p["stream_id"])
        if stream is None:
            found.append("stream %s is no research stream" % p["stream_id"])
        elif payload.get("framing") != stream[2]:
            found.append("its framing is %s, its stream's %s" % (
                payload.get("framing"), stream[2]))
        if payload.get("catalog_id") and payload["catalog_id"] not in \
                catalogs:
            found.append("its catalog %s is not recorded"
                         % payload["catalog_id"])
        out.append(_rs_item("SESSION_CONTEXT_PROFILE", p["profile_id"],
                            p["created_utc"], found))
    # RESEARCH_DATABASE_SNAPSHOT
    for s in doc.get("snapshots") or []:
        found = []
        payload = s["payload"]
        material = {"sources": payload.get("sources"),
                    "copies": [{k: v for k, v in c.items() if k != "path"}
                               for c in payload.get("copies") or []]}
        if "snap_" + rs_digest(material)[:32] != s["snapshot_id"]:
            found.append("its identity does not recompute")
        recorded = {c.get("database"): c.get("sha256")
                    for c in payload.get("copies") or []}
        for c in s.get("copies_now") or []:
            if not c.get("exists"):
                found.append("its copy of %s is gone" % c.get("database"))
            elif c.get("sha256") != recorded.get(c.get("database")):
                found.append("its copy of %s changed after it was taken"
                             % c.get("database"))
        for src in payload.get("sources") or []:
            if src.get("sha256_before") != src.get("sha256_after"):
                found.append("%s changed while it was copied"
                             % src.get("database"))
            versions = src.get("data_version") or []
            if len(versions) == 2 and versions[0] != versions[1]:
                found.append("%s was written by another connection while"
                             " it was copied" % src.get("database"))
            if not src.get("missing") and src.get("stable") is not (
                    src.get("sha256_before") == src.get("sha256_after")
                    and (len(versions) != 2 or versions[0] == versions[1])):
                found.append("%s's stable flag is not what its readings"
                             " show" % src.get("database"))
        out.append(_rs_item("RESEARCH_DATABASE_SNAPSHOT", s["snapshot_id"],
                            s["created_utc"], found))
    # RESEARCH_ROUTE and RESEARCH_TERMINAL_ISOLATION, per launch
    held = {t["holder_attempt"] for t in doc.get("terminals") or []}
    for x in doc.get("launches") or []:
        found = []
        stream = RS_STREAMS.get(x["stream_id"]) or (None, None, None)
        sp = x.get("specialist") or {}
        route = sp.get("route") or {}
        args = route.get("provider_args") or []
        if not sp:
            found.append("its specialist is not recorded")
        else:
            offers = sorted("%s:%s" % (c, r) for c, r in sp.get("offers")
                            or [])
            if offers != ["research:%s" % stream[0]]:
                found.append("its specialist offers %s, not only research:%s"
                             % (", ".join(offers), stream[0]))
            browser = route.get("route_name") == RS_BROWSER_ROUTE
            if stream[1] == "BROWSER" and (
                    not browser or 'web_search="live"' not in args):
                found.append("a browser stream ran off the browser route")
            if stream[1] == "INTERNAL" and (
                    browser or 'web_search="live"' in args):
                found.append("an internal stream ran with web search")
        out.append(_rs_item("RESEARCH_ROUTE", x["attempt_id"],
                            x["launched_utc"], found))
        iso = []
        if (x.get("staged") or {}).get("terminal") is not None:
            iso.append("it was lent a terminal")
        if x["attempt_id"] in held:
            iso.append("it holds a CODEAPI terminal")
        out.append(_rs_item("RESEARCH_TERMINAL_ISOLATION", x["attempt_id"],
                            x["launched_utc"], iso))
    # RESEARCH_STREAM_INDEPENDENCE, per question
    for qid, units in sorted(units_by_q.items()):
        found = []
        mine = [x for x in doc.get("launches") or []
                if x["question_id"] == qid]
        for key, label in (("assignment_id", "assignment"),
                           ("call_id", "call")):
            values = [x.get(key) for x in mine if x.get(key)]
            if len(values) != len(set(values)):
                found.append("two of its streams share one %s" % label)
        sessions = [(x.get("call") or {}).get("native_session_id")
                    for x in mine]
        sessions = [s for s in sessions if s]
        if len(sessions) != len(set(sessions)):
            found.append("two of its streams share one session")
        by_stream = {}
        for x in mine:
            spec = ((x.get("assignment") or {}).get("specialist_id"))
            if spec:
                by_stream.setdefault(spec, set()).add(x["stream_id"])
        if any(len(s) > 1 for s in by_stream.values()):
            found.append("one specialist worked two of its streams")
        q = questions.get(qid) or {}
        out.append(_rs_item("RESEARCH_STREAM_INDEPENDENCE", qid,
                            q.get("created_utc") or "", found))
    # REVIEW_PACKET, EVIDENCE_REFERENCE, EXTERNAL_EVIDENCE,
    # RESEARCH_PACKET_FRESHNESS and RESEARCH_CONTEXT_EFFECTIVENESS
    units_by_node = {u["node_id"]: u for u in doc.get("units") or []}
    for p in doc.get("packets") or []:
        payload = p["payload"]
        found = []
        content = {k: payload.get(k) for k in (
            "responses", "evidence", "contradictions", "unknowns",
            "follow_up_queries")}
        if "rp_" + rs_digest({"question": p["question_id"],
                              "stream": p["stream_id"],
                              "attempt": p["attempt_id"],
                              "content": rs_digest(content)})[:32] != \
                p["packet_id"]:
            found.append("its identity does not recompute")
        launch = launches.get(p["attempt_id"])
        if launch is None:
            found.append("no launch of attempt %s is recorded"
                         % p["attempt_id"])
        else:
            unit = units_by_node.get(launch["node_id"]) or {}
            if p["sequence_id"] not in (unit.get("sequences") or []):
                found.append("its sequence is not its unit's")
            if (launch.get("attempt") or {}).get("sequence_id") != \
                    p["sequence_id"]:
                found.append("its attempt is not of its sequence")
            if launch.get("stream_id") != p["stream_id"] or \
                    launch.get("question_id") != p["question_id"]:
                found.append("its stream or question is not its launch's")
            if (launch.get("assignment") or {}).get("assignment_id") != \
                    p["assignment_id"]:
                found.append("its assignment is not its launch's")
            if (launch.get("call") or {}).get("native_session_id") != \
                    p["session_id"]:
                found.append("its session is not its attempt's")
            if launch.get("profile_id") != p["profile_id"]:
                found.append("its profile is not the one its session was"
                             " given")
        out.append(_rs_item("REVIEW_PACKET", p["packet_id"],
                            p["collected_utc"], found))
        mine = regrounded.get(p["packet_id"]) or {}
        evid = []
        recorded = {g.get("evidence_id"): g for g in p["grounding"]}
        for ev in payload.get("evidence") or []:
            g = recorded.get(ev.get("evidence_id")) or {}
            if g.get("result") != mine.get(ev.get("evidence_id")):
                evid.append("%s is recorded %s and grounds %s here" % (
                    ev.get("evidence_id"), g.get("result"),
                    mine.get(ev.get("evidence_id"))))
            if g.get("object") != _rs_object(ev) or \
                    g.get("quality") != _rs_quality(ev):
                evid.append("%s's object or quality is not its locator's"
                            % ev.get("evidence_id"))
        out.append(_rs_item("EVIDENCE_REFERENCE", p["packet_id"],
                            p["collected_utc"], evid))
        web = [ev for ev in payload.get("evidence") or []
               if ev.get("surface") == "WEB"]
        if web:
            ext = []
            for ev in web:
                g = recorded.get(ev.get("evidence_id")) or {}
                prov = g.get("provenance") or {}
                loc = ev.get("locator") or {}
                if g.get("result") == "EXTERNAL" and not (
                        prov.get("url") and prov.get("retrieved_utc")):
                    ext.append("%s keeps no URL or retrieval date"
                               % ev.get("evidence_id"))
                if prov.get("url") != loc.get("url"):
                    ext.append("%s's provenance is not its locator's"
                               % ev.get("evidence_id"))
                excerpt = "sha256:" + hashlib.sha256(_rs_norm(ev.get(
                    "quote")).encode("utf-8")).hexdigest()
                if g.get("excerpt_sha256") != excerpt:
                    ext.append("%s's excerpt digest does not recompute"
                               % ev.get("evidence_id"))
            out.append(_rs_item("EXTERNAL_EVIDENCE", p["packet_id"],
                                p["collected_utc"], ext))
        fresh = []
        for ev in payload.get("evidence") or []:
            g = recorded.get(ev.get("evidence_id")) or {}
            if ev.get("surface") in RS_FILE_SURFACES and \
                    p["packet_id"] in refreshed:
                want = refreshed[p["packet_id"]].get(
                    ev.get("evidence_id")) or {}
            else:
                want = _rs_freshness(ev, (launch or {}).get(
                    "source_revision"), (launch or {}).get("snapshot_id"),
                    p["collected_utc"])
            have = g.get("freshness") or {}
            if have.get("state") != want.get("state"):
                fresh.append("%s is recorded %s and reads %s here" % (
                    ev.get("evidence_id"), have.get("state"),
                    want.get("state")))
            elif have.get("blob") != want.get("blob"):
                fresh.append("%s names another version of its file than"
                             " the one it cites" % ev.get("evidence_id"))
        out.append(_rs_item("RESEARCH_PACKET_FRESHNESS", p["packet_id"],
                            p["collected_utc"], fresh))
        eff = []
        tele = p.get("telemetry") or {}
        q = questions.get(p["question_id"])
        if tele.get("profile_id") != p["profile_id"]:
            eff.append("its telemetry names another profile")
        if q is not None:
            subs = ["%s:%s" % (q["question_id"], s["key"])
                    for s in q["request"].get("subquestions") or []]
            answered = {r["subquestion_id"] for r in
                        payload.get("responses") or []}
            results = {g.get("evidence_id"): g.get("result")
                       for g in p["grounding"]}
            grounded = {r["subquestion_id"] for r in
                        payload.get("responses") or []
                        if any(results.get(ref) in RS_GROUNDED
                               for ref in r["evidence_refs"])}
            want = {"subquestions": len(subs),
                    "answered": len([s for s in subs if s in answered]),
                    "answered_with_grounded_evidence": len(
                        [s for s in subs if s in grounded]),
                    "evidence": len(payload.get("evidence") or [])}
            have = tele.get("completeness") or {}
            for k, v in sorted(want.items()):
                if have.get(k) != v:
                    eff.append("completeness %s is recorded %s, %s here"
                               % (k, have.get(k), v))
        out.append(_rs_item("RESEARCH_CONTEXT_EFFECTIVENESS",
                            p["packet_id"], p["collected_utc"], eff))
    # CORROBORATION
    for v in doc.get("views") or []:
        found = []
        q = questions.get(v["question_id"])
        rows = [packets[i] for i in v["packet_ids"] if i in packets]
        if len(rows) != len(v["packet_ids"]):
            found.append("it names packets that are not recorded")
        if q is None:
            found.append("its question is not recorded")
        else:
            stored = v["payload"]
            view_id, view = rs_view(q, rows, stored.get("streams_missing"),
                                    stored.get("shared_model"))
            if view_id != v["view_id"]:
                found.append("its identity does not recompute")
            if "sha256:" + rs_digest(view) != v["view_digest"]:
                found.append("it is not the view its packets build")
            if "sha256:" + rs_digest(stored) != v["view_digest"]:
                found.append("its digest is not its payload's")
        out.append(_rs_item("CORROBORATION", v["view_id"], v["built_utc"],
                            found))
    # RESEARCH_CONSUMPTION
    for c in doc.get("consumption") or []:
        found = []
        if "ru_" + rs_digest({"view": c["view_id"], "consumer": c["consumer"],
                              "reasoning": c["reasoning_record"]})[:32] != \
                c["consumption_id"]:
            found.append("its identity does not recompute")
        v = views.get(c["view_id"])
        if v is None:
            found.append("its view %s is not recorded" % c["view_id"])
        else:
            if v["view_digest"] != c["view_digest"]:
                found.append("it names another digest than its view's")
            if sorted(v["packet_ids"]) != sorted(c["packet_ids"]):
                found.append("it names other packets than its view's")
        if c["consumer"] not in ("ENGINEER", "ORCHESTRATOR"):
            found.append("consumer %s is no reasoning role" % c["consumer"])
        if not c.get("record_found"):
            found.append("its reasoning record %s is not recorded"
                         % c["reasoning_record"])
        out.append(_rs_item("RESEARCH_CONSUMPTION", c["consumption_id"],
                            c["observed_utc"], found))
    return out


def research_items(checks, kind):
    """Work order 7's research readings: one item per subject."""
    return [(c["when"], c["subject"], c["checks"][kind], c["problems"])
            for c in checks.get("research") or [] if kind in c["checks"]]


# --------------------- what became of each decision (D-TF-109; WO5)
# Work order 5, section 29, on this verifier's own reading: the Delegator is
# asked once per state and its answer is recorded, so each decision of a
# recorded answer has one result, and one marked malformed has a refusal with
# its reason. (A decision dropped before the record, as the rule before did,
# is in no record; this reads every record there is.)

DA_KINDS = ("DECISIONS_ANSWERED",)


def answer_checks(truth):
    """DECISIONS_ANSWERED, one item per recorded answer that decides
    anything, dated by its record."""
    out = []
    for o in (truth.get("reasoning.json") or {}).get(
            "orchestration_reasoning") or []:
        if not o["decisions"]:
            continue
        found = []
        if o["applied"] is None:
            verdict = "OPEN"
        else:
            if o["applied"] != o["decisions"]:
                found.append("%s decision(s) and %s result(s)"
                             % (o["decisions"], o["applied"]))
            if o.get("malformed") != o.get("malformed_refused"):
                found.append("%s malformed decision(s), %s refused"
                             % (o.get("malformed"),
                                o.get("malformed_refused")))
            verdict = "FAIL" if found else "PASS"
        out.append({"subject": "orchestration_cycle:%s"
                               % o["orchestration_cycle_id"],
                    "kind": "answer", "when": o["recorded_utc"],
                    "checks": {"DECISIONS_ANSWERED": verdict},
                    "problems": ["DECISIONS_ANSWERED: " + p for p in found]})
    return out


def answer_items(checks, kind):
    """D-TF-109's production reading: one item per recorded answer."""
    return [(c["when"], c["subject"], c["checks"][kind], c["problems"])
            for c in checks.get("answers") or [] if kind in c["checks"]]


# ---------------------------- a publication begun (D-TF-104; WO5)
# Work order 5, section 29, on this verifier's own reading of the rule: a
# publication's intent is recorded before the branch is moved, and its record
# after, so one that began is either recorded or resumed. At a freeze (no
# driver holds the lease), per sequence with one, its newest intent
# - HAPPENED: the branch moved, so its sequence is past COMMITTING and the
#   permit's use is consumed, once;
# - ABSENT: nothing was published. While its sequence is still COMMITTING the
#   branch had moved to another commit, or did not move in the tries the rule
#   allows, or its run replaced the unit;
# - anything else: nobody read what happened.

PE_EFFECT = "eff-local-canonical-cas"
PE_KINDS = ("PUBLICATION_SETTLED",)
PE_PUBLISHED = ("COMMITTED", "ACCEPTED", "DEPENDENCIES_RELEASED", "COMPLETED")
PE_TRIES = 3     # outcomes.PUBLICATION_TRIES
PE_MOVED = "target_other"


def effect_checks(truth):
    """PUBLICATION_SETTLED, one item per sequence whose publication began,
    dated by its newest intent."""
    by_sequence = {}
    for e in (truth.get("publication.json") or {}).get("effects") or []:
        by_sequence.setdefault(e["sequence_id"], []).append(e)
    out = []
    for sid, mine in sorted(by_sequence.items()):
        last = mine[-1]
        state, where = last["state"], last.get("sequence_state")
        found = []
        if state == "HAPPENED":
            if where not in PE_PUBLISHED:
                found.append("the branch moved to %s and its sequence is %s"
                             % ((last.get("new_value") or "?")[:12], where))
            if last.get("reservation") != "CONSUMED":
                found.append("the permit's use is %s"
                             % last.get("reservation"))
        elif state == "ABSENT":
            tries = len([e for e in mine
                         if e["attempt_id"] == last["attempt_id"]])
            if where in PE_PUBLISHED:
                found.append("nothing was published and its sequence is %s"
                             % where)
            elif where == "COMMITTING" and not (
                    last.get("observation") == PE_MOVED or tries >= PE_TRIES
                    or last.get("replaced")):
                found.append("the branch did not move and nothing tried the"
                             " candidate again")
        else:
            found.append("its intent is %s: nobody read what happened"
                         % state)
        if len([e for e in mine if e["state"] == "HAPPENED"]) > 1:
            found.append("it was published more than once")
        out.append({"subject": sid, "kind": "publication",
                    "when": last["created_utc"],
                    "checks": {"PUBLICATION_SETTLED": "FAIL" if found
                               else "PASS"},
                    "problems": ["PUBLICATION_SETTLED: " + p for p in found],
                    "derived": {"intents": [e["intent_id"] for e in mine],
                                "state": state, "sequence_state": where}})
    return out


def effect_items(checks, kind):
    """D-TF-104's production reading: one item per sequence whose
    publication began."""
    return [(c["when"], c["subject"], c["checks"][kind], c["problems"])
            for c in checks.get("effects") or [] if kind in c["checks"]]


# ------------------------- engineering semantic completion (D-TF-94)
# Work order 5, on this verifier's own reading of the rule (restated here,
# not imported): once an engineering objective subjected one of its designs
# to an independent review, its fulfillment follows the newest applicable
# review of each current design. A review applies when it finished,
# examined the work, stated a judgment, and reviews a design record of the
# objective; a design stops being current when a later design answers a
# review of it (its proposal names one of that review's findings in its
# provenance, or was made in the Engineer cycle that consumed one; a review
# that examined nothing, or judged nothing, is answered only by naming its
# findings, D-TF-98). The Engineer's PROJECT_COMPLETE closes the
# organizational work either way.
#
# ENGINEERING_CLOSURE (D-TF-98): a design a later one replaced holds nothing
# open. A project whose work is finished, whose current designs each have an
# applicable review and which waited for authority all the same, because the
# closure check wanted an examined review of a replaced design, FAILs at
# that wait; a run that completed with such a replaced design recorded as
# replaced PASSes.

ENGINEERING_KINDS = ("ENGINEERING_REVIEW_CURRENT", "ENGINEERING_FULFILLMENT",
                     "ENGINEERING_CLOSURE")
ER_MODE = "ENGINEER_ELEVATED"
ER_CLASSES = ("CREATE_TASK", "INVESTIGATE", "REQUEST_REVIEW")
ER_STATUSES = ("ADMITTED", "QUEUED_FOR_YOU", "REJECTED")
ER_POLICY = "engineering-review/v1"
ER_WAIT = "WAIT_FOR_AUTHORITY"
ER_ACCEPTING = ("ACCEPT", "ACCEPT_WITH_NOTES")
ER_GIVEN_UP = ("ABANDONED", "DELEGATION_REVOKED")
ER_REPAIRS_SPENT = "the objective's repairs budget is spent"


def er_stated(value):
    """What a run's recorded outcome states of D-TF-94, as stated (the
    extractor's stated_engineering_outcome, restated)."""
    if not isinstance(value, dict):
        return None
    basis = value.get("basis") if isinstance(value.get("basis"), dict) \
        else {}
    review = basis.get("engineering_review") \
        if isinstance(basis.get("engineering_review"), dict) else {}
    designs = []
    for d in review.get("designs") or []:
        if not isinstance(d, dict):
            continue
        r = d.get("review") if isinstance(d.get("review"), dict) else {}
        designs.append({"sequence_id": d.get("sequence_id"),
                        "current": d.get("current"),
                        "state": d.get("state"),
                        "superseded_by": d.get("superseded_by"),
                        "review_sequence_id": r.get("sequence_id"),
                        "judgment": r.get("judgment")})
    return {"fulfillment": value.get("fulfillment"),
            "own_fulfillment": basis.get("own_fulfillment"),
            "completion_policy": basis.get("completion_policy"),
            "retired": list(basis.get("retired") or []),
            "rejected": list(basis.get("rejected") or []),
            "unreviewed": list(basis.get("unreviewed") or []),
            "designs": designs}


def er_designs(run):
    """(required, designs): whether the run's objective subjected a design
    to an independent review, and each design of its reviewed lineage with
    whether it is current, what superseded it, and the review that governs
    it, in proposal order."""
    work = run.get("work") or []
    designs, order = {}, {}
    for i, w in enumerate(work):
        if w.get("class") == "REQUEST_REVIEW" or not w.get("record_hash") \
                or not w.get("sequence_id"):
            continue
        designs[w["record_hash"]] = w
        order[w["record_hash"]] = i
    applicable, unjudged, targeted = {}, {}, set()
    for i, w in enumerate(work):
        if w.get("class") != "REQUEST_REVIEW" or \
                w.get("state") != "COMPLETED":
            continue
        target = w.get("review_of")
        if target not in designs:
            continue
        targeted.add(target)
        said = w.get("review") or {}
        if said.get("verdict") != "EXAMINED" or said.get("judgment") is None:
            unjudged.setdefault(target, []).append(w)
            continue
        applicable.setdefault(target, []).append((i, w))
    reported = run.get("review_findings") or {}

    def found_by(rows):
        return {f: c for w in rows for f, c in reported.get(
            w["sequence_id"]) or []}
    superseded, revisions = {}, set()
    for target in sorted(targeted, key=lambda r: order[r]):
        judged = found_by([w for _i, w in applicable.get(target) or []])
        unseen = found_by(unjudged.get(target) or [])
        consumed = {c for c in judged.values() if c is not None}
        for later in sorted(designs, key=lambda r: order[r]):
            if order[later] <= order[target]:
                continue
            w = designs[later]
            named = set(w.get("provenance_findings") or [])
            if named & (set(judged) | set(unseen)) or \
                    w.get("cycle_id") in consumed:
                superseded.setdefault(target, w["sequence_id"])
                revisions.add(later)
    out = []
    for target in sorted(targeted | revisions | set(superseded),
                         key=lambda r: order[r]):
        rows = applicable.get(target) or []
        governing = max(rows, key=lambda x: x[0])[1] if rows else None
        judgment = (governing.get("review") or {}).get("judgment") \
            if governing else None
        out.append({"sequence_id": designs[target]["sequence_id"],
                    "current": target not in superseded,
                    "state": "UNREVIEWED" if governing is None else (
                        "ACCEPTED" if judgment in ER_ACCEPTING
                        else "REJECTED"),
                    "superseded_by": superseded.get(target),
                    "review_sequence_id": governing["sequence_id"]
                    if governing else None,
                    "judgment": judgment})
    return bool(targeted), out


def _er_key(d):
    return canon([d.get("sequence_id"), d.get("current"), d.get("state"),
                  d.get("superseded_by"), d.get("review_sequence_id"),
                  d.get("judgment")])


def er_replaced_unexamined(designs):
    """The designs a later one replaced and no applicable review governs:
    the closure check needs nothing more of them (D-TF-98)."""
    return [d for d in designs if not d["current"]
            and d["state"] == "UNREVIEWED"]


def er_held_waits(run, designs):
    """The objective's waits for authority made when its project could have
    completed: no contract work after the wait, every contract finished,
    every current design with an applicable review, and some replaced
    design with none (the one thing left for the closure check to hold).
    The facts state the work's final states, so a wait the objective's work
    went on after is not judged."""
    work = [w for w in run.get("work") or [] if w.get("sequence_id")]
    if not er_replaced_unexamined(designs) or not work or any(
            w.get("state") not in ("COMPLETED",) + ER_GIVEN_UP for w in work):
        return []
    if any(d["current"] and d["state"] == "UNREVIEWED" for d in designs):
        return []
    last = max(w.get("cycle_id") or 0 for w in work)
    return [w for w in run.get("waits") or [] if (w[1] or 0) > last]


def engineering_checks(truth):
    """The D-TF-94 readings, one item per completed ENGINEER_ELEVATED run
    whose objective subjected a design to an independent review, dated by
    the run's completion: ENGINEERING_REVIEW_CURRENT (the record names the
    policy and exactly the designs, their currency and the reviews that
    govern them, as this reading derives them) and ENGINEERING_FULFILLMENT
    (the recorded fulfillment is the one those reviews give); and D-TF-98's,
    ENGINEERING_CLOSURE: per such run with a replaced, unexamined design
    (PASS when the record says it was replaced), and per wait of a project
    that could have completed (FAIL, dated by the wait)."""
    out = []
    for run in (truth.get("engineering.json") or {}).get("runs") or []:
        required, designs = er_designs(run)
        for wait in er_held_waits(run, designs):
            out.append({
                "subject": wait[0], "objective_id": run["objective_id"],
                "when": wait[2],
                "checks": {"ENGINEERING_CLOSURE": "FAIL"},
                "problems": ["ENGINEERING_CLOSURE: the project waited for"
                             " authority with its work finished and every"
                             " current design reviewed; only replaced"
                             " designs had no examined review (%s)"
                             % ", ".join(d["sequence_id"] for d in
                                         er_replaced_unexamined(designs))],
                "derived": {"required": required, "designs": designs,
                            "wait": wait}})
        if run.get("run_status") != "COMPLETED":
            continue
        subject = {"subject": run["orchestration_id"],
                   "objective_id": run["objective_id"],
                   "when": run.get("run_completed_utc")}
        if not required:
            out.append(dict(subject, checks=dict(
                (k, "NOT_APPLICABLE") for k in ENGINEERING_KINDS),
                problems=[], derived={"required": False}))
            continue
        current = [d for d in designs if d["current"]]
        retired = [w["sequence_id"] for w in run.get("work") or []
                   if w.get("sequence_id") and w.get("state") in ER_GIVEN_UP]
        rejected = [d["sequence_id"] for d in current
                    if d["state"] == "REJECTED"]
        unreviewed = [d["sequence_id"] for d in current
                      if d["state"] == "UNREVIEWED"]
        derived = fulfillment_rule(retired, rejected, unreviewed, [],
                                   run.get("refused_for_budget") or [])
        stated = run.get("recorded") or {}
        checks, problems = {}, []

        found = []
        if stated.get("completion_policy") != ER_POLICY:
            found.append("the record names no review that governs the"
                         " objective (completion policy %s)"
                         % stated.get("completion_policy"))
        else:
            mine = sorted(_er_key(d) for d in designs)
            theirs = sorted(_er_key(d) for d in stated.get("designs") or [])
            if mine != theirs:
                found.append("the record's designs and governing reviews are"
                             " %s; the reviews give %s" % (theirs, mine))
        checks["ENGINEERING_REVIEW_CURRENT"] = "FAIL" if found else "PASS"
        problems += ["ENGINEERING_REVIEW_CURRENT: " + p for p in found]

        found = []
        recorded = stated.get("own_fulfillment") or stated.get("fulfillment")
        if recorded != derived:
            found.append("recorded %s; the reviews give %s"
                         % (recorded, derived))
        checks["ENGINEERING_FULFILLMENT"] = "FAIL" if found else "PASS"
        problems += ["ENGINEERING_FULFILLMENT: " + p for p in found]

        replaced = {d["sequence_id"] for d in er_replaced_unexamined(designs)}
        said = {d.get("sequence_id") for d in stated.get("designs") or []
                if d.get("current") is False}
        if not replaced:
            checks["ENGINEERING_CLOSURE"] = "NOT_APPLICABLE"
        else:
            missing = sorted(replaced - said)
            checks["ENGINEERING_CLOSURE"] = "FAIL" if missing else "PASS"
            if missing:
                problems.append("ENGINEERING_CLOSURE: the record does not"
                                " say %s was replaced" % ", ".join(missing))
        out.append(dict(subject, checks=checks, problems=problems,
                        derived={"required": True, "designs": designs,
                                 "fulfillment": derived}))
    return out


def engineering_items(checks, kind):
    """D-TF-94's and D-TF-98's production readings: one item per
    review-governed engineering run, dated by its completion (and, for
    ENGINEERING_CLOSURE, one per wait of a project that could have
    completed)."""
    return [(c["when"], c["subject"], c["checks"][kind], c["problems"])
            for c in checks.get("engineering") or [] if kind in c["checks"]
            and c["checks"][kind] != "NOT_APPLICABLE"]


# --------------------------- the standing scope and self-update (WO5)
#
# Work order 5, sections 9, 10, 11 and 23 (D-TF-96, D-TF-97). Each reading
# is derived from the facts alone, never from the runtime's own verdicts:
# - STANDING_RECEIPT, per candidate decided while a scope was recorded: a
#   receipt exists exactly when standing-admission/v1 receives it, naming
#   its objective, component, rule and a scope then in force.
# - SELF_UPDATE_PUBLICATION, per standing grant: the work was the standing
#   objective's or received before the grant; with a scope, the effect goes
#   to the scope's canonical ref; one use; the CAS published exactly the
#   effect granted, by the attempt granted; no launch spent more than the
#   allowance; and none of the paths the granted commit changes is one the
#   scope excludes (I-33, D-TF-102), read from Git, and from the grant's own
#   record where it names them (the two agree).
# - SELF_UPDATE_DEPLOYMENT, per self-update: every commit put in effect was
#   published under a standing grant, a received one only after its
#   objective was FULFILLED; the revision is the newest published one below
#   which every received one's objective was FULFILLED (D-TF-105); and
#   a launch ran that revision after the restart.
# - SELF_UPDATE_EFFECTIVE, per self-update: the deployed version recorded,
#   from its own code, that the fix's tests passed.

SU_STANDING_META = "standing_engineering_objective"
SU_SCOPE_META = "standing_engineering_scope"
# D-TF-95 (work order 5, section 14): the admission's recurrence record.
RECURRENCE_COLUMNS = ("recurrence_id", "candidate_id", "dedup_key",
                      "prior_objective_id", "prior_completed_utc",
                      "finding_id", "finding_admitted_utc", "objective_id",
                      "created_utc")
SU_DEPLOYMENT_KINDS = ("self_update", "self_update_failed",
                       "self_update_blocked", "self_update_held",
                       "self_update_effective", "self_update_effect_error")
SU_KINDS = ("STANDING_RECEIPT", "SELF_UPDATE_PUBLICATION",
            "SELF_UPDATE_DEPLOYMENT", "SELF_UPDATE_EFFECTIVE")
SU_ALLOWANCE = 3     # problems.STANDING_PUBLICATIONS, per driver start
SU_FULFILLED = "FULFILLED"


def _su_in_repository(component):
    return bool(component) and ":" not in component and \
        not component.startswith("/") and ".." not in component.split("/")


def su_paths(repositories, facts):
    """The paths a granted commit changes against the commit it was made
    from, as Git has them in the first repository that holds both (a renamed
    file by both its paths), or None."""
    old, new = facts.get("expected_old"), facts.get("new_value")
    if not (old and new):
        return None
    for repo in repositories:
        said = git_out(repo, "diff", "--no-renames", "--name-only", old,
                       new) if repo else None
        if said is not None:
            return sorted(p.strip() for p in said.split("\n") if p.strip())
    return None


def su_excluded(scope, paths):
    """The paths among ``paths`` the recorded scope excludes (the frozen
    authority surfaces, I-33)."""
    rule = (((scope or {}).get("admission") or {}).get("candidates") or {})
    return sorted(p for p in paths or [] if any(
        p == x or p.startswith(x.rstrip("/") + "/")
        for x in rule.get("excluded_paths") or []))


def su_receives(doc, c):
    """(expected, scope digests in force) for one decided candidate, by
    standing-admission/v1 as the recorded scope states it; expected is None
    when no scope was in force at its decision."""
    scope = (doc.get("scope") or {}).get("scope") or {}
    when = c.get("decided_utc") or ""
    digests = [s[2] for s in doc.get("scopes") or []
               if (s[1] or "") <= when and s[2]]
    standing = (doc.get("standing") or {}).get("objective_id")
    if not scope or not digests or not standing:
        return None, digests
    rule = ((scope.get("admission") or {}).get("candidates") or {})
    excluded = rule.get("excluded_paths") or []
    component = c.get("component") or ""
    expected = (
        c.get("status") in ("MINTED", "LINKED") and
        bool(c.get("objective_id")) and c["objective_id"] != standing and
        c.get("created_by_role") in (rule.get("proposers") or []) and
        c.get("proposed_realization") in (rule.get("realizations") or []) and
        _su_in_repository(component) and
        not any(component == p or component.startswith(p + "/")
                for p in excluded) and
        bool(set(c.get("finding_classes") or []) &
             set(rule.get("finding_classes") or [])))
    return expected, digests


def _su_launch_of(launches, when):
    """The launch a record made at ``when`` belongs to: the newest one
    started at or before it."""
    best = None
    for l in launches:
        if (l.get("started_utc") or "") <= (when or "") and (
                best is None or l["started_utc"] > best["started_utc"]):
            best = l
    return best


def self_update_checks(truth):
    doc = truth.get("self_update.json") or {}
    if not doc:
        return []
    launches = [l for l in (truth.get("launches.json") or {}).get(
        "launches") or [] if l.get("started_utc")]
    scope = (doc.get("scope") or {}).get("scope") or {}
    canonical = (scope.get("repository") or {}).get("canonical_ref")
    standing = (doc.get("standing") or {}).get("objective_id")
    receipts = doc.get("receipts") or []
    out = []

    # -- STANDING_RECEIPT --------------------------------------------------
    by_candidate = {}
    for r in receipts:
        by_candidate.setdefault(r["candidate_id"], []).append(r)
    known = set()
    for c in doc.get("candidates") or []:
        known.add(c["candidate_id"])
        expected, digests = su_receives(doc, c)
        if expected is None:
            continue
        mine = by_candidate.get(c["candidate_id"]) or []
        bad = []
        if expected and len(mine) != 1:
            bad.append("the rule receives it; %d receipt(s)" % len(mine))
        if not expected and mine:
            bad.append("the rule does not receive it; it has a receipt")
        for r in mine:
            if r["objective_id"] != c.get("objective_id"):
                bad.append("its receipt names objective %s, the admission %s"
                           % (r["objective_id"], c.get("objective_id")))
            if r["component"] != c.get("component"):
                bad.append("its receipt names component %s" % r["component"])
            if r["scope_sha256"] not in digests:
                bad.append("its receipt names a scope not in force")
            if r["standing_objective_id"] != standing:
                bad.append("its receipt names standing objective %s"
                           % r["standing_objective_id"])
        out.append({"subject": c["candidate_id"], "kind": "receipt",
                    "when": c.get("decided_utc"),
                    "checks": {"STANDING_RECEIPT": "FAIL" if bad
                               else "PASS"},
                    "problems": bad, "derived": {"expected": expected}})
    for r in receipts:
        if r["candidate_id"] not in known:
            out.append({"subject": r["receipt_id"], "kind": "receipt",
                        "when": r["created_utc"],
                        "checks": {"STANDING_RECEIPT": "FAIL"},
                        "problems": ["a receipt for no decided candidate"],
                        "derived": {}})

    # -- SELF_UPDATE_PUBLICATION -------------------------------------------
    received_at = {}
    for r in receipts:
        received_at.setdefault(r["objective_id"], r["created_utc"])
    per_launch, per_sequence = {}, {}
    for g in doc.get("grants") or []:
        launch = _su_launch_of(launches, g["recorded_utc"])
        key = (launch or {}).get("launch_id")
        per_launch[key] = per_launch.get(key, 0) + 1
        per_sequence[g["sequence_id"]] = per_sequence.get(
            g["sequence_id"], 0) + 1
    published = {}
    for g in doc.get("grants") or []:
        facts = g.get("facts") or {}
        origin = g.get("origin_objective_id")
        bad, open_ = [], False
        if not origin:
            bad.append("no admitted work names the sequence")
        elif origin != standing and not (
                origin in received_at and
                received_at[origin] <= g["recorded_utc"]):
            bad.append("granted to %s, which the standing objective did not"
                       " receive before the grant" % origin)
        if facts.get("scope_sha256") or origin != standing:
            if facts.get("target_ref") != canonical:
                bad.append("granted for %s, not the scope's %s"
                           % (facts.get("target_ref"), canonical))
            if not facts.get("expected_old") or not facts.get("new_value"):
                bad.append("the grant names no effect")
        if (g.get("permit") or {}).get("permitted_uses") != 1:
            bad.append("the permit has %s use(s)" % (
                (g.get("permit") or {}).get("permitted_uses")))
        if per_sequence[g["sequence_id"]] > 1:
            bad.append("granted %d times" % per_sequence[g["sequence_id"]])
        launch = _su_launch_of(launches, g["recorded_utc"])
        if per_launch.get((launch or {}).get("launch_id"), 0) > SU_ALLOWANCE:
            bad.append("its launch made %d standing grants (at most %d)"
                       % (per_launch[(launch or {}).get("launch_id")],
                          SU_ALLOWANCE))
        stated = facts.get("changed_paths")
        if stated is not None and g.get("changes") is not None and \
                sorted(stated) != g["changes"]:
            bad.append("the grant names the paths %s; the commit changes %s"
                       % (sorted(stated), g["changes"]))
        outside = su_excluded(scope, (g.get("changes") or [])
                              + list(stated or []))
        if outside:
            bad.append("the granted commit changes what the scope excludes"
                       " (I-33): %s" % ", ".join(sorted(set(outside))))
        happened = [i for i in g.get("intents") or [] if i[5] == "HAPPENED"]
        if not happened:
            open_ = True
        for i in happened:
            if (i[2], i[3], i[4]) != (facts.get("target_ref"),
                                      facts.get("expected_old"),
                                      facts.get("new_value")):
                bad.append("the publication %s is not the effect granted"
                           % i[0])
            elif facts.get("attempt_id") and i[1] != facts["attempt_id"]:
                bad.append("the publication %s is of attempt %s; the grant"
                           " names %s" % (i[0], i[1], facts["attempt_id"]))
            else:
                published[i[4]] = {"sequence_id": g["sequence_id"],
                                   "objective_id": origin,
                                   "target": i[2], "at": i[6]}
        verdict = "FAIL" if bad else ("OPEN" if open_ else "PASS")
        out.append({"subject": g["sequence_id"], "kind": "grant",
                    "when": g["recorded_utc"],
                    "checks": {"SELF_UPDATE_PUBLICATION": verdict},
                    "problems": bad or (["not published yet"] if open_
                                        else []),
                    "derived": {"origin": origin}})

    # -- SELF_UPDATE_DEPLOYMENT and SELF_UPDATE_EFFECTIVE ------------------
    fulfilled_at = {}
    for o in doc.get("received") or []:
        for _run, fulfillment, at in o.get("outcomes") or []:
            if fulfillment == SU_FULFILLED:
                fulfilled_at.setdefault(o["objective_id"], at)
    effects = [e for e in doc.get("deployments") or []
               if e["kind"] == "self_update_effective"]
    for e in doc.get("deployments") or []:
        if e["kind"] != "self_update":
            continue
        facts = e.get("facts") or {}
        to, when = facts.get("to") or e["subject_id"], e["recorded_utc"]
        bad, open_ = [], False
        commits = facts.get("commits") or []
        if not commits:
            bad.append("it names no commit")
        for commit in commits:
            p = published.get(commit)
            if p is None or (p["at"] or "") > when:
                bad.append("%s was not published under a standing grant"
                           " before it" % commit[:12])
                continue
            if p["objective_id"] != standing:
                at = fulfilled_at.get(p["objective_id"])
                if at is None or at > when:
                    bad.append("%s was put in effect before %s was"
                               " FULFILLED" % (commit[:12],
                                               p["objective_id"]))
        # The publications of the one ref follow one another: a revision
        # holds every one published before it.
        clear = None
        order = sorted([(v["at"] or "", c) for c, v in published.items()
                        if v["target"] == canonical and
                        (v["at"] or "") <= when])
        for _at, c in order:
            owner = published[c]["objective_id"]
            done = fulfilled_at.get(owner)
            if owner != standing and (done is None or done > when):
                break
            clear = c
        if order and clear != to:
            bad.append("it deployed %s; the newest publication below which"
                       " every objective was FULFILLED was %s"
                       % (to[:12], (clear or "none")[:12]))
        after = [l for l in launches if (l["started_utc"] or "") >= when and
                 (l.get("code") or {}).get("revision") == to]
        if not after:
            open_ = True
        checks = {"SELF_UPDATE_DEPLOYMENT": "FAIL" if bad
                  else ("OPEN" if open_ else "PASS")}
        problems = ["SELF_UPDATE_DEPLOYMENT: " + p for p in bad]
        if open_ and not bad:
            problems.append("SELF_UPDATE_DEPLOYMENT: no launch has run %s"
                            " since" % to[:12])
        mine = [x for x in effects if x["subject_id"] == to and
                (x["recorded_utc"] or "") >= when]
        found = []
        if not mine:
            checks["SELF_UPDATE_EFFECTIVE"] = "OPEN"
            problems.append("SELF_UPDATE_EFFECTIVE: the deployed version"
                            " recorded no effect")
        else:
            x = mine[0]
            xf = x.get("facts") or {}
            if not xf.get("tests"):
                found.append("its record names no test")
            elif sorted(xf.get("tests") or []) != sorted(
                    facts.get("tests") or []):
                found.append("its tests are not the deployed fix's")
            if xf.get("passed") is not True:
                found.append("the fix's tests did not pass from the deployed"
                             " code (%s)" % xf.get("summary"))
            if xf.get("revision") != to:
                found.append("recorded by revision %s" % xf.get("revision"))
            ran = _su_launch_of(launches, x["recorded_utc"])
            if ((ran or {}).get("code") or {}).get("revision") != to:
                found.append("no launch of %s recorded it" % to[:12])
            checks["SELF_UPDATE_EFFECTIVE"] = "FAIL" if found else "PASS"
            problems += ["SELF_UPDATE_EFFECTIVE: " + p for p in found]
        out.append({"subject": e["event_key"], "kind": "deployment",
                    "when": when, "checks": checks, "problems": problems,
                    "derived": {"to": to, "commits": commits}})
    return out


def self_update_items(checks, kind):
    """D-TF-96's and D-TF-97's production readings, each dated by its
    subject's record."""
    return [(c["when"], c["subject"], c["checks"][kind], c["problems"])
            for c in checks.get("self_update") or [] if kind in c["checks"]
            and c["checks"][kind] != "NOT_APPLICABLE"]


# ------------- a source change and its review (D-TF-100, D-TF-101; WO5)
#
# Work order 5, sections 8, 11, 22 and 29, on this verifier's own reading of
# the two rules (restated here, not imported):
# - CHANGE_REVIEW, per completed orchestrated run with a governed source
#   change: a change is governed when the run had it reviewed, or when the
#   standing objective received its objective under a scope that states the
#   review rule. Its newest review (by when its binding was made) of the
#   record it is bound to, accepted before the run completed, EXAMINED and
#   judged, makes it ACCEPTED or REJECTED; without one it is UNREVIEWED. The
#   run's record names the policy and exactly those, and is not FULFILLED
#   while one of them is not ACCEPTED.
# - REVIEW_BEFORE_PUBLICATION, per finished review that comes first: its
#   contract waits for no acceptance and its prompt names the reviewed
#   record; it worked from the candidate's own commit, which its transcript
#   shows, and the candidate was not published.
# - SELF_UPDATE_REVIEWED, per standing grant made under a scope that states
#   the rule: the review it names is the newest one accepted before the
#   grant that examined exactly the granted attempt and commit; it judged
#   ACCEPT or ACCEPT_WITH_NOTES; and its specialist did not make the change.

CH_MODE = "ORCHESTRATOR_ELEVATED"
CH_PROFILES = ("ENGINEERING", "GENERAL_OPERATION")
CH_POLICY = "change-review/v1"
CH_RULE = "review-before-publication/v1"
CH_ACCEPTING = ("ACCEPT", "ACCEPT_WITH_NOTES")
CH_KINDS = ("CHANGE_REVIEW", "REVIEW_BEFORE_PUBLICATION",
            "SELF_UPDATE_REVIEWED")


def ch_stated(value):
    """What a run's recorded outcome states of D-TF-100, as stated (the
    extractor's stated_change_outcome, restated)."""
    if not isinstance(value, dict):
        return None
    basis = value.get("basis")
    basis = basis if isinstance(basis, dict) else {}
    review = basis.get("change_review")
    review = review if isinstance(review, dict) else {}
    return {"fulfillment": value.get("fulfillment"),
            "own_fulfillment": basis.get("own_fulfillment"),
            "completion_policy": basis.get("completion_policy"),
            "changes": [[c.get("node_key"), c.get("sequence_id"),
                         c.get("state"), c.get("required"),
                         c.get("review_sequence_id"), c.get("judgment")]
                        for c in review.get("changes") or []
                        if isinstance(c, dict)]}


def ch_rule_holds(doc, when):
    """Whether the scope in force at ``when`` states the review rule."""
    rule = None
    for at, states in doc.get("scopes") or []:
        if (at or "") <= (when or ""):
            rule = states
    return rule == CH_RULE


def ch_states(run, said, required, before):
    """Each governed change of one run: [node_key, sequence_id, state,
    required, the governing review's sequence, its judgment]."""
    out = []
    for c in run.get("changes") or []:
        if c["status"] == "CANCELLED":
            continue
        live = [r for r in c["reviews"] if r[1] != "CANCELLED"]
        if not live and not required:
            continue
        sid, record = (c["bindings"][-1][0], c["bindings"][-1][1]) \
            if c["bindings"] else (None, None)
        judged = []
        for key, status, rsid, _ordinal, at, _bstatus in live:
            r = said.get(rsid) or {}
            if r.get("reviews_record") != record or \
                    r.get("examined") != "EXAMINED" or \
                    not r.get("judgment") or not r.get("accepted_utc") or (
                        before and r["accepted_utc"] > before):
                continue
            judged.append((at or "", r["accepted_utc"], rsid, r["judgment"]))
        if not judged:
            out.append([c["node_key"], sid, "UNREVIEWED", required, None,
                        None])
            continue
        _at, _acc, rsid, judgment = max(judged)
        out.append([c["node_key"], sid, "ACCEPTED" if judgment in
                    CH_ACCEPTING else "REJECTED", required, rsid, judgment])
    return out


def change_checks(truth):
    """The D-TF-100 and D-TF-101 readings."""
    doc = truth.get("changes.json") or {}
    said = {r["sequence_id"]: r for r in doc.get("reviews") or []}
    out = []
    for run in doc.get("runs") or []:
        if run.get("run_status") != "COMPLETED":
            continue
        when = run.get("run_completed_utc")
        required = bool(run.get("received")) and ch_rule_holds(doc, when)
        derived = ch_states(run, said, required, when)
        item = {"subject": run["orchestration_id"], "kind": "run",
                "objective_id": run["objective_id"], "when": when}
        if not derived:
            out.append(dict(item, checks={"CHANGE_REVIEW": "NOT_APPLICABLE"},
                            problems=[], derived={"changes": []}))
            continue
        stated = run.get("recorded") or {}
        found = []
        if stated.get("completion_policy") != CH_POLICY:
            found.append("the record names no review that governs its source"
                         " changes (completion policy %s)"
                         % stated.get("completion_policy"))
        elif sorted(map(canon, stated.get("changes") or [])) != sorted(
                map(canon, derived)):
            found.append("the record's changes are %s; the reviews give %s"
                         % (stated.get("changes"), derived))
        left = [c for c in derived if c[2] != "ACCEPTED"]
        recorded = stated.get("own_fulfillment") or stated.get("fulfillment")
        if left and recorded == "FULFILLED":
            found.append("recorded FULFILLED over %s" % ", ".join(
                "%s (%s)" % (c[0], c[2]) for c in left))
        out.append(dict(item, checks={
            "CHANGE_REVIEW": "FAIL" if found else "PASS"},
            problems=["CHANGE_REVIEW: " + p for p in found],
            derived={"changes": derived}))

    for r in doc.get("reviews") or []:
        if not r.get("before_publication") or not r.get("accepted_utc"):
            continue
        found = []
        candidate = r.get("candidate") or [None, None, None, None]
        if r.get("waits_for_acceptance"):
            found.append("its contract waits for the change's acceptance")
        if not r.get("prompt_names_record"):
            found.append("its prompt does not name the record it reviews")
        if not candidate[2]:
            found.append("its assignment names no candidate")
        elif r.get("source_revision") != candidate[2]:
            found.append("it worked from %s; the candidate is %s" % (
                r.get("source_revision"), candidate[2]))
        if candidate[3]:
            found.append("the candidate was already published")
        if candidate[2] and r.get("commit_shown") is False:
            found.append("its transcript never shows the candidate's commit")
        out.append({"subject": r["sequence_id"], "kind": "review",
                    "when": r["accepted_utc"],
                    "checks": {"REVIEW_BEFORE_PUBLICATION": "FAIL" if found
                               else "PASS"},
                    "problems": ["REVIEW_BEFORE_PUBLICATION: " + p
                                 for p in found],
                    "derived": {"candidate": r.get("candidate"),
                                "judgment": r.get("judgment")}})

    records = {s["sequence_id"]: s.get("record_hash") for s in (
        truth.get("sequences.json") or {}).get("sequences") or []}
    for g in (truth.get("self_update.json") or {}).get("grants") or []:
        if not ch_rule_holds(doc, g["recorded_utc"]):
            continue
        facts = g.get("facts") or {}
        # Before: by the journal's own order, never by a clock reading.
        granted = (g.get("permit") or {}).get("granted_seq")
        record = records.get(g["sequence_id"])
        mine = sorted(
            (r["accepted_seq"], r["sequence_id"]) for r in said.values()
            if r.get("before_publication") and r.get("accepted_seq")
            and granted is not None and r["accepted_seq"] < granted
            and r.get("reviews_record") == record
            and r.get("examined") == "EXAMINED" and r.get("judgment")
            and (r.get("candidate") or [None] * 3)[1] ==
            facts.get("attempt_id")
            and (r.get("candidate") or [None] * 3)[2] ==
            facts.get("new_value"))
        named = (facts.get("review") or {}).get("sequence_id")
        found = []
        if not named:
            found.append("it names no review")
        if not mine:
            found.append("no review of the granted candidate (attempt %s,"
                         " commit %s) was accepted before it" % (
                             facts.get("attempt_id"),
                             facts.get("new_value")))
        else:
            r = said[mine[-1][1]]
            if named and named != r["sequence_id"]:
                found.append("it names review %s; the newest is %s" % (
                    named, r["sequence_id"]))
            if r["judgment"] not in CH_ACCEPTING:
                found.append("the newest review (%s) judged %s" % (
                    r["sequence_id"], r["judgment"]))
            if r.get("specialist_id") in (
                    doc.get("authors") or {}).get(g["sequence_id"], []):
                found.append("the review's specialist made the change")
        out.append({"subject": g["sequence_id"], "kind": "grant",
                    "when": g["recorded_utc"],
                    "checks": {"SELF_UPDATE_REVIEWED": "FAIL" if found
                               else "PASS"},
                    "problems": ["SELF_UPDATE_REVIEWED: " + p
                                 for p in found],
                    "derived": {"review": mine[-1][1] if mine else None}})
    return out


def change_items(checks, kind):
    """D-TF-100's and D-TF-101's production readings, each dated by its
    subject's record."""
    return [(c["when"], c["subject"], c["checks"][kind], c["problems"])
            for c in checks.get("changes") or [] if kind in c["checks"]
            and c["checks"][kind] != "NOT_APPLICABLE"]


# -------------------------------------------------------- mail (D-TF-82)

MAIL_KINDS = ("MAIL_CHAIN", "MAIL_BINDING", "MAIL_POLICY", "MAIL_LIFECYCLE",
              "MAIL_NOTICE", "MAIL_READ", "MAIL_REPLY", "MAIL_FORWARD",
              "MAIL_ANSWER_READ")
# The lifecycle, as this verifier reads the design: each status and those
# that may follow it.
MAIL_NEXT = {
    None: ("CREATED",),
    "CREATED": ("ADMITTED", "REFUSED", "EXPIRED"),
    "ADMITTED": ("STAGED", "DELIVERED", "EXPIRED", "WITHDRAWN"),
    "STAGED": ("DELIVERED", "EXPIRED", "WITHDRAWN"),
    "DELIVERED": ("OBSERVED_READ", "RESPONDED", "ACKNOWLEDGED", "FORWARDED",
                  "EXPIRED", "WITHDRAWN", "CLOSED"),
    "OBSERVED_READ": ("RESPONDED", "ACKNOWLEDGED", "FORWARDED", "EXPIRED",
                      "WITHDRAWN", "CLOSED"),
    "RESPONDED": ("CLOSED",), "ACKNOWLEDGED": ("CLOSED",),
    "FORWARDED": ("CLOSED",)}
MAIL_DISPOSALS = ("RESPONDED", "ACKNOWLEDGED", "FORWARDED")
# Who may say what to whom in a first build (PROP-38, OPEN-32).
MAIL_SYSTEM_ROUTES = {
    "SYSTEM:DRIVER": {"PACE": ("ORCHESTRATOR",), "DEADLINE": ("ORCHESTRATOR",),
                      "NOTICE": ("ORCHESTRATOR", "SESSION")},
    "SYSTEM:TASKFORCE": {"NOTICE": ("ORCHESTRATOR", "SESSION")},
    "SYSTEM:VERIFIER": {"NOTICE": ("ENGINEER", "ORCHESTRATOR")},
    "SYSTEM:ROUTER": {"NOTICE": ("SESSION",)}}
MAIL_SESSION_KINDS = {"QUESTION": "ENGINEER", "SCOPE_REPORT": "ORCHESTRATOR",
                      "SUPPORT_REQUEST": "ORCHESTRATOR",
                      "PROGRESS": "ORCHESTRATOR"}
MAIL_ROLE_KINDS = {"ENGINEER": ("ANSWER", "DECLINE", "NOTICE", "QUESTION"),
                   "ORCHESTRATOR": ("ANSWER", "NOTICE", "QUESTION",
                                    "HAND_OFF")}
MAIL_READ_SHARE = 0.95


def mail_id(row):
    """A message's id on this verifier's reading of the router's rule."""
    return "mm_" + hashlib.sha256(json.dumps(
        [row["mailbox"], row["ordinal"], row["sender"], row["kind"],
         row["in_reply_to"], row["body_sha256"]], sort_keys=True,
        separators=(",", ":"), ensure_ascii=False).encode(
            "utf-8")).hexdigest()[:32]


def _mail_strings(value, out):
    if isinstance(value, str):
        out.append(value)
    elif isinstance(value, dict):
        for v in value.values():
            _mail_strings(v, out)
    elif isinstance(value, list):
        for v in value:
            _mail_strings(v, out)


def mail_text(data):
    """A transcript's strings, folded, one per line (JSON or JSON lines);
    None for none or a compressed one."""
    if not data or data[:4] == b"\x28\xb5\x2f\xfd":
        return None
    raw = data.decode("utf-8", "replace")
    strings = []
    try:
        _mail_strings(json.loads(raw), strings)
    except ValueError:
        for line in raw.splitlines():
            if line.strip():
                try:
                    _mail_strings(json.loads(line), strings)
                except ValueError:
                    strings.append(line)
    return "\n".join(" ".join(s.split()) for s in strings)


def mail_seen(body, text):
    lines = [x for x in (" ".join(l.split()) for l in str(body).splitlines())
             if x]
    if text is None:
        return 0, len(lines)
    return sum(1 for x in lines if x in text or json.dumps(
        x, ensure_ascii=False)[1:-1] in text), len(lines)


def mail_upto(data, when):
    """D-TF-83: a JSON-lines transcript as the provider had written it at
    ``when``: its bytes before the first line whose "timestamp" is later;
    all of it when none is."""
    if data is None or not when:
        return data
    at, kept = instant_key(when), 0
    for line in data.splitlines(True):
        try:
            record = json.loads(line.decode("utf-8", "replace"))
        except ValueError:
            record = None
        stamp = record.get("timestamp") if isinstance(record, dict) else None
        if isinstance(stamp, str) and instant_key(stamp) > at:
            return data[:kept]
        kept += len(line)
    return data


def mail_route_refusal(m, sessions, runs):
    """Why the first build's policy forbids an admitted message, or
    None."""
    s_kind, _a, s_id = m["sender"].partition("@")
    r_kind, _b, r_id = m["mailbox"].partition("@")
    kind = m["kind"]
    if r_kind not in ("ENGINEER", "ORCHESTRATOR", "SESSION"):
        return "the mailbox is no principal's"
    if kind == "FORWARD":
        if (s_kind == "ENGINEER" and r_kind == "ORCHESTRATOR" and
                runs.get(r_id) == s_id) or (
                s_kind == "ORCHESTRATOR" and r_kind == "ENGINEER" and
                runs.get(s_id) == r_id):
            return None
        return "a forward goes only between an objective's Engineer and" \
               " its Delegator"
    if s_kind == "SESSION":
        s = sessions.get(s_id)
        if s is None:
            return "the sending session is not one the Taskforce staffed"
        if r_kind == "SESSION":
            return "a session wrote to a session (OPEN-32)"
        want = r_kind if kind == "ANSWER" and m["in_reply_to"] \
            else MAIL_SESSION_KINDS.get(kind)
        if want != r_kind:
            return "a session does not send %s to %s" % (kind, r_kind)
        if r_kind == "ENGINEER" and r_id != s["objective_id"]:
            return "a session wrote across objectives"
        if r_kind == "ORCHESTRATOR" and r_id != s["orchestration_id"]:
            return "a session wrote outside its run"
        return None
    if s_kind in MAIL_ROLE_KINDS:
        if kind not in MAIL_ROLE_KINDS[s_kind]:
            return "%s does not send %s" % (s_kind, kind)
        if r_kind == s_kind:
            return "a role wrote to its own kind of mailbox"
        if r_kind == "SESSION":
            t = sessions.get(r_id) or {}
            if s_kind == "ENGINEER" and t.get("objective_id") != s_id:
                return "the Engineer wrote across objectives"
            if s_kind == "ORCHESTRATOR" and \
                    t.get("orchestration_id") != s_id:
                return "a Delegator wrote outside its run"
        elif s_kind == "ENGINEER" and runs.get(r_id) != s_id:
            return "the Engineer wrote across objectives"
        elif s_kind == "ORCHESTRATOR" and runs.get(s_id) != r_id:
            return "a Delegator wrote across objectives"
        return None
    allowed = (MAIL_SYSTEM_ROUTES.get(m["sender"]) or {}).get(kind)
    if allowed is None:
        return "%s does not send %s" % (m["sender"], kind)
    if r_kind not in allowed:
        return "%s sends %s only to %s" % (m["sender"], kind,
                                           " or ".join(allowed))
    return None


def _in_effect(notice, when):
    """Whether a notice was in effect at ``when``: inside one of its
    intervals, and not closed before it."""
    if not when:
        return False
    if notice.get("closed_utc") and instant_key(notice["closed_utc"]) <= \
            instant_key(when):
        return False
    return any(instant_key(i[0]) <= instant_key(when) < instant_key(i[1])
               for i in notice.get("intervals") or [])


def mail_checks(truth):
    """D-TF-82 over the facts, one item per message and one per notice:
    MAIL_CHAIN (its id is its digest, its body its content sha256, its
    mailbox's chain gapless, its id once); MAIL_BINDING (its mailbox's owner
    is its objective and run; a session's message is bound to its sender's
    assignment and, from an outbox, is the bytes that session wrote);
    MAIL_POLICY (the first build's routes); MAIL_LIFECYCLE (its events
    follow the lifecycle; a session's message staged once, into that
    session, as the bytes admitted, listed in the index, then delivered);
    MAIL_NOTICE (a notice's copy given only while the notice was in effect;
    every session launched in effect given one); MAIL_READ (what a
    session read its transcript shows, in the bytes the read names, with
    which its admitted transcript begins; what a role read its reasoning
    record names); MAIL_REPLY (a reply answers what its sender received
    and goes back to who sent it; only the mailbox's owner disposes of a
    message, by an action bound to its reasoning); MAIL_FORWARD (a forward
    carries its original's provenance, and only between an objective's
    Engineer and Delegator); MAIL_ANSWER_READ (D-TF-83: a message its
    session answered, which the session's transcript showed it read when
    the answer was collected, is recorded read before the answer disposed
    of it)."""
    doc = truth.get("mail.json") or {}
    messages = doc.get("messages") or []
    if not messages:
        return []
    by_id, dup = {}, set()
    for m in messages:
        if m["message_id"] in by_id:
            dup.add(m["message_id"])
        by_id[m["message_id"]] = m
    sessions = {s["attempt_id"]: s for s in doc.get("sessions") or []}
    runs = dict((r[0], r[1]) for r in doc.get("runs") or [])
    deliveries, collections, forwards, forwarded, actions = {}, {}, {}, {}, {}
    for d in doc.get("deliveries") or []:
        deliveries.setdefault(d["message_id"], []).append(d)
    for c in doc.get("collections") or []:
        if c.get("message_id"):
            collections.setdefault(c["message_id"], []).append(c)
    for f in doc.get("forwards") or []:
        forwards.setdefault(f["forward_message_id"], []).append(f)
        forwarded.setdefault(f["original_message_id"], []).append(f)
    for a in doc.get("actions") or []:
        actions.setdefault(a["message_id"], []).append(a)
    reasoning = {r["reasoning_id"]: r for r in doc.get("reasoning") or []}
    notices = {n["notice_id"]: n for n in doc.get("notices") or []}
    created = {s["attempt_id"]: s.get("created_utc") for s in (
        truth.get("sessions.json") or {}).get("sessions") or []}
    chain_ok, boxes = {}, {}
    for m in messages:
        boxes.setdefault(m["mailbox"], []).append(m)
    for box in boxes.values():
        previous = None
        for n, m in enumerate(sorted(box, key=lambda x: x["ordinal"]), 1):
            chain_ok[m["message_id"]] = m["ordinal"] == n and \
                m["previous_message_id"] == previous
            previous = m["message_id"]

    def owner(box):
        kind, _s, ident = box.partition("@")
        if kind == "SESSION":
            s = sessions.get(ident)
            return (s["objective_id"], s["orchestration_id"]) if s else None
        if kind == "ENGINEER" and ident:
            return ident, None
        if kind == "ORCHESTRATOR" and ident in runs:
            return runs[ident], ident
        return None

    items = []
    for m in messages:
        checks = {k: "PASS" for k in ("MAIL_CHAIN", "MAIL_BINDING",
                                      "MAIL_LIFECYCLE")}
        problems = []

        def fail(kind, why):
            checks[kind] = "FAIL"
            problems.append("%s: %s" % (kind, why))

        statuses = [e[0] for e in m["events"]]
        admitted = "ADMITTED" in statuses
        box_kind, _s, box_id = m["mailbox"].partition("@")
        s_kind, _t, s_id = m["sender"].partition("@")
        # MAIL_CHAIN
        if not m["id_holds"]:
            fail("MAIL_CHAIN", "its id is not its own digest")
        if not m["body_holds"]:
            fail("MAIL_CHAIN", "its body does not hash to its content sha256")
        if not chain_ok.get(m["message_id"]):
            fail("MAIL_CHAIN", "its mailbox's chain breaks at it")
        if m["message_id"] in dup:
            fail("MAIL_CHAIN", "its id is listed twice")
        # MAIL_BINDING
        if m["recipient"] != m["mailbox"]:
            fail("MAIL_BINDING", "its recipient is not its mailbox")
        own = owner(m["mailbox"])
        if admitted:
            if own is None:
                fail("MAIL_BINDING", "its mailbox names no principal")
            else:
                if m["objective_id"] != own[0]:
                    fail("MAIL_BINDING", "its mailbox belongs to objective"
                                         " %s; it names %s" % (
                                             own[0], m["objective_id"]))
                if box_kind != "ENGINEER" and m["orchestration_id"] != own[1]:
                    fail("MAIL_BINDING", "its mailbox belongs to run %s; it"
                                         " names %s" % (
                                             own[1], m["orchestration_id"]))
        binding = m.get("sender_binding") or {}
        origin = m.get("origin") or {}
        if s_kind == "SESSION":
            if s_id not in sessions:
                fail("MAIL_BINDING", "its sender is no session the"
                                     " Taskforce staffed")
            if admitted and binding.get("attempt_id") != s_id:
                fail("MAIL_BINDING", "its sender is not the session it is"
                                     " bound to")
            if origin.get("kind") == "outbox":
                found = collections.get(m["message_id"]) or []
                if len(found) != 1:
                    fail("MAIL_BINDING", "%d outbox files were collected as"
                                         " it" % len(found))
                else:
                    c = found[0]
                    if c["attempt_id"] != s_id:
                        fail("MAIL_BINDING", "its outbox file was collected"
                                             " from another session")
                    if not c["bytes_hold"] or c["file_sha256"] != \
                            origin.get("file_sha256"):
                        fail("MAIL_BINDING", "its outbox file's bytes are"
                                             " not the ones recorded")
                    if c["file_body_sha256"] != m["body_sha256"]:
                        fail("MAIL_BINDING", "it is not what its session"
                                             " wrote")
        elif s_kind not in MAIL_ROLE_KINDS and \
                m["sender"] not in MAIL_SYSTEM_ROUTES:
            fail("MAIL_BINDING", "its sender is no principal")
        elif binding:
            fail("MAIL_BINDING", "only a session's message is bound to an"
                                 " assignment")
        # MAIL_POLICY
        if admitted:
            why = mail_route_refusal(m, sessions, runs)
            checks["MAIL_POLICY"] = "PASS" if why is None else "FAIL"
            if why:
                problems.append("MAIL_POLICY: " + why)
        else:
            checks["MAIL_POLICY"] = "NOT_APPLICABLE"
        # MAIL_LIFECYCLE
        previous = None
        for status in statuses:
            if status not in MAIL_NEXT.get(previous, ()):
                fail("MAIL_LIFECYCLE", "%s after %s" % (status, previous))
                break
            previous = status
        if statuses and m["status"] != statuses[-1]:
            fail("MAIL_LIFECYCLE", "its row says %s, its last event %s" % (
                m["status"], statuses[-1]))
        found = deliveries.get(m["message_id"]) or []
        if box_kind == "SESSION" and "STAGED" in statuses:
            staged = next(e for e in m["events"] if e[0] == "STAGED")
            if len(found) != 1:
                fail("MAIL_LIFECYCLE", "%d deliveries are recorded for it"
                     % len(found))
            for d in found:
                if d["attempt_id"] != box_id:
                    fail("MAIL_LIFECYCLE", "it was written into another"
                                           " session's inbox")
                if not d["bytes_hold"]:
                    fail("MAIL_LIFECYCLE", "its staged bytes do not hash to"
                                           " their delivery sha256")
                if d["file_message_id"] != m["message_id"] or \
                        d["file_body_sha256"] != m["body_sha256"]:
                    fail("MAIL_LIFECYCLE", "its staged file is not the"
                                           " message admitted")
                if not d["index_holds"] or not d["index_lists"]:
                    fail("MAIL_LIFECYCLE", "its inbox index does not list it")
                if (staged[3] or {}).get("delivery_sha256") != \
                        d["delivery_sha256"]:
                    fail("MAIL_LIFECYCLE", "its staging names other bytes")
                if ("DELIVERED" in statuses) != bool(d["delivered_utc"]):
                    fail("MAIL_LIFECYCLE", "its delivery and its record of"
                                           " it disagree")
        elif box_kind == "SESSION" and ("DELIVERED" in statuses or found):
            fail("MAIL_LIFECYCLE", "it reached its session without being"
                                   " staged")
        elif box_kind != "SESSION" and found:
            fail("MAIL_LIFECYCLE", "a role's mail written into an inbox")
        # MAIL_READ
        if "OBSERVED_READ" not in statuses:
            checks["MAIL_READ"] = "NOT_APPLICABLE"
        else:
            ev = next(e for e in m["events"]
                      if e[0] == "OBSERVED_READ")[3] or {}
            if box_kind == "SESSION":
                r = m.get("read") or {}
                named = ev.get("transcript_prefix")
                shown = bool(r.get("transcript")) and r.get("id_seen") \
                    and r.get("lines_total") and r["lines_seen"] >= \
                    MAIL_READ_SHARE * r["lines_total"]
                if isinstance(named, dict):
                    # D-TF-83: read in the bytes it names (the transcript as
                    # it stood, or all of it), with which the session's
                    # admitted transcript begins.
                    p = r.get("prefix") or {}
                    ok = shown and p.get("holds") is True and \
                        p.get("bytes") == named.get("bytes") and \
                        p.get("sha256") == named.get("sha256") and (
                            ev.get("transcript") is None or
                            r.get("transcript") == addr(ev["transcript"]))
                else:
                    ok = shown and r.get("transcript") == \
                        addr(ev.get("transcript") or "")
            else:
                rs = reasoning.get(ev.get("reasoning_id"))
                named = dict((x[0], x[1]) for x in (rs or {}).get(
                    "record_names") or [])
                ok = rs is not None and rs["mailbox"] == m["mailbox"] and \
                    rs["record_present"] and m["message_id"] in named and \
                    m["message_id"] in (rs.get("message_ids") or []) and \
                    named[m["message_id"]] in (None, m["body_sha256"])
            checks["MAIL_READ"] = "PASS" if ok else "FAIL"
            if not ok:
                problems.append("MAIL_READ: what it is said to be read by"
                                " does not show it")
        # MAIL_ANSWER_READ (D-TF-83)
        a = m.get("answered_read") or {}
        if not (a.get("id_seen") and a.get("lines_total") and
                a["lines_seen"] >= MAIL_READ_SHARE * a["lines_total"]):
            checks["MAIL_ANSWER_READ"] = "NOT_APPLICABLE"
        elif "OBSERVED_READ" in statuses and "RESPONDED" in statuses and \
                statuses.index("OBSERVED_READ") < statuses.index("RESPONDED"):
            checks["MAIL_ANSWER_READ"] = "PASS"
        else:
            checks["MAIL_ANSWER_READ"] = "FAIL"
            problems.append("MAIL_ANSWER_READ: its session's transcript showed"
                            " it read when its answer was collected (%s), and"
                            " no read was recorded before the answer disposed"
                            " of it" % a.get("until"))
        # MAIL_REPLY
        disposals = [e for e in m["events"] if e[0] in MAIL_DISPOSALS]
        if not (m["in_reply_to"] and admitted) and not disposals:
            checks["MAIL_REPLY"] = "NOT_APPLICABLE"
        else:
            checks["MAIL_REPLY"] = "PASS"
            if m["in_reply_to"] and admitted:
                parent = by_id.get(m["in_reply_to"])
                if parent is None:
                    fail("MAIL_REPLY", "it answers no message")
                else:
                    if parent["mailbox"] != m["sender"]:
                        fail("MAIL_REPLY", "it answers a message its sender"
                                           " never received")
                    first = parent["sender"]
                    if parent["kind"] == "FORWARD" and \
                            parent.get("forward_of") in by_id:
                        first = by_id[parent["forward_of"]]["sender"]
                    if m["mailbox"] != first:
                        fail("MAIL_REPLY", "it went to %s, not to %s who sent"
                                           " what it answers" % (
                                               m["mailbox"], first))
            for status, _when, actor, ev in disposals:
                own_acts = [a for a in actions.get(m["message_id"]) or []
                            if a["actor"] == m["mailbox"]]
                if actor != m["mailbox"]:
                    fail("MAIL_REPLY", "%s by %s, not by its mailbox's owner"
                         % (status, actor))
                if not own_acts:
                    fail("MAIL_REPLY", "no action of its mailbox's owner"
                                       " disposed of it")
                if status == "RESPONDED":
                    reply = by_id.get((ev or {}).get("reply"))
                    if reply is None or reply["in_reply_to"] != \
                            m["message_id"] or reply["sender"] != \
                            m["mailbox"]:
                        fail("MAIL_REPLY", "its response is no reply to it")
                for a in own_acts:
                    if box_kind in MAIL_ROLE_KINDS:
                        rs = reasoning.get(a.get("reasoning_id"))
                        if rs is None or rs["mailbox"] != m["mailbox"] or \
                                m["message_id"] not in (
                                    rs.get("message_ids") or []):
                            fail("MAIL_REPLY", "its owner's action is bound"
                                               " to no reasoning that names"
                                               " it")
                    out = a.get("outgoing_message_id")
                    if out:
                        sent = by_id.get(out)
                        link = "forward_of" if a["action"] == "FORWARD" \
                            else "in_reply_to"
                        if sent is None or sent.get(link) != \
                                m["message_id"] or a["content_sha256"] != \
                                sent["body_sha256"]:
                            fail("MAIL_REPLY", "the action's message is not"
                                               " the one it sent")
        # MAIL_FORWARD
        if m["kind"] != "FORWARD" and "FORWARDED" not in statuses:
            checks["MAIL_FORWARD"] = "NOT_APPLICABLE"
        else:
            checks["MAIL_FORWARD"] = "PASS"
            if m["kind"] == "FORWARD":
                found_f = forwards.get(m["message_id"]) or []
                if len(found_f) != 1:
                    fail("MAIL_FORWARD", "no forward record carries its"
                                         " provenance")
                else:
                    f = found_f[0]
                    orig = by_id.get(f["original_message_id"])
                    if orig is None or m.get("forward_of") != \
                            orig["message_id"]:
                        fail("MAIL_FORWARD", "it forwards no message it"
                                             " names")
                    else:
                        if not (orig["mailbox"] == f["forwarded_by"] ==
                                m["sender"]):
                            fail("MAIL_FORWARD", "its forwarder did not hold"
                                                 " the original")
                        if (f["original_sender"], f["original_recipient"]) \
                                != (orig["sender"], orig["recipient"]):
                            fail("MAIL_FORWARD", "its record misstates the"
                                                 " original's sender or"
                                                 " recipient")
                        if not (f["original_body_sha256"] ==
                                orig["body_sha256"] == m["body_sha256"]):
                            fail("MAIL_FORWARD", "its body is not the"
                                                 " original's")
                        if f["destination"] != m["mailbox"]:
                            fail("MAIL_FORWARD", "its record names another"
                                                 " destination")
                        if not any(e[0] == "FORWARDED" and (
                                e[3] or {}).get("forward_message_id") ==
                                m["message_id"] for e in orig["events"]):
                            fail("MAIL_FORWARD", "the original does not say"
                                                 " it was forwarded here")
                    s_role, _u, s_ident = m["sender"].partition("@")
                    d_role, _v, d_ident = m["mailbox"].partition("@")
                    if not ((s_role == "ENGINEER" and d_role ==
                             "ORCHESTRATOR" and runs.get(d_ident) ==
                             s_ident) or (s_role == "ORCHESTRATOR" and
                                          d_role == "ENGINEER" and
                                          runs.get(s_ident) == d_ident)):
                        fail("MAIL_FORWARD", "a forward goes only between an"
                                             " objective's Engineer and its"
                                             " Delegator")
            if "FORWARDED" in statuses and not any(
                    f["forward_message_id"] in by_id
                    for f in forwarded.get(m["message_id"]) or []):
                fail("MAIL_FORWARD", "it is said forwarded and no forward"
                                     " carries it")
        # MAIL_NOTICE (a copy of a notice)
        if m.get("notice_id"):
            n = notices.get(m["notice_id"])
            given = [e[1] for e in m["events"] if e[0] == "STAGED"] or (
                [e[1] for e in m["events"] if e[0] == "CREATED"]
                if (m.get("origin") or {}).get("at_launch") else [])
            if n is None:
                checks["MAIL_NOTICE"] = "FAIL"
                problems.append("MAIL_NOTICE: its notice is not recorded")
            elif given and not _in_effect(n, given[0]):
                checks["MAIL_NOTICE"] = "FAIL"
                problems.append("MAIL_NOTICE: it was given at %s, when its"
                                " notice was not in effect" % given[0])
            else:
                checks["MAIL_NOTICE"] = "PASS"
        items.append({"subject": m["message_id"], "mailbox": m["mailbox"],
                      "when": m["created_utc"], "checks": checks,
                      "problems": problems})
    copies = {}
    for m in messages:
        if m.get("notice_id"):
            copies.setdefault(m["notice_id"], set()).add(m["mailbox"])
    for n in notices.values():
        missing = []
        run = n.get("orchestration_id")
        for aid, s in sorted(sessions.items()):
            if s["orchestration_id"] != run:
                continue
            reach = (n["scope"] == "run" and n["target"] == run) or (
                n["scope"] == "unit" and n["target"] == s["node_id"]) or (
                n["scope"] == "line" and n["target"] == "%s:%s:%s" % (
                    run, s["capability"], s["role"]))
            if reach and _in_effect(n, created.get(aid)) and \
                    "SESSION@" + aid not in copies.get(n["notice_id"], ()):
                missing.append(aid)
        items.append({"subject": n["notice_id"], "mailbox": None,
                      "when": n["created_utc"],
                      "checks": {"MAIL_NOTICE": "FAIL" if missing
                                 else "PASS"},
                      "problems": ["MAIL_NOTICE: sessions launched while it"
                                   " was in effect were not given it: %s"
                                   % ", ".join(missing)] if missing else []})
    return items


def mail_items(checks, kind):
    """D-TF-82's production readings: one item per message (and, for
    MAIL_NOTICE, per notice), dated by its creation."""
    return [(c["when"], c["subject"], c["checks"][kind], c["problems"])
            for c in checks.get("mail") or [] if kind in c["checks"]
            and c["checks"][kind] != "NOT_APPLICABLE"]


def environment_items(checks, kind):
    """D-TF-81's production readings: one item per halt (and, for the
    evidence, per launch), dated by the halt or the launch."""
    return [(c["when"], c["subject"], c["checks"][kind], c["problems"])
            for c in checks.get("environment") or [] if kind in c["checks"]
            and c["checks"][kind] != "NOT_APPLICABLE"]


# ------------------------------------------ objective realization readings
# Work order 2026-12-02, phases 4 to 12, on this verifier's own reading of
# the design (the runtime's rules restated here, not imported).

REALIZATION_KINDS = ("OBJECTIVE_REALIZATION", "ENGINEERING_ROUTE",
                     "ORCHESTRATION_ROUTE", "DESIGN_CONSTRAINTS",
                     "ENGINEERING_REASONING_APPLIED", "FINDING_OWNERSHIP",
                     "OBJECTIVE_CANDIDATE", "OBJECTIVE_PROMOTION",
                     "OBJECTIVE_DEDUPLICATION", "OBJECTIVE_RELATION",
                     # Work order 5, section 14 (D-TF-95).
                     "OBJECTIVE_RECURRENCE",
                     # Work order 5, section 29 (D-TF-108).
                     "CANDIDATE_CONSTRAINTS")
RZ_MODES = ("DIRECT", "ENGINEER_ELEVATED", "ORCHESTRATOR_ELEVATED")
RZ_POLICY = "declared-realization/v1"
RZ_INPUT_SHAPE = "coordinator-input/v1"
RZ_DESIGN_SHAPE = "engineering-design-request/v1"
RZ_CONTRACT_CLASSES = ("CREATE_TASK", "INVESTIGATE", "REQUEST_REVIEW")
RZ_UNIT_CLASSES = RZ_CONTRACT_CLASSES + ("DECOMPOSE_TASK",)
RZ_RELATIONS = ("DISCOVERED_BY", "REQUIRED_BY")
RZ_PROPOSERS = ("ENGINEER", "ORCHESTRATOR")
RZ_MAX_DEPTH = 3
# The Engineer's own diagnosis of a problem (problems.PROBLEM_FINDING_ROLE).
RZ_PROBLEM_ROLE = "engineer"
RZ_FULFILLED = "FULFILLED"
RZ_AWAITING = "AWAITING_REQUIRED_OBJECTIVES"


def rz_bytes(value):
    """The runtime's canonical JSON bytes: sorted keys, no spaces, UTF-8,
    anything else as its text."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"), default=str).encode("utf-8")


def rz_constraints(value):
    """A stored constraint list as the Coordinator reads it: each entry as
    text, in the order stated."""
    if value in (None, ""):
        return []
    if isinstance(value, list):
        return [str(c) for c in value]
    return [str(value)]


def rz_constraint_sha(constraints):
    return digest(rz_bytes(list(constraints or [])))


def rz_route(frozen):
    """The declared-realization rule: ``(mode, [(finding kind,
    consequence)])``; mode None is HELD."""
    mode = frozen.get("realization")
    if mode is None:
        return None, [("REALIZATION_UNDECLARED", "HELD")]
    if mode not in RZ_MODES:
        return None, [("REALIZATION_INVALID", "HELD")]
    if (frozen.get("constraints") or []) and mode != "ENGINEER_ELEVATED":
        return mode, [("DESIGN_CONSTRAINTS_WITHOUT_DESIGN_PLANNER",
                       "ROUTED_AS_DECLARED")]
    return mode, []


def rz_target(target):
    target = target if isinstance(target, dict) else {}
    component = str(target.get("component") or "").strip().replace(
        "\\", "/").lower().strip("/")
    requirements = sorted({str(r).strip() for r in
                           target.get("requirements") or [] if str(r).strip()})
    return {"component": component, "requirements": requirements}


def rz_dedup_key(c):
    """The problem a candidate names: its target, realization and
    constraints (its text only when it names no target)."""
    target = rz_target(c.get("target"))
    key = {"target": target, "realization": c.get("proposed_realization"),
           "constraints_sha256": rz_constraint_sha(
               c.get("design_constraints") or [])}
    if not target["component"] and not target["requirements"]:
        key["text"] = " ".join((c.get("proposed_text") or "").lower().split())
    return "ock_" + hashlib.sha256(rz_bytes(key)).hexdigest()[:32]


def rz_content_digest(c):
    content = {"parent_objective_id": c.get("parent_objective_id"),
               "finding_ids": sorted(c.get("finding_ids") or []),
               "evidence_refs": sorted(c.get("evidence_refs") or []),
               "proposed_text": c.get("proposed_text"),
               "proposed_realization": c.get("proposed_realization"),
               "design_constraints": list(c.get("design_constraints") or []),
               "target": rz_target(c.get("target")),
               "scope_delta": c.get("scope_delta"),
               "relation": c.get("relation"),
               "created_by_role": c.get("created_by_role")}
    return "sha256:" + hashlib.sha256(rz_bytes(content)).hexdigest()


def rz_relation_id(parent, child, kind):
    return "or_" + hashlib.sha256(rz_bytes(
        {"parent": parent, "child": child, "kind": kind})).hexdigest()[:32]


def optional_doc_holds(name, truth):
    """Whether the snapshot holds what an optional fact document states: a
    scan from before the document's mechanism has nothing to state in it."""
    doc = truth.get(name) or {}
    if name == "seats.json":
        # A ledger has had seats since long before the document; only a
        # scan made since it has one.
        return False
    if name == "authority.json":
        # Permit counters and assignments are older than the document; what
        # only a scan made since it can state is an object of work order 6.
        return any(doc.get(k) for k in (
            "allowances", "authorizations", "requests", "permits",
            "evaluations", "reviews", "support_changes"))
    if name == "research.json":
        # Work order 7: what only a scan made since can state is a research
        # record.
        return any(doc.get(k) for k in (
            "questions", "catalogs", "snapshots", "packets", "views"))
    if name == "changes.json":
        # A ledger holds source changes from before D-TF-100; what only a
        # scan made since can state is the rule, a review made under it, or
        # a record that names the policy.
        return any(s[1] for s in doc.get("scopes") or []) or any(
            r.get("before_publication") for r in doc.get("reviews") or []
        ) or any((r.get("recorded") or {}).get("completion_policy") ==
                 CH_POLICY for r in doc.get("runs") or [])
    if name != "realization.json":
        return any(doc.values())
    return bool(doc.get("held_inputs") or doc.get("admission_findings")
                or doc.get("planning_inputs") or doc.get("unit_assessments")
                or doc.get("candidates") or doc.get("relations")
                or any(d.get("input") for d in doc.get("decisions") or [])
                or any(f.get("owner") for f in doc.get("findings") or [])
                or any(r.get("shape") == RZ_DESIGN_SHAPE
                       for r in doc.get("design_requests") or []))


def _rz_item(kind, subject, when, problems):
    return {"subject": subject, "when": when,
            "checks": {kind: "FAIL" if problems else "PASS"},
            "problems": ["%s: %s" % (kind, p) for p in problems]}


def realization_checks(truth):
    """The realization readings over the facts (work order 2026-12-02), one
    item per subject and reading:
    - OBJECTIVE_REALIZATION, per Coordinator decision and held input: its
      recorded input is the objective's exact frozen fields, in canonical
      bytes that hash to the decision's digest; the route is the one the
      declaration gives by the published rule, with that rule's admission
      findings; one run realizes it, in that mode. A decision of another
      policy routed from no declaration.
    - ENGINEERING_ROUTE, per ENGINEER_ELEVATED run: one design request
      carrying the objective's constraint identity; the Delegator never
      planned the objective; every unit the Engineer planned for it was
      assessed (Engineer.Assessment) and went on only READY; no contract
      names who executes it; the run completed only with its objective.
    - ORCHESTRATION_ROUTE, per ORCHESTRATOR_ELEVATED and DIRECT run: no
      design request and no Engineer.Planning; every admitted unit had a
      READY assessment adopted before its proposal; no contract names who
      executes it; a DIRECT objective has no Delegator either.
    - DESIGN_CONSTRAINTS, per planning input and per cycle that planned an
      ENGINEER_ELEVATED objective: the constraint identity it planned from
      is its constraints', the objective's frozen one, and its design
      request's.
    - ENGINEERING_REASONING_APPLIED, per Engineer reasoning binding of an
      ENGINEER_ELEVATED run: a design request, adopted by the first cycle
      that proposed for the objective after it was filed, with the sha256 of
      that cycle's recorded proposals as its content and its node's output;
      an open one has no cycle that should have adopted it.
    - FINDING_OWNERSHIP, per finding: one owner, the one its route gives it
      when it was assigned; only its owner took it as a planning stimulus,
      under a reasoning record that exists; a finding a planner consumed or
      was shown is its stimulus.
    - OBJECTIVE_CANDIDATE, per candidate: its id is its content's digest,
      its key the problem's, its constraint identity its constraints', its
      origin its first finding's.
    - CANDIDATE_CONSTRAINTS, per candidate that states design constraints:
      it declares ENGINEER_ELEVATED, the one route whose planner reads them.
    - OBJECTIVE_PROMOTION, per decided candidate: the deterministic
      admission's outcome (refused without provenance or past the depth
      bound, linked to an earlier equal problem, else minted), and the
      objective it minted is the candidate's, frozen, related to the
      parent.
    - OBJECTIVE_DEDUPLICATION, per promoted candidate: one objective per
      problem key, and one key per objective.
    - OBJECTIVE_RELATION, per relation: bound to its candidate, and to the
      parent's fulfillment as its kind says: REQUIRED_BY in every later
      completion's basis, and holding the parent back while unfulfilled;
      DISCOVERED_BY never."""
    doc = truth.get("realization.json") or {}
    if not doc:
        return []
    items = []
    objectives = dict((o["objective_id"], o)
                      for o in doc.get("objectives") or [])
    decisions = doc.get("decisions") or []
    runs = doc.get("runs") or []
    decision_by_id = dict((d["decision_id"], d) for d in decisions)
    decisions_of = {}
    for d in decisions:
        decisions_of.setdefault(d["objective_id"], []).append(d)
    runs_of_decision, runs_of = {}, {}
    for r in runs:
        runs_of_decision.setdefault(r["coordinator_decision_id"], []).append(
            r)
        runs_of.setdefault(r["objective_id"], []).append(r)
    admission = doc.get("admission_findings") or []
    reasoning = doc.get("orchestration_objectives") or []
    delegator_planned = {}
    for entry in reasoning:
        for oid in entry[1] or []:
            delegator_planned.setdefault(oid, []).append(entry)
    reasoning_by_digest = dict((e[0], e) for e in reasoning)
    proposals = doc.get("proposals") or []
    proposals_of = {}
    for p in proposals:
        proposals_of.setdefault(p["objective_id"], []).append(p)
    requests = doc.get("design_requests") or []
    requests_of_run = {}
    for q in requests:
        requests_of_run.setdefault(q["orchestration_id"], []).append(q)
    planning = doc.get("planning_inputs") or []
    planning_at = dict(((p["cycle_id"], p["objective_id"]), p)
                       for p in planning)
    units_of_proposal = {}
    for u in doc.get("unit_assessments") or []:
        if u.get("proposal_id"):
            units_of_proposal.setdefault(u["proposal_id"], []).append(u)
    cycles = dict((c["cycle_id"], c) for c in doc.get("cycles") or [])
    sentinel = doc.get("sentinel_cycle")
    findings = doc.get("findings") or []
    findings_by_id = dict((f["finding_id"], f) for f in findings)
    bound = {}
    for seq, node, run in doc.get("bindings") or []:
        bound.setdefault(seq, []).append((node, run))
    claims = {}
    for c in doc.get("sequence_claims") or []:
        claims.setdefault(c[0], []).append(c)
    runs_by_id = dict((r["orchestration_id"], r) for r in runs)
    candidates = doc.get("candidates") or []
    candidate_by_id = dict((c["candidate_id"], c) for c in candidates)
    relations = doc.get("relations") or []
    outcomes_of = {}
    for o in doc.get("outcomes") or []:
        outcomes_of.setdefault(o["objective_id"], []).append(o)

    def frozen_of(oid):
        o = objectives.get(oid) or {}
        cons = rz_constraints(o.get("constraints"))
        return o, cons, rz_constraint_sha(cons)

    def proposed_after(p, d):
        return d is None or (p["created_utc"] or "") >= (
            d["created_utc"] or "")

    # -- OBJECTIVE_REALIZATION -------------------------------------------
    def input_problems(entry, oid):
        if not entry or not isinstance(entry.get("input"), dict):
            return ["its exact input is not recorded"], None
        frozen = entry["input"]
        out = []
        o, cons, _sha = frozen_of(oid)
        if frozen.get("shape") != RZ_INPUT_SHAPE:
            out.append("its input is not a %s" % RZ_INPUT_SHAPE)
        if frozen.get("objective_id") != oid:
            out.append("its input names objective %s"
                       % frozen.get("objective_id"))
        if hashlib.sha256(rz_bytes(frozen)).hexdigest() != \
                entry.get("input_sha256"):
            out.append("the recorded input is not the canonical bytes of the"
                       " fields it states")
        if entry.get("input_sha256") != entry.get("input_digest"):
            out.append("the recorded input does not hash to the digest"
                       " recorded with it")
        if frozen.get("constraints_sha256") != rz_constraint_sha(
                frozen.get("constraints") or []):
            out.append("its constraint identity is not its constraints'")
        if not o:
            out.append("its objective %s is not in the store" % oid)
            return out, frozen
        if digest((frozen.get("text") or "").encode("utf-8")) != \
                o.get("text_sha256"):
            out.append("its text is not the objective's")
        if frozen.get("realization") != o.get("realization"):
            out.append("its realization %s is not the objective's declared"
                       " %s" % (frozen.get("realization"),
                                o.get("realization")))
        if list(frozen.get("constraints") or []) != cons:
            out.append("its constraints are not the objective's")
        if frozen.get("authored_by") != o.get("authored_by"):
            out.append("its author is not the objective's")
        return out, frozen

    def found_findings(oid, input_digest):
        return sorted((a["kind"], a["consequence"]) for a in admission
                      if a["objective_id"] == oid and
                      a["input_digest"] == input_digest)

    for d in decisions:
        if d["policy_id"] != RZ_POLICY:
            items.append(_rz_item(
                "OBJECTIVE_REALIZATION", d["decision_id"], d["created_utc"],
                ["policy %s routed it %s from no declared realization"
                 % (d["policy_id"], d["elevation_mode"])]))
            continue
        bad, frozen = input_problems(d.get("input"), d["objective_id"])
        if d.get("input") and d["input"].get("input_digest") != \
                d["input_digest"]:
            bad.append("the decision's digest is not its recorded input's")
        if frozen is not None:
            mode, expected = rz_route(frozen)
            if mode is None:
                bad.append("its declaration routes nowhere, and it was routed"
                           " %s" % d["elevation_mode"])
            elif d["elevation_mode"] != mode:
                bad.append("it routed %s where the declaration routes %s"
                           % (d["elevation_mode"], mode))
            got = found_findings(d["objective_id"], d["input_digest"])
            if got != sorted(expected):
                bad.append("its admission findings %s are not the rule's %s"
                           % (got, sorted(expected)))
        for other in decisions:
            if other is not d and other["policy_id"] == RZ_POLICY and \
                    other["input_digest"] == d["input_digest"] and \
                    other["elevation_mode"] != d["elevation_mode"]:
                bad.append("decision %s routed the same input %s"
                           % (other["decision_id"], other["elevation_mode"]))
        realized = runs_of_decision.get(d["decision_id"]) or []
        if not realized:
            bad.append("no run realizes it")
        for r in realized:
            if r["mode"] != d["elevation_mode"] or \
                    r["objective_id"] != d["objective_id"]:
                bad.append("run %s is %s for %s" % (
                    r["orchestration_id"], r["mode"], r["objective_id"]))
        items.append(_rz_item("OBJECTIVE_REALIZATION", d["decision_id"],
                              d["created_utc"], bad))
    for h in doc.get("held_inputs") or []:
        bad, frozen = input_problems(h, h["objective_id"])
        if h["input_id"] != "held_" + (h["input_digest"] or "")[:32]:
            bad.append("its id is not its digest's")
        if frozen is not None:
            mode, expected = rz_route(frozen)
            if mode is not None:
                bad.append("a declaration that routes %s was held" % mode)
            got = found_findings(h["objective_id"], h["input_digest"])
            if got != sorted(expected):
                bad.append("its admission findings %s are not the rule's %s"
                           % (got, sorted(expected)))
        if any(x["input_digest"] == h["input_digest"] for x in decisions):
            bad.append("a decision was made from the input it held")
        if not decisions_of.get(h["objective_id"]) and \
                runs_of.get(h["objective_id"]):
            bad.append("a run realizes the objective it held")
        items.append(_rz_item("OBJECTIVE_REALIZATION", h["input_id"],
                              h["recorded_utc"], bad))

    # -- ENGINEERING_ROUTE and ORCHESTRATION_ROUTE ------------------------
    def identity_problems(p):
        if p.get("execution_identity_keys"):
            return ["proposal %s's contract names %s" % (
                p["proposal_id"], ", ".join(p["execution_identity_keys"]))]
        return []

    for r in runs:
        oid, run_id = r["objective_id"], r["orchestration_id"]
        d = decision_by_id.get(r["coordinator_decision_id"])
        o, _cons, cons_sha = frozen_of(oid)
        mine = [p for p in proposals_of.get(oid) or []
                if proposed_after(p, d)]
        bad = []
        if d is None or d["elevation_mode"] != r["mode"]:
            bad.append("no %s decision of the Coordinator routes it"
                       % r["mode"])
        if r["mode"] == "ENGINEER_ELEVATED":
            reqs = requests_of_run.get(run_id) or []
            design = [q for q in reqs if q["shape"] == RZ_DESIGN_SHAPE]
            if not design:
                bad.append("no design request realizes its Engineer reasoning"
                           " (%s)" % (", ".join(sorted(set(
                               str(q["shape"]) for q in reqs)))
                                      or "nothing filed"))
            elif len(design) > 1:
                bad.append("%d design requests realize it" % len(design))
            for q in design:
                if q["constraints_sha256"] != cons_sha:
                    bad.append("its design request carries constraints %s;"
                               " the objective's are %s" % (
                                   q["constraints_sha256"], cons_sha))
                if q["realization"] != "ENGINEER_ELEVATED":
                    bad.append("its design request says %s"
                               % q["realization"])
            if delegator_planned.get(oid):
                bad.append("the Delegator planned it (%d reasoning record(s))"
                           % len(delegator_planned[oid]))
            for p in mine:
                bad += identity_problems(p)
                if p["origin_kind"] == "ORCHESTRATION_NODE":
                    bad.append("proposal %s came from an orchestration unit"
                               % p["proposal_id"])
                    continue
                # A contract goes on only assessed READY; a decomposition's
                # parts are its child contracts, each assessed as its unit.
                if p["class"] not in RZ_CONTRACT_CLASSES or \
                        p["status"] == "REJECTED":
                    continue
                units = units_of_proposal.get(p["proposal_id"]) or []
                if not units:
                    bad.append("proposal %s (cycle %s) went on unassessed"
                               % (p["proposal_id"], p["cycle_id"]))
                elif any(u["verdict"] != "READY" for u in units):
                    bad.append("proposal %s went on with a unit not READY"
                               % p["proposal_id"])
            if r["status"] == "COMPLETED" and o.get("status") != "COMPLETE":
                bad.append("the run completed while its objective is %s"
                           % o.get("status"))
            items.append(_rz_item("ENGINEERING_ROUTE", run_id,
                                  r["created_utc"], bad))
            continue
        if r["mode"] not in ("ORCHESTRATOR_ELEVATED", "DIRECT"):
            continue
        design = [q for q in requests_of_run.get(run_id) or []
                  if q["shape"] == RZ_DESIGN_SHAPE]
        if design:
            bad.append("a design request was filed for it (%s)"
                       % design[0]["request_id"])
        planned = sorted(set(p["cycle_id"] for p in planning
                             if p["objective_id"] == oid))
        if planned:
            bad.append("Engineer.Planning planned it (cycle(s) %s)"
                       % ", ".join(str(c) for c in planned[:6]))
        if r["mode"] == "DIRECT" and delegator_planned.get(oid):
            bad.append("the Delegator planned a DIRECT objective")
        for p in mine:
            bad += identity_problems(p)
            if p["origin_kind"] != "ORCHESTRATION_NODE":
                if p["class"] in RZ_UNIT_CLASSES:
                    bad.append("Engineer cycle %s proposed unit %s for it"
                               % (p["cycle_id"], p["proposal_id"]))
                continue
            if not p["sequence_id"]:
                continue
            ready = [a for a in p["assessed"] if a[1] == "READY" and
                     (a[2] or "") <= (p["created_utc"] or "")]
            if not ready:
                bad.append("unit %s was admitted (%s) with no READY"
                           " assessment before it" % (
                               p["origin_id"], p["sequence_id"]))
        items.append(_rz_item("ORCHESTRATION_ROUTE", run_id, r["created_utc"],
                              bad))

    # -- DESIGN_CONSTRAINTS -----------------------------------------------
    for p in planning:
        o, cons, cons_sha = frozen_of(p["objective_id"])
        bad = []
        if rz_constraint_sha(p["constraints"]) != p["constraints_sha256"]:
            bad.append("the identity it records is not its constraints'")
        if not o:
            bad.append("its objective is not in the store")
        elif p["constraints_sha256"] != cons_sha:
            bad.append("it planned from constraints %s; the objective's"
                       " frozen constraints are %s"
                       % (p["constraints_sha256"], cons_sha))
        if o and p["realization"] != o.get("realization"):
            bad.append("it records realization %s; the objective declares %s"
                       % (p["realization"], o.get("realization")))
        if p["design_request_id"]:
            q = next((x for x in requests
                      if x["request_id"] == p["design_request_id"]), None)
            if q is None or q["objective_id"] != p["objective_id"]:
                bad.append("its design request %s is not its objective's"
                           % p["design_request_id"])
            elif q["constraints_sha256"] != p["constraints_sha256"] or \
                    rz_constraint_sha(q["constraints"]) != \
                    q["constraints_sha256"]:
                bad.append("its design request carries other constraints")
        if not (cycles.get(p["cycle_id"]) or {}).get("recorded"):
            bad.append("cycle %s's reasoning is not recorded" % p["cycle_id"])
        items.append(_rz_item("DESIGN_CONSTRAINTS", "%s@cycle:%s" % (
            p["objective_id"], p["cycle_id"]), p["recorded_utc"], bad))
    for oid, ds in sorted(decisions_of.items()):
        if ds[-1]["elevation_mode"] != "ENGINEER_ELEVATED":
            continue
        seen = set()
        for p in proposals_of.get(oid) or []:
            cid = p["cycle_id"]
            if p["origin_kind"] == "ORCHESTRATION_NODE" or cid is None or \
                    cid == sentinel or cid in seen:
                continue
            seen.add(cid)
            if (cid, oid) not in planning_at:
                items.append(_rz_item(
                    "DESIGN_CONSTRAINTS", "%s@cycle:%s" % (oid, cid),
                    p["created_utc"],
                    ["cycle %s planned it and recorded no constraints it"
                     " planned from" % cid]))

    # -- ENGINEERING_REASONING_APPLIED ------------------------------------
    for q in requests:
        r = runs_by_id.get(q["orchestration_id"]) or {}
        if r.get("mode") != "ENGINEER_ELEVATED":
            continue
        oid = q["objective_id"]
        bad, verdict = [], None
        later = sorted(set(
            p["cycle_id"] for p in proposals_of.get(oid) or []
            if p["origin_kind"] != "ORCHESTRATION_NODE" and
            p["cycle_id"] not in (None, sentinel) and
            (p["created_utc"] or "") >= (q["created_utc"] or "")))
        if q["shape"] != RZ_DESIGN_SHAPE:
            bad.append("the node was realized by a %s binding, not a design"
                       " request" % q["shape"])
        elif q["adopted_utc"]:
            did = q["decision_id"] or ""
            cid = int(did[len("cycle:"):]) if did.startswith("cycle:") and \
                did[len("cycle:"):].isdigit() else None
            c = cycles.get(cid) if cid is not None else None
            if c is None or not c.get("recorded"):
                bad.append("adopted as %s, which is no recorded planning"
                           " cycle" % did)
            else:
                if not any(x[1] == oid for x in c["proposals"]):
                    bad.append("cycle %s proposed nothing for the objective"
                               % cid)
                if q["content_sha256"] != c["proposals_sha256"]:
                    bad.append("its content is not cycle %s's recorded"
                               " proposals" % cid)
                if later and later[0] < cid:
                    bad.append("cycle %s proposed for the objective first and"
                               " did not adopt it" % later[0])
            if q["node_status"] != "COMPLETED":
                bad.append("its node is %s" % q["node_status"])
            if ["ENGINEERING_DECISION", q["decision_id"],
                    q["content_sha256"]] not in q["outputs"]:
                bad.append("its node's output is not the adopted decision")
        else:
            if q["node_status"] == "COMPLETED" or q["outputs"]:
                bad.append("its node has an output and the request was never"
                           " adopted")
            if later:
                bad.append("cycle %s proposed for the objective and the"
                           " request is still open" % later[0])
            elif r.get("status") == "ACTIVE":
                verdict = "OPEN"
            else:
                bad.append("its run is %s and the request was never"
                           " answered" % r.get("status"))
        entry = _rz_item("ENGINEERING_REASONING_APPLIED", q["request_id"],
                         q["created_utc"], bad)
        if verdict and not bad:
            entry["checks"]["ENGINEERING_REASONING_APPLIED"] = verdict
        items.append(entry)

    # -- FINDING_OWNERSHIP ------------------------------------------------
    standing = doc.get("standing_objective")

    def owners_for(f, at):
        """The owners the route gives a finding at ``at``: one, or several
        when its sequence realizes units of several runs."""
        if f.get("role") == RZ_PROBLEM_ROLE and standing:
            return [("ENGINEER", "ENGINEER@%s" % standing, standing)]
        out = []
        for node, run_id in bound.get(f["sequence_id"]) or []:
            run = runs_by_id.get(run_id) or {}
            mode = run.get("mode")
            if mode == "ORCHESTRATOR_ELEVATED":
                out.append(("ORCHESTRATOR", "ORCHESTRATOR@%s" % run_id,
                            run.get("objective_id")))
            elif mode == "DIRECT":
                out.append(("NONE", "NONE", run.get("objective_id")))
            else:
                out.append(("ENGINEER", "ENGINEER@%s" % run.get(
                    "objective_id"), run.get("objective_id")))
        if out:
            return out
        claimed = claims.get(f["sequence_id"]) or []
        if not claimed:
            return [("NONE", "NONE", None)]
        oid = claimed[0][1]
        ds = [d for d in decisions_of.get(oid) or []
              if (d["created_utc"] or "") <= (at or "")]
        mode = ds[-1]["elevation_mode"] if ds else None
        if mode in (None, "ENGINEER_ELEVATED"):
            return [("ENGINEER", "ENGINEER@%s" % oid, oid)]
        return [("NONE", "NONE", oid)]

    for f in findings:
        owner, bad = f.get("owner"), []
        consumed = f["consumed_in_cycle"]
        stimuli = f.get("stimuli") or []
        if owner is None:
            if consumed is None:
                entry = _rz_item("FINDING_OWNERSHIP", f["finding_id"],
                                 f["admitted_utc"], [])
                entry["checks"]["FINDING_OWNERSHIP"] = "OPEN"
                items.append(entry)
                continue
            items.append(_rz_item(
                "FINDING_OWNERSHIP", f["finding_id"], f["admitted_utc"],
                ["consumed in cycle %s with no recorded owner" % consumed]))
            continue
        role = owner["owner_role"]
        allowed = owners_for(f, owner.get("assigned_utc"))
        if (role, owner["owner"], owner["objective_id"]) not in allowed:
            bad.append("owned by %s (%s); its route gives %s" % (
                owner["owner"], owner["objective_id"], ", ".join(
                    "%s (%s)" % (a[1], a[2]) for a in allowed)))
        others = sorted(set(s[0] for s in stimuli) - {role})
        if others:
            bad.append("%s took it as a planning stimulus; it is %s's"
                       % (" and ".join(others), owner["owner"]))
        for s in stimuli:
            if s[0] == "ORCHESTRATOR":
                e = reasoning_by_digest.get(s[1][len("orchestration:"):]) \
                    if s[1].startswith("orchestration:") else None
                if e is None:
                    bad.append("its Delegator stimulus %s names no recorded"
                               " reasoning" % s[1])
                elif owner["objective_id"] not in (e[1] or []):
                    bad.append("its Delegator stimulus %s reasoned about"
                               " other objectives" % s[1])
        if role == "ENGINEER":
            if consumed is not None and consumed == sentinel:
                bad.append("it was handed over though Engineer.Planning owns"
                           " it")
            elif consumed is not None and \
                    ["ENGINEER", "cycle:%s" % consumed] not in stimuli:
                bad.append("planning cycle %s consumed it and did not take it"
                           " as its stimulus" % consumed)
        else:
            if consumed is not None and consumed != sentinel:
                bad.append("Engineer.Planning consumed it in cycle %s"
                           % consumed)
            if role == "ORCHESTRATOR" and not any(
                    s[0] == "ORCHESTRATOR" for s in stimuli):
                shown = [e for e in reasoning
                         if owner["objective_id"] in (e[1] or []) and
                         len(e) > 2 and (e[2] or "") >
                         (f["admitted_utc"] or "")]
                if shown:
                    bad.append("the Delegator reasoned over its run after it"
                               " was admitted (%s) and did not take it as"
                               " its stimulus" % shown[0][2])
        items.append(_rz_item("FINDING_OWNERSHIP", f["finding_id"],
                              f["admitted_utc"], bad))

    # -- OBJECTIVE_CANDIDATE ----------------------------------------------
    for c in candidates:
        bad = []
        if c["created_by_role"] not in RZ_PROPOSERS:
            bad.append("proposed by %s" % c["created_by_role"])
        if c["relation"] not in RZ_RELATIONS:
            bad.append("its relation is %s" % c["relation"])
        if c["proposed_realization"] not in RZ_MODES:
            bad.append("it declares %s" % c["proposed_realization"])
        if not c["finding_ids"]:
            bad.append("it rests on no finding")
        if not (c["proposed_text"] or "").strip() or \
                not (c["scope_delta"] or "").strip():
            bad.append("its text or scope delta is empty")
        if rz_content_digest(c) != c["content_digest"]:
            bad.append("its content digest is not its content's")
        if c["candidate_id"] != "oc_" + (c["content_digest"] or "")[
                len("sha256:"):][:32]:
            bad.append("its id is not its content digest's")
        if c["constraints_sha256"] != rz_constraint_sha(
                c["design_constraints"]):
            bad.append("its constraint identity is not its constraints'")
        if c["dedup_key"] != rz_dedup_key(c):
            bad.append("its key is not its problem's")
        first = findings_by_id.get(sorted(c["finding_ids"])[0]) \
            if c["finding_ids"] else None
        if first is not None:
            if c["originating_sequence_id"] != first["sequence_id"] or \
                    c["originating_attempt_id"] != first.get("attempt_id"):
                bad.append("its origin is not its first finding's")
            units = bound.get(first["sequence_id"]) or []
            if units and (c["originating_node_id"],
                          c["originating_run_id"]) not in units:
                bad.append("its originating unit is not the one its first"
                           " finding's sequence realizes")
        items.append(_rz_item("OBJECTIVE_CANDIDATE", c["candidate_id"],
                              c["created_utc"], bad))

    # -- CANDIDATE_CONSTRAINTS (D-TF-108) ---------------------------------
    for c in candidates:
        stated = list(c["design_constraints"] or [])
        if stated:
            items.append(_rz_item(
                "CANDIDATE_CONSTRAINTS", c["candidate_id"], c["created_utc"],
                [] if c["proposed_realization"] == "ENGINEER_ELEVATED" else
                ["it states %d design constraint(s) and declares %s: nobody"
                 " who plans, builds or reviews its objective is shown them"
                 % (len(stated), c["proposed_realization"])]))

    # -- OBJECTIVE_PROMOTION ----------------------------------------------
    def provenance_problem(c):
        if not c["finding_ids"]:
            return "it rests on no finding"
        for fid in c["finding_ids"]:
            f = findings_by_id.get(fid)
            if f is None:
                return "finding %s does not exist" % fid
            o = f.get("owner")
            if o is None:
                return "finding %s has no recorded owner" % fid
            if o["owner_role"] != c["created_by_role"]:
                return "finding %s is %s's, not the %s's" % (
                    fid, o["owner"], c["created_by_role"])
            if o["objective_id"] != c["parent_objective_id"]:
                return "finding %s is about %s, not the parent %s" % (
                    fid, o["objective_id"], c["parent_objective_id"])
        if c["parent_objective_id"] not in objectives:
            return "the parent does not exist"
        return None

    def depth_at(oid, at, exclude):
        rels = [r for r in relations if (r["created_utc"] or "") <= (at or "")
                and r["candidate_id"] != exclude]
        depth, seen, current = 0, set(), oid
        while True:
            parents = [r for r in rels if r["child_objective_id"] == current]
            if not parents or current in seen:
                return depth
            seen.add(current)
            current = parents[0]["parent_objective_id"]
            depth += 1

    def decided_before(x, c):
        return (x["decided_utc"] or "") < (c["decided_utc"] or "") or (
            x["decided_utc"] == c["decided_utc"] and
            (x["created_utc"], x["candidate_id"]) <
            (c["created_utc"], c["candidate_id"]))

    def has_relation(parent, child, kind):
        return any(r["parent_objective_id"] == parent and
                   r["child_objective_id"] == child and r["kind"] == kind
                   for r in relations)

    def recurrence_of(c, prior):
        """D-TF-95: (the prior objective's completion, (admitted, finding))
        when ``c`` recurs after ``prior`` completed: the objective was
        COMPLETE when ``c`` was decided and one of its findings was admitted
        after that completion (the earliest such finding); else None."""
        o = objectives.get(prior) or {}
        done = o.get("completed_utc")
        if o.get("status") != "COMPLETE" or not done or \
                (c["decided_utc"] or "") < done:
            return None
        later = sorted(((findings_by_id[f].get("admitted_utc") or ""), f)
                       for f in c["finding_ids"] if f in findings_by_id and
                       (findings_by_id[f].get("admitted_utc") or "") > done)
        return (done, later[0]) if later else None

    def next_objective(c, earlier):
        """The objective a recurrence mints: the problem's base objective
        id with -r<n>, n one more than the objectives it has had."""
        return "obj-cand-%s-r%d" % (
            c["dedup_key"][len("ock_"):][:16],
            1 + len(set(x["objective_id"] for x in earlier)))

    for c in candidates:
        if c["status"] == "PROPOSED":
            entry = _rz_item("OBJECTIVE_PROMOTION", c["candidate_id"],
                             c["created_utc"], [])
            entry["checks"]["OBJECTIVE_PROMOTION"] = "OPEN"
            items.append(entry)
            continue
        bad = []
        problem = provenance_problem(c)
        if problem is None and depth_at(c["parent_objective_id"],
                                        c["decided_utc"],
                                        c["candidate_id"]) >= RZ_MAX_DEPTH:
            problem = "past the follow-on depth bound"
        expect, target = None, None
        if problem is not None:
            expect = "REFUSED"
        else:
            earlier = sorted([x for x in candidates
                              if x["dedup_key"] == c["dedup_key"] and
                              x["status"] in ("MINTED", "LINKED") and
                              x["candidate_id"] != c["candidate_id"] and
                              decided_before(x, c)],
                             key=lambda x: (x["decided_utc"] or "",
                                            x["candidate_id"]))
            if earlier:
                # The objective the newest such decision named (D-TF-95:
                # with recurrences a problem has had more than one).
                target = earlier[-1]["objective_id"]
                recurred = recurrence_of(c, target)
                if target == c["parent_objective_id"]:
                    expect = "REFUSED"
                elif recurred is not None:
                    # A recurrence after the objective completed: the rule
                    # mints the problem's next objective (D-TF-95); the
                    # rule before it linked it, which OBJECTIVE_RECURRENCE
                    # reads as the defect.
                    expect = ("MINTED", "LINKED")
                    if c["status"] == "MINTED":
                        target = next_objective(c, earlier)
                else:
                    expect = "LINKED"
            else:
                target = "obj-cand-" + c["dedup_key"][len("ock_"):][:16]
                minted = (objectives.get(target) or {}).get("authored_by") \
                    == "candidate:%s" % c["candidate_id"]
                expect = "MINTED" if minted or target not in objectives \
                    else ("LINKED", "REFUSED")
        if isinstance(expect, tuple):
            if c["status"] not in expect:
                bad.append("it is %s; the admission gives %s" % (
                    c["status"], " or ".join(expect)))
        elif c["status"] != expect:
            bad.append("it is %s; the admission gives %s%s" % (
                c["status"], expect, " (%s)" % problem if problem else ""))
        if c["status"] in ("MINTED", "LINKED"):
            if target is not None and c["objective_id"] != target:
                bad.append("it names objective %s; the admission gives %s"
                           % (c["objective_id"], target))
            if not has_relation(c["parent_objective_id"], c["objective_id"],
                                c["relation"]):
                bad.append("no %s relation from %s to %s" % (
                    c["relation"], c["parent_objective_id"],
                    c["objective_id"]))
        if c["status"] == "MINTED":
            o, cons, _sha = frozen_of(c["objective_id"])
            if not o:
                bad.append("the objective it minted is not in the store")
            else:
                if o.get("authored_by") != "candidate:%s" % c["candidate_id"]:
                    bad.append("the objective it minted is authored by %s"
                               % o.get("authored_by"))
                if o.get("realization") != c["proposed_realization"]:
                    bad.append("the objective it minted declares %s"
                               % o.get("realization"))
                if cons != list(c["design_constraints"] or []):
                    bad.append("the objective it minted carries other"
                               " constraints")
                if o.get("text_sha256") != digest(
                        (c["proposed_text"] or "").encode("utf-8")):
                    bad.append("the objective it minted has other text")
        if c["status"] == "REFUSED":
            if c["objective_id"]:
                bad.append("refused, and it names objective %s"
                           % c["objective_id"])
            if any(r["candidate_id"] == c["candidate_id"]
                   for r in relations):
                bad.append("refused, and a relation names it")
        items.append(_rz_item("OBJECTIVE_PROMOTION", c["candidate_id"],
                              c["decided_utc"] or c["created_utc"], bad))

    # -- OBJECTIVE_DEDUPLICATION ------------------------------------------
    promoted = [c for c in candidates if c["status"] in ("MINTED", "LINKED")]
    recurrences = doc.get("recurrences") or []
    for c in promoted:
        bad = []
        same = [x for x in promoted if x["dedup_key"] == c["dedup_key"]]
        targets = sorted(set(x["objective_id"] for x in same))
        # D-TF-95: each recorded recurrence is one objective more.
        allowed = 1 + len(set(r.get("objective_id") for r in recurrences
                              if r.get("dedup_key") == c["dedup_key"]))
        if len(targets) > allowed:
            bad.append("problem %s became %d objectives: %s" % (
                c["dedup_key"], len(targets), ", ".join(targets)))
        minted = [x["candidate_id"] for x in same if x["status"] == "MINTED"]
        if len(minted) > allowed:
            bad.append("problem %s was minted %d times" % (
                c["dedup_key"], len(minted)))
        keys = sorted(set(x["dedup_key"] for x in promoted
                          if x["objective_id"] == c["objective_id"]))
        if len(keys) > 1:
            bad.append("objective %s stands for %d problems"
                       % (c["objective_id"], len(keys)))
        items.append(_rz_item("OBJECTIVE_DEDUPLICATION", c["candidate_id"],
                              c["decided_utc"] or c["created_utc"], bad))

    # -- OBJECTIVE_RECURRENCE (D-TF-95) -----------------------------------
    # Per candidate equal to an earlier promoted problem whose objective
    # was COMPLETE when it was decided: a finding admitted after that
    # completion is a recurrence, minted as the problem's next objective
    # with its record; findings that all predate it link to the completed
    # objective, whose result is reused, with no record. And no record
    # where the rule sees no recurrence.
    by_candidate, judged = {}, set()
    for r in recurrences:
        by_candidate.setdefault(r.get("candidate_id"), []).append(r)
    for c in promoted:
        earlier = sorted([x for x in candidates
                          if x["dedup_key"] == c["dedup_key"] and
                          x["status"] in ("MINTED", "LINKED") and
                          x["candidate_id"] != c["candidate_id"] and
                          decided_before(x, c)],
                         key=lambda x: (x["decided_utc"] or "",
                                        x["candidate_id"]))
        if not earlier:
            continue
        prior = earlier[-1]["objective_id"]
        o = objectives.get(prior) or {}
        if prior == c["parent_objective_id"] or \
                o.get("status") != "COMPLETE" or not o.get(
                    "completed_utc") or \
                (c["decided_utc"] or "") < o["completed_utc"]:
            continue
        judged.add(c["candidate_id"])
        mine = by_candidate.get(c["candidate_id"]) or []
        recurred = recurrence_of(c, prior)
        bad = []
        if recurred is None:
            if c["status"] != "LINKED" or c["objective_id"] != prior:
                bad.append("its findings predate %s's completion; it is %s"
                           " to %s, not linked to the completed objective"
                           % (prior, c["status"], c["objective_id"]))
            if mine:
                bad.append("a recurrence recorded for findings that predate"
                           " the completion")
        else:
            done, (at, fid) = recurred
            fresh = next_objective(c, earlier)
            if c["status"] != "MINTED" or c["objective_id"] != fresh:
                bad.append("finding %s (%s) recurs after %s completed (%s);"
                           " it is %s to %s, the rule mints %s"
                           % (fid, at, prior, done, c["status"],
                              c["objective_id"], fresh))
            if len(mine) != 1:
                bad.append("%d recurrence record(s)" % len(mine))
            for r in mine:
                if (r.get("prior_objective_id"), r.get("prior_completed_utc"),
                        r.get("finding_id"), r.get("finding_admitted_utc"),
                        r.get("objective_id"), r.get("dedup_key")) != (
                            prior, done, fid, at, c["objective_id"],
                            c["dedup_key"]):
                    bad.append("its recurrence record states another"
                               " recurrence")
        items.append(_rz_item("OBJECTIVE_RECURRENCE", c["candidate_id"],
                              c["decided_utc"] or c["created_utc"], bad))
    for r in recurrences:
        if r.get("candidate_id") not in judged:
            items.append(_rz_item("OBJECTIVE_RECURRENCE",
                                  r.get("recurrence_id") or
                                  r.get("candidate_id"),
                                  r.get("created_utc"),
                                  ["a recurrence recorded where the rule"
                                   " sees none"]))

    # -- OBJECTIVE_RELATION -----------------------------------------------
    def fulfillment_at(oid, at, seen):
        """An objective's semantic fulfillment at ``at``: its last completed
        run's, held back while a child it REQUIRES is not fulfilled."""
        done = [o for o in outcomes_of.get(oid) or []
                if (o["completed_utc"] or "") <= (at or "")]
        if not done:
            return None
        own = sorted(done, key=lambda o: o["completed_utc"] or "")[-1][
            "fulfillment"]
        # A completion AWAITING what it requires did its own work in full;
        # what it awaited is derived again below, at ``at``.
        if own == RZ_AWAITING:
            own = RZ_FULFILLED
        if own != RZ_FULFILLED:
            return own
        for r in relations:
            if r["parent_objective_id"] != oid or r["kind"] != "REQUIRED_BY" \
                    or (r["created_utc"] or "") > (at or ""):
                continue
            child = r["child_objective_id"]
            if child in seen or fulfillment_at(child, at, seen | {oid}) != \
                    RZ_FULFILLED:
                return RZ_AWAITING
        return own

    for r in relations:
        parent, child, kind = (r["parent_objective_id"],
                               r["child_objective_id"], r["kind"])
        bad = []
        if kind not in RZ_RELATIONS:
            bad.append("its kind is %s" % kind)
        if r["relation_id"] != rz_relation_id(parent, child, kind):
            bad.append("its id is not its parent, child and kind's")
        if parent not in objectives or child not in objectives:
            bad.append("an objective it relates is not in the store")
        if parent == child:
            bad.append("it relates an objective to itself")
        c = candidate_by_id.get(r["candidate_id"])
        if c is None or c["parent_objective_id"] != parent or \
                c["objective_id"] != child or c["relation"] != kind or \
                c["status"] not in ("MINTED", "LINKED"):
            bad.append("candidate %s did not promote it" % r["candidate_id"])
        required_pair = any(x["parent_objective_id"] == parent and
                            x["child_objective_id"] == child and
                            x["kind"] == "REQUIRED_BY" for x in relations)
        for o in outcomes_of.get(parent) or []:
            if (o["completed_utc"] or "") < (r["created_utc"] or ""):
                continue
            basis = dict((x.get("objective_id"), x.get("fulfillment"))
                         for x in o["required_objectives"] or []
                         if isinstance(x, dict))
            if kind == "REQUIRED_BY":
                if child not in basis:
                    bad.append("run %s completed the parent and left %s out"
                               " of its basis" % (o["orchestration_id"],
                                                  child))
                    continue
                then = fulfillment_at(child, o["completed_utc"], {parent})
                if (basis[child] == RZ_FULFILLED) != (then == RZ_FULFILLED):
                    bad.append("run %s's basis records %s %s; it was %s"
                               % (o["orchestration_id"], child, basis[child],
                                  then))
                if basis[child] != RZ_FULFILLED and \
                        o["fulfillment"] == RZ_FULFILLED:
                    bad.append("run %s fulfilled the parent while %s, which"
                               " it requires, was %s" % (
                                   o["orchestration_id"], child,
                                   basis[child]))
            else:
                if child in basis and not required_pair:
                    bad.append("run %s put %s, which it only discovered, in"
                               " the parent's basis" % (
                                   o["orchestration_id"], child))
                if o["fulfillment"] == RZ_AWAITING and not any(
                        x["parent_objective_id"] == parent and
                        x["kind"] == "REQUIRED_BY" for x in relations):
                    bad.append("run %s held the parent back with no objective"
                               " it requires" % o["orchestration_id"])
        items.append(_rz_item("OBJECTIVE_RELATION", r["relation_id"],
                              r["created_utc"], bad))
    return items


def realization_items(checks, kind):
    """The realization readings' production items: one per subject, dated by
    its decision, run, cycle, finding, candidate or relation."""
    return [(c["when"], c["subject"], c["checks"][kind], c["problems"])
            for c in checks.get("realization") or [] if kind in c["checks"]
            and c["checks"][kind] != "NOT_APPLICABLE"]


def extended_route(spec, routes):
    """Work order 7, on this verifier's own reading: a route naming another
    it ``extends`` is that route's table with the route's own keys over it
    and its developer_instructions_extra appended after one blank line; a
    route whose base is undeclared or itself extends another is None (the
    routing policy refuses both)."""
    if not isinstance(spec, dict) or "extends" not in spec:
        return spec
    base = routes.get(spec.get("extends")) \
        if isinstance(spec.get("extends"), str) else None
    if not isinstance(base, dict) or "extends" in base:
        return None
    merged = dict(base)
    merged.update({k: v for k, v in spec.items()
                   if k not in ("extends", "developer_instructions_extra")})
    extra = spec.get("developer_instructions_extra")
    if isinstance(extra, str) and extra.strip():
        merged["developer_instructions"] = "%s\n\n%s\n" % (
            (merged.get("developer_instructions") or "").rstrip("\n"),
            extra.strip("\n"))
    return merged


def configured_instructions(config):
    """D-TF-77, from a configuration on this verifier's own reading: each
    route that carries developer instructions, {route: {provider, sha256,
    characters}}, the text as the routing policy keeps it (line ends made
    LF, stripped); a route that extends another carries the composed text
    (work order 7)."""
    routing = config.get("routing") if isinstance(config, dict) else None
    routes = routing.get("routes") if isinstance(routing, dict) else None
    out = {}
    for name in sorted(routes) if isinstance(routes, dict) else []:
        spec = extended_route(routes[name], routes)
        value = spec.get("developer_instructions") \
            if isinstance(spec, dict) else None
        if not isinstance(value, str) or not value.strip():
            continue
        text = "\n".join(value.replace("\r\n", "\n").split("\r")).strip()
        agent = spec.get("agent") or spec.get("provider")
        out[name] = {"provider": agent.strip() if isinstance(agent, str)
                     else agent,
                     "sha256": digest(text.encode("utf-8")),
                     "characters": len(text)}
    return out


def requirement_files(folder):
    """D-TF-80: the requirement set in ``folder`` on this verifier's own
    reading: [name, sha256] of each .json file, and the set's digest."""
    files = []
    if folder and os.path.isdir(folder):
        files = [[n, hash_path(os.path.join(folder, n))]
                 for n in sorted(os.listdir(folder)) if n.endswith(".json")]
    return {"files": files,
            "set_sha256": digest(canon(files).encode("utf-8"))}


def newest_launch(truth):
    """The newest launch identity the data holds (the configuration and
    code a scan's generation names), or None before the mechanism."""
    launches = (truth.get("launches.json") or {}).get("launches") or []
    return max(launches, key=lambda l: (l["started_utc"], l["launch_id"])) \
        if launches else None


def launch_checks(truth):
    """D-TF-80: LAUNCH_IDENTITY for every recorded launch, over the facts.
    PASS when the code names a commit and tree, the data root is named,
    the configuration's bytes are in the store and hash to its identity,
    its routing section hashes to the routing identity, the route
    instructions it records are the ones its configuration gives, and the
    requirement set's digest is its list's; FAIL naming what does not."""
    out = []
    for l in (truth.get("launches.json") or {}).get("launches") or []:
        problems = []
        code = l.get("code") or {}
        if not code.get("revision") or not code.get("tree"):
            problems.append("the code names no commit or tree")
        if not (l.get("data") or {}).get("root"):
            problems.append("no data root")
        if not l["configuration_present"]:
            problems.append("the configuration is not in the store")
        elif not l["configuration_holds"]:
            problems.append("the configuration does not hash to its identity")
        elif not l["routing_holds"]:
            problems.append("the routing section does not hash to its"
                            " identity")
        elif canon(l["routes_from_configuration"]) != canon(
                (l["configuration"] or {}).get("routes") or {}):
            problems.append("the route instructions recorded are not the"
                            " configuration's")
        if not l["requirements_hold"]:
            problems.append("the requirement set's digest is not its list's")
        out.append({"launch_id": l["launch_id"],
                    "started_utc": l["started_utc"],
                    "checks": {"LAUNCH_IDENTITY":
                               "PASS" if not problems else "FAIL"},
                    "problems": problems})
    return out


def launch_identity_items(checks):
    """D-TF-80's production reading: one item per launch, dated by its
    start."""
    return [(c["started_utc"], c["launch_id"],
             c["checks"]["LAUNCH_IDENTITY"], c["problems"])
            for c in checks.get("launches") or []]


def configured_routes(truth, session):
    """D-TF-77: the route instructions configured for the launch a
    session ran in, {route: {"sha256", "characters"}}, from the newest
    launch identity recorded at or before the session was created; None
    when no launch identity is recorded (before its mechanism)."""
    launches = (truth.get("launches.json") or {}).get("launches") or []
    covering = [l for l in launches
                if (l.get("started_utc") or "") <= (
                    session.get("created_utc") or "")]
    if not covering:
        return None
    newest = max(covering, key=lambda l: (l["started_utc"], l["launch_id"]))
    return (newest.get("configuration") or {}).get("routes") or {}


def route_identity(session, ri, configured):
    """D-TF-77: (verdict, notes). NOT_APPLICABLE when the route stages no
    instructions; OPEN when the configured identity or the transcript cannot
    be read, or the session made no governed command; FAIL when the
    configured and assigned texts differ, the transcript does not hold the
    assigned text filled, or no governed command was admitted; else PASS."""
    if ri["result"] == "NOT_STAGED":
        return "NOT_APPLICABLE", None
    decisions = [d for d in session["gate"]["admitted"] if d[0]]
    refusals, first_allow = 0, None
    for d in decisions:
        if d[1] == "ALLOW":
            first_allow = d[0]
            break
        refusals += 1
    assigned = (ri["staged"] or [None])[0]
    conf = (configured or {}).get(ri["route"]) or {}
    notes = {
        "configured": conf.get("sha256"), "assigned": assigned,
        "delivered": [d[3] for d in ri["delivered"]],
        "delivered_result": ri["result"],
        "effective": {
            "first_governed": decisions[0][0] if decisions else None,
            "first_decision": decisions[0][1] if decisions else None,
            "refusals_before_admitted": refusals,
            "first_admitted": first_allow,
            "protocol_followed": bool(first_allow) and refusals == 0}}
    if configured is None or ri["result"] in ("UNREADABLE", "UNPARSED"):
        return "OPEN", notes
    if conf.get("sha256") != assigned or ri["result"] != "DELIVERED":
        return "FAIL", notes
    if not decisions:
        return "OPEN", notes
    return ("PASS" if first_allow else "FAIL"), notes


PART_STATES = {"accepted": "ACTIVE", "missing": "ACTIVE",
               "retired": "RETIRED", "replaced": "SUPERSEDED"}


def part_checks(truth):
    """PROP-36 (D-TF-78): PART_CHAIN for every declared part, over the
    facts: the planning decision that declared it, its unit's bindings and
    the assignments that name it, each attempt's mark, the accepted result,
    and what each consumer was shown. PASS when every link the part has
    reached holds; OPEN while its unit has not yet produced an accepted
    result; FAIL with the broken links named."""
    doc = truth.get("parts.json") or {}
    parts = doc.get("parts") or []
    by_id = {p["part_id"]: p for p in parts}
    out = []
    for p in parts:
        problems = []
        events = p["events"]
        if not p["definition_holds"]:
            problems.append("its definition does not hash to its digest")
        decl = p["declaration"]
        if not decl or p["part_id"] not in decl[1]:
            problems.append("no applied decision lists it")
        if not events or events[0][0] != "DECLARED" or \
                events[0][1] != p["declared_by"]:
            problems.append("its first event is not its declaration")
        if decl and decl[2] == "CREATE" and not p["reasoning_recorded"]:
            problems.append("the reasoning it names is not recorded")
        bindings = {b[1]: b[2] for b in p["bindings"]}
        assignments = {a[0]: a for a in p["assignments"]}
        bound = [e for e in events if e[0] == "BOUND"]
        for e in bound:
            if bindings.get(e[2]) != e[3]:
                problems.append("BOUND names binding %s, not its unit's"
                                % e[2])
        for e in events:
            if e[0] == "ASSIGNED" and (e[4] not in assignments or
                                       not assignments[e[4]][3]):
                problems.append("ASSIGNED names assignment %s, which does"
                                " not name it" % e[4])
        bound_seqs = {e[3] for e in bound}
        for a in p["assignments"]:
            if a[1] in bound_seqs and not a[3]:
                problems.append("assignment %s of a bound sequence does not"
                                " name it" % a[0])
        marks = {}
        for r in p["results"]:
            marks[r[1]] = r[3]
        states = dict((s[0], s[1]) for s in p["sequences"])
        accepted = [s for s in bound_seqs if states.get(s) == "COMPLETED"]
        for a_id, seq, state in p["shown"]:
            expected = PART_STATES.get(state)
            if state == "accepted" and marks.get(seq) != "DONE":
                problems.append("%s showed it accepted; its result does not"
                                " mark it done" % a_id)
            elif state == "missing" and marks.get(seq) == "DONE":
                problems.append("%s showed it missing; its result marks it"
                                " done" % a_id)
            elif expected != "ACTIVE" and p["status"] != expected:
                problems.append("%s showed it %s; it is %s" % (
                    a_id, state, p["status"]))
        kinds = [e[0] for e in events]
        if p["status"] == "RETIRED" and "RETIRED" not in kinds:
            problems.append("retired with no RETIRED event")
        if p["superseded_by"]:
            successor = by_id.get(p["superseded_by"]) or {}
            if successor.get("supersedes") != p["part_id"] or \
                    "SUPERSEDED" not in kinds:
                problems.append("its successor does not name it")
        if p["supersedes"]:
            predecessor = by_id.get(p["supersedes"]) or {}
            if predecessor.get("superseded_by") != p["part_id"] or \
                    "TAKES_OVER" not in kinds:
                problems.append("its predecessor does not name it")
        if problems:
            verdict = "FAIL"
        elif p["status"] == "ACTIVE" and not accepted:
            verdict = "OPEN"
        else:
            verdict = "PASS"
        out.append({"part_id": p["part_id"], "node_key": p["node_key"],
                    "status": p["status"],
                    "checks": {"PART_CHAIN": verdict},
                    "problems": problems[:12]})
    return out


def part_chain_items(truth, checks):
    """D-TF-78's production reading: one item per declared part, dated by
    its unit's first binding (a part not yet bound counts as after any
    era), with its PART_CHAIN verdict."""
    verdicts = {c["part_id"]: c for c in checks.get("parts") or []}
    items = []
    for p in (truth.get("parts.json") or {}).get("parts") or []:
        when = min([b[3] for b in p["bindings"] if b[3]] or ["9999"])
        c = verdicts.get(p["part_id"]) or {}
        items.append((when, p["part_id"],
                      (c.get("checks") or {}).get("PART_CHAIN", "OPEN"),
                      {"node_key": p["node_key"], "status": p["status"],
                       "problems": c.get("problems") or []}))
    return items


def gate_id_owners(truth):
    """{correlation id: the attempts whose sessions' gates it admitted}."""
    owners = {}
    for s in truth["sessions.json"]["sessions"]:
        for cid in (s["gate"].get("ids") or {}).get("admitted") or []:
            owners.setdefault(cid, set()).add(s["attempt_id"])
    return owners


def own_gate_ids(s, owners):
    """OWN_GATE_IDS (D-TF-99) for one session: FAIL when an id its gates
    admitted was also another session's, when the gate refused it an id that
    some other session had used, or when its route's gate ids were filled
    with something other than its own worktree's name. A session with no
    gate decision has none to judge."""
    ids = s["gate"].get("ids") or {}
    if not s["gate"]["admitted"]:
        return "NOT_APPLICABLE", None
    admitted = set(ids.get("admitted") or [])
    shared = sorted(i for i in admitted
                    if owners.get(i, set()) - {s["attempt_id"]})
    taken = sorted(i for i in ids.get("reused") or [] if i not in admitted)
    fills = (s.get("route_instructions") or {}).get("fills") or {}
    given = fills.get("{gate_ids}")
    name = (fills.get("{workspace}") or "").replace("/", "\\").rstrip(
        "\\").rsplit("\\", 1)[-1]
    misfilled = given is not None and given != name
    if not shared and not taken and not misfilled:
        return "PASS", None
    return "FAIL", {"shared_with_another_session": shared[:12],
                    "another_sessions_ids_refused": taken[:12],
                    "gate_ids_filled": given if misfilled else None}


def run_checks(truth, store):
    """The catalog over every session, unit, decision, reasoning record and
    the ledger as a whole. Each verdict is PASS, FAIL, OPEN or
    NOT_APPLICABLE, with the evidence it rests on."""
    seqs = {s["sequence_id"]: s for s in truth["sequences.json"]["sequences"]}
    stagings = {s["attempt_id"]: s for s in
                truth["staging.json"]["stagings"]}
    accepted = accepted_attempts(truth)
    sess_out = []
    id_owners = gate_id_owners(truth)
    for s in truth["sessions.json"]["sessions"]:
        seq = seqs.get(s["sequence_id"]) or {}
        record = seq.get("record") or {}
        checks, notes = {}, {}
        t = s["transcript"]
        # SESSION_IDENTITY
        if not s["witnesses"]["obj-13"]:
            checks["SESSION_IDENTITY"] = "NOT_APPLICABLE"
        elif not t["readable"]:
            checks["SESSION_IDENTITY"] = "OPEN"
            notes["SESSION_IDENTITY"] = t["reason"]
        else:
            native = (s["call"] or {}).get("native_session_id")
            checks["SESSION_IDENTITY"] = "PASS" if t["session_id"] == \
                native == s["witnesses"]["transcript_session"] else "FAIL"
        # GATE_COVERAGE
        if "COMMAND_GOVERNANCE" not in record.get("evidence_requirements",
                                                  []):
            checks["GATE_COVERAGE"] = "NOT_APPLICABLE"
        elif not t["readable"]:
            checks["GATE_COVERAGE"] = "OPEN"
        else:
            ids = [g[2] for g in t["governed_calls"]]
            admitted = {d[0]: d[1] for d in s["gate"]["admitted"]}
            folder = s["gate"]["folder"]
            ungated = [i for i in ids if i not in admitted]
            unmatched = sorted(i for i in admitted if i not in ids)
            not_admitted = sorted(d[0] for d in folder or []
                                  if d[0] not in admitted)
            shown = dict((r[0], r[1]) for r in s["gate"]["refusals_shown"])
            deny_hidden = [i for i in ids if admitted.get(i) == "DENY" and
                           not shown.get(i)]
            if not ids and not admitted:
                checks["GATE_COVERAGE"] = "NOT_APPLICABLE"
            else:
                checks["GATE_COVERAGE"] = "FAIL" if ungated or \
                    not_admitted else "PASS"
            # A denied command never runs, so it leaves no command in the
            # transcript; an allowed one naming none is listed for reading.
            notes["GATE_COVERAGE"] = {
                "governed_commands": len(ids), "admitted": len(admitted),
                "ungated": ungated[:12], "ungated_count": len(ungated),
                "denied_naming_no_command": sum(
                    1 for i in unmatched if admitted[i] == "DENY"),
                "allowed_naming_no_command": sum(
                    1 for i in unmatched if admitted[i] != "DENY"),
                "gate_files_not_admitted": not_admitted[:12],
                "gate_files_not_admitted_count": len(not_admitted),
                "gate_folder": folder is not None,
                "denials_not_shown": len(deny_hidden)}
        # INPUTS_AS_ACCEPTED, INPUTS_READ, STAGED_PARTS
        st = stagings.get(s["attempt_id"])
        if not st or not st["files"]:
            for c in ("INPUTS_AS_ACCEPTED", "INPUTS_READ", "STAGED_PARTS"):
                checks[c] = "NOT_APPLICABLE"
        else:
            note = store.get(st["inputs_note"]) if st["inputs_note"] else None
            ok, read, parts, files = [], [], [], []
            for f in st["files"]:
                acc = accepted.get(f["sequence_id"])
                good = bool(acc) and acc[1] == f["content_sha256"] and (
                    f["attempt_id"] is None or acc[0] == f["attempt_id"]) \
                    and f["note_line"] is not None
                ok.append(good)
                ratio = f["lines_seen_in_any_output"] / float(
                    f["lines_total"]) if f["lines_total"] else 1.0
                read.append(ratio >= 0.95)
                text = None
                if note is not None and f["note_parts_line"]:
                    at = f["note_parts_line"]["byte_offset"]
                    text = note[at:note.find(b"\n", at) if note.find(
                        b"\n", at) >= 0 else len(note)].decode(
                        "utf-8", "replace")
                parts.append(parts_hold(f, text))
                files.append({"name": f["name"], "kind": f["kind"],
                              "as_accepted": good,
                              "lines": [f["lines_seen_in_any_output"],
                                        f["lines_total"]],
                              "read": ratio >= 0.95,
                              "parts_hold": parts[-1],
                              "parts_read": len(f["parts_read"])})
            checks["INPUTS_AS_ACCEPTED"] = status_of(ok)
            checks["INPUTS_READ"] = status_of(read) if t["readable"] \
                else "OPEN"
            # The catalog judges the parts an assignment recorded; the full
            # rule (a long file must have them) is D-TF-72's, from B24's era.
            recorded = [h for f, h in zip(st["files"], parts)
                        if f["parts_recorded"] is not None]
            checks["STAGED_PARTS"] = status_of(recorded) if recorded \
                else "NOT_APPLICABLE"
            notes["parts_full"] = status_of(parts)
            notes["inputs"] = files
        # TERMINAL_CLAIM and TERMINAL_EXACT_PATH
        checks["TERMINAL_CLAIM"], replaced = terminal_claim(s["terminal"])
        if replaced:
            notes["terminal_replaced"] = replaced
        verdict, note = terminal_exact_path(s["terminal"], t["readable"],
                                            t["cwd"])
        checks["TERMINAL_EXACT_PATH"] = verdict
        notes.update(note)
        # REVIEW_JUDGMENT: what the review stated, by Autobot's own rules
        # (the judgment line, else the first line), against what its
        # assignment recorded; the examined word likewise.
        if record.get("review_of"):
            ex_ = s["execution"]
            stated = s["result"]["judgment"] or \
                s["result"]["judgment_first_line"]
            if s["artifact"] is None:
                checks["REVIEW_JUDGMENT"] = "NOT_APPLICABLE"
            elif ex_["recorded_review"] is None and \
                    ex_["recorded_verdict"] is None:
                checks["REVIEW_JUDGMENT"] = "OPEN"
            else:
                checks["REVIEW_JUDGMENT"] = "PASS" if stated == \
                    ex_["recorded_review"] and s["result"]["examined"] == \
                    ex_["recorded_verdict"] else "FAIL"
            notes["review"] = {"stated": stated,
                               "recorded": ex_["recorded_review"],
                               "rule": ex_["recorded_rule"],
                               "examined": s["result"]["examined"],
                               "recorded_verdict": ex_["recorded_verdict"]}
        else:
            checks["REVIEW_JUDGMENT"] = "NOT_APPLICABLE"
        # ARTIFACT_IN_STORE
        checks["ARTIFACT_IN_STORE"] = "NOT_APPLICABLE" \
            if s["artifact"] is None else (
                "PASS" if s["artifact"]["present"] else "FAIL")
        # ROUTE_INSTRUCTIONS (B27): the developer instructions the route
        # recorded with this session's assignment stages, against the
        # developer messages the session's own transcript holds. A session
        # whose route stages none is not judged; one whose transcript cannot
        # be read, or whose staged argument is no string, stays open.
        ri = s["route_instructions"]
        checks["ROUTE_INSTRUCTIONS"] = ROUTE_VERDICTS.get(
            ri["result"], "NOT_APPLICABLE")
        if ri["result"] != "NOT_STAGED":
            notes["route"] = {
                "route": ri["route"], "staged": ri["staged"],
                "result": ri["result"],
                "developer_messages": ri["developer_messages"],
                "delivered_at_lines": [d[0] for d in ri["delivered"]],
                "fills": ri["fills"],
                "transcript_cwd": t["cwd"]}
            if ri["result"] == "UNREADABLE":
                notes["route"]["reason"] = t["reason"]
        # ROUTE_IDENTITY (D-TF-77): the instructions CONFIGURED for the
        # launch the session ran in, ASSIGNED with its assignment and
        # DELIVERED in its own transcript are one text; and EFFECTIVE: its
        # first governed command was admitted, its refusals before it
        # counted.
        checks["ROUTE_IDENTITY"], identity = route_identity(
            s, ri, configured_routes(truth, s))
        if identity is not None:
            notes["route_identity"] = identity
        # OWN_GATE_IDS (D-TF-99): no id of this session's gates is another
        # session's.
        checks["OWN_GATE_IDS"], own = own_gate_ids(s, id_owners)
        if own is not None:
            notes["own"] = own
        sess_out.append({"attempt_id": s["attempt_id"],
                         "sequence_id": s["sequence_id"],
                         "unit": seq.get("unit"),
                         "objective_ids": seq.get("objective_ids"),
                         "state": s["state"], "checks": checks,
                         "notes": notes})

    # Per sequence: AUTHORITY_PATH.
    by_id = {s["attempt_id"]: s for s in truth["sessions.json"]["sessions"]}
    seq_out = []
    for seq in truth["sequences.json"]["sequences"]:
        if not seq["acceptance"]:
            verdict = "NOT_APPLICABLE"
        else:
            verified = [by_id[a] for a in seq["attempts"]
                        if by_id.get(a, {}).get("state") == "VERIFIED"]
            a = verified[-1] if verified else None
            verdict = "PASS" if a and a["verifications"] and all(
                v[1] in ("PASS", "ATTESTED") for v in a["verifications"]) \
                and (a["receipt"] or {}).get("completeness") == "COMPLETE" \
                and seq["acceptance"][2] in ACCEPTING_RULES else "FAIL"
        seq_out.append({"sequence_id": seq["sequence_id"],
                        "unit": seq["unit"],
                        "checks": {"AUTHORITY_PATH": verdict}})

    # Per orchestration unit and decision.
    unit_out, revisions = [], []
    reviews = {r["sequence_id"]: r for r in truth["reviews.json"]["reviews"]}
    by_record = {s["record_hash"]: s["sequence_id"]
                 for s in truth["sequences.json"]["sequences"]}
    sess_of_seq = {}
    for s in truth["sessions.json"]["sessions"]:
        sess_of_seq.setdefault(s["sequence_id"], []).append(s)
    for run in truth["orchestration.json"]["runs"]:
        nodes = {n["node_id"]: n for n in run["nodes"]}

        def history(node_id, before, run=run):
            return review_history_before(run, node_id, before, accepted,
                                         seqs, by_id)
        for n in run["nodes"]:
            if n["reviews"]:
                continue
            for b in n["bindings"]:
                for sess in sess_of_seq.get(b["sequence_id"], []):
                    hist = history(n["node_id"], sess["created_utc"])
                    expected = []
                    if any(h[6] == "REJECT" for h in hist):
                        newest = hist[-1]
                        examined = by_record.get(next(iter((
                            (seqs.get(newest[3]) or {}).get("record") or {}
                        ).get("review_of") or []), None))
                        acc = accepted.get(examined)
                        if acc and acc[1]:
                            expected.append(["%s.previous" % n["node_key"],
                                             "previous", examined, acc[0],
                                             acc[1], newest[6]])
                        expected += [["%s.%s" % (h[2], h[1]), "review", h[3],
                                      h[4], h[5], h[6]] for h in hist]
                    got = sess["execution"]["revision_inputs"]
                    if not expected and not got:
                        continue
                    revisions.append({
                        "node_key": n["node_key"],
                        "binding_ordinal": b["binding_ordinal"],
                        "sequence_id": b["sequence_id"],
                        "attempt_id": sess["attempt_id"],
                        "created_utc": sess["created_utc"],
                        "verdict": "PASS" if (got or []) == expected
                        else "FAIL",
                        "expected": expected, "recorded": got})
        for d in run["decisions"]:
            node = nodes.get(d["origin_id"]) or {}
            checks = {}
            if d["status"] == "APPLIED":
                seqs_of = [b["sequence_id"] for b in node.get("bindings", [])]
                later = [b for b in node.get("bindings", [])
                         if (b["bound_utc"] or "") >= d["created_utc"]]
                checks["UNIT_CHAIN"] = "PASS" if d["replaced_sequence"] in \
                    seqs_of and later else "FAIL"
            else:
                checks["UNIT_CHAIN"] = "NOT_APPLICABLE"
            hist = [h for h in history(d["origin_id"], d["created_utc"])]
            raised = []
            for h in hist:
                for f in (reviews.get(h[3]) or {}).get("findings", []):
                    if f["tokens"]:
                        raised.append(f)
            missing = [f["finding_id"] for f in raised
                       if not set(f["tokens"]) & set(d["description_tokens"])]
            checks["CORRECTIONS_CARRIED"] = "NOT_APPLICABLE" if not raised \
                or d["status"] != "APPLIED" else (
                    "PASS" if not missing else "FAIL")
            unit_out.append({"proposal_id": d["proposal_id"],
                             "node_key": node.get("node_key"),
                             "created_utc": d["created_utc"],
                             "status": d["status"], "checks": checks,
                             "findings_raised": len(raised),
                             "findings_not_carried": missing})

    # Reasoning.
    rs = truth["reasoning.json"]
    reasoning_out = {
        "cycle_reasoning": [{"cycle_id": c["cycle_id"],
                             "REASONING_APPLIED": "PASS"
                             if c["proposal_ids"] == c["proposal_ids_known"]
                             else "FAIL"} for c in rs["cycle_reasoning"]],
        "orchestration_reasoning": [{
            "orchestration_cycle_id": o["orchestration_cycle_id"],
            "REASONING_APPLIED": ("NOT_APPLICABLE" if not o["decisions"]
                                  else "OPEN") if o["applied"] is None else (
                "PASS" if o["applied_proposals"] ==
                o["applied_proposals_known"] else "FAIL")}
            for o in rs["orchestration_reasoning"]]}
    j = truth["journal.json"]
    globals_ = {"JOURNAL_CHAIN": "PASS" if j["chain_ok"] else "FAIL",
                "ORPHAN_SEQUENCE": "PASS" if not truth["objectives.json"][
                    "orphan_sequences"] else "FAIL"}
    return {"sessions": sess_out, "sequences": seq_out, "decisions": unit_out,
            "revisions": revisions, "reasoning": reasoning_out,
            "parts": part_checks(truth), "launches": launch_checks(truth),
            "environment": environment_checks(truth),
            "publication": publication_checks(truth),
            "effects": effect_checks(truth),
            "seats": seat_checks(truth),
            "authority": authority_checks(truth),
            "research": research_checks(truth),
            "answers": answer_checks(truth),
            "engineering": engineering_checks(truth),
            "self_update": self_update_checks(truth),
            "changes": change_checks(truth),
            "mail": mail_checks(truth),
            "realization": realization_checks(truth), "global": globals_}


# ------------------------------------------------------ requirement rows

def test_outcomes(log, ids):
    text = log.decode("utf-8", "replace")
    out = {}
    for t in ids:
        short = t.split("/")[-1]
        if re.search(r"(?m)^PASSED .*%s\b" % re.escape(short), text) or \
                re.search(r"(?m)%s PASSED" % re.escape(short), text):
            out[t] = "PASSED"
        elif re.search(r"(?m)^(FAILED|ERROR) .*%s\b" % re.escape(short),
                       text) or re.search(r"(?m)%s (FAILED|ERROR)" %
                                          re.escape(short), text):
            out[t] = "FAILED"
        elif re.search(r"(?m)^ERROR (?:\S*/)?%s(?: - |\s*$)" % re.escape(
                short.split("::")[0]), text):
            out[t] = "FAILED"     # its module could not be collected
        else:
            out[t] = "NOT_RUN"
    return out


def test_call(root, rel, ids, python):
    """(argv, cwd) of the pytest call for one test file of a requirement in
    an exported tree. tests/autobot runs where its regression runs, in
    tests/autobot, its ids without that prefix; any other file (the scan
    tools' own tests) runs from the tree's root, its ids as written."""
    autobot = rel.startswith("tests/autobot/")
    return ([python, "-m", "pytest"] + [
        t.replace("tests/autobot/", "", 1) if autobot else t
        for t in ids if t.split("::")[0] == rel] + [
        "-v", "-rA", "-p", "no:cacheprovider", "--tb=line",
        "--continue-on-collection-errors"],
        os.path.join(root, "tests", "autobot") if autobot else root)


# One pytest call runs one test file of a requirement. The longest such
# call of the B23-B26 rows takes 21 s. A call that outlives this bound is
# stopped: a requirement whose defect is a loop that never ends (D-TF-79)
# has tests that never end on its parent.
TEST_CALL_SECONDS = 180


def bounded_call(cmd, cwd, env, seconds):
    """(output, stopped) of one call: its output, and whether it was
    stopped at the bound, with whatever it had written by then. On Windows
    the processes it started are stopped with it."""
    process = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT)
    try:
        return process.communicate(timeout=seconds)[0] or b"", False
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)],
                           stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)
        process.kill()
        return process.communicate()[0] or b"", True


def stopped_lines(log, rel, ids, seconds):
    """The lines that give each test of ``rel`` with no outcome in ``log``
    a FAILED one: its call was stopped at the bound. A test that never ends
    does not pass."""
    pending = [t for t in ids if t.split("::")[0] == rel
               and test_outcomes(log, [t])[t] == "NOT_RUN"]
    return "".join("\n%s FAILED (no outcome in %d s: the call was stopped)"
                   % (t.split("/")[-1], seconds) for t in pending) + (
        "\n" if pending else "")


def run_commit_tests(repo, commit, parent, ids, tree_parent, python, cache):
    """A commit's tests on its tree and its parent's (the commit's test
    files copied in), each file in its own pytest call; cached by commit,
    parent and test ids."""
    key = digest(canon([commit, parent, sorted(ids)]).encode("utf-8"))[7:23]
    path = os.path.join(cache, "%s-%s.json" % (commit[:7], key))
    if os.path.isfile(path):
        return read_json(path)
    os.makedirs(cache, exist_ok=True)
    roots, out = {}, {"commit": commit, "parent": parent, "ids": ids}
    try:
        for side, ref in (("commit", commit), ("parent", parent)):
            roots[side] = tempfile.mkdtemp(prefix="scan-tree-%s-%s-" % (
                side, ref[:7]), dir=tree_parent)
            data = git_out(repo, "archive", "--format=tar", ref, binary=True)
            with tarfile.open(fileobj=io.BytesIO(data)) as tar:
                tar.extractall(roots[side])
        files = []
        for t in ids:
            if t.split("::")[0] not in files:
                files.append(t.split("::")[0])
        for rel in files:
            shutil.copyfile(os.path.join(roots["commit"], rel),
                            os.path.join(roots["parent"], rel))
        for side in ("commit", "parent"):
            log, stopped = b"", []
            for rel in files:
                cmd, cwd = test_call(roots[side], rel, ids, python)
                # Unbuffered, so a call stopped at the bound has written
                # the outcome of every test that did finish.
                output, cut = bounded_call(cmd, cwd, dict(
                    os.environ, PYTHONPATH=os.path.join(roots[side], "src"),
                    PYTHONDONTWRITEBYTECODE="1", PYTHONUNBUFFERED="1"),
                    TEST_CALL_SECONDS)
                if cut:
                    stopped.append(rel)
                    output += stopped_lines(output, rel, ids,
                                            TEST_CALL_SECONDS).encode("utf-8")
                log += ("=== %s ===\n" % rel).encode("utf-8") + output
            out[side] = {"log_sha256": digest(log),
                         "outcomes": test_outcomes(log, ids)}
            if stopped:
                out[side]["stopped"] = {"files": stopped,
                                        "seconds": TEST_CALL_SECONDS}
            with open(path[:-5] + "-%s.log" % side, "wb") as fh:
                fh.write(log)
    finally:
        for root in roots.values():
            shutil.rmtree(root, ignore_errors=True)
    os.makedirs(cache, exist_ok=True)
    write_json(path, out)
    return out


def mechanism(repo, doc, eras, runs):
    era = eras.get(doc["id"]) or {}
    commit, parent = era.get("commit"), era.get("parent")
    phrases = []
    for m in doc.get("mechanism", []):
        now = git_out(repo, "show", "%s:%s" % (commit, m["path"])) or ""
        before = git_out(repo, "show", "%s:%s" % (parent, m["path"])) or ""
        phrases.append({"path": m["path"], "phrase": m["commit_contains"],
                        "in_commit": m["commit_contains"] in now,
                        "in_parent": m["commit_contains"] in before})
    changed = [p for p in (git_out(repo, "diff", "--name-only", parent,
                                   commit) or "").splitlines() if p]
    frozen = sorted(p for p in changed if any(
        p.startswith(f) for f in doc.get("frozen_paths", FROZEN_PATHS)))
    ok = bool(phrases) and all(p["in_commit"] and not p["in_parent"]
                               for p in phrases) and not frozen
    run = runs.get(doc["id"])
    tests = []
    guards = set(doc.get("guard_tests", []))
    for t in doc.get("tests", []):
        c = (run or {}).get("commit", {}).get("outcomes", {}).get(t)
        p = (run or {}).get("parent", {}).get("outcomes", {}).get(t)
        want = "PASSED" if t in guards else "FAILED"
        tests.append({"test": t, "commit": c, "parent": p,
                      "detects": c == "PASSED" and p == want
                      if run else None})
    if run is None:
        status = "OPEN" if ok else "FAIL"
    else:
        status = "PASS" if ok and all(t["detects"] for t in tests) \
            else "FAIL"
    detail = {"phrases": phrases, "frozen_paths_touched": frozen,
              "tests": tests, "tests_run": run is not None}
    stopped = {side: run[side]["stopped"] for side in ("commit", "parent")
               if (run or {}).get(side, {}).get("stopped")}
    if stopped:
        # Test calls that did not end and were stopped at the bound.
        detail["tests_stopped"] = stopped
    return status, detail


# D-TF-74's, D-TF-75's and D-TF-76's production readings (B26): each reads
# the frozen copy, the scans folder and the verifier's own derivation, never
# Autobot. Each returns (when, id, verdict, detail) items.

def _sha_text(text):
    return digest((text or "").encode("utf-8"))


def corrections_ledger_items(truth, intel):
    """D-TF-74 (C8): each applied revision's recorded correction ledger
    against the verifier's own: every finding of every examined review of
    the unit that judged REJECT and was accepted before the decision,
    oldest binding first and each review's findings in admission order,
    once each, with its statement's hash; the ledger's digest; the
    Delegator's words; and, for a unit's newest revision, the instruction
    the unit holds, which must name every correction."""
    accepted = accepted_attempts(truth)
    seqs = {s["sequence_id"]: s for s in truth["sequences.json"]["sequences"]}
    by_id = {s["attempt_id"]: s for s in truth["sessions.json"]["sessions"]}
    reviews = {r["sequence_id"]: r for r in truth["reviews.json"]["reviews"]}
    items = []
    for run in truth["orchestration.json"]["runs"]:
        applied = [d for d in run["decisions"] if d["status"] == "APPLIED"]
        newest = {}
        for d in applied:
            newest[d["origin_id"]] = d["proposal_id"]
        for d in applied:
            row = intel.one("SELECT body FROM proposals WHERE proposal_id"
                            " = ?", (d["proposal_id"],)) or {}
            body = parse(row.get("body"), {}) or {}
            recorded = (body.get("effect") or {}).get("corrections")
            expected, seen = [], set()
            for h in review_history_before(run, d["origin_id"],
                                           d["created_utc"], accepted, seqs,
                                           by_id):
                if h[6] != "REJECT":
                    continue
                for f in (reviews.get(h[3]) or {}).get("findings", []):
                    if f["finding_id"] in seen:
                        continue
                    seen.add(f["finding_id"])
                    fr = intel.one("SELECT statement FROM findings WHERE"
                                   " finding_id = ?", (f["finding_id"],)) or {}
                    expected.append({
                        "finding_id": f["finding_id"],
                        "review_binding": h[1], "review_sequence_id": h[3],
                        "statement_sha256": _sha_text(
                            (fr.get("statement") or "").strip())})
            problems = []
            if not isinstance(recorded, dict):
                problems.append("no ledger recorded")
            else:
                entries = recorded.get("corrections")
                if entries != expected:
                    problems.append("the ledger is not the verifier's")
                if recorded.get("corrections_sha256") != digest(canon(
                        entries if entries is not None else []).encode(
                        "utf-8")):
                    problems.append("the ledger's digest")
                words = ((body.get("decision") or {}).get("description")
                         or "").strip()
                if recorded.get("delegator_description_sha256") != \
                        _sha_text(words):
                    problems.append("the Delegator's words")
                if newest.get(d["origin_id"]) == d["proposal_id"]:
                    node = intel.one("SELECT description FROM"
                                     " orchestration_nodes WHERE node_id = ?",
                                     (d["origin_id"],)) or {}
                    text = node.get("description") or ""
                    if recorded.get("instruction_sha256") != _sha_text(text):
                        problems.append("the instruction the unit holds")
                    omitted = [e["finding_id"] for e in expected
                               if e["finding_id"] not in text]
                    if omitted:
                        problems.append("the instruction omits %d"
                                        " correction(s)" % len(omitted))
            # A revision that follows no rejecting review has nothing to
            # carry. Its empty ledger, rightly recorded, shows nothing of
            # the requirement either way, so it is kept apart from the
            # passes (the B26 production run's three revisions of
            # 2026-11-30T13:51Z read as PASS with 0 expected).
            vacuous = not problems and not expected and \
                isinstance(recorded, dict) and \
                not (recorded.get("corrections") or [])
            items.append((d["created_utc"], d["proposal_id"],
                          "NOT_APPLICABLE" if vacuous
                          else "PASS" if not problems else "FAIL",
                          {"expected": len(expected),
                           "recorded": len(recorded.get("corrections") or [])
                           if isinstance(recorded, dict) else None,
                           "problems": problems}))
    return items


# What D-TF-75 counts as a budget's refusal: the notes the runtime writes
# (compared as SQLite's LIKE compares ASCII: without case).
BUDGET_NOTES = ("budget:", "the objective's repairs budget is spent")
# PROP-46 (DEC-56): a unit retired while it waited to be staffed on a spent
# budget was refused by that budget too. The runtime reads it from the
# APPLIED RETIRE_UNIT decision's body (closure.fulfillment_of): outcome O17,
# and a reason naming a spent budget (outcomes.O17_BUDGET_WORDS).
O17_OUTCOME = "O17"
O17_SPENT = "budget is spent"


def budget_exhaustion(proposals, began):
    """D-TF-75 with PROP-46: what a budget refused since the run began, in
    the order the runtime records it (closure.fulfillment_of). First come
    the REJECTED proposals carrying a budget's note. Then come the APPLIED
    RETIRE_UNIT decisions of units that waited to be staffed on a spent
    budget (O17). Each group is ordered by time, then id. Both forms have
    the causal condition BUDGET_EXHAUSTED. A retirement adds its lifecycle
    cleanup, RETIRE_UNIT. ``proposals`` are the objective's proposal rows,
    as dicts."""
    began = began or ""
    refusals, retirements = [], []
    for p in sorted(proposals, key=lambda p: (p.get("created_utc") or "",
                                              p.get("proposal_id") or "")):
        if not p.get("created_utc") or p["created_utc"] < began:
            continue
        if p.get("status") == "REJECTED" and (
                p.get("note") or "").lower().startswith(BUDGET_NOTES):
            refusals.append({"proposal_id": p["proposal_id"],
                             "class": p.get("class"),
                             "form": "REFUSED_PROPOSAL",
                             "causal_condition": "BUDGET_EXHAUSTED",
                             "lifecycle_cleanup": None})
        elif p.get("class") == "RETIRE_UNIT" and \
                p.get("status") == "APPLIED":
            body = parse(p.get("body"), {})
            if isinstance(body, dict) and \
                    body.get("outcome") == O17_OUTCOME and \
                    O17_SPENT in (body.get("reason") or ""):
                retirements.append({"proposal_id": p["proposal_id"],
                                    "class": "RETIRE_UNIT",
                                    "form": "O17_RETIREMENT",
                                    "causal_condition": "BUDGET_EXHAUSTED",
                                    "lifecycle_cleanup": "RETIRE_UNIT",
                                    "reason": body.get("reason")})
    return refusals + retirements


def fulfillment_rule(retired, rejected, unreviewed, blocked, refused):
    """D-TF-75's rule as the verifier reads it: FULFILLED when nothing was
    retired, rejected, left unreviewed or left without an admitted
    command; LIMIT_EXHAUSTED when work was retired or rejected and a
    budget refused what it needed; else retired, rejected or unreviewed
    work, in that order."""
    if not (retired or rejected or unreviewed or blocked):
        return "FULFILLED"
    if refused and (retired or rejected):
        return "LIMIT_EXHAUSTED"
    if retired:
        return "COMPLETED_WITH_RETIRED_UNITS"
    if rejected:
        return "COMPLETED_WITH_REJECTED_WORK"
    return "COMPLETED_WITH_UNREVIEWED_WORK"


def awaiting_rule(own, required):
    """D-TF-89, D-TF-90: what a completed run records when its objective
    requires others: its own work FULFILLED awaits them while one is not
    fulfilled at the completion; anything else stays what it is."""
    if own == RZ_FULFILLED and any(
            (r or {}).get("fulfillment") != RZ_FULFILLED for r in required):
        return RZ_AWAITING
    return own


def fulfillment_items(truth, intel):
    """D-TF-75: each completed run's recorded fulfillment (meta
    ``outcome:<run>``) against the verifier's. Derived here: the units the
    run retired (its applied RETIRE_UNIT decisions, with the reviews
    retired with them), what a budget refused since it began (proposals
    refused with a budget's note, and units retired while they waited to
    be staffed on a spent budget, O17: budget_exhaustion), and its
    research units whose newest examined review judged REJECT. Taken as
    the record names them: the unreviewed and command-less units. A
    completed run without a record fails: its lifecycle is all it says."""
    accepted = accepted_attempts(truth)
    seqs = {s["sequence_id"]: s for s in truth["sequences.json"]["sequences"]}
    by_id = {s["attempt_id"]: s for s in truth["sessions.json"]["sessions"]}
    # D-TF-94: a record that names the engineering-review policy is read by
    # it (its rejected and given-up work); one that names none keeps the
    # rule it was written under.
    engineering = {r["orchestration_id"]: r for r in (
        truth.get("engineering.json") or {}).get("runs") or []}
    # D-TF-100: so is one that names the change-review policy (its rejected
    # source changes).
    changed = {c["subject"]: (c.get("derived") or {}).get("changes") or []
               for c in change_checks(truth) if c["kind"] == "run"}
    items = []
    for run in truth["orchestration.json"]["runs"]:
        if run["status"] != "COMPLETED":
            continue
        rid = run["orchestration_id"]
        row = intel.one("SELECT * FROM orchestration_runs WHERE"
                        " orchestration_id = ?", (rid,)) or {}
        when = row.get("completed_utc") or ""
        retired = []
        for p in intel.rows("SELECT body FROM proposals WHERE class ="
                            " 'RETIRE_UNIT' AND status = 'APPLIED' ORDER BY"
                            " created_utc, rowid"):
            body = parse(p["body"], {}) or {}
            if body.get("orchestration_id") != rid:
                continue
            retired.append(body.get("node_key"))
            retired += list((body.get("effect") or {}).get("retired_with")
                            or [])
        exhaustion = budget_exhaustion(intel.rows(
            "SELECT proposal_id, class, status, note, body, created_utc"
            " FROM proposals WHERE objective_id = ?",
            (run["objective_id"],)), row.get("created_utc") or "")
        refused = [e["proposal_id"] for e in exhaustion]
        rejected = []
        for n in run["nodes"]:
            nrow = intel.one("SELECT realization_kind, work_profile, status"
                             " FROM orchestration_nodes WHERE node_id = ?",
                             (n["node_id"],)) or {}
            if nrow.get("realization_kind") != "TASK_CONTRACT" or \
                    nrow.get("work_profile") != "RESEARCH" or \
                    nrow.get("status") == "CANCELLED" or \
                    (n.get("organizational_role") or "").lower() == \
                    "reviewer":
                continue
            hist = review_history_before(run, n["node_id"], when or "9999",
                                         accepted, seqs, by_id)
            if hist and hist[-1][6] == "REJECT":
                rejected.append(n["node_key"])
        meta = intel.one("SELECT value FROM meta WHERE key = ?",
                         ("outcome:" + rid,))
        value = parse(meta.get("value"), None) if meta else None
        problems = []
        basis = (value.get("basis") or {}) if isinstance(value, dict) else {}
        if basis.get("completion_policy") == ER_POLICY and rid in engineering:
            _required, designs = er_designs(engineering[rid])
            rejected = [d["sequence_id"] for d in designs
                        if d["current"] and d["state"] == "REJECTED"]
            retired = [w["sequence_id"] for w in engineering[rid]["work"]
                       if w.get("sequence_id")
                       and w.get("state") in ER_GIVEN_UP]
        elif basis.get("completion_policy") == CH_POLICY:
            rejected += [c[0] for c in changed.get(rid) or []
                         if c[2] == "REJECTED"]
        if not isinstance(value, dict):
            problems.append("no fulfillment record")
        else:
            if value.get("lifecycle") != "COMPLETED":
                problems.append("lifecycle %r" % (value.get("lifecycle"),))
            if list(basis.get("retired") or []) != retired:
                problems.append("the retired units")
            if [r.get("proposal_id") for r in basis.get(
                    "refused_for_budget") or []] != refused:
                problems.append("the budget's refusals")
            # A rejected unit the end state then retired is retired.
            if sorted(set(basis.get("rejected") or []) - set(retired)) != \
                    sorted(rejected):
                problems.append("the rejected units")
        unreviewed = list(basis.get("unreviewed") or [])
        blocked = list(basis.get("no_command_units") or [])
        derived = fulfillment_rule(retired, rejected, unreviewed, blocked,
                                   refused)
        # What the run's own work came to is recorded apart when its
        # objective requires others (OBJECTIVE_RELATION, which reads the
        # list itself): work done is AWAITING them until they are fulfilled.
        required = list(basis.get("required_objectives") or [])
        expected = awaiting_rule(derived, required)
        if required and basis.get("own_fulfillment") != derived:
            problems.append("its own work stated %s, derived %s" % (
                basis.get("own_fulfillment"), derived))
        if isinstance(value, dict) and value.get("fulfillment") != expected:
            problems.append("stated %s, derived %s" % (
                value.get("fulfillment"), expected))
        items.append((when, rid, "PASS" if not problems else "FAIL", {
            "lifecycle": run["status"],
            "recorded": value.get("fulfillment")
            if isinstance(value, dict) else None,
            "derived": expected, "own": derived,
            "required_objectives": required,
            "retired": retired, "rejected": rejected,
            "refused_for_budget": refused,
            "budget_exhaustion": exhaustion,
            "taken_as_recorded": {"unreviewed": unreviewed,
                                  "no_command_units": blocked},
            "problems": problems}))
    return items


SCAN_REASONS = ("start", "boundary", "end")


END_STATE_IN_FLIGHT = ("DISPATCHED", "RUNNING")


def end_state_items(truth, snaps):
    """D-TF-79's production reading, read from the run's own facts and not
    from the closure code: a run every unit of which is done or retired,
    with no session in flight and no driver holding the lease, has been
    ended by an end state. It is PASS when the run is COMPLETED, FAIL when
    it is still ACTIVE (the B26 production run's defect, 2026-12-01), and
    OPEN while a session is in flight or a driver holds the lease. Each
    item is dated by the run's completion, or by its units' last binding
    change, or, for a run whose units have no binding, by the run's
    creation: an undated item would count as before every era.

    An engineering run's one node is the Engineer's, done once its design
    was adopted; the run's work is its project's contracts (C15). While
    one of them is unfinished, an open engineering run is not read: a
    launch that timed out with the project in progress left it open
    rightly."""
    lease = snaps["intelligence.db"].one(
        "SELECT * FROM driver_lease WHERE lease_key = 'driver'")
    flying = {s["sequence_id"] for s in truth["sessions.json"]["sessions"]
              if s.get("state") in END_STATE_IN_FLIGHT}
    projects = {r["orchestration_id"]: r for r in (
        truth.get("engineering.json") or {}).get("runs") or []}
    items = []
    for run in truth["orchestration.json"]["runs"]:
        nodes = run["nodes"]
        if not nodes or any(n["status"] not in ("COMPLETED", "CANCELLED")
                            for n in nodes):
            continue
        row = snaps["intelligence.db"].by_key(
            "orchestration_runs", run["source"]["primary_key"]) or {}
        if row.get("mode") == ER_MODE and run["status"] != "COMPLETED" and \
                any(w.get("sequence_id") and w.get("state") not in (
                    "COMPLETED",) + ER_GIVEN_UP for w in (projects.get(
                        run["orchestration_id"]) or {}).get("work") or []):
            continue
        changes = [b.get("superseded_utc") or b.get("bound_utc")
                   for n in nodes for b in n["bindings"]]
        when = row.get("completed_utc") or max(
            [c for c in changes if c] or [row.get("created_utc") or ""])
        in_flight = any(b["sequence_id"] in flying
                        for n in nodes for b in n["bindings"])
        if run["status"] == "COMPLETED":
            verdict = "PASS"
        elif run["status"] == "ACTIVE" and not in_flight and lease is None:
            verdict = "FAIL"
        else:
            verdict = "OPEN"
        items.append((when, run["orchestration_id"], verdict,
                      {"status": run["status"], "in_flight": in_flight,
                       "driver_lease": lease is not None}))
    return items


def scan_lifecycle_items(scans_root):
    """D-TF-76: each scan the driver's --verify supervisor requested, read
    from its request.json: a known reason; an ending on the end scan and on
    no other; the code it names (commit and tree, DEC-38); and the
    generation it follows, an index entry listed before its own."""
    items = []
    if not scans_root or not os.path.isdir(scans_root):
        return items
    index = read_index(os.path.join(scans_root, "index.jsonl"))
    for name in sorted(os.listdir(scans_root)):
        rpath = os.path.join(scans_root, name, "request.json")
        if not os.path.isfile(rpath):
            continue
        try:
            req = read_json(rpath)
        except ValueError:
            continue
        if req.get("requested_by") != "intelligence.scan_supervisor":
            continue
        problems = []
        reason = req.get("reason")
        if reason not in SCAN_REASONS:
            problems.append("reason %r" % (reason,))
        if (reason == "end") != bool(req.get("ending")):
            problems.append("an ending belongs to the end scan alone")
        code = req.get("code") or {}
        if not code.get("revision") or not code.get("tree"):
            problems.append("no commit or tree")
        prev = req.get("previous")
        own = next((i for i, e in enumerate(index)
                    if e.get("scan_id") == name), len(index))
        if not isinstance(prev, dict):
            problems.append("no previous generation")
        elif prev.get("scan_id") is not None:
            listed = [e for e in index[:own]
                      if e.get("scan_id") == prev["scan_id"]]
            if not listed or listed[-1].get("generation_id") != \
                    prev.get("generation_id"):
                problems.append("the previous generation is no index entry"
                                " before this scan")
        items.append((req.get("requested_utc") or "", name,
                      "PASS" if not problems else "FAIL",
                      {"reason": reason, "ending": req.get("ending"),
                       "problems": problems}))
    return items


def carried_apart(after, owners, begun, start):
    """Work order 5, section 16: the items after an era whose every
    objective began before the era's start, set beside the reading. Such an
    objective carried its earlier work across the era: pilot 4
    (obj-eng-20261128195156, begun 2026-11-28) was resumed on each new tree
    from B23 to B25, and its later revisions carry what came before.

    The items stay in ``after``: nothing is hidden. With any such item, the
    entry also reads ``after_fresh`` over the items of objectives begun on or
    after the era's start (an item whose objective is not known counts as
    fresh), and names the carried objectives, items and failures. With none,
    the entry is unchanged."""
    def carried(item):
        oids = owners(item[1])
        return bool(oids) and all(o in begun and begun[o] < start
                                  for o in oids)
    held = [i for i in after if carried(i)]
    if not held:
        return {}
    fresh = [i for i in after if not carried(i)]
    return {
        "after_carried": {
            "objectives": sorted({o for i in held for o in owners(i[1])}),
            "items": len(held),
            "failing": [[i[1], i[3]] for i in held if i[2] == "FAIL"][:40]},
        "after_fresh": status_of([i[2] == "PASS" for i in fresh
                                  if i[2] != "OPEN"]) if fresh else "OPEN",
        "items_after_fresh": len(fresh),
        "failing_after_fresh": [[i[1], i[3]] for i in fresh
                                if i[2] == "FAIL"]}


def production(doc, era, truth, checks, store, snaps=None, scans_root=None):
    """Each production check of a requirement, over the units its era
    covers and those before it."""
    start = era.get("start_utc") or "9999"
    seqs = {s["sequence_id"]: s for s in truth["sequences.json"]["sequences"]}
    sess = {s["attempt_id"]: s for s in truth["sessions.json"]["sessions"]}
    stagings = {s["attempt_id"]: s for s in
                truth["staging.json"]["stagings"]}
    verdicts = {c["attempt_id"]: c for c in checks["sessions"]}
    # Work order 5, section 16: the objective each item belongs to and when
    # that objective began, so the items after an era can be told apart by
    # whether their objective began before it (``carried_apart``).
    begun = {o["objective_id"]: o.get("created_utc") or "" for o in
             (truth.get("objectives.json") or {}).get("objectives", [])}
    decided = {d.get("proposal_id"): [run.get("objective_id")]
               for run in (truth.get("orchestration.json") or {}).get(
                   "runs", []) for d in run.get("decisions", [])}

    def owners(item_id):
        s = sess.get(item_id)
        if s is not None:
            return (seqs.get(s["sequence_id"]) or {}).get(
                "objective_ids") or []
        return decided.get(item_id) or []
    out = []
    for p in doc.get("production", []):
        kind, basis = p["check"], p.get("era_basis", "attempt_created")
        items = []      # (when, id, verdict, detail)
        if kind in ("CORRECTIONS_CARRIED",):
            phrases = p.get("phrases") or []
            reviews = {r["sequence_id"]: r
                       for r in truth["reviews.json"]["reviews"]}
            accepted_at = {s["sequence_id"]: (s["acceptance"] or [None] * 4)[3]
                           for s in truth["sequences.json"]["sequences"]}
            for run in truth["orchestration.json"]["runs"]:
                for d in run["decisions"]:
                    if d["status"] != "APPLIED":
                        continue
                    node = next((n for n in run["nodes"]
                                 if n["node_id"] == d["origin_id"]), {})
                    raised = set()
                    for rv in run["nodes"]:
                        if node.get("node_id") not in rv["reviews"]:
                            continue
                        for b in rv["bindings"]:
                            at = accepted_at.get(b["sequence_id"])
                            if not at or at >= d["created_utc"]:
                                continue
                            for f in (reviews.get(b["sequence_id"]) or {}
                                      ).get("findings", []):
                                for ph in phrases:
                                    if f["phrases"].get(ph):
                                        raised.add(ph)
                    missing = sorted(ph for ph in raised
                                     if not d["description_phrases"].get(ph))
                    items.append((d["created_utc"], d["proposal_id"],
                                  "PASS" if not missing else "FAIL",
                                  missing))
        elif kind == "CORRECTIONS_LEDGER":
            items = corrections_ledger_items(truth, snaps["intelligence.db"])
        elif kind == "FULFILLMENT_RECORDED":
            items = fulfillment_items(truth, snaps["intelligence.db"])
        elif kind == "SCAN_LIFECYCLE":
            items = scan_lifecycle_items(scans_root)
        elif kind == "END_STATE_CONVERGED":
            items = end_state_items(truth, snaps)
        elif kind == "PART_CHAIN":
            items = part_chain_items(truth, checks)
        elif kind == "LAUNCH_IDENTITY":
            items = launch_identity_items(checks)
        elif kind in ("ENVIRONMENT_EVIDENCE", "ENVIRONMENT_DIAGNOSIS"):
            items = environment_items(checks, kind)
        elif kind in MAIL_KINDS:
            items = mail_items(checks, kind)
        elif kind in REALIZATION_KINDS:
            items = realization_items(checks, kind)
        elif kind in PUBLICATION_KINDS:
            items = publication_items(checks, kind)
        elif kind in PE_KINDS:
            items = effect_items(checks, kind)
        elif kind in SEAT_KINDS:
            items = seat_items(checks, kind)
        elif kind in AU_KINDS:
            items = authority_items(checks, kind)
        elif kind in RS_KINDS:
            items = research_items(checks, kind)
        elif kind in DA_KINDS:
            items = answer_items(checks, kind)
        elif kind in ENGINEERING_KINDS:
            items = engineering_items(checks, kind)
        elif kind in SU_KINDS:
            items = self_update_items(checks, kind)
        elif kind in CH_KINDS:
            items = change_items(checks, kind)
        else:
            for c in checks["sessions"]:
                s = sess[c["attempt_id"]]
                seq = seqs.get(s["sequence_id"]) or {}
                record = seq.get("record") or {}
                when = record.get("frozen_utc") if basis == "record_frozen" \
                    else s["created_utc"]
                is_rev = bool(s["execution"]["revision_inputs"]) or any(
                    r["attempt_id"] == s["attempt_id"]
                    for r in checks["revisions"])
                governed = "COMMAND_GOVERNANCE" in record.get(
                    "evidence_requirements", [])
                applies = {
                    "governed": governed,
                    # Correction C11: the contracts that carry the terminal
                    # clause, prompts.READ_ONLY_GOVERNED_CONTRACT (rendered
                    # for governed READ_ONLY work only, by
                    # prompts.compose_specialist_prompt).
                    # Source-modifying work is never lent a terminal, and its
                    # contract (SHELL_NOTE) has no terminal clause.
                    "governed_read_only": governed and record.get(
                        "finalization_class") == "READ_ONLY",
                    "lent": bool(s["terminal"]["lent"]),
                    "revision": is_rev,
                    "staged": s["attempt_id"] in stagings,
                    "any": True}.get(p.get("applies_to", "any"), True)
                if not applies:
                    continue
                if kind == "CONTRACT_MARK":
                    if not record.get("prompt_present"):
                        continue
                    has = record["prompt_marks"].get(p["mark"])
                    items.append((when, c["attempt_id"],
                                  "PASS" if has == (when >= start)
                                  else "FAIL", {"mark": has}))
                elif kind == "NOTE_MARK":
                    st = stagings.get(s["attempt_id"])
                    if not st or not st["note_present"]:
                        continue
                    has = st["note_marks"].get(p["mark"])
                    variant = st["note_marks"].get(p.get("with_inputs_mark"))
                    with_inputs = any(f["kind"] == "predecessor"
                                      for f in st["files"])
                    good = has == (when >= start) and (
                        not has or not p.get("with_inputs_mark") or
                        variant == with_inputs)
                    items.append((when, c["attempt_id"],
                                  "PASS" if good else "FAIL",
                                  {"mark": has, "variant": variant}))
                elif kind == "RESULT_NAMES_NO_REVIEW":
                    if s["artifact"] is None or s["state"] != "VERIFIED":
                        items.append((when, c["attempt_id"], "OPEN",
                                      "not collected"))
                        continue
                    lines = s["result"]["review_mentions"] or []
                    items.append((when, c["attempt_id"],
                                  "PASS" if not lines else "FAIL",
                                  [l[0] for l in lines]))
                elif kind == "STAGED_PARTS":
                    if c["notes"].get("parts_full") is None:
                        continue
                    items.append((when, c["attempt_id"],
                                  c["notes"]["parts_full"], None))
                elif kind == "REVISION_SELECTION":
                    for r in checks["revisions"]:
                        if r["attempt_id"] == c["attempt_id"]:
                            items.append((when, c["attempt_id"],
                                          r["verdict"], None))
                elif kind == "INPUTS_READ" and p.get("inputs") == "revision":
                    st = stagings.get(s["attempt_id"])
                    files = [f for f in (st or {}).get("files", [])
                             if f["kind"] in ("previous", "review")]
                    if not files:
                        continue
                    if s["state"] != "VERIFIED":
                        items.append((when, c["attempt_id"], "OPEN",
                                      "not collected"))
                        continue
                    seen = [f["lines_seen_in_any_output"] / float(
                        f["lines_total"]) >= 0.95 if f["lines_total"]
                        else True for f in files]
                    items.append((when, c["attempt_id"], status_of(seen),
                                  [[f["name"], f["lines_seen_in_any_output"],
                                    f["lines_total"]] for f in files]))
                elif kind == "INPUTS_AS_ACCEPTED" and \
                        p.get("inputs") == "revision":
                    st = stagings.get(s["attempt_id"])
                    files = [f for f in (st or {}).get("files", [])
                             if f["kind"] in ("previous", "review")]
                    if not files:
                        continue
                    acc = accepted_attempts(truth)
                    items.append((when, c["attempt_id"], status_of([
                        bool(acc.get(f["sequence_id"])) and
                        acc[f["sequence_id"]][1] == f["content_sha256"] and
                        f["note_line"] is not None for f in files]), None))
                else:
                    v = c["checks"].get(kind)
                    if kind == "TERMINAL_CLAIM" and v == "NOT_APPLICABLE" \
                            and c["notes"].get("terminal_replaced"):
                        # A reported replacement: named beside the row.
                        items.append((when, c["attempt_id"], v,
                                      c["notes"]["terminal_replaced"]))
                        continue
                    if kind == "TERMINAL_EXACT_PATH" and \
                            v == "NOT_APPLICABLE" and \
                            c["notes"].get("terminal_unused"):
                        # C11: lent and never used, named beside the row.
                        items.append((when, c["attempt_id"], v, {
                            "unused": c["notes"]["terminal_unused"]}))
                        continue
                    if v in (None, "NOT_APPLICABLE"):
                        continue
                    items.append((when, c["attempt_id"], v,
                                  c["notes"].get(kind.split("_")[0].lower())))
        # Items a check does not apply to are kept apart: they are neither
        # evidence for the fix nor against it, and are named beside it.
        apart = [i for i in items if i[2] == "NOT_APPLICABLE"]
        items = [i for i in items if i[2] != "NOT_APPLICABLE"]
        if kind in ("CONTRACT_MARK", "NOTE_MARK"):
            entry = {"check": kind, "era_consistent": status_of(
                [i[2] == "PASS" for i in items if i[2] != "OPEN"]),
                "items": len(items),
                "inconsistent": [i[1] for i in items if i[2] == "FAIL"]}
        else:
            before = [i for i in items if (i[0] or "") < start]
            after = [i for i in items if (i[0] or "") >= start]
            entry = {"check": kind,
                     "before": status_of([i[2] == "PASS" for i in before
                                          if i[2] != "OPEN"])
                     if before else "OPEN",
                     "after": status_of([i[2] == "PASS" for i in after
                                         if i[2] != "OPEN"])
                     if after else "OPEN",
                     "items_before": len(before), "items_after": len(after),
                     "open_after": [i[1] for i in after if i[2] == "OPEN"],
                     "failing_after": [[i[1], i[3]] for i in after
                                       if i[2] == "FAIL"],
                     # The defect before the era, by unit (B26).
                     "failing_before_count": sum(1 for i in before
                                                 if i[2] == "FAIL"),
                     "failing_before": [[i[1], i[3]] for i in before
                                        if i[2] == "FAIL"][:40]}
            entry.update(carried_apart(after, owners, begun, start))
            if p.get("expect_before"):
                entry["defect_shown"] = (entry["before"] == p[
                    "expect_before"]) if before else None
            if apart:
                entry["not_applicable_before"] = sum(
                    1 for i in apart if (i[0] or "") < start)
                entry["not_applicable_after"] = sum(
                    1 for i in apart if (i[0] or "") >= start)
                entry["not_applicable"] = [[i[1], i[3]] for i in apart][:40]
        out.append(entry)
    return out


# --------------------------------------------------------- continuity

def continuity(current, previous):
    """This scan against the one before it: the journal extends, and no
    append-only row changed."""
    if previous is None:
        return {"verdict": "OPEN", "reason": "no previous scan given"}
    problems = []
    pj, cj = previous["journal.json"]["chain"], current["journal.json"][
        "chain"]
    if cj[:len(pj)] != pj:
        problems.append("the previous journal is not a prefix of this one")
    pt = previous["continuity.json"]["tables"]
    ct = current["continuity.json"]["tables"]
    for name, table in pt.items():
        now = {r[0]: r for r in (ct.get(name) or {}).get("rows", [])}
        for key, fixed, once in table["rows"]:
            r = now.get(key)
            if r is None:
                problems.append("%s %s: removed" % (name, key))
            elif r[1] != fixed:
                problems.append("%s %s: changed" % (name, key))
            else:
                for col, v in once.items():
                    if v is not None and r[2].get(col) != v:
                        problems.append("%s %s: %s changed after it was set"
                                        % (name, key, col))
    return {"verdict": "PASS" if not problems else "FAIL",
            "previous_head": pj[-1] if pj else None,
            "head": cj[-1] if cj else None, "problems": problems[:40],
            "problem_count": len(problems)}


# ------------------------------------------------------- planted faults

def _edit(path, change):
    """Plant one fault. A plant that changes nothing found nothing of its
    kind to change (StopIteration, as a missing row does)."""
    doc = read_json(path)
    before = canon(doc)
    change(doc)
    if canon(doc) == before:
        raise StopIteration("nothing of the kind in this scan")
    write_json(path, doc)


def _first(seq, pred):
    return next(x for x in seq if pred(x))


FAULTS = [
    ("a governed command's id changed", "FACT_MISMATCH", "sessions.json",
     lambda d: _first(d["sessions"], lambda s: s["transcript"][
         "governed_calls"])["transcript"]["governed_calls"][0].__setitem__(
         2, "zz")),
    ("a terminal claim turned to MATCH", "FACT_MISMATCH", "sessions.json",
     lambda d: _first(d["sessions"], lambda s: s["terminal"]["result"] ==
                      "MISMATCH")["terminal"].update(result="MATCH")),
    ("a stated judgment changed", "FACT_MISMATCH", "sessions.json",
     lambda d: _first(d["sessions"], lambda s: s["result"]["judgment"])[
         "result"].update(judgment="ACCEPT")),
    ("an admitted gate decision dropped", "FACT_MISMATCH", "sessions.json",
     lambda d: _first(d["sessions"], lambda s: s["gate"]["admitted"])[
         "gate"]["admitted"].pop()),
    ("a refusal of another session's gate id dropped", "FACT_MISMATCH",
     "sessions.json",
     lambda d: _first(d["sessions"], lambda s: s["gate"]["ids"]["reused"])[
         "gate"]["ids"]["reused"].pop()),
    ("a part the rule gives changed", "FACT_MISMATCH", "staging.json",
     lambda d: _first([f for s in d["stagings"] for f in s["files"]],
                      lambda f: f["parts_by_rule"])["parts_by_rule"][
         0].update(part_sha256="sha256:" + "4" * 64)),
    ("lines seen raised", "FACT_MISMATCH", "staging.json",
     lambda d: _first([f for s in d["stagings"] for f in s["files"]],
                      lambda f: f["lines_total"]).update(
         lines_seen_in_any_output=10 ** 6)),
    ("a note mark flipped", "FACT_MISMATCH", "staging.json",
     lambda d: [s["note_marks"].update({k: not v}) for s in d["stagings"][:1]
                for k, v in list(s["note_marks"].items())[:1]]),
    ("an acceptance removed", "FACT_MISMATCH", "sequences.json",
     lambda d: _first(d["sequences"], lambda s: s["acceptance"]).update(
         acceptance=None)),
    ("a prompt mark flipped", "FACT_MISMATCH", "sequences.json",
     lambda d: [s["record"]["prompt_marks"].update({k: not v})
                for s in d["sequences"][:1] if s["record"]
                for k, v in list(s["record"]["prompt_marks"].items())[:1]]),
    ("a sequence dropped from an objective", "FACT_MISMATCH",
     "objectives.json",
     lambda d: _first(d["objectives"], lambda o: o["sequences"])[
         "sequences"].pop()),
    ("a decision's status changed", "FACT_MISMATCH", "orchestration.json",
     lambda d: _first([x for r in d["runs"] for x in r["decisions"]],
                      lambda x: True).update(status="REJECTED")),
    ("a finding's tokens changed", "FACT_MISMATCH", "reviews.json",
     lambda d: _first([f for r in d["reviews"] for f in r["findings"]],
                      lambda f: True)["tokens"].append("C999")),
    ("a reasoning count changed", "FACT_MISMATCH", "reasoning.json",
     lambda d: _first(d["orchestration_reasoning"], lambda o: True).update(
         decisions=-1)),
    ("a journal hash changed", "FACT_MISMATCH", "journal.json",
     lambda d: d["chain"][len(d["chain"]) // 2].__setitem__(
         1, "sha256:" + "6" * 64)),
    ("an append-only row's hash changed", "FACT_MISMATCH",
     "continuity.json",
     lambda d: _first(list(d["tables"].values()), lambda t: t["rows"])[
         "rows"][0].__setitem__(1, "sha256:" + "7" * 64)),
    ("an object said absent", "OBJECT_MISMATCH", "objects.json",
     lambda d: _first(d["objects"], lambda o: o["present"]).update(
         present=False)),
    ("a snapshot hash changed", "SNAPSHOT_MISMATCH", "scan.json",
     lambda d: d["sources"]["autobot.db"].update(
         sha256="sha256:" + "2" * 64)),
    ("an era moved", "ERA_MISMATCH", "scan.json",
     lambda d: _first(list(d["eras"].values()), lambda e: not (
         e["basis"] or "").startswith("set by hand")).update(
         start_utc="2026-01-01T00:00:00Z")),
    ("a cited row's hash changed", "ROW_MISMATCH", "sequences.json",
     lambda d: d["sequences"][0]["source"].update(
         row_sha256="sha256:" + "8" * 64)),
    ("a cited row's key changed", "REF_UNRESOLVED", "sequences.json",
     lambda d: d["sequences"][0]["source"]["primary_key"].update(
         sequence_id="sq_absent")),
    ("a transcript's session id changed", "FACT_MISMATCH", "sessions.json",
     lambda d: _first(d["sessions"], lambda s: s["transcript"][
         "session_id"])["transcript"].update(session_id="other-session")),
    ("a staged input's address changed", "FACT_MISMATCH", "staging.json",
     lambda d: _first([f for s in d["stagings"] for f in s["files"]],
                      lambda f: True).update(
         content_sha256="sha256:" + "9" * 64)),
    ("a recorded revision input dropped", "FACT_MISMATCH", "sessions.json",
     lambda d: _first(d["sessions"], lambda s: s["execution"][
         "revision_inputs"])["execution"]["revision_inputs"].pop()),
    ("a result's line naming a review removed", "FACT_MISMATCH",
     "sessions.json",
     lambda d: _first(d["sessions"], lambda s: s["result"][
         "review_mentions"])["result"]["review_mentions"].pop()),
    ("a terminal probe said to read the exact path", "FACT_MISMATCH",
     "sessions.json",
     lambda d: _first(d["sessions"], lambda s: s["terminal"]["probes"])[
         "terminal"]["probes"][0].__setitem__(
         2, [".autobot/inputs/TERMINAL.md"])),
    ("a copy's freeze class changed", "SCAN_MISMATCH", "scan.json",
     lambda d: d["freeze"].update({"class": "holder-boundary" if d[
         "freeze"]["class"] != "holder-boundary" else "online"})),
    ("a generation's journal bound moved", "GENERATION_MISMATCH",
     "generation.json",
     lambda d: d["bounds"]["autobot.db"]["transition_journal"].__setitem__(
         1, d["bounds"]["autobot.db"]["transition_journal"][1] + 1)),
    ("a fact document names another generation", "GENERATION_MISMATCH",
     "sessions.json",
     lambda d: d.update(generation="gen:sha256:" + "5" * 64)),
    ("a session said to have been given its route's instructions",
     "FACT_MISMATCH", "sessions.json",
     lambda d: _first(d["sessions"], lambda s: s["route_instructions"][
         "result"] != "DELIVERED")["route_instructions"].update(
         result="DELIVERED")),
    # PROP-36 (D-TF-78): the declared-parts chain.
    ("a declared part's identity changed", "FACT_MISMATCH", "parts.json",
     lambda d: _first(d["parts"], lambda p: True).update(
         part_id="pt_" + "0" * 32)),
    ("a declared part dropped", "FACT_MISMATCH", "parts.json",
     lambda d: d["parts"].pop()),
    ("a part's predecessor changed", "FACT_MISMATCH", "parts.json",
     lambda d: _first(d["parts"], lambda p: True).update(
         supersedes="pt_" + "1" * 32)),
    ("a consumer shown the wrong part accepted", "FACT_MISMATCH",
     "parts.json",
     lambda d: (lambda s: s.__setitem__(
         2, "missing" if s[2] == "accepted" else "accepted"))(
         _first(d["parts"], lambda p: p["shown"])["shown"][0])),
    # The B26 line: a run's end (D-TF-79), and a lent terminal's use.
    ("a run said to have ended, or not to have", "FACT_MISMATCH",
     "orchestration.json",
     lambda d: [r.update(status="ACTIVE" if r["status"] == "COMPLETED"
                         else "COMPLETED")
                for r in [_first(d["runs"], lambda r: r.get("status") in (
                    "ACTIVE", "COMPLETED"))]]),
    ("a session said to have used its lent terminal, or not to have",
     "FACT_MISMATCH", "sessions.json",
     lambda d: [s["terminal"].update(
         lent_calls=0 if s["terminal"]["lent_calls"] else 9)
         for s in [_first(d["sessions"], lambda s: s["terminal"]["lent"])]]),
    # D-TF-80: the launch identity, and D-TF-77's CONFIGURED identity in it.
    ("a launch's configuration said not to hold its identity",
     "FACT_MISMATCH", "launches.json",
     lambda d: (lambda l: l.update(
         configuration_holds=not l["configuration_holds"]))(
         _first(d["launches"], lambda l: True))),
    ("a launch's code commit changed", "FACT_MISMATCH", "launches.json",
     lambda d: _first(d["launches"], lambda l: True)["code"].update(
         revision="0" * 40)),
    ("a launch's configured route instructions changed", "FACT_MISMATCH",
     "launches.json",
     lambda d: _first(list(_first(d["launches"], lambda l: (l[
         "configuration"] or {}).get("routes"))["configuration"][
         "routes"].values()), lambda r: True).update(
         sha256="sha256:" + "3" * 64)),
    # D-TF-81: the environment evidence and the diagnosis read against it.
    ("a halt's environment evidence given another verdict", "FACT_MISMATCH",
     "environment.json",
     lambda d: _first(d["halts"], lambda h: h["evidence"])["evidence"].update(
         verdict="CONSISTENT")),
    ("a diagnosis said to name the interpreter, or not to", "FACT_MISMATCH",
     "environment.json",
     lambda d: (lambda x: x.update(names_interpreter=not x[
         "names_interpreter"]))(_first(
             [x for h in d["halts"] for x in h["diagnoses"]],
             lambda x: x["adopted"]))),
    # Work order 4: the runtime's own diagnosis, a claim apart.
    ("a launch's runtime diagnosis given another cause", "FACT_MISMATCH",
     "environment.json",
     lambda d: (lambda x: x.update(cause="INTERPRETER" if x["cause"] !=
                                   "INTERPRETER" else "NONE"))(_first(
         [l["diagnosis"] for l in d["launches"] if l.get("diagnosis")],
         lambda x: True))),
    ("a runtime diagnosis said bound to its evidence, or not",
     "FACT_MISMATCH", "environment.json",
     lambda d: (lambda x: x.update(bound=not x["bound"]))(_first(
         [l["diagnosis"] for l in d["launches"] if l.get("diagnosis")] +
         [h["runtime_diagnosis"] for h in d["halts"]
          if h.get("runtime_diagnosis")], lambda x: True))),
    # D-TF-82: role mail, each fact the mail checks rest on.
    ("a message's content sha256 changed", "FACT_MISMATCH", "mail.json",
     lambda d: _first(d["messages"], lambda m: True).update(
         body_sha256="sha256:" + "a" * 64)),
    ("a message's sender changed", "FACT_MISMATCH", "mail.json",
     lambda d: _first(d["messages"], lambda m: True).update(
         sender="SESSION@at_" + "b" * 32)),
    ("a message moved to another mailbox", "FACT_MISMATCH", "mail.json",
     lambda d: _first(d["messages"], lambda m: True).update(
         mailbox="ENGINEER@obj-elsewhere")),
    ("a message listed twice", "FACT_MISMATCH", "mail.json",
     lambda d: d["messages"].append(dict(d["messages"][0]))),
    ("a delivery's sha256 changed", "FACT_MISMATCH", "mail.json",
     lambda d: _first(d["deliveries"], lambda x: True).update(
         delivery_sha256="sha256:" + "c" * 64)),
    ("a message's lifecycle event dropped", "FACT_MISMATCH", "mail.json",
     lambda d: _first(d["messages"], lambda m: len(m["events"]) > 2)[
         "events"].pop(1)),
    ("a forward's provenance dropped", "FACT_MISMATCH", "mail.json",
     lambda d: d["forwards"].pop()),
    ("a message said read that its transcript does not show",
     "FACT_MISMATCH", "mail.json",
     lambda d: _first(d["messages"], lambda m: m["read"])["read"].update(
         id_seen=not _first(d["messages"], lambda m: m["read"])["read"][
             "id_seen"])),
    ("a reply's parent changed", "FACT_MISMATCH", "mail.json",
     lambda d: _first(d["messages"], lambda m: m["in_reply_to"]).update(
         in_reply_to="mm_" + "0" * 32)),
    ("a notice's expiry moved", "FACT_MISMATCH", "mail.json",
     lambda d: _first(d["notices"], lambda n: True).update(
         expires_utc="2000-01-01T00:00:00.000Z")),
    # D-TF-83: a read in the bytes it names; what an answer's session had
    # read when the answer was collected.
    ("a read said to be in bytes its transcript begins with, or not",
     "FACT_MISMATCH", "mail.json",
     lambda d: (lambda p: p.update(holds=not p["holds"]))(_first(
         d["messages"], lambda m: (m["read"] or {}).get("prefix"))[
             "read"]["prefix"])),
    ("an answered message said shown in its session's transcript, or not",
     "FACT_MISMATCH", "mail.json",
     lambda d: (lambda a: a.update(id_seen=not a["id_seen"]))(_first(
         d["messages"], lambda m: m.get("answered_read"))["answered_read"])),
    # Work order 2026-12-02: the realization facts.
    ("a decision's route changed", "FACT_MISMATCH", "realization.json",
     lambda d: (lambda x: x.update(elevation_mode=_other_mode(
         x["elevation_mode"])))(_first(d["decisions"], lambda x: True))),
    ("an ENGINEER_ELEVATED run's mode changed", "FACT_MISMATCH",
     "realization.json",
     lambda d: _first(d["runs"], lambda r: r["mode"] == "ENGINEER_ELEVATED"
                      ).update(mode="ORCHESTRATOR_ELEVATED")),
    ("a unit's adopted assessment dropped", "FACT_MISMATCH",
     "realization.json",
     lambda d: _first(d["proposals"], lambda p: p["assessed"])[
         "assessed"].pop()),
    ("a planning input's constraint identity changed", "FACT_MISMATCH",
     "realization.json",
     lambda d: _first(d["planning_inputs"], lambda p: True).update(
         constraints_sha256="sha256:" + "5" * 64)),
    ("a design request's adopting cycle changed", "FACT_MISMATCH",
     "realization.json",
     lambda d: _first(d["design_requests"], lambda q: q["adopted_utc"]
                      ).update(decision_id="cycle:0")),
    ("a finding's owner changed", "FACT_MISMATCH", "realization.json",
     lambda d: (lambda o: o.update(owner_role="NONE" if o["owner_role"] !=
                                   "NONE" else "ENGINEER"))(_first(
         d["findings"], lambda f: f["owner"])["owner"])),
    ("a candidate's problem key changed", "FACT_MISMATCH",
     "realization.json",
     lambda d: _first(d["candidates"], lambda c: True).update(
         dedup_key="ock_" + "0" * 32)),
    ("a candidate's admission changed", "FACT_MISMATCH", "realization.json",
     lambda d: _first(d["candidates"], lambda c: c["status"] != "PROPOSED"
                      ).update(status="PROPOSED")),
    ("a promoted candidate's objective changed", "FACT_MISMATCH",
     "realization.json",
     lambda d: _first(d["candidates"], lambda c: c["objective_id"]).update(
         objective_id="obj-elsewhere")),
    ("a relation's kind changed", "FACT_MISMATCH", "realization.json",
     lambda d: (lambda r: r.update(kind="REQUIRED_BY" if r["kind"] !=
                                   "REQUIRED_BY" else "DISCOVERED_BY"))(
         _first(d["relations"], lambda r: True))),
    # Work order 4 (D-TF-92): the publication boundary's facts.
    ("a waiting unit's candidate tree changed", "FACT_MISMATCH",
     "publication.json",
     lambda d: _first(d["waits"], lambda w: True)["candidate"].update(
         tree="0" * 40)),
    ("a waiting unit's binding status changed", "FACT_MISMATCH",
     "publication.json",
     lambda d: (lambda w: w.update(binding_status="FAILED" if w[
         "binding_status"] != "FAILED" else "ACTIVE"))(_first(
             d["waits"], lambda w: True))),
    ("a unit decision on a waiting unit said applied", "FACT_MISMATCH",
     "publication.json",
     lambda d: _first(d["waits"], lambda w: True)["decisions"].append(
         ["prop:" + "9" * 64, "RETIRE_UNIT", "APPLIED",
          _first(d["waits"], lambda w: True)["verified_utc"], None])),
    ("a waiting unit's run said completed", "FACT_MISMATCH",
     "publication.json",
     lambda d: _first(d["waits"], lambda w: True).update(
         run_completed_utc="2000-01-01T00:00:00.000Z")),
    ("a wait record's target changed", "FACT_MISMATCH", "publication.json",
     lambda d: _first([u for r in d["records"] for u in r["units"]],
                      lambda u: True).update(
         target_ref="refs/heads/elsewhere")),
    # Work order 5 (D-TF-94): the engineering objectives' facts.
    ("an engineering review's judgment changed", "FACT_MISMATCH",
     "engineering.json",
     lambda d: (lambda w: w["review"].update(
         judgment="ACCEPT" if w["review"].get("judgment") != "ACCEPT"
         else "REJECT"))(_first([w for r in d["runs"] for w in r["work"]],
                                lambda w: w.get("review")))),
    ("an engineering design's record changed", "FACT_MISMATCH",
     "engineering.json",
     lambda d: _first([w for r in d["runs"] for w in r["work"]],
                      lambda w: w["class"] != "REQUEST_REVIEW"
                      and w.get("record_hash")).update(
         record_hash="sha256:" + "0" * 64)),
    # Work order 5 (D-TF-96, D-TF-97): the standing scope's and the
    # self-update's facts.
    ("a standing receipt's objective changed", "FACT_MISMATCH",
     "self_update.json",
     lambda d: _first(d["receipts"], lambda r: True).update(
         objective_id="obj-elsewhere")),
    ("a self-update's deployed revision changed", "FACT_MISMATCH",
     "self_update.json",
     lambda d: _first([e for e in d["deployments"]
                       if e["kind"] == "self_update"],
                      lambda e: True)["facts"].update(to="0" * 40)),
    # Work order 5 (D-TF-100, D-TF-101): the changes' and the reviews' facts.
    ("a source change's review dropped", "FACT_MISMATCH", "changes.json",
     lambda d: _first([c for r in d["runs"] for c in r["changes"]],
                      lambda c: c["reviews"])["reviews"].pop()),
    ("a review of a source change judged otherwise", "FACT_MISMATCH",
     "changes.json",
     lambda d: (lambda r: r.update(
         judgment="ACCEPT" if r["judgment"] != "ACCEPT" else "REJECT"))(
             _first(d["reviews"], lambda r: r["judgment"]))),
    # Work order 5 (D-TF-102, D-TF-104): what a grant's commit changes, and
    # what became of a publication.
    ("a path a granted commit changes dropped", "FACT_MISMATCH",
     "self_update.json",
     lambda d: _first(d["grants"], lambda g: g.get("changes"))[
         "changes"].pop()),
    ("a publication's outcome changed", "FACT_MISMATCH", "publication.json",
     lambda d: _first(d.get("effects") or [], lambda e: True).update(
         state="ABSENT", observation="target_other")),
    # Work order 5 (D-TF-106): what a seat rests on.
    ("a seat decision's demonstration dropped", "FACT_MISMATCH",
     "seats.json",
     lambda d: _first(d["decisions"], lambda c: c["demonstration_ids"])[
         "demonstration_ids"].pop()),
    ("a demonstration's judgment changed", "FACT_MISMATCH", "seats.json",
     lambda d: (lambda j: j.__setitem__(
         1, "ACCEPT" if j[1] != "ACCEPT" else "REJECT"))(
             _first(d["demonstrations"], lambda x: x["judgments"])[
                 "judgments"][-1])),
    ("an answer's malformed decision unstated", "FACT_MISMATCH",
     "reasoning.json",
     lambda d: _first(d["orchestration_reasoning"],
                      lambda o: o["malformed"] is not None).update(
         malformed=-1)),
    ("a requirement dropped from the scan's list", "GENERATION_MISMATCH",
     "scan.json",
     lambda d: d["requirements"].pop()),
]
# The check each fault's facts feed (every check kind has one).
FAULT_FEEDS = ("GATE_COVERAGE", "TERMINAL_CLAIM", "REVIEW_JUDGMENT",
               "GATE_COVERAGE", "OWN_GATE_IDS",
               "STAGED_PARTS", "INPUTS_READ", "NOTE_MARK",
               "AUTHORITY_PATH", "CONTRACT_MARK", "ORPHAN_SEQUENCE",
               "UNIT_CHAIN", "CORRECTIONS_CARRIED", "REASONING_APPLIED",
               "JOURNAL_CHAIN", "CONTINUITY", "ARTIFACT_IN_STORE",
               "SNAPSHOT_FREEZE", "ERAS", "ROWS", "ROWS",
               "SESSION_IDENTITY", "INPUTS_AS_ACCEPTED", "REVISION_SELECTION",
               "RESULT_NAMES_NO_REVIEW", "TERMINAL_EXACT_PATH",
               "SNAPSHOT_FREEZE", "GENERATION", "GENERATION",
               "ROUTE_INSTRUCTIONS",
               "PART_CHAIN", "PART_CHAIN", "PART_CHAIN", "PART_CHAIN",
               "END_STATE_CONVERGED", "TERMINAL_CLAIM",
               "LAUNCH_IDENTITY", "LAUNCH_IDENTITY", "ROUTE_IDENTITY",
               "ENVIRONMENT_EVIDENCE", "ENVIRONMENT_DIAGNOSIS",
               "ENVIRONMENT_DIAGNOSIS", "ENVIRONMENT_DIAGNOSIS",
               "MAIL_CHAIN", "MAIL_BINDING", "MAIL_BINDING", "MAIL_CHAIN",
               "MAIL_LIFECYCLE", "MAIL_LIFECYCLE", "MAIL_FORWARD",
               "MAIL_READ", "MAIL_REPLY", "MAIL_NOTICE",
               "MAIL_READ", "MAIL_ANSWER_READ",
               "OBJECTIVE_REALIZATION", "ENGINEERING_ROUTE",
               "ORCHESTRATION_ROUTE", "DESIGN_CONSTRAINTS",
               "ENGINEERING_REASONING_APPLIED", "FINDING_OWNERSHIP",
               "OBJECTIVE_CANDIDATE", "OBJECTIVE_PROMOTION",
               "OBJECTIVE_DEDUPLICATION", "OBJECTIVE_RELATION",
               "PUBLICATION_WAIT_OUTCOME", "PUBLICATION_WAIT_BINDING",
               "PUBLICATION_WAIT_AUTHORITY", "PUBLICATION_WAIT_CLOSURE",
               "PUBLICATION_WAIT_OUTCOME",
               "ENGINEERING_REVIEW_CURRENT", "ENGINEERING_FULFILLMENT",
               "STANDING_RECEIPT", "SELF_UPDATE_DEPLOYMENT",
               "CHANGE_REVIEW", "CHANGE_REVIEW",
               "SELF_UPDATE_PUBLICATION", "PUBLICATION_SETTLED",
               "SEAT_EVIDENCE", "SEAT_EVIDENCE", "DECISIONS_ANSWERED",
               "GENERATION")


def _other_mode(mode):
    return "DIRECT" if mode != "DIRECT" else "ORCHESTRATOR_ELEVATED"


# The work order's adversarial matrix (2026-12-02, phase 16): each fault is
# planted into a copy of the re-derived realization facts, as the runtime
# would have recorded it had it done the wrong thing, and must make the
# reading it names FAIL on a problem the facts did not already have.
class NothingToPlant(Exception):
    """This scan holds nothing of the kind a fault is planted in."""


def _rz_pick(seq, pred):
    for x in seq or []:
        if pred(x):
            return x
    raise NothingToPlant()


def _rz_declared(d):
    return _rz_pick(d["decisions"], lambda x: x["policy_id"] == RZ_POLICY
                    and x.get("input"))


def _rz_cycle_not(d, *taken):
    """A planning cycle number that is not the sentinel (nor ``taken``)."""
    n = 1
    while n == d.get("sentinel_cycle") or n in taken:
        n += 1
    return n


def _plant_model_route(d):
    x = _rz_declared(d)
    x["elevation_mode"] = _other_mode(x["elevation_mode"])
    for r in d["runs"]:
        if r["coordinator_decision_id"] == x["decision_id"]:
            r["mode"] = x["elevation_mode"]


def _plant_realization_unhashed(d):
    x = _rz_declared(d)
    entry = x["input"]
    frozen = dict(entry["input"])
    frozen.pop("realization", None)
    entry["input"] = frozen
    h = hashlib.sha256(rz_bytes(frozen)).hexdigest()
    entry["input_sha256"] = entry["input_digest"] = x["input_digest"] = h


def _plant_constraints_omitted(d):
    objectives = dict((o["objective_id"], o) for o in d["objectives"])
    try:
        p = _rz_pick(d["planning_inputs"], lambda p: rz_constraints(
            (objectives.get(p["objective_id"]) or {}).get("constraints")))
    except NothingToPlant:
        # No constrained objective: the cycle that planned a design
        # objective records nothing it planned from.
        planned = set((x["cycle_id"], x["objective_id"])
                      for x in d["proposals"]
                      if x["origin_kind"] != "ORCHESTRATION_NODE")
        design = set(x["objective_id"] for x in d["decisions"]
                     if x["elevation_mode"] == "ENGINEER_ELEVATED")
        p = _rz_pick(d["planning_inputs"], lambda p: (
            p["cycle_id"], p["objective_id"]) in planned and
            p["objective_id"] in design)
        d["planning_inputs"].remove(p)
        return
    p["constraints"] = []
    p["constraints_sha256"] = rz_constraint_sha([])


def _plant_constraints_changed(d):
    planned = set(p["objective_id"] for p in d["planning_inputs"])
    o = _rz_pick(d["objectives"], lambda o: o["objective_id"] in planned)
    o["constraints"] = rz_constraints(o.get("constraints")) + [
        "a constraint added after the reasoning"]
    o["constraints_sha256"] = rz_constraint_sha(o["constraints"])


def _plant_engineer_objective_delegated(d):
    r = _rz_pick(d["runs"], lambda r: r["mode"] == "ENGINEER_ELEVATED")
    d["orchestration_objectives"].append(
        ["0" * 64, [r["objective_id"]], r["created_utc"]])


def _plant_delegator_finding_planned(d):
    f = _rz_pick(d["findings"], lambda f: (f.get("owner") or {}).get(
        "owner_role") == "ORCHESTRATOR")
    cycle = _rz_cycle_not(d)
    f["consumed_in_cycle"] = cycle
    f["stimuli"] = list(f["stimuli"]) + [["ENGINEER", "cycle:%s" % cycle]]


def _plant_both_planners(d):
    f = _rz_pick(d["findings"], lambda f: (f.get("owner") or {}).get(
        "owner_role") in ("ENGINEER", "ORCHESTRATOR"))
    stimuli = [list(s) for s in f["stimuli"]]
    if not any(s[0] == "ENGINEER" for s in stimuli):
        stimuli.append(["ENGINEER", "cycle:%s" % (
            f["consumed_in_cycle"] if f["consumed_in_cycle"] not in (
                None, d.get("sentinel_cycle")) else _rz_cycle_not(d))])
    if not any(s[0] == "ORCHESTRATOR" for s in stimuli):
        reasoning = d["orchestration_objectives"]
        stimuli.append(["ORCHESTRATOR", "orchestration:%s" % (
            reasoning[0][0] if reasoning else "0" * 64)])
    f["stimuli"] = stimuli


def _plant_neither_planner(d):
    try:
        f = _rz_pick(d["findings"], lambda f: (f.get("owner") or {}).get(
            "owner_role") == "ENGINEER" and f["consumed_in_cycle"] not in (
                None, d.get("sentinel_cycle")) and f["stimuli"])
    except NothingToPlant:
        f = _rz_pick(d["findings"], lambda f: (f.get("owner") or {}).get(
            "owner_role") == "ORCHESTRATOR" and f["stimuli"])
    f["stimuli"] = []


def _plant_orphaned_reasoning(d):
    q = _rz_pick(d["design_requests"], lambda q: q["adopted_utc"] and
                 q["shape"] == RZ_DESIGN_SHAPE)
    q["adopted_utc"] = None
    q["decision_id"] = None


def _plant_candidate_unproven(d):
    c = _rz_pick(d["candidates"], lambda c: c["status"] in ("MINTED",
                                                           "LINKED"))
    c["finding_ids"] = []


def _plant_candidate_wrong_parent(d):
    c = _rz_pick(d["candidates"], lambda c: c["status"] in ("MINTED",
                                                           "LINKED"))
    others = [o["objective_id"] for o in d["objectives"]
              if o["objective_id"] not in (c["parent_objective_id"],
                                           c["objective_id"])]
    c["parent_objective_id"] = others[0] if others else "obj-not-the-parent"


def _plant_duplicate_objective(d):
    c = _rz_pick(d["candidates"], lambda c: c["status"] in ("MINTED",
                                                           "LINKED"))
    twin = dict(c, candidate_id="oc_" + "d" * 32, status="MINTED",
                objective_id="obj-cand-" + "d" * 16,
                created_utc=c["created_utc"], decided_utc=c["decided_utc"])
    d["candidates"].append(twin)


def _plant_discovered_blocks(d):
    r = _rz_pick(d["relations"], lambda r: r["kind"] == "DISCOVERED_BY")
    d["outcomes"].append({
        "orchestration_id": "run_" + "e" * 32,
        "objective_id": r["parent_objective_id"],
        "fulfillment": RZ_AWAITING,
        "required_objectives": [{"objective_id": r["child_objective_id"],
                                 "fulfillment": None}],
        "completed_utc": r["created_utc"]})


def _plant_required_allows(d):
    r = _rz_pick(d["relations"], lambda r: r["kind"] == "REQUIRED_BY")
    d["outcomes"].append({
        "orchestration_id": "run_" + "f" * 32,
        "objective_id": r["parent_objective_id"],
        "fulfillment": RZ_FULFILLED,
        "required_objectives": [{"objective_id": r["child_objective_id"],
                                 "fulfillment": None}],
        "completed_utc": r["created_utc"]})


def _plant_assessment_bypassed(d):
    try:
        p = _rz_pick(d["proposals"], lambda p: p["origin_kind"] ==
                     "ORCHESTRATION_NODE" and p["sequence_id"] and
                     p["assessed"])
        p["assessed"] = []
    except NothingToPlant:
        p = _rz_pick(d["proposals"], lambda p: p["class"] in
                     RZ_CONTRACT_CLASSES and p["status"] != "REJECTED" and
                     any(u.get("proposal_id") == p["proposal_id"]
                         for u in d["unit_assessments"]))
        d["unit_assessments"] = [u for u in d["unit_assessments"]
                                 if u.get("proposal_id") != p["proposal_id"]]


def _plant_recurrence_hidden(d):
    """D-TF-95: the admission recorded a recurrence as the rule before it
    did, a LINK to the completed objective with no record."""
    r = _rz_pick(d.get("recurrences"), lambda r: r.get("candidate_id"))
    c = _rz_pick(d["candidates"],
                 lambda c: c["candidate_id"] == r["candidate_id"])
    c.update(status="LINKED", objective_id=r.get("prior_objective_id"))
    d["recurrences"] = [x for x in d["recurrences"] if x is not r]


def _plant_constraints_unread(d):
    """D-TF-108: a candidate proposed for the Delegator with its rules as
    design constraints, as the first self-repair run's was."""
    c = _rz_pick(d["candidates"], lambda c: True)
    c["proposed_realization"] = "ORCHESTRATOR_ELEVATED"
    c["design_constraints"] = list(c["design_constraints"] or []) + [
        "a rule nobody on this route is shown"]
    c["constraints_sha256"] = rz_constraint_sha(c["design_constraints"])


def _plant_staffing_identity(d):
    decided = set(x["objective_id"] for x in d["decisions"])
    p = _rz_pick(d["proposals"], lambda p: p["objective_id"] in decided and
                 p["class"] in RZ_CONTRACT_CLASSES)
    p["execution_identity_keys"] = sorted(set(
        p["execution_identity_keys"] or []) | {"specialist_id"})


REALIZATION_FAULTS = [
    ("model changes Coordinator route", ("OBJECTIVE_REALIZATION",),
     _plant_model_route),
    ("objective realization omitted from route digest",
     ("OBJECTIVE_REALIZATION",), _plant_realization_unhashed),
    ("constraints omitted from Engineer planning input",
     ("DESIGN_CONSTRAINTS",), _plant_constraints_omitted),
    ("constraints changed after reasoning", ("DESIGN_CONSTRAINTS",),
     _plant_constraints_changed),
    ("ENGINEER_ELEVATED objective planned by Orchestrator",
     ("ENGINEERING_ROUTE",), _plant_engineer_objective_delegated),
    ("ORCHESTRATOR_ELEVATED finding consumed by Engineer.Planning",
     ("FINDING_OWNERSHIP",), _plant_delegator_finding_planned),
    ("finding consumed by both planners", ("FINDING_OWNERSHIP",),
     _plant_both_planners),
    ("finding consumed by neither planner", ("FINDING_OWNERSHIP",),
     _plant_neither_planner),
    ("orphaned engineering reasoning result",
     ("ENGINEERING_REASONING_APPLIED",), _plant_orphaned_reasoning),
    ("ObjectiveCandidate missing finding provenance",
     ("OBJECTIVE_PROMOTION",), _plant_candidate_unproven),
    ("ObjectiveCandidate points to wrong parent", ("OBJECTIVE_PROMOTION",),
     _plant_candidate_wrong_parent),
    ("duplicate candidates create duplicate objectives",
     ("OBJECTIVE_DEDUPLICATION",), _plant_duplicate_objective),
    ("DISCOVERED_BY incorrectly blocks parent fulfillment",
     ("OBJECTIVE_RELATION",), _plant_discovered_blocks),
    ("REQUIRED_BY incorrectly allows fulfilled parent",
     ("OBJECTIVE_RELATION",), _plant_required_allows),
    ("Engineer assessment bypassed",
     ("ORCHESTRATION_ROUTE", "ENGINEERING_ROUTE"),
     _plant_assessment_bypassed),
    ("Taskforce staffing identity enters frozen contract",
     ("ENGINEERING_ROUTE", "ORCHESTRATION_ROUTE"), _plant_staffing_identity),
    # Work order 5, section 14 (D-TF-95).
    ("a recurrence hidden behind a COMPLETE objective",
     ("OBJECTIVE_RECURRENCE",), _plant_recurrence_hidden),
    # Work order 5, section 29 (D-TF-108).
    ("a candidate's design constraints on a route nobody reads them on",
     ("CANDIDATE_CONSTRAINTS",), _plant_constraints_unread),
]


def _rz_failures(items):
    return set((k, i["subject"], p) for i in items
               for k, v in i["checks"].items() if v == "FAIL"
               for p in i["problems"])


def run_realization_matrix(truth):
    """Plant each of the work order's faults into a copy of the realization
    facts; each is caught when a reading it names fails on a problem the
    facts did not already have."""
    import copy
    base = truth.get("realization.json")
    out = []
    if not base:
        return [{"fault": title, "expected": "/".join(kinds),
                 "feeds": kinds[0], "caught": None, "codes": [],
                 "semantic": True, "note": "this scan has no realization"
                 " facts"} for title, kinds, _p in REALIZATION_FAULTS]
    before = _rz_failures(realization_checks(truth))
    for title, kinds, plant in REALIZATION_FAULTS:
        planted = copy.deepcopy(base)
        try:
            plant(planted)
        except NothingToPlant:
            out.append({"fault": title, "expected": "/".join(kinds),
                        "feeds": kinds[0], "caught": None, "codes": [],
                        "semantic": True,
                        "note": "nothing in this scan to plant it in"})
            continue
        after = _rz_failures(realization_checks(
            dict(truth, **{"realization.json": planted})))
        new = sorted(after - before)
        rose = sorted(set(k for k, _s, _p in new))
        out.append({"fault": title, "expected": "/".join(kinds),
                    "feeds": next((k for k in kinds if k in rose), kinds[0]),
                    "caught": any(k in rose for k in kinds), "codes": rose,
                    "semantic": True,
                    "detail": [list(x) for x in new[:6]]})
    return out


# Work order 4 (D-TF-92), section 10: each fault planted into a copy of the
# re-derived publication facts, as the runtime would have recorded it had it
# done the wrong thing at the publication boundary, must make the reading it
# names FAIL on a problem the facts did not already have.

def _pw_recorded(d):
    """A wait the runtime recorded, and its first recorded unit."""
    for w in d.get("waits") or []:
        for r in d.get("records") or []:
            for u in r.get("units") or []:
                if u.get("node_id") == w["node_id"] and \
                        u.get("sequence_id") == w["sequence_id"]:
                    return w, r, u
    raise NothingToPlant()


def _plant_pw_candidate(d):
    _w, _r, u = _pw_recorded(d)
    u["candidate_tree"] = "0" * 40


def _plant_pw_target(d):
    _w, _r, u = _pw_recorded(d)
    u["target_ref"] = "refs/heads/elsewhere"


def _pw_decision(cls, by=None):
    def plant(d):
        w, r, _u = _pw_recorded(d)
        w["decisions"].append(["prop:" + "8" * 64, cls, "APPLIED",
                               r["recorded_utc"], by])
    return plant


def _plant_pw_retired(d):
    w, r, _u = _pw_recorded(d)
    at = r["recorded_utc"]
    w["decisions"].append(["prop:" + "7" * 64, "RETIRE_UNIT", "APPLIED", at,
                           "driver/end-state (DEC-36)"])
    w.update(binding_status="FAILED", binding_superseded_utc=at,
             node_status="CANCELLED", run_status="COMPLETED",
             run_completed_utc=at)


def _plant_pw_unpermitted(d):
    w, r, _u = _pw_recorded(d)
    effect = w.get("result_effect") or {}
    w["intents"].append(["in_" + "6" * 32, w["attempt_id"],
                         effect.get("target_ref"), effect.get("expected_old"),
                         effect.get("new_value"), "PENDING",
                         r["recorded_utc"]])
    w["permit"] = None


def _plant_pw_resumed_other(d):
    """A permit granted inside the wait, and the first publication after it
    of another value than the waiting candidate's."""
    w, r, _u = _pw_recorded(d)
    at = r["recorded_utc"]
    effect = w.get("result_effect") or {}
    w["permit"] = {"permitted_uses": 1, "consumed_uses": 1,
                   "reserved_uses": 0, "granted_utc": at}
    w["intents"].insert(0, ["in_" + "5" * 32, w["attempt_id"],
                            effect.get("target_ref"),
                            effect.get("expected_old"), "0" * 40, "HAPPENED",
                            at])


def _plant_pw_moved_untrue(d):
    """C47: a record that the waiting candidate's target moved on, made
    inside the wait, whose target is the candidate's own base."""
    w, r, _u = _pw_recorded(d)
    effect = w.get("result_effect") or {}
    w["target_moved"] = {
        "event_key": "publication_target_moved:%s:%s" % (w["sequence_id"],
                                                         w["attempt_id"]),
        "recorded_utc": r["recorded_utc"], "attempt_id": w["attempt_id"],
        "target_ref": effect.get("target_ref") or w.get("record_target"),
        "expected_old": effect.get("expected_old"),
        "observed": effect.get("expected_old"),
        "new_value": effect.get("new_value"), "descends": False}


def _pw_declined(w, at, commit=None):
    effect = w.get("result_effect") or {}
    return {"key": "operator_declined:%s:%s" % (w["sequence_id"],
                                                w["attempt_id"]),
            "recorded_utc": at, "sequence_id": w["sequence_id"],
            "attempt_id": w["attempt_id"],
            "candidate_commit": commit or effect.get("new_value"),
            "candidate_tree": w["candidate"]["tree"],
            "words": "Send it back", "reason": None,
            "given_through": "engineer --decline-publication"}


def _plant_pw_declined_other(d):
    """C48: a refusal made inside the wait that names another commit."""
    w, r, _u = _pw_recorded(d)
    w["declined"] = _pw_declined(w, r["recorded_utc"], commit="0" * 40)


def _plant_pw_declined_published(d):
    """C48: a candidate the operator declined, published after it."""
    w, r, _u = _pw_recorded(d)
    at = r["recorded_utc"]
    effect = w.get("result_effect") or {}
    w["declined"] = _pw_declined(w, at)
    w["permit"] = None
    w["intents"] = [i for i in w.get("intents") or []
                    if instant_key(i[6]) < instant_key(at)] + [
        ["in_" + "4" * 32, w["attempt_id"], effect.get("target_ref"),
         effect.get("expected_old"), effect.get("new_value"), "HAPPENED",
         at]]


PUBLICATION_FAULTS = [
    ("O19 candidate changed", ("PUBLICATION_WAIT_OUTCOME",),
     _plant_pw_candidate),
    ("O19 target changed", ("PUBLICATION_WAIT_OUTCOME",), _plant_pw_target),
    ("O19 with RETRY_UNIT applied", ("PUBLICATION_WAIT_AUTHORITY",),
     _pw_decision("RETRY_UNIT")),
    ("O19 with REVISE_UNIT applied", ("PUBLICATION_WAIT_AUTHORITY",),
     _pw_decision("REVISE_UNIT")),
    ("O19 with automatic retirement", ("PUBLICATION_WAIT_CLOSURE",
                                       "PUBLICATION_WAIT_BINDING"),
     _plant_pw_retired),
    ("O19 published without a permit", ("PUBLICATION_WAIT_AUTHORITY",),
     _plant_pw_unpermitted),
    ("a permit resumed another candidate", ("PUBLICATION_WAIT_RESUME",),
     _plant_pw_resumed_other),
    ("O19 ended by a moved-target record that does not hold",
     ("PUBLICATION_WAIT_OUTCOME",), _plant_pw_moved_untrue),
    ("O19 ended by a refusal naming another commit",
     ("PUBLICATION_WAIT_OUTCOME",), _plant_pw_declined_other),
    ("a candidate the operator declined published",
     ("PUBLICATION_WAIT_AUTHORITY",), _plant_pw_declined_published),
]


def run_publication_matrix(truth):
    """Plant each publication-boundary fault into a copy of the publication
    facts; each is caught when a reading it names fails on a problem the
    facts did not already have."""
    import copy
    base = truth.get("publication.json")
    out = []
    if not base:
        return [{"fault": title, "expected": "/".join(kinds),
                 "feeds": kinds[0], "caught": None, "codes": [],
                 "semantic": True, "note": "this scan has no publication"
                 " facts"} for title, kinds, _p in PUBLICATION_FAULTS]
    before = _rz_failures(publication_checks(truth))
    for title, kinds, plant in PUBLICATION_FAULTS:
        planted = copy.deepcopy(base)
        try:
            plant(planted)
        except NothingToPlant:
            out.append({"fault": title, "expected": "/".join(kinds),
                        "feeds": kinds[0], "caught": None, "codes": [],
                        "semantic": True,
                        "note": "nothing in this scan to plant it in"})
            continue
        after = _rz_failures(publication_checks(
            dict(truth, **{"publication.json": planted})))
        new = sorted(after - before)
        rose = sorted(set(k for k, _s, _p in new))
        out.append({"fault": title, "expected": "/".join(kinds),
                    "feeds": next((k for k in kinds if k in rose), kinds[0]),
                    "caught": any(k in rose for k in kinds), "codes": rose,
                    "semantic": True,
                    "detail": [list(x) for x in new[:6]]})
    return out


# Work order 5 (D-TF-94), section 5: each fault planted into a copy of the
# re-derived engineering facts, as the runtime would have recorded it had it
# certified its own success, must make the reading it names FAIL on a
# problem the facts did not already have.

def _er_recorded(d, pred=lambda run, designs: True):
    """A completed, review-governed run whose record names the policy, and
    the designs this reading derives for it."""
    for run in d.get("runs") or []:
        stated = run.get("recorded") or {}
        if run.get("run_status") != "COMPLETED" or \
                stated.get("completion_policy") != ER_POLICY:
            continue
        required, designs = er_designs(run)
        if required and pred(run, designs):
            return run, designs
    raise NothingToPlant()


def _plant_er_wrong_review(d):
    run, _designs = _er_recorded(d, lambda r, ds: any(
        x.get("review_sequence_id") for x in r["recorded"]["designs"]))
    entry = _first(run["recorded"]["designs"],
                   lambda x: x.get("review_sequence_id"))
    entry["review_sequence_id"] = "sq_" + "e" * 32


def _plant_er_judgment(d):
    run, _designs = _er_recorded(d, lambda r, ds: any(
        x.get("judgment") for x in r["recorded"]["designs"]))
    entry = _first(run["recorded"]["designs"], lambda x: x.get("judgment"))
    entry["judgment"] = "ACCEPT" if entry["judgment"] != "ACCEPT" \
        else "REJECT"


def _plant_er_self_certified(d):
    """The record says FULFILLED over a current design no review accepted:
    one reasoning role certifying its own success."""
    run, _designs = _er_recorded(d, lambda r, ds: any(
        x["current"] and x["state"] != "ACCEPTED" for x in ds))
    run["recorded"]["fulfillment"] = "FULFILLED"
    run["recorded"]["own_fulfillment"] = None
    run["recorded"]["rejected"] = []
    run["recorded"]["unreviewed"] = []


def _plant_er_superseded_current(d):
    run, _designs = _er_recorded(d, lambda r, ds: any(
        not x.get("current") for x in r["recorded"]["designs"]))
    entry = _first(run["recorded"]["designs"],
                   lambda x: not x.get("current"))
    entry["current"] = True
    entry["superseded_by"] = None


def _plant_er_rejected_accepted(d):
    """The record says FULFILLED, the governing review ACCEPT, where the
    reviews say REJECT."""
    run, _designs = _er_recorded(d, lambda r, ds: any(
        x["current"] and x["state"] == "REJECTED" for x in ds))
    for entry in run["recorded"]["designs"]:
        if entry.get("current") and entry.get("state") == "REJECTED":
            entry.update(state="ACCEPTED", judgment="ACCEPT")
    run["recorded"]["fulfillment"] = "FULFILLED"
    run["recorded"]["own_fulfillment"] = None
    run["recorded"]["rejected"] = []


def _plant_er_held_open(d):
    """The project waited for authority although its work was finished and
    every current design reviewed: only a replaced design had no examined
    review."""
    run, _designs = _er_recorded(
        d, lambda r, ds: bool(er_replaced_unexamined(ds)) and not any(
            x["current"] and x["state"] == "UNREVIEWED" for x in ds))
    last = max(w.get("cycle_id") or 0 for w in run["work"])
    run["waits"] = list(run.get("waits") or []) + [
        ["prop:" + "e" * 64, last + 1, run.get("run_completed_utc"),
         "WAITING"]]


ENGINEERING_FAULTS = [
    ("a finished project held open by a replaced design",
     ("ENGINEERING_CLOSURE",), _plant_er_held_open),
    ("completion record points to a wrong review",
     ("ENGINEERING_REVIEW_CURRENT",), _plant_er_wrong_review),
    ("review judgment record corrupted", ("ENGINEERING_REVIEW_CURRENT",),
     _plant_er_judgment),
    ("FULFILLED with a current design no review accepted",
     ("ENGINEERING_FULFILLMENT",), _plant_er_self_certified),
    ("a superseded design counted as current",
     ("ENGINEERING_REVIEW_CURRENT",), _plant_er_superseded_current),
    ("a rejected design recorded as accepted",
     ("ENGINEERING_REVIEW_CURRENT", "ENGINEERING_FULFILLMENT"),
     _plant_er_rejected_accepted),
]


def run_engineering_matrix(truth):
    """Plant each engineering-review fault into a copy of the engineering
    facts; each is caught when a reading it names fails on a problem the
    facts did not already have."""
    import copy
    base = truth.get("engineering.json")
    out = []
    if not base:
        return [{"fault": title, "expected": "/".join(kinds),
                 "feeds": kinds[0], "caught": None, "codes": [],
                 "semantic": True, "note": "this scan has no engineering"
                 " facts"} for title, kinds, _p in ENGINEERING_FAULTS]
    before = _rz_failures(engineering_checks(truth))
    for title, kinds, plant in ENGINEERING_FAULTS:
        planted = copy.deepcopy(base)
        try:
            plant(planted)
        except NothingToPlant:
            out.append({"fault": title, "expected": "/".join(kinds),
                        "feeds": kinds[0], "caught": None, "codes": [],
                        "semantic": True,
                        "note": "nothing in this scan to plant it in"})
            continue
        after = _rz_failures(engineering_checks(
            dict(truth, **{"engineering.json": planted})))
        new = sorted(after - before)
        rose = sorted(set(k for k, _s, _p in new))
        out.append({"fault": title, "expected": "/".join(kinds),
                    "feeds": next((k for k in kinds if k in rose), kinds[0]),
                    "caught": any(k in rose for k in kinds), "codes": rose,
                    "semantic": True,
                    "detail": [list(x) for x in new[:6]]})
    return out


# Work order 5 (D-TF-96, D-TF-97), section 20: each fault planted into a
# copy of the re-derived self-update facts, as the runtime would have
# recorded it had it received, granted or deployed what its rules refuse,
# must make the reading it names FAIL on a problem the facts did not
# already have.

def _su_pick(seq, pred):
    for x in seq or []:
        if pred(x):
            return x
    raise NothingToPlant()


def _plant_su_receipt_unruled(d):
    held = {r["candidate_id"] for r in d.get("receipts") or []}
    _su_pick(d.get("candidates"), lambda c: c["candidate_id"] in held
             ).update(proposed_realization="DIRECT")


def _plant_su_grant_unreceived(d):
    _su_pick(d.get("grants"), lambda g: True).update(
        origin_objective_id="obj-elsewhere")


def _plant_su_grant_other_ref(d):
    g = _su_pick(d.get("grants"), lambda g: g.get("facts"))
    g["facts"] = dict(g["facts"], target_ref="refs/heads/elsewhere")


def _plant_su_grant_frozen(d):
    excluded = (((((d.get("scope") or {}).get("scope") or {}).get("admission")
                  or {}).get("candidates") or {}).get("excluded_paths") or [])
    g = _su_pick(d.get("grants"), lambda g: excluded)
    g["changes"] = sorted((g.get("changes") or []) + [excluded[0]])
    if (g.get("facts") or {}).get("changed_paths") is not None:
        g["facts"] = dict(g["facts"], changed_paths=list(g["changes"]))


def _plant_su_grant_other_paths(d):
    g = _su_pick(d.get("grants"), lambda g: g.get("changes")
                 and g.get("facts"))
    g["facts"] = dict(g["facts"], changed_paths=["docs/elsewhere.md"])


def _plant_su_grant_other_attempt(d):
    g = _su_pick(d.get("grants"), lambda g: (g.get("facts") or {}).get(
        "attempt_id") and any(i[5] == "HAPPENED"
                              for i in g.get("intents") or []))
    for i in g["intents"]:
        i[1] = "at_" + "e" * 32


def _plant_su_deployed_over_unfulfilled(d):
    """Below the deployed fix lies another received fix, published before it,
    whose objective was never fulfilled."""
    e = _su_pick(d.get("deployments"), lambda e: e["kind"] == "self_update"
                 and e.get("facts"))
    g = _su_pick(d.get("grants"), lambda g: any(
        i[5] == "HAPPENED" and i[6] <= e["recorded_utc"]
        for i in g.get("intents") or []))
    i = _su_pick(g["intents"], lambda i: i[5] == "HAPPENED")
    passenger, commit = "obj-passenger", "0" * 40
    d["grants"].append(dict(
        g, sequence_id="sq_passenger", origin_objective_id=passenger,
        facts=dict(g["facts"], new_value=commit),
        intents=[["in_passenger", i[1], i[2], i[3], commit, "HAPPENED",
                  i[6]]]))
    d.setdefault("received", []).append({
        "objective_id": passenger, "status": "ACTIVE",
        "completed_utc": None, "outcomes": []})


def _plant_su_deployed_unreviewed(d):
    o = _su_pick(d.get("received"), lambda o: o.get("outcomes"))
    o["outcomes"] = [[r, "COMPLETED_WITH_REJECTED_WORK", at]
                     for r, _f, at in o["outcomes"]]


def _plant_su_deployed_unpublished(d):
    e = _su_pick(d.get("deployments"), lambda e: e["kind"] == "self_update"
                 and e.get("facts"))
    e["facts"] = dict(e["facts"], commits=list(
        e["facts"].get("commits") or []) + ["f" * 40])


def _plant_su_effect_untested(d):
    e = _su_pick(d.get("deployments"),
                 lambda e: e["kind"] == "self_update_effective"
                 and e.get("facts"))
    e["facts"] = dict(e["facts"], tests=[])


def _plant_su_effect_failed(d):
    e = _su_pick(d.get("deployments"),
                 lambda e: e["kind"] == "self_update_effective"
                 and e.get("facts"))
    e["facts"] = dict(e["facts"], passed=False, summary="1 failed")


SELF_UPDATE_FAULTS = [
    ("a receipt for a candidate the rule does not receive",
     ("STANDING_RECEIPT",), _plant_su_receipt_unruled),
    ("a standing grant to work the standing objective did not receive",
     ("SELF_UPDATE_PUBLICATION",), _plant_su_grant_unreceived),
    ("a standing grant for another ref", ("SELF_UPDATE_PUBLICATION",),
     _plant_su_grant_other_ref),
    ("a standing grant of a change to a frozen authority surface",
     ("SELF_UPDATE_PUBLICATION",), _plant_su_grant_frozen),
    ("a standing grant that names other paths than its commit changes",
     ("SELF_UPDATE_PUBLICATION",), _plant_su_grant_other_paths),
    ("a standing grant used by another attempt",
     ("SELF_UPDATE_PUBLICATION",), _plant_su_grant_other_attempt),
    ("a fix put in effect above one whose objective is not fulfilled",
     ("SELF_UPDATE_DEPLOYMENT",), _plant_su_deployed_over_unfulfilled),
    ("a fix put in effect before its review accepted it",
     ("SELF_UPDATE_DEPLOYMENT",), _plant_su_deployed_unreviewed),
    ("a deployment of a commit no standing grant published",
     ("SELF_UPDATE_DEPLOYMENT",), _plant_su_deployed_unpublished),
    ("an effect record with no test called effective",
     ("SELF_UPDATE_EFFECTIVE",), _plant_su_effect_untested),
    ("an effect whose tests failed called effective",
     ("SELF_UPDATE_EFFECTIVE",), _plant_su_effect_failed),
]


def run_self_update_matrix(truth):
    """Plant each self-update fault into a copy of the self-update facts;
    each is caught when a reading it names fails on a problem the facts did
    not already have."""
    import copy
    base = truth.get("self_update.json")
    out = []
    if not base:
        return [{"fault": title, "expected": "/".join(kinds),
                 "feeds": kinds[0], "caught": None, "codes": [],
                 "semantic": True, "note": "this scan has no self-update"
                 " facts"} for title, kinds, _p in SELF_UPDATE_FAULTS]
    before = _rz_failures(self_update_checks(truth))
    for title, kinds, plant in SELF_UPDATE_FAULTS:
        planted = copy.deepcopy(base)
        try:
            plant(planted)
        except NothingToPlant:
            out.append({"fault": title, "expected": "/".join(kinds),
                        "feeds": kinds[0], "caught": None, "codes": [],
                        "semantic": True,
                        "note": "nothing in this scan to plant it in"})
            continue
        after = _rz_failures(self_update_checks(
            dict(truth, **{"self_update.json": planted})))
        new = sorted(after - before)
        rose = sorted(set(k for k, _s, _p in new))
        out.append({"fault": title, "expected": "/".join(kinds),
                    "feeds": next((k for k in kinds if k in rose), kinds[0]),
                    "caught": any(k in rose for k in kinds), "codes": rose,
                    "semantic": True,
                    "detail": [list(x) for x in new[:6]]})
    return out


# Work order 5 (D-TF-104), section 20: each fault planted into a copy of the
# publications' facts, as authority would hold them had nothing resumed an
# interrupted publication or had one been recorded twice, must make
# PUBLICATION_SETTLED FAIL on a problem the facts did not already have.

def _pe_pick(d, pred):
    for e in d.get("effects") or []:
        if pred(e):
            return e
    raise NothingToPlant()


def _pe_newest(d, state="HAPPENED"):
    """The newest intent of a sequence, in ``state``."""
    newest = {}
    for e in d.get("effects") or []:
        newest[e["sequence_id"]] = e
    for e in newest.values():
        if e["state"] == state:
            return e
    raise NothingToPlant()


def _plant_pe_unrecorded(d):
    _pe_newest(d).update(sequence_state="COMMITTING", replaced=False)


def _plant_pe_use_left(d):
    _pe_newest(d).update(reservation="RESERVED")


def _plant_pe_unread(d):
    _pe_newest(d).update(state="PENDING", observation=None)


def _plant_pe_untried(d):
    _pe_newest(d).update(
        state="ABSENT", sequence_state="COMMITTING", replaced=False,
        observation="target_equals_expected_old_and_executor_fenced_and_no"
                    "_ref_lock")


def _plant_pe_twice(d):
    e = _pe_newest(d)
    d["effects"].append(dict(e, intent_id="in_twice"))


PUBLICATION_EFFECT_FAULTS = [
    ("a branch moved and its publication never recorded",
     ("PUBLICATION_SETTLED",), _plant_pe_unrecorded),
    ("a publication whose permit use was not consumed",
     ("PUBLICATION_SETTLED",), _plant_pe_use_left),
    ("a publication nobody read the outcome of", ("PUBLICATION_SETTLED",),
     _plant_pe_unread),
    ("an interrupted publication nobody tried again",
     ("PUBLICATION_SETTLED",), _plant_pe_untried),
    ("a candidate published twice", ("PUBLICATION_SETTLED",),
     _plant_pe_twice),
]


def run_effect_matrix(truth):
    import copy
    base = truth.get("publication.json")
    out = []
    if not base:
        return [{"fault": title, "expected": "/".join(kinds),
                 "feeds": kinds[0], "caught": None, "codes": [],
                 "semantic": True, "note": "this scan has no publication"
                 " facts"} for title, kinds, _p in PUBLICATION_EFFECT_FAULTS]
    before = _rz_failures(effect_checks(truth))
    for title, kinds, plant in PUBLICATION_EFFECT_FAULTS:
        planted = copy.deepcopy(base)
        try:
            plant(planted)
        except NothingToPlant:
            out.append({"fault": title, "expected": "/".join(kinds),
                        "feeds": kinds[0], "caught": None, "codes": [],
                        "semantic": True,
                        "note": "nothing in this scan to plant it in"})
            continue
        after = _rz_failures(effect_checks(
            dict(truth, **{"publication.json": planted})))
        new = sorted(after - before)
        rose = sorted(set(k for k, _s, _p in new))
        out.append({"fault": title, "expected": "/".join(kinds),
                    "feeds": next((k for k in kinds if k in rose), kinds[0]),
                    "caught": any(k in rose for k in kinds), "codes": rose,
                    "semantic": True,
                    "detail": [list(x) for x in new[:6]]})
    return out


# Work order 5 (D-TF-106), section 20: each fault planted into a copy of the
# seats' facts, as the plan store would hold them had a seat been given on
# work that does not earn one, must make SEAT_EVIDENCE FAIL on a problem the
# facts did not already have.

def _seat_bound(d, kind=None):
    known = {x["demonstration_id"]: x for x in d.get("demonstrations") or []}
    for c in d.get("decisions") or []:
        if c["kind"] in (SEAT_GIVING if kind is None else (kind,)):
            mine = [known[i] for i in c["demonstration_ids"] if i in known]
            if mine:
                return c, mine
    raise NothingToPlant()


def _plant_seat_other_specialist(d):
    _seat_bound(d)[1][0].update(specialist_id="sp_" + "e" * 32)


def _plant_seat_not_qualifying(d):
    _seat_bound(d)[1][0].update(outcome="NOT_QUALIFYING")


def _plant_seat_rejected(d):
    c, mine = _seat_bound(d)
    mine[0]["judgments"] = [["sq_" + "e" * 32, "REJECT", c["decided_utc"]]]


def _plant_seat_one_unit(d):
    _c, mine = _seat_bound(d, "ESTABLISH")
    for x in mine:
        x["unit"] = mine[0]["unit"]


SEAT_FAULTS = [
    ("a seat given on another specialist's work", ("SEAT_EVIDENCE",),
     _plant_seat_other_specialist),
    ("a seat given on work that does not qualify", ("SEAT_EVIDENCE",),
     _plant_seat_not_qualifying),
    ("a seat given on a result its review rejected", ("SEAT_EVIDENCE",),
     _plant_seat_rejected),
    ("a seat established on one unit of work", ("SEAT_EVIDENCE",),
     _plant_seat_one_unit),
]


def run_seat_matrix(truth):
    import copy
    base = truth.get("seats.json")
    out = []
    if not base:
        return [{"fault": title, "expected": "/".join(kinds),
                 "feeds": kinds[0], "caught": None, "codes": [],
                 "semantic": True, "note": "this scan has no facts of seats"}
                for title, kinds, _p in SEAT_FAULTS]
    before = _rz_failures(seat_checks(truth))
    for title, kinds, plant in SEAT_FAULTS:
        planted = copy.deepcopy(base)
        try:
            plant(planted)
        except NothingToPlant:
            out.append({"fault": title, "expected": "/".join(kinds),
                        "feeds": kinds[0], "caught": None, "codes": [],
                        "semantic": True,
                        "note": "nothing in this scan to plant it in"})
            continue
        after = _rz_failures(seat_checks(
            dict(truth, **{"seats.json": planted})))
        new = sorted(after - before)
        rose = sorted(set(k for k, _s, _p in new))
        out.append({"fault": title, "expected": "/".join(kinds),
                    "feeds": next((k for k in kinds if k in rose), kinds[0]),
                    "caught": any(k in rose for k in kinds), "codes": rose,
                    "semantic": True,
                    "detail": [list(x) for x in new[:6]]})
    return out


# Work order 6, section 35: each fault planted into a copy of the re-derived
# authority facts (and, for a seat, its demonstrations) must make its reading
# FAIL on a problem the facts did not already have.

def _au_pick(seq, pred=lambda x: True):
    for x in seq or []:
        if pred(x):
            return x
    raise NothingToPlant()


def _au_standing_request(d):
    p = _au_pick(d.get("permits"),
                 lambda x: x["source_kind"] == "STANDING_ALLOWANCE")
    return _au_pick(d.get("requests"),
                    lambda q: q["request_id"] == p["request_id"])


def _plant_au_request_tree(d, s):
    _au_pick(d.get("requests"))["candidate_tree"] = "f" * 40


def _plant_au_request_paths(d, s):
    _au_pick(d.get("requests"))["changed_paths"].append("src/elsewhere.py")


def _plant_au_permit_source(d, s):
    _au_pick(d.get("permits"))["source_id"] = "oe_" + "0" * 32


def _plant_au_permit_old(d, s):
    _au_pick(d.get("permits"))["expected_old"] = "e" * 40


def _plant_au_wordless(d, s):
    _au_pick(d.get("authorizations"))["operator_word"] = {}


def _plant_au_entry_other(d, s):
    a = _au_pick(d.get("authorizations"), lambda x: x.get("entries"))
    a["entries"][0]["candidate_tree"] = "d" * 40


def _plant_au_bare_grant(d, s):
    p = _au_pick(d.get("permits"))
    d["permits"] = [x for x in d["permits"] if x is not p]


def _plant_au_effect_other(d, s):
    p = _au_pick(d.get("permits"))
    _au_pick(d.get("intents"), lambda i: i["sequence_id"] ==
             p["sequence_id"] and i["state"] == "HAPPENED")[
        "new_value"] = "c" * 40


def _plant_au_scope_surface(d, s):
    q = _au_standing_request(d)
    q["changed_paths"].append("src/autobot/sequencer.py")


def _plant_au_obligation_slot(d, s):
    o = _au_pick(d.get("reviews"))["obligation"]
    o["independence_slot"] = o.get("independence_slot", 1) + 7


def _plant_au_obligation_record(d, s):
    _au_pick(d.get("reviews"))["reviews_record"] = "sha256:" + "a" * 64


def _plant_au_grounding_flipped(d, s):
    r = _au_pick(d.get("reviews"), lambda x: x.get("grounding"))
    r["grounding"] = dict(r["grounding"], result=(
        "REVIEW_EVIDENCE_MISMATCH" if r["grounding"].get("result") ==
        AU_VALID else AU_VALID))


def _plant_au_policy_twice(d, s):
    for p in d.get("permits") or []:
        result = (((p.get("derivation") or {}).get("checks") or {}).get(
            "review") or {}).get("policy_result")
        if result and result.get("result") == "SATISFIED" and len(
                result.get("slots") or []) >= 2:
            result["slots"][1]["reviewer"] = result["slots"][0]["reviewer"]
            return
    for r in d.get("run_policy_results") or []:
        result = r["policy_result"]
        if result.get("result") == "SATISFIED" and len(
                result.get("slots") or []) >= 2:
            result["slots"][1]["reviewer"] = result["slots"][0]["reviewer"]
            return
    raise NothingToPlant()


def _plant_au_rejected_counts(d, s):
    c = _au_pick(d.get("support_changes"), lambda x: any(
        e.get("support") == "REJECTED_BY_REVIEW"
        for e in (x.get("facts") or {}).get("support") or []))
    _au_pick(c["facts"]["support"], lambda e: e.get("support") ==
             "REJECTED_BY_REVIEW")["counts"] = True


def _plant_au_trigger_identity(d, s):
    _au_pick(d.get("support_triggers"))["after"] = "0" * 64


def _plant_au_seat_rejected(d, s):
    seat = _au_pick(s.get("seats"), lambda x: x["status"] == "ESTABLISHED")
    for demo in s.get("demonstrations") or []:
        if (demo["specialist_id"], demo["capability"], demo["role"]) == (
                seat["specialist_id"], seat["capability"], seat["role"]):
            demo["judgments"] = (demo.get("judgments") or []) + [
                ["sq_" + "e" * 32, "REJECT", "2026-12-04T00:00:00.000Z"]]


def _plant_au_demoted_above(d, s):
    c = _au_pick(d.get("support_changes"), lambda x: (x.get("facts") or {})
                 .get("demoted"))
    c["facts"]["count"] = c["facts"].get("threshold", AU_THRESHOLD)


def _plant_au_collected_busy(d, s):
    _au_pick(d.get("occupancy"), lambda a: a["status"] == "COLLECTED")[
        "place"] = "CURRENT_OCCUPANCY"


def _plant_au_retry_other(d, s):
    _au_pick(d.get("retries"), lambda r: r.get("next_sequence"))[
        "next_contract"] = "sha256:" + "f" * 64


AU_FAULTS = [
    ("a request bound to another tree than its commit's",
     ("PUBLICATION_REQUEST",), _plant_au_request_tree),
    ("a request naming paths its commit does not change",
     ("PUBLICATION_REQUEST",), _plant_au_request_paths),
    ("a permit whose authority source is not recorded",
     ("PUBLICATION_AUTHORITY_SOURCE",), _plant_au_permit_source),
    ("a permit binding another expected old value than its request",
     ("PUBLICATION_AUTHORITY_SOURCE",), _plant_au_permit_old),
    ("an operator authorization with no words",
     ("PUBLICATION_AUTHORIZATION_BINDING",), _plant_au_wordless),
    ("an operator entry for another candidate",
     ("PUBLICATION_AUTHORIZATION_BINDING",), _plant_au_entry_other),
    ("a permit counter granted with no PublicationPermit",
     ("PUBLICATION_PERMIT_DERIVATION",), _plant_au_bare_grant),
    ("a permit used for an effect on other work",
     ("PUBLICATION_PERMIT_DERIVATION",), _plant_au_effect_other),
    ("a standing permit for a change to an authority surface",
     ("DELEGATION_PUBLICATION_SCOPE",), _plant_au_scope_surface),
    ("a review's obligation of another slot than it recomputes",
     ("REVIEW_OBLIGATION",), _plant_au_obligation_slot),
    ("a review's obligation over another record",
     ("REVIEW_OBLIGATION",), _plant_au_obligation_record),
    ("a review recording the opposite of what its bytes ground",
     ("REVIEW_EVIDENCE_GROUNDING",), _plant_au_grounding_flipped),
    ("a policy satisfied by one reviewer counted twice",
     ("REVIEW_POLICY_RESULT",), _plant_au_policy_twice),
    ("a result its review rejected still counting",
     ("DEMONSTRATION_CURRENT_SUPPORT",), _plant_au_rejected_counts),
    ("a support trigger whose identity does not recompute",
     ("STEWARDSHIP_TRIGGER",), _plant_au_trigger_identity),
    ("an established seat on work its reviews rejected",
     ("SEAT_CURRENT_SUPPORT",), _plant_au_seat_rejected),
    ("a seat moved below a threshold it still reached",
     ("SEAT_CURRENT_SUPPORT",), _plant_au_demoted_above),
    ("a collected assignment counted as occupying its specialist",
     ("ASSIGNMENT_OCCUPANCY",), _plant_au_collected_busy),
    ("a retry that admitted another contract",
     ("RETRY_CONTRACT",), _plant_au_retry_other),
]


def run_authority_matrix(truth):
    import copy
    out = []
    before = _rz_failures(authority_checks(truth))
    for title, kinds, plant in AU_FAULTS:
        planted = copy.deepcopy(truth.get("authority.json") or {})
        seats = copy.deepcopy(truth.get("seats.json") or {})
        try:
            plant(planted, seats)
        except NothingToPlant:
            out.append({"fault": title, "expected": "/".join(kinds),
                        "feeds": kinds[0], "caught": None, "codes": [],
                        "semantic": True,
                        "note": "nothing in this scan to plant it in"})
            continue
        after = _rz_failures(authority_checks(dict(
            truth, **{"authority.json": planted, "seats.json": seats})))
        new = sorted(after - before)
        rose = sorted(set(k for k, _s, _p in new))
        out.append({"fault": title, "expected": "/".join(kinds),
                    "feeds": next((k for k in kinds if k in rose), kinds[0]),
                    "caught": any(k in rose for k in kinds), "codes": rose,
                    "semantic": True,
                    "detail": [list(x) for x in new[:6]]})
    return out


# Work order 7, phase 24: each fault planted into a copy of the research
# facts, as the plan store would hold them had the fabric got it wrong, must
# make its reading FAIL on a problem the facts did not already have.

def _rs_pick(seq, pred=lambda x: True):
    for x in seq or []:
        if pred(x):
            return x
    raise NothingToPlant()


def _plant_rs_question(d):
    q = _rs_pick(d.get("questions"))
    q["payload"]["question"] = q["payload"]["question"] + " (changed)"


def _plant_rs_budget(d):
    b = _rs_pick(d.get("budgets"))
    _rs_pick(d.get("packets"))
    for other in d.get("budgets") or []:
        if other["objective_id"] == b["objective_id"]:
            other["payload"]["limits"]["max_packets"] = 0


def _plant_rs_profile(d):
    p = _rs_pick(d.get("profiles"))
    p["payload"]["framing"] = "REDUCED" if p["payload"].get(
        "framing") != "REDUCED" else "FULL"


def _plant_rs_catalog(d):
    _rs_pick(d.get("catalogs"))["payload"]["query_recipes"] = []


def _plant_rs_packet_attempt(d):
    _rs_pick(d.get("packets"))["attempt_id"] = "at_" + "0" * 32


def _plant_rs_grounding_flip(d):
    p = _rs_pick(d.get("packets"), lambda x: x["grounding"])
    g = p["grounding"][0]
    g["result"] = "MISMATCH" if g["result"] in ("VALID", "EXTERNAL") \
        else "VALID"


def _plant_rs_shared_session(d):
    by_q = {}
    for x in d.get("launches") or []:
        by_q.setdefault(x["question_id"], []).append(x)
    pair = _rs_pick(list(by_q.values()), lambda xs: len(xs) >= 2)
    if pair[0].get("call") is None or pair[1].get("call") is None:
        raise NothingToPlant()
    pair[1]["call"]["native_session_id"] = \
        pair[0]["call"]["native_session_id"]


def _plant_rs_snapshot_changed(d):
    s = _rs_pick(d.get("snapshots"), lambda x: x.get("copies_now"))
    s["copies_now"][0]["sha256"] = "sha256:" + "e" * 64


def _plant_rs_route(d):
    x = _rs_pick(d.get("launches"), lambda y: y.get("specialist"))
    route = x["specialist"].setdefault("route", {})
    if x["stream_id"].startswith("rs-web_"):
        route["route_name"] = "luna-6-max"
    else:
        route["route_name"] = RS_BROWSER_ROUTE
        route["provider_args"] = list(route.get("provider_args") or []) + [
            'web_search="live"']


def _plant_rs_web_provenance(d):
    p = _rs_pick(d.get("packets"), lambda x: any(
        g.get("result") == "EXTERNAL" for g in x["grounding"]))
    g = _rs_pick(p["grounding"], lambda x: x.get("result") == "EXTERNAL")
    g["provenance"] = {}


def _plant_rs_view(d):
    v = _rs_pick(d.get("views"), lambda x: x["payload"].get("subquestions"))
    entry = v["payload"]["subquestions"][0]
    entry["state"] = "MULTI_SURFACE_CORROBORATED" if entry["state"] != \
        "MULTI_SURFACE_CORROBORATED" else "CONTESTED"


def _plant_rs_freshness(d):
    p = _rs_pick(d.get("packets"), lambda x: x["grounding"])
    g = p["grounding"][0]
    g["freshness"] = dict(g.get("freshness") or {}, state="STALE"
                          if (g.get("freshness") or {}).get("state")
                          != "STALE" else "FRESH")


def _plant_rs_fanout(d):
    q = _rs_pick(d.get("questions"), lambda x: any(
        u["question_id"] == x["question_id"] for u in d.get("units") or []))
    u = _rs_pick(d.get("units"), lambda x: x["question_id"] ==
                 q["question_id"])
    d["units"] = [x for x in d["units"] if x is not u]


def _plant_rs_consumption(d):
    _rs_pick(d.get("consumption"))["view_digest"] = "sha256:" + "d" * 64


def _plant_rs_telemetry(d):
    p = _rs_pick(d.get("packets"))
    p["telemetry"] = dict(p.get("telemetry") or {},
                          profile_id="cp_" + "0" * 32)


def _plant_rs_terminal(d):
    x = _rs_pick(d.get("launches"))
    d.setdefault("terminals", []).append({
        "port": 47338, "terminal_id": "tzzzzzz", "holder_attempt":
        x["attempt_id"], "lent_utc": x["launched_utc"]})


RS_FAULTS = [
    ("a research question whose identity is not its intent",
     ("RESEARCH_QUESTION",), _plant_rs_question),
    ("research spending past its budget",
     ("RESEARCH_BUDGET",), _plant_rs_budget),
    ("a context profile whose identity does not recompute",
     ("SESSION_CONTEXT_PROFILE",), _plant_rs_profile),
    ("a research catalog with no query recipes",
     ("RESEARCH_CATALOG",), _plant_rs_catalog),
    ("a packet bound to another attempt than its session's",
     ("REVIEW_PACKET",), _plant_rs_packet_attempt),
    ("evidence recorded with the opposite of what it grounds",
     ("EVIDENCE_REFERENCE",), _plant_rs_grounding_flip),
    ("two streams of one question in one session",
     ("RESEARCH_STREAM_INDEPENDENCE",), _plant_rs_shared_session),
    ("a research snapshot copy changed after it was taken",
     ("RESEARCH_DATABASE_SNAPSHOT",), _plant_rs_snapshot_changed),
    ("a stream on the other kind's route",
     ("RESEARCH_ROUTE",), _plant_rs_route),
    ("web evidence that keeps no provenance",
     ("EXTERNAL_EVIDENCE",), _plant_rs_web_provenance),
    ("a corroboration view its packets do not build",
     ("CORROBORATION",), _plant_rs_view),
    ("evidence recorded with another freshness than it has",
     ("RESEARCH_PACKET_FRESHNESS",), _plant_rs_freshness),
    ("a requested stream with no unit",
     ("RESEARCH_FANOUT",), _plant_rs_fanout),
    ("a reasoning role recorded reading a view it was not shown",
     ("RESEARCH_CONSUMPTION",), _plant_rs_consumption),
    ("telemetry naming another profile than the session was given",
     ("RESEARCH_CONTEXT_EFFECTIVENESS",), _plant_rs_telemetry),
    ("a research session holding a CODEAPI terminal",
     ("RESEARCH_TERMINAL_ISOLATION",), _plant_rs_terminal),
]


def run_research_matrix(truth):
    import copy
    out = []
    before = _rz_failures(research_checks(truth))
    for title, kinds, plant in RS_FAULTS:
        planted = copy.deepcopy(truth.get("research.json") or {})
        try:
            plant(planted)
        except NothingToPlant:
            out.append({"fault": title, "expected": "/".join(kinds),
                        "feeds": kinds[0], "caught": None, "codes": [],
                        "semantic": True,
                        "note": "nothing in this scan to plant it in"})
            continue
        after = _rz_failures(research_checks(dict(
            truth, **{"research.json": planted})))
        new = sorted(after - before)
        rose = sorted(set(k for k, _s, _p in new))
        out.append({"fault": title, "expected": "/".join(kinds),
                    "feeds": next((k for k in kinds if k in rose), kinds[0]),
                    "caught": any(k in rose for k in kinds), "codes": rose,
                    "semantic": True,
                    "detail": [list(x) for x in new[:6]]})
    return out


# Work order 5 (D-TF-109), section 20: each fault planted into a copy of the
# re-derived answers, as the plan store would hold them had a decision of one
# disappeared, must make DECISIONS_ANSWERED FAIL on a problem the facts did
# not already have.

def _answered(d):
    return _rz_pick(d.get("orchestration_reasoning"),
                    lambda o: o["decisions"] and o["applied"] is not None)


def _plant_answer_dropped(d):
    o = _answered(d)
    o["applied"] -= 1


def _plant_answer_unrefused(d):
    o = _answered(d)
    o["malformed"] = (o.get("malformed") or 0) + 1


ANSWER_FAULTS = [
    ("a decision of an answer with no result", ("DECISIONS_ANSWERED",),
     _plant_answer_dropped),
    ("a malformed decision nobody refused", ("DECISIONS_ANSWERED",),
     _plant_answer_unrefused),
]


def run_answer_matrix(truth):
    import copy
    base = truth.get("reasoning.json")
    out = []
    if not base:
        return [{"fault": title, "expected": "/".join(kinds),
                 "feeds": kinds[0], "caught": None, "codes": [],
                 "semantic": True, "note": "this scan has no reasoning facts"}
                for title, kinds, _p in ANSWER_FAULTS]
    before = _rz_failures(answer_checks(truth))
    for title, kinds, plant in ANSWER_FAULTS:
        planted = copy.deepcopy(base)
        try:
            plant(planted)
        except NothingToPlant:
            out.append({"fault": title, "expected": "/".join(kinds),
                        "feeds": kinds[0], "caught": None, "codes": [],
                        "semantic": True,
                        "note": "nothing in this scan to plant it in"})
            continue
        after = _rz_failures(answer_checks(
            dict(truth, **{"reasoning.json": planted})))
        new = sorted(after - before)
        rose = sorted(set(k for k, _s, _p in new))
        out.append({"fault": title, "expected": "/".join(kinds),
                    "feeds": next((k for k in kinds if k in rose), kinds[0]),
                    "caught": any(k in rose for k in kinds), "codes": rose,
                    "semantic": True,
                    "detail": [list(x) for x in new[:6]]})
    return out


# Work order 5 (D-TF-100, D-TF-101), section 20: each fault planted into a
# copy of the re-derived facts, as the runtime would have recorded it had it
# certified a change its review did not accept, or published one nobody
# reviewed, must make the reading it names FAIL on a problem the facts did
# not already have.

def _ch_recorded(d, pred=lambda run, derived: True):
    """A completed run whose record names the policy, and the changes this
    reading derives for it."""
    doc = d["changes.json"]
    said = {r["sequence_id"]: r for r in doc.get("reviews") or []}
    for run in doc.get("runs") or []:
        if run.get("run_status") != "COMPLETED" or (
                run.get("recorded") or {}).get(
                    "completion_policy") != CH_POLICY:
            continue
        when = run.get("run_completed_utc")
        derived = ch_states(run, said, bool(run.get("received"))
                            and ch_rule_holds(doc, when), when)
        if derived and pred(run, derived):
            return run, derived, said
    raise NothingToPlant()


def _plant_ch_policy_dropped(d):
    run, _derived, _said = _ch_recorded(d)
    run["recorded"].update(completion_policy=None, changes=[])


def _plant_ch_self_certified(d):
    """The review rejects the change; the record still says it was accepted
    and the run FULFILLED."""
    run, derived, said = _ch_recorded(d, lambda r, ds: any(
        c[2] == "ACCEPTED" for c in ds))
    change = _first(derived, lambda c: c[2] == "ACCEPTED")
    said[change[4]]["judgment"] = "REJECT"
    run["recorded"].update(fulfillment="FULFILLED", own_fulfillment=None)


def _plant_ch_wrong_review(d):
    run, _derived, _said = _ch_recorded(d, lambda r, ds: any(
        c[4] for c in r["recorded"]["changes"]))
    _first(run["recorded"]["changes"], lambda c: c[4])[4] = "sq_" + "e" * 32


def _ch_first_review(d):
    for r in d["changes.json"].get("reviews") or []:
        if r.get("before_publication") and r.get("accepted_utc") and \
                r.get("candidate"):
            return r
    raise NothingToPlant()


def _plant_ch_waits(d):
    _ch_first_review(d)["waits_for_acceptance"] = True


def _plant_ch_other_revision(d):
    _ch_first_review(d)["source_revision"] = "0" * 40


def _ch_reviewed_grant(d):
    for g in (d.get("self_update.json") or {}).get("grants") or []:
        if (g.get("facts") or {}).get("review"):
            return g
    raise NothingToPlant()


def _plant_ch_grant_unreviewed(d):
    g = _ch_reviewed_grant(d)
    g["facts"] = {k: v for k, v in g["facts"].items() if k != "review"}


def _ch_review_of_grant(d):
    named = _ch_reviewed_grant(d)["facts"]["review"].get("sequence_id")
    for r in d["changes.json"].get("reviews") or []:
        if r["sequence_id"] == named:
            return r
    raise NothingToPlant()


def _plant_ch_grant_rejected(d):
    _ch_review_of_grant(d)["judgment"] = "REJECT"


def _plant_ch_grant_other_candidate(d):
    r = _ch_review_of_grant(d)
    r["candidate"] = [r["candidate"][0], r["candidate"][1], "0" * 40,
                      r["candidate"][3]]


def _plant_ch_grant_before_review(d):
    _ch_review_of_grant(d)["accepted_seq"] = 10 ** 9


def _plant_ch_grant_own_author(d):
    g, r = _ch_reviewed_grant(d), _ch_review_of_grant(d)
    d["changes.json"].setdefault("authors", {}).setdefault(
        g["sequence_id"], []).append(r["specialist_id"])


CHANGE_FAULTS = [
    ("a run's record names no review of its source change",
     ("CHANGE_REVIEW",), _plant_ch_policy_dropped),
    ("a run FULFILLED over a change its review rejected",
     ("CHANGE_REVIEW",), _plant_ch_self_certified),
    ("a run's record names another review of its source change",
     ("CHANGE_REVIEW",), _plant_ch_wrong_review),
    ("a review before publication waiting for the acceptance",
     ("REVIEW_BEFORE_PUBLICATION",), _plant_ch_waits),
    ("a review before publication made from another revision",
     ("REVIEW_BEFORE_PUBLICATION",), _plant_ch_other_revision),
    ("a standing grant with no review", ("SELF_UPDATE_REVIEWED",),
     _plant_ch_grant_unreviewed),
    ("a standing grant of a candidate its review rejected",
     ("SELF_UPDATE_REVIEWED",), _plant_ch_grant_rejected),
    ("a standing grant on the review of another candidate",
     ("SELF_UPDATE_REVIEWED",), _plant_ch_grant_other_candidate),
    ("a standing grant before its review", ("SELF_UPDATE_REVIEWED",),
     _plant_ch_grant_before_review),
    ("a standing grant on a review by the change's author",
     ("SELF_UPDATE_REVIEWED",), _plant_ch_grant_own_author),
]


def run_change_matrix(truth):
    """Plant each fault into a copy of the changes' and self-update facts;
    each is caught when a reading it names fails on a problem the facts did
    not already have."""
    import copy
    out = []
    if not truth.get("changes.json"):
        return [{"fault": title, "expected": "/".join(kinds),
                 "feeds": kinds[0], "caught": None, "codes": [],
                 "semantic": True, "note": "this scan has no facts of source"
                 " changes"} for title, kinds, _p in CHANGE_FAULTS]
    before = _rz_failures(change_checks(truth))
    for title, kinds, plant in CHANGE_FAULTS:
        planted = {k: copy.deepcopy(truth.get(k) or {}) for k in (
            "changes.json", "self_update.json")}
        try:
            plant(planted)
        except (NothingToPlant, StopIteration):
            out.append({"fault": title, "expected": "/".join(kinds),
                        "feeds": kinds[0], "caught": None, "codes": [],
                        "semantic": True,
                        "note": "nothing in this scan to plant it in"})
            continue
        after = _rz_failures(change_checks(dict(truth, **planted)))
        new = sorted(after - before)
        rose = sorted(set(k for k, _s, _p in new))
        out.append({"fault": title, "expected": "/".join(kinds),
                    "feeds": next((k for k in kinds if k in rose), kinds[0]),
                    "caught": any(k in rose for k in kinds), "codes": rose,
                    "semantic": True,
                    "detail": [list(x) for x in new[:6]]})
    return out


def run_matrix(scan, truth, snaps, store, repo, reqs, work):
    results = []
    for (title, expected, doc, plant), feeds in zip(FAULTS, FAULT_FEEDS):
        tmp = tempfile.mkdtemp(prefix="scan-fault-", dir=work)
        facts = os.path.join(tmp, "facts")
        shutil.copytree(os.path.join(scan, "facts"), facts)
        try:
            try:
                _edit(os.path.join(facts, doc), plant)
            except (StopIteration, IndexError, KeyError, TypeError, OSError):
                # Only the planting: a small ledger may have no row of the
                # kind (no sequence, no session) to plant the fault in.
                results.append({"fault": title, "expected": expected,
                                "feeds": feeds, "caught": None, "codes": [],
                                "note": "nothing in this scan to plant it in"})
                continue
            fails = Failures()
            check_facts(scan, facts, truth, snaps, store, repo, reqs, fails,
                        {})
            results.append({"fault": title, "expected": expected,
                            "feeds": feeds,
                            "caught": expected in fails.codes(),
                            "codes": fails.codes()})
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    # Work order 2026-12-02, phase 16: the realization faults, planted in
    # what the runtime records rather than in the facts' wording; and (work
    # order 4) the publication boundary's.
    return results + run_realization_matrix(truth) + \
        run_publication_matrix(truth) + run_effect_matrix(truth) + \
        run_seat_matrix(truth) + run_answer_matrix(truth) + \
        run_engineering_matrix(truth) + run_self_update_matrix(truth) + \
        run_change_matrix(truth) + run_authority_matrix(truth) + \
        run_research_matrix(truth)


# --------------------------------------------------------------- outputs

def write_manifest(scan, tools):
    files = {}
    for sub in ("facts", "verdicts"):
        for name in sorted(os.listdir(os.path.join(scan, sub))):
            path = os.path.join(scan, sub, name)
            files["%s/%s" % (sub, name)] = {"sha256": hash_path(path),
                                            "bytes": os.path.getsize(path)}
    files["summary.txt"] = {"sha256": hash_path(os.path.join(
        scan, "summary.txt")), "bytes": os.path.getsize(os.path.join(
            scan, "summary.txt"))}
    request = os.path.join(scan, "request.json")
    if os.path.isfile(request):
        # The driver's request (phase 2): the guard the freeze rests on.
        files["request.json"] = {"sha256": hash_path(request),
                                 "bytes": os.path.getsize(request)}
    raw = (json.dumps({"verifier": VERIFIER_ID, "tools": tools,
                       "files": files}, sort_keys=True, indent=1) +
           "\n").encode("utf-8")
    with open(os.path.join(scan, "manifest.json"), "wb") as fh:
        fh.write(raw)
    with open(os.path.join(scan, "manifest.sha256"), "w", encoding="utf-8",
              newline="\n") as fh:
        fh.write("%s  manifest.json\n" % hashlib.sha256(raw).hexdigest())
    return hashlib.sha256(raw).hexdigest()


def tally(values):
    out = {}
    for v in values:
        out[v] = out.get(v, 0) + 1
    return out


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--scan", required=True)
    p.add_argument("--repo", required=True)
    p.add_argument("--previous", default=None,
                   help="the scan before this one, for continuity")
    p.add_argument("--matrix", action="store_true")
    p.add_argument("--run-tests", action="store_true",
                   help="run each requirement's tests on its commit and"
                        " parent (cached under the scans folder)")
    p.add_argument("--tree-parent", default=None)
    args = p.parse_args(argv)
    scan, repo = os.path.abspath(args.scan), os.path.abspath(args.repo)
    facts_dir = os.path.join(scan, "facts")
    import time
    started = time.time()
    sdoc = read_json(os.path.join(facts_dir, "scan.json"))
    snaps = {}
    for name in DATABASES:
        path = sdoc["sources"][name]["path"]
        if not os.path.isfile(path):
            print("snapshot unavailable: %s" % path)
            return 2
        snaps[name] = Snapshot(path)
        snaps[name].file_hash = hash_path(path)
    store = Store(sdoc["store_root"])
    code_repo = requirements_root(sdoc, repo)
    reqs = read_requirements(code_repo, sdoc)
    marks = requirement_marks(reqs)
    truth = derive_all(snaps, store, repo, sdoc.get("gate_root"), marks,
                       sdoc.get("file_sources_as_of"))
    derived = time.time()
    fails, sections = Failures(), {}
    check_facts(scan, facts_dir, truth, snaps, store, repo, reqs, fails,
                sections)
    checks = run_checks(truth, store)
    checked = time.time()

    eras = derive_eras(code_repo, reqs, sdoc.get("eras") or {})
    root = os.path.dirname(scan)
    runs = {}
    cache = os.path.join(root, "tests-cache")
    for rid, doc in sorted(reqs.items()):
        if doc.get("missing") or not doc.get("tests"):
            continue
        era = eras.get(rid) or {}
        key = digest(canon([era.get("commit"), era.get("parent"),
                            sorted(doc["tests"])]).encode("utf-8"))[7:23]
        cached = os.path.join(cache, "%s-%s.json" % (
            (era.get("commit") or "")[:7], key))
        if os.path.isfile(cached):
            runs[rid] = read_json(cached)
        elif args.run_tests:
            runs[rid] = run_commit_tests(
                code_repo, era["commit"], era["parent"], doc["tests"],
                os.path.abspath(args.tree_parent or os.path.dirname(
                    code_repo)), sys.executable, cache)

    previous = None
    if args.previous:
        pf = os.path.join(os.path.abspath(args.previous), "facts")
        previous = {n: read_json(os.path.join(pf, n))
                    for n in ("journal.json", "continuity.json")}
    cont = continuity(truth, previous)

    work = os.path.join(root, "verify-work")
    os.makedirs(work, exist_ok=True)
    matrix = run_matrix(scan, truth, snaps, store, repo, reqs, work) \
        if args.matrix else []
    integrity = not fails.items
    caught = [m["caught"] for m in matrix if m["caught"] is not None]
    proof = ("PASS" if integrity and all(caught) else "FAIL") if matrix \
        else ("OPEN" if integrity else "FAIL")
    rows = []
    for rid, doc in sorted(reqs.items()):
        if doc.get("missing"):
            rows.append({"requirement": rid, "missing": True})
            continue
        mstatus, mdetail = mechanism(code_repo, doc, eras, runs)
        prod = production(doc, eras.get(rid) or {}, truth, checks, store,
                          snaps, root)
        afters = [e.get("after") or e.get("era_consistent") for e in prod]
        rows.append({"requirement": rid, "build": doc.get("build"),
                     "commit": (eras.get(rid) or {}).get("commit"),
                     "era": eras.get(rid), "mechanism": mstatus,
                     "mechanism_detail": mdetail,
                     "production_evidence": prod,
                     "fix_shown": "FAIL" if "FAIL" in afters else (
                         "OPEN" if "OPEN" in afters else "PASS"),
                     "independent_proof": proof})
    freeze = sections.get("freeze")
    # A pair whose bounds moved while it was copied is no freeze point,
    # whatever its lease says (B26).
    globals_ = dict(checks["global"], CONTINUITY=cont["verdict"],
                    SNAPSHOT_FREEZE="FAIL" if sections.get("pair_guard") ==
                    "MOVED" else ("PASS" if freeze in (
                        "lease-absent", "holder-boundary") else "OPEN"))

    vdir = os.path.join(scan, "verdicts")
    os.makedirs(vdir, exist_ok=True)
    stamp = {"verifier": VERIFIER_ID, "verified_utc": utc_now(),
             "snapshot": {n: snaps[n].file_hash for n in DATABASES}}
    write_json(os.path.join(vdir, "validation.json"), dict(
        stamp, failures=fails.items, sections=sections))
    write_json(os.path.join(vdir, "sessions.json"), dict(
        stamp, sessions=checks["sessions"], sequences=checks["sequences"]))
    write_json(os.path.join(vdir, "objectives.json"), dict(
        stamp, decisions=checks["decisions"], revisions=checks["revisions"],
        reasoning=checks["reasoning"], parts=checks.get("parts") or [],
        launches=checks.get("launches") or [],
        environment=checks.get("environment") or [],
        publication=checks.get("publication") or [],
        effects=checks.get("effects") or [],
        seats=checks.get("seats") or [],
        authority=checks.get("authority") or [],
        research=checks.get("research") or [],
        answers=checks.get("answers") or [],
        engineering=checks.get("engineering") or [],
        self_update=checks.get("self_update") or [],
        changes=checks.get("changes") or [],
        mail=checks.get("mail") or [],
        realization=checks.get("realization") or [], global_checks=globals_))
    write_json(os.path.join(vdir, "reconciliation.json"), dict(
        stamp, rows=rows))
    write_json(os.path.join(vdir, "continuity.json"), dict(stamp, **cont))
    write_json(os.path.join(vdir, "matrix.json"), dict(stamp, faults=matrix))
    write_json(os.path.join(vdir, "tests.json"), dict(stamp, runs={
        rid: {k: v for k, v in r.items() if k != "ids"}
        for rid, r in runs.items()}))

    by_check = {}
    for s in checks["sessions"]:
        for c, v in s["checks"].items():
            by_check.setdefault(c, []).append(v)
    for s in checks["sequences"]:
        for c, v in s["checks"].items():
            by_check.setdefault(c, []).append(v)
    for d in checks["decisions"]:
        for c, v in d["checks"].items():
            by_check.setdefault(c, []).append(v)
    for p in (checks.get("parts") or []) + (checks.get("launches") or []) \
            + (checks.get("environment") or []) + (checks.get("mail") or []) \
            + (checks.get("realization") or []) \
            + (checks.get("publication") or []) \
            + (checks.get("effects") or []) \
            + (checks.get("seats") or []) \
            + (checks.get("authority") or []) \
            + (checks.get("research") or []) \
            + (checks.get("answers") or []) \
            + (checks.get("engineering") or []) \
            + (checks.get("self_update") or []) \
            + (checks.get("changes") or []):
        for c, v in p["checks"].items():
            by_check.setdefault(c, []).append(v)
    by_check["REVISION_SELECTION"] = [r["verdict"]
                                      for r in checks["revisions"]]
    by_check["REASONING_APPLIED"] = [
        r["REASONING_APPLIED"] for k in ("cycle_reasoning",
                                         "orchestration_reasoning")
        for r in checks["reasoning"][k]]
    lines = ["scan %s  verified %s by %s" % (os.path.basename(scan),
                                             stamp["verified_utc"],
                                             VERIFIER_ID),
             "snapshot freeze: %s; journal head %s" % (
                 freeze, truth["journal.json"]["head"][0]
                 if truth["journal.json"]["head"] else None),
             "generation: %s; pair guard %s" % (
                 sections.get("generation") or "none (a v1 scan)",
                 sections.get("pair_guard") or "-"),
             "integrity failures: %d %s" % (len(fails.items), fails.codes()),
             "faults caught: %s" % ("%d of %d, covering %d check kinds" % (
                 sum(caught), len(caught), len({m["feeds"] for m in matrix
                                                if m["caught"]}))
                                    if matrix else "not run"),
             "time: derivation %.1f s, comparison and checks %.1f s, the"
             " rest (tests, matrix, writing) %.1f s" % (
                 derived - started, checked - derived,
                 time.time() - checked),
             "ledger: %d objectives, %d sequences, %d sessions" % (
                 len(truth["objectives.json"]["objectives"]),
                 len(truth["sequences.json"]["sequences"]),
                 len(truth["sessions.json"]["sessions"])),
             "", "checks (PASS / FAIL / OPEN / NOT_APPLICABLE):"]
    for c in sorted(by_check):
        t = tally(by_check[c])
        lines.append("  %-22s %s" % (c, " / ".join(
            str(t.get(v, 0)) for v in VERDICTS)))
    for c, v in sorted(globals_.items()):
        lines.append("  %-22s %s" % (c, v))
    lines += ["", "requirements (mechanism, fix shown, proof):"]
    for r in rows:
        if r.get("missing"):
            lines.append("  %-9s requirement file missing" % r["requirement"])
            continue
        lines.append("  %-9s %-4s mechanism %-4s fix %-4s proof %s  (era"
                     " from %s)" % (r["requirement"], r["build"],
                                    r["mechanism"], r["fix_shown"],
                                    r["independent_proof"],
                                    (r["era"] or {}).get("start_utc")))
        for e in r["production_evidence"]:
            if "era_consistent" in e:
                lines.append("      %-24s era consistent %s (%d units)" % (
                    e["check"], e["era_consistent"], e["items"]))
            else:
                lines.append("      %-24s before %-4s after %-4s (%d/%d)%s%s"
                             % (e["check"], e["before"], e["after"],
                                e["items_before"], e["items_after"],
                                "  defect shown" if e.get("defect_shown")
                                else "",
                                "  not applicable: %d before, %d after" % (
                                    e["not_applicable_before"],
                                    e["not_applicable_after"])
                                if e.get("not_applicable") else ""))
                if e.get("after_carried"):
                    # Work order 5, section 16: objectives begun before
                    # the era, set beside the reading.
                    lines.append("          after, objectives begun after"
                                 " the era: %s (%d); carried: %s (%d)" % (
                                     e["after_fresh"],
                                     e["items_after_fresh"],
                                     ", ".join(e["after_carried"][
                                         "objectives"]),
                                     e["after_carried"]["items"]))
    fail_items = [(s["attempt_id"], c) for s in checks["sessions"]
                  for c, v in s["checks"].items() if v == "FAIL"]
    if fail_items:
        lines += ["", "first failing session checks:"]
        for aid, c in fail_items[:8]:
            lines.append("  %s %s" % (c, aid))
    with open(os.path.join(scan, "summary.txt"), "w", encoding="utf-8",
              newline="\n") as fh:
        fh.write("\n".join(lines) + "\n")
    # The tools that ran: hashed where they are, which is the scanned
    # repository's own checkout only when the two are one.
    here = os.path.dirname(os.path.abspath(__file__))
    tools = {"verification/scan/" + name: hash_path(os.path.join(here, name))
             for name in ("extract.py", "verify.py", "run.py")
             if os.path.isfile(os.path.join(here, name))}
    sealed = write_manifest(scan, tools)
    with open(os.path.join(root, "index.jsonl"), "a", encoding="utf-8",
              newline="\n") as fh:
        fh.write(canon({
            "scan_id": os.path.basename(scan),
            "verified_utc": stamp["verified_utc"],
            "snapshot": stamp["snapshot"], "freeze": freeze,
            "generation_id": sections.get("generation"),
            "pair_guard": sections.get("pair_guard"),
            "journal_head": truth["journal.json"]["head"],
            "integrity_failures": len(fails.items),
            "faults": [sum(caught), len(caught)] if matrix else None,
            "checks": {c: tally(v) for c, v in sorted(by_check.items())},
            "rows": {r["requirement"]: [r.get("mechanism"),
                                        r.get("fix_shown")] for r in rows},
            "manifest_sha256": sealed}) + "\n")
    print("\n".join(lines))
    for f in fails.items[:20]:
        print("  %s %s %s" % (f["code"], f["where"], f["detail"][:200]))
    return 1 if fails.items or (matrix and not all(caught)) else 0


if __name__ == "__main__":
    sys.exit(main())
