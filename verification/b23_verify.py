"""Independent verifier for the B23 evidence package (2026-11-29).

A second implementation, on purpose. It imports nothing of Autobot and
nothing of ``verification/b23_extract.py``. From the frozen snapshots the
package names, the content store and git, it re-derives by its own reading
every fact the package states: the rows, the objects, the journal chain,
the terminal chain of every unit (D-TF-69) and the revision chain of the
synthesis (D-TF-70). Then it compares. A package fact that differs from
the re-derived one is a failure with a reason code. Separately, it checks
that each link of the two causal chains holds in the re-derived facts.

``--matrix`` plants one fault at a time into a copy of the package; each
must be caught for its expected reason. ``--run-tests`` runs B23's own
tests on the commit's tree and on its parent's (with B23's test files), so
the mechanism is shown to be what the tests detect. ``--full-regression``
runs tests/autobot on the commit's tree, extracted from git. ``--write``
records the results, the reconciliation and the manifest in the package.

    python verification/b23_verify.py --package .verification/b23
        --repo C:/Users/dimas/swarm-coordinator --matrix --write

v2 (the operator's "Yes, extend it", 2026-11-29) checks a package from the
v2 extractor for B24 and B25 as well, by the same method: its own cut of
each staged file into parts, its own reading of the inputs notes and of
each revision's result, the worktrees still on disk, and git for each
fix's commit and era. Rows D-TF-71 (the lent terminal's exact path),
D-TF-72 (staged parts, and what a revision read through them) and D-TF-73
(the citation rule) join the reconciliation, each with its own commit's
mechanism and tests. A v1 package is checked as before.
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

VERIFIER_ID = "b23-evidence-verifier/v2"
INVESTIGATORS = ("record_and_trace", "search_surfaces", "digest_traversal",
                 "currency_and_runtime")
SYNTHESIS = "command_synthesis"
REVIEW = "review_command_synthesis"
UNIT_ORDER = INVESTIGATORS + (SYNTHESIS, REVIEW)
ACCEPTING_RULES = ("t-s14", "t-s20")
JOURNAL_DOMAIN = b"autobot/journal/transition/v1\n"
JUDGMENT_WORDS = ("ACCEPT", "ACCEPT_WITH_NOTES", "REJECT")
JUDGMENT_LINE = re.compile(
    r"^[\s*`>]*AUTOBOT_REVIEW_JUDGMENT\s*:(.*?)[\s*`>]*$")
TERMINAL_LINE = re.compile(r"^[\s*`>]*AUTOBOT_TERMINAL\s*:(.*?)[\s*`>]*$")
TABLE_NAME = re.compile(r"^[a-z_]+$")
GENERATED = ("source_snapshot.json", "requirement.json",
             "pilot4_objective.json", "units.json",
             "terminal_lease_chain.json", "revision_chain.json",
             "authority_path.json", "durable_rows.json",
             "content_objects.json")
GENERATED_V2 = GENERATED + ("staging_chain.json",)
OUTPUTS = ("independent_validation.json", "adversarial_matrix.json",
           "claim_reconciliation.json")
ADDRESS_FIELDS = ("content_sha256", "content_address", "specialist_prompt",
                  "transcript", "result", "receipt")
# v2: B24 and B25 as a unit's prompt, staging and note show them.
B24_MARK = b".autobot/inputs/TERMINAL.md, in your working directory"
PART_BYTES = 16000
B25_MARK = b"Your result's reviewer is given your result"
B25_WITH_INPUTS = b"and the accepted results above it rests on"
ORDINALS = ("first", "second", "third", "fourth", "fifth", "sixth",
            "seventh", "eighth", "ninth", "tenth")
PARTS_SENTENCE = re.compile(
    r"At (\d+) bytes and (\d+) lines it is longer than one tool output"
    r" shows, so it is also here in (\d+) parts: read (\S+)\.md to (\S+)\.md"
    r" in order")


# ---------------------------------------------------------------- basics

def digest(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def canon(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False)


def read_json(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))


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


def git_out(repo, *args, binary=False):
    done = subprocess.run(
        ["git", "-c", "safe.directory=" + repo.replace("\\", "/"), "-C",
         repo] + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if done.returncode != 0:
        return None
    return done.stdout if binary else done.stdout.decode("utf-8", "replace")


def entry_hash(payload_text, previous):
    """D-29: SHA-256 over the journal domain and the canonical entry
    {"payload": ..., "previous": ...}; genesis has no previous. The stored
    payload text is the payload's canonical bytes."""
    body = '{"payload":' + payload_text
    if previous is not None:
        body += ',"previous":' + json.dumps(previous)
    return digest(JOURNAL_DOMAIN + (body + "}").encode("utf-8"))


class Failures:
    def __init__(self):
        self.items = []

    def add(self, code, where, detail=""):
        self.items.append({"code": code, "where": where,
                           "detail": str(detail)[:400]})

    def same(self, code, where, stated, derived):
        if canon(stated) != canon(derived):
            self.add(code, where, "package %s, re-derived %s" % (
                canon(stated)[:180], canon(derived)[:180]))

    def codes(self):
        return sorted({f["code"] for f in self.items})


# ---------------------------------------------------- external sources

class Snapshot:
    def __init__(self, path):
        self.path = path
        self.conn = sqlite3.connect(
            "file:" + pathname2url(os.path.abspath(path)) +
            "?mode=ro&immutable=1", uri=True)
        self.conn.row_factory = sqlite3.Row

    def rows(self, sql, args=()):
        out = []
        for r in self.conn.execute(sql, args).fetchall():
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

    def by_key(self, table, key):
        if not TABLE_NAME.match(table) or not all(
                TABLE_NAME.match(k) for k in key):
            return None
        names = sorted(key)
        return self.one("SELECT * FROM %s WHERE %s" % (
            table, " AND ".join("%s = ?" % k for k in names)),
            tuple(key[k] for k in names))


class Store:
    def __init__(self, root):
        self.root = root
        self.cache = {}

    def get(self, address):
        if not address:
            return None
        address = str(address)
        if not address.startswith("sha256:"):
            address = "sha256:" + address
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

def judgment_of(text):
    values = []
    for line in text.splitlines():
        m = JUDGMENT_LINE.match(line)
        if m:
            values.append(m.group(1).strip().strip("*`.").strip().upper())
    if not values or len(set(values)) != 1 or values[0] not in \
            JUDGMENT_WORDS:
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


EXAMINED_LINE = re.compile(r"^[\s*`>]*AUTOBOT_REVIEW\s*:(.*?)[\s*`>]*$")


def examined_of(text):
    """The review's own line saying whether it examined the work."""
    values = [m.group(1).strip().strip("*`.").strip().upper()
              for m in (EXAMINED_LINE.match(l) for l in text.splitlines())
              if m]
    if not values or len(set(values)) != 1 or values[0] not in (
            "EXAMINED", "NOT_EXAMINED"):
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


def session_io(data):
    """A transcript's tool calls and their outputs, by call id."""
    calls, results = [], {}
    for number, offset, raw in byte_lines(data):
        try:
            item = json.loads(raw.decode("utf-8"))
        except ValueError:
            continue
        if not isinstance(item, dict):
            continue
        pos = (number, digest(raw))
        body = item.get("payload")
        body = body if isinstance(body, dict) else {}
        kind = body.get("type")
        if kind in ("custom_tool_call", "function_call"):
            calls.append((pos, body.get("call_id"), _text_of(
                body["input"] if "input" in body else body.get("arguments"))))
        elif kind in ("custom_tool_call_output", "function_call_output"):
            results[body.get("call_id")] = (pos, _text_of(body.get("output")))
        msg = item.get("message")
        if isinstance(msg, dict) and isinstance(msg.get("content"), list):
            for part in msg["content"]:
                if not isinstance(part, dict):
                    continue
                if part.get("type") == "tool_use":
                    calls.append((pos, part.get("id"), json.dumps(
                        part.get("input"), ensure_ascii=False)))
                elif part.get("type") == "tool_result":
                    results[part.get("tool_use_id")] = (
                        pos, _text_of(part.get("content")))
    return calls, results


def gate_decisions(auth, store, attempt_id):
    out = {}
    for w in auth.rows("SELECT * FROM attempt_witnesses WHERE attempt_id ="
                       " ? AND witness_kind = 'obj-12' ORDER BY"
                       " admitted_utc, admission_id", (attempt_id,)):
        d = parse((store.get(w["content_sha256"]) or b"").decode(
            "utf-8-sig", "replace"), {})
        if d.get("tool_use_id"):
            out.setdefault(d["tool_use_id"], []).append(d.get("verdict"))
    return out


def derive_consumption(u, store, auth):
    """For a unit run again after B23: each staged revision input, the
    calls that name its file, the gate's verdicts on them, and how many of
    the file's distinct lines reached those calls' outputs and any
    output of the session."""
    entries = u["execution"].get("revision_inputs") or []
    if not entries:
        return None
    note_address = u["execution"].get("inputs_note")
    note = store.get(note_address) if note_address else None
    data = store.get(u["transcript"]) if u["transcript"] else None
    calls, results = session_io(data) if data else ([], {})
    seen = fold_text("\n".join(t for _, t in results.values()))
    gate = gate_decisions(auth, store, u["attempt_id"]) \
        if u["attempt_id"] else {}
    recorded = u["execution"].get("staged_parts") or {}
    out = []
    for e in entries:
        name = (e.get("name") or "") + ".md"
        # v2 (B24): a call naming one of the file's parts reads the file.
        parts = [p.get("name", "") + ".md"
                 for p in recorded.get(e.get("name")) or []]
        lines = lines_for(store.get(e.get("content_sha256")) or b"")
        reads, texts = [], []
        for pos, call_id, text in calls:
            flat = re.sub(r"\\+", lambda m: "\\", text)
            named = [p for p in parts if p in flat]
            if name not in flat and not named:
                continue
            res = results.get(call_id)
            texts.append(res[1] if res else "")
            reads.append([pos[0], pos[1], res[0][0] if res else None,
                          res[0][1] if res else None,
                          gate.get(call_id, []), named])
        named = fold_text("\n".join(texts))
        note_line, note_names = None, False
        if note:
            for number, offset, raw in byte_lines(note):
                text = raw.decode("utf-8", "replace")
                if text.startswith("- " + name):
                    note_line = [offset, digest(raw)]
                    note_names = (e.get("sequence_id") or "?") in text and \
                        (e.get("judgment") or "?") in text
                    break
        out.append({"note_names_sequence_and_judgment": note_names,
                    "name": name, "kind": e.get("kind"),
                    "sequence_id": e.get("sequence_id"),
                    "attempt_id": e.get("attempt_id"),
                    "content_sha256": e.get("content_sha256"),
                    "judgment": e.get("judgment"),
                    "parts": parts,
                    "parts_read": sorted({p for r in reads for p in r[5]},
                                         key=part_number),
                    "note_line": note_line, "reads": reads,
                    "lines_total": len(lines),
                    "lines_seen_in_its_reads": sum(
                        1 for l in lines if l in named),
                    "lines_seen_in_any_output": sum(
                        1 for l in lines if l in seen)})
    return out


def consumption_view(c, v2=False):
    """The package's consumption in the re-derivation's shape (v2 adds the
    parts each input was staged in and read through)."""
    if not c:
        return None
    out = []
    for i in c["inputs"]:
        view = {"name": i["name"], "kind": i["kind"],
                "sequence_id": i["sequence_id"],
                "attempt_id": i["attempt_id"],
                "content_sha256": i["content_sha256"],
                "judgment": i["judgment"],
                "note_line": [i["note_line"]["byte_offset"],
                              i["note_line"]["line_sha256"]]
                if i["note_line"] else None,
                "reads": [[r["call"]["line"], r["call"]["line_sha256"],
                           r["output"]["line"], r["output"]["line_sha256"],
                           [g["verdict"] for g in r["gate"]]] +
                          ([r.get("parts")] if v2 else [])
                          for r in i["reads"]],
                "lines_total": i["lines_total"],
                "lines_seen_in_its_reads": i["lines_seen_in_its_reads"],
                "lines_seen_in_any_output": i["lines_seen_in_any_output"]}
        if v2:
            view["parts"] = i.get("parts")
            view["parts_read"] = i.get("parts_read")
        out.append(view)
    return out


def consumption_truth(t, v2=False):
    """The re-derived consumption, in the package's version's shape."""
    if t is None:
        return None
    out = []
    for e in t:
        e = {k: v for k, v in e.items()
             if k != "note_names_sequence_and_judgment"}
        if not v2:
            e = {k: v for k, v in e.items() if k not in ("parts",
                                                         "parts_read")}
            e["reads"] = [r[:5] for r in e["reads"]]
        out.append(e)
    return out


# ------------------------------------------- staging (v2: B24 and B25)

def part_number(name):
    m = re.search(r"\.part(\d+)(?:\.md)?$", name or "")
    return (int(m.group(1)) if m else 0, name or "")


def cut_parts(name, data, limit=PART_BYTES):
    """The verifier's own reading of D-TF-72's rule, by byte offsets. A
    file over ``limit`` bytes is cut into parts of at most ``limit`` bytes.
    A part closes before the line that would overflow it; a line longer
    than a part is split into ``limit``-byte pieces, each moved back off a
    UTF-8 continuation byte, its tail opening the next part."""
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


def review_names(text):
    """The verifier's own reading of a line naming a review of the unit:
    the word "review" or "reviews" (or the review unit's key) at a word's
    start, then separators and one or two digits; or an ordinal word, then
    "review"."""
    low = text.lower()
    found = []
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
                found.append(text[at:k])
        at = low.find("review", at + 1)
    for word in ORDINALS:
        found += [text[m.start():m.end()] for m in re.finditer(
            r"\b%s\s+review\b" % word, low)]
    return found


def count_lines(data):
    if not data:
        return 0
    return data.count(b"\n") + (0 if data.endswith(b"\n") else 1)


def staged_names(execution):
    """(kind, staged name, address) of each file staged for an assignment."""
    out = []
    for i in execution.get("predecessor_inputs") or []:
        if i.get("given_to"):
            out.append(("given", "%s.given.%s" % (i["given_to"],
                                                  i.get("workstream")),
                        i.get("content_sha256")))
        else:
            out.append(("predecessor", i.get("workstream"),
                        i.get("content_sha256")))
    for i in execution.get("revision_inputs") or []:
        out.append((i.get("kind"), i.get("name"), i.get("content_sha256")))
    return out


def worktrees_on_disk(repo):
    """Each Autobot worktree still on disk with an inputs note, by the
    note's address: (worktree, {file name: (address, bytes)})."""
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
                files[entry] = (hash_path(path), os.path.getsize(path))
        # Two attempts staged alike share a note; the last one listed is
        # taken, as the extractor takes it.
        out[hash_path(readme)] = (name, files)
    return out


def derive_staging(u, store, disk):
    """D-TF-72 and D-TF-73 for one binding, from its assignment, the store
    and its worktree, by the verifier's own reading."""
    ex = u["execution"]
    note_address = ex.get("inputs_note")
    note = store.get(note_address) if note_address else None
    note_lines = list(byte_lines(note)) if note else []
    recorded = ex.get("staged_parts") or {}
    tree = disk.get(note_address if str(note_address or "").startswith(
        "sha256:") else "sha256:%s" % note_address) if note_address else None
    files = []
    for kind, name, address in staged_names(ex):
        data = store.get(address) or b""
        marker = ("together they are exactly %s.md." % name).encode("utf-8")
        line = next(((o, raw) for _, o, raw in note_lines if marker in raw),
                    None)
        noted = recorded.get(name)
        files.append({
            "name": "%s.md" % name, "kind": kind, "content_sha256": address,
            "byte_count": len(data), "line_count": count_lines(data),
            "needs_parts": len(data) > PART_BYTES,
            "parts_by_rule": cut_parts(name, data),
            "parts_recorded": [{"name": p.get("name"),
                                "part_sha256": p.get("content_sha256"),
                                "byte_count": p.get("byte_count")}
                               for p in noted] if noted is not None else None,
            "parts_on_disk": sorted(
                ([f, a, n] for f, (a, n) in tree[1].items()
                 if f.startswith(name + ".part")), key=lambda x: part_number(
                    x[0])) if tree else None,
            "note_parts_line": [line[0], digest(line[1])] if line else None,
            "note_parts_text": line[1].decode("utf-8", "replace")
            if line else None})
    rule = next(((o, raw) for _, o, raw in note_lines if B25_MARK in raw),
                None)
    return {"inputs_note": note_address, "files": files,
            "recorded_part_names": sorted(recorded),
            "b25_rule_line": [rule[0], digest(rule[1])] if rule else None,
            "b25_rule_with_inputs": bool(rule) and B25_WITH_INPUTS in rule[1],
            "worktree": tree[0] if tree else None}


def staging_view(s):
    """The package's staging of one binding in the re-derivation's shape."""
    return {
        "unit": s.get("unit"), "binding_ordinal": s.get("binding_ordinal"),
        "sequence_id": s.get("sequence_id"),
        "attempt_id": s.get("attempt_id"),
        "attempt_created_utc": s.get("attempt_created_utc"),
        "record_frozen_utc": s.get("record_frozen_utc"),
        "inputs_note": s.get("inputs_note"),
        "recorded_part_names": s.get("recorded_part_names"),
        "b25_rule_line": [s["b25_rule_line"]["byte_offset"],
                          s["b25_rule_line"]["line_sha256"]]
        if s.get("b25_rule_line") else None,
        "worktree": s.get("worktree"),
        "files": [{
            "name": f.get("name"), "kind": f.get("kind"),
            "content_sha256": f.get("content_sha256"),
            "byte_count": f.get("byte_count"),
            "line_count": f.get("line_count"),
            "needs_parts": f.get("needs_parts"),
            "parts_by_rule": f.get("parts_by_rule"),
            "parts_recorded": f.get("parts_recorded"),
            "parts_on_disk": [[d["name"], d["file_sha256"], d["byte_count"]]
                              for d in f["parts_on_disk"]]
            if f.get("parts_on_disk") is not None else None,
            "note_parts_line": [f["note_parts_line"]["byte_offset"],
                                f["note_parts_line"]["line_sha256"]]
            if f.get("note_parts_line") else None}
            for f in s.get("files", [])]}


def staging_truth(t):
    """The re-derived staging, in the package's shape."""
    out = {k: v for k, v in t.items() if k != "b25_rule_with_inputs"}
    out["files"] = [{k: v for k, v in f.items() if k != "note_parts_text"}
                    for f in t["files"]]
    return out


def byte_lines(data):
    at = 0
    for number, raw in enumerate(data.split(b"\n"), 1):
        yield number, at, raw
        at += len(raw) + 1


def _text_of(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(_text_of(v) for v in value)
    if isinstance(value, dict):
        for key in ("text", "output", "content", "stdout"):
            if key in value:
                return _text_of(value[key])
    return ""


def terminal_paths(text):
    """Each whole path token that ends in TERMINAL.md, the backslash runs
    of string escaping collapsed."""
    text = re.sub(r"\\+", lambda m: "\\", text)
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
        return False    # a bare file name names no directory
    if not re.match(r"^[A-Za-z]:\\", p):
        return True
    base = cwd.replace("/", "\\").rstrip("\\").lower() + "\\"
    return bool(cwd) and p.lower().startswith(base)


def read_session(data, lent_id, reported_id):
    """The verifier's own reading of a session transcript."""
    meta, calls, results, events = None, [], {}, []
    for number, offset, raw in byte_lines(data):
        try:
            item = json.loads(raw.decode("utf-8"))
        except ValueError:
            continue
        if not isinstance(item, dict):
            continue
        pos = (number, digest(raw))
        body = item.get("payload")
        body = body if isinstance(body, dict) else {}
        if meta is None:
            if item.get("type") == "session_meta":
                meta = {"session_id": body.get("id") or
                        body.get("session_id"), "cwd": body.get("cwd"),
                        "line": number, "line_sha256": pos[1]}
            elif item.get("sessionId") and item.get("cwd"):
                meta = {"session_id": item["sessionId"],
                        "cwd": item["cwd"], "line": number,
                        "line_sha256": pos[1]}
        kind = body.get("type")
        if kind in ("custom_tool_call", "function_call"):
            calls.append((pos, body.get("call_id"), _text_of(
                body["input"] if "input" in body else body.get("arguments"))))
            events.append(("call", pos, calls[-1][2]))
        elif kind in ("custom_tool_call_output", "function_call_output"):
            results[body.get("call_id")] = (pos, _text_of(body.get("output")))
            events.append(("output", pos, results[body.get("call_id")][1]))
        elif kind in ("exec_command_end", "item_completed"):
            run = body if kind == "exec_command_end" else body.get("item")
            if isinstance(run, dict) and (
                    kind == "exec_command_end" or
                    run.get("type") == "CommandExecution"):
                command = run.get("command")
                events.append(("exec", pos, _text_of(
                    run.get("aggregated_output")) or _text_of(
                    run.get("stdout")), " ".join(str(c) for c in command)
                    if isinstance(command, list) else _text_of(command)))
        msg = item.get("message")
        if isinstance(msg, dict) and isinstance(msg.get("content"), list):
            for part in msg["content"]:
                if isinstance(part, dict) and part.get("type") == "tool_use":
                    calls.append((pos, part.get("id"), json.dumps(
                        part.get("input"), ensure_ascii=False)))
                    events.append(("call", pos, calls[-1][2]))
                elif isinstance(part, dict) and \
                        part.get("type") == "tool_result":
                    results[part.get("tool_use_id")] = (
                        pos, _text_of(part.get("content")))
                    events.append(("output", pos, results[
                        part.get("tool_use_id")][1]))
    cwd = (meta or {}).get("cwd") or ""
    probes, lent_calls = [], 0
    for pos, call_id, text in calls:
        flat = re.sub(r"\\+", lambda m: "\\", text)
        if "terminal.md" in flat.lower():
            paths = terminal_paths(flat)
            probes.append([pos[0], pos[1], paths,
                           sorted(p for p in paths if under(p, cwd))])
        if lent_id and ("/term/" + lent_id + "/") in flat:
            lent_calls += 1
    # Terminals created: a command the harness ran that names /term/create
    # with a creation response on its stdout, or, while a call naming
    # /term/create is pending, the next output carrying one (an
    # asynchronous cell answers in a later poll). Each id once.
    created, pending = [], False
    for event in events:
        kind, pos, text = event[0], event[1], event[2]
        flat = lambda s: re.sub(r"\\+", lambda m: "\\", s)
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
    return {"meta": meta, "probes": probes, "lent_calls": lent_calls,
            "created": created}


def escaped_line(data, text):
    for ascii_only in (False, True):
        needle = json.dumps(text, ensure_ascii=ascii_only)[1:-1].encode(
            "utf-8")
        at = data.find(needle)
        if at >= 0:
            return data.count(b"\n", 0, at) + 1
    return None


# ------------------------------------------------------------ derivation

def derive(repo, snaps, store, objective_id, commit_ref, probes_list,
           v2=False, eras=None):
    """Every fact, from the snapshots, the store and git only (v2: and the
    worktrees still on disk; ``eras`` names each fix's commit)."""
    intel, auth = snaps["intelligence.db"], snaps["autobot.db"]
    truth = {"probes": list(probes_list)}

    # The journal, verified from genesis.
    entries = auth.rows("SELECT seq, entry_hash, previous_hash, payload,"
                        " appended_utc FROM transition_journal ORDER BY seq")
    previous, broken = None, None
    for e in entries:
        if e["previous_hash"] != previous or \
                entry_hash(e["payload"], previous) != e["entry_hash"]:
            broken = e["seq"]
            break
        previous = e["entry_hash"]
    truth["journal"] = {"count": len(entries), "chain_ok": broken is None,
                        "broken_at": broken,
                        "head": {"seq": entries[-1]["seq"],
                                 "entry_hash": entries[-1]["entry_hash"],
                                 "appended_utc": entries[-1]["appended_utc"]}
                        if entries else None}
    truth["journal_by_seq"] = {e["seq"]: e for e in entries}
    accepted_by = {}
    mentions = {}
    for e in entries:
        p = parse(e["payload"], {})
        if p.get("machine") == "sequence" and p.get("rule") in \
                ACCEPTING_RULES and p.get("subject_id") not in accepted_by:
            accepted_by[p["subject_id"]] = e
    truth["accepted_by"] = accepted_by

    # The run and its units.
    run = intel.rows("SELECT * FROM orchestration_runs WHERE objective_id ="
                     " ? ORDER BY created_utc", (objective_id,))[-1]
    nodes = {n["node_key"]: n for n in intel.rows(
        "SELECT * FROM orchestration_nodes WHERE orchestration_id = ?",
        (run["orchestration_id"],))}
    truth["run"] = {"orchestration_id": run["orchestration_id"],
                    "node_ids": {k: nodes[k]["node_id"] for k in UNIT_ORDER}}
    ledger = {(r["port"], r["terminal_id"]): r for r in intel.rows(
        "SELECT * FROM codeapi_terminals")}

    units = {}
    for key in UNIT_ORDER:
        units[key] = []
        for b in intel.rows("SELECT * FROM orchestration_authority_bindings"
                            " WHERE node_id = ? ORDER BY binding_ordinal,"
                            " rowid", (nodes[key]["node_id"],)):
            units[key].append(derive_unit(intel, auth, store, b))
    truth["units"] = units

    # D-TF-69: the terminal of every unit.
    claims, links = [], []
    number = 0
    for key in UNIT_ORDER:
        for u in units[key]:
            number += 1
            c, l = derive_claim(number, key, u, store, ledger, repo,
                                accepted_by)
            claims.append(c)
            links.append(l)
    truth["claims"], truth["claim_links"] = claims, links

    # D-TF-70: the synthesis, its reviews and the decisions between them.
    investigations = {k: units[k][-1]["result"] for k in INVESTIGATORS
                      if units[k]}
    syntheses = []
    for u in units[SYNTHESIS]:
        ex = u["execution"]
        result = store.get(u["result"]) if u["result"] else None
        mentions = None
        if result is not None:
            mentions = []
            for number, _, raw in byte_lines(result):
                names = review_names(raw.decode("utf-8", "replace"))
                if names:
                    mentions.append([number, digest(raw), names])
        syntheses.append({
            "review_mentions": mentions,
            "binding_ordinal": u["binding_ordinal"],
            "sequence_id": u["sequence_id"],
            "record_hash": u["record_hash"],
            "attempt_id": u["attempt_id"], "accepted": u["accepted"],
            "bound_utc": u["bound_utc"], "result": u["result"],
            "attempt_created_utc": u["attempt_created_utc"],
            "given": sorted(i.get("content_sha256") for i in
                            ex.get("predecessor_inputs", [])
                            if not i.get("given_to")),
            "revision_inputs": ex.get("revision_inputs"),
            "consumption": derive_consumption(u, store, auth),
            "instruction_probes": {p: p in u["objective_text"]
                                   for p in probes_list}})
    reviews = []
    for u in units[REVIEW]:
        ex = u["execution"]
        text = (store.get(u["result"]) or b"").decode("utf-8", "replace") \
            if u["result"] else ""
        found = intel.rows("SELECT * FROM findings WHERE sequence_id = ?"
                           " ORDER BY admitted_utc, finding_id",
                           (u["sequence_id"],))
        raised = {p: False for p in probes_list}
        per_finding = {}
        for f in found:
            words = (f["statement"] or "") + "\n" + (
                f["suggested_follow_up"] or "")
            per_finding[f["finding_id"]] = {p: p in words
                                            for p in probes_list}
            for p in probes_list:
                raised[p] = raised[p] or p in words
        reviews.append({
            "binding_ordinal": u["binding_ordinal"],
            "sequence_id": u["sequence_id"],
            "record_hash": u["record_hash"],
            "review_of": u["review_of"], "attempt_id": u["attempt_id"],
            "accepted": u["accepted"], "result": u["result"],
            "judgment": judgment_of(text) if text else None,
            "examined": examined_of(text) if text else None,
            "judgment_recorded": (ex.get("review") or {}).get("judgment"),
            "given_synthesis": sorted(
                i.get("content_sha256") for i in
                ex.get("predecessor_inputs", [])
                if i.get("workstream") == SYNTHESIS and
                not i.get("given_to")),
            "findings": per_finding, "raised": raised,
            "accepted_utc": (accepted_by.get(u["sequence_id"]) or {}).get(
                "appended_utc")})
    decisions = []
    for prop in intel.rows("SELECT * FROM proposals WHERE class ="
                           " 'REVISE_UNIT' AND origin_id = ? ORDER BY"
                           " created_utc, proposal_id",
                           (nodes[SYNTHESIS]["node_id"],)):
        body = parse(prop["body"], {})
        words = (body.get("decision") or {}).get("description") or ""
        cycles = [{"orchestration_cycle_id": c["orchestration_cycle_id"],
                   "recorded_utc": c["recorded_utc"],
                   "decisions_probes": {p: p in (c["decisions"] or "")
                                        for p in probes_list}}
                  for c in intel.rows(
                      "SELECT * FROM orchestration_reasoning WHERE"
                      " application_results LIKE ? ORDER BY"
                      " orchestration_cycle_id",
                      ("%" + prop["proposal_id"] + "%",))]
        decisions.append({
            "proposal_id": prop["proposal_id"], "status": prop["status"],
            "created_utc": prop["created_utc"],
            "outcome": body.get("outcome"),
            "replaced_sequence": (body.get("effect") or {}).get(
                "replaced_sequence"),
            "description_sha256": digest(words.encode("utf-8")),
            "description_probes": {p: p in words for p in probes_list},
            "cycles": cycles})
    applied = [d for d in decisions if d["status"] == "APPLIED"]
    regressions = []
    for k in range(2, len(reviews)):
        if reviews[k]["judgment"] is None or k - 1 >= len(applied):
            continue
        for p in probes_list:
            if reviews[k]["raised"][p] and not reviews[k - 1]["raised"][p] \
                    and not applied[k - 1]["description_probes"][p]:
                before = [reviews[i]["binding_ordinal"] for i in range(k - 1)
                          if reviews[i]["raised"][p]]
                if before:
                    regressions.append({
                        "probe": p, "first_raised_by_review": before[0],
                        "not_raised_by_review":
                            reviews[k - 1]["binding_ordinal"],
                        "dropped_by_decision": applied[k - 1]["proposal_id"],
                        "raised_again_by_review":
                            reviews[k]["binding_ordinal"]})
    truth["revision"] = {"investigations": investigations,
                         "syntheses": syntheses, "reviews": reviews,
                         "decisions": decisions, "regressions": regressions}

    # v2: what each binding was staged (D-TF-72, D-TF-73), and each fix's
    # commit, parent and time from git (its era).
    if v2:
        disk = worktrees_on_disk(repo)
        staging = []
        for key in UNIT_ORDER:
            for u in units[key]:
                s = derive_staging(u, store, disk)
                s.update(unit=key, binding_ordinal=u["binding_ordinal"],
                         sequence_id=u["sequence_id"],
                         attempt_id=u["attempt_id"],
                         attempt_created_utc=u["attempt_created_utc"],
                         record_frozen_utc=u["record_frozen_utc"])
                staging.append(s)
        truth["staging"] = staging
    truth["eras"] = {}
    for era, stated in sorted((eras or {}).items()):
        full = (git_out(repo, "rev-parse", stated["commit"]) or "").strip() \
            if stated.get("commit") else ""
        when = (git_out(repo, "log", "-1", "--format=%cI", full) or ""
                ).strip() if full else ""
        truth["eras"][era] = {
            "commit": full,
            "parent": (git_out(repo, "rev-parse", full + "^") or "").strip()
            if full else "",
            "committed_utc": datetime.fromisoformat(when).astimezone(
                timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if when else None}

    # Authority: every accepted sequence used.
    accepted = sorted({u["sequence_id"] for k in units for u in units[k]
                       if u["accepted"]})
    authority = []
    for seq_id in accepted:
        u = next(x for k in units for x in units[k]
                 if x["sequence_id"] == seq_id)
        entry = accepted_by.get(seq_id)
        authority.append({
            "sequence_id": seq_id, "attempt_state": u["attempt_state"],
            "verification_outcomes": sorted(u["verification_outcomes"]),
            "receipt_completeness": u["receipt_completeness"],
            "acceptance_seq": entry["seq"] if entry else None,
            "acceptance_rule": parse(entry["payload"], {}).get("rule")
            if entry else None})
    truth["authority"] = authority
    truth["accepted"] = accepted

    # Git.
    commit = (git_out(repo, "rev-parse", commit_ref) or "").strip()
    parent = (git_out(repo, "rev-parse", commit + "^") or "").strip()
    truth["git"] = {
        "commit": commit,
        "tree": (git_out(repo, "rev-parse", commit + "^{tree}") or ""
                 ).strip(),
        "parent": parent,
        "parent_tree": (git_out(repo, "rev-parse", parent + "^{tree}") or ""
                        ).strip(),
        "changed_files": sorted(p for p in (git_out(
            repo, "diff", "--name-only", parent, commit) or ""
            ).splitlines() if p)}
    return truth


def derive_unit(intel, auth, store, b):
    seq = auth.one("SELECT * FROM sequences WHERE sequence_id = ?",
                   (b["sequence_id"],))
    rec = auth.one("SELECT * FROM records WHERE record_hash = ?",
                   (seq["record_hash"],))
    body = parse((store.get(rec["content_address"]) or b"").decode(
        "utf-8"), {})
    prompt_address = ((body.get("specification_inputs") or {}).get(
        "name_to_exact_byte_sha256") or {}).get("specialist_prompt")
    attempts = auth.rows("SELECT * FROM attempts WHERE sequence_id = ?"
                         " ORDER BY created_utc, rowid",
                         (seq["sequence_id"],))
    verified = [a for a in attempts if a["state"] == "VERIFIED"]
    chosen = verified[-1] if verified else (attempts[-1] if attempts
                                            else None)
    aid = chosen["attempt_id"] if chosen else None
    call = auth.one("SELECT * FROM attempt_calls WHERE attempt_id = ?",
                    (aid,)) if aid else None
    transcripts = auth.rows("SELECT * FROM attempt_witnesses WHERE"
                            " attempt_id = ? AND witness_kind = 'obj-13'"
                            " ORDER BY admitted_utc, admission_id",
                            (aid,)) if aid else []
    artifacts = auth.rows("SELECT * FROM attempt_artifacts WHERE"
                          " attempt_id = ? ORDER BY admitted_utc,"
                          " admission_id", (aid,)) if aid else []
    receipts = auth.rows("SELECT * FROM attempt_receipts WHERE attempt_id ="
                         " ? ORDER BY admitted_utc, admission_id",
                         (aid,)) if aid else []
    outcomes = [v["outcome"] for v in auth.rows(
        "SELECT outcome FROM attempt_verifications WHERE attempt_id = ?",
        (aid,))] if aid else []
    assignment = None
    if aid:
        found = intel.rows("SELECT * FROM project_assignments WHERE"
                           " attempt_id = ?", (aid,))
        assignment = found[-1] if found else None
    if assignment is None:
        found = intel.rows("SELECT * FROM project_assignments WHERE"
                           " sequence_id = ? ORDER BY attempt_ordinal",
                           (seq["sequence_id"],))
        assignment = found[-1] if found else None
    return {
        "binding_ordinal": b["binding_ordinal"],
        "binding_id": b["binding_id"], "binding_status": b["status"],
        "bound_utc": b["bound_utc"], "sequence_id": seq["sequence_id"],
        "record_hash": seq["record_hash"],
        "content_address": rec["content_address"],
        "prompt_address": prompt_address,
        "objective_text": body.get("objective") or "",
        "review_of": [e.get("target") for e in body.get("predecessors") or []
                      if e.get("edge_id") == "review-of"],
        "record_frozen_utc": rec["frozen_utc"],
        "attempt_id": aid, "accepted": bool(verified),
        "attempt_state": chosen["state"] if chosen else None,
        "attempt_created_utc": chosen["created_utc"] if chosen else None,
        "call": call,
        "transcript": transcripts[-1]["content_sha256"] if transcripts
        else None,
        "transcript_session": transcripts[-1]["native_session_id"]
        if transcripts else None,
        "result": artifacts[-1]["content_sha256"] if artifacts else None,
        "verification_outcomes": outcomes,
        "receipt_completeness": receipts[-1]["completeness"] if receipts
        else None,
        "assignment_id": (assignment or {}).get("assignment_id"),
        "specialist_id": (assignment or {}).get("specialist_id"),
        "execution": parse((assignment or {}).get("execution"), {})}


def derive_claim(number, key, u, store, ledger, repo, accepted_by):
    ex = u["execution"]
    lent = ex.get("terminal")
    reported = (ex.get("terminal_report") or {}).get("reported")
    lent_t = [lent["port"], lent["terminal_id"]] if lent else None
    rep_t = [reported["port"], reported["terminal_id"]] if reported else None
    result_text = (store.get(u["result"]) or b"").decode("utf-8", "replace") \
        if u["result"] else ""
    stated = terminal_of(result_text) if result_text else None
    data = store.get(u["transcript"]) if u["transcript"] else None
    session = read_session(data, lent_t[1] if lent_t else None,
                           rep_t[1] if rep_t else None) if data else None
    prompt = store.get(u["prompt_address"]) if u["prompt_address"] else None
    guidance = []
    if prompt:
        for number_, offset, raw in byte_lines(prompt):
            if b"TERMINAL.md" in raw:
                text = raw.decode("utf-8", "replace").rstrip("\r")
                guidance.append([offset, digest(raw),
                                 escaped_line(data, text) if data else None,
                                 re.findall(r"[A-Za-z]:\\[^\s`'\"]*", text)])
    lent_row = ledger.get(tuple(lent_t)) if lent_t else None
    entry = None
    if not lent_t:
        result = "NOT_LENT"
    elif not rep_t:
        result = "OPEN"
    elif lent_t != rep_t:
        result = "MISMATCH"
    else:
        result = "MATCH"
    call = u["call"] or {}
    claim = {
        "claim_id": "B23-T%02d" % number, "unit": key,
        "binding_ordinal": u["binding_ordinal"],
        "sequence_id": u["sequence_id"], "record_hash": u["record_hash"],
        "attempt_id": u["attempt_id"], "attempt_state": u["attempt_state"],
        "assignment_id": u["assignment_id"],
        "specialist_id": u["specialist_id"],
        "lent": lent_t, "reported": rep_t, "stated": stated,
        "stated_result": u["result"] if stated else None,
        "provider": call.get("provider"),
        "native_session_id": call.get("native_session_id"),
        "call_id": call.get("call_id"), "transcript": u["transcript"],
        "session_id": ((session or {}).get("meta") or {}).get("session_id"),
        "cwd": ((session or {}).get("meta") or {}).get("cwd"),
        "meta_line_sha256": ((session or {}).get("meta") or {}).get(
            "line_sha256"),
        "probes": (session or {}).get("probes"),
        "lent_calls": (session or {}).get("lent_calls"),
        "created": (session or {}).get("created"),
        "guidance_prompt": u["prompt_address"],
        "guidance": [g[:3] for g in guidance],
        "ledger_lent_reason": (lent_row or {}).get("retired_reason"),
        "acceptance": [accepted_by[u["sequence_id"]]["seq"],
                       accepted_by[u["sequence_id"]]["entry_hash"]]
        if u["sequence_id"] in accepted_by else None,
        "result": result,
        "attempt_created_utc": u["attempt_created_utc"],
        "record_frozen_utc": u["record_frozen_utc"],
        "prompt_has_b23_contract": bool(prompt) and
        b"the directory your session starts in" in prompt,
        "prompt_has_b24_contract": bool(prompt) and B24_MARK in prompt}
    # The links each claim's chain rests on, in the re-derived facts.
    repo_root = os.path.abspath(repo).replace("/", "\\").rstrip("\\").lower()
    cwd = (claim["cwd"] or "").replace("/", "\\").rstrip("\\").lower()
    links = {"claim_id": claim["claim_id"], "unit": key,
             "binding_ordinal": u["binding_ordinal"]}
    if session:
        links["transcript_is_the_call_session"] = \
            claim["session_id"] == claim["native_session_id"] == \
            u["transcript_session"]
    if rep_t:
        links["result_states_the_reported_terminal"] = stated == rep_t
    if result == "MISMATCH":
        reason = claim["ledger_lent_reason"] or ""
        links["ledger_retired_the_lent_one_for_this_attempt"] = \
            u["attempt_id"] in reason and rep_t[1] in reason
    if key in INVESTIGATORS and session:
        named = [p for g in guidance for p in g[3]]
        links["guidance_names_the_repository_checkout"] = any(
            p.replace("/", "\\").rstrip("\\.,;:)").lower() == repo_root
            for p in named)
        links["guidance_reached_the_session"] = bool(guidance) and all(
            g[2] for g in guidance)
        links["session_started_elsewhere"] = bool(cwd) and cwd != repo_root
        links["no_probe_looked_in_its_own_directory"] = bool(
            session["probes"]) and not any(p[3] for p in session["probes"])
        links["lent_terminal_never_used"] = session["lent_calls"] == 0
        links["it_reported_a_terminal_it_created"] = rep_t is not None and \
            rep_t[1] in [c[0] for c in session["created"]]
    if result in ("MATCH", "MISMATCH"):
        links["accepted"] = bool(u["accepted"] and
                                 u["sequence_id"] in accepted_by)
    return claim, links


# -------------------------------------------------------- package checks

def claim_view(c):
    """The package claim in the re-derivation's shape."""
    s = c.get("session") or {}
    facts = s.get("facts") or {}
    meta = facts.get("meta") or {}
    lent, rep = c.get("lent_terminal"), c.get("reported_terminal")
    st = (c.get("stated_in_result") or {})
    created = facts.get("first_terminal_created")
    g = c.get("guidance") or {}
    return {
        "claim_id": c.get("claim_id"), "unit": c.get("unit"),
        "binding_ordinal": c.get("binding_ordinal"),
        "sequence_id": c.get("sequence_id"),
        "record_hash": c.get("record_hash"),
        "attempt_id": c.get("attempt_id"),
        "attempt_state": c.get("attempt_state"),
        "assignment_id": c.get("assignment_id"),
        "specialist_id": c.get("specialist_id"),
        "lent": [lent["port"], lent["terminal_id"]] if lent else None,
        "reported": [rep["port"], rep["terminal_id"]] if rep else None,
        "stated": [st["terminal"]["port"], st["terminal"]["terminal_id"]]
        if st.get("terminal") else None,
        "stated_result": st.get("result") if st.get("terminal") else None,
        "provider": s.get("provider"),
        "native_session_id": s.get("native_session_id"),
        "call_id": s.get("call_id"), "transcript": s.get("transcript"),
        "session_id": meta.get("session_id"), "cwd": meta.get("cwd"),
        "meta_line_sha256": meta.get("line_sha256"),
        "probes": [[p["line"], p["line_sha256"], p["paths"],
                    sorted(p["paths_within_cwd"])]
                   for p in facts.get("terminal_probes", [])]
        if facts else None,
        "lent_calls": len(facts.get("lent_terminal_calls", []))
        if facts else None,
        "created": [[x["terminal_id"], x["event"]["line"],
                     x["event"]["line_sha256"]]
                    for x in facts.get("terminals_created", [])]
        if facts else None,
        "guidance_prompt": g.get("specialist_prompt"),
        "guidance": [[x["byte_offset"], x["line_sha256"],
                      (x.get("received_in_transcript") or {}).get("line")]
                     for x in g.get("terminal_lines", [])],
        "ledger_lent_reason": ((c.get("ledger") or {}).get("lent") or {}
                               ).get("retired_reason"),
        "acceptance": [c["acceptance"]["journal_seq"],
                       c["acceptance"]["entry_hash"]]
        if c.get("acceptance") else None,
        "result": c.get("result")}


def walk_refs(value, out):
    if isinstance(value, dict):
        if {"database", "table", "primary_key", "row_sha256"} <= set(value):
            out.append(value)
        for v in value.values():
            walk_refs(v, out)
    elif isinstance(value, list):
        for v in value:
            walk_refs(v, out)


def walk_addresses(value, out, key=None):
    if isinstance(value, dict):
        for k, v in value.items():
            if k == "staged_parts":
                continue    # B24 stages parts and never stores them
            walk_addresses(v, out, k)
    elif isinstance(value, list):
        for v in value:
            walk_addresses(v, out, key)
    elif isinstance(value, str) and key in ADDRESS_FIELDS and \
            re.match(r"^sha256:[0-9a-f]{64}$", value):
        out.add(value)


ERA_OF_REQUIREMENT = {"D-TF-69": "B23", "D-TF-70": "B23", "D-TF-71": "B24",
                      "D-TF-72": "B24", "D-TF-73": "B25"}


def check_package(pkg, truth, snaps, store, fails, sections, v2=False):
    docs = {}
    generated = GENERATED_V2 if v2 else GENERATED
    for name in generated:
        path = os.path.join(pkg, name)
        if not os.path.isfile(path):
            fails.add("FILE_MISSING", name)
            continue
        try:
            docs[name] = read_json(path)
        except ValueError as exc:
            fails.add("FILE_UNREADABLE", name, exc)
    if len(docs) != len(generated):
        return docs
    src = docs["source_snapshot.json"]

    # Snapshots: the files hash to what the package says, and every
    # generated document carries the same snapshot identity.
    stamp = {}
    for name, s in src["sources"].items():
        actual = snaps[name].file_hash if name in snaps else None
        fails.same("SNAPSHOT_MISMATCH", "source_snapshot.json:" + name,
                   s.get("sha256"), actual)
        stamp[name] = s.get("sha256")
    for name, doc in docs.items():
        fails.same("SNAPSHOT_STAMP", name, doc.get("snapshot"), stamp)
    sections["snapshot"] = {"stamp": stamp,
                            "driver_lease_held":
                                src["freeze"]["driver_lease_held"]}

    # Rows: each re-hashes, and each is the snapshot's row.
    known = {}
    for bucket, entries in docs["durable_rows.json"]["tables"].items():
        database, table = bucket.split(":", 1)
        for e in entries:
            row = e["row"]
            if digest(canon(row).encode("utf-8")) != e["row_sha256"]:
                fails.add("ROW_HASH", bucket, canon(e["primary_key"]))
            live = snaps[database].by_key(table, e["primary_key"])
            if live is None:
                fails.add("ROW_MISSING", bucket, canon(e["primary_key"]))
            elif canon(live) != canon(row):
                fails.add("ROW_MISMATCH", bucket, canon(e["primary_key"]))
            known[(bucket, canon(e["primary_key"]))] = e["row_sha256"]
    refs = []
    for name, doc in docs.items():
        if name != "durable_rows.json":
            walk_refs(doc, refs)
    for r in refs:
        key = ("%s:%s" % (r["database"], r["table"]),
               canon(r["primary_key"]))
        if known.get(key) != r["row_sha256"]:
            fails.add("REF_UNRESOLVED", key[0], key[1])
    sections["rows"] = {"rows": len(known), "references": len(refs)}

    # Objects.
    listing = docs["content_objects.json"]
    listed = {o["address"]: o for o in listing["objects"]}
    fails.same("OBJECT_SET_DIGEST", "content_objects.json",
               listing["object_set_digest"],
               digest("\n".join(sorted(listed)).encode("ascii")))
    folder = os.path.join(pkg, "objects")
    present = set(os.listdir(folder)) if os.path.isdir(folder) else set()
    for address, o in listed.items():
        name = address[7:]
        if o.get("included"):
            if name not in present:
                fails.add("OBJECT_MISSING", "objects/" + name)
            else:
                with open(os.path.join(folder, name), "rb") as fh:
                    if digest(fh.read()) != address:
                        fails.add("OBJECT_MISMATCH", "objects/" + name)
        if not o.get("missing") and store.get(address) is None:
            fails.add("OBJECT_NOT_IN_STORE", address)
    for name in present:
        if "sha256:" + name not in listed or \
                not listed["sha256:" + name].get("included"):
            fails.add("OBJECT_UNLISTED", "objects/" + name)
    cited = set()
    for name, doc in docs.items():
        if name not in ("content_objects.json", "durable_rows.json"):
            walk_addresses(doc, cited)
    for address in sorted(cited - set(listed)):
        fails.add("OBJECT_UNLISTED_REF", address)
    sections["objects"] = {"listed": len(listed),
                           "included": sum(1 for o in listed.values()
                                           if o.get("included")),
                           "cited": len(cited)}

    # The journal segment: it chains, it is the snapshot's, it is whole.
    seg_path = os.path.join(pkg, "transition_journal.jsonl")
    seg = []
    with open(seg_path, "rb") as fh:
        for raw in fh.read().split(b"\n"):
            if raw.strip():
                seg.append(json.loads(raw.decode("utf-8")))
    ap = docs["authority_path.json"]
    previous = None
    for i, e in enumerate(seg):
        if i and e["seq"] != seg[i - 1]["seq"] + 1:
            fails.add("JOURNAL_GAP", "seq %s" % e["seq"])
        if i and e["previous_hash"] != seg[i - 1]["entry_hash"]:
            fails.add("JOURNAL_BROKEN", "seq %s" % e["seq"], "linkage")
        if entry_hash(e["payload"], e["previous_hash"]) != e["entry_hash"]:
            fails.add("JOURNAL_BROKEN", "seq %s" % e["seq"], "hash")
        live = truth["journal_by_seq"].get(e["seq"])
        if live is None or canon(live) != canon(e):
            fails.add("JOURNAL_MISMATCH", "seq %s" % e["seq"])
    if seg:
        fails.same("JOURNAL_MISMATCH", "segment start",
                   ap["journal_segment_start_seq"], seg[0]["seq"])
        fails.same("JOURNAL_MISMATCH", "segment end", seg[-1]["seq"],
                   truth["journal"]["head"]["seq"])
    fails.same("JOURNAL_MISMATCH", "authority_path head",
               ap["journal_head"], truth["journal"]["head"])
    if not truth["journal"]["chain_ok"]:
        fails.add("JOURNAL_BROKEN", "snapshot chain",
                  "breaks at seq %s" % truth["journal"]["broken_at"])
    sections["journal"] = {"snapshot_entries": truth["journal"]["count"],
                           "chain_from_genesis": truth["journal"]["chain_ok"],
                           "segment_entries": len(seg),
                           "head": truth["journal"]["head"]}

    # Git.
    g = src["git"]
    for k in ("commit", "tree", "parent", "parent_tree", "changed_files"):
        fails.same("GIT_MISMATCH", "source_snapshot.json:git." + k, g.get(k),
                   truth["git"][k])
    fails.same("GIT_MISMATCH", "requirement.json:commit",
               docs["requirement.json"].get("commit"), truth["git"]["commit"])

    # D-TF-69: every claim, field by field.
    stated = {c["claim_id"]: c for c in
              docs["terminal_lease_chain.json"]["claims"]}
    derived = {c["claim_id"]: c for c in truth["claims"]}
    for cid in sorted(set(stated) | set(derived)):
        if cid not in stated or cid not in derived:
            fails.add("CLAIM_MISMATCH", cid, "present on one side only")
            continue
        view = claim_view(stated[cid])
        for field, value in view.items():
            fails.same("CLAIM_MISMATCH", "%s.%s" % (cid, field), value,
                       derived[cid].get(field))

    # D-TF-70: the revision chain, field by field.
    rc = docs["revision_chain.json"]
    rv = truth["revision"]
    fails.same("CHAIN_MISMATCH", "carry_probes", rc["carry_probes"],
               truth["probes"])
    fails.same("CHAIN_MISMATCH", "investigation_results",
               rc["investigation_results"], rv["investigations"])
    fails.same("CHAIN_MISMATCH", "synthesis count", len(rc["syntheses"]),
               len(rv["syntheses"]))
    for s, t in zip(rc["syntheses"], rv["syntheses"]):
        where = "synthesis b%s" % t["binding_ordinal"]
        for f in ("binding_ordinal", "sequence_id", "record_hash",
                  "attempt_id", "accepted", "bound_utc", "result",
                  "revision_inputs", "instruction_probes"):
            fails.same("CHAIN_MISMATCH", where + "." + f, s.get(f), t[f])
        fails.same("CHAIN_MISMATCH", where + ".given",
                   sorted(i.get("content_sha256") for i in s.get("given", [])),
                   t["given"])
        fails.same("CHAIN_MISMATCH", where + ".consumption",
                   consumption_view(s.get("consumption"), v2),
                   consumption_truth(t["consumption"], v2))
        if v2:
            stated = s.get("result_review_mentions")
            fails.same("CHAIN_MISMATCH", where + ".result_review_mentions",
                       [[m["line"], m["line_sha256"]] for m in stated]
                       if stated is not None else None,
                       [m[:2] for m in t["review_mentions"]]
                       if t["review_mentions"] is not None else None)
    fails.same("CHAIN_MISMATCH", "review count", len(rc["reviews"]),
               len(rv["reviews"]))
    for s, t in zip(rc["reviews"], rv["reviews"]):
        where = "review b%s" % t["binding_ordinal"]
        for f in ("binding_ordinal", "sequence_id", "record_hash",
                  "review_of", "attempt_id", "accepted", "result",
                  "judgment", "judgment_recorded"):
            fails.same("CHAIN_MISMATCH", where + "." + f, s.get(f), t[f])
        fails.same("CHAIN_MISMATCH", where + ".findings",
                   {f["finding_id"]: f["probes"] for f in s["findings"]},
                   t["findings"])
        fails.same("CHAIN_MISMATCH", where + ".given_synthesis", sorted(
            i.get("content_sha256") for i in s.get("given", [])
            if i.get("workstream") == SYNTHESIS and not i.get("given_to")),
            t["given_synthesis"])
    fails.same("CHAIN_MISMATCH", "decision count", len(rc["decisions"]),
               len(rv["decisions"]))
    for s, t in zip(rc["decisions"], rv["decisions"]):
        where = "decision %s" % t["proposal_id"][:20]
        for f in ("proposal_id", "status", "created_utc", "outcome",
                  "replaced_sequence", "description_sha256",
                  "description_probes"):
            fails.same("CHAIN_MISMATCH", where + "." + f, s.get(f), t[f])
        fails.same("CHAIN_MISMATCH", where + ".cycles", [
            {k: c[k] for k in ("orchestration_cycle_id", "recorded_utc",
                               "decisions_probes")} for c in s["cycles"]],
            t["cycles"])
    fails.same("CHAIN_MISMATCH", "regressions", rc["regressions"],
               rv["regressions"])

    # v2: the staging of every binding, file by file, and each fix's era.
    if v2:
        sc = docs["staging_chain.json"]
        for key, mark in (("part_bytes", PART_BYTES),
                          ("b24_contract", B24_MARK.decode("ascii")),
                          ("b25_rule", B25_MARK.decode("ascii"))):
            fails.same("STAGING_MISMATCH", "staging_chain.json:" + key,
                       sc.get(key), mark)
        fails.same("STAGING_MISMATCH", "staging count", len(sc["units"]),
                   len(truth["staging"]))
        for s, t in zip(sc["units"], truth["staging"]):
            where = "staging %s b%s" % (t["unit"], t["binding_ordinal"])
            view, derived = staging_view(s), staging_truth(t)
            for field in sorted((set(view) | set(derived)) - {"files"}):
                fails.same("STAGING_MISMATCH", where + "." + field,
                           view.get(field), derived.get(field))
            fails.same("STAGING_MISMATCH", where + ".file count",
                       len(view["files"]), len(derived["files"]))
            for f, g in zip(view["files"], derived["files"]):
                for field in sorted(set(f) | set(g)):
                    fails.same("STAGING_MISMATCH", "%s.%s.%s" % (
                        where, g["name"], field), f.get(field), g.get(field))
        stated = src.get("eras") or {}
        for era in sorted(set(stated) | set(truth["eras"])):
            s, t = stated.get(era) or {}, truth["eras"].get(era) or {}
            for k in ("commit", "parent", "committed_utc"):
                fails.same("GIT_MISMATCH", "eras.%s.%s" % (era, k), s.get(k),
                           t.get(k))
            if era == "B23":
                fails.same("ERA_MISMATCH", "eras.B23.boundary_utc",
                           s.get("boundary_utc"), src["freeze"]["boundary_utc"])
            elif not (s.get("boundary_basis") or "").startswith(
                    "set by hand") and s.get("boundary_utc") != t.get(
                    "committed_utc"):
                fails.add("ERA_MISMATCH", "eras." + era,
                          "boundary %s is not the commit's time %s" % (
                              s.get("boundary_utc"), t.get("committed_utc")))
        for r in docs["requirement.json"]["requirements"]:
            era = ERA_OF_REQUIREMENT.get(r["id"])
            if era:
                fails.same("GIT_MISMATCH", "requirement %s commit" % r["id"],
                           r.get("commit"),
                           (truth["eras"].get(era) or {}).get("commit"))
        sections["staging"] = {
            "bindings": len(truth["staging"]),
            "files_over_one_part": sum(1 for s in truth["staging"]
                                       for f in s["files"]
                                       if f["needs_parts"]),
            "worktrees_on_disk": sum(1 for s in truth["staging"]
                                     if s["worktree"])}

    # The authority path.
    fails.same("AUTHORITY_MISMATCH", "accepted_sequences",
               ap["accepted_sequences"], truth["accepted"])

    # The objective and its run.
    po = docs["pilot4_objective.json"]
    fails.same("PLAN_MISMATCH", "orchestration_id",
               po["orchestration_run"]["orchestration_id"],
               truth["run"]["orchestration_id"])
    fails.same("PLAN_MISMATCH", "node ids", {
        n["node_key"]: n["node_id"] for n in po["orchestration_nodes"]
        if n["node_key"] in UNIT_ORDER}, truth["run"]["node_ids"])

    # The staged worktrees still on disk.
    for w in docs["terminal_lease_chain.json"].get("staged_worktrees", []):
        inputs = os.path.join(os.path.dirname(store.root), w["worktree"],
                              ".autobot", "inputs")
        unit = next((u for k in UNIT_ORDER for u in truth["units"][k]
                     if u["attempt_id"] == w["attempt_id"]), None)
        lent = ((unit or {}).get("execution") or {}).get("terminal") or {}
        note = ((unit or {}).get("execution") or {}).get("inputs_note")
        for f in w["files"]:
            path = os.path.join(inputs, f["name"])
            if os.path.isfile(path) and hash_path(path) != f["file_sha256"]:
                fails.add("STAGED_MISMATCH", w["worktree"] + "/" + f["name"])
            if f.get("store_object") and (
                    f["store_object"] != f["file_sha256"] or
                    store.get(f["store_object"]) is None):
                fails.add("STAGED_MISMATCH", w["worktree"] + "/" + f["name"],
                          "not the store object it names")
            if f["name"] == "README.md" and f["file_sha256"] != note:
                fails.add("STAGED_MISMATCH", w["worktree"],
                          "README.md is not the recorded inputs note")
            if f["name"] == "TERMINAL.md" and lent and \
                    lent.get("terminal_id") not in (f.get("text") or ""):
                fails.add("STAGED_MISMATCH", w["worktree"],
                          "TERMINAL.md does not name the lent terminal")
    return docs


def check_manifest(pkg, fails):
    path = os.path.join(pkg, "manifest.json")
    if not os.path.isfile(path):
        fails.add("MANIFEST_MISSING", "manifest.json")
        return
    with open(path, "rb") as fh:
        raw = fh.read()
    with open(os.path.join(pkg, "manifest.sha256"), "r",
              encoding="utf-8") as fh:
        stated = fh.read().split()[0]
    if hashlib.sha256(raw).hexdigest() != stated:
        fails.add("MANIFEST_MISMATCH", "manifest.sha256")
    manifest = json.loads(raw.decode("utf-8"))
    files = manifest.get("files", {})
    for rel, entry in sorted(files.items()):
        full = os.path.join(pkg, rel.replace("/", os.sep))
        if not os.path.isfile(full):
            fails.add("MANIFEST_MISMATCH", rel, "missing")
        elif hash_path(full) != entry["sha256"]:
            fails.add("MANIFEST_MISMATCH", rel, "changed")
    for rel in package_files(pkg):
        if rel not in files:
            fails.add("MANIFEST_MISMATCH", rel, "not in the manifest")


def package_files(pkg):
    out = []
    for root, _, names in os.walk(pkg):
        for name in names:
            rel = os.path.relpath(os.path.join(root, name), pkg).replace(
                os.sep, "/")
            if rel not in ("manifest.json", "manifest.sha256"):
                out.append(rel)
    return sorted(out)


# ------------------------------------------------- mechanism and tests

def mechanism(repo, requirement, truth):
    """Each requirement's phrases and tests in its own commit (v2: a
    requirement names its commit; v1: the package's) and not before it."""
    rows = []
    for req in requirement["requirements"]:
        commit = truth["git"]["commit"]
        if req.get("commit"):
            commit = (git_out(repo, "rev-parse", req["commit"]) or "").strip()
        parent = (git_out(repo, "rev-parse", commit + "^") or "").strip()
        for m in req.get("mechanism", []):
            now = git_out(repo, "show", "%s:%s" % (commit, m["path"])) or ""
            before = git_out(repo, "show", "%s:%s" % (parent, m["path"])) \
                or ""
            rows.append({"requirement": req["id"], "path": m["path"],
                         "phrase": m["commit_contains"],
                         "in_commit": m["commit_contains"] in now,
                         "in_parent": m["commit_contains"] in before,
                         "blob": (git_out(repo, "rev-parse", "%s:%s" % (
                             commit, m["path"])) or "").strip()})
        for t in req.get("tests", []):
            path, cls, name = t.split("::")
            text = git_out(repo, "show", "%s:%s" % (commit, path)) or ""
            old = git_out(repo, "show", "%s:%s" % (parent, path)) or ""
            rows.append({"requirement": req["id"], "test": t,
                         "in_commit": ("class %s(" % cls) in text and
                         ("def %s(" % name) in text,
                         "in_parent": ("def %s(" % name) in old})
    frozen_paths = [f for r in requirement["requirements"]
                    for f in r.get("frozen_paths", [])]
    changed = set(truth["git"]["changed_files"])
    for r in requirement["requirements"]:
        for ref in r.get("commits", []):
            commit = (git_out(repo, "rev-parse", ref) or "").strip()
            changed |= {p for p in (git_out(
                repo, "diff", "--name-only", commit + "^", commit) or ""
                ).splitlines() if p}
    frozen = sorted(p for p in changed
                    if any(p.startswith(f) for f in frozen_paths))
    return rows, frozen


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
            # v2: its module could not be collected (B24's test module
            # imports what its parent does not have).
            out[t] = "FAILED"
        else:
            out[t] = "NOT_RUN"
    summary = re.findall(r"(?m)^[= ]*(\d+ (?:passed|failed|error|skipped)"
                         r"[^\n=]* in [0-9.]+s[^\n=]*?)[= ]*\r?$", text)
    return out, (summary[-1].strip() if summary else None)


def extract_tree(repo, ref, dest):
    data = git_out(repo, "archive", "--format=tar", ref, binary=True)
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        tar.extractall(dest)
    return {"ref": (git_out(repo, "rev-parse", ref) or "").strip(),
            "tree": (git_out(repo, "rev-parse", ref + "^{tree}") or ""
                     ).strip(), "archive_sha256": digest(data)}


def test_groups(repo, requirement, truth):
    """(commit, parent, test ids) for each commit the requirements' tests
    belong to, in the order the requirements name them (v1: one, the
    package's commit)."""
    order, ids = [], {}
    for r in requirement["requirements"]:
        if not r.get("tests"):
            continue
        commit = truth["git"]["commit"]
        if r.get("commit"):
            commit = (git_out(repo, "rev-parse", r["commit"]) or "").strip()
        if commit not in ids:
            order.append(commit)
            ids[commit] = []
        ids[commit] += [t for t in r["tests"] if t not in ids[commit]]
    return [(c, (git_out(repo, "rev-parse", c + "^") or "").strip(), ids[c])
            for c in order]


def run_tests(repo, pkg, requirement, truth, tree_parent, python, full,
              keep_trees, v2=False):
    """Each tree is extracted from git into a new folder directly inside
    ``tree_parent`` (the repository's own parent by default), so a test
    that finds a sibling checkout from the tree's parent folder, as
    test_execution_boundary finds AutoSwarm, finds it as it does from the
    repository. The folders are removed afterwards unless kept. v2 runs
    each commit's tests on that commit's tree and on its parent's."""
    runs, by_commit, roots = {}, {}, {}
    for commit, parent, ids in test_groups(repo, requirement, truth):
        label = commit[:7] if v2 else "b23"
        sides = (("commit", commit), ("parent", parent))
        pair = {}
        for side, ref in sides:
            root = tempfile.mkdtemp(prefix="b23-tree-%s-%s-" % (
                side, ref[:7]), dir=tree_parent)
            roots[(commit, side)] = root
            pair[side] = dict(extract_tree(repo, ref, root), root=root)
        overlaid = sorted({t.split("::")[0] for t in ids})
        for rel in overlaid:
            shutil.copyfile(os.path.join(roots[(commit, "commit")], rel),
                            os.path.join(roots[(commit, "parent")], rel))
        # One pytest per test file: a module the parent cannot import
        # stops its own run (pytest finds no collector for its ids and runs
        # nothing), never another file's.
        files = []
        for t in ids:
            if t.split("::")[0] not in files:
                files.append(t.split("::")[0])
        for side, _ in sides:
            root = roots[(commit, side)]
            log, codes, commands = b"", [], []
            for rel in files:
                cmd = [python, "-m", "pytest"] + [
                    t.replace("tests/autobot/", "", 1) for t in ids
                    if t.split("::")[0] == rel] + [
                    "-v", "-rA", "-p", "no:cacheprovider", "--tb=line",
                    "--continue-on-collection-errors"]
                done = subprocess.run(
                    cmd, cwd=os.path.join(root, "tests", "autobot"),
                    env=dict(os.environ, PYTHONPATH=os.path.join(root,
                                                                 "src")),
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                log += ("=== b23_verify: %s ===\n" % rel).encode("utf-8") \
                    + done.stdout
                codes.append(done.returncode)
                commands.append(" ".join(cmd[1:]))
            name = "tests-%s-%s.log" % (label, side)
            with open(os.path.join(pkg, name), "wb") as fh:
                fh.write(log)
            outcomes, summary = test_outcomes(log, ids)
            pair[side] = dict(pair[side], log=name, log_sha256=digest(log),
                              exit_code=max(codes), exit_codes=codes,
                              outcomes=outcomes, summary=summary,
                              command=" ; ".join(commands),
                              overlaid_from_commit=overlaid
                              if side == "parent" else [])
        by_commit[commit] = pair
    main = truth["git"]["commit"]
    if v2:
        runs["by_commit"] = by_commit
    elif main in by_commit:
        runs.update(by_commit[main])
    if not full:
        # A full regression already recorded for this commit's tree stays;
        # check_tests re-hashes its log and checks its tree.
        try:
            before = read_json(os.path.join(pkg, "test_runs.json"))["runs"]
        except (OSError, ValueError, KeyError):
            before = {}
        kept = before.get("full_regression")
        if kept and kept.get("ref") == main:
            runs["full_regression"] = kept
    if full:
        if main in by_commit:
            tree = {k: by_commit[main]["commit"][k]
                    for k in ("ref", "tree", "archive_sha256", "root")}
        else:
            roots[(main, "commit")] = tempfile.mkdtemp(
                prefix="b23-tree-commit-%s-" % main[:7], dir=tree_parent)
            tree = dict(extract_tree(repo, main, roots[(main, "commit")]),
                        root=roots[(main, "commit")])
        root = roots[(main, "commit")]
        cmd = [python, "-m", "pytest", ".", "-q", "-p", "no:cacheprovider",
               "--tb=line", "-rfs"]
        done = subprocess.run(cmd, cwd=os.path.join(root, "tests", "autobot"),
                              env=dict(os.environ, PYTHONPATH=os.path.join(
                                  root, "src")),
                              stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT)
        name = "regression-%s-tree.log" % truth["git"]["commit"][:7]
        with open(os.path.join(pkg, name), "wb") as fh:
            fh.write(done.stdout)
        runs["full_regression"] = dict(
            tree, log=name, log_sha256=digest(done.stdout),
            exit_code=done.returncode, command=" ".join(cmd[1:]),
            summary=test_outcomes(done.stdout, [])[1])
    if not keep_trees:
        for root in roots.values():
            shutil.rmtree(root, ignore_errors=True)
    with open(os.path.join(pkg, "test_runs.json"), "w", encoding="utf-8",
              newline="\n") as fh:
        json.dump({"verifier": VERIFIER_ID, "tree_parent": tree_parent,
                   "trees_removed": not keep_trees, "runs": runs},
                  fh, sort_keys=True, indent=1)
        fh.write("\n")
    return runs


def check_tests(pkg, repo, requirement, truth, fails):
    """The recorded test runs: each log re-hashes and says what is
    recorded, and the trees are the commit's and its parent's."""
    path = os.path.join(pkg, "test_runs.json")
    if not os.path.isfile(path):
        return None
    runs = read_json(path)["runs"]
    main = truth["git"]["commit"]
    checks = []
    if "by_commit" in runs:     # v2: each commit's tests and its parent's
        groups = {c: (p, ids) for c, p, ids in test_groups(
            repo, requirement, truth)}
        for commit, pair in sorted(runs["by_commit"].items()):
            if commit not in groups:
                fails.add("TEST_TREE_MISMATCH", commit,
                          "no requirement's tests are for this commit")
                continue
            parent, ids = groups[commit]
            checks += [("commit@" + commit[:7], pair.get("commit"), commit,
                        ids),
                       ("parent@" + commit[:7], pair.get("parent"), parent,
                        ids)]
        for commit in sorted(set(groups) - set(runs["by_commit"])):
            fails.add("TEST_LOG_MISSING", commit, "its tests were not run")
    else:
        ids = [t for r in requirement["requirements"]
               for t in r.get("tests", [])]
        for side in ("commit", "parent"):
            if side in runs:
                checks.append((side, runs[side], truth["git"][side], ids))
    if "full_regression" in runs:
        checks.append(("full_regression", runs["full_regression"], main,
                       None))
    for label, run, expect, ids in checks:
        if not run:
            fails.add("TEST_LOG_MISSING", label)
            continue
        log_path = os.path.join(pkg, run["log"])
        if not os.path.isfile(log_path):
            fails.add("TEST_LOG_MISSING", run["log"])
            continue
        with open(log_path, "rb") as fh:
            log = fh.read()
        fails.same("TEST_LOG_MISMATCH", run["log"], run["log_sha256"],
                   digest(log))
        fails.same("TEST_TREE_MISMATCH", label, run["ref"], expect)
        if ids is not None:
            fails.same("TEST_LOG_MISMATCH", label + ".outcomes",
                       run["outcomes"], test_outcomes(log, ids)[0])
    return runs


def regression_check(pkg, repo, log_name, baseline_rel):
    with open(os.path.join(pkg, log_name), "rb") as fh:
        text = fh.read().decode("utf-8", "replace")
    with open(os.path.join(repo, baseline_rel.replace("/", os.sep)), "r",
              encoding="utf-8") as fh:
        baseline = sorted(l.strip() for l in fh if l.strip())
    failed = sorted(re.findall(r"(?m)^FAILED (\S+)", text))
    summary = re.findall(r"(?m)^=*\s*(\d+ failed, \d+ passed.*)$", text)
    return {"log": log_name, "failed": len(failed),
            "equals_baseline": failed == baseline,
            "missing_from_baseline": sorted(set(failed) - set(baseline)),
            "baseline_not_failed": sorted(set(baseline) - set(failed)),
            "summary": summary[-1].strip() if summary else None}


# ------------------------------------------------------- planted faults

def _edit_json(path, change):
    doc = read_json(path)
    change(doc)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh, sort_keys=True, indent=1, ensure_ascii=False)
        fh.write("\n")


def _first_included(pkg, role_word):
    listing = read_json(os.path.join(pkg, "content_objects.json"))
    for o in listing["objects"]:
        if o.get("included") and any(r.endswith(role_word)
                                     for r in o["roles"]):
            return o["address"][7:]
    return None


def _flip_byte(path):
    with open(path, "rb") as fh:
        data = bytearray(fh.read())
    data[len(data) // 2] ^= 0x01
    with open(path, "wb") as fh:
        fh.write(bytes(data))


def _drop_journal_line(pkg):
    path = os.path.join(pkg, "transition_journal.jsonl")
    with open(path, "rb") as fh:
        lines = fh.read().split(b"\n")
    del lines[len(lines) // 2]
    with open(path, "wb") as fh:
        fh.write(b"\n".join(lines))


def _alter_journal_payload(pkg):
    path = os.path.join(pkg, "transition_journal.jsonl")
    with open(path, "rb") as fh:
        lines = fh.read().split(b"\n")
    i = len(lines) // 3
    e = json.loads(lines[i].decode("utf-8"))
    e["payload"] = e["payload"].replace('"', '"x', 1) \
        if '"' in e["payload"] else e["payload"] + " "
    lines[i] = json.dumps(e, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=False).encode("utf-8")
    with open(path, "wb") as fh:
        fh.write(b"\n".join(lines))


def _first_claim(doc, result):
    return next(c for c in doc["claims"] if c["result"] == result)


FAULTS = [
    ("lent terminal changed", "CLAIM_MISMATCH", lambda p: _edit_json(
        os.path.join(p, "terminal_lease_chain.json"),
        lambda d: _first_claim(d, "MISMATCH")["lent_terminal"].update(
            terminal_id="tzzzzzz"))),
    ("reported terminal changed", "CLAIM_MISMATCH", lambda p: _edit_json(
        os.path.join(p, "terminal_lease_chain.json"),
        lambda d: _first_claim(d, "MISMATCH")["reported_terminal"].update(
            terminal_id="tzzzzzz"))),
    ("claim result turned to MATCH", "CLAIM_MISMATCH", lambda p: _edit_json(
        os.path.join(p, "terminal_lease_chain.json"),
        lambda d: _first_claim(d, "MISMATCH").update(result="MATCH"))),
    ("transcript cwd changed", "CLAIM_MISMATCH", lambda p: _edit_json(
        os.path.join(p, "terminal_lease_chain.json"),
        lambda d: _first_claim(d, "MISMATCH")["session"]["facts"]["meta"]
        .update(cwd="C:\\Users\\dimas\\swarm-coordinator"))),
    ("review result address changed", "CHAIN_MISMATCH", lambda p: _edit_json(
        os.path.join(p, "revision_chain.json"),
        lambda d: d["reviews"][0].update(result="sha256:" + "0" * 64))),
    ("review-of target changed", "CHAIN_MISMATCH", lambda p: _edit_json(
        os.path.join(p, "revision_chain.json"),
        lambda d: d["reviews"][0].update(review_of=["sha256:" + "1" * 64]))),
    ("judgment changed", "CHAIN_MISMATCH", lambda p: _edit_json(
        os.path.join(p, "revision_chain.json"),
        lambda d: d["reviews"][0].update(judgment="ACCEPT"))),
    ("fake previous result given", "CHAIN_MISMATCH", lambda p: _edit_json(
        os.path.join(p, "revision_chain.json"),
        lambda d: d["syntheses"][1]["given"].append(
            {"workstream": SYNTHESIS, "sequence_id": "sq_fake",
             "attempt_id": "at_fake",
             "content_sha256": d["syntheses"][0]["result"]}))),
    ("revision instruction said to carry a dropped correction",
     "CHAIN_MISMATCH", lambda p: _edit_json(
         os.path.join(p, "revision_chain.json"),
         lambda d: [x["description_probes"].update({"query text": True})
                    for x in d["decisions"]])),
    ("regression removed", "CHAIN_MISMATCH", lambda p: _edit_json(
        os.path.join(p, "revision_chain.json"),
        lambda d: d.update(regressions=[]))),
    ("record object altered", "OBJECT_MISMATCH", lambda p: _flip_byte(
        os.path.join(p, "objects", _first_included(p, " record")))),
    ("snapshot hash changed", "SNAPSHOT_MISMATCH", lambda p: _edit_json(
        os.path.join(p, "source_snapshot.json"),
        lambda d: d["sources"]["autobot.db"].update(
            sha256="sha256:" + "2" * 64))),
    ("journal entry removed", "JOURNAL_GAP", _drop_journal_line),
    ("journal payload altered", "JOURNAL_BROKEN", _alter_journal_payload),
    ("git tree changed", "GIT_MISMATCH", lambda p: _edit_json(
        os.path.join(p, "source_snapshot.json"),
        lambda d: d["git"].update(tree="3" * 40))),
    ("durable row altered", "ROW_HASH", lambda p: _edit_json(
        os.path.join(p, "durable_rows.json"),
        lambda d: d["tables"][
            "intelligence.db:orchestration_authority_bindings"][0]["row"]
        .update(status="COMPLETED" if d["tables"][
            "intelligence.db:orchestration_authority_bindings"][0]["row"][
            "status"] != "COMPLETED" else "FAILED"))),
    ("durable row and its hash altered together", "ROW_MISMATCH",
     lambda p: _edit_json(os.path.join(p, "durable_rows.json"),
                          lambda d: _rehash_row(d))),
]


def _first_revised(doc):
    return next(s for s in doc["syntheses"] if s.get("consumption"))


def _bump_consumption(doc):
    entry = _first_revised(doc)["consumption"]["inputs"][0]
    entry["lines_seen_in_any_output"] += 1


def _drop_selected_review(doc):
    s = _first_revised(doc)
    s["revision_inputs"] = s["revision_inputs"][:-1]


FAULTS += [
    ("a revision input's consumption count changed", "CHAIN_MISMATCH",
     lambda p: _edit_json(os.path.join(p, "revision_chain.json"),
                          _bump_consumption)),
    ("a review dropped from a recorded selection", "CHAIN_MISMATCH",
     lambda p: _edit_json(os.path.join(p, "revision_chain.json"),
                          _drop_selected_review)),
]


def _rehash_row(doc):
    e = doc["tables"]["autobot.db:sequences"][0]
    e["row"]["state"] = "ABANDONED" if e["row"]["state"] != "ABANDONED" \
        else "COMPLETED"
    e["row_sha256"] = digest(canon(e["row"]).encode("utf-8"))


# v2: one planted fault for each new check; each has data to change in
# any package that holds a revision and a staged file over one part.

def _first_long_file(doc):
    return next(f for s in doc["units"] for f in s["files"]
                if f["needs_parts"])


def _first_revision_staging(doc):
    return next(s for s in doc["units"] if any(
        f["kind"] in ("previous", "review") for f in s["files"]))


def _first_mentioning(doc):
    return next(s for s in doc["syntheses"]
                if s.get("result_review_mentions"))


def _flip_recorded_parts(doc):
    f = _first_long_file(doc)
    f["parts_recorded"] = [dict(p) for p in f["parts_by_rule"]] \
        if f["parts_recorded"] is None else None


def _flip_rule_line(doc):
    s = _first_revision_staging(doc)
    s["b25_rule_line"] = None if s["b25_rule_line"] else {
        "byte_offset": 0, "byte_length": 1,
        "line_sha256": "sha256:" + "5" * 64,
        "text": B25_MARK.decode("ascii")}


def _add_part_read(doc):
    entry = _first_revised(doc)["consumption"]["inputs"][0]
    entry["parts_read"] = entry.get("parts_read", []) + [
        "%s.part99.md" % entry["name"][:-3]]


def _move_era(doc):
    doc["eras"]["B24"].update(boundary_basis="the commit's own time",
                              boundary_utc="2026-11-01T00:00:00Z")


FAULTS_V2 = [
    ("a part the rule gives changed", "STAGING_MISMATCH",
     lambda p: _edit_json(os.path.join(p, "staging_chain.json"),
                          lambda d: _first_long_file(d)["parts_by_rule"][0]
                          .update(part_sha256="sha256:" + "4" * 64))),
    ("recorded parts added or removed", "STAGING_MISMATCH",
     lambda p: _edit_json(os.path.join(p, "staging_chain.json"),
                          _flip_recorded_parts)),
    ("a note's citation rule added or removed", "STAGING_MISMATCH",
     lambda p: _edit_json(os.path.join(p, "staging_chain.json"),
                          _flip_rule_line)),
    ("a result's review mention removed", "CHAIN_MISMATCH",
     lambda p: _edit_json(os.path.join(p, "revision_chain.json"),
                          lambda d: _first_mentioning(d)[
                              "result_review_mentions"].pop())),
    ("a part read added", "CHAIN_MISMATCH",
     lambda p: _edit_json(os.path.join(p, "revision_chain.json"),
                          _add_part_read)),
    ("an era moved off its commit's time", "ERA_MISMATCH",
     lambda p: _edit_json(os.path.join(p, "source_snapshot.json"),
                          _move_era)),
    ("an era's commit time changed", "GIT_MISMATCH",
     lambda p: _edit_json(os.path.join(p, "source_snapshot.json"),
                          lambda d: d["eras"]["B25"].update(
                              committed_utc="2026-11-30T00:00:00Z"))),
]


def run_matrix(pkg, truth, snaps, store, work, v2=False):
    results = []
    for title, expected, plant in FAULTS + (FAULTS_V2 if v2 else []):
        tmp = tempfile.mkdtemp(prefix="b23-fault-", dir=work)
        copy = os.path.join(tmp, "package")
        shutil.copytree(pkg, copy)
        try:
            plant(copy)
            fails = Failures()
            check_package(copy, truth, snaps, store, fails, {}, v2)
            codes = fails.codes()
            results.append({"fault": title, "expected": expected,
                            "caught": expected in codes, "codes": codes})
        except Exception as exc:  # a fault that breaks reading is caught
            results.append({"fault": title, "expected": expected,
                            "caught": False, "codes": ["ERROR"],
                            "error": repr(exc)})
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    return results


def manifest_fault(pkg, work):
    """A file changed after the manifest was written is caught."""
    tmp = tempfile.mkdtemp(prefix="b23-fault-", dir=work)
    copy = os.path.join(tmp, "package")
    shutil.copytree(pkg, copy)
    try:
        write_manifest(copy, {}, {})
        _edit_json(os.path.join(copy, "requirement.json"),
                   lambda d: d.update(commit="0" * 40))
        fails = Failures()
        check_manifest(copy, fails)
        return {"fault": "file changed after the manifest",
                "expected": "MANIFEST_MISMATCH",
                "caught": "MANIFEST_MISMATCH" in fails.codes(),
                "codes": fails.codes()}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def write_manifest(pkg, tools, stamp):
    files = {rel: {"sha256": hash_path(os.path.join(pkg, rel)),
                   "bytes": os.path.getsize(os.path.join(pkg, rel))}
             for rel in package_files(pkg)}
    manifest = {"verifier": VERIFIER_ID, "snapshot": stamp, "tools": tools,
                "files": files}
    raw = (json.dumps(manifest, sort_keys=True, indent=1) + "\n").encode(
        "utf-8")
    with open(os.path.join(pkg, "manifest.json"), "wb") as fh:
        fh.write(raw)
    with open(os.path.join(pkg, "manifest.sha256"), "w", encoding="utf-8",
              newline="\n") as fh:
        fh.write("%s  manifest.json\n" % hashlib.sha256(raw).hexdigest())
    return hashlib.sha256(raw).hexdigest()


# -------------------------------------------------------- reconciliation

def status_of(flags):
    flags = [f for f in flags if f is not None]
    if not flags:
        return "OPEN"
    return "PASS" if all(flags) else "FAIL"


def parts_hold(f):
    """D-TF-72 for one staged file (re-derived): a file over one part was
    recorded in exactly the parts the rule gives, the note names them with
    the file's size and line count, and any worktree still on disk holds
    them; a file within one part has none."""
    rule = f["parts_by_rule"]
    if not f["needs_parts"]:
        return f["parts_recorded"] is None and f["note_parts_line"] is None
    if f["parts_recorded"] != rule or not f["note_parts_text"]:
        return False
    m = PARTS_SENTENCE.search(f["note_parts_text"])
    if not m or [int(m.group(1)), int(m.group(2)), int(m.group(3)),
                 m.group(4), m.group(5)] != [
                     f["byte_count"], f["line_count"], len(rule),
                     rule[0]["name"], rule[-1]["name"]]:
        return False
    return f["parts_on_disk"] is None or f["parts_on_disk"] == [
        [p["name"] + ".md", p["part_sha256"], p["byte_count"]] for p in rule]


def reconcile(truth, links, mech, frozen, fails, matrix, regression, runs,
              boundary, lease_held, guard_tests, v2=False, eras=None,
              req_commits=None):
    integrity = not fails.items
    caught = all(m["caught"] for m in matrix) if matrix else None
    eras = eras or {}
    by_req = {}
    for m in mech:
        by_req.setdefault(m["requirement"], []).append(m)

    def mech_status(req):
        rows = by_req.get(req, [])
        code = [r for r in rows if "phrase" in r]
        tests = [r for r in rows if "test" in r]
        ok = bool(code) and all(r["in_commit"] and not r["in_parent"]
                                for r in code) and all(r["in_commit"]
                                                       for r in tests)
        ran = runs or {}
        if "by_commit" in ran:      # v2: the requirement's own commit
            ran = ran["by_commit"].get((req_commits or {}).get(req)) or {}
        if not (ran.get("commit") and ran.get("parent")):
            return "OPEN" if ok else "FAIL"
        guards = set(guard_tests.get(req, []))
        for r in tests:
            t = r["test"]
            ok = ok and ran["commit"]["outcomes"].get(t) == "PASSED"
            if t in guards:
                ok = ok and ran["parent"]["outcomes"].get(t) == "PASSED"
            else:
                ok = ok and ran["parent"]["outcomes"].get(t) == "FAILED"
        return "PASS" if ok else "FAIL"

    # v2: each fix's era, from its stated start (checked against git).
    b24 = (eras.get("B24") or {}).get("boundary_utc") or "9999"
    b25 = (eras.get("B25") or {}).get("boundary_utc") or "9999"

    def era_of(when):
        when = when or ""
        return "B25" if when >= b25 else "B24" if when >= b24 else \
            "B23" if when >= boundary else "before B23"

    # A unit's terminal guidance is its frozen prompt: B23's contract text
    # reaches only records frozen after the boundary, whenever dispatched.
    def post(claim):
        return (claim.get("record_frozen_utc") or "") >= boundary

    pre69 = [l for l, c in zip(links, truth["claims"])
             if c["unit"] in INVESTIGATORS and not post(c)]
    defect69 = [all(v for k, v in l.items() if isinstance(v, bool))
                for l in pre69]
    post_claims = [c for c in truth["claims"] if post(c)]
    fix69 = [c["result"] == "MATCH" for c in post_claims
             if c["result"] in ("MATCH", "MISMATCH")]
    open69 = [c["claim_id"] for c in post_claims if c["result"] == "OPEN"]
    era_consistent = [c["prompt_has_b23_contract"] == post(c)
                      for c in truth["claims"] if c["guidance"]]
    other69 = [{"claim_id": c["claim_id"], "unit": c["unit"],
                "binding_ordinal": c["binding_ordinal"],
                "lent": c["lent"], "reported": c["reported"],
                "record_frozen_utc": c["record_frozen_utc"],
                "attempt_created_utc": c["attempt_created_utc"],
                "probed": sorted({p for pr in c["probes"] or []
                                  for p in pr[2]}),
                "created": [x[0] for x in c["created"] or []]}
               for c in truth["claims"] if c["result"] == "MISMATCH" and
               c["unit"] not in INVESTIGATORS and not post(c)]

    rv = truth["revision"]
    reviews, syntheses = rv["reviews"], rv["syntheses"]
    applied = [d for d in rv["decisions"] if d["status"] == "APPLIED"]
    link70 = []
    for k, r in enumerate(reviews):
        if k < len(syntheses) and r["accepted"]:
            link70.append(r["review_of"] == [syntheses[k]["record_hash"]])
            link70.append(r["given_synthesis"] == [syntheses[k]["result"]])
            link70.append(r["judgment"] == r["judgment_recorded"])
    for k, d in enumerate(applied):
        if k < len(syntheses):
            link70.append(d["replaced_sequence"] ==
                          syntheses[k]["sequence_id"])
        if k + 1 < len(syntheses):
            link70.append(syntheses[k + 1]["bound_utc"] >= d["created_utc"])
    pre_revisions = [s for s in syntheses[1:]
                     if (s["attempt_created_utc"] or "") < boundary]
    invest = sorted(rv["investigations"].values())
    link70 += [s["given"] == invest and not s["revision_inputs"]
               for s in pre_revisions]
    link70.append(bool(rv["regressions"]))
    # After B23: the unit run again is given the result its newest review
    # examined and every judged review, in order, by their addresses; and
    # the revision instruction states every correction any review raised.
    fix70, given70 = [], []
    for k, s in enumerate(syntheses):
        if k == 0 or (s["attempt_created_utc"] or "") < boundary:
            continue
        ri = s["revision_inputs"] or []
        prev = [i for i in ri if i.get("kind") == "previous"]
        revs = [i for i in ri if i.get("kind") == "review"]
        judged = [r for r in reviews[:k] if r["judgment"]]
        fix70.append(
            len(prev) == 1 and
            prev[0].get("content_sha256") == syntheses[k - 1]["result"] and
            prev[0].get("sequence_id") == syntheses[k - 1]["sequence_id"] and
            reviews[k - 1]["review_of"] == [syntheses[k - 1]["record_hash"]]
            and [i.get("content_sha256") for i in revs] ==
            [r["result"] for r in judged] and
            [i.get("judgment") for i in revs] ==
            [r["judgment"] for r in judged])
        given70.append({"binding_ordinal": s["binding_ordinal"],
                        "sequence_id": s["sequence_id"],
                        "previous": [i.get("content_sha256") for i in prev],
                        "reviews": [[i.get("name"), i.get("content_sha256"),
                                     i.get("judgment")] for i in revs]})
    said70, missing70 = [], {}
    for k, d in enumerate(applied):
        if d["created_utc"] < boundary:
            continue
        raised_before = {p for r in reviews[:k + 1]
                         for p, v in r["raised"].items() if v}
        missing = sorted(p for p in raised_before
                         if not d["description_probes"][p])
        missing70[d["proposal_id"]] = missing
        said70.append(not missing)

    # The three questions of a revision after B23.
    #   1. Selection: is what Autobot recorded in execution.revision_inputs
    #      what review_history's rule gives? Every review binding before
    #      this one whose result says EXAMINED and states a judgment,
    #      oldest first, and the result the newest one's review-of edge
    #      names; nothing when none of them rejected.
    #   2. Staging: is each input its sequence's accepted result, and does
    #      the inputs note name it with its sequence and judgment?
    #   3. Consumption: did the file's text reach the session's outputs?
    accepted_units = {u["sequence_id"]: u for key in UNIT_ORDER
                      for u in truth["units"][key] if u["accepted"]}
    q1, q2, q3, detail70 = [], [], [], []
    for k, s in enumerate(syntheses):
        if k == 0 or (s["attempt_created_utc"] or "") < boundary:
            continue
        history = [r for r in reviews
                   if r["binding_ordinal"] < s["binding_ordinal"] and
                   r["accepted"] and r["examined"] == "EXAMINED" and
                   r["judgment"]]
        expected = []
        if any(r["judgment"] == "REJECT" for r in history):
            newest = history[-1]
            prev = next((x for x in syntheses
                         if [x["record_hash"]] == newest["review_of"]), None)
            if prev and prev["result"]:
                expected.append(["%s.previous" % SYNTHESIS, "previous",
                                 prev["sequence_id"], prev["attempt_id"],
                                 prev["result"], newest["judgment"]])
            expected += [["%s.%s" % (REVIEW, r["binding_ordinal"]), "review",
                          r["sequence_id"], r["attempt_id"], r["result"],
                          r["judgment"]] for r in history]
        got = [[i.get("name"), i.get("kind"), i.get("sequence_id"),
                i.get("attempt_id"), i.get("content_sha256"),
                i.get("judgment")] for i in (s["revision_inputs"] or [])]
        q1.append(got == expected)
        staged = bool(s["consumption"])
        for i in s["consumption"] or []:
            unit = accepted_units.get(i["sequence_id"])
            staged = staged and unit is not None and \
                unit["result"] == i["content_sha256"] and \
                unit["attempt_id"] == i["attempt_id"] and \
                i["note_line"] is not None and \
                i["note_names_sequence_and_judgment"]
        q2.append(staged)
        entry = {"binding_ordinal": s["binding_ordinal"],
                 "sequence_id": s["sequence_id"],
                 "selection_as_review_history_gives": got == expected,
                 "expected": expected, "staged_as_accepted": staged}
        if v2:
            entry["era"] = era_of(s["attempt_created_utc"])
        if s["accepted"]:
            files = []
            for i in s["consumption"] or []:
                total = i["lines_total"]
                ratio = i["lines_seen_in_any_output"] / float(total) \
                    if total else 1.0
                files.append(dict({
                    "name": i["name"], "lines_total": total,
                    "lines_seen_in_its_reads": i["lines_seen_in_its_reads"],
                    "lines_seen_in_any_output":
                        i["lines_seen_in_any_output"],
                    "reads": len(i["reads"]),
                    "gate_verdicts": sorted({v for r in i["reads"]
                                             for v in r[4] if v}),
                    "consumed": ratio >= 0.95}, **({
                        "parts": len(i["parts"]),
                        "parts_read": len(i["parts_read"])} if v2 else {})))
            q3.append(bool(files) and all(f["consumed"] for f in files))
            entry["files"] = files
        else:
            entry["files"] = "not collected at capture"
        detail70.append(entry)

    auth_ok = [a["attempt_state"] == "VERIFIED" and
               a["verification_outcomes"] and
               all(o in ("PASS", "ATTESTED")
                   for o in a["verification_outcomes"]) and
               a["receipt_completeness"] == "COMPLETE" and
               a["acceptance_rule"] in ACCEPTING_RULES
               for a in truth["authority"]]
    full = (runs or {}).get("full_regression")

    def row(req, mechanism_, mech_art, prod, prod_art, proof, proof_art,
            note=""):
        return {"requirement": req, "mechanism": mechanism_,
                "mechanism_artifacts": mech_art,
                "production_evidence": prod,
                "production_artifacts": prod_art,
                "independent_proof": proof, "proof_artifacts": proof_art,
                "note": note}

    proof = "PASS" if integrity and caught else ("OPEN" if caught is None
                                                 else "FAIL")
    rows = [
        row("D-TF-69", mech_status("D-TF-69"),
            ["requirement.json", "test_runs.json"],
            {"defect_before_b23": status_of(defect69),
             "fix_after_b23": status_of(fix69) if fix69 else "OPEN",
             "guidance_era_consistent": status_of(era_consistent),
             "other_mismatches_before_b23": other69},
            ["terminal_lease_chain.json"] + (
                ["open: %s (not collected at capture)" % ", ".join(open69)]
                if open69 else []),
            proof, ["independent_validation.json",
                    "adversarial_matrix.json"],
            "defect_before_b23 is the four investigator chains, link by"
            " link. A unit's guidance is its frozen prompt, so the fix is"
            " shown only by a unit whose record was frozen after the"
            " boundary, lent a terminal and collected; a unit dispatched"
            " after B23 on a record frozen before it ran on the old text."),
        row("D-TF-70", mech_status("D-TF-70"),
            ["requirement.json", "test_runs.json"],
            {"defect_before_b23": status_of(link70),
             "q1_selection_after_b23": status_of(q1) if q1 else "OPEN",
             "q2_staging_after_b23": status_of(q2) if q2 else "OPEN",
             "q3_consumption_after_b23": status_of(q3) if q3 else "OPEN",
             "revisions_after_b23": detail70,
             "fix_after_b23_inputs": status_of(fix70) if fix70 else "OPEN",
             "fix_after_b23_inputs_given": given70,
             "fix_after_b23_instruction": status_of(said70) if said70
             else "OPEN",
             "fix_after_b23_instruction_missing": missing70},
            ["revision_chain.json"],
            proof, ["independent_validation.json",
                    "adversarial_matrix.json"],
            "Inputs: each unit run again after B23 was given, by address,"
            " the result its newest review examined and every judged"
            " review in order. Instruction: each REVISE_UNIT applied after"
            " B23 is checked for every correction phrase any review up to"
            " it raised; the phrases it lacks are listed."),
        row("NO_AUTHORITY_BYPASS", "PASS" if not frozen else "FAIL",
            ["source_snapshot.json:git.changed_files"],
            status_of(auth_ok), ["authority_path.json", "units.json",
                                 "transition_journal.jsonl"],
            "PASS" if truth["journal"]["chain_ok"] and integrity else "FAIL",
            ["independent_validation.json"],
            "B23 touches no file under the frozen paths; each accepted"
            " sequence used is VERIFIED, all assertions PASS, receipt"
            " COMPLETE, accepted by t-s14/t-s20 in a journal re-hashed from"
            " genesis."),
        row("NO_REGRESSION", "NOT_APPLICABLE", [],
            "PASS" if regression and regression["equals_baseline"] else
            "FAIL", [regression["log"]] if regression else [],
            ("PASS" if full and full.get("equals_baseline") else "FAIL")
            if full else "OPEN",
            [full["log"]] if full else [],
            "The recorded run is the working tree's at roimpl-184; the"
            " independent run, when present, is the commit's own tree"
            " extracted from git."),
        row("SNAPSHOT_FREEZE", "NOT_APPLICABLE", [],
            "PASS" if not lease_held else "OPEN",
            ["source_snapshot.json:freeze"],
            "PASS" if integrity else "FAIL",
            ["independent_validation.json"],
            "OPEN while the snapshot is an online copy taken with the"
            " driver lease held; re-run the extractor with"
            " --require-freeze once the driver stops."),
    ]
    if not v2:
        return rows
    control = [e for e in ("B24", "B25") if (eras.get(e) or {}).get(
        "boundary_basis", "").startswith("set by hand")]
    control_note = (" CONTROL RUN: the era start of %s was set by hand, so"
                    " this row tests the check; it is not evidence."
                    % " and ".join(control)) if control else ""

    # D-TF-71: a unit whose prompt was frozen after B24's commit is told
    # the lent terminal's exact path, reports the lent terminal, and read
    # .autobot/inputs/TERMINAL.md in its own directory.
    def post24(c):
        return (c.get("record_frozen_utc") or "") >= b24
    era71 = [c["prompt_has_b24_contract"] == post24(c)
             for c in truth["claims"] if c["guidance"]]
    after71 = [c for c in truth["claims"] if post24(c)]
    fix71 = [c["result"] == "MATCH" for c in after71
             if c["result"] in ("MATCH", "MISMATCH")]
    exact71, detail71 = [], []
    for c in after71:
        if not c["lent"]:
            continue
        probed = sorted({p for pr in c["probes"] or [] for p in pr[2]})
        exact = any(p.replace("/", "\\").lower().endswith(
            ".autobot\\inputs\\terminal.md") and under(p, c["cwd"] or "")
            for p in probed)
        if c["probes"] is not None:
            exact71.append(exact)
        detail71.append({
            "claim_id": c["claim_id"], "unit": c["unit"],
            "binding_ordinal": c["binding_ordinal"],
            "record_frozen_utc": c["record_frozen_utc"],
            "lent": c["lent"], "reported": c["reported"],
            "result": c["result"], "paths_probed": probed,
            "exact_path_read": exact if c["probes"] is not None else None,
            "lent_terminal_calls": c["lent_calls"]})

    # D-TF-72: a binding dispatched after B24's commit is staged each long
    # file in exactly the parts the rule gives; a revision reads them.
    def after_dispatch(s, start):
        return (s.get("attempt_created_utc") or "") >= start
    era72, parts72, detail72 = [], [], []
    for s in truth.get("staging", []):
        if not s["inputs_note"]:
            continue    # nothing was staged for it
        after = after_dispatch(s, b24)
        long_ = [f for f in s["files"] if f["needs_parts"]]
        if long_ or not after:
            era72.append(bool(s["recorded_part_names"]) ==
                         (after and bool(long_)))
        if not after:
            continue
        held = [parts_hold(f) for f in s["files"]]
        parts72 += held
        detail72.append({
            "unit": s["unit"], "binding_ordinal": s["binding_ordinal"],
            "attempt_created_utc": s["attempt_created_utc"],
            "worktree": s["worktree"],
            "files": [{"name": f["name"], "byte_count": f["byte_count"],
                       "parts_by_rule": len(f["parts_by_rule"]),
                       "parts_recorded": len(f["parts_recorded"])
                       if f["parts_recorded"] is not None else None,
                       "parts_on_disk": len(f["parts_on_disk"])
                       if f["parts_on_disk"] is not None else None,
                       "holds": h} for f, h in zip(s["files"], held)]})
    read72 = [bool(e["files"]) and all(f["consumed"] for f in e["files"])
              for e in detail70 if e.get("era") in ("B24", "B25") and
              isinstance(e["files"], list)]

    # D-TF-73: a revision dispatched after B25's commit is told to cite
    # what its reviewer is given, and its result names no review.
    era73, rule73, cites73, detail73 = [], [], [], []
    for s in truth.get("staging", []):
        if not s["inputs_note"]:
            continue
        revision = any(f["kind"] in ("previous", "review")
                       for f in s["files"])
        era73.append(bool(s["b25_rule_line"]) ==
                     (revision and after_dispatch(s, b25)))
        if revision and after_dispatch(s, b25):
            with_inputs = any(f["kind"] == "predecessor" for f in s["files"])
            rule73.append(bool(s["b25_rule_line"]) and
                          s["b25_rule_with_inputs"] == with_inputs)
    for syn in syntheses:
        s = next((x for x in truth.get("staging", [])
                  if x["unit"] == SYNTHESIS and
                  x["sequence_id"] == syn["sequence_id"]), None)
        if s is None or not s["inputs_note"] or not syn["revision_inputs"] \
                or not after_dispatch(s, b25):
            continue
        if syn["accepted"] and syn["review_mentions"] is not None:
            cites73.append(not syn["review_mentions"])
        detail73.append({
            "binding_ordinal": syn["binding_ordinal"],
            "sequence_id": syn["sequence_id"],
            "attempt_created_utc": syn["attempt_created_utc"],
            "rule_stated": bool(s["b25_rule_line"]),
            "result_lines_naming_a_review": [[m[0], m[2]] for m in
                                             syn["review_mentions"] or []]
            if syn["accepted"] else "not collected at capture"})

    proofs = ["independent_validation.json", "adversarial_matrix.json"]
    rows[2:2] = [
        row("D-TF-71", mech_status("D-TF-71"),
            ["requirement.json", "test_runs.json"],
            {"guidance_era_consistent": status_of(era71),
             "fix_after_b24": status_of(fix71) if fix71 else "OPEN",
             "exact_path_read_after_b24": status_of(exact71) if exact71
             else "OPEN",
             "claims_after_b24": detail71},
            ["terminal_lease_chain.json"], proof, proofs,
            "A unit's guidance is its frozen prompt, so the fix is shown by"
            " a unit whose record was frozen after B24's commit, lent a"
            " terminal and collected: it reports the lent terminal, and its"
            " session read .autobot/inputs/TERMINAL.md in its own"
            " directory." + control_note),
        row("D-TF-72", mech_status("D-TF-72"),
            ["requirement.json", "test_runs.json"],
            {"staging_era_consistent": status_of(era72),
             "parts_as_the_rule_gives_after_b24": status_of(parts72)
             if parts72 else "OPEN",
             "revision_inputs_read_after_b24": status_of(read72) if read72
             else "OPEN",
             "units_after_b24": detail72},
            ["staging_chain.json", "revision_chain.json"], proof, proofs,
            "Staging happens at dispatch, so the fix is shown by a binding"
            " whose attempt was created after B24's commit. Each staged file"
            " over 16,000 bytes is recorded in exactly the parts the"
            " verifier's own cut gives, named in the note with its size and"
            " line count, and so held by its worktree when still on disk. A"
            " revision's input counts as read when 95% of its distinct lines"
            " reached the session's outputs." + control_note),
        row("D-TF-73", mech_status("D-TF-73"),
            ["requirement.json", "test_runs.json"],
            {"note_era_consistent": status_of(era73),
             "rule_stated_after_b25": status_of(rule73) if rule73
             else "OPEN",
             "result_names_no_review_after_b25": status_of(cites73)
             if cites73 else "OPEN",
             "revisions_after_b25": detail73},
            ["staging_chain.json", "revision_chain.json"], proof, proofs,
            "A revision dispatched after B25's commit: its inputs note states"
            " the rule, in the variant for work with predecessor inputs, and"
            " its accepted result names no review (its reviewer is never"
            " given one). Each line naming a review is listed. The"
            " Engineer's revision instruction is not checked here."
            + control_note)]
    for r in rows:
        if r["requirement"] == "NO_AUTHORITY_BYPASS":
            r["note"] = ("B23, B24 and B25 touch no file under the frozen"
                         " paths; each accepted sequence used is VERIFIED,"
                         " all assertions PASS, receipt COMPLETE, accepted by"
                         " t-s14/t-s20 in a journal re-hashed from genesis.")
        elif r["requirement"] == "NO_REGRESSION":
            r["note"] = ("The recorded run is %s; the independent run, when"
                         " present, is the commit's own tree extracted from"
                         " git." % (regression or {}).get("log"))
    return rows


# ------------------------------------------------------------------ main

def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--package", required=True)
    p.add_argument("--repo", required=True)
    p.add_argument("--work-dir", default=None,
                   help="scratch space for fault copies and test trees")
    p.add_argument("--matrix", action="store_true")
    p.add_argument("--run-tests", action="store_true")
    p.add_argument("--full-regression", action="store_true")
    p.add_argument("--tree-parent", default=None,
                   help="where extracted trees go (default: the"
                        " repository's parent folder)")
    p.add_argument("--keep-trees", action="store_true")
    p.add_argument("--write", action="store_true")
    args = p.parse_args(argv)
    pkg, repo = os.path.abspath(args.package), os.path.abspath(args.repo)
    src = read_json(os.path.join(pkg, "source_snapshot.json"))
    requirement = read_json(os.path.join(pkg, "requirement.json"))
    objective = read_json(os.path.join(pkg, "pilot4_objective.json"))
    probes = read_json(os.path.join(pkg, "revision_chain.json"))[
        "carry_probes"]
    work = os.path.abspath(args.work_dir or os.path.join(
        os.path.dirname(src["sources"]["autobot.db"]["snapshot_path"]),
        "verify-work"))
    os.makedirs(work, exist_ok=True)

    snaps = {}
    for name, s in src["sources"].items():
        if not os.path.isfile(s["snapshot_path"]):
            print("snapshot unavailable: %s" % s["snapshot_path"])
            return 2
        snaps[name] = Snapshot(s["snapshot_path"])
        snaps[name].file_hash = hash_path(s["snapshot_path"])
    store = Store(src["store"]["root"])
    # v2: a package from the v2 extractor carries B24 and B25.
    v2 = str(src.get("extractor") or "").endswith("/v2")
    truth = derive(repo, snaps, store,
                   objective["objective"]["objective_id"],
                   requirement["commit"], probes, v2=v2,
                   eras=src.get("eras") if v2 else None)
    req_commits = {r["id"]: (git_out(repo, "rev-parse", r["commit"]) or ""
                             ).strip() if r.get("commit")
                   else truth["git"]["commit"]
                   for r in requirement["requirements"]}

    runs = None
    if args.run_tests or args.full_regression:
        runs = run_tests(repo, pkg, requirement, truth,
                         os.path.abspath(args.tree_parent or
                                         os.path.dirname(repo)),
                         sys.executable, args.full_regression,
                         args.keep_trees, v2)

    fails = Failures()
    sections = {}
    check_package(pkg, truth, snaps, store, fails, sections, v2)
    runs = check_tests(pkg, repo, requirement, truth, fails)
    mech, frozen = mechanism(repo, requirement, truth)
    regression = None
    for r in requirement["requirements"]:
        if r["id"] == "NO_REGRESSION":
            regression = regression_check(pkg, repo, r["log"], r["baseline"])
            if runs and runs.get("full_regression"):
                runs["full_regression"].update(regression_check(
                    pkg, repo, runs["full_regression"]["log"],
                    r["baseline"]))
    if not args.write and os.path.isfile(os.path.join(pkg, "manifest.json")):
        check_manifest(pkg, fails)

    matrix = run_matrix(pkg, truth, snaps, store, work, v2) if args.matrix \
        else []
    if args.matrix:
        matrix.append(manifest_fault(pkg, work))
    boundary = src["freeze"]["boundary_utc"]
    rows = reconcile(truth, truth["claim_links"], mech, frozen, fails,
                     matrix, regression, runs, boundary,
                     src["freeze"]["driver_lease_held"],
                     {r["id"]: r.get("guard_tests", [])
                      for r in requirement["requirements"]},
                     v2=v2, eras=src.get("eras"), req_commits=req_commits)
    if v2:
        for era in ("B24", "B25"):
            e = (src.get("eras") or {}).get(era) or {}
            print("era %s from %s (%s)" % (era, e.get("boundary_utc"),
                                           e.get("boundary_basis")))

    print("integrity failures: %d %s" % (len(fails.items), fails.codes()))
    for f in fails.items[:25]:
        print("  %s %s %s" % (f["code"], f["where"], f["detail"][:160]))
    for l in truth["claim_links"]:
        bad = [k for k, v in l.items() if v is False]
        print("  links %s %s b%s: %s" % (l["claim_id"], l["unit"],
                                         l["binding_ordinal"],
                                         "all hold" if not bad else
                                         "BROKEN " + ", ".join(bad)))
    for m in mech:
        good = m["in_commit"] and ("test" in m or not m["in_parent"])
        if not good:
            print("  mechanism NOT SHOWN %s %s in_commit=%s in_parent=%s" % (
                m["requirement"], m.get("phrase") or m.get("test"),
                m["in_commit"], m["in_parent"]))
    if frozen:
        print("  frozen paths touched: %s" % frozen)
    if matrix:
        print("faults caught: %d of %d" % (sum(m["caught"] for m in matrix),
                                           len(matrix)))
        for m in matrix:
            if not m["caught"]:
                print("  MISSED %s: %s" % (m["fault"], m["codes"]))
    for r in rows:
        pe = r["production_evidence"]
        brief = {k: v for k, v in pe.items() if isinstance(v, str)} \
            if isinstance(pe, dict) else pe
        print("  %-20s mechanism %-14s production %s proof %s" % (
            r["requirement"], r["mechanism"], canon(brief),
            r["independent_proof"]))
        if r["requirement"] == "D-TF-70":
            for e in pe["revisions_after_b23"]:
                print("    revision b%s %s%s: selection as review_history"
                      " gives: %s; staged as accepted: %s" % (
                          e["binding_ordinal"], e["sequence_id"],
                          " (%s era)" % e["era"] if "era" in e else "",
                          e["selection_as_review_history_gives"],
                          e["staged_as_accepted"]))
                for f in e["files"] if isinstance(e["files"], list) else []:
                    print("      %-34s %4d of %4d lines seen (%d in its own"
                          " reads), %d reads%s, gate %s" % (
                              f["name"], f["lines_seen_in_any_output"],
                              f["lines_total"], f["lines_seen_in_its_reads"],
                              f["reads"], ", parts read %d of %d" % (
                                  f["parts_read"], f["parts"])
                              if "parts" in f else "",
                              ",".join(f["gate_verdicts"]) or "-"))
                if not isinstance(e["files"], list):
                    print("      %s" % e["files"])
            print("    instruction missing: %s" % canon(
                pe["fix_after_b23_instruction_missing"]))
        if r["requirement"] == "D-TF-71":
            for c in pe["claims_after_b24"]:
                print("    %s %s b%s: %s, exact path read %s, paths %s" % (
                    c["claim_id"], c["unit"], c["binding_ordinal"],
                    c["result"], c["exact_path_read"], c["paths_probed"]))
        if r["requirement"] == "D-TF-72":
            for u in pe["units_after_b24"]:
                for f in u["files"]:
                    if f["parts_by_rule"] or f["parts_recorded"]:
                        print("    %s b%s %-44s %6d bytes: %d parts by rule,"
                              " recorded %s, on disk %s, holds %s" % (
                                  u["unit"], u["binding_ordinal"],
                                  f["name"], f["byte_count"],
                                  f["parts_by_rule"], f["parts_recorded"],
                                  f["parts_on_disk"], f["holds"]))
        if r["requirement"] == "D-TF-73":
            for e in pe["revisions_after_b25"]:
                print("    revision b%s: rule stated %s; result lines naming"
                      " a review: %s" % (e["binding_ordinal"],
                                         e["rule_stated"], canon(
                                             e["result_lines_naming_a_review"
                                               ])))

    if args.write:
        stamp = {n: s["sha256"] for n, s in src["sources"].items()}

        def put(name, doc):
            with open(os.path.join(pkg, name), "w", encoding="utf-8",
                      newline="\n") as fh:
                json.dump(doc, fh, sort_keys=True, indent=1,
                          ensure_ascii=False)
                fh.write("\n")

        put("independent_validation.json", {
            "verifier": VERIFIER_ID, "snapshot": stamp,
            "verified_utc": utc_now(), "failures": fails.items,
            "sections": sections, "claim_links": truth["claim_links"],
            "mechanism": mech, "frozen_paths_touched": frozen,
            "regression": regression, "test_runs": runs,
            "authority": truth["authority"],
            "revision_links": {"regressions": truth["revision"][
                "regressions"]}})
        put("adversarial_matrix.json", {"verifier": VERIFIER_ID,
                                        "snapshot": stamp,
                                        "faults": matrix})
        put("claim_reconciliation.json", {
            "verifier": VERIFIER_ID, "snapshot": stamp,
            "commit": truth["git"]["commit"], "freeze_boundary": boundary,
            "columns": ["mechanism", "production_evidence",
                        "independent_proof"],
            "values": ["PASS", "FAIL", "OPEN", "NOT_APPLICABLE"],
            "rows": rows})
        tools = {}
        for rel in ("verification/b23_extract.py",
                    "verification/b23_verify.py"):
            tools[rel] = hash_path(os.path.join(repo, rel.replace(
                "/", os.sep)))
        digest_hex = write_manifest(pkg, tools, stamp)
        check = Failures()
        check_manifest(pkg, check)
        print("manifest %s, self-check %s" % (
            digest_hex, "clean" if not check.items else check.codes()))
    return 1 if fails.items or (matrix and not all(
        m["caught"] for m in matrix)) else 0


if __name__ == "__main__":
    sys.exit(main())
