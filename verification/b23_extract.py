"""B23 source-bound evidence extractor (2026-11-29).

The operator's word: B23 "currently has an evidence archive, not yet a
proof-carrying Autobot commit". This program builds the evidence half of
that proof. It imports nothing of Autobot.

1. It freezes ``intelligence.db`` and ``autobot.db`` with SQLite's online
   backup: one consistent copy of each, read through a read-only
   connection, written outside the repository, then hashed.
2. It reads every fact FROM THOSE COPIES and from the content store, never
   from the live files. Each exported row names its database, table and
   primary key and carries the SHA-256 of its canonical form. Each store
   object is named by its content address and re-hashed when read.
3. It writes the D-TF-69 terminal chains and the D-TF-70 revision chain as
   graphs of those identities, with every arrow's reference.

    python verification/b23_extract.py --repo C:/Users/dimas/swarm-coordinator
        --objective obj-eng-20261128195156 --commit bae8067
        --snapshot-dir E:/Users/dimas/autobot-proof-snapshots/b23-<stamp>
        --out .verification/b23

``verification/b23_verify.py`` checks the result. It trusts none of this
program's conclusions.
"""

import argparse
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from urllib.request import pathname2url

EXTRACTOR_ID = "b23-evidence-extractor/v1"
DATABASES = ("intelligence.db", "autobot.db")
# Store objects up to this size are copied into the package, where they
# re-hash to their own names. Session transcripts are never copied: they
# hold the provider account's identifiers. They are cited by address and
# by the hash of each line used.
COPY_LIMIT = 600 * 1024
INVESTIGATORS = ("record_and_trace", "search_surfaces", "digest_traversal",
                 "currency_and_runtime")
SYNTHESIS = "command_synthesis"
REVIEW = "review_command_synthesis"
ACCEPTANCE_RULES = ("t-s14", "t-s20")
# The phrases gate roimpl-177 located each review's corrections by.
CARRY_PROBES = ("query text", "metavariable", "2026-11-01", "C8", "303583",
                "identity basis")
JUDGMENT_MARK = "AUTOBOT_REVIEW_JUDGMENT"
TERMINAL_MARK = "AUTOBOT_TERMINAL"
JUDGMENTS = ("ACCEPT", "ACCEPT_WITH_NOTES", "REJECT")
TERMINAL_ID = re.compile(r"^t[0-9a-z]{4,32}$")
TERMINAL_TOKEN = re.compile(r"[^\s'\"`(){}\[\],;|<>]*TERMINAL\.md",
                            re.IGNORECASE)


# --------------------------------------------------------------- basics

def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False)


def address_of(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def row_sha256(row):
    return address_of(canonical(row).encode("utf-8"))


def now_utc():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def file_address(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return "sha256:" + h.hexdigest()


def loads(text, default=None):
    try:
        value = json.loads(text) if text else default
    except (TypeError, ValueError):
        return default
    return default if value is None else value


def norm(value):
    if isinstance(value, (bytes, bytearray, memoryview)):
        return {"$bytes_hex": bytes(value).hex()}
    return value


def uri(path, *flags):
    return "file:" + pathname2url(os.path.abspath(path)) + (
        "?" + "&".join(flags) if flags else "")


# ------------------------------------------------------------- snapshot

def snapshot(live_path, dest):
    """One consistent copy of a live database through a read-only
    connection. SQLite's backup copies every page under one read
    transaction (WAL content included). The copy is then put in rollback
    journal mode, so it opens read-only with no side files."""
    if os.path.exists(dest):
        raise SystemExit("refusing to overwrite snapshot %s" % dest)
    src = sqlite3.connect(uri(live_path, "mode=ro"), uri=True, timeout=30)
    dst = sqlite3.connect(dest)
    try:
        src.backup(dst)
        dst.execute("PRAGMA journal_mode=DELETE").fetchall()
    finally:
        dst.close()
        src.close()
    return dest


def open_snapshot(path):
    conn = sqlite3.connect(uri(path, "mode=ro", "immutable=1"), uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def fetch(conn, sql, args=()):
    return [{k: norm(r[k]) for k in r.keys()}
            for r in conn.execute(sql, args).fetchall()]


def first(conn, sql, args=()):
    found = fetch(conn, sql, args)
    return found[0] if found else None


def git(repo, *args):
    done = subprocess.run(
        ["git", "-c", "safe.directory=" + repo.replace("\\", "/"), "-C",
         repo] + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        check=True)
    return done.stdout.decode("utf-8")


# ------------------------------------------------------- durable rows

PRIMARY_KEYS = {
    ("intelligence.db", "objectives"): ("objective_id",),
    ("intelligence.db", "orchestration_runs"): ("orchestration_id",),
    ("intelligence.db", "orchestration_nodes"): ("node_id",),
    ("intelligence.db", "orchestration_edges"): ("edge_id",),
    ("intelligence.db", "orchestration_authority_bindings"): ("binding_id",),
    ("intelligence.db", "proposals"): ("proposal_id",),
    ("intelligence.db", "orchestration_reasoning"):
        ("orchestration_cycle_id",),
    ("intelligence.db", "project_assignments"): ("assignment_id",),
    ("intelligence.db", "codeapi_terminals"): ("port", "terminal_id"),
    ("intelligence.db", "findings"): ("finding_id",),
    ("intelligence.db", "driver_lease"): ("lease_key",),
    ("autobot.db", "sequences"): ("sequence_id",),
    ("autobot.db", "records"): ("record_hash",),
    ("autobot.db", "attempts"): ("attempt_id",),
    ("autobot.db", "attempt_calls"): ("attempt_id",),
    ("autobot.db", "attempt_witnesses"): ("admission_id",),
    ("autobot.db", "attempt_artifacts"): ("admission_id",),
    ("autobot.db", "attempt_verifications"): ("verification_id",),
    ("autobot.db", "attempt_receipts"): ("admission_id",),
    ("autobot.db", "released_edges"): ("release_id",),
    ("autobot.db", "instance_lease"): ("lease_key",),
}


class Rows:
    """Every exported row, each with the identity it is re-read by."""

    def __init__(self):
        self.tables = {}

    @staticmethod
    def ref(database, table, row, field=None):
        out = {"database": database, "table": table,
               "primary_key": {k: row[k] for k in
                               PRIMARY_KEYS[(database, table)]},
               "row_sha256": row_sha256(row)}
        if field:
            out["field"] = field
        return out

    def add(self, database, table, row, field=None):
        ref = self.ref(database, table, row)
        bucket = self.tables.setdefault("%s:%s" % (database, table), {})
        bucket[canonical(ref["primary_key"])] = {
            "primary_key": ref["primary_key"], "row": row,
            "row_sha256": ref["row_sha256"]}
        if field:
            ref["field"] = field
        return ref

    def export(self):
        return {name: [bucket[k] for k in sorted(bucket)]
                for name, bucket in sorted(self.tables.items())}


# ----------------------------------------------------------- the store

class Objects:
    def __init__(self, store_root, out_dir):
        self.root = store_root
        self.out = os.path.join(out_dir, "objects")
        self.index = {}

    @staticmethod
    def normal(address):
        address = str(address or "")
        return address if address.startswith("sha256:") else \
            "sha256:" + address

    def read(self, address, role, copy=True):
        address = self.normal(address)
        hexpart = address.split(":", 1)[1]
        path = os.path.join(self.root, "objects", hexpart[:2], hexpart)
        entry = self.index.setdefault(address, {
            "address": address, "roles": [], "included": False})
        if role not in entry["roles"]:
            entry["roles"].append(role)
        if not os.path.exists(path):
            entry["missing"] = True
            return None
        with open(path, "rb") as fh:
            data = fh.read()
        if address_of(data) != address:
            raise SystemExit("store object does not re-hash: %s" % address)
        entry["byte_count"] = len(data)
        if copy and len(data) <= COPY_LIMIT and "transcript" not in role:
            os.makedirs(self.out, exist_ok=True)
            target = os.path.join(self.out, hexpart)
            if not os.path.exists(target):
                with open(target, "wb") as fh:
                    fh.write(data)
            entry["included"] = True
        return data

    def prune(self):
        """Remove generated object copies a previous run left that this
        run did not list (only 64-hex names, only in objects/)."""
        if not os.path.isdir(self.out):
            return []
        keep = {a.split(":", 1)[1] for a, e in self.index.items()
                if e["included"]}
        removed = []
        for name in os.listdir(self.out):
            if re.match(r"^[0-9a-f]{64}$", name) and name not in keep:
                os.remove(os.path.join(self.out, name))
                removed.append(name)
        return removed

    def export(self):
        listed = sorted(self.index.values(), key=lambda e: e["address"])
        for entry in listed:
            entry["roles"].sort()
        return {"object_set_digest": address_of("\n".join(
            e["address"] for e in listed).encode("ascii")),
            "objects": listed}


# --------------------------------------------------------- line reading

def lines_of(data):
    """(byte offset, line bytes) of each LF-separated line of ``data``."""
    out, at = [], 0
    for raw in data.split(b"\n"):
        out.append((at, raw))
        at += len(raw) + 1
    return out


def cite(offset, raw, number=None):
    out = {"byte_offset": offset, "byte_length": len(raw),
           "line_sha256": address_of(raw),
           "text": raw.decode("utf-8", "replace").rstrip("\r")}
    if number is not None:
        out["line"] = number
    return out


def _marked(data, mark):
    """Lines that, stripped of whitespace, *, ` and >, start with ``mark``
    and a colon (the rule prompts.py states for both marks)."""
    found = []
    for offset, raw in lines_of(data):
        line = raw.decode("utf-8", "replace").strip().strip("*`>").strip()
        if line.startswith(mark):
            rest = line[len(mark):].lstrip()
            if rest.startswith(":"):
                found.append((offset, raw, rest[1:]))
    return found


def judgment_in(data):
    found = _marked(data, JUDGMENT_MARK)
    values = set()
    for _, _, value in found:
        value = value.strip().strip("*`.").strip().upper()
        values.add(value if value in JUDGMENTS else None)
    return {"judgment": values.pop() if len(values) == 1 else None,
            "lines": [cite(o, r) for o, r, _ in found]}


def terminal_in(data):
    found = _marked(data, TERMINAL_MARK)
    values = set()
    for _, _, value in found:
        parts = [p.strip("`*.,") for p in value.split()]
        good = len(parts) == 2 and parts[0].isdigit() and \
            0 < int(parts[0]) < 65536 and TERMINAL_ID.match(parts[1])
        values.add((int(parts[0]), parts[1]) if good else None)
    value = values.pop() if len(values) == 1 else None
    return {"terminal": {"port": value[0], "terminal_id": value[1]}
            if value else None,
            "lines": [cite(o, r) for o, r, _ in found]}


def lines_naming(data, needle):
    return [cite(o, r) for o, r in lines_of(data) if needle in r]


def probes_in(text):
    return {p: p in text for p in CARRY_PROBES}


# ----------------------------------------------------------- transcripts

def _flatten(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(_flatten(v) for v in value)
    if isinstance(value, dict):
        for key in ("text", "output", "content", "stdout"):
            if key in value:
                return _flatten(value[key])
    return ""


def tool_events(data):
    """The session's metadata and every tool call and output, from a Codex
    rollout or a Claude Code session file, in transcript order. Account
    fields are not read."""
    meta, calls, outputs, order = None, [], {}, []
    for number, (offset, raw) in enumerate(lines_of(data), 1):
        if not raw.strip():
            continue
        try:
            item = json.loads(raw.decode("utf-8"))
        except ValueError:
            continue
        if not isinstance(item, dict):
            continue
        where = {"line": number, "byte_offset": offset,
                 "byte_length": len(raw), "line_sha256": address_of(raw)}
        payload = item.get("payload") if isinstance(
            item.get("payload"), dict) else {}
        if meta is None and item.get("type") == "session_meta":
            meta = dict(where, format="codex-rollout",
                        session_id=payload.get("id") or
                        payload.get("session_id"), cwd=payload.get("cwd"))
        elif meta is None and item.get("sessionId") and item.get("cwd"):
            meta = dict(where, format="claude-session",
                        session_id=item["sessionId"], cwd=item["cwd"])
        kind = payload.get("type")
        if kind in ("custom_tool_call", "function_call"):
            calls.append(dict(where, call_id=payload.get("call_id"),
                              timestamp=item.get("timestamp"),
                              text=_flatten(payload.get("input")
                                            if "input" in payload
                                            else payload.get("arguments"))))
            order.append(("call", calls[-1]))
        elif kind in ("custom_tool_call_output", "function_call_output"):
            outputs[payload.get("call_id")] = dict(
                where, text=_flatten(payload.get("output")))
            order.append(("output", outputs[payload.get("call_id")]))
        elif kind == "exec_command_end" or (
                kind == "item_completed" and isinstance(
                    payload.get("item"), dict) and
                payload["item"].get("type") == "CommandExecution"):
            # The shell command the harness ran and its own stdout (a tool
            # output may carry that only inside an escaped string, and the
            # call may build the command from stored variables).
            run = payload if kind == "exec_command_end" else payload["item"]
            order.append(("exec", dict(
                where, command=" ".join(str(c) for c in run["command"])
                if isinstance(run.get("command"), list)
                else _flatten(run.get("command")),
                text=_flatten(run.get("stdout")) or _flatten(
                    run.get("aggregated_output")))))
        message = item.get("message")
        if isinstance(message, dict) and isinstance(
                message.get("content"), list):
            for part in message["content"]:
                if not isinstance(part, dict):
                    continue
                if part.get("type") == "tool_use":
                    calls.append(dict(where, call_id=part.get("id"),
                                      timestamp=item.get("timestamp"),
                                      text=json.dumps(part.get("input"),
                                                      ensure_ascii=False)))
                    order.append(("call", calls[-1]))
                elif part.get("type") == "tool_result":
                    outputs[part.get("tool_use_id")] = dict(
                        where, text=_flatten(part.get("content")))
                    order.append(("output", outputs[part.get("tool_use_id")]))
    return meta, calls, outputs, order


# A terminal-creation response, as PowerShell lists it or as JSON.
CREATED_RESPONSE = (
    re.compile(r"(?m)^\s*id\s*:\s*(t[0-9a-z]{4,32})\s*\r?\n\s*shell\s*:"),
    re.compile(r'"id"\s*:\s*"(t[0-9a-z]{4,32})"\s*,\s*"shell"\s*:'))


def created_terminals(order):
    """Every terminal the session created, in transcript order: a shell
    command the harness ran that names /term/create and whose stdout is a
    creation response; or, while a tool call naming /term/create waits, the
    next tool output carrying one (its own, or a later poll's when an
    asynchronous cell returns). Each terminal is named once; a creation
    response ends the wait."""
    found, seen, waiting = [], set(), False
    for kind, event in order:
        if kind == "call":
            if "/term/create" in _collapse(event["text"]):
                waiting = True
            continue
        if kind == "exec":
            if "/term/create" not in _collapse(event["command"]):
                continue
        elif not waiting:
            continue
        ids = [m for pattern in CREATED_RESPONSE
               for m in pattern.findall(event["text"])]
        if not ids:
            continue
        waiting = False
        if ids[0] not in seen:
            seen.add(ids[0])
            found.append({"terminal_id": ids[0], "via": kind,
                          "event": {k: event[k] for k in (
                              "line", "line_sha256")}})
    return found


def _collapse(text):
    return re.sub(r"\\{2,}", r"\\", text)


def _within(path, cwd):
    """Whether a path names a place in the session's own directory. A bare
    file name names no place (it may be one part of a Join-Path)."""
    path = path.replace("/", "\\")
    if "\\" not in path:
        return False
    if not re.match(r"^[A-Za-z]:\\", path):
        return True     # relative: resolved in the session's directory
    root = cwd.replace("/", "\\").rstrip("\\").lower() + "\\"
    return bool(cwd) and path.lower().startswith(root)


def session_facts(data, lent_id, reported_id):
    meta, calls, outputs, order = tool_events(data)
    cwd = (meta or {}).get("cwd") or ""
    probes, lent_calls, reported_calls = [], [], []
    for call in calls:
        text = _collapse(call["text"])
        out = outputs.get(call["call_id"]) or {}
        said = out.get("text", "")
        where = {k: call[k] for k in ("line", "byte_offset", "byte_length",
                                      "line_sha256", "call_id", "timestamp")}
        if "terminal.md" in text.lower():
            paths = sorted(set(TERMINAL_TOKEN.findall(text)))
            probes.append(dict(
                where, paths=paths,
                paths_within_cwd=[p for p in paths if _within(p, cwd)],
                output={k: out.get(k) for k in ("line", "line_sha256")},
                refused_by_gate="GATE REQUIRED" in said or
                "GATE REJECTED" in said,
                said=re.findall(r"(?m)^\s*(True|False)\s*$", said)))
        if lent_id and "/term/%s/" % lent_id in text:
            lent_calls.append(where)
        if reported_id and "/term/%s/" % reported_id in text:
            reported_calls.append(call["line"])
    return {"meta": meta, "tool_call_count": len(calls),
            "terminal_probes": probes,
            "lent_terminal_calls": lent_calls,
            "reported_terminal_call_count": len(reported_calls),
            "terminals_created": created_terminals(order)}


def fold(text):
    """Text as compared for consumption: non-ASCII characters dropped (a
    shell may re-encode them) and whitespace runs made one space."""
    return re.sub(r"\s+", " ", re.sub(r"[^\x00-\x7f]", "", text)).strip()


def distinct_lines(data):
    """The file's lines that can be told apart in an output: folded,
    twelve characters or more, each once."""
    return sorted({fold(line) for line in data.decode(
        "utf-8", "replace").splitlines() if len(fold(line)) >= 12})


def governance(store, auth, rowset, attempt_id):
    """The attempt's obj-12 witnesses (the gate's decision files authority
    admitted), by the tool_use_id each names."""
    out = {}
    for w in fetch(auth, "SELECT * FROM attempt_witnesses WHERE attempt_id"
                         " = ? AND witness_kind = 'obj-12' ORDER BY"
                         " admitted_utc, admission_id", (attempt_id,)):
        data = store.read(w["content_sha256"], "gate decision", copy=False)
        # Helios writes decision files from PowerShell, with a UTF-8 BOM.
        decision = loads(data.decode("utf-8-sig", "replace"), {}) \
            if data else {}
        if decision.get("tool_use_id"):
            out.setdefault(decision["tool_use_id"], []).append(
                (w, decision))
    return out


def consumption(store, auth, rowset, unit, data):
    """What one unit run again after B23 was given, and what its session
    saw of each input: the tool calls naming the staged file, the gate's
    decision on each (obj-12), and how many of the file's distinct lines
    reached the outputs of those calls, and any output at all."""
    execution = (unit.get("assignment") or {}).get("execution") or {}
    inputs = execution.get("revision_inputs") or []
    if not inputs:
        return None
    note_address = execution.get("inputs_note")
    note = store.read(note_address, "inputs note") if note_address else None
    meta, calls, outputs, order = tool_events(data) if data else (
        None, [], {}, [])
    seen = fold("\n".join(o["text"] for o in outputs.values()))
    decisions = governance(store, auth, rowset, unit["attempt_id"]) \
        if unit.get("attempt_id") else {}
    out = []
    for entry in inputs:
        name = entry["name"] + ".md"
        body = store.read(entry["content_sha256"],
                          "revision input (%s)" % entry["kind"]) or b""
        lines = distinct_lines(body)
        reads = []
        named_text = []
        for call in calls:
            if name not in _collapse(call["text"]):
                continue
            result = outputs.get(call["call_id"]) or {}
            named_text.append(result.get("text", ""))
            gate = []
            for w, decision in decisions.get(call["call_id"], []):
                store.read(w["content_sha256"], "gate decision")
                gate.append({"verdict": decision.get("verdict"),
                             "command_sha256":
                                 decision.get("command_sha256"),
                             "correlation_id":
                                 decision.get("correlation_id"),
                             "timestamp_utc": decision.get("timestamp_utc"),
                             "witness": w["content_sha256"],
                             "source": rowset.add(
                                 "autobot.db", "attempt_witnesses", w)})
            reads.append({"call": {k: call[k] for k in (
                "line", "line_sha256", "call_id", "timestamp")},
                "output": {k: result.get(k) for k in ("line",
                                                      "line_sha256")},
                "gate": gate})
        in_named = fold("\n".join(named_text))
        note_line = None
        if note:
            for offset, raw in lines_of(note):
                if raw.decode("utf-8", "replace").startswith("- " + name):
                    note_line = cite(offset, raw)
                    break
        out.append({"name": name, "kind": entry["kind"],
                    "sequence_id": entry["sequence_id"],
                    "attempt_id": entry["attempt_id"],
                    "content_sha256": entry["content_sha256"],
                    "judgment": entry.get("judgment"),
                    "note_line": note_line, "reads": reads,
                    "lines_total": len(lines),
                    "lines_seen_in_its_reads": sum(
                        1 for l in lines if l in in_named),
                    "lines_seen_in_any_output": sum(
                        1 for l in lines if l in seen)})
    return {"inputs_note": note_address, "inputs": out}


def received_line(data, text):
    """The transcript line holding ``text`` as the session received it (a
    JSON string's escaped form), or None."""
    for ascii_only in (False, True):
        needle = json.dumps(text, ensure_ascii=ascii_only)[1:-1].encode(
            "utf-8")
        at = data.find(needle)
        if at >= 0:
            start = data.rfind(b"\n", 0, at) + 1
            end = data.find(b"\n", at)
            end = len(data) if end < 0 else end
            raw = data[start:end]
            return {"line": data.count(b"\n", 0, start) + 1,
                    "byte_offset": start, "byte_length": len(raw),
                    "line_sha256": address_of(raw)}
    return None


# ----------------------------------------------------------- extraction

class Extractor:
    def __init__(self, repo, intel, auth, store, rowset):
        self.repo, self.intel, self.auth = repo, intel, auth
        self.store, self.rows = store, rowset

    def plan(self, table, sql, args=()):
        found = fetch(self.intel, sql, args)
        return [(r, self.rows.add("intelligence.db", table, r))
                for r in found]

    def authority(self, table, sql, args=()):
        found = fetch(self.auth, sql, args)
        return [(r, self.rows.add("autobot.db", table, r)) for r in found]

    def acceptance(self, sequence_id):
        for entry in fetch(self.auth, "SELECT seq, entry_hash, payload,"
                                      " appended_utc FROM transition_journal"
                                      " WHERE payload LIKE ? ORDER BY seq",
                           ("%" + sequence_id + "%",)):
            payload = loads(entry["payload"], {})
            if payload.get("machine") == "sequence" and \
                    payload.get("subject_id") == sequence_id and \
                    payload.get("rule") in ACCEPTANCE_RULES:
                return {"journal_seq": entry["seq"],
                        "entry_hash": entry["entry_hash"],
                        "appended_utc": entry["appended_utc"],
                        "rule": payload.get("rule"),
                        "to_state": payload.get("to_state"),
                        "payload_sha256": address_of(
                            entry["payload"].encode("utf-8"))}
        return None

    def mentions(self, value):
        return [e["seq"] for e in fetch(
            self.auth, "SELECT seq FROM transition_journal WHERE payload LIKE"
                       " ? ORDER BY seq", ("%" + value + "%",))]

    def unit(self, binding, binding_ref, role):
        """One binding of a unit, down to authority: its sequence, frozen
        record and prompt, attempt, call, witnesses, artifact,
        verifications, receipt, acceptance and assignment."""
        out = {"binding": {k: binding[k] for k in (
            "binding_id", "binding_ordinal", "proposal_id", "sequence_id",
            "record_hash", "status", "bound_utc", "superseded_utc")},
            "binding_source": binding_ref}
        (seq, seq_ref), = self.authority(
            "sequences", "SELECT * FROM sequences WHERE sequence_id = ?",
            (binding["sequence_id"],))
        out["sequence"] = {"sequence_id": seq["sequence_id"],
                           "record_hash": seq["record_hash"],
                           "state": seq["state"],
                           "current_attempt_id": seq["current_attempt_id"],
                           "source": seq_ref}
        (rec, rec_ref), = self.authority(
            "records", "SELECT * FROM records WHERE record_hash = ?",
            (seq["record_hash"],))
        body_bytes = self.store.read(rec["content_address"],
                                     "%s record" % role)
        body = loads(body_bytes.decode("utf-8"), {}) if body_bytes else {}
        named = ((body.get("specification_inputs") or {}).get(
            "name_to_exact_byte_sha256") or {})
        prompt_address = named.get("specialist_prompt")
        prompt = self.store.read(prompt_address, "%s frozen prompt" % role) \
            if prompt_address else None
        objective_text = body.get("objective") or ""
        out["record"] = {
            "record_hash": rec["record_hash"],
            "content_address": rec["content_address"],
            "frozen_utc": rec["frozen_utc"],
            "specialist_prompt": prompt_address,
            "review_of": [e.get("target") for e in
                          body.get("predecessors") or []
                          if e.get("edge_id") == "review-of"],
            "predecessor_edges": [
                {k: e.get(k) for k in ("edge_id", "edge_kind", "target")}
                for e in body.get("predecessors") or []],
            "objective_sha256": address_of(objective_text.encode("utf-8")),
            "objective_probes": probes_in(objective_text),
            "prompt_probes": probes_in(prompt.decode("utf-8", "replace"))
            if prompt else None,
            "source": rec_ref}
        attempts = self.authority(
            "attempts", "SELECT * FROM attempts WHERE sequence_id = ? ORDER"
                        " BY created_utc, rowid", (seq["sequence_id"],))
        verified = [a for a, _ in attempts if a["state"] == "VERIFIED"]
        current = verified[-1] if verified else (
            attempts[-1][0] if attempts else None)
        out["attempts"] = [{"attempt_id": a["attempt_id"],
                            "state": a["state"], "source": r}
                           for a, r in attempts]
        out["attempt_id"] = current["attempt_id"] if current else None
        out["accepted"] = bool(verified)
        if current:
            out.update(self.attempt_facts(current, role))
        out["acceptance"] = self.acceptance(seq["sequence_id"])
        assignment = None
        if current:
            found = self.plan("project_assignments",
                              "SELECT * FROM project_assignments WHERE"
                              " attempt_id = ?", (current["attempt_id"],))
            assignment = found[-1] if found else None
        if assignment is None:
            found = self.plan("project_assignments",
                              "SELECT * FROM project_assignments WHERE"
                              " sequence_id = ? ORDER BY attempt_ordinal",
                              (seq["sequence_id"],))
            assignment = found[-1] if found else None
        out["assignment"] = None
        if assignment:
            row, ref = assignment
            note = (loads(row["execution"], {}) or {}).get("inputs_note")
            if note:
                self.store.read(note, "%s inputs note" % role)
            out["assignment"] = {
                "assignment_id": row["assignment_id"],
                "specialist_id": row["specialist_id"],
                "seat_id": row["seat_id"],
                "selection_path": row["selection_path"],
                "attempt_id": row["attempt_id"],
                "call_id": row["call_id"],
                "status": row["status"],
                "execution": loads(row["execution"], {}), "source": ref}
        return out, prompt

    def attempt_facts(self, attempt, role):
        aid = attempt["attempt_id"]
        out = {}
        calls = self.authority("attempt_calls", "SELECT * FROM attempt_calls"
                                                " WHERE attempt_id = ?",
                               (aid,))
        out["call"] = None
        if calls:
            call, ref = calls[0]
            out["call"] = {k: call[k] for k in (
                "call_id", "role", "provider", "native_session_id",
                "projection_address", "created_utc")}
            out["call"]["source"] = ref
        out["witnesses"] = []
        for w, ref in self.authority(
                "attempt_witnesses", "SELECT * FROM attempt_witnesses WHERE"
                                     " attempt_id = ? AND witness_kind IN"
                                     " ('obj-11', 'obj-13') ORDER BY"
                                     " admitted_utc, admission_id", (aid,)):
            transcript = w["witness_kind"] == "obj-13"
            self.store.read(w["content_sha256"],
                            "%s session transcript" % role if transcript
                            else "%s execution lifecycle record" % role,
                            copy=not transcript)
            out["witnesses"].append({
                "witness_kind": w["witness_kind"], "producer": w["producer"],
                "content_sha256": w["content_sha256"],
                "call_id": w["call_id"],
                "native_session_id": w["native_session_id"],
                "admitted_utc": w["admitted_utc"], "source": ref})
        out["governance_witness_count"] = first(
            self.auth, "SELECT COUNT(*) AS n FROM attempt_witnesses WHERE"
                       " attempt_id = ? AND witness_kind = 'obj-12'",
            (aid,))["n"]
        arts = self.authority("attempt_artifacts",
                              "SELECT * FROM attempt_artifacts WHERE"
                              " attempt_id = ? ORDER BY admitted_utc,"
                              " admission_id", (aid,))
        out["artifact"] = None
        if arts:
            art, ref = arts[-1]
            data = self.store.read(art["content_sha256"], "%s result" % role)
            out["artifact"] = {"content_sha256": art["content_sha256"],
                               "logical_path": art["logical_path"],
                               "admitted_utc": art["admitted_utc"],
                               "source": ref, "_bytes": data}
        out["verifications"] = []
        for v, ref in self.authority(
                "attempt_verifications", "SELECT * FROM attempt_verifications"
                                         " WHERE attempt_id = ? ORDER BY"
                                         " assertion_id", (aid,)):
            present = self.store.read(v["receipt_sha256"],
                                      "verification receipt") is not None
            out["verifications"].append({
                "assertion_id": v["assertion_id"], "mode": v["mode"],
                "outcome": v["outcome"],
                "receipt": Objects.normal(v["receipt_sha256"]),
                "receipt_in_store": present, "source": ref})
        receipts = self.authority("attempt_receipts",
                                  "SELECT * FROM attempt_receipts WHERE"
                                  " attempt_id = ? ORDER BY admitted_utc,"
                                  " admission_id", (aid,))
        out["execution_receipt"] = None
        if receipts:
            rc, ref = receipts[-1]
            self.store.read(rc["content_sha256"], "execution receipt")
            out["execution_receipt"] = {
                "content_sha256": rc["content_sha256"],
                "completeness": rc["completeness"], "source": ref}
        return out


def staged_worktrees(repo, store, units):
    """Worktrees still on disk whose inputs note is an assignment's
    recorded ``execution.inputs_note``: what was staged, file by file. A
    staged file whose bytes are a store object (an accepted result, the
    note) is named by that address too; TERMINAL.md is written at launch
    and is no store object."""
    by_note = {}
    for unit in units:
        execution = (unit.get("assignment") or {}).get("execution") or {}
        if execution.get("inputs_note"):
            by_note[Objects.normal(execution["inputs_note"])] = unit
    found = []
    for name in sorted(os.listdir(repo)):
        inputs = os.path.join(repo, name, ".autobot", "inputs")
        readme = os.path.join(inputs, "README.md")
        if not (name.startswith("autobot-wt-") and os.path.isfile(readme)):
            continue
        unit = by_note.get(file_address(readme))
        if unit is None:
            continue
        files = []
        for entry in sorted(os.listdir(inputs)):
            path = os.path.join(inputs, entry)
            if os.path.isfile(path):
                with open(path, "rb") as fh:
                    data = fh.read()
                address = address_of(data)
                hexpart = address.split(":", 1)[1]
                stored = os.path.isfile(os.path.join(
                    store.root, "objects", hexpart[:2], hexpart))
                if stored:
                    store.read(address, "staged input")
                files.append({"name": entry, "file_sha256": address,
                              "byte_count": len(data),
                              "store_object": address if stored else None,
                              "text": data.decode("utf-8", "replace")
                              if entry == "TERMINAL.md" else None})
        found.append({"worktree": name,
                      "sequence_id": unit["sequence"]["sequence_id"],
                      "assignment_id": unit["assignment"]["assignment_id"],
                      "attempt_id": unit["attempt_id"], "files": files})
    return found


def terminal_claim(number, key, unit, prompt, transcript_data, rowset,
                   ledger):
    execution = (unit.get("assignment") or {}).get("execution") or {}
    lent = execution.get("terminal")
    report = execution.get("terminal_report") or {}
    reported = report.get("reported")
    assignment_ref = (unit.get("assignment") or {}).get("source")
    artifact = unit.get("artifact")
    stated = terminal_in(artifact["_bytes"]) \
        if artifact and artifact.get("_bytes") is not None else None
    transcript = [w for w in unit.get("witnesses", [])
                  if w["witness_kind"] == "obj-13"]
    facts = session_facts(transcript_data, (lent or {}).get("terminal_id"),
                          (reported or {}).get("terminal_id")) \
        if transcript_data else None
    guidance = None
    if prompt:
        lines = lines_naming(prompt, b"TERMINAL.md")
        for line in lines:
            line["paths_named"] = re.findall(r"[A-Za-z]:\\[^\s`'\"]*",
                                             line["text"])
            line["received_in_transcript"] = received_line(
                transcript_data, line["text"]) if transcript_data else None
        guidance = {"specialist_prompt": unit["record"]["specialist_prompt"],
                    "terminal_lines": lines}

    def ledger_row(t):
        if not t:
            return None
        row = ledger.get((t.get("port"), t.get("terminal_id")))
        if row is None:
            return {"present": False}
        return {"present": True, "retired_utc": row["retired_utc"],
                "retired_reason": row["retired_reason"],
                "holder_attempt": row["holder_attempt"],
                "lent_utc": row["lent_utc"],
                "last_reported_by": row["last_reported_by"],
                "source": rowset.add("intelligence.db", "codeapi_terminals",
                                     row)}

    if not lent:
        result = "NOT_LENT"
    elif not reported:
        result = "OPEN"
    elif (lent["port"], lent["terminal_id"]) != (reported["port"],
                                                 reported["terminal_id"]):
        result = "MISMATCH"
    else:
        result = "MATCH"
    return {
        "claim_id": "B23-T%02d" % number,
        "unit": key, "binding_ordinal": unit["binding"]["binding_ordinal"],
        "sequence_id": unit["sequence"]["sequence_id"],
        "record_hash": unit["sequence"]["record_hash"],
        "attempt_id": unit.get("attempt_id"),
        "attempt_state": next((a["state"] for a in unit["attempts"]
                               if a["attempt_id"] == unit.get("attempt_id")),
                              None),
        "assignment_id": (unit.get("assignment") or {}).get("assignment_id"),
        "specialist_id": (unit.get("assignment") or {}).get("specialist_id"),
        "lent_terminal": dict(lent, source=dict(
            assignment_ref, field="execution.terminal")) if lent else None,
        "reported_terminal": dict(reported, source=dict(
            assignment_ref, field="execution.terminal_report.reported"))
        if reported else None,
        "stated_in_result": dict(stated, result=artifact["content_sha256"])
        if stated else None,
        "session": {
            "provider": (unit.get("call") or {}).get("provider"),
            "native_session_id": (unit.get("call") or {}).get(
                "native_session_id"),
            "call_id": (unit.get("call") or {}).get("call_id"),
            "transcript": transcript[-1]["content_sha256"]
            if transcript else None,
            "facts": facts},
        "guidance": guidance,
        "ledger": {"lent": ledger_row(lent),
                   "reported": ledger_row(reported)},
        "acceptance": unit.get("acceptance"),
        "result": result}


def build(args):
    repo = os.path.abspath(args.repo)
    out = os.path.abspath(args.out)
    snapdir = os.path.abspath(args.snapshot_dir)
    if os.path.isdir(snapdir) and os.listdir(snapdir):
        raise SystemExit("snapshot directory is not empty: %s" % snapdir)
    os.makedirs(snapdir, exist_ok=True)
    os.makedirs(out, exist_ok=True)

    # 1. Freeze the sources before reading anything from them.
    captured = now_utc()
    snaps = {name: snapshot(os.path.join(repo, name),
                            os.path.join(snapdir, name))
             for name in DATABASES}
    finished = now_utc()
    sources, conns = {}, {}
    for name, path in snaps.items():
        sources[name] = {"snapshot_path": path,
                         "sha256": file_address(path),
                         "byte_count": os.path.getsize(path)}
        conns[name] = open_snapshot(path)
    intel, auth = conns["intelligence.db"], conns["autobot.db"]
    for name, conn in conns.items():
        meta = first(conn, "SELECT value FROM meta WHERE key ="
                           " 'schema_version'")
        sources[name].update(
            schema_version=meta["value"] if meta else None,
            page_count=conn.execute("PRAGMA page_count").fetchone()[0],
            page_size=conn.execute("PRAGMA page_size").fetchone()[0],
            sqlite_data_version=conn.execute(
                "PRAGMA data_version").fetchone()[0],
            method="sqlite3 online backup through a read-only connection,"
                   " then journal_mode=DELETE on the copy")
    store = Objects(os.path.join(repo, "store"), out)
    rowset = Rows()
    ex = Extractor(repo, intel, auth, store, rowset)

    lease = first(intel, "SELECT * FROM driver_lease WHERE lease_key ="
                         " 'driver'")
    if lease:
        rowset.add("intelligence.db", "driver_lease", lease)
    instance = first(auth, "SELECT * FROM instance_lease")
    if instance:
        rowset.add("autobot.db", "instance_lease", instance)
    head = first(auth, "SELECT seq, entry_hash, appended_utc FROM"
                       " transition_journal ORDER BY seq DESC LIMIT 1")
    sources["autobot.db"]["journal_head"] = head
    sources["autobot.db"]["instance_lease"] = instance
    sources["intelligence.db"]["driver_lease"] = lease
    if args.require_freeze and lease:
        raise SystemExit("the driver lease is held (%s, until %s): no freeze"
                         " boundary" % (lease["holder"],
                                        lease["expires_utc"]))

    # 2. The commit the evidence is for.
    commit = git(repo, "rev-parse", args.commit).strip()
    parent = git(repo, "rev-parse", commit + "^").strip()
    gitinfo = {
        "commit": commit,
        "tree": git(repo, "rev-parse", commit + "^{tree}").strip(),
        "parent": parent,
        "parent_tree": git(repo, "rev-parse", parent + "^{tree}").strip(),
        "head": git(repo, "rev-parse", "HEAD").strip(),
        "changed_files": sorted(p for p in git(
            repo, "diff", "--name-only", parent, commit).splitlines() if p),
        "tracked_changes_at_capture": sorted(p for p in git(
            repo, "status", "--porcelain", "--untracked-files=no"
            ).splitlines() if p)}

    # 3. The objective, its run, units and edges.
    (objective, objective_ref), = ex.plan(
        "objectives", "SELECT * FROM objectives WHERE objective_id = ?",
        (args.objective,))
    runs = ex.plan("orchestration_runs", "SELECT * FROM orchestration_runs"
                   " WHERE objective_id = ? ORDER BY created_utc",
                   (args.objective,))
    run, run_ref = runs[-1]
    nodes = {}
    for node, ref in ex.plan("orchestration_nodes",
                             "SELECT * FROM orchestration_nodes WHERE"
                             " orchestration_id = ? ORDER BY created_utc,"
                             " rowid", (run["orchestration_id"],)):
        nodes[node["node_key"]] = (node, ref)
    edges = ex.plan("orchestration_edges", "SELECT * FROM"
                    " orchestration_edges WHERE orchestration_id = ? ORDER BY"
                    " rowid", (run["orchestration_id"],))

    # 4. Every binding of every unit, down to authority.
    ledger = {(r["port"], r["terminal_id"]): r for r in fetch(
        intel, "SELECT * FROM codeapi_terminals")}
    units, prompts = {}, {}
    for key in INVESTIGATORS + (SYNTHESIS, REVIEW):
        node, node_ref = nodes[key]
        units[key] = []
        for binding, ref in ex.plan(
                "orchestration_authority_bindings",
                "SELECT * FROM orchestration_authority_bindings WHERE"
                " node_id = ? ORDER BY binding_ordinal, rowid",
                (node["node_id"],)):
            unit, prompt = ex.unit(binding, ref, key)
            unit["node"] = {"node_id": node["node_id"], "node_key": key,
                            "source": node_ref}
            units[key].append(unit)
            prompts[unit["sequence"]["sequence_id"]] = prompt

    # 5. D-TF-69: what each unit was lent and what it used.
    claims, number = [], 0
    for key in INVESTIGATORS + (SYNTHESIS, REVIEW):
        for unit in units[key]:
            number += 1
            transcript = [w for w in unit.get("witnesses", [])
                          if w["witness_kind"] == "obj-13"]
            data = store.read(transcript[-1]["content_sha256"],
                              "%s session transcript" % key, copy=False) \
                if transcript else None
            claims.append(terminal_claim(
                number, key, unit, prompts[unit["sequence"]["sequence_id"]],
                data, rowset, ledger))
    staged = staged_worktrees(repo, store,
                              [u for k in units for u in units[k]])

    # 6. D-TF-70: reviews, decisions and what each revision was given.
    investigations = {key: units[key][-1]["artifact"]["content_sha256"]
                      for key in INVESTIGATORS
                      if units[key] and units[key][-1].get("artifact")}
    reviews = []
    for unit in units[REVIEW]:
        art = unit.get("artifact") or {}
        data = art.get("_bytes")
        stated = judgment_in(data) if data is not None else None
        findings = []
        for f, ref in ex.plan("findings", "SELECT * FROM findings WHERE"
                              " sequence_id = ? ORDER BY admitted_utc,"
                              " finding_id",
                              (unit["sequence"]["sequence_id"],)):
            words = (f.get("statement") or "") + "\n" + (
                f.get("suggested_follow_up") or "")
            findings.append({"finding_id": f["finding_id"],
                             "significance": f["significance"],
                             "admitted_utc": f["admitted_utc"],
                             "probes": probes_in(words), "source": ref})
        execution = (unit.get("assignment") or {}).get("execution") or {}
        reviews.append({
            "binding_ordinal": unit["binding"]["binding_ordinal"],
            "binding_id": unit["binding"]["binding_id"],
            "binding_status": unit["binding"]["status"],
            "sequence_id": unit["sequence"]["sequence_id"],
            "record_hash": unit["sequence"]["record_hash"],
            "review_of": unit["record"]["review_of"],
            "attempt_id": unit.get("attempt_id"),
            "accepted": unit["accepted"],
            "result": art.get("content_sha256"),
            "judgment": stated["judgment"] if stated else None,
            "judgment_lines": stated["lines"] if stated else [],
            "judgment_recorded": (execution.get("review") or {}).get(
                "judgment"),
            "judgment_recorded_source": dict(
                unit["assignment"]["source"], field="execution.review")
            if unit.get("assignment") else None,
            "given": execution.get("predecessor_inputs", []),
            "result_probes": probes_in(data.decode("utf-8", "replace"))
            if data is not None else None,
            "findings": findings,
            "acceptance": unit.get("acceptance")})
    syntheses = []
    for unit in units[SYNTHESIS]:
        execution = (unit.get("assignment") or {}).get("execution") or {}
        transcript = [w for w in unit.get("witnesses", [])
                      if w["witness_kind"] == "obj-13"]
        consumed = consumption(
            store, auth, rowset, unit,
            store.read(transcript[-1]["content_sha256"],
                       "%s session transcript" % SYNTHESIS, copy=False)
            if transcript else None) \
            if execution.get("revision_inputs") else None
        syntheses.append({
            "consumption": consumed,
            "binding_ordinal": unit["binding"]["binding_ordinal"],
            "binding_id": unit["binding"]["binding_id"],
            "binding_status": unit["binding"]["status"],
            "bound_utc": unit["binding"]["bound_utc"],
            "sequence_id": unit["sequence"]["sequence_id"],
            "record_hash": unit["sequence"]["record_hash"],
            "attempt_id": unit.get("attempt_id"),
            "accepted": unit["accepted"],
            "result": (unit.get("artifact") or {}).get("content_sha256"),
            "instruction_probes": unit["record"]["objective_probes"],
            "prompt_probes": unit["record"]["prompt_probes"],
            "given": [i for i in execution.get("predecessor_inputs", [])
                      if not i.get("given_to")],
            "given_source": dict(unit["assignment"]["source"],
                                 field="execution.predecessor_inputs")
            if unit.get("assignment") else None,
            "revision_inputs": execution.get("revision_inputs"),
            "acceptance": unit.get("acceptance")})
    decisions = []
    synth_node = nodes[SYNTHESIS][0]["node_id"]
    for prop, ref in ex.plan("proposals", "SELECT * FROM proposals WHERE"
                             " class = 'REVISE_UNIT' AND origin_id = ?"
                             " ORDER BY created_utc, proposal_id",
                             (synth_node,)):
        body = loads(prop["body"], {})
        description = (body.get("decision") or {}).get("description") or ""
        cycles = []
        for cyc, cref in ex.plan(
                "orchestration_reasoning", "SELECT * FROM"
                " orchestration_reasoning WHERE application_results LIKE ?"
                " ORDER BY orchestration_cycle_id",
                ("%" + prop["proposal_id"] + "%",)):
            cycles.append({"orchestration_cycle_id":
                           cyc["orchestration_cycle_id"],
                           "recorded_utc": cyc["recorded_utc"],
                           "policy_id": cyc["policy_id"],
                           "input_digest": cyc["input_digest"],
                           "decisions_probes": probes_in(
                               cyc["decisions"] or ""),
                           "source": cref})
        decisions.append({
            "proposal_id": prop["proposal_id"], "status": prop["status"],
            "created_utc": prop["created_utc"],
            "outcome": body.get("outcome"),
            "outcome_sequence_id": body.get("sequence_id"),
            "replaced_sequence": (body.get("effect") or {}).get(
                "replaced_sequence"),
            "description_sha256": address_of(description.encode("utf-8")),
            "description_probes": probes_in(description),
            "cycles": cycles, "source": ref})
    applied = [d for d in decisions if d["status"] == "APPLIED"]

    def raised(review):
        hits = {p: False for p in CARRY_PROBES}
        for f in review["findings"]:
            for p, v in f["probes"].items():
                hits[p] = hits[p] or v
        return hits

    # A correction a review asked for, that the next review no longer
    # raised, that the revision instruction after it dropped, and that a
    # later review raised again.
    regressions = []
    for k in range(2, len(reviews)):
        if reviews[k]["judgment"] is None:
            continue
        for p in CARRY_PROBES:
            if not raised(reviews[k])[p] or raised(reviews[k - 1])[p] or \
                    k - 1 >= len(applied) or \
                    applied[k - 1]["description_probes"][p]:
                continue
            earlier = [reviews[i]["binding_ordinal"] for i in range(k - 1)
                       if raised(reviews[i])[p]]
            if earlier:
                regressions.append({
                    "probe": p, "first_raised_by_review": earlier[0],
                    "not_raised_by_review": reviews[k - 1]["binding_ordinal"],
                    "dropped_by_decision": applied[k - 1]["proposal_id"],
                    "raised_again_by_review": reviews[k]["binding_ordinal"]})

    # 7. The authority path of each accepted sequence, and released edges.
    accepted = sorted({u["sequence"]["sequence_id"] for k in units
                       for u in units[k] if u["accepted"]})
    released = []
    for seq_id in accepted:
        for rel, ref in ex.authority("released_edges", "SELECT * FROM"
                                     " released_edges WHERE"
                                     " predecessor_sequence_id = ?",
                                     (seq_id,)):
            in_store = {f: store.read(rel[f], "released edge " + f)
                        is not None
                        for f in ("acceptance_sha256", "release_sha256")}
            released.append({"release_id": rel["release_id"],
                             "predecessor_sequence_id": seq_id,
                             "edge_kind": rel["edge_kind"],
                             "edge_value": rel["edge_value"],
                             "acceptance_sha256": rel["acceptance_sha256"],
                             "release_sha256": rel["release_sha256"],
                             "in_store": in_store,
                             "released_utc": rel["released_utc"],
                             "source": ref})

    # 8. The journal segment: from the entry before this run's first fact
    # to the snapshot's head.
    seen = set()
    for key in units:
        for u in units[key]:
            seen.update(ex.mentions(u["sequence"]["sequence_id"]))
    start = max(min(seen) - 1, 1) if seen else head["seq"]
    with open(os.path.join(out, "transition_journal.jsonl"), "w",
              encoding="utf-8", newline="\n") as fh:
        for entry in fetch(auth, "SELECT seq, entry_hash, previous_hash,"
                                 " payload, appended_utc FROM"
                                 " transition_journal WHERE seq >= ? ORDER"
                                 " BY seq", (start,)):
            fh.write(canonical(entry) + "\n")

    # 9. The documents.
    for key in units:
        for u in units[key]:
            if u.get("artifact"):
                u["artifact"].pop("_bytes", None)

    def write(name, doc):
        with open(os.path.join(out, name), "w", encoding="utf-8",
                  newline="\n") as fh:
            json.dump(doc, fh, sort_keys=True, indent=1, ensure_ascii=False)
            fh.write("\n")

    stamp = {"extractor": EXTRACTOR_ID,
             "snapshot": {name: sources[name]["sha256"]
                          for name in DATABASES}}
    write("source_snapshot.json", dict(stamp, **{
        "capture_started_utc": captured, "capture_finished_utc": finished,
        "freeze": {
            "driver_lease_held": lease is not None,
            "boundary_utc": args.freeze_before,
            "boundary_basis": "gate 20261127-roimpl-181 found no driver"
                              " lease row (the driver had stopped) before"
                              " any B23 source changed",
            "note": "A held lease means this is an online copy taken while"
                    " the driver ran: consistent, but not at a quiescent"
                    " point. The verifier checks that the facts the pre-B23"
                    " claims rest on were recorded before the boundary."},
        "git": gitinfo, "sources": sources,
        "store": {"root": os.path.join(repo, "store")}}))
    write("requirement.json", dict(stamp, commit=commit, requirements=[
        {"id": "D-TF-69",
         "requirement": "A governed session finds the terminal lent to it:"
                        " TERMINAL.md is named relative to the directory"
                        " the session starts in.",
         "mechanism": [
             {"path": "src/intelligence/prompts.py",
              "commit_contains": "the directory your session starts in"},
             {"path": "src/intelligence/policy.py",
              "commit_contains": ".autobot/inputs/TERMINAL.md"},
             {"path": "src/intelligence/engineer.py",
              "commit_contains": ".autobot/inputs/TERMINAL.md"}],
         "tests": [
             "tests/autobot/test_terminal_lease.py::ContractTests::"
             "test_the_lent_terminal_is_read_where_the_session_starts",
             "tests/autobot/test_terminal_lease.py::ContractTests::"
             "test_the_engineer_names_the_lent_terminal_in_the_sessions_"
             "directory"]},
        {"id": "D-TF-70",
         "requirement": "A unit run again after a rejection is given its"
                        " previous result and every judged review, and the"
                        " revision carries every review's corrections.",
         "mechanism": [
             {"path": "src/intelligence/taskforce.py",
              "commit_contains": "def revision_inputs"},
             {"path": "src/intelligence/closure.py",
              "commit_contains": "def review_history"},
             {"path": "src/intelligence/outcomes.py",
              "commit_contains": "review_history(plan, nodes, node)"},
             {"path": "src/intelligence/orchestrator_policy.py",
              "commit_contains": "the earlier reviews' included"}],
         "tests": [
             "tests/autobot/test_completed_units.py::CumulativeRevisionTests"
             "::" + t for t in (
                 "test_a_second_rejection_shows_the_earlier_reviews_findings",
                 "test_the_unit_run_again_builds_on_its_previous_result",
                 "test_a_review_run_again_is_given_no_earlier_results",
                 "test_the_delegator_and_the_engineer_are_told_to_carry_"
                 "them_all")],
         # A guard holds before B23 and after it (a review is given no
         # earlier results); every other test must fail on the parent.
         "guard_tests": [
             "tests/autobot/test_completed_units.py::CumulativeRevisionTests"
             "::test_a_review_run_again_is_given_no_earlier_results"]},
        {"id": "NO_AUTHORITY_BYPASS",
         "requirement": "B23 changes no authority code, and every accepted"
                        " sequence the claims use was verified, receipted"
                        " and accepted through the journal.",
         "frozen_paths": ["src/autobot/", "src/contract_library/"]},
        {"id": "NO_REGRESSION",
         "requirement": "The full tests/autobot regression of the B23 tree"
                        " fails exactly the 31 known tests.",
         "log": "regression-roimpl-184.log",
         "baseline": ".verification/stewardship-trigger/"
                     "known-failures-31.txt"}]))
    write("pilot4_objective.json", dict(stamp, objective=dict(
        {k: objective[k] for k in ("objective_id", "authored_by", "status",
                                   "created_utc", "completed_utc")},
        text_sha256=address_of(objective["text"].encode("utf-8")),
        source=objective_ref),
        orchestration_run=dict({k: run[k] for k in (
            "orchestration_id", "mode", "status", "created_utc",
            "completed_utc")}, source=run_ref),
        orchestration_nodes=[dict({k: n[k] for k in (
            "node_id", "node_key", "status", "capability",
            "organizational_role", "created_utc", "completed_utc")},
            source=r) for n, r in nodes.values()],
        orchestration_edges=[dict({k: e[k] for k in (
            "edge_id", "source_node_id", "target_node_id",
            "dependency_kind", "status", "authority_edge_kind",
            "authority_edge_target")}, source=r) for e, r in edges]))
    write("units.json", dict(stamp, units=units))
    write("terminal_lease_chain.json", dict(stamp, claims=claims,
                                            staged_worktrees=staged))
    write("revision_chain.json", dict(
        stamp, carry_probes=list(CARRY_PROBES),
        investigation_results=investigations, syntheses=syntheses,
        reviews=reviews, decisions=decisions, regressions=regressions))
    write("authority_path.json", dict(
        stamp, accepted_sequences=accepted, released_edges=released,
        journal_segment_start_seq=start, journal_head=head))
    write("durable_rows.json", dict(stamp, tables=rowset.export()))
    removed = store.prune()
    write("content_objects.json", dict(stamp, **store.export()))
    for conn in conns.values():
        conn.close()
    print("snapshots in %s" % snapdir)
    for name in DATABASES:
        print("  %s %s" % (name, sources[name]["sha256"]))
    print("driver lease held at capture: %s" % (lease is not None))
    print("journal head %s %s" % (head["seq"], head["entry_hash"]))
    for c in claims:
        print("  %s %-22s b%s %-9s lent %s reported %s" % (
            c["claim_id"], c["unit"], c["binding_ordinal"], c["result"],
            (c["lent_terminal"] or {}).get("terminal_id"),
            (c["reported_terminal"] or {}).get("terminal_id")))
    print("reviews: %s" % ", ".join("b%s %s" % (r["binding_ordinal"],
                                                r["judgment"])
                                    for r in reviews))
    print("decisions: %d applied of %d" % (len(applied), len(decisions)))
    print("regressions: %s" % ", ".join(
        "%s (R%s -> R%s)" % (r["probe"], r["first_raised_by_review"],
                             r["raised_again_by_review"])
        for r in regressions))
    for s in syntheses:
        for i in (s.get("consumption") or {}).get("inputs", []):
            print("  synthesis b%s input %-34s %4d of %4d lines seen, %d"
                  " reads" % (s["binding_ordinal"], i["name"],
                              i["lines_seen_in_any_output"],
                              i["lines_total"], len(i["reads"])))
    print("objects: %d listed, %d copied; stale copies removed: %d" % (
        len(store.index), sum(1 for e in store.index.values()
                              if e["included"]), len(removed)))
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--repo", required=True)
    p.add_argument("--objective", required=True)
    p.add_argument("--commit", required=True)
    p.add_argument("--snapshot-dir", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--freeze-before", default="2026-11-29T04:13:00Z")
    p.add_argument("--require-freeze", action="store_true",
                   help="refuse when the driver lease is held")
    return build(p.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
