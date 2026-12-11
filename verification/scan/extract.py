"""Verification scan: the extractor (scan design phase 1, 2026-11-29).

The operator's word: "Build phase 1" of the scan design
(E:/Users/dimas/verification-scan-design-2026-11-29.md). One scan covers the
whole ledger: every objective, every unit, every session Autobot launched
and every reasoning record. Nothing is named in code. The units, sessions,
reviews and revisions are read from the data, and each fix's row comes from
its requirement file in .verification/requirements.

1. Sources: a new copy of intelligence.db and autobot.db made with SQLite's
   online backup through read-only connections (refused while a driver
   holds its lease, unless --online), or the copies of an earlier capture
   (--from-snapshot). Every fact is read FROM THE COPIES, the content store,
   the worktrees still on disk, the gate's evidence folder and git; never
   from the live database files.
2. Facts: each exported row names its database, table and key and carries
   the hash of its canonical form; each store object is named by its
   address. A scan copies no object: the store is the truth.
3. Output: facts/*.json in the scan folder, for verification/scan/verify.py,
   which trusts none of this program's conclusions.

It imports nothing of Autobot and nothing of the verifier.

    python verification/scan/extract.py --repo C:/Users/dimas/swarm-coordinator
        --scan E:/Users/dimas/autobot-proof-snapshots/scans/<id>
        [--from-snapshot <folder holding intelligence.db and autobot.db>]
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

# v2 (B26): every scan is a generation (generation.json), and every fact
# document carries its generation's identity.
# v3 (B27): each session states the developer instructions its route staged
# and the developer messages its own transcript holds ("route_instructions").
# v4 (D-TF-80): launches.json; the generation names its data root, the
# newest launch's code and configuration, and the requirement set, which is
# read from the scan tools' own checkout.
# v5 (D-TF-81): environment.json (each env_mismatch halt from the
# authority's records, its recorded evidence and its diagnoses).
# v7 (work order 2026-12-02): realization.json (declared realizations,
# Coordinator inputs, design requests, unit assessments, finding owners,
# objective candidates and relations).
# v8 (work order 4, 2026-12-03): publication.json (D-TF-92: verified
# source-modifying units of orchestrated runs and the runtime's records of
# their waits at the publication boundary); environment.json carries the
# runtime's own diagnosis of each piece of evidence.
# v11 (work order 5): engineering.json states the objective's waits for
# authority (D-TF-98); sessions.json states the ids each session's gates used
# and the ids its refusals call used (D-TF-99).
# v12 (work order 5): changes.json (D-TF-100: the orchestrated runs' source
# changes with the reviews made of them; D-TF-101: the reviews that come
# before publication, and the scopes that state the rule).
# v13 (work order 5): publication.json states every publication begun and
# what became of it (D-TF-104); self_update.json states the paths each
# standing grant's commit changes, as Git has them, and the refusals
# (D-TF-102).
# v14 (work order 5): seats.json (D-TF-106: the Taskforce's seats, the
# decisions that gave them, and the demonstrations those rest on with the
# judgments stated on exactly their results).
# v15 (work order 5): reasoning.json states, per recorded Delegator answer,
# its decisions marked malformed and the results that refuse one (D-TF-109).
# v16 (work order 5): a review made before publication (D-TF-101) states the
# record it reviews, which its proposal names (its contract has no edge).
# v17 (work order 5): only a table that is not there reads as nothing; any
# other failed read (a column that is not there) stops the tool. The facts
# are the same.
# v20 (C47, 2026-12-10): each publication wait states the Taskforce's record
# that its target moved on past the candidate's base before its publication
# began (target_moved), with whether Git shows the observed commit
# descending from that base.
# v21 (C48, 2026-12-10): each publication wait states the operator's recorded
# refusal to publish its candidate (declined).
EXTRACTOR_ID = "scan-extractor/v21"
# C47: the Taskforce's record of a target that moved on before a verified
# candidate's publication began (outcomes.TARGET_MOVED_KEY), keyed by
# sequence and verified attempt.
TARGET_MOVED_KEY = "publication_target_moved:"
# C48: the operator's recorded refusal of a verified candidate (plan meta,
# outcomes.OPERATOR_DECLINED_KEY), keyed by sequence and verified attempt.
OPERATOR_DECLINED_KEY = "operator_declined:"
# D-TF-104: the effect a publication runs (git_executor.EFFECT_ID).
PUBLICATION_EFFECT = "eff-local-canonical-cas"
# D-TF-100: the path whose source changes it reads, and the work profiles
# that make a unit a source change (autobot.work_profile).
CHANGE_MODE = "ORCHESTRATOR_ELEVATED"
CHANGE_PROFILES = ("ENGINEERING", "GENERAL_OPERATION")
# D-TF-96, D-TF-97 (work order 5): the standing objective's records and the
# self-update events (problems.py, driver.py).
SU_STANDING_META = "standing_engineering_objective"
SU_SCOPE_META = "standing_engineering_scope"
SU_DEPLOYMENT_KINDS = ("self_update", "self_update_failed",
                       "self_update_blocked", "self_update_held",
                       "self_update_effective", "self_update_effect_error")
# D-TF-95 (work order 5, section 14): the admission's recurrence record.
RECURRENCE_COLUMNS = ("recurrence_id", "candidate_id", "dedup_key",
                      "prior_objective_id", "prior_completed_utc",
                      "finding_id", "finding_admitted_utc", "objective_id",
                      "created_utc")
# D-TF-92: the run modes whose end state keeps a publication wait, and the
# Delegator's unit decisions.
PUBLICATION_RUN_MODES = ("ORCHESTRATOR_ELEVATED", "DIRECT")
UNIT_DECISIONS = ("RETIRE_UNIT", "RETRY_UNIT", "REVISE_UNIT")
# D-TF-94 (work order 5): the engineering objectives' work and reviews.
ENGINEERING_MODE = "ENGINEER_ELEVATED"
ENGINEERING_CLASSES = ("CREATE_TASK", "INVESTIGATE", "REQUEST_REVIEW")
ENGINEERING_STATUSES = ("ADMITTED", "QUEUED_FOR_YOU", "REJECTED")
ENGINEERING_WAIT = "WAIT_FOR_AUTHORITY"
REPAIRS_SPENT_NOTE = "the objective's repairs budget is spent"


def stated_engineering_outcome(value):
    """What a run's recorded outcome states of D-TF-94: its fulfillment
    (and its own, apart from what it awaits), the completion policy it
    names, the work it names retired, rejected and unreviewed, and each
    design with the review that governs it, as stated; None when it is
    not a record."""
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


def stated_change_outcome(value):
    """What a run's recorded outcome states of D-TF-100: its fulfillment
    (and its own, apart from what it awaits), the completion policy it
    names, and each source change with the review that governs it, as
    stated; None when it is not a record."""
    if not isinstance(value, dict):
        return None
    basis = value.get("basis") if isinstance(value.get("basis"), dict) \
        else {}
    review = basis.get("change_review") \
        if isinstance(basis.get("change_review"), dict) else {}
    return {"fulfillment": value.get("fulfillment"),
            "own_fulfillment": basis.get("own_fulfillment"),
            "completion_policy": basis.get("completion_policy"),
            "changes": [[c.get("node_key"), c.get("sequence_id"),
                         c.get("state"), c.get("required"),
                         c.get("review_sequence_id"), c.get("judgment")]
                        for c in review.get("changes") or []
                        if isinstance(c, dict)]}


# A source-modifying result states its effect as one JSON object naming the
# ref and the value it proposes (C4-M1).
EFFECT_OBJECT = re.compile(r'\{[^{}]*"target_ref"[^{}]*"new_value"[^{}]*\}',
                           re.DOTALL)
DATABASES = ("intelligence.db", "autobot.db")
ACCEPTANCE_RULES = ("t-s14", "t-s20")
CONTRACT_CLASSES = ("CREATE_TASK", "INVESTIGATE", "REQUEST_REVIEW")
# The session tools that are governed commands (problems.py names the same).
GOVERNED_TOOLS = ("Bash", "PowerShell", "shell", "exec_command",
                  "shell_command", "local_shell")
REFUSAL_MARKS = ("GATE REQUIRED", "GATE REJECTED")
JUDGMENT_MARK = "AUTOBOT_REVIEW_JUDGMENT"
EXAMINED_MARK = "AUTOBOT_REVIEW"
TERMINAL_MARK = "AUTOBOT_TERMINAL"
JUDGMENTS = ("ACCEPT", "ACCEPT_WITH_NOTES", "REJECT")
EXAMINED_WORDS = ("EXAMINED", "NOT_EXAMINED")
TERMINAL_ID = re.compile(r"^t[0-9a-z]{4,32}$")
TERMINAL_TOKEN = re.compile(r"[^\s'\"`(){}\[\],;|<>]*TERMINAL\.md",
                            re.IGNORECASE)
CREATED_RESPONSE = (
    re.compile(r"(?m)^\s*id\s*:\s*(t[0-9a-z]{4,32})\s*\r?\n\s*shell\s*:"),
    re.compile(r'"id"\s*:\s*"(t[0-9a-z]{4,32})"\s*,\s*"shell"\s*:'))
ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"
PART_BYTES = 16000
# A review of the unit named in a line: "Review 4", "reviews 4 and 5",
# "review_command_synthesis.5.md", "the fourth review".
REVIEW_MENTION = re.compile(
    r"(?i)\breviews?(?:_command_synthesis)?[ ._#-]*\d{1,2}(?!\d)|"
    r"\b(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|"
    r"tenth)\s+review\b")
# A finding's identifying tokens: claim ids, six-digit record numbers,
# file:line references.
TOKEN_RES = (re.compile(r"\bC\d{1,3}\b"),
             re.compile(r"(?<![\w.])\d{6}(?!\w)"),
             re.compile(r"[\w./\\-]+\.(?:md|py|json|txt|log)[:#]\d+"))
# Continuity (OPEN-6, read from the code: no UPDATE, DELETE or REPLACE in
# src/ touches these tables) and the columns code sets once, NULL to a value.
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
    # Work order 2026-12-02: a unit's proposal is set once. (A candidate's
    # status moves from PROPOSED to its decision, so its row is not held
    # to set-once.)
    ("intelligence.db", "engineering_unit_assessments"): (
        "proposal_id", "proposal_status"),
}
# The keys a frozen contract (and each of its roles) never carries: who
# executes it and on what (proposals.ROUTING_FIELDS, SPECIALIST_FIELDS).
EXECUTION_IDENTITY_KEYS = ("provider", "model", "specialist",
                           "specialist_id", "specialist_handle", "handle",
                           "seat_id", "staffing")
DEFAULT_GATE_ROOT = r"C:\Users\dimas\Desktop\MythosJustAFable\.command-gate"


# ------------------------------------------------------------------ basics

def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False)


def address_of(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def row_sha256(row):
    return address_of(canonical(row).encode("utf-8"))


def file_sha256(path):
    """A file's bytes as a sha256 address, read in pieces (work order 7: a
    research snapshot's copy, as it is on disk now)."""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return "sha256:" + h.hexdigest()


def now_utc():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def file_address(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return "sha256:" + h.hexdigest()


def loads(text, default=None):
    if not text:
        return default
    try:
        value = json.loads(text)
    except (TypeError, ValueError):
        return default
    return default if value is None else value


def norm(value):
    if isinstance(value, (bytes, bytearray, memoryview)):
        return {"$bytes_hex": bytes(value).hex()}
    return value


def normal_address(address):
    address = str(address or "")
    return address if address.startswith("sha256:") else "sha256:" + address


def uri(path, *flags):
    return "file:" + pathname2url(os.path.abspath(path)) + (
        "?" + "&".join(flags) if flags else "")


# ------------------------------------------------------------- generations
#
# A scan observes one GENERATION: a pair of copies of both databases taken
# so that neither moved while the pair was produced. Its bounds, per
# database, are the authority journal head, MAX(rowid) and COUNT(*) of the
# tables below, and the reading connection's data_version, read before the
# first copy and after the second on the same connections. The generation's
# identity is the address of its record.

GENERATION_SCHEMA = "scan-generation/v2"
BOUND_TABLES = {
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


def bounds_of(conn, name, data_version=True):
    """One database's bounds through ``conn``."""
    out = {}
    for table in BOUND_TABLES[name]:
        try:
            row = conn.execute("SELECT MAX(rowid), COUNT(*) FROM %s"
                               % table).fetchone()
            out[table] = [row[0], row[1]]
        except sqlite3.Error:
            out[table] = None
    if name == "autobot.db":
        try:
            row = conn.execute("SELECT seq, entry_hash FROM transition_journal"
                               " ORDER BY seq DESC LIMIT 1").fetchone()
            out["journal_head"] = [row[0], row[1]] if row else None
        except sqlite3.Error:
            out["journal_head"] = None
    if data_version:
        out["data_version"] = conn.execute(
            "PRAGMA data_version").fetchone()[0]
    return out


def snapshot_pair(repo, snapdir):
    """Both databases copied through read-only connections, bounded before
    the first copy and after the second on the same connections. STABLE
    when no bound moved: neither database changed while the pair was
    produced."""
    srcs = {n: sqlite3.connect(uri(os.path.join(repo, n), "mode=ro"),
                               uri=True) for n in DATABASES}
    try:
        pre = {n: bounds_of(c, n) for n, c in srcs.items()}
        started = now_utc()
        for n, c in srcs.items():
            dst = sqlite3.connect(os.path.join(snapdir, n))
            try:
                c.backup(dst)
                dst.execute("PRAGMA journal_mode=DELETE")
                dst.commit()
            finally:
                dst.close()
        ended = now_utc()
        post = {n: bounds_of(c, n) for n, c in srcs.items()}
    finally:
        for c in srcs.values():
            c.close()
    moved = sorted(n for n in DATABASES if pre[n] != post[n])
    return ({n: os.path.join(snapdir, n) for n in DATABASES},
            {"result": "MOVED" if moved else "STABLE", "moved": moved,
             "by": "the extractor", "pre": pre, "post": post,
             "copied_utc": [started, ended]})


def source_identity(root):
    """A checkout's Git identity: HEAD, its tree, the branch, and the
    tracked files changed against HEAD with a hash of that diff."""
    head = (git(root, "rev-parse", "HEAD") or "").strip() or None
    status = git(root, "status", "--porcelain", "--untracked-files=no") or ""
    diff = git(root, "diff", "HEAD") or ""
    dirty = sorted(line for line in status.splitlines() if line)
    return {"root": root, "commit": head,
            "tree": (git(root, "rev-parse", "HEAD^{tree}") or "").strip()
            or None,
            "branch": (git(root, "rev-parse", "--abbrev-ref", "HEAD")
                       or "").strip() or None,
            "working_tree": {"clean": not dirty, "dirty": dirty,
                             "diff_sha256": address_of(
                                 diff.encode("utf-8")) if dirty else None}}


def index_entries(path):
    """The scans index's entries. A line that is no JSON object (a blank
    one, or one a verifier stopped writing) is passed over."""
    out = []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if isinstance(entry, dict):
                out.append(entry)
    return out


def previous_generation(scans_root, scan_id):
    """The newest earlier scan of the index, with its generation id when
    it has one."""
    index = os.path.join(scans_root, "index.jsonl")
    if not os.path.isfile(index):
        return None, None
    entries = index_entries(index)
    for entry in reversed(entries):
        if entry.get("scan_id") and entry["scan_id"] != scan_id:
            return entry["scan_id"], entry.get("generation_id")
    return None, None


def generation_id(record):
    """The generation's identity: the address of its record without the
    identity itself."""
    body = {k: v for k, v in record.items() if k != "generation_id"}
    return "gen:" + address_of(canonical(body).encode("utf-8"))


# ------------------------------------------ launch identity (D-TF-80)

def requirement_set(folder):
    """D-TF-80: the requirement files in ``folder``, each by its hash, and
    the digest of the set, as a launch identity records them."""
    entries = []
    if os.path.isdir(folder):
        for name in sorted(os.listdir(folder)):
            if name.endswith(".json"):
                entries.append([name, file_address(os.path.join(folder,
                                                                name))])
    return {"folder": folder, "files": entries,
            "set_sha256": address_of(canonical(entries).encode("utf-8"))}


def requirement_root(folder):
    """The checkout a requirement folder belongs to (its paths and its
    commits are read there): two levels up from ``.verification/
    requirements``, else the folder itself."""
    parent, last = os.path.split(os.path.normpath(folder))
    grand, middle = os.path.split(parent)
    if last == "requirements" and middle == ".verification":
        return grand
    return os.path.normpath(folder)


def interpreter_constraints(record):
    """D-TF-81: each interpreter constraint a frozen record's assertions
    declare: [{assertion, implementations, versions}]."""
    out = []
    for a in ((record or {}).get("acceptance_assertions") or {}).get(
            "ids_and_environment_constraints") or []:
        c = ((a or {}).get("environment_constraint") or {}).get(
            "interpreter")
        if isinstance(c, dict):
            out.append({"assertion": a.get("assertion_id") or a.get("id"),
                        "implementations": sorted(
                            c.get("implementations") or []),
                        "versions": sorted(c.get("versions") or [])})
    return out


def interpreter_admitted(constraints, implementation, version):
    """Whether an interpreter satisfies every constraint."""
    return all((not c["implementations"]
                or implementation in c["implementations"])
               and (not c["versions"] or version in c["versions"])
               for c in constraints)


def names_interpreter(text, required, captured):
    """D-TF-81: whether a diagnosis names the interpreter: the word, or a
    version the contract requires or the capture holds."""
    words = (text or "").lower()
    versions = [captured.get("version")] + [
        v for c in required for v in c["versions"]]
    return "interpreter" in words or any(
        v and v.lower() in words for v in versions)


EXTRA_INSTRUCTIONS = "developer_instructions_extra"


def _route_as_read(spec, routes):
    """Work order 7: a route that ``extends`` another, as the routing policy
    reads it: the base route's settings and instructions, the route's own
    settings over them, and its developer_instructions_extra appended after
    one blank line. A route the policy would refuse (an undeclared base, or
    a base that extends another) is None."""
    if not isinstance(spec, dict) or "extends" not in spec:
        return spec
    base_name = spec.get("extends")
    base = routes.get(base_name) if isinstance(base_name, str) else None
    if not isinstance(base, dict) or "extends" in base:
        return None
    merged = dict(base)
    for key, value in spec.items():
        if key not in ("extends", EXTRA_INSTRUCTIONS):
            merged[key] = value
    extra = spec.get(EXTRA_INSTRUCTIONS)
    if isinstance(extra, str) and extra.strip():
        merged["developer_instructions"] = (
            (merged.get("developer_instructions") or "").rstrip("\n")
            + "\n\n" + extra.strip("\n") + "\n")
    return merged


def route_instructions_of(config):
    """D-TF-77: each route's developer instructions as the routing policy
    reads them from a configuration (line ends made LF, the text stripped):
    {route: {provider, sha256, characters}}. A route that extends another
    carries the composed text (work order 7)."""
    out = {}
    routing = config.get("routing") if isinstance(config, dict) else None
    routes = routing.get("routes") if isinstance(routing, dict) else None
    if not isinstance(routes, dict):
        return out
    for name, spec in sorted(routes.items()):
        spec = _route_as_read(spec, routes)
        if not isinstance(spec, dict):
            continue
        value = spec.get("developer_instructions")
        if not (isinstance(value, str) and value.strip()):
            continue
        text = value.replace("\r\n", "\n").replace("\r", "\n").strip()
        provider = spec.get("agent") or spec.get("provider")
        out[name] = {"provider": provider.strip()
                     if isinstance(provider, str) else provider,
                     "sha256": address_of(text.encode("utf-8")),
                     "characters": len(text)}
    return out


def snapshot(live_path, dest):
    """A consistent copy of a live database through a read-only
    connection, made a standalone file (journal_mode=DELETE)."""
    src = sqlite3.connect(uri(live_path, "mode=ro"), uri=True)
    try:
        dst = sqlite3.connect(dest)
        try:
            src.backup(dst)
            dst.execute("PRAGMA journal_mode=DELETE")
            dst.commit()
        finally:
            dst.close()
    finally:
        src.close()
    return dest


REQUEST = "request.json"


def read_request(scan):
    """The driver's scan request (phase 2) and its file hash, or (None,
    None) for a manual scan."""
    path = os.path.join(scan, REQUEST)
    if not os.path.isfile(path):
        return None, None
    with open(path, "rb") as fh:
        raw = fh.read()
    return json.loads(raw.decode("utf-8")), address_of(raw)


def freeze_of(lease, request, head):
    """The copy's freeze class (design §3.7). lease-absent: no driver
    lease row in the copy. holder-boundary: the lease holder's own copy
    between its steps, shown by its request: the holder is the copy's
    lease holder, the journal head it read is the copy's, and neither
    database changed during its copy. online: anything else."""
    if lease is None:
        return "lease-absent", "no driver lease row in the copy"
    if request is None:
        return "online", "a driver held the lease when the copy was made"
    guard = request.get("guard") or {}
    if guard.get("holder") is None or guard.get("holder") != lease["holder"]:
        return "online", "the request's holder %r is not the copy's lease" \
            " holder %r" % (guard.get("holder"), lease["holder"])
    seen = guard.get("journal_head_seen")
    if not head or seen != [head[0], head[1]]:
        return "online", "the journal head the driver read is not the copy's"
    versions = guard.get("data_version") or {}
    for name in DATABASES:
        pair = versions.get(name)
        if not (isinstance(pair, list) and len(pair) == 2
                and pair[0] == pair[1]):
            return "online", "%s's data_version moved during its copy" % name
    return "holder-boundary", ("the lease holder's copy between its steps:"
                               " holder, journal head and data_version hold")


def open_snapshot(path):
    conn = sqlite3.connect(uri(path, "mode=ro", "immutable=1"), uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def absent(exc):
    """Whether a read failed only because the database has no such table (an
    older schema). Any other error is this tool's own mistake."""
    return str(exc).startswith("no such table")


def fetch(conn, sql, args=()):
    try:
        found = conn.execute(sql, args).fetchall()
    except sqlite3.OperationalError as exc:
        if not absent(exc):
            raise
        return []
    return [{k: norm(r[k]) for k in r.keys()} for r in found]


def first(conn, sql, args=()):
    found = fetch(conn, sql, args)
    return found[0] if found else None


def stated_effect(text):
    """D-TF-92: the effect a source-modifying result states (its target
    ref, expected old value and new value): the result when it is one JSON
    object, else the first object in it that names a target ref and a new
    value; each None when it states none."""
    effect = None
    try:
        effect = json.loads(text) if text else None
    except ValueError:
        effect = None
    if not isinstance(effect, dict):
        found = EFFECT_OBJECT.search(text or "")
        try:
            effect = json.loads(found.group()) if found else None
        except ValueError:
            effect = None
    effect = effect if isinstance(effect, dict) else {}
    return {k: effect.get(k) if isinstance(effect.get(k), str) else None
            for k in ("target_ref", "expected_old", "new_value")}


def stated_wait_unit(u):
    """One unit of a runtime authority-wait record, as the facts state it:
    the outcome, the unit, its sequence and attempt, the candidate, the
    target, the verification identity, the authority it needs and what it
    permits."""
    u = u if isinstance(u, dict) else {}
    cand = u.get("candidate") if isinstance(u.get("candidate"), dict) else {}
    target = u.get("target") if isinstance(u.get("target"), dict) else {}
    verif = u.get("verification") \
        if isinstance(u.get("verification"), dict) else {}
    return {"outcome": u.get("outcome"), "node_id": u.get("node_id"),
            "sequence_id": u.get("sequence_id"),
            "attempt_id": u.get("attempt_id"),
            "candidate_tree": cand.get("tree"),
            "candidate_commit": cand.get("commit"),
            "target_ref": target.get("target_ref"),
            "expected_old": target.get("expected_old"),
            "verification_sha256": verif.get("sha256"),
            "authority_requirement": u.get("authority_requirement"),
            "resolution_class": u.get("resolution_class"),
            "permits": u.get("permits")}


def git(repo, *args):
    done = subprocess.run(
        ["git", "-c", "safe.directory=" + repo.replace("\\", "/"), "-C",
         repo] + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if done.returncode != 0:
        return None
    return done.stdout.decode("utf-8", "replace")


def descends(repositories, base, commit):
    """C47: whether ``commit`` descends from ``base`` (and is not it), read
    from the first of ``repositories`` that holds both commits; None when
    none does."""
    if not (base and commit):
        return None
    for repo in repositories:
        if not repo or git(repo, "cat-file", "-e", base + "^{commit}") \
                is None or git(repo, "cat-file", "-e",
                               commit + "^{commit}") is None:
            continue
        return base != commit and git(repo, "merge-base", "--is-ancestor",
                                      base, commit) is not None
    return None


def paths_changed(repositories, old, new):
    """The paths one commit changes against another, read from the first of
    ``repositories`` that holds both, a renamed file by both its paths; None
    when none does (D-TF-102)."""
    if not (old and new):
        return None
    for repo in repositories:
        out = git(repo, "diff", "--name-only", "--no-renames", old,
                  new) if repo else None
        if out is not None:
            return sorted(p.strip() for p in out.splitlines() if p.strip())
    return None


def utc_of(stamp):
    return datetime.fromisoformat(stamp.strip()).astimezone(
        timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------- rows and objects

class Rows:
    """The identity a row is re-read by: its database, table, primary key
    (from the snapshot's own schema; rowid when it has none) and hash."""

    def __init__(self, conns):
        self.conns = conns
        self.keys = {}

    def key_columns(self, database, table):
        if (database, table) not in self.keys:
            info = self.conns[database].execute(
                "PRAGMA table_info(%s)" % table).fetchall()
            pk = sorted((r["pk"], r["name"]) for r in info if r["pk"])
            self.keys[(database, table)] = [n for _, n in pk]
        return self.keys[(database, table)]

    def ref(self, database, table, row, rowid=None):
        cols = self.key_columns(database, table)
        key = {c: row.get(c) for c in cols} if cols else {"rowid": rowid}
        return {"database": database, "table": table, "primary_key": key,
                "row_sha256": row_sha256(row)}


class Store:
    """The content store, read by address and re-hashed; the index lists
    every object a fact names."""

    def __init__(self, root):
        self.root = root
        self.index = {}

    def read(self, address, role):
        if not address:
            return None
        address = normal_address(address)
        entry = self.index.setdefault(address, {"address": address,
                                                "roles": [],
                                                "present": False})
        if role not in entry["roles"]:
            entry["roles"].append(role)
        hexpart = address.split(":", 1)[1]
        path = os.path.join(self.root, "objects", hexpart[:2], hexpart)
        if not os.path.isfile(path):
            return None
        with open(path, "rb") as fh:
            data = fh.read()
        if address_of(data) != address:
            entry["corrupt"] = True
            return None
        entry["present"] = True
        entry["byte_count"] = len(data)
        return data

    def export(self):
        listed = sorted(self.index.values(), key=lambda e: e["address"])
        for entry in listed:
            entry["roles"].sort()
        return {"object_set_digest": address_of("\n".join(
            e["address"] for e in listed).encode("ascii")), "objects": listed}


# ------------------------------------------------------------- mail (D-TF-82)

def mail_message_id(row):
    """A message's id as the router mints it: the sha256 of its mailbox,
    ordinal, sender, kind, what it replies to and its body's sha256."""
    return "mm_" + hashlib.sha256(canonical(
        [row["mailbox"], row["ordinal"], row["sender"], row["kind"],
         row["in_reply_to"], row["body_sha256"]]).encode(
            "utf-8")).hexdigest()[:32]


def _strings(value, out):
    if isinstance(value, str):
        out.append(value)
    elif isinstance(value, dict):
        for v in value.values():
            _strings(v, out)
    elif isinstance(value, list):
        for v in value:
            _strings(v, out)


def mail_corpus(data):
    """Every string a transcript holds, whitespace folded, one per line;
    None for none or a compressed one."""
    if not data or data[:4] == b"\x28\xb5\x2f\xfd":
        return None
    text = data.decode("utf-8", "replace")
    strings = []
    try:
        _strings(json.loads(text), strings)
    except ValueError:
        for line in text.splitlines():
            if not line.strip():
                continue
            try:
                _strings(json.loads(line), strings)
            except ValueError:
                strings.append(line)
    return "\n".join(" ".join(s.split()) for s in strings)


def mail_lines_seen(body, corpus):
    """(seen, total): the body's non-empty lines, folded, that the corpus
    holds as written or JSON-escaped."""
    lines = [" ".join(line.split()) for line in str(body).splitlines()]
    lines = [line for line in lines if line]
    if corpus is None:
        return 0, len(lines)
    return sum(1 for line in lines if line in corpus or json.dumps(
        line, ensure_ascii=False)[1:-1] in corpus), len(lines)


def mail_until(data, cut):
    """D-TF-83: the bytes of a JSON-lines transcript before its first line
    stamped (its "timestamp") after ``cut``, which is what the provider had
    written by then; all of it when no line is stamped after."""
    if data is None or not cut:
        return data
    key, offset = instant_key(cut), 0
    for line in data.splitlines(True):
        try:
            stamp = json.loads(line.decode("utf-8", "replace")).get(
                "timestamp")
        except (ValueError, AttributeError):
            stamp = None
        if isinstance(stamp, str) and instant_key(stamp) > key:
            return data[:offset]
        offset += len(line)
    return data


# ------------------------------------------------------------ line reading

def lines_of(data):
    """(byte offset, line bytes) of each LF-separated line."""
    out, at = [], 0
    for raw in data.split(b"\n"):
        out.append((at, raw))
        at += len(raw) + 1
    return out


def cite(offset, raw, number=None):
    out = {"byte_offset": offset, "line_sha256": address_of(raw)}
    if number is not None:
        out["line"] = number
    return out


def _marked(data, mark):
    found = []
    for offset, raw in lines_of(data):
        line = raw.decode("utf-8", "replace").strip().strip("*`>").strip()
        if line.startswith(mark):
            rest = line[len(mark):].lstrip()
            if rest.startswith(":"):
                found.append(rest[1:])
    return found


PART_MARK_LINE = re.compile(
    r"^[ \t>*`-]*AUTOBOT_PART[ \t]+(pt_[0-9a-f]{32})[ \t]+(NOT_DONE|DONE)"
    r"(?:[ \t]*:[ \t]*(.*?))?[ \t`*]*$", re.MULTILINE)


def part_mark(data, part_id):
    """PROP-36: the mark a result gives one declared part (its last
    AUTOBOT_PART line for it): DONE, NOT_DONE, or None."""
    if not data:
        return None
    mark = None
    for m in PART_MARK_LINE.finditer(data.decode("utf-8", "replace")):
        if m.group(1) == part_id:
            mark = m.group(2)
    return mark


def single_word(values, words):
    found = {v.strip().strip("*`.").strip().upper() for v in values}
    if len(found) != 1:
        return None
    value = found.pop()
    return value if value in words else None


def first_line_judgment(data):
    """DEC-25's rule for a review collected before the judgment line: its
    first non-empty line, when that line is one judgment word, alone or
    after a heading's label."""
    for raw in data.decode("utf-8", "replace").splitlines():
        line = raw.strip().lstrip("#").strip().strip("*`>_").strip()
        if not line:
            continue
        value = line.rsplit(":", 1)[-1].strip().strip("*`._").strip().upper()
        return value if value in JUDGMENTS else None
    return None


def terminal_stated(data):
    values = set()
    for value in _marked(data, TERMINAL_MARK):
        parts = [p.strip("`*.,") for p in value.split()]
        good = len(parts) == 2 and parts[0].isdigit() and \
            0 < int(parts[0]) < 65536 and TERMINAL_ID.match(parts[1])
        values.add((int(parts[0]), parts[1]) if good else None)
    if len(values) != 1:
        return None
    value = values.pop()
    return [value[0], value[1]] if value else None


def review_mentions(data):
    out = []
    for number, (offset, raw) in enumerate(lines_of(data), 1):
        if REVIEW_MENTION.search(raw.decode("utf-8", "replace")):
            out.append([number, address_of(raw)])
    return out


def tokens_in(text):
    return sorted({m for r in TOKEN_RES for m in r.findall(text or "")})


def fold(text):
    return re.sub(r"\s+", " ", re.sub(r"[^\x00-\x7f]", "", text)).strip()


def distinct_lines(data):
    return sorted({fold(line) for line in data.decode(
        "utf-8", "replace").splitlines() if len(fold(line)) >= 12})


def _collapse(text):
    return re.sub(r"\\{2,}", r"\\", text)


def _within(path, cwd):
    path = path.replace("/", "\\")
    if "\\" not in path:
        return False
    if not re.match(r"^[A-Za-z]:\\", path):
        return True
    root = cwd.replace("/", "\\").rstrip("\\").lower() + "\\"
    return bool(cwd) and path.lower().startswith(root)


# -------------------------------------------------------------- transcripts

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
    """A Codex rollout's or a Claude Code session file's metadata, tool
    calls (with their tool names), outputs and command runs, in order."""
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
        where = {"line": number, "line_sha256": address_of(raw)}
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
        if kind in ("custom_tool_call", "function_call", "local_shell_call"):
            calls.append(dict(where, call_id=payload.get("call_id"),
                              name=payload.get("name") or
                              ("local_shell" if kind == "local_shell_call"
                               else None),
                              text=_flatten(payload.get("input")
                                            if "input" in payload
                                            else payload.get("arguments")
                                            if "arguments" in payload
                                            else payload.get("action"))))
            order.append(("call", calls[-1]))
        elif kind in ("custom_tool_call_output", "function_call_output",
                      "local_shell_call_output"):
            outputs[payload.get("call_id")] = dict(
                where, text=_flatten(payload.get("output")))
            order.append(("output", outputs[payload.get("call_id")]))
        elif kind == "exec_command_end" or (
                kind == "item_completed" and isinstance(
                    payload.get("item"), dict) and
                payload["item"].get("type") == "CommandExecution"):
            # A command the harness ran: Codex names it by the item's id
            # (exec-<uuid>), the id the gate's decision names.
            run = payload if kind == "exec_command_end" else payload["item"]
            order.append(("exec", dict(
                where, id=run.get("id") or run.get("call_id"),
                status=run.get("status"),
                command=" ".join(str(c) for c in run["command"])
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
                                      name=part.get("name"),
                                      text=json.dumps(part.get("input"),
                                                      ensure_ascii=False)))
                    order.append(("call", calls[-1]))
                elif part.get("type") == "tool_result":
                    outputs[part.get("tool_use_id")] = dict(
                        where, text=_flatten(part.get("content")))
                    order.append(("output", outputs[part.get("tool_use_id")]))
    return meta, calls, outputs, order


def created_terminals(order):
    """Each terminal the session created, once, in transcript order."""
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
            found.append([ids[0], event["line"], event["line_sha256"]])
    return found


# ------------------------------------------------- the route's instructions
#
# A Codex route may carry developer instructions (config.toml,
# [routing.routes.<name>] developer_instructions). They are staged with the
# route's native arguments, so the route recorded with an assignment holds
# them as `-c developer_instructions="<text>"`, its placeholders unfilled; the
# transport fills the placeholders for the session's own directories and
# hands the text to Codex as a configuration layer. What Codex was given it
# writes at the top of its own rollout, as a developer message. Delivery is
# those two agreeing: a developer message that is the staged text, filled.

INSTRUCTIONS_SETTING = "developer_instructions"
PLACEHOLDER = re.compile(r"\{[A-Za-z0-9_\-]+\}")


def developer_messages(data):
    """Each developer message a Codex rollout holds, in order: its line,
    that line's hash and the text of each of its content parts. Codex
    writes its developer setup as one message of several parts (the
    configured instructions, its skills, its permissions, its collaboration
    mode); the route's instructions are one part of it, whole."""
    found = []
    for number, (_offset, raw) in enumerate(lines_of(data), 1):
        if not raw.strip():
            continue
        try:
            item = json.loads(raw.decode("utf-8"))
        except ValueError:
            continue
        if not isinstance(item, dict) or item.get("type") != "response_item":
            continue
        payload = item.get("payload")
        if isinstance(payload, dict) and payload.get("type") == "message" \
                and payload.get("role") == "developer":
            content = payload.get("content")
            found.append({"line": number, "line_sha256": address_of(raw),
                          "parts": [_flatten(part) for part in (
                              content if isinstance(content, list)
                              else [content])]})
    return found


def staged_instructions(execution):
    """The developer instructions of the route recorded with an assignment:
    the route's name, the argument as recorded (None when the route stages
    none) and its text (None when the argument is no string this program
    reads)."""
    route = execution.get("route")
    route = route if isinstance(route, dict) else {}
    args = route.get("provider_args")
    args = args if isinstance(args, list) else []
    recorded = None
    for flag, setting in zip(args, args[1:]):
        if flag in ("-c", "--config") and isinstance(setting, str) and \
                setting.partition("=")[0].strip() == INSTRUCTIONS_SETTING:
            recorded = setting.partition("=")[2].strip()
    text = None
    if recorded:
        try:
            value = json.loads(recorded)
        except ValueError:
            value = None
        text = value if isinstance(value, str) else None
    return route.get("name"), recorded, text


def filled_from(template, text):
    """What each placeholder of ``template`` stands for in ``text``, when
    ``text`` is that template filled in: one line of text per placeholder,
    the same wherever the placeholder stands. None when it is not; a
    placeholder left standing is no filling."""
    pattern, groups, at = [], {}, 0
    for found in PLACEHOLDER.finditer(template):
        pattern.append(re.escape(template[at:found.start()]))
        token = found.group(0)
        if token in groups:
            pattern.append("(?P=%s)" % groups[token])
        else:
            groups[token] = "p%d" % len(groups)
            pattern.append("(?P<%s>[^\\r\\n]+?)" % groups[token])
        at = found.end()
    pattern.append(re.escape(template[at:]))
    match = re.match("(?:%s)\\Z" % "".join(pattern), text)
    if match is None:
        return None
    fills = {token: match.group(name) for token, name in groups.items()}
    if any(PLACEHOLDER.fullmatch(value) for value in fills.values()):
        return None
    return fills


def _same_folder(one, other):
    def fold_path(path):
        return path.replace("/", "\\").rstrip("\\").lower()
    return fold_path(one) == fold_path(other)


def instruction_facts(execution, transcript, cwd):
    """What the route staged for one session and what the session's own
    transcript says it was given. ``transcript`` is the readable bytes, or
    None."""
    name, recorded, text = staged_instructions(execution)
    messages = developer_messages(transcript) if transcript else []
    facts = {"route": name, "staged": None, "placeholders": [],
             "developer_messages": len(messages), "delivered": [],
             "fills": None}
    if recorded is None:
        facts["result"] = "NOT_STAGED"
        return facts
    if text is None:
        facts["result"] = "UNPARSED"
        return facts
    facts["staged"] = [address_of(text.encode("utf-8", "replace")), len(text)]
    facts["placeholders"] = sorted(set(PLACEHOLDER.findall(text)))
    if transcript is None:
        facts["result"] = "UNREADABLE"
        return facts
    for message in messages:
        for index, said in enumerate(message["parts"]):
            # A part is read as the route reads its own text: one line-end
            # convention, the ends trimmed.
            fills = filled_from(text, said.replace("\r\n", "\n").replace(
                "\r", "\n").strip())
            if fills is None:
                continue
            facts["delivered"].append([
                message["line"], message["line_sha256"], index,
                address_of(said.encode("utf-8", "replace")), len(said)])
            if facts["fills"] is None:
                facts["fills"] = fills
    if not facts["delivered"]:
        facts["result"] = "MISSING"
    elif cwd and "{workspace}" in facts["fills"] and not _same_folder(
            facts["fills"]["{workspace}"], cwd):
        facts["result"] = "MISFILLED"
    else:
        facts["result"] = "DELIVERED"
    return facts


def readable(data):
    """The transcript bytes when this program can read them, else why not."""
    if data is None:
        return None, "not in the store"
    if data[:4] == ZSTD_MAGIC:
        return None, "zstd-compressed: no standard-library reader"
    return data, None


# ------------------------------------------------------------- the gate

# A refusal of an id the gate has evidence for (D-TF-99). The reason holds
# the gate's message and, in the HELIOS/1 form, its JSON, where the quotes are
# escaped.
REUSED_ID = re.compile(r"correlation_id already used: (?:'|\\u0027)"
                       r"([A-Za-z0-9._\-]+)(?:'|\\u0027)")


def gate_admitted(store, auth, rows, attempt_id):
    """The obj-12 decisions authority admitted, by tool_use_id; and the
    correlation ids they state: those of the allowed commands, and those
    the gate refused as already used."""
    out, used, reused = [], set(), set()
    for w in fetch(auth, "SELECT * FROM attempt_witnesses WHERE attempt_id"
                         " = ? AND witness_kind = 'obj-12' ORDER BY"
                         " admitted_utc, admission_id", (attempt_id,)):
        data = store.read(w["content_sha256"], "gate decision")
        decision = loads(data.decode("utf-8-sig", "replace"), {}) \
            if data else {}
        out.append([decision.get("tool_use_id"), decision.get("verdict"),
                    w["content_sha256"]])
        if decision.get("verdict") == "ALLOW" and \
                decision.get("correlation_id"):
            used.add(decision["correlation_id"])
        reused.update(REUSED_ID.findall(decision.get("reason") or ""))
    return out, {"admitted": sorted(used), "reused": sorted(reused)}


def now_exact():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def instant_key(text):
    """A UTC instant as text that orders: its seconds, then its fraction
    padded to nine digits (the gate writes seven, Python six, some none)."""
    base, _, fraction = (text or "").strip().rstrip("Z").partition(".")
    return "%s.%s" % (base, (fraction + "0" * 9)[:9])


def gate_folder(gate_root, session_id, as_of=None):
    """The decision files the gate wrote for a session, or None when the
    gate holds no folder for it. The folder is read live, not from a copy:
    a session still running writes to it between the extractor's reading
    and the verifier's (the B26 production run: 14 of its first 23 scans
    carried FACT_MISMATCH from one running session's folder). ``as_of`` is
    the scan's instant for such sources (scan.json
    ``file_sources_as_of``): a decision the gate stamped after it belongs
    to a later scan, so both tools pass over it and state the same
    folder."""
    if not session_id or not gate_root:
        return None
    folder = os.path.join(gate_root, "evidence", "integrity", "sessions",
                          session_id, "commands")
    if not os.path.isdir(folder):
        return None
    out = []
    for name in sorted(os.listdir(folder)):
        if not name.endswith(".decision.json"):
            continue
        with open(os.path.join(folder, name), "rb") as fh:
            raw = fh.read()
        decision = loads(raw.decode("utf-8-sig", "replace"), {})
        stamped = decision.get("timestamp_utc")
        if as_of and stamped and instant_key(stamped) > instant_key(as_of):
            continue
        out.append([decision.get("tool_use_id"), decision.get("verdict"),
                    address_of(raw)])
    return out


# ------------------------------------------------------------ staging

def rule_parts(name, data, limit=PART_BYTES):
    """D-TF-72's rule: a file over ``limit`` bytes is also staged in parts
    of at most ``limit`` bytes, each ending at a line end (a longer line is
    cut where a character ends), named <name>.part1 onward."""
    return [{"name": n, "part_sha256": address_of(p), "byte_count": len(p)}
            for n, p in rule_part_bytes(name, data, limit)]


def rule_part_bytes(name, data, limit=PART_BYTES):
    """The parts D-TF-72's rule cuts, as (name, bytes): what a staged part
    must hold when the worktree that held it is gone."""
    if len(data) <= limit:
        return []
    parts, current = [], b""
    for line in data.splitlines(True):
        while len(line) > limit:
            if current:
                parts.append(current)
                current = b""
            cut = limit
            while cut > 0 and (line[cut] & 0xC0) == 0x80:
                cut -= 1
            cut = cut or limit
            parts.append(line[:cut])
            line = line[cut:]
        if current and len(current) + len(line) > limit:
            parts.append(current)
            current = b""
        current += line
    if current:
        parts.append(current)
    return [("%s.part%d" % (name, n), p) for n, p in enumerate(parts, 1)]


def part_order(name):
    m = re.search(r"\.part(\d+)(?:\.md)?$", name or "")
    return (int(m.group(1)) if m else 0, name or "")


def staged_entries(execution):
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


def worktrees(repo):
    """Each Autobot worktree still on disk with an inputs note, by the
    note's address (the last one listed when two staged alike)."""
    out = {}
    for name in sorted(os.listdir(repo)):
        inputs = os.path.join(repo, name, ".autobot", "inputs")
        readme = os.path.join(inputs, "README.md")
        if not (name.startswith("autobot-wt-") and os.path.isfile(readme)):
            continue
        files = {}
        for entry in sorted(os.listdir(inputs)):
            path = os.path.join(inputs, entry)
            if os.path.isfile(path):
                files[entry] = [file_address(path), os.path.getsize(path)]
        out[file_address(readme)] = (name, files)
    return out


def staging_facts(store, execution, calls, outputs, order, decisions, marks,
                  trees):
    """What one attempt was staged and what its session read of it. A
    command the harness ran (Codex) reads a file it names, and its output
    is the read's text."""
    note_address = execution.get("inputs_note")
    note = store.read(note_address, "inputs note") if note_address else None
    note_lines = lines_of(note) if note else []
    recorded = execution.get("staged_parts") or {}
    tree = trees.get(normal_address(note_address)) if note_address else None
    runs = [e for k, e in order if k == "exec"]
    seen = fold("\n".join([o["text"] for o in outputs.values()] +
                          [e["text"] for e in runs]))
    files = []
    for kind, name, entry in staged_entries(execution):
        data = store.read(entry.get("content_sha256"),
                          "staged input (%s)" % kind) or b""
        fname = "%s.md" % name
        parts = [p.get("name", "") + ".md"
                 for p in recorded.get(name) or []]
        entry_line = next((cite(o, r) for o, r in note_lines
                           if r.decode("utf-8", "replace").startswith(
                               "- " + fname)), None)
        marker = ("together they are exactly %s." % fname).encode("utf-8")
        parts_line = next((cite(o, r) for o, r in note_lines
                           if marker in r), None)
        lines = distinct_lines(data)
        reads, named_text = [], []
        for call in calls:
            text = _collapse(call["text"])
            named = [p for p in parts if p in text]
            if fname not in text and not named:
                continue
            out = outputs.get(call["call_id"]) or {}
            named_text.append(out.get("text", ""))
            reads.append([call["line"], call["line_sha256"],
                          out.get("line"), out.get("line_sha256"),
                          sorted(v for t, v, _ in decisions
                                 if t == call["call_id"] and v), named])
        for run in runs:
            text = _collapse(run["command"])
            named = [p for p in parts if p in text]
            if fname not in text and not named:
                continue
            named_text.append(run["text"])
            reads.append([run["line"], run["line_sha256"], run["line"],
                          run["line_sha256"],
                          sorted(v for t, v, _ in decisions
                                 if t == run.get("id") and v), named])
        in_named = fold("\n".join(named_text))
        noted = recorded.get(name)
        files.append({
            "name": fname, "kind": kind,
            "content_sha256": entry.get("content_sha256"),
            "sequence_id": entry.get("sequence_id"),
            "attempt_id": entry.get("attempt_id"),
            "judgment": entry.get("judgment"),
            "byte_count": len(data),
            "line_count": data.count(b"\n") + (
                0 if not data or data.endswith(b"\n") else 1),
            "needs_parts": len(data) > PART_BYTES,
            "parts_by_rule": rule_parts(name, data),
            "parts_recorded": [{"name": p.get("name"),
                                "part_sha256": p.get("content_sha256"),
                                "byte_count": p.get("byte_count")}
                               for p in noted] if noted is not None else None,
            "parts_on_disk": sorted(
                ([f, a, n] for f, (a, n) in tree[1].items()
                 if f.startswith(name + ".part")),
                key=lambda x: part_order(x[0])) if tree else None,
            "note_line": entry_line, "note_parts_line": parts_line,
            "reads": reads,
            "parts_read": sorted({p for r in reads for p in r[5]},
                                 key=part_order),
            "lines_total": len(lines),
            "lines_seen_in_its_reads": sum(1 for l in lines
                                           if l in in_named),
            "lines_seen_in_any_output": sum(1 for l in lines if l in seen)})
    return {"inputs_note": note_address, "note_present": note is not None,
            "note_marks": {m: bool(note) and m.encode("utf-8") in note
                           for m in marks},
            "files": files, "recorded_part_names": sorted(recorded),
            "worktree": tree[0] if tree else None}


# ----------------------------------------------------------- enumeration

class Ledger:
    """The snapshot read whole: objectives, sequences, attempts, units."""

    def __init__(self, conns, rows, store, repo, gate_root, marks):
        self.intel, self.auth = conns["intelligence.db"], conns["autobot.db"]
        self.rows, self.store = rows, store
        self.repo, self.gate_root, self.marks = repo, gate_root, marks
        self.trees = worktrees(repo)

    def plan_ref(self, table, row):
        return self.rows.ref("intelligence.db", table, row)

    def auth_ref(self, table, row):
        return self.rows.ref("autobot.db", table, row)

    # -- the journal and acceptance --------------------------------------
    def journal(self):
        entries = fetch(self.auth, "SELECT seq, entry_hash, previous_hash,"
                                   " payload, appended_utc FROM"
                                   " transition_journal ORDER BY seq")
        previous, broken = None, None
        for e in entries:
            body = '{"payload":' + e["payload"] + (
                ',"previous":' + json.dumps(previous)
                if previous is not None else "") + "}"
            digest = address_of(b"autobot/journal/transition/v1\n" +
                                body.encode("utf-8"))
            if e["previous_hash"] != previous or digest != e["entry_hash"]:
                broken = e["seq"]
                break
            previous = e["entry_hash"]
        accepted = {}
        for e in entries:
            p = loads(e["payload"], {})
            if p.get("machine") == "sequence" and p.get("rule") in \
                    ACCEPTANCE_RULES and p.get("subject_id") not in accepted:
                accepted[p["subject_id"]] = [e["seq"], e["entry_hash"],
                                             p["rule"], e["appended_utc"]]
        self.accepted = accepted
        return {"count": len(entries), "chain_ok": broken is None,
                "broken_at": broken,
                "head": [entries[-1]["seq"], entries[-1]["entry_hash"],
                         entries[-1]["appended_utc"]] if entries else None,
                "chain": [[e["seq"], e["entry_hash"]] for e in entries],
                "accepted_by": accepted}

    # -- objectives and their sequences ----------------------------------
    def objectives(self):
        claimed = {}

        def claim(oid, sid, via):
            if sid:
                claimed.setdefault(oid, {}).setdefault(sid, set()).add(via)
        for p in fetch(self.intel, "SELECT * FROM proposals WHERE class IN"
                                   " (?, ?, ?) AND sequence_id IS NOT NULL",
                       CONTRACT_CLASSES):
            claim(p["objective_id"], p["sequence_id"], "proposal")
        for a in fetch(self.intel, "SELECT * FROM project_assignments"):
            claim(a["objective_id"], a["sequence_id"], "assignment")
        for b in fetch(self.intel,
                       "SELECT b.sequence_id, r.objective_id FROM"
                       " orchestration_authority_bindings b JOIN"
                       " orchestration_nodes n ON n.node_id = b.node_id JOIN"
                       " orchestration_runs r ON r.orchestration_id ="
                       " n.orchestration_id"):
            claim(b["objective_id"], b["sequence_id"], "binding")
        out = []
        for o in fetch(self.intel, "SELECT * FROM objectives ORDER BY"
                                   " created_utc, objective_id"):
            seqs = claimed.get(o["objective_id"], {})
            out.append({
                "objective_id": o["objective_id"], "status": o["status"],
                "authored_by": o["authored_by"],
                "created_utc": o["created_utc"],
                "completed_utc": o["completed_utc"],
                "text_sha256": address_of((o["text"] or "").encode("utf-8")),
                "source": self.plan_ref("objectives", o),
                "sequences": [[s, sorted(v)] for s, v in sorted(
                    seqs.items())],
                "runs": [r["orchestration_id"] for r in fetch(
                    self.intel, "SELECT orchestration_id FROM"
                                " orchestration_runs WHERE objective_id = ?"
                                " ORDER BY created_utc, orchestration_id",
                    (o["objective_id"],))]})
        known = {o["objective_id"] for o in out}
        self.objective_of = {}
        for oid, seqs in claimed.items():
            for sid in seqs:
                self.objective_of.setdefault(sid, set()).add(oid)
        all_seqs = [r["sequence_id"] for r in fetch(
            self.auth, "SELECT sequence_id FROM sequences ORDER BY"
                       " sequence_id")]
        orphans = [s for s in all_seqs
                   if not (self.objective_of.get(s, set()) & known)]
        return {"objectives": out, "orphan_sequences": orphans,
                "unknown_objective_claims": sorted(
                    oid or "(none)" for oid in claimed
                    if oid not in known)}

    # -- sequences, records, units ---------------------------------------
    def units(self):
        """The unit each sequence realizes: an orchestration node, else a
        project workstream, else its own proposal."""
        unit = {}
        for p in fetch(self.intel, "SELECT * FROM proposals WHERE class IN"
                                   " (?, ?, ?) AND sequence_id IS NOT NULL"
                                   " ORDER BY created_utc, proposal_id",
                       CONTRACT_CLASSES):
            unit.setdefault(p["sequence_id"], ["proposal",
                                               p["proposal_id"]])
            ws = first(self.intel, "SELECT * FROM project_workstreams WHERE"
                                   " proposal_id = ?", (p["proposal_id"],))
            if ws:
                unit[p["sequence_id"]] = ["workstream", ws["workstream_key"]]
        for b in fetch(self.intel,
                       "SELECT b.sequence_id, n.node_key FROM"
                       " orchestration_authority_bindings b JOIN"
                       " orchestration_nodes n ON n.node_id = b.node_id"):
            if b["sequence_id"]:
                unit[b["sequence_id"]] = ["node", b["node_key"]]
        return unit

    def sequence(self, seq, unit):
        rec = first(self.auth, "SELECT * FROM records WHERE record_hash = ?",
                    (seq["record_hash"],))
        record = None
        if rec:
            data = self.store.read(rec["content_address"], "record")
            body = loads(data.decode("utf-8"), {}) if data else {}
            prompt = ((body.get("specification_inputs") or {}).get(
                "name_to_exact_byte_sha256") or {}).get("specialist_prompt")
            pdata = self.store.read(prompt, "frozen prompt") if prompt \
                else None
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
                "objective_sha256": address_of(
                    (body.get("objective") or "").encode("utf-8")),
                "source": self.auth_ref("records", rec)}
        proposal = first(self.intel, "SELECT * FROM proposals WHERE"
                                     " sequence_id = ? AND class IN"
                                     " (?, ?, ?) AND status = 'ADMITTED'"
                                     " ORDER BY created_utc LIMIT 1",
                         (seq["sequence_id"],) + CONTRACT_CLASSES)
        # D-TF-101: the record a review made before publication reviews is
        # named by its admitted proposal; its contract has no edge to it.
        of = (loads((proposal or {}).get("body"), {}) or {}).get("review_of")
        if record is not None and not record["review_of"] and \
                isinstance(of, dict) and of.get("record_hash") and \
                of.get("before_publication"):
            record.update(review_of=[of["record_hash"]],
                          before_publication=True)
        attempts = fetch(self.auth, "SELECT * FROM attempts WHERE"
                                    " sequence_id = ? ORDER BY created_utc,"
                                    " rowid", (seq["sequence_id"],))
        return {
            "sequence_id": seq["sequence_id"], "state": seq["state"],
            "record_hash": seq["record_hash"],
            "current_attempt_id": seq.get("current_attempt_id"),
            "source": self.auth_ref("sequences", seq),
            "objective_ids": sorted(self.objective_of.get(
                seq["sequence_id"], ())),
            "unit": unit.get(seq["sequence_id"]),
            "record": record,
            "proposal": {"proposal_id": proposal["proposal_id"],
                         "class": proposal["class"],
                         "objective_id": proposal["objective_id"],
                         "source": self.plan_ref("proposals", proposal)}
            if proposal else None,
            "acceptance": self.accepted.get(seq["sequence_id"]),
            "attempts": [a["attempt_id"] for a in attempts]}, attempts

    # -- sessions --------------------------------------------------------
    def session(self, att, record):
        aid = att["attempt_id"]
        call = first(self.auth, "SELECT * FROM attempt_calls WHERE"
                                " attempt_id = ?", (aid,))
        witnesses = fetch(self.auth, "SELECT * FROM attempt_witnesses WHERE"
                                     " attempt_id = ? ORDER BY admitted_utc,"
                                     " admission_id", (aid,))
        transcripts = [w for w in witnesses if w["witness_kind"] == "obj-13"]
        arts = fetch(self.auth, "SELECT * FROM attempt_artifacts WHERE"
                                " attempt_id = ? ORDER BY admitted_utc,"
                                " admission_id", (aid,))
        verifs = fetch(self.auth, "SELECT * FROM attempt_verifications WHERE"
                                  " attempt_id = ? ORDER BY assertion_id",
                       (aid,))
        receipts = fetch(self.auth, "SELECT * FROM attempt_receipts WHERE"
                                    " attempt_id = ? ORDER BY admitted_utc,"
                                    " admission_id", (aid,))
        assignment = first(self.intel, "SELECT * FROM project_assignments"
                                       " WHERE attempt_id = ?", (aid,))
        execution = loads((assignment or {}).get("execution"), {}) or {}
        art = arts[-1] if arts else None
        result = self.store.read(art["content_sha256"], "result") \
            if art else None
        data = self.store.read(transcripts[-1]["content_sha256"],
                               "transcript") if transcripts else None
        data, unreadable = readable(data) if transcripts else (
            None, "no transcript admitted")
        meta, calls, outputs, order = tool_events(data) if data else (
            None, [], {}, [])
        decisions, gate_ids = gate_admitted(self.store, self.auth, self.rows,
                                            aid)
        native = (call or {}).get("native_session_id")
        cwd = (meta or {}).get("cwd") or ""
        lent = execution.get("terminal")
        lent_t = [lent.get("port"), lent.get("terminal_id")] if lent else None
        rep = (execution.get("terminal_report") or {}).get("reported")
        rep_t = [rep.get("port"), rep.get("terminal_id")] if rep else None
        probes, lent_calls = [], 0
        for c in calls:
            text = _collapse(c["text"])
            if "terminal.md" in text.lower():
                paths = sorted(set(TERMINAL_TOKEN.findall(text)))
                probes.append([c["line"], c["line_sha256"], paths,
                               [p for p in paths if _within(p, cwd)]])
            if lent_t and "/term/%s/" % lent_t[1] in text:
                lent_calls += 1
        # Governed commands: a Claude Code tool call to a shell tool, or a
        # command the Codex harness ran (each the gate decides by its id).
        governed = [[c["line"], c["line_sha256"], c["call_id"], c["name"]]
                    for c in calls if c["name"] in GOVERNED_TOOLS] + [
            [e["line"], e["line_sha256"], e["id"], "CommandExecution"]
            for k, e in order if k == "exec" and e.get("id")]
        refusals = [[c["call_id"], any(
            m in (outputs.get(c["call_id"]) or {}).get("text", "")
            for m in REFUSAL_MARKS)] for c in calls
            if c["name"] in GOVERNED_TOOLS] + [
            [e["id"], any(m in e["text"] for m in REFUSAL_MARKS)]
            for k, e in order if k == "exec" and e.get("id")]
        if not lent_t:
            claim = "NOT_LENT"
        elif not rep_t:
            claim = "OPEN"
        else:
            claim = "MATCH" if lent_t == rep_t else "MISMATCH"
        session = {
            "attempt_id": aid, "sequence_id": att["sequence_id"],
            "state": att["state"], "created_utc": att["created_utc"],
            "source": self.auth_ref("attempts", att),
            "call": {"call_id": call["call_id"], "role": call.get("role"),
                     "provider": call.get("provider"),
                     "native_session_id": native,
                     "source": self.auth_ref("attempt_calls", call)}
            if call else None,
            "witnesses": {
                "obj-11": [w["content_sha256"] for w in witnesses
                           if w["witness_kind"] == "obj-11"],
                "obj-12": sum(1 for w in witnesses
                              if w["witness_kind"] == "obj-12"),
                "obj-13": transcripts[-1]["content_sha256"]
                if transcripts else None,
                "transcript_session": transcripts[-1]["native_session_id"]
                if transcripts else None},
            "artifact": {"content_sha256": art["content_sha256"],
                         "present": result is not None,
                         "source": self.auth_ref("attempt_artifacts", art)}
            if art else None,
            "verifications": [[v["assertion_id"], v["outcome"],
                               self.store.read(v["receipt_sha256"],
                                               "verification receipt")
                               is not None] for v in verifs],
            "receipt": {"completeness": receipts[-1]["completeness"],
                        "content_sha256": receipts[-1]["content_sha256"],
                        "source": self.auth_ref("attempt_receipts",
                                                receipts[-1])}
            if receipts else None,
            "assignment": {"assignment_id": assignment["assignment_id"],
                           "status": assignment["status"],
                           "source": self.plan_ref("project_assignments",
                                                   assignment)}
            if assignment else None,
            "transcript": {
                "readable": data is not None, "reason": unreadable,
                "format": (meta or {}).get("format"),
                "session_id": (meta or {}).get("session_id"),
                "cwd": (meta or {}).get("cwd"),
                "tool_calls": len(calls), "governed_calls": governed},
            "gate": {"admitted": decisions,
                     "folder": gate_folder(self.gate_root, native,
                                           getattr(self, "as_of", None)),
                     "ids": gate_ids,
                     "refusals_shown": refusals},
            "terminal": {"lent": lent_t, "reported": rep_t,
                         "stated": terminal_stated(result) if result
                         else None,
                         "result": claim, "probes": probes,
                         "lent_calls": lent_calls,
                         "created": created_terminals(order)},
            "result": {
                "judgment": single_word(_marked(result, JUDGMENT_MARK),
                                        JUDGMENTS) if result else None,
                "examined": single_word(_marked(result, EXAMINED_MARK),
                                        EXAMINED_WORDS) if result else None,
                "judgment_first_line": first_line_judgment(result)
                if result else None,
                "review_mentions": review_mentions(result)
                if result is not None else None},
            "execution": {"recorded_review": (execution.get("review") or {}
                                              ).get("judgment"),
                          "recorded_verdict": (execution.get("review") or {}
                                               ).get("verdict"),
                          "recorded_rule": (execution.get("review") or {}
                                            ).get("judgment_rule"),
                          "revision_inputs": [
                              [i.get("name"), i.get("kind"),
                               i.get("sequence_id"), i.get("attempt_id"),
                               i.get("content_sha256"), i.get("judgment")]
                              for i in execution.get("revision_inputs")
                              or []]
                          if execution.get("revision_inputs") is not None
                          else None},
            "route_instructions": instruction_facts(execution, data, cwd)}
        staging = None
        if execution.get("inputs_note") or staged_entries(execution):
            staging = dict(staging_facts(self.store, execution, calls,
                                         outputs, order, decisions,
                                         self.marks["note"], self.trees),
                           attempt_id=aid)
        return session, staging

    # -- orchestration ---------------------------------------------------
    def orchestration(self):
        runs = []
        for run in fetch(self.intel, "SELECT * FROM orchestration_runs ORDER"
                                     " BY created_utc, orchestration_id"):
            nodes = fetch(self.intel, "SELECT * FROM orchestration_nodes"
                                      " WHERE orchestration_id = ? ORDER BY"
                                      " created_utc, rowid",
                          (run["orchestration_id"],))
            edges = fetch(self.intel, "SELECT * FROM orchestration_edges"
                                      " WHERE orchestration_id = ? ORDER BY"
                                      " rowid", (run["orchestration_id"],))
            out_nodes = []
            for n in nodes:
                bindings = fetch(self.intel, "SELECT rowid AS _rowid, * FROM"
                                             " orchestration_authority_bindings"
                                             " WHERE node_id = ? ORDER BY"
                                             " binding_ordinal, rowid",
                                 (n["node_id"],))
                inbound = [e for e in edges
                           if e["target_node_id"] == n["node_id"]]
                reviewed = [e for e in inbound
                            if e["dependency_kind"] == "REVIEW_OF"] \
                    or inbound[:1]
                out_nodes.append({
                    "node_id": n["node_id"], "node_key": n["node_key"],
                    "organizational_role": n.get("organizational_role"),
                    "status": n["status"],
                    "source": self.plan_ref("orchestration_nodes", n),
                    "reviews": [e["source_node_id"] for e in reviewed]
                    if (n.get("organizational_role") or "").lower() ==
                    "reviewer" else [],
                    "bindings": [{
                        "binding_id": b["binding_id"],
                        "binding_ordinal": b["binding_ordinal"],
                        "sequence_id": b["sequence_id"],
                        "status": b["status"], "bound_utc": b["bound_utc"],
                        "superseded_utc": b.get("superseded_utc"),
                        "source": self.plan_ref(
                            "orchestration_authority_bindings",
                            {k: v for k, v in b.items() if k != "_rowid"})}
                        for b in bindings]})
            decisions = []
            for p in fetch(self.intel, "SELECT * FROM proposals WHERE class ="
                                       " 'REVISE_UNIT' AND origin_id IN"
                                       " (SELECT node_id FROM"
                                       " orchestration_nodes WHERE"
                                       " orchestration_id = ?) ORDER BY"
                                       " created_utc, proposal_id",
                           (run["orchestration_id"],)):
                body = loads(p["body"], {})
                words = (body.get("decision") or {}).get("description") or ""
                decisions.append({
                    "proposal_id": p["proposal_id"],
                    "origin_id": p["origin_id"], "status": p["status"],
                    "created_utc": p["created_utc"],
                    "replaced_sequence": (body.get("effect") or {}).get(
                        "replaced_sequence"),
                    "description_sha256": address_of(words.encode("utf-8")),
                    "description_tokens": tokens_in(words),
                    "description_phrases": {ph: ph in words
                                            for ph in self.marks["phrases"]},
                    "source": self.plan_ref("proposals", p)})
            runs.append({"orchestration_id": run["orchestration_id"],
                         "objective_id": run["objective_id"],
                         "status": run["status"],
                         "source": self.plan_ref("orchestration_runs", run),
                         "nodes": out_nodes,
                         "edges": [[e["edge_id"], e["source_node_id"],
                                    e["target_node_id"],
                                    e["dependency_kind"]] for e in edges],
                         "decisions": decisions})
        return runs

    def parts(self):
        """PROP-36 (D-TF-78): every declared part with the chain it rests
        on: the decision and reasoning that declared it, its recorded
        events, its unit's bindings and their sequences, the assignments
        that name it, the mark each attempt's result gives it, and what
        each consumer was shown of it. Empty before the first declaration
        (the tables are created on first use)."""
        if first(self.intel, "SELECT name FROM sqlite_master WHERE type ="
                             " 'table' AND name = 'work_parts'") is None:
            return {"parts": [], "projections": []}
        applied, reasoned = {}, set()
        for r in fetch(self.intel, "SELECT orchestration_cycle_id,"
                                   " input_digest, application_results FROM"
                                   " orchestration_reasoning ORDER BY"
                                   " orchestration_cycle_id"):
            reasoned.add(r["input_digest"])
            for res in loads(r["application_results"], []) or []:
                if not isinstance(res, dict):
                    continue
                # A CREATE_NODE declares parts; a REVISE_UNIT restates them
                # under its own decision identity (the unit decision's).
                if res.get("parts") and res.get("decision_id") not in applied:
                    applied[res["decision_id"]] = [
                        r["orchestration_cycle_id"], sorted(res["parts"]),
                        "CREATE"]
                effect = res.get("effect")
                if isinstance(effect, dict) and effect.get("parts") and \
                        res.get("proposal_id") not in applied:
                    applied[res["proposal_id"]] = [
                        r["orchestration_cycle_id"], sorted(effect["parts"]),
                        "REVISE"]
        events = {}
        for e in fetch(self.intel, "SELECT * FROM work_part_events ORDER BY"
                                   " event_id"):
            events.setdefault(e["part_id"], []).append(
                [e["event"], e["decision_id"], e["binding_id"],
                 e["sequence_id"], e["assignment_id"]])
        shown = {}
        for a in fetch(self.intel, "SELECT assignment_id, execution FROM"
                                   " project_assignments ORDER BY"
                                   " assignment_id"):
            view = (loads(a["execution"], {}) or {}).get("parts_view") or {}
            for unit in view.get("units") or []:
                for state in ("accepted", "missing", "retired", "replaced"):
                    for pid in unit.get(state) or []:
                        shown.setdefault(pid, []).append(
                            [a["assignment_id"], unit.get("sequence_id"),
                             state])
        out = []
        for p in fetch(self.intel, "SELECT * FROM work_parts ORDER BY"
                                   " part_id"):
            pid = p["part_id"]
            bindings, assigned, results, states = [], [], [], []
            for b in fetch(self.intel, "SELECT * FROM"
                                       " orchestration_authority_bindings"
                                       " WHERE node_id = ? ORDER BY"
                                       " binding_ordinal, rowid",
                           (p["node_id"],)):
                seq = b["sequence_id"]
                bindings.append([b["binding_ordinal"], b["binding_id"], seq,
                                 b["bound_utc"]])
                row = first(self.auth, "SELECT state FROM sequences WHERE"
                                       " sequence_id = ?", (seq,))
                states.append([seq, row["state"] if row else None])
                for a in fetch(self.intel, "SELECT assignment_id, attempt_id,"
                                           " execution FROM"
                                           " project_assignments WHERE"
                                           " sequence_id = ? ORDER BY"
                                           " assignment_id", (seq,)):
                    named = pid in ((loads(a["execution"], {}) or {}).get(
                        "declared_parts") or [])
                    assigned.append([a["assignment_id"], seq,
                                     a["attempt_id"], named])
                for att in fetch(self.auth, "SELECT attempt_id FROM attempts"
                                            " WHERE sequence_id = ? ORDER BY"
                                            " created_utc, attempt_id",
                                 (seq,)):
                    arts = fetch(self.auth, "SELECT content_sha256 FROM"
                                            " attempt_artifacts WHERE"
                                            " attempt_id = ? ORDER BY"
                                            " admitted_utc, admission_id",
                                 (att["attempt_id"],))
                    if not arts:
                        continue
                    data = self.store.read(arts[-1]["content_sha256"],
                                           "result")
                    results.append([att["attempt_id"], seq,
                                    arts[-1]["content_sha256"],
                                    part_mark(data, pid)])
            body = loads(p["definition"], {})
            out.append({
                "part_id": pid, "name": p["name"], "node_id": p["node_id"],
                "node_key": p["node_key"],
                "orchestration_id": p["orchestration_id"],
                "status": p["status"], "ordinal": p["ordinal"],
                "definition_sha256": p["definition_sha256"],
                "definition_holds": address_of(canonical(body).encode(
                    "utf-8")) == p["definition_sha256"],
                "declared_by": p["created_by_decision"],
                "declaration": applied.get(p["created_by_decision"]),
                "reasoning_recorded": p["created_by_reasoning"] in reasoned,
                "supersedes": p["supersedes_part_id"],
                "superseded_by": p["superseded_by_part_id"],
                "events": events.get(pid, []), "bindings": bindings,
                "sequences": states, "assignments": assigned,
                "results": results, "shown": sorted(shown.get(pid, [])),
                "source": self.plan_ref("work_parts", p)})
        projections = [{
            "projection_id": r["projection_id"],
            "orchestration_id": r["orchestration_id"],
            "verdict": r["verdict"], "new_units": loads(r["new_units"], []),
            "need": loads(r["need"], {}), "headroom": loads(r["headroom"], {}),
            "source": self.plan_ref("decomposition_projections", r)}
            for r in fetch(self.intel, "SELECT * FROM"
                                       " decomposition_projections ORDER BY"
                                       " recorded_utc, projection_id")]
        return {"parts": out, "projections": projections}

    def launches(self):
        """D-TF-80: each launch's recorded identities (code, data root,
        configuration, requirements) and what they rest on: the
        configuration's canonical bytes read from the store and hashed
        again; its routing section, and its routes' developer instructions,
        read again from those bytes; the requirement set's digest computed
        again from its list. Empty before the first launch identity (the
        table is created on first use)."""
        if first(self.intel, "SELECT name FROM sqlite_master WHERE type ="
                             " 'table' AND name = 'launch_identities'") \
                is None:
            return {"launches": []}
        out = []
        for r in fetch(self.intel, "SELECT * FROM launch_identities ORDER BY"
                                   " started_utc, launch_id"):
            identity = loads(r["configuration"], {}) or {}
            reqs = loads(r["requirements"], {}) or {}
            data = self.store.read(r["configuration_address"],
                                   "launch-configuration")
            config = loads(data.decode("utf-8", "replace"), None) \
                if data is not None else None
            out.append({
                "launch_id": r["launch_id"], "started_utc": r["started_utc"],
                "command": r["command"], "code": loads(r["code"], {}),
                "data": loads(r["data"], {}), "configuration": identity,
                "configuration_address": r["configuration_address"],
                "requirements": reqs,
                "configuration_present": data is not None,
                "configuration_holds": data is not None and address_of(
                    data) == identity.get("effective_sha256"),
                "routing_holds": isinstance(config, dict) and address_of(
                    canonical(config.get("routing") or {}).encode("utf-8"))
                == identity.get("routing_sha256"),
                "routes_from_configuration": route_instructions_of(config)
                if isinstance(config, dict) else None,
                "requirements_hold": address_of(canonical(
                    reqs.get("files") or []).encode("utf-8"))
                == reqs.get("set_sha256"),
                "source": self.plan_ref("launch_identities", r)})
        return {"launches": out}

    def environment(self):
        """D-TF-81: every verification halted with env_mismatch, derived
        from the authority's own records (the t-s12 entry, the frozen
        record's interpreter constraints, the newest capture of the
        sequence's attempts), with the evidence the runtime recorded for it
        and each diagnosis the Engineer was asked for; each launch's
        recorded evidence; and the registered closures' pins."""
        recorded = {}
        if first(self.intel, "SELECT name FROM sqlite_master WHERE type ="
                             " 'table' AND name = 'environment_evidence'") \
                is not None:
            for r in fetch(self.intel, "SELECT * FROM environment_evidence"
                                       " ORDER BY recorded_utc, evidence_id"):
                recorded[r["evidence_id"]] = r
        def has(conn, table):
            return first(conn, "SELECT name FROM sqlite_master WHERE type ="
                               " 'table' AND name = ?", (table,)) is not None

        # Work order 4: the runtime's own diagnosis of each piece of
        # evidence, a claim apart from it: its cause and words, and whether
        # it is bound to the evidence's exact recorded facts.
        diagnosed = {}
        for r in fetch(self.intel, "SELECT * FROM environment_diagnoses"
                                   " ORDER BY recorded_utc, diagnosis_id") \
                if has(self.intel, "environment_diagnoses") else []:
            diagnosed.setdefault(r["evidence_id"], r)

        def diagnosis_fact(eid):
            r = diagnosed.get(eid)
            if r is None:
                return None
            body = loads(r["diagnosis"], {}) or {}
            ev = recorded.get(eid)
            return {"diagnosis_id": r["diagnosis_id"], "cause": r["cause"],
                    "statement": body.get("statement"),
                    "differs": body.get("differs") or [],
                    "bound": ev is not None and body.get(
                        "evidence_sha256") == address_of(
                            (ev["facts"] or "").encode("utf-8")),
                    "source": self.plan_ref("environment_diagnoses", r)}

        asked = {}
        for b in fetch(self.intel, "SELECT * FROM"
                                   " orchestration_engineering_bindings"
                                   " ORDER BY engineering_request_id") \
                if has(self.intel, "orchestration_engineering_bindings") \
                else []:
            ctx = loads(b["resource_context"], {}) or {}
            if isinstance(ctx, dict) and ctx.get("kind") == "verification" \
                    and ctx.get("sequence_id"):
                asked.setdefault(ctx["sequence_id"], []).append(b)
        pins = []
        for kind in ("VerifierRegistration", "TransformRegistration") \
                if has(self.auth, "objects") else ():
            for o in fetch(self.auth, "SELECT content_address FROM objects"
                                      " WHERE kind = ? ORDER BY minted_utc",
                           (kind,)):
                payload = loads((self.store.read(
                    o["content_address"], "registration") or b"").decode(
                        "utf-8", "replace"), {}) or {}
                closure = payload.get("closure") or {}
                if closure.get("kind") == "python":
                    pins.append(closure.get("interpreter_id"))
        halts = []
        for e in fetch(self.auth, "SELECT seq, payload, appended_utc FROM"
                                  " transition_journal WHERE payload LIKE ?"
                                  " ORDER BY seq", ('%"rule":"t-s12"%',)) \
                if has(self.auth, "transition_journal") else []:
            p = loads(e["payload"], {}) or {}
            if p.get("machine") != "sequence" or (
                    p.get("facts") or {}).get("reason") != "env_mismatch":
                continue
            sid = p.get("subject_id")
            seq = first(self.auth, "SELECT record_hash FROM sequences WHERE"
                                   " sequence_id = ?", (sid,)) or {}
            rec = first(self.auth, "SELECT content_address FROM records"
                                   " WHERE record_hash = ?",
                        (seq.get("record_hash"),)) or {}
            record = loads((self.store.read(rec.get("content_address"),
                                            "record") or b"").decode(
                "utf-8", "replace"), {}) or {}
            cap = first(self.auth, "SELECT ae.attempt_id, ae.content_sha256"
                                   " FROM attempt_environments ae JOIN"
                                   " attempts a ON a.attempt_id ="
                                   " ae.attempt_id WHERE a.sequence_id = ?"
                                   " ORDER BY ae.admitted_utc DESC,"
                                   " ae.admission_id DESC LIMIT 1", (sid,)) \
                or {}
            capture = loads((self.store.read(cap.get("content_sha256"),
                                             "environment") or b"").decode(
                "utf-8", "replace"), {}) or {}
            interp = capture.get("interpreter") or {}
            captured = {"implementation": interp.get("implementation"),
                        "version": interp.get("version")}
            required = interpreter_constraints(record)
            verdict = "INTERPRETER_MISMATCH" if required and not \
                interpreter_admitted(required, captured["implementation"],
                                     captured["version"]) \
                else "OTHER_MISMATCH"
            attempt_id = cap.get("attempt_id")
            eid = "ev_" + address_of(canonical(
                {"kind": "HALT", "subject": attempt_id}).encode("utf-8"))[
                7:39]
            ev = recorded.get(eid)
            ev_facts = loads(ev["facts"], {}) if ev else {}
            diagnoses = []
            for b in asked.get(sid, []):
                meta = loads(b["route_metadata"], {}) or {} \
                    if b["adopted_utc"] else {}
                diagnoses.append({
                    "request_id": b["engineering_request_id"],
                    "adopted": bool(b["adopted_utc"]),
                    "verdict": meta.get("verdict"),
                    "names_interpreter": names_interpreter(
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
                    "source": self.plan_ref("environment_evidence", ev)},
                "runtime_diagnosis": diagnosis_fact(eid),
                "diagnoses": diagnoses})
        launches = []
        for eid, r in sorted(recorded.items()):
            if r["kind"] != "LAUNCH":
                continue
            f = loads(r["facts"], {}) or {}
            launches.append({
                "evidence_id": eid, "launch_id": r["subject"],
                "recorded_utc": r["recorded_utc"], "verdict": r["verdict"],
                "live": f.get("live"),
                "pins": sorted(p.get("interpreter_id")
                               for p in f.get("closure_pins") or []),
                "refusing": f.get("closures_refusing_live") or [],
                "excluded": f.get("contracts_requiring_another_interpreter")
                or [],
                "diagnosis": diagnosis_fact(eid),
                "source": self.plan_ref("environment_evidence", r)})
        return {"halts": halts, "launches": launches,
                "closure_pins": sorted(p for p in pins if p)}

    def publication(self):
        """D-TF-92 (work order 4): every unit of an ORCHESTRATOR_ELEVATED
        or DIRECT run bound to a sequence that reached VERIFIED with a
        source-modifying candidate: its run, objective and binding as they
        stand; when the sequence was verified and when it left VERIFIED;
        its attempts, verified attempt, frozen candidate and verifications,
        the effect its result proposes and the record's target; its permit
        and when it was granted, the publication intents, and the unit
        decisions on it. And the runtime's records of each waiting state:
        the end state's authority waits and the Delegator cycle first shown
        one."""
        def has(conn, table):
            return first(conn, "SELECT name FROM sqlite_master WHERE type ="
                               " 'table' AND name = ?", (table,)) is not None

        records = []
        for r in fetch(self.intel, "SELECT * FROM meta WHERE key LIKE"
                                   " 'authority_wait:%' OR key LIKE"
                                   " 'authority_shown:%' ORDER BY key"):
            body = loads(r["value"], {}) or {}
            records.append({
                "key": r["key"],
                "kind": "WAIT" if r["key"].startswith("authority_wait:")
                else "SHOWN",
                "orchestration_id": body.get("orchestration_id"),
                "objective_id": body.get("objective_id"),
                "recorded_utc": body.get("recorded_utc"),
                "input_digest": body.get("input_digest"),
                "units": [stated_wait_unit(u)
                          for u in body.get("units") or []],
                "source": self.plan_ref("meta", r)})
        effects = self.effects() if has(self.auth, "effect_intents") else []
        if not (has(self.intel, "orchestration_runs") and
                has(self.auth, "attempt_candidates")):
            return {"waits": [], "records": records, "effects": effects}
        # C47: where Git is read for a moved target: the repository the
        # standing scope names (a proof repository), then the scan's own.
        scope_row = first(self.intel, "SELECT value FROM meta WHERE key = ?",
                          (SU_SCOPE_META,)) if has(self.intel, "meta") \
            else None
        scope_value = (loads(scope_row["value"], None) or {}) \
            if scope_row else {}
        repositories = [((scope_value if isinstance(scope_value, dict)
                          else {}).get("repository") or {}).get("path"),
                        self.repo]
        events = has(self.intel, "workforce_events")
        verified, left, granted = {}, {}, {}
        for e in fetch(self.auth, "SELECT seq, payload, appended_utc FROM"
                                  " transition_journal WHERE payload LIKE ?"
                                  " OR payload LIKE ? ORDER BY seq",
                       ('%"VERIFIED"%', '%"ch2:grant-permit"%')):
            p = loads(e["payload"], {}) or {}
            sid = p.get("subject_id")
            if p.get("machine") == "sequence":
                if p.get("to_state") == "VERIFIED":
                    verified.setdefault(sid, e["appended_utc"])
                elif p.get("from_state") == "VERIFIED" and sid in verified:
                    left.setdefault(sid, e["appended_utc"])
            elif p.get("machine") == "standing_permit_state" and \
                    p.get("rule") == "ch2:grant-permit":
                granted.setdefault(sid, e["appended_utc"])
        waits = []
        for run in fetch(self.intel, "SELECT * FROM orchestration_runs WHERE"
                                     " mode IN (?, ?) ORDER BY created_utc,"
                                     " orchestration_id",
                         PUBLICATION_RUN_MODES):
            objective = first(self.intel, "SELECT status, completed_utc FROM"
                                          " objectives WHERE objective_id ="
                                          " ?", (run["objective_id"],)) or {}
            for n in fetch(self.intel, "SELECT * FROM orchestration_nodes"
                                       " WHERE orchestration_id = ? ORDER BY"
                                       " created_utc, rowid",
                           (run["orchestration_id"],)):
                for b in fetch(self.intel, "SELECT * FROM"
                                           " orchestration_authority_bindings"
                                           " WHERE node_id = ? ORDER BY"
                                           " binding_ordinal, rowid",
                               (n["node_id"],)):
                    sid = b["sequence_id"]
                    if not sid or sid not in verified:
                        continue
                    seq = first(self.auth, "SELECT * FROM sequences WHERE"
                                           " sequence_id = ?", (sid,))
                    att = first(self.auth, "SELECT * FROM attempts WHERE"
                                           " sequence_id = ? AND state ="
                                           " 'VERIFIED' ORDER BY rowid DESC"
                                           " LIMIT 1", (sid,))
                    cand = first(self.auth, "SELECT * FROM attempt_candidates"
                                            " WHERE attempt_id = ?",
                                 (att["attempt_id"],)) if att else None
                    if seq is None or cand is None or \
                            cand["finalization_class"] != "SOURCE_MODIFYING":
                        continue
                    art = first(self.auth, "SELECT content_sha256 FROM"
                                           " attempt_artifacts WHERE"
                                           " attempt_id = ? ORDER BY rowid"
                                           " DESC LIMIT 1",
                                (att["attempt_id"],))
                    data = self.store.read(art["content_sha256"], "result") \
                        if art else None
                    effect = stated_effect(data.decode("utf-8", "replace")
                                           if data else "")
                    rec = first(self.auth, "SELECT content_address FROM"
                                           " records WHERE record_hash = ?",
                                (seq["record_hash"],)) or {}
                    rdata = self.store.read(rec.get("content_address"),
                                            "record")
                    record = (loads(rdata.decode("utf-8", "replace"), {})
                              or {}) if rdata else {}
                    permit = first(self.auth, "SELECT * FROM permit_state"
                                              " WHERE sequence_id = ?",
                                   (sid,))
                    decisions = []
                    for p in fetch(self.intel, "SELECT * FROM proposals WHERE"
                                               " origin_id = ? AND class IN"
                                               " (?, ?, ?) ORDER BY"
                                               " created_utc, proposal_id",
                                   (n["node_id"],) + UNIT_DECISIONS):
                        body = loads(p["body"], {}) or {}
                        decisions.append([
                            p["proposal_id"], p["class"], p["status"],
                            p["created_utc"],
                            (body.get("effect") or {}).get("by")])
                    moved = first(self.intel, "SELECT * FROM workforce_events"
                                              " WHERE event_key = ?",
                                  ("%s%s:%s" % (TARGET_MOVED_KEY, sid,
                                                att["attempt_id"]),)) \
                        if events else None
                    if moved is not None:
                        mf = loads(moved["facts"], {}) or {}
                        mf = mf if isinstance(mf, dict) else {}
                        moved = {
                            "event_key": moved["event_key"],
                            "recorded_utc": moved["recorded_utc"],
                            "attempt_id": mf.get("attempt_id"),
                            "target_ref": mf.get("target_ref"),
                            "expected_old": mf.get("expected_old"),
                            "observed": mf.get("observed"),
                            "new_value": mf.get("new_value"),
                            "descends": descends(repositories,
                                                 mf.get("expected_old"),
                                                 mf.get("observed")),
                            "source": self.plan_ref("workforce_events",
                                                    moved)}
                    refusal = first(self.intel, "SELECT * FROM meta WHERE"
                                                " key = ?",
                                    ("%s%s:%s" % (OPERATOR_DECLINED_KEY, sid,
                                                  att["attempt_id"]),)) \
                        if has(self.intel, "meta") else None
                    if refusal is not None:
                        rv = loads(refusal["value"], {}) or {}
                        rv = rv if isinstance(rv, dict) else {}
                        refusal = {
                            "key": refusal["key"],
                            "recorded_utc": rv.get("recorded_utc"),
                            "sequence_id": rv.get("sequence_id"),
                            "attempt_id": rv.get("attempt_id"),
                            "candidate_commit": rv.get("candidate_commit"),
                            "candidate_tree": rv.get("candidate_tree"),
                            "words": rv.get("words"),
                            "reason": rv.get("reason"),
                            "given_through": rv.get("given_through"),
                            "source": self.plan_ref("meta", refusal)}
                    waits.append({
                        "node_id": n["node_id"], "node_key": n["node_key"],
                        "node_status": n["status"],
                        "orchestration_id": run["orchestration_id"],
                        "run_mode": run["mode"], "run_status": run["status"],
                        "run_completed_utc": run.get("completed_utc"),
                        "objective_id": run["objective_id"],
                        "objective_status": objective.get("status"),
                        "objective_completed_utc": objective.get(
                            "completed_utc"),
                        "binding_id": b["binding_id"],
                        "binding_ordinal": b["binding_ordinal"],
                        "binding_status": b["status"],
                        "binding_superseded_utc": b.get("superseded_utc"),
                        "sequence_id": sid, "sequence_state": seq["state"],
                        "verified_utc": verified[sid],
                        "left_verified_utc": left.get(sid),
                        "attempt_id": att["attempt_id"],
                        "attempts": [[a["attempt_id"], a["state"],
                                      a["created_utc"]] for a in fetch(
                            self.auth, "SELECT attempt_id, state, created_utc"
                                       " FROM attempts WHERE sequence_id = ?"
                                       " ORDER BY rowid", (sid,))],
                        "candidate": {
                            "admission_id": cand["admission_id"],
                            "receipt_sha256": cand["content_sha256"],
                            "tree": cand["candidate_tree"],
                            "admitted_utc": cand["admitted_utc"]},
                        "result_effect": effect,
                        "record_target": (record.get("source_domain") or {}
                                          ).get("target_ref"),
                        "verifications": [
                            [v["assertion_id"], v["outcome"],
                             v["receipt_sha256"]] for v in fetch(
                                self.auth, "SELECT assertion_id, outcome,"
                                           " receipt_sha256 FROM"
                                           " attempt_verifications WHERE"
                                           " attempt_id = ? ORDER BY"
                                           " assertion_id",
                                (att["attempt_id"],))],
                        "permit": None if permit is None else {
                            "permitted_uses": permit["permitted_uses"],
                            "consumed_uses": permit["consumed_uses"],
                            "reserved_uses": permit["reserved_uses"],
                            "granted_utc": granted.get(sid)},
                        "intents": [
                            [i["intent_id"], i["attempt_id"], i.get("target"),
                             i.get("expected_old"), i.get("new_value"),
                             i["state"], i["created_utc"]] for i in fetch(
                                self.auth, "SELECT * FROM effect_intents"
                                           " WHERE sequence_id = ? ORDER BY"
                                           " created_utc, intent_id",
                                (sid,))],
                        "decisions": decisions,
                        "target_moved": moved,
                        "declined": refusal,
                        "source": self.plan_ref(
                            "orchestration_authority_bindings", b)})
        return {"waits": waits, "records": records, "effects": effects}

    def effects(self):
        """D-TF-104 (work order 5): every publication begun (the local
        canonical CAS's intents, in the order they were made), with what
        resolved it, its permit use's reservation, its sequence as it stands
        and whether its run replaced the unit it ran for."""
        observed = {}
        for e in fetch(self.auth, "SELECT payload FROM transition_journal"
                                  " WHERE payload LIKE ? ORDER BY seq",
                       ('%"effect_intent"%',)):
            p = loads(e["payload"], {}) or {}
            said = (p.get("facts") or {}).get("observation")
            if p.get("machine") == "effect_intent" and said:
                observed[p.get("subject_id")] = said
        reserved = {}
        if first(self.auth, "SELECT name FROM sqlite_master WHERE type ="
                            " 'table' AND name = 'reservations'"):
            reserved = {r["reservation_id"]: r["state"] for r in fetch(
                self.auth, "SELECT reservation_id, state FROM reservations")}
        bound = {}
        if first(self.intel, "SELECT name FROM sqlite_master WHERE type ="
                             " 'table' AND name ="
                             " 'orchestration_authority_bindings'"):
            bound = {b["sequence_id"]: b["status"] for b in fetch(
                self.intel, "SELECT sequence_id, status FROM"
                            " orchestration_authority_bindings ORDER BY"
                            " rowid")}
        out = []
        for i in fetch(self.auth, "SELECT * FROM effect_intents ORDER BY"
                                  " rowid"):
            if i.get("effect_id") != PUBLICATION_EFFECT:
                continue
            seq = first(self.auth, "SELECT * FROM sequences WHERE sequence_id"
                                   " = ?", (i["sequence_id"],)) or {}
            out.append({
                "intent_id": i["intent_id"],
                "sequence_id": i["sequence_id"],
                "attempt_id": i["attempt_id"], "target": i.get("target"),
                "expected_old": i.get("expected_old"),
                "new_value": i.get("new_value"), "state": i["state"],
                "created_utc": i["created_utc"],
                "observation": observed.get(i["intent_id"]),
                "reservation": reserved.get(i.get("reservation_id")),
                "sequence_state": seq.get("state"),
                "replaced": bound.get(i["sequence_id"]) in (
                    "FAILED", "SUPERSEDED"),
                "source": self.auth_ref("effect_intents", i)})
        return out

    def engineering(self):
        """D-TF-94 (work order 5): each ENGINEER_ELEVATED run with its
        objective's contract work in proposal order: the class, the
        Engineer cycle, the sequence and its state, the record it froze, the
        record a review reviews (its frozen review_of), the findings its
        provenance names, and for a review what its latest collected attempt
        said of itself (with the sequence's last attempt); the findings each
        review's sessions reported, with the cycle that consumed each; the
        objective's waits for authority; the proposals a budget refused since
        the run began; and the outcome the runtime recorded for the run."""
        def has(conn, table):
            return first(conn, "SELECT name FROM sqlite_master WHERE type ="
                               " 'table' AND name = ?", (table,)) is not None

        if not has(self.intel, "orchestration_runs"):
            return {"runs": []}
        runs = []
        for run in fetch(self.intel, "SELECT * FROM orchestration_runs WHERE"
                                     " mode = ? ORDER BY created_utc,"
                                     " orchestration_id",
                         (ENGINEERING_MODE,)):
            oid = run["objective_id"]
            objective = first(self.intel, "SELECT status FROM objectives"
                                          " WHERE objective_id = ?",
                              (oid,)) or {}
            work, findings = [], {}
            for p in fetch(self.intel, "SELECT * FROM proposals WHERE"
                                       " objective_id = ? AND class IN"
                                       " (?, ?, ?) AND status IN (?, ?, ?)"
                                       " ORDER BY created_utc, rowid",
                           (oid,) + ENGINEERING_CLASSES
                           + ENGINEERING_STATUSES):
                body = loads(p["body"], {}) or {}
                review_of = body.get("review_of")
                prov = body.get("provenance")
                sid = p["sequence_id"]
                seq = first(self.auth, "SELECT state, record_hash FROM"
                                       " sequences WHERE sequence_id = ?",
                            (sid,)) if sid else None
                review = None
                if p["class"] == "REQUEST_REVIEW" and sid:
                    for a in fetch(self.intel, "SELECT execution FROM"
                                               " project_assignments WHERE"
                                               " sequence_id = ? ORDER BY"
                                               " attempt_ordinal", (sid,)):
                        said = (loads(a["execution"], {}) or {}).get("review")
                        if isinstance(said, dict):
                            review = {"verdict": said.get("verdict")
                                      or "NOT_STATED",
                                      "judgment": said.get("judgment")}
                    if review is not None:
                        last = first(self.auth, "SELECT attempt_id FROM"
                                                " attempts WHERE sequence_id"
                                                " = ? ORDER BY rowid DESC"
                                                " LIMIT 1", (sid,))
                        review["attempt_id"] = last["attempt_id"] \
                            if last else None
                    findings[sid] = [
                        [f["finding_id"], f["consumed_in_cycle"]]
                        for f in fetch(self.intel, "SELECT finding_id,"
                                                   " consumed_in_cycle FROM"
                                                   " findings WHERE"
                                                   " sequence_id = ? ORDER"
                                                   " BY finding_id", (sid,))]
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
                    "source": self.plan_ref("proposals", p)})
            refused = [r["proposal_id"] for r in fetch(
                self.intel, "SELECT proposal_id FROM proposals WHERE"
                            " objective_id = ? AND status = 'REJECTED' AND"
                            " created_utc >= ? AND (note LIKE 'budget:%' OR"
                            " note LIKE ?) ORDER BY created_utc, proposal_id",
                (oid, run["created_utc"] or "", REPAIRS_SPENT_NOTE + "%"))]
            waits = [[r["proposal_id"], r["cycle_id"], r["created_utc"],
                      r["status"]] for r in fetch(
                self.intel, "SELECT proposal_id, cycle_id, created_utc,"
                            " status FROM proposals WHERE objective_id = ?"
                            " AND class = ? ORDER BY created_utc, rowid",
                (oid, ENGINEERING_WAIT))]
            meta = first(self.intel, "SELECT * FROM meta WHERE key = ?",
                         ("outcome:" + run["orchestration_id"],))
            runs.append({
                "orchestration_id": run["orchestration_id"],
                "objective_id": oid,
                "objective_status": objective.get("status"),
                "run_status": run["status"],
                "run_created_utc": run["created_utc"],
                "run_completed_utc": run.get("completed_utc"),
                "work": work, "review_findings": findings,
                "waits": waits,
                "refused_for_budget": refused,
                "recorded": stated_engineering_outcome(
                    loads(meta["value"], None)) if meta else None,
                "recorded_source": self.plan_ref("meta", meta)
                if meta else None})
        return {"runs": runs}

    def changes(self):
        """D-TF-100, D-TF-101 (work order 5): each orchestrated run with
        source changes (its contract units of a source-modifying profile,
        reviews excepted), with each change's bindings and the bindings of
        every review unit that reviews it directly, whether the standing
        objective received the run's objective, and the outcome the runtime
        recorded; every review so named and every review that comes before
        publication, with what its own result says, the candidate its
        assignment names, the revision it worked from, what its contract
        waits for and names, and whether its transcript holds the
        candidate's commit; the specialists of each change; and the scopes
        the standing objective has had with the review rule each states."""
        def has(conn, table):
            return first(conn, "SELECT name FROM sqlite_master WHERE type ="
                               " 'table' AND name = ?", (table,)) is not None

        if not has(self.intel, "orchestration_runs"):
            return {"runs": [], "reviews": [], "authors": {}, "scopes": []}
        scopes = []
        if has(self.intel, "workforce_events"):
            for e in fetch(self.intel, "SELECT facts, recorded_utc FROM"
                                       " workforce_events WHERE event_kind ="
                                       " 'standing_scope' ORDER BY event_id"):
                scope = (loads(e["facts"], {}) or {}).get("scope") or {}
                scopes.append([e["recorded_utc"], (scope.get(
                    "review") or {}).get("publication")])
        received = set(r["objective_id"] for r in fetch(
            self.intel, "SELECT objective_id FROM standing_receipts"))
        standing = first(self.intel, "SELECT value FROM meta WHERE key = ?",
                         (SU_STANDING_META,))
        if standing:
            received.add(standing["value"])
        about = {}
        for p in fetch(self.intel, "SELECT sequence_id, body FROM proposals"
                                   " WHERE class = 'REQUEST_REVIEW' AND"
                                   " status = 'ADMITTED' AND sequence_id IS"
                                   " NOT NULL ORDER BY created_utc, rowid"):
            review_of = (loads(p["body"], {}) or {}).get("review_of")
            if isinstance(review_of, dict):
                about.setdefault(p["sequence_id"], [
                    review_of.get("record_hash"),
                    bool(review_of.get("before_publication"))])
        used = set(sid for sid, entry in about.items() if entry[1])
        runs, work = [], set()
        for run in fetch(self.intel, "SELECT * FROM orchestration_runs WHERE"
                                     " mode = ? ORDER BY created_utc,"
                                     " orchestration_id", (CHANGE_MODE,)):
            rid = run["orchestration_id"]
            nodes = fetch(self.intel, "SELECT * FROM orchestration_nodes"
                                      " WHERE orchestration_id = ? ORDER BY"
                                      " created_utc, rowid", (rid,))
            edges = fetch(self.intel, "SELECT * FROM orchestration_edges"
                                      " WHERE orchestration_id = ? ORDER BY"
                                      " rowid", (rid,))
            reviewers = {}
            for rv in nodes:
                if (rv.get("organizational_role") or "").lower() != \
                        "reviewer":
                    continue
                inbound = [e for e in edges
                           if e["target_node_id"] == rv["node_id"]]
                named = [e for e in inbound
                         if e["dependency_kind"] == "REVIEW_OF"] \
                    or inbound[:1]
                for e in named:
                    reviewers.setdefault(e["source_node_id"], []).append(rv)

            def bound(node_id):
                return fetch(self.intel, "SELECT * FROM"
                                         " orchestration_authority_bindings"
                                         " WHERE node_id = ? AND sequence_id"
                                         " IS NOT NULL ORDER BY"
                                         " binding_ordinal, rowid",
                             (node_id,))
            changes = []
            for n in nodes:
                if n.get("realization_kind") != "TASK_CONTRACT" or \
                        n.get("work_profile") not in CHANGE_PROFILES or \
                        (n.get("organizational_role") or "").lower() == \
                        "reviewer":
                    continue
                mine, judged = [], []
                for b in bound(n["node_id"]):
                    seq = first(self.auth, "SELECT record_hash FROM sequences"
                                           " WHERE sequence_id = ?",
                                (b["sequence_id"],)) or {}
                    mine.append([b["sequence_id"], seq.get("record_hash"),
                                 b["binding_ordinal"], b["status"]])
                    work.add(b["sequence_id"])
                for rv in reviewers.get(n["node_id"]) or []:
                    for b in bound(rv["node_id"]):
                        judged.append([rv["node_key"], rv["status"],
                                       b["sequence_id"],
                                       b["binding_ordinal"], b["bound_utc"],
                                       b["status"]])
                        used.add(b["sequence_id"])
                changes.append({"node_id": n["node_id"],
                                "node_key": n["node_key"],
                                "status": n["status"], "bindings": mine,
                                "reviews": judged,
                                "source": self.plan_ref(
                                    "orchestration_nodes", n)})
            if not changes:
                continue
            meta = first(self.intel, "SELECT * FROM meta WHERE key = ?",
                         ("outcome:" + rid,))
            runs.append({
                "orchestration_id": rid, "objective_id": run["objective_id"],
                "run_status": run["status"],
                "run_completed_utc": run.get("completed_utc"),
                "received": run["objective_id"] in received,
                "changes": changes,
                "recorded": stated_change_outcome(
                    loads(meta["value"], None)) if meta else None,
                "recorded_source": self.plan_ref("meta", meta)
                if meta else None})
        reviews = [self.change_review(sid, about) for sid in sorted(used)]
        for r in reviews:
            for seq in fetch(self.auth, "SELECT sequence_id FROM sequences"
                                        " WHERE record_hash = ?",
                             (r["reviews_record"],)):
                work.add(seq["sequence_id"])
        authors = {}
        for sid in sorted(work):
            authors[sid] = sorted(set(a["specialist_id"] for a in fetch(
                self.intel, "SELECT specialist_id FROM project_assignments"
                            " WHERE sequence_id = ? AND status !="
                            " 'ABANDONED'", (sid,)) if a["specialist_id"]))
        return {"runs": runs, "reviews": reviews, "authors": authors,
                "scopes": scopes}

    def change_review(self, sid, about):
        """One review of a source change, from the authority's records, its
        assignment, its contract, its result and its transcript."""
        record, before = about.get(sid) or [None, False]
        seq = first(self.auth, "SELECT state, record_hash FROM sequences"
                               " WHERE sequence_id = ?", (sid,)) or {}
        att = first(self.auth, "SELECT attempt_id FROM attempts WHERE"
                               " sequence_id = ? AND state = 'VERIFIED' ORDER"
                               " BY rowid DESC LIMIT 1", (sid,))
        aid = att["attempt_id"] if att else None
        assignment = first(self.intel, "SELECT * FROM project_assignments"
                                       " WHERE attempt_id = ?", (aid,)) \
            if aid else None
        execution = loads((assignment or {}).get("execution"), {}) or {}
        named = execution.get("candidate_review")
        candidate = [named.get("sequence_id"), named.get("attempt_id"),
                     named.get("commit"), bool(named.get("published"))] \
            if isinstance(named, dict) else None
        arts = fetch(self.auth, "SELECT * FROM attempt_artifacts WHERE"
                                " attempt_id = ? ORDER BY admitted_utc,"
                                " admission_id", (aid,)) if aid else []
        result = self.store.read(arts[-1]["content_sha256"], "result") \
            if arts else None
        shown = [w for w in fetch(
            self.auth, "SELECT * FROM attempt_witnesses WHERE attempt_id = ?"
                       " ORDER BY admitted_utc, admission_id", (aid,))
            if w["witness_kind"] == "obj-13"] if aid else []
        data = readable(self.store.read(shown[-1]["content_sha256"],
                                        "transcript"))[0] if shown else None
        rec = first(self.auth, "SELECT content_address FROM records WHERE"
                               " record_hash = ?", (seq.get("record_hash"),))
        raw = self.store.read(rec["content_address"], "record") \
            if rec else None
        body = loads(raw.decode("utf-8"), {}) if raw else {}
        prompt = ((body.get("specification_inputs") or {}).get(
            "name_to_exact_byte_sha256") or {}).get("specialist_prompt")
        pdata = self.store.read(prompt, "frozen prompt") if prompt else None
        accepted = self.accepted.get(sid)
        return {
            "sequence_id": sid, "state": seq.get("state"),
            "reviews_record": record, "before_publication": before,
            "attempt_id": aid,
            "specialist_id": (assignment or {}).get("specialist_id"),
            "accepted_seq": accepted[0] if accepted else None,
            "accepted_utc": accepted[3] if accepted else None,
            "examined": single_word(_marked(result, EXAMINED_MARK),
                                    EXAMINED_WORDS) if result else None,
            "judgment": single_word(_marked(result, JUDGMENT_MARK),
                                    JUDGMENTS) if result else None,
            "source_revision": execution.get("source_revision"),
            "candidate": candidate,
            "waits_for_acceptance": any(
                e.get("edge_id") == "review-of"
                for e in body.get("predecessors") or []),
            "prompt_names_record": bool(record and pdata and
                                        record.encode("utf-8") in pdata),
            "commit_shown": None if not (candidate and candidate[2]) or
            data is None else candidate[2].encode("utf-8") in data,
            "source": self.plan_ref("project_assignments", assignment)
            if assignment else None}

    def seats(self):
        """D-TF-106 (work order 5): the Taskforce's seats; every workforce
        decision with the demonstrations it binds; and each of those
        demonstrations, and every qualifying one: whose it is and of what,
        the unit of work it is evidence of, and what the finished, examined
        reviews of exactly its record judged, oldest first."""
        def has(table):
            return first(self.intel, "SELECT name FROM sqlite_master WHERE"
                                     " type = 'table' AND name = ?",
                         (table,)) is not None

        if not (has("retention_decisions") and
                has("capability_demonstrations") and has("taskforce_seats")):
            return {"seats": [], "decisions": [], "demonstrations": []}
        said = {}
        for a in fetch(self.intel, "SELECT sequence_id, execution FROM"
                                   " project_assignments ORDER BY"
                                   " sequence_id, attempt_ordinal"):
            review = (loads(a["execution"], {}) or {}).get("review")
            if isinstance(review, dict):
                said[a["sequence_id"]] = review
        judged = {}
        for p in fetch(self.intel, "SELECT sequence_id, body FROM proposals"
                                   " WHERE class = 'REQUEST_REVIEW' AND"
                                   " sequence_id IS NOT NULL ORDER BY"
                                   " created_utc, rowid"):
            of = (loads(p["body"], {}) or {}).get("review_of")
            record = of.get("record_hash") if isinstance(of, dict) else of
            review = said.get(p["sequence_id"]) or {}
            accepted = self.accepted.get(p["sequence_id"])
            if record and accepted and review.get("verdict") == "EXAMINED" \
                    and review.get("judgment"):
                entry = [p["sequence_id"], review["judgment"], accepted[3]]
                if entry not in judged.setdefault(record, []):
                    judged[record].append(entry)
        decisions = [{
            "decision_id": c["decision_id"], "kind": c["kind"],
            "specialist_id": c["specialist_id"], "seat_id": c["seat_id"],
            "capability": c["capability"], "role": c["role"],
            "demonstration_ids": loads(c["demonstration_ids"], []) or [],
            "decided_by": c["decided_by"], "decided_utc": c["decided_utc"],
            "source": self.plan_ref("retention_decisions", c)}
            for c in fetch(self.intel, "SELECT * FROM retention_decisions"
                                       " ORDER BY decided_utc, rowid")]
        bound = {d for c in decisions for d in c["demonstration_ids"]}
        work = {a["assignment_id"]: a for a in fetch(
            self.intel, "SELECT assignment_id, orchestration_node_id,"
                        " workstream_id FROM project_assignments")}
        demonstrations = []
        for d in fetch(self.intel, "SELECT * FROM capability_demonstrations"
                                   " ORDER BY recorded_utc, rowid"):
            if d["outcome"] != "QUALIFYING" and \
                    d["demonstration_id"] not in bound:
                continue
            a = work.get(d["assignment_id"]) or {}
            unit = "node:" + a["orchestration_node_id"] \
                if a.get("orchestration_node_id") else (
                    "workstream:" + a["workstream_id"]
                    if a.get("workstream_id")
                    else "sequence:" + str(d["sequence_id"]))
            demonstrations.append({
                "demonstration_id": d["demonstration_id"],
                "specialist_id": d["specialist_id"],
                "capability": d["capability"], "role": d["role"],
                "outcome": d["outcome"], "recorded_utc": d["recorded_utc"],
                "sequence_id": d["sequence_id"],
                "attempt_id": d["attempt_id"],
                "record_hash": d["record_hash"], "unit": unit,
                "judgments": sorted(judged.get(d["record_hash"]) or [],
                                    key=lambda j: (instant_key(j[2]), j[0])),
                "source": self.plan_ref("capability_demonstrations", d)})
        return {"seats": [{
            "seat_id": s["seat_id"], "specialist_id": s["specialist_id"],
            "capability": s["capability"], "role": s["role"],
            "status": s["status"],
            "retained_since_utc": s["retained_since_utc"],
            "source": self.plan_ref("taskforce_seats", s)}
            for s in fetch(self.intel, "SELECT * FROM taskforce_seats ORDER"
                                       " BY seat_id")],
            "decisions": decisions, "demonstrations": demonstrations}

    def authority(self):
        """Work order 6 (D-TF-110 to D-TF-119): the publication authority's
        objects as written (allowances, operator authorizations with their
        entries, requests, permits, evaluations) with the permit counters
        and the publication intents they bind; each review bound to an
        obligation, with the grounding it recorded and its result's admitted
        bytes; each seat-support change, the trigger it minted and what
        stewardship decided; and every assignment placed by what it is now
        (assignment-occupancy/v1). A table a ledger does not have (one
        written before work order 6's schema 11) reads as empty."""
        present = {id(conn): {r["name"] for r in fetch(
            conn, "SELECT name FROM sqlite_master WHERE type = 'table'")}
            for conn in (self.auth, self.intel)}

        def rows(conn, sql, args=()):
            table = re.search(r"\bFROM\s+(\w+)", sql).group(1)
            if table not in present[id(conn)]:
                return []
            return [dict(r) for r in fetch(conn, sql, args)]

        def parsed(row, keys, table):
            out = dict(row)
            for k, default in keys:
                out[k] = loads(row.get(k), default)
            out["source"] = self.auth_ref(table, row)
            return out

        allowances = [parsed(r, (("root_commits", []), ("validity", {}),
                                 ("configuration", {}),
                                 ("established_by", {})),
                             "publication_allowances")
                      for r in rows(self.auth, "SELECT * FROM"
                                    " publication_allowances ORDER BY"
                                    " established_utc, allowance_id")]
        entries = {}
        for r in rows(self.auth, "SELECT * FROM"
                      " operator_authorization_entries ORDER BY entry_id"):
            entries.setdefault(r["authorization_id"], []).append(parsed(
                r, (("root_commits", []),),
                "operator_authorization_entries"))
        authorizations = [dict(parsed(r, (("operator_word", {}),),
                                      "operator_authorizations"),
                               entries=entries.get(r["authorization_id"],
                                                   []))
                          for r in rows(self.auth, "SELECT * FROM"
                                        " operator_authorizations ORDER BY"
                                        " recorded_utc, authorization_id")]
        requests = [parsed(r, (("root_commits", []), ("changed_paths", []),
                               ("review", None), ("requested_by", {})),
                           "publication_requests")
                    for r in rows(self.auth, "SELECT * FROM"
                                  " publication_requests ORDER BY"
                                  " recorded_utc, request_id")]
        def git_line(*args):
            out = git(self.repo, *args)
            return out.strip() if out is not None else None

        for q in requests:
            # What Git itself says of the requested commit.
            diff = git(self.repo, "diff", "--name-only", "--no-renames",
                       q["expected_old"], q["candidate_commit"])
            q["git"] = {
                "tree": git_line("rev-parse",
                                 q["candidate_commit"] + "^{tree}"),
                "parent": git_line("rev-parse", q["candidate_commit"] + "^"),
                "changed_paths": sorted(p.strip() for p in (diff or "")
                                        .splitlines() if p.strip())
                if diff is not None else None}
        delegations = {}
        for h in sorted({x["delegation_hash"] for x in requests}
                        | {a["delegation_hash"] for a in rows(
                            self.auth, "SELECT delegation_hash FROM"
                                       " publication_allowances")}):
            obj = first(self.auth, "SELECT content_address FROM objects"
                                   " WHERE object_hash = ?", (h,))
            data = self.store.read(obj["content_address"], "delegation") \
                if obj else None
            payload = loads(data.decode("utf-8"), {}) if data else {}
            delegations[h] = {
                "delegation_id": (payload or {}).get("delegation_id"),
                "allowed_paths": sorted(((payload or {}).get(
                    "allowed_scope") or {}).get("paths") or [])}
        permits = [parsed(r, (("derivation", {}),), "publication_permits")
                   for r in rows(self.auth, "SELECT * FROM publication_permits"
                                 " ORDER BY derived_utc, permit_id")]
        evaluations = [parsed(r, (("reasons", []),),
                              "publication_evaluations")
                       for r in rows(self.auth, "SELECT * FROM"
                                     " publication_evaluations ORDER BY"
                                     " evaluated_utc, evaluation_id")]
        counters = [dict(r, source=self.auth_ref("permit_state", r))
                    for r in rows(self.auth, "SELECT * FROM permit_state"
                                  " ORDER BY sequence_id")]
        granted = {}
        for r in rows(self.auth, "SELECT seq, payload FROM transition_journal"
                      " ORDER BY seq"):
            payload = loads(r["payload"], {}) or {}
            if payload.get("rule") == "ch2:grant-permit":
                granted.setdefault(payload.get("subject_id"),
                                   [r["seq"], payload.get("recorded_utc")])
        for c in counters:
            c["granted_seq"], c["granted_utc"] = granted.get(
                c["sequence_id"]) or [None, None]
        finished = {r["orchestration_id"]: r["completed_utc"] for r in rows(
            self.intel, "SELECT orchestration_id, completed_utc FROM"
                        " orchestration_runs")}
        outcomes = []
        for m in rows(self.intel, "SELECT key, value FROM meta WHERE key"
                      " LIKE 'outcome:%' ORDER BY key"):
            basis = ((loads(m["value"], {}) or {}).get("basis") or {})
            run = m["key"][len("outcome:"):]
            for change in ((basis.get("change_review") or {}).get("changes")
                           or []):
                if change.get("policy_result"):
                    outcomes.append({
                        "run": run,
                        "node_key": change.get("node_key"),
                        "record_hash": change.get("record_hash"),
                        "review_policy": change.get("review_policy"),
                        "state": change.get("state"),
                        "policy_result": change["policy_result"],
                        "completed_utc": finished.get(run)})
        intents = [{k: r.get(k) for k in (
            "intent_id", "sequence_id", "attempt_id", "state", "target",
            "expected_old", "new_value", "reservation_id", "created_utc")}
            for r in rows(self.auth, "SELECT * FROM effect_intents WHERE"
                          " effect_id = 'eff-local-canonical-cas' ORDER BY"
                          " rowid")]
        artifacts = {}
        for r in rows(self.auth, "SELECT attempt_id, content_sha256 FROM"
                      " attempt_artifacts ORDER BY rowid"):
            artifacts.setdefault(r["attempt_id"], []).append(
                r["content_sha256"])
        bodies = {r["sequence_id"]: loads(r["body"], {}) or {}
                  for r in rows(self.intel, "SELECT sequence_id, body FROM"
                                " proposals WHERE class = 'REQUEST_REVIEW'"
                                " AND status = 'ADMITTED' AND sequence_id IS"
                                " NOT NULL ORDER BY created_utc, rowid")}
        reviews = []
        for a in rows(self.intel, "SELECT * FROM project_assignments ORDER BY"
                      " rowid"):
            execution = loads(a["execution"], {}) or {}
            if not execution.get("review_obligation"):
                continue
            review_of = (bodies.get(a["sequence_id"]) or {}).get(
                "review_of") or {}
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
                "reviews_record": review_of.get("record_hash"),
                "proposal_obligation": review_of.get("obligation"),
                "result_addresses": artifacts.get(a["attempt_id"], []),
                "selected_utc": a.get("selected_utc"),
                "source": self.plan_ref("project_assignments", a)})
        support = [{"event_key": e["event_key"], "seat_id": e["subject_id"],
                    "facts": loads(e["facts"], {}) or {},
                    "recorded_utc": e["recorded_utc"],
                    "source": self.plan_ref("workforce_events", e)}
                   for e in rows(self.intel, "SELECT * FROM workforce_events"
                                 " WHERE event_kind = 'seat_support_changed'"
                                 " ORDER BY event_id")]
        reasoning = {r["trigger_id"]: r for r in rows(
            self.intel, "SELECT * FROM stewardship_reasoning ORDER BY"
                        " recorded_utc, rowid")}
        triggers = []
        for t in rows(self.intel, "SELECT * FROM stewardship_triggers WHERE"
                      " origin = 'support-reconciliation' ORDER BY"
                      " created_utc, rowid"):
            r = reasoning.get(t["trigger_id"]) or {}
            triggers.append({
                "trigger_id": t["trigger_id"], "kind": t["trigger_kind"],
                "status": t["status"],
                "before": t["before_demonstration_digest"],
                "after": t["after_demonstration_digest"],
                "affected_pairs": loads(t["affected_pairs"], []),
                "created_utc": t["created_utc"],
                "decisions": loads(r.get("decisions"), None),
                "application": loads(r.get("application"), None),
                "source": self.plan_ref("stewardship_triggers", t)})
        demoted = [{"seat_id": h["seat_id"], "from": h["from_status"],
                    "to": h["to_status"], "recorded_utc": h["recorded_utc"],
                    "source": self.plan_ref("seat_history", h)}
                   for h in rows(self.intel, "SELECT * FROM seat_history"
                                 " WHERE cause = 'support_below_threshold'"
                                 " ORDER BY history_id")]
        states = {r["sequence_id"]: r["state"] for r in rows(
            self.auth, "SELECT sequence_id, state FROM sequences")}
        verified = {}
        for r in rows(self.auth, "SELECT attempt_id, sequence_id FROM"
                      " attempts WHERE state = 'VERIFIED' ORDER BY rowid"):
            verified[r["sequence_id"]] = r["attempt_id"]
        binding = {}
        for b in rows(self.intel, "SELECT sequence_id, status FROM"
                      " orchestration_authority_bindings WHERE sequence_id"
                      " IS NOT NULL ORDER BY bound_utc, rowid"):
            binding[b["sequence_id"]] = b["status"]
        occupancy = []
        for a in rows(self.intel, "SELECT assignment_id, sequence_id, status,"
                      " selected_utc FROM project_assignments ORDER BY"
                      " rowid"):
            state = states.get(a["sequence_id"])
            bound = binding.get(a["sequence_id"])
            if a["status"] in ("SELECTED", "DISPATCHED", "EXECUTING"):
                place = "CURRENT_OCCUPANCY"
            elif a["status"] != "COLLECTED":
                place = "SETTLED_HISTORY"
            elif bound in ("SUPERSEDED", "FAILED"):
                place = "STRANDED_HISTORICAL"
            elif state in ("VERIFIED", "COMMITTING", "COMMITTED"):
                place = "WAITING_AUTHORITY"
            else:
                place = "SETTLED_HISTORY"
            occupancy.append({"assignment_id": a["assignment_id"],
                              "status": a["status"], "sequence_state": state,
                              "binding_status": bound, "place": place,
                              "selected_utc": a["selected_utc"]})
        # D-TF-120: what each applied retry admitted again, by the unit's
        # bindings (each names its contract).
        unit_bindings = {}
        for b in rows(self.intel, "SELECT * FROM"
                      " orchestration_authority_bindings ORDER BY node_id,"
                      " binding_ordinal"):
            unit_bindings.setdefault(b["node_id"], []).append(b)
        retries = []
        for p in rows(self.intel, "SELECT * FROM proposals WHERE class ="
                      " 'RETRY_UNIT' AND status = 'APPLIED' ORDER BY"
                      " created_utc, proposal_id"):
            effect = (loads(p["body"], {}) or {}).get("effect") or {}
            if effect.get("mode") != "new_sequence":
                continue
            mine = unit_bindings.get(p["origin_id"]) or []
            old = next((b for b in mine if b["sequence_id"] ==
                        effect.get("replaced_sequence")), None)
            new = next((b for b in mine if old is not None and
                        b["binding_ordinal"] > old["binding_ordinal"]), None)
            retries.append({
                "proposal_id": p["proposal_id"], "node_id": p["origin_id"],
                "created_utc": p["created_utc"],
                "replaced_sequence": effect.get("replaced_sequence"),
                "replaced_contract": old["contract_digest"] if old else None,
                "next_sequence": new["sequence_id"] if new else None,
                "next_contract": new["contract_digest"] if new else None,
                "source": self.plan_ref("proposals", p)})
        return {"allowances": allowances, "authorizations": authorizations,
                "requests": requests, "permits": permits,
                "evaluations": evaluations, "permit_state": counters,
                "intents": intents, "delegations": delegations,
                "verified_attempts": verified,
                "reviews": reviews, "run_policy_results": outcomes,
                "support_changes": support, "support_triggers": triggers,
                "support_demotions": demoted, "occupancy": occupancy,
                "retries": retries}

    def self_update(self):
        """D-TF-96, D-TF-97 (work order 5): the standing engineering
        objective and its recorded scope; every scope it has had; its
        receipts; every decided candidate with what the admission rule reads
        of it; every standing grant with its sequence's permit and intents;
        every self-update event with what followed it; and each received
        objective's lifecycle and recorded fulfillments. And (D-TF-102) the
        paths each granted commit changes, as Git has them."""
        def has(conn, table):
            return first(conn, "SELECT name FROM sqlite_master WHERE type ="
                               " 'table' AND name = ?", (table,)) is not None

        def events(kinds):
            if not has(self.intel, "workforce_events"):
                return []
            marks = ",".join("?" for _ in kinds)
            return [{"event_key": e["event_key"], "kind": e["event_kind"],
                     "subject_id": e["subject_id"],
                     "recorded_utc": e["recorded_utc"],
                     "facts": loads(e["facts"], None),
                     "source": self.plan_ref("workforce_events", e)}
                    for e in fetch(self.intel, "SELECT * FROM"
                                               " workforce_events WHERE"
                                               " event_kind IN (%s) ORDER BY"
                                               " event_id" % marks,
                                   tuple(kinds))]

        meta = {}
        if has(self.intel, "meta"):
            for key in (SU_STANDING_META, SU_SCOPE_META):
                meta[key] = first(self.intel, "SELECT * FROM meta WHERE key"
                                              " = ?", (key,))
        standing = None
        if meta.get(SU_STANDING_META):
            row = first(self.intel, "SELECT objective_id, status FROM"
                                    " objectives WHERE objective_id = ?",
                        (meta[SU_STANDING_META]["value"],))
            standing = {"objective_id": meta[SU_STANDING_META]["value"],
                        "status": (row or {}).get("status")}
        scope = None
        if meta.get(SU_SCOPE_META):
            value = loads(meta[SU_SCOPE_META]["value"], None)
            scope = {"scope": value,
                     "scope_sha256": address_of(canonical(value).encode(
                         "utf-8")) if value is not None else None,
                     "source": self.plan_ref("meta", meta[SU_SCOPE_META])}
        receipts = []
        if has(self.intel, "standing_receipts"):
            for r in fetch(self.intel, "SELECT * FROM standing_receipts ORDER"
                                       " BY created_utc, receipt_id"):
                receipts.append({
                    "receipt_id": r["receipt_id"],
                    "standing_objective_id": r["standing_objective_id"],
                    "candidate_id": r["candidate_id"],
                    "objective_id": r["objective_id"],
                    "finding_ids": loads(r["finding_ids"], []) or [],
                    "component": r["component"], "rule": r["rule"],
                    "scope_sha256": r["scope_sha256"],
                    "created_utc": r["created_utc"],
                    "source": self.plan_ref("standing_receipts", r)})
        classes = {}
        if has(self.intel, "findings"):
            classes = {f["finding_id"]: f["finding_class"] for f in fetch(
                self.intel, "SELECT finding_id, finding_class FROM findings")}
        decided = []
        if has(self.intel, "objective_candidates"):
            for c in fetch(self.intel, "SELECT * FROM objective_candidates"
                                       " WHERE status != 'PROPOSED' ORDER BY"
                                       " decided_utc, candidate_id"):
                found = loads(c["finding_ids"], []) or []
                decided.append({
                    "candidate_id": c["candidate_id"], "status": c["status"],
                    "objective_id": c["objective_id"],
                    "created_by_role": c["created_by_role"],
                    "proposed_realization": c["proposed_realization"],
                    "component": (loads(c["target"], {}) or {}).get(
                        "component") or "",
                    "finding_classes": sorted(set(
                        classes.get(f) or "" for f in found)),
                    "decided_utc": c["decided_utc"]})
        granted = {}
        for e in fetch(self.auth, "SELECT seq, payload, appended_utc FROM"
                                  " transition_journal ORDER BY seq"):
            p = loads(e["payload"], {}) or {}
            if p.get("machine") == "standing_permit_state" and \
                    p.get("rule") == "ch2:grant-permit":
                granted.setdefault(p.get("subject_id"),
                                   [e["seq"], e["appended_utc"]])
        grants = []
        repositories = [(((scope or {}).get("scope") or {}).get(
            "repository") or {}).get("path"), self.repo]
        for e in events(("standing_permit",)):
            sid = e["subject_id"]
            origin = first(self.intel, "SELECT objective_id FROM proposals"
                                       " WHERE sequence_id = ? AND status ="
                                       " 'ADMITTED' ORDER BY created_utc"
                                       " LIMIT 1", (sid,))
            permit = first(self.auth, "SELECT * FROM permit_state WHERE"
                                      " sequence_id = ?", (sid,))
            grants.append(dict(e, sequence_id=sid,
                               changes=paths_changed(
                                   repositories,
                                   (e["facts"] or {}).get("expected_old"),
                                   (e["facts"] or {}).get("new_value")),
                               origin_objective_id=(origin or {}).get(
                                   "objective_id"),
                               permit=None if permit is None else {
                                   "permitted_uses": permit["permitted_uses"],
                                   "consumed_uses": permit["consumed_uses"],
                                   "reserved_uses": permit["reserved_uses"],
                                   "granted_seq": (granted.get(sid) or [
                                       None, None])[0],
                                   "granted_utc": (granted.get(sid) or [
                                       None, None])[1]},
                               intents=[
                                   [i["intent_id"], i["attempt_id"],
                                    i.get("target"), i.get("expected_old"),
                                    i.get("new_value"), i["state"],
                                    i["created_utc"]] for i in fetch(
                                       self.auth, "SELECT * FROM"
                                                  " effect_intents WHERE"
                                                  " sequence_id = ? ORDER BY"
                                                  " created_utc, intent_id",
                                       (sid,))]))
        received = []
        for oid in sorted(set(r["objective_id"] for r in receipts)):
            o = first(self.intel, "SELECT objective_id, status, completed_utc"
                                  " FROM objectives WHERE objective_id = ?",
                      (oid,)) or {}
            outcomes = []
            for run in fetch(self.intel, "SELECT orchestration_id,"
                                         " completed_utc FROM"
                                         " orchestration_runs WHERE"
                                         " objective_id = ? AND status ="
                                         " 'COMPLETED' ORDER BY"
                                         " completed_utc, orchestration_id",
                             (oid,)):
                m = first(self.intel, "SELECT value FROM meta WHERE key = ?",
                          ("outcome:" + run["orchestration_id"],))
                outcome = loads((m or {}).get("value"), None) or {}
                outcomes.append([run["orchestration_id"],
                                 outcome.get("fulfillment"),
                                 run["completed_utc"]])
            received.append({"objective_id": oid,
                             "status": o.get("status"),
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

    def research(self):
        """Work order 7: the Research Fabric's records as written (budgets,
        questions, units with their nodes and sequences, catalogs,
        snapshots with their copies as they are on disk now, profiles,
        launches with the attempt, session and assignment each names,
        packets with their grounding, corroboration views, consumption
        records with whether the reasoning record they name exists) and
        any CODEAPI terminal a research attempt held. A table the plan
        store does not have (one written before work order 7) reads as
        empty."""
        names = {id(conn): {r["name"] for r in fetch(
            conn, "SELECT name FROM sqlite_master WHERE type = 'table'")}
            for conn in (self.auth, self.intel)}

        def rows(conn, sql, args=()):
            table = re.search(r"\bFROM\s+(\w+)", sql).group(1)
            if table not in names[id(conn)]:
                return []
            return [dict(r) for r in fetch(conn, sql, args)]

        def parsed(row, keys, table):
            out = dict(row)
            for k, default in keys:
                value = loads(row.get(k), default)
                out[k] = default if value is None else value
            out["source"] = self.plan_ref(table, row)
            return out

        questions = [parsed(r, (("payload", {}), ("request", {})),
                            "research_questions")
                     for r in rows(self.intel, "SELECT * FROM"
                                   " research_questions ORDER BY rowid")]
        budgets = [parsed(r, (("payload", {}),), "research_budgets")
                   for r in rows(self.intel, "SELECT * FROM research_budgets"
                                 " ORDER BY rowid")]
        units = []
        for r in rows(self.intel, "SELECT * FROM research_units ORDER BY"
                                  " rowid"):
            node = first(self.intel, "SELECT status, capability,"
                                     " organizational_role, work_profile,"
                                     " realization_kind FROM"
                                     " orchestration_nodes WHERE node_id = ?",
                         (r["node_id"],))
            seqs = [b["sequence_id"] for b in rows(
                self.intel, "SELECT sequence_id FROM"
                            " orchestration_authority_bindings WHERE"
                            " node_id = ? ORDER BY binding_ordinal, rowid",
                (r["node_id"],)) if b["sequence_id"]]
            units.append(dict(r, node=dict(node) if node else None,
                              sequences=seqs,
                              source=self.plan_ref("research_units", r)))
        catalogs = [parsed(r, (("payload", {}),), "research_catalogs")
                    for r in rows(self.intel, "SELECT * FROM"
                                  " research_catalogs ORDER BY rowid")]
        snapshots = []
        for r in rows(self.intel, "SELECT * FROM research_snapshots ORDER BY"
                                  " rowid"):
            out = parsed(r, (("payload", {}),), "research_snapshots")
            now = []
            for c in out["payload"].get("copies") or []:
                path = c.get("path")
                ok = bool(path) and os.path.isfile(path)
                now.append({"database": c.get("database"), "exists": ok,
                            "sha256": file_sha256(path) if ok else None})
            out["copies_now"] = now
            snapshots.append(out)
        profiles = [parsed(r, (("payload", {}),), "research_profiles")
                    for r in rows(self.intel, "SELECT * FROM"
                                  " research_profiles ORDER BY rowid")]
        launches = []
        for r in rows(self.intel, "SELECT * FROM research_launches ORDER BY"
                                  " rowid"):
            out = parsed(r, (("staged", {}),), "research_launches")
            att = first(self.auth, "SELECT sequence_id, state FROM attempts"
                                   " WHERE attempt_id = ?",
                        (r["attempt_id"],))
            call = first(self.auth, "SELECT call_id, native_session_id FROM"
                                    " attempt_calls WHERE attempt_id = ?",
                         (r["attempt_id"],))
            asg = first(self.intel, "SELECT assignment_id, sequence_id,"
                                    " specialist_id, call_id, execution FROM"
                                    " project_assignments WHERE"
                                    " assignment_id = ?",
                        (r["assignment_id"],)) if r["assignment_id"] else None
            sp = first(self.intel, "SELECT handle, route, offers FROM"
                                   " specialists WHERE specialist_id = ?",
                       (asg["specialist_id"],)) if asg else None
            asg = dict(asg) if asg else None
            execution = loads(asg.pop("execution"), {}) if asg else None
            out["attempt"] = dict(att) if att else None
            out["call"] = dict(call) if call else None
            out["assignment"] = asg
            out["source_revision"] = (execution or {}).get("source_revision")
            out["specialist"] = {"handle": sp["handle"],
                                 "route": loads(sp["route"], {}) or {},
                                 "offers": loads(sp["offers"], []) or []} \
                if sp else None
            launches.append(out)
        packets = [parsed(r, (("payload", {}), ("grounding", []),
                              ("telemetry", {})), "review_packets")
                   for r in rows(self.intel, "SELECT * FROM review_packets"
                                 " ORDER BY rowid")]
        views = [parsed(r, (("payload", {}), ("packet_ids", [])),
                        "corroboration_views")
                 for r in rows(self.intel, "SELECT * FROM corroboration_views"
                               " ORDER BY rowid")]
        consumption = []
        for r in rows(self.intel, "SELECT * FROM research_consumption ORDER"
                                  " BY rowid"):
            out = parsed(r, (("packet_ids", []),), "research_consumption")
            kind, _sep, digest_ = str(r["reasoning_record"]).partition(":")
            if kind == "orchestration":
                found = first(self.intel, "SELECT 1 FROM"
                                          " orchestration_reasoning WHERE"
                                          " input_digest = ?", (digest_,))
            elif kind == "assessment":
                found = first(self.intel, "SELECT 1 FROM meta WHERE key = ?",
                              (r["reasoning_record"],))
            else:
                found = None
            out["record_found"] = found is not None
            consumption.append(out)
        research_attempts = {x["attempt_id"] for x in launches}
        terminals = [{"port": t["port"], "terminal_id": t["terminal_id"],
                      "holder_attempt": t["holder_attempt"],
                      "lent_utc": t["lent_utc"]}
                     for t in rows(self.intel, "SELECT * FROM"
                                   " codeapi_terminals ORDER BY port,"
                                   " terminal_id")
                     if t["holder_attempt"] in research_attempts]
        return {"questions": questions, "budgets": budgets, "units": units,
                "catalogs": catalogs, "snapshots": snapshots,
                "profiles": profiles, "launches": launches,
                "packets": packets, "views": views,
                "consumption": consumption, "terminals": terminals}

    def mail(self):
        """D-TF-82: the organization's mail as the plan store records it.
        Each message with its events, whether its body hashes to its
        content sha256 and its id to its own digest; the sessions the
        mailboxes belong to; each delivery into a session's inbox with the
        staged bytes read again from the store; each outbox file collected,
        read again; the forwards, the actions, the notices with their
        intervals, and the roles' reasoning records, read again. A message a
        session's record says it read carries what its transcript shows, in
        the bytes the record names; a message its session answered, what
        its transcript showed when the answer was collected (D-TF-83)."""
        sessions = {}
        for r in fetch(self.intel,
                       "SELECT pa.attempt_id, pa.assignment_id,"
                       " pa.sequence_id, pa.objective_id, pa.capability,"
                       " pa.role, pa.selected_utc, b.node_id,"
                       " n.orchestration_id FROM project_assignments pa LEFT"
                       " JOIN orchestration_authority_bindings b ON"
                       " b.sequence_id = pa.sequence_id LEFT JOIN"
                       " orchestration_nodes n ON n.node_id = b.node_id"
                       " WHERE pa.attempt_id IS NOT NULL ORDER BY"
                       " pa.selected_utc, pa.assignment_id"):
            sessions.setdefault(r["attempt_id"], r)
        runs = {r["orchestration_id"]: r["objective_id"] for r in fetch(
            self.intel, "SELECT orchestration_id, objective_id FROM"
                        " orchestration_runs")}
        transcripts, corpora = {}, {}

        def witness_of(attempt_id):
            """(address, bytes) of a session's last admitted transcript."""
            if attempt_id not in transcripts:
                rows = fetch(self.auth, "SELECT content_sha256 FROM"
                                        " attempt_witnesses WHERE attempt_id"
                                        " = ? AND witness_kind = 'obj-13'"
                                        " ORDER BY admitted_utc,"
                                        " admission_id", (attempt_id,))
                address = rows[-1]["content_sha256"] if rows else None
                data = self.store.read(address, "transcript") \
                    if address else None
                transcripts[attempt_id] = (normal_address(address)
                                           if address else None, data)
            return transcripts[attempt_id]

        def corpus_of(attempt_id, length=None):
            """The text of that transcript, or of its first ``length``
            bytes."""
            if (attempt_id, length) not in corpora:
                data = witness_of(attempt_id)[1]
                if data is not None and length is not None:
                    data = data[:length]
                corpora[(attempt_id, length)] = mail_corpus(data)
            return corpora[(attempt_id, length)]

        messages = []
        for r in fetch(self.intel, "SELECT * FROM mail_messages ORDER BY"
                                   " mailbox, ordinal"):
            events = [[e["status"], e["recorded_utc"], e["actor"],
                       loads(e["evidence"], None)]
                      for e in fetch(self.intel, "SELECT * FROM mail_events"
                                                 " WHERE message_id = ? ORDER"
                                                 " BY event_id",
                                     (r["message_id"],))]
            body = r["body"] or ""
            read = answered = None
            kind, _sep, ident = str(r["mailbox"]).partition("@")
            if kind == "SESSION" and any(e[0] == "OBSERVED_READ"
                                         for e in events):
                ev = next(e for e in events if e[0] == "OBSERVED_READ")[3]
                pre = ev.get("transcript_prefix") \
                    if isinstance(ev, dict) else None
                address, data = witness_of(ident)
                prefix = None
                if isinstance(pre, dict):
                    # D-TF-83: the bytes the read was observed in, with
                    # which the session's admitted transcript must begin.
                    n = pre.get("bytes")
                    holds = data is not None and isinstance(n, int) and \
                        0 <= n <= len(data) and address_of(data[:n]) == \
                        normal_address(pre.get("sha256"))
                    prefix = {"bytes": n, "sha256": pre.get("sha256"),
                              "holds": holds}
                    corpus = corpus_of(ident, n) if holds else None
                else:
                    corpus = corpus_of(ident)
                seen, total = mail_lines_seen(body, corpus)
                read = {"transcript": address, "prefix": prefix,
                        "id_seen": corpus is not None and
                        r["message_id"] in corpus,
                        "lines_seen": seen, "lines_total": total}
            responded = next((e for e in events if e[0] == "RESPONDED"),
                             None)
            if kind == "SESSION" and responded is not None:
                # D-TF-83: what the session's transcript showed of it when
                # its answer was collected and disposed of it.
                address, data = witness_of(ident)
                part = mail_until(data, responded[1])
                corpus = corpus_of(ident, len(part)) \
                    if part is not None else None
                seen, total = mail_lines_seen(body, corpus)
                answered = {"reply": responded[3].get("reply")
                            if isinstance(responded[3], dict) else None,
                            "until": responded[1], "transcript": address,
                            "bytes": None if part is None else len(part),
                            "id_seen": corpus is not None and
                            r["message_id"] in corpus,
                            "lines_seen": seen, "lines_total": total}
            messages.append({
                "message_id": r["message_id"], "mailbox": r["mailbox"],
                "ordinal": r["ordinal"],
                "previous_message_id": r["previous_message_id"],
                "sender": r["sender"], "recipient": r["recipient"],
                "kind": r["kind"], "scope": r["scope"],
                "notice_id": r["notice_id"], "in_reply_to": r["in_reply_to"],
                "forward_of": r.get("forward_of"),
                "body_sha256": r["body_sha256"],
                "body_holds": address_of(body.encode("utf-8")) ==
                r["body_sha256"],
                "id_holds": mail_message_id(r) == r["message_id"],
                "objective_id": r["objective_id"],
                "orchestration_id": r["orchestration_id"],
                "requires_response": bool(r.get("requires_response")),
                "created_utc": r["created_utc"], "status": r["status"],
                "sender_binding": loads(r.get("sender_binding"), None),
                "origin": loads(r.get("origin"), None),
                "events": events, "read": read, "answered_read": answered,
                "source": self.plan_ref("mail_messages", r)})
        deliveries = []
        for r in fetch(self.intel, "SELECT * FROM mail_deliveries ORDER BY"
                                   " staged_utc, delivery_id"):
            data = self.store.read(r["address"], "mail delivery") \
                if r["address"] else None
            index = self.store.read(r["index_address"], "mail inbox index") \
                if r["index_address"] else None
            shown = loads(data.decode("utf-8", "replace"), {}) \
                if data is not None else {}
            listed = loads(index.decode("utf-8", "replace"), {}) \
                if index is not None else {}
            shown = shown if isinstance(shown, dict) else {}
            listed = listed if isinstance(listed, dict) else {}
            deliveries.append({
                "delivery_id": r["delivery_id"],
                "message_id": r["message_id"], "attempt_id": r["attempt_id"],
                "call_id": r["call_id"], "mode": r["mode"],
                "file_name": r["file_name"],
                "delivery_sha256": r["delivery_sha256"],
                "bytes_hold": data is not None and address_of(data) ==
                r["delivery_sha256"],
                "file_message_id": shown.get("message_id"),
                "file_body_sha256": address_of(shown["body"].encode(
                    "utf-8")) if isinstance(shown.get("body"), str) else None,
                "index_sha256": r["index_sha256"],
                "index_holds": index is not None and address_of(index) ==
                r["index_sha256"],
                "index_lists": [r["message_id"], r["delivery_sha256"]] in [
                    [m.get("message_id"), m.get("sha256")]
                    for m in listed.get("messages") or []
                    if isinstance(m, dict)],
                "staged_utc": r["staged_utc"],
                "delivered_utc": r["delivered_utc"],
                "source": self.plan_ref("mail_deliveries", r)})
        collections = []
        for r in fetch(self.intel, "SELECT * FROM mail_collections ORDER BY"
                                   " collected_utc, collection_id"):
            data = self.store.read(r["address"], "mail outbox file") \
                if r["address"] else None
            sent = loads(data.decode("utf-8-sig", "replace"), {}) \
                if data is not None else {}
            sent = sent if isinstance(sent, dict) else {}
            collections.append({
                "collection_id": r["collection_id"],
                "attempt_id": r["attempt_id"], "call_id": r["call_id"],
                "file_name": r["file_name"], "file_sha256": r["file_sha256"],
                "bytes_hold": data is not None and address_of(data) ==
                r["file_sha256"],
                "file_body_sha256": address_of(sent["body"].encode("utf-8"))
                if isinstance(sent.get("body"), str) else None,
                "verdict": r["verdict"], "reason": r["reason"],
                "message_id": r["message_id"],
                "collected_utc": r["collected_utc"],
                "source": self.plan_ref("mail_collections", r)})
        forwards = [dict({k: r[k] for k in (
            "forward_id", "original_message_id", "original_sender",
            "original_recipient", "original_body_sha256", "forwarded_by",
            "destination", "reason", "forward_message_id", "reasoning_id",
            "created_utc")}, source=self.plan_ref("mail_forwards", r))
            for r in fetch(self.intel, "SELECT * FROM mail_forwards ORDER BY"
                                       " created_utc, forward_id")]
        actions = [dict({k: r[k] for k in (
            "action_id", "message_id", "mailbox", "actor", "reasoning_id",
            "action", "outgoing_message_id", "content_sha256", "recipient",
            "reason", "created_utc")}, effect=loads(r["effect"], None),
            source=self.plan_ref("mail_actions", r))
            for r in fetch(self.intel, "SELECT * FROM mail_actions ORDER BY"
                                       " created_utc, action_id")]
        notices = []
        for r in fetch(self.intel, "SELECT * FROM mail_notices ORDER BY"
                                   " created_utc, notice_id"):
            notices.append(dict({k: r[k] for k in (
                "notice_id", "sender", "scope", "target", "objective_id",
                "orchestration_id", "body_sha256", "created_utc",
                "expires_utc", "closed_utc", "closed_status")},
                intervals=[[i["start_utc"], i["end_utc"], i["kind"]]
                           for i in fetch(self.intel,
                                          "SELECT * FROM mail_notice_intervals"
                                          " WHERE notice_id = ? ORDER BY"
                                          " start_utc", (r["notice_id"],))],
                source=self.plan_ref("mail_notices", r)))
        reasoning = []
        for r in fetch(self.intel, "SELECT * FROM mail_reasoning ORDER BY"
                                   " recorded_utc, reasoning_id"):
            data = self.store.read(r["address"], "mail reasoning")
            record = loads(data.decode("utf-8", "replace"), {}) \
                if data is not None else {}
            record = record if isinstance(record, dict) else {}
            reasoning.append({
                "reasoning_id": r["reasoning_id"],
                "input_digest": r["input_digest"], "role": r["role"],
                "mailbox": r["mailbox"], "address": r["address"],
                "message_ids": loads(r["message_ids"], []),
                "record_present": data is not None,
                "record_names": [[m.get("message_id"), m.get("body_sha256")]
                                 for m in record.get("messages") or []
                                 if isinstance(m, dict)],
                "recorded_utc": r["recorded_utc"],
                "source": self.plan_ref("mail_reasoning", r)})
        return {"messages": messages, "deliveries": deliveries,
                "collections": collections, "forwards": forwards,
                "actions": actions, "notices": notices,
                "reasoning": reasoning,
                "sessions": [{"attempt_id": a, "assignment_id":
                              s["assignment_id"], "sequence_id":
                              s["sequence_id"], "objective_id":
                              s["objective_id"], "orchestration_id":
                              s["orchestration_id"], "node_id": s["node_id"],
                              "capability": s["capability"], "role":
                              s["role"], "selected_utc": s["selected_utc"]}
                             for a, s in sorted(sessions.items())
                             if messages],
                "runs": [[k, runs[k]] for k in sorted(runs)] if messages
                else []}

    def findings(self, sequence_id):
        out = []
        for f in fetch(self.intel, "SELECT * FROM findings WHERE sequence_id"
                                   " = ? ORDER BY admitted_utc, finding_id",
                       (sequence_id,)):
            words = "\n".join(str(f.get(k) or "") for k in (
                "statement", "suggested_follow_up", "affected_component"))
            out.append({"finding_id": f["finding_id"],
                        "finding_class": f["finding_class"],
                        "significance": f["significance"],
                        "admitted_utc": f["admitted_utc"],
                        "tokens": tokens_in(words),
                        "phrases": {ph: ph in words
                                    for ph in self.marks["phrases"]},
                        "source": self.plan_ref("findings", f)})
        return out

    # -- reasoning -------------------------------------------------------
    def reasoning(self):
        proposals = {p["proposal_id"]: p for p in fetch(
            self.intel, "SELECT proposal_id, cycle_id FROM proposals")}
        cycles = []
        for r in fetch(self.intel, "SELECT * FROM cycle_reasoning ORDER BY"
                                   " cycle_id"):
            listed = loads(r["proposals"], [])
            ids = sorted({p if isinstance(p, str) else p.get("proposal_id")
                          for p in listed if (isinstance(p, str) and p) or (
                              isinstance(p, dict) and p.get("proposal_id"))}) \
                if isinstance(listed, list) else []
            cycles.append({
                "cycle_id": r["cycle_id"], "policy_id": r["policy_id"],
                "input_digest": r["input_digest"],
                "recorded_utc": r["recorded_utc"],
                "proposals_listed": len(listed)
                if isinstance(listed, list) else None,
                "proposal_ids": ids,
                "proposal_ids_known": [i for i in ids if i in proposals],
                "source": self.plan_ref("cycle_reasoning", r)})
        orch = []
        for r in fetch(self.intel, "SELECT * FROM orchestration_reasoning"
                                   " ORDER BY orchestration_cycle_id"):
            decisions = loads(r["decisions"], [])
            applied = loads(r["application_results"], None)
            orch.append({
                "orchestration_cycle_id": r["orchestration_cycle_id"],
                "policy_id": r["policy_id"],
                "input_digest": r["input_digest"],
                "recorded_utc": r["recorded_utc"],
                "decisions": len(decisions)
                if isinstance(decisions, list) else None,
                "decision_classes": sorted(
                    str(d.get("class")) for d in decisions
                    if isinstance(d, dict))
                if isinstance(decisions, list) else None,
                "applied": len(applied) if isinstance(applied, list)
                else None,
                "applied_classes": sorted(
                    str(a.get("class")) for a in applied
                    if isinstance(a, dict) and a.get("class"))
                if isinstance(applied, list) else None,
                "applied_proposals": sorted(
                    a["proposal_id"] for a in applied
                    if isinstance(a, dict) and a.get("proposal_id"))
                if isinstance(applied, list) else None,
                "malformed": len([
                    d for d in decisions
                    if isinstance(d, dict) and d.get("malformed")])
                if isinstance(decisions, list) else None,
                "malformed_refused": len([
                    a for a in applied
                    if isinstance(a, dict) and a.get("malformed")
                    and a.get("status") == "REFUSED" and a.get("reason")])
                if isinstance(applied, list) else None,
                "source": self.plan_ref("orchestration_reasoning", r)})
        for o in orch:
            o["applied_proposals_known"] = [
                p for p in o["applied_proposals"] or [] if p in proposals]
        coord = [{"decision_id": r["decision_id"],
                  "objective_id": r["objective_id"],
                  "elevation_mode": r["elevation_mode"],
                  "created_utc": r["created_utc"],
                  "source": self.plan_ref("coordinator_decisions", r)}
                 for r in fetch(self.intel, "SELECT * FROM"
                                            " coordinator_decisions ORDER BY"
                                            " created_utc, decision_id")]
        steward = [{"key": {k: r.get(k) for k in self.rows.key_columns(
                        "intelligence.db", "stewardship_reasoning")},
                    "source": self.plan_ref("stewardship_reasoning", r)}
                   for r in fetch(self.intel, "SELECT * FROM"
                                              " stewardship_reasoning")]
        return {"cycle_reasoning": cycles, "orchestration_reasoning": orch,
                "coordinator_decisions": coord,
                "stewardship_reasoning": steward}

    # -- objective realization (work order 2026-12-02) ------------------
    def realization(self):
        """What the realization readings rest on, as the plan store records
        it (OBJECTIVE_REALIZATION to OBJECTIVE_RELATION):
        - each objective's declared realization and constraint list;
        - each Coordinator decision with the exact input it recorded and
          whether that input hashes to the decision's digest;
        - the admission findings; the runs;
        - every engineering binding of an ENGINEER_REASONING node (the design
          request), its node and outputs;
        - the planning cycles they name, with their recorded proposals
          hashed as the runtime hashes them;
        - the constraint identities each cycle planned from;
        - the Engineer's unit assessments;
        - the proposals of routed objectives (each contract's execution-
          identity keys and, for a unit, its adopted assessments);
        - the Delegator's reasoning objectives;
        - every finding with its owner and stimuli, and the bindings and
          proposals its route is read from;
        - the objective candidates, their relations, and the outcomes of
          the runs of related objectives."""
        intel = self.intel

        def ref_or_none(table, row):
            return self.plan_ref(table, row) if row else None

        objectives = []
        for o in fetch(intel, "SELECT * FROM objectives ORDER BY"
                              " objective_id"):
            constraints = loads(o.get("constraints"), []) or []
            objectives.append({
                "objective_id": o["objective_id"],
                "realization": o.get("realization"),
                "constraints": constraints,
                "constraints_sha256": address_of(
                    canonical(constraints).encode("utf-8")),
                "text_sha256": address_of((o["text"] or "").encode("utf-8")),
                "authored_by": o["authored_by"], "status": o["status"],
                # D-TF-95: a recurrence is read against the completion.
                "completed_utc": o.get("completed_utc"),
                "source": self.plan_ref("objectives", o)})
        inputs = {}
        held = []
        for r in fetch(intel, "SELECT * FROM coordinator_inputs ORDER BY"
                              " recorded_utc, input_id"):
            entry = {"input_id": r["input_id"],
                     "objective_id": r["objective_id"],
                     "input_digest": r["input_digest"],
                     "input": loads(r["input_json"], None),
                     "input_sha256": hashlib.sha256(
                         (r["input_json"] or "").encode("utf-8")).hexdigest(),
                     "context": loads(r["context_json"], None),
                     "recorded_utc": r["recorded_utc"],
                     "source": self.plan_ref("coordinator_inputs", r)}
            if r.get("decision_id"):
                inputs[r["decision_id"]] = entry
            else:
                held.append(entry)
        decisions = []
        for d in fetch(intel, "SELECT * FROM coordinator_decisions ORDER BY"
                              " created_utc, decision_id"):
            got = inputs.get(d["decision_id"])
            decisions.append({
                "decision_id": d["decision_id"],
                "objective_id": d["objective_id"],
                "policy_id": d["policy_id"],
                "elevation_mode": d["elevation_mode"],
                "input_digest": d["input_digest"],
                "created_utc": d["created_utc"],
                "input": got,
                "source": self.plan_ref("coordinator_decisions", d)})
        admission = [{"admission_finding_id": a["admission_finding_id"],
                      "objective_id": a["objective_id"],
                      "decision_id": a["decision_id"], "kind": a["kind"],
                      "consequence": a["consequence"],
                      "input_digest": a["input_digest"],
                      "recorded_utc": a["recorded_utc"],
                      "source": self.plan_ref("admission_findings", a)}
                     for a in fetch(intel, "SELECT * FROM admission_findings"
                                           " ORDER BY recorded_utc,"
                                           " admission_finding_id")]
        runs = [{"orchestration_id": r["orchestration_id"],
                 "objective_id": r["objective_id"], "mode": r["mode"],
                 "status": r["status"], "created_utc": r["created_utc"],
                 "completed_utc": r.get("completed_utc"),
                 "coordinator_decision_id": r["coordinator_decision_id"],
                 "source": self.plan_ref("orchestration_runs", r)}
                for r in fetch(intel, "SELECT * FROM orchestration_runs ORDER"
                                      " BY created_utc, orchestration_id")]
        run_objective = {r["orchestration_id"]: r["objective_id"]
                         for r in runs}
        requests = []
        cycle_ids = set()
        for b in fetch(intel, "SELECT b.* FROM"
                              " orchestration_engineering_bindings b JOIN"
                              " orchestration_nodes n ON n.node_id ="
                              " b.node_id WHERE n.realization_kind ="
                              " 'ENGINEER_REASONING' ORDER BY b.created_utc,"
                              " b.engineering_request_id"):
            node = first(intel, "SELECT * FROM orchestration_nodes WHERE"
                                " node_id = ?", (b["node_id"],)) or {}
            context = loads(b.get("resource_context"), {}) or {}
            decision = b.get("engineering_decision_id")
            if decision and str(decision).startswith("cycle:"):
                cycle_ids.add(int(str(decision).split(":", 1)[1]))
            requests.append({
                "request_id": b["engineering_request_id"],
                "node_id": b["node_id"],
                "orchestration_id": b["orchestration_id"],
                "objective_id": run_objective.get(b["orchestration_id"]),
                "shape": b.get("required_decision_shape"),
                "constraints": loads(b.get("constraints"), []) or [],
                "constraints_sha256": context.get("constraints_sha256"),
                "realization": context.get("realization"),
                "decision_id": decision,
                "content_sha256": b.get("content_sha256"),
                "adopted_utc": b.get("adopted_utc"),
                "created_utc": b["created_utc"],
                "node_status": node.get("status"),
                "outputs": [[o["output_kind"], o["engineering_decision_id"],
                             o["content_sha256"]] for o in fetch(
                    intel, "SELECT * FROM orchestration_node_outputs WHERE"
                           " node_id = ? ORDER BY accepted_utc, output_id",
                    (b["node_id"],))],
                "source": self.plan_ref("orchestration_engineering_bindings",
                                        b)})
        planning = []
        for p in fetch(intel, "SELECT * FROM planning_design_inputs ORDER BY"
                              " cycle_id, objective_id"):
            cycle_ids.add(p["cycle_id"])
            planning.append({
                "cycle_id": p["cycle_id"], "objective_id": p["objective_id"],
                "realization": p["realization"],
                "constraints": loads(p["constraints_json"], []) or [],
                "constraints_sha256": p["constraints_sha256"],
                "design_request_id": p["design_request_id"],
                "recorded_utc": p["recorded_utc"],
                "source": self.plan_ref("planning_design_inputs", p)})
        assessments = []
        for u in fetch(intel, "SELECT * FROM engineering_unit_assessments"
                              " ORDER BY cycle_id, unit_id"):
            cycle_ids.add(u["cycle_id"])
            prop = first(intel, "SELECT sequence_id FROM proposals WHERE"
                                " proposal_id = ?", (u["proposal_id"],)) \
                if u.get("proposal_id") else None
            assessments.append({
                "unit_id": u["unit_id"], "cycle_id": u["cycle_id"],
                "objective_id": u["objective_id"],
                "orchestration_id": u["orchestration_id"],
                "proposal_class": u["proposal_class"],
                "part_id": u["part_id"], "verdict": u["verdict"],
                "seeded_guidance_sha256": u["seeded_guidance_sha256"],
                "proposal_id": u["proposal_id"],
                "proposal_status": u["proposal_status"],
                "sequence_id": (prop or {}).get("sequence_id"),
                "recorded_utc": u["recorded_utc"],
                "source": self.plan_ref("engineering_unit_assessments", u)})
        cycles = []
        for cid in sorted(cycle_ids):
            c = first(intel, "SELECT * FROM cycle_reasoning WHERE cycle_id"
                             " = ?", (cid,))
            if c is None:
                cycles.append({"cycle_id": cid, "recorded": False})
                continue
            proposed = loads(c["proposals"], []) or []
            cycles.append({
                "cycle_id": cid, "recorded": True,
                "input_digest": c["input_digest"],
                "recorded_utc": c["recorded_utc"],
                "proposals_sha256": "sha256:" + hashlib.sha256(json.dumps(
                    proposed, sort_keys=True, default=str).encode(
                        "utf-8")).hexdigest(),
                "proposals": [[p.get("class"), p.get("objective_id")]
                              for p in proposed if isinstance(p, dict)],
                "source": self.plan_ref("cycle_reasoning", c)})
        decided = {}
        for d in decisions:
            decided[d["objective_id"]] = d["elevation_mode"]
        proposals = []
        for p in fetch(intel, "SELECT * FROM proposals ORDER BY created_utc,"
                              " proposal_id"):
            if p["objective_id"] not in decided:
                continue
            candidate = loads(p.get("candidate"), None)
            keys = []
            if isinstance(candidate, dict):
                keys = sorted({k for k in candidate
                               if k in EXECUTION_IDENTITY_KEYS} | {
                    k for role in (candidate.get("roles") or {}).values()
                    if isinstance(role, dict) for k in role
                    if k in EXECUTION_IDENTITY_KEYS})
            assessed = []
            if p.get("origin_kind") == "ORCHESTRATION_NODE" and \
                    p.get("origin_id"):
                for a in fetch(intel, "SELECT * FROM"
                                      " orchestration_engineering_bindings"
                                      " WHERE node_id = ? AND"
                                      " required_decision_shape ="
                                      " 'research-assessment/v1' AND"
                                      " adopted_utc IS NOT NULL ORDER BY"
                                      " adopted_utc, engineering_request_id",
                               (p["origin_id"],)):
                    meta = loads(a.get("route_metadata"), {}) or {}
                    assessed.append([a["engineering_request_id"],
                                     meta.get("verdict"), a["adopted_utc"]])
            proposals.append({
                "proposal_id": p["proposal_id"],
                "objective_id": p["objective_id"],
                "cycle_id": p["cycle_id"], "class": p["class"],
                "status": p["status"], "sequence_id": p.get("sequence_id"),
                "origin_kind": p.get("origin_kind"),
                "origin_id": p.get("origin_id"),
                "created_utc": p["created_utc"],
                "execution_identity_keys": keys, "assessed": assessed,
                "source": self.plan_ref("proposals", p)})
        orchestration = [[r["input_digest"], loads(r["objectives"], []) or [],
                          r["recorded_utc"]]
                         for r in fetch(intel, "SELECT input_digest,"
                                               " objectives, recorded_utc FROM"
                                               " orchestration_reasoning ORDER"
                                               " BY orchestration_cycle_id")]
        owners = {r["finding_id"]: r for r in fetch(
            intel, "SELECT * FROM finding_ownership")}
        stimuli = {}
        for s in fetch(intel, "SELECT * FROM finding_stimuli ORDER BY"
                              " recorded_utc, finding_id, planner"):
            stimuli.setdefault(s["finding_id"], []).append(
                [s["planner"], s["reasoning_ref"]])
        findings = []
        for f in fetch(intel, "SELECT * FROM findings ORDER BY admitted_utc,"
                              " finding_id"):
            o = owners.get(f["finding_id"])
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
                    "source": self.plan_ref("finding_ownership", o)},
                "stimuli": stimuli.get(f["finding_id"], []),
                "source": self.plan_ref("findings", f)})
        bindings = sorted(
            [[b["sequence_id"], b["node_id"], b["orchestration_id"]]
             for b in fetch(intel, "SELECT b.sequence_id, b.node_id,"
                                   " n.orchestration_id FROM"
                                   " orchestration_authority_bindings b JOIN"
                                   " orchestration_nodes n ON n.node_id ="
                                   " b.node_id WHERE b.sequence_id IS NOT"
                                   " NULL")], key=lambda x: (x[0], x[1]))
        claims = sorted(
            [[p["sequence_id"], p["objective_id"], p.get("origin_kind"),
              p["created_utc"]]
             for p in fetch(intel, "SELECT sequence_id, objective_id,"
                                   " origin_kind, created_utc FROM proposals"
                                   " WHERE sequence_id IS NOT NULL")],
            key=lambda x: (x[0], x[3] or "", x[1], x[2] or ""))
        sentinel = first(intel, "SELECT value FROM meta WHERE key ="
                                " 'orchestration_sentinel_cycle'")
        standing = first(intel, "SELECT value FROM meta WHERE key ="
                                " 'standing_engineering_objective'")
        candidates = []
        for c in fetch(intel, "SELECT * FROM objective_candidates ORDER BY"
                              " created_utc, candidate_id"):
            candidates.append({
                "candidate_id": c["candidate_id"],
                "parent_objective_id": c["parent_objective_id"],
                "originating_run_id": c["originating_run_id"],
                "originating_node_id": c["originating_node_id"],
                "originating_sequence_id": c["originating_sequence_id"],
                "originating_attempt_id": c["originating_attempt_id"],
                "finding_ids": loads(c["finding_ids"], []) or [],
                "evidence_refs": loads(c["evidence_refs"], []) or [],
                "proposed_text": c["proposed_text"],
                "proposed_realization": c["proposed_realization"],
                "design_constraints": loads(c["design_constraints"], [])
                or [],
                "constraints_sha256": c["constraints_sha256"],
                "target": loads(c["target"], {}) or {},
                "scope_delta": c["scope_delta"], "relation": c["relation"],
                "created_by_role": c["created_by_role"],
                "proposer_ref": c["proposer_ref"],
                "content_digest": c["content_digest"],
                "dedup_key": c["dedup_key"], "status": c["status"],
                "objective_id": c["objective_id"],
                "decision_note": c["decision_note"],
                "created_utc": c["created_utc"],
                "decided_utc": c["decided_utc"],
                "source": self.plan_ref("objective_candidates", c)})
        relations = [{"relation_id": r["relation_id"],
                      "parent_objective_id": r["parent_objective_id"],
                      "child_objective_id": r["child_objective_id"],
                      "kind": r["kind"], "candidate_id": r["candidate_id"],
                      "created_utc": r["created_utc"],
                      "source": self.plan_ref("objective_relations", r)}
                     for r in fetch(intel, "SELECT * FROM objective_relations"
                                           " ORDER BY created_utc,"
                                           " relation_id")]
        related = {r["parent_objective_id"] for r in relations} | {
            r["child_objective_id"] for r in relations}
        outcomes = []
        for r in runs:
            if r["objective_id"] not in related or r["status"] != "COMPLETED":
                continue
            row = first(intel, "SELECT value FROM meta WHERE key = ?",
                        ("outcome:" + r["orchestration_id"],))
            outcome = loads((row or {}).get("value"), None)
            outcomes.append({
                "orchestration_id": r["orchestration_id"],
                "objective_id": r["objective_id"],
                "fulfillment": (outcome or {}).get("fulfillment"),
                "required_objectives": ((outcome or {}).get("basis") or {}
                                        ).get("required_objectives") or [],
                "completed_utc": r["completed_utc"]})
        return {"objectives": objectives, "decisions": decisions,
                "held_inputs": held, "admission_findings": admission,
                "runs": runs, "design_requests": requests,
                "planning_inputs": planning, "unit_assessments": assessments,
                "cycles": cycles, "proposals": proposals,
                "orchestration_objectives": orchestration,
                "findings": findings, "bindings": bindings,
                "sequence_claims": claims,
                "sentinel_cycle": int(sentinel["value"])
                if sentinel and sentinel["value"] else None,
                "standing_objective": standing["value"] if standing
                else None,
                "candidates": candidates, "relations": relations,
                "outcomes": outcomes,
                # D-TF-95 (work order 5, section 14): each recurrence the
                # admission recorded.
                "recurrences": [
                    dict({k: r.get(k) for k in RECURRENCE_COLUMNS},
                         source=self.plan_ref("objective_recurrences", r))
                    for r in (fetch(intel, "SELECT * FROM"
                                           " objective_recurrences ORDER BY"
                                           " rowid")
                              if first(intel, "SELECT name FROM sqlite_master"
                                              " WHERE type = 'table' AND name"
                                              " = 'objective_recurrences'")
                              else [])]}

    # -- continuity ------------------------------------------------------
    def continuity(self):
        out = {}
        tables = [(db, t, ()) for db, names in STRICT_TABLES.items()
                  for t in names] + [(db, t, cols) for (db, t), cols in
                                     SET_ONCE.items()]
        conns = {"intelligence.db": self.intel, "autobot.db": self.auth}
        for db, table, set_once in tables:
            try:
                found = conns[db].execute(
                    "SELECT rowid AS _rowid, * FROM %s" % table).fetchall()
            except sqlite3.OperationalError as exc:
                if not absent(exc):
                    raise
                continue
            cols = self.rows.key_columns(db, table)
            rows = []
            for r in found:
                row = {k: norm(r[k]) for k in r.keys() if k != "_rowid"}
                key = {c: row[c] for c in cols} if cols else {
                    "rowid": r["_rowid"]}
                fixed = {k: v for k, v in row.items() if k not in set_once}
                rows.append([canonical(key), row_sha256(fixed),
                             {c: row.get(c) for c in set_once}])
            rows.sort(key=lambda r: r[0])
            out["%s:%s" % (db, table)] = {"key": cols or ["rowid"],
                                          "set_once": list(set_once),
                                          "rows": rows}
        return out


# ---------------------------------------------------- requirements, eras

def requirements(repo, folder, overrides):
    reqs, eras, marks = [], {}, {"prompt": set(), "note": set(),
                                 "phrases": set()}
    for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
        if not name.endswith(".json"):
            continue
        path = os.path.join(folder, name)
        with open(path, "rb") as fh:
            raw = fh.read()
        doc = json.loads(raw.decode("utf-8"))
        reqs.append({"file": os.path.relpath(path, repo).replace("\\", "/"),
                     "sha256": address_of(raw), "id": doc["id"]})
        commit = (git(repo, "rev-parse", doc["commit"]) or "").strip()
        when = (git(repo, "log", "-1", "--format=%cI", commit) or "").strip() \
            if commit else ""
        committed = utc_of(when) if when else None
        if doc["id"] in overrides:
            start, basis = overrides[doc["id"]], \
                "set by hand (--era): a control run, not evidence"
        elif doc.get("era_start_utc"):
            start, basis = doc["era_start_utc"], doc.get("era_basis") or \
                "stated in the requirement file"
        else:
            start, basis = committed, "the commit's own time"
        eras[doc["id"]] = {
            "commit": commit,
            "parent": (git(repo, "rev-parse", commit + "^") or "").strip()
            if commit else "",
            "committed_utc": committed, "start_utc": start, "basis": basis}
        for p in doc.get("production", []):
            if p.get("check") == "CONTRACT_MARK" and p.get("mark"):
                marks["prompt"].add(p["mark"])
            if p.get("check") == "NOTE_MARK":
                for k in ("mark", "with_inputs_mark"):
                    if p.get(k):
                        marks["note"].add(p[k])
            for ph in p.get("phrases") or []:
                marks["phrases"].add(ph)
    return reqs, eras, {k: sorted(v) for k, v in marks.items()}


# -------------------------------------------------------------------- main

def build(args):
    import time
    started = time.time()
    repo = os.path.abspath(args.repo)
    scan = os.path.abspath(args.scan)
    facts = os.path.join(scan, "facts")
    if os.path.isdir(facts) and os.listdir(facts):
        raise SystemExit("this scan already has facts: %s" % facts)
    os.makedirs(facts, exist_ok=True)
    captured = now_utc()
    request, request_sha = read_request(scan)
    if args.from_snapshot:
        snapdir = os.path.abspath(args.from_snapshot)
        paths = {n: os.path.join(snapdir, n) for n in DATABASES}
        taken = "an earlier capture"
        guard = {"result": "UNGUARDED", "by": None, "moved": [],
                 "note": "an earlier capture: no bounds were recorded with"
                         " its copies"}
        if request is not None and os.path.normcase(snapdir) == \
                os.path.normcase(os.path.join(scan, "snapshots")):
            taken = "the driver (%s, %s scan)" % (REQUEST,
                                                   request.get("reason"))
            bounds = (request.get("guard") or {}).get("pair")
            guard = dict(bounds, by="the driver (request.json)") if bounds \
                else dict(guard, note="the request records no pair bounds")
    else:
        snapdir = os.path.join(scan, "snapshots")
        os.makedirs(snapdir, exist_ok=True)
        paths, guard = snapshot_pair(repo, snapdir)
        taken = "this extraction"
    finished = now_utc()
    # The instant the sources read live (the gate's decision folders) are
    # read as of: taken once the copy exists, and stated in scan.json so
    # the verifier reads the same folders.
    as_of = now_exact()
    conns, sources = {}, {}
    for name, path in paths.items():
        conns[name] = open_snapshot(path)
        meta = first(conns[name], "SELECT value FROM meta WHERE key ="
                                  " 'schema_version'")
        sources[name] = {
            "path": path, "sha256": file_address(path),
            "byte_count": os.path.getsize(path),
            "schema_version": meta["value"] if meta else None,
            "page_count": conns[name].execute(
                "PRAGMA page_count").fetchone()[0],
            "page_size": conns[name].execute(
                "PRAGMA page_size").fetchone()[0]}
    intel, auth = conns["intelligence.db"], conns["autobot.db"]
    lease = first(intel, "SELECT * FROM driver_lease WHERE lease_key ="
                         " 'driver'")
    if lease and not (args.online or args.from_snapshot):
        raise SystemExit("a driver holds the lease (%s, until %s); use"
                         " --online for a copy that is not a freeze point"
                         % (lease["holder"], lease["expires_utc"]))
    overrides = dict(o.split("=", 1) for o in args.era or [])
    # D-TF-80: the requirements follow the code that judges them: the scan
    # tools' own checkout, not the data root's (whose checkout can be any
    # commit). Their paths and commits are read in that checkout.
    here = os.path.dirname(os.path.abspath(__file__))
    req_folder = os.path.abspath(args.requirements or os.path.join(
        os.path.dirname(os.path.dirname(here)), ".verification",
        "requirements"))
    req_root = requirement_root(req_folder)
    reqs, eras, marks = requirements(req_root, req_folder, overrides)
    rows = Rows(conns)
    store = Store(os.path.join(repo, "store"))
    ledger = Ledger(conns, rows, store, repo, args.gate_root, marks)
    ledger.as_of = as_of

    journal = ledger.journal()
    objectives = ledger.objectives()
    unit_of = ledger.units()
    sequences, sessions, stagings, reviews = [], [], [], []
    for seq in fetch(auth, "SELECT * FROM sequences ORDER BY sequence_id"):
        facts_, attempts = ledger.sequence(seq, unit_of)
        sequences.append(facts_)
        for att in attempts:
            s, st = ledger.session(att, facts_["record"])
            sessions.append(s)
            if st:
                stagings.append(st)
        record = facts_["record"] or {}
        if record.get("review_of"):
            reviews.append({"sequence_id": seq["sequence_id"],
                            "review_of": record["review_of"],
                            "findings": ledger.findings(seq["sequence_id"])})
    runs = ledger.orchestration()
    declared_parts = ledger.parts()
    launches = ledger.launches()
    environment = ledger.environment()
    publication = ledger.publication()
    engineering = ledger.engineering()
    self_update = ledger.self_update()
    changes = ledger.changes()
    seats = ledger.seats()
    authority = ledger.authority()
    research = ledger.research()
    reasoning = ledger.reasoning()
    mail = ledger.mail()
    realization = ledger.realization()
    continuity = ledger.continuity()

    head = (git(repo, "rev-parse", "HEAD") or "").strip()
    freeze, freeze_basis = freeze_of(lease, request, journal["head"])
    # The generation: the copies' own bounds, which the guard's last
    # reading must equal, and the identities of what was read and by what.
    copied = {n: bounds_of(conns[n], n, data_version=False)
              for n in DATABASES}
    if guard.get("post"):
        guard["copy_matches_post"] = all(
            {k: v for k, v in guard["post"][n].items() if k != "data_version"}
            == copied[n] for n in DATABASES)
    prev_scan, prev_gen = previous_generation(os.path.dirname(scan),
                                              os.path.basename(scan))
    newest = (launches["launches"] or [None])[-1]
    generation = {
        "schema": GENERATION_SCHEMA, "scan_id": os.path.basename(scan),
        "capture_utc": captured, "taken_by": taken,
        "source": source_identity(repo),
        "runtime_code": (request or {}).get("code"),
        "ending": (request or {}).get("ending"),
        # D-TF-80: the generations a scan joins. DATA: the root the copies
        # were taken from (their hashes and bounds follow). CODE: the
        # driver's (runtime_code) and the newest launch's. CONFIGURATION:
        # the newest launch's effective configuration. REQUIREMENTS: the
        # set the scan reads, from the scan tools' own checkout.
        "data_root": repo,
        "launch": None if newest is None else {
            "launch_id": newest["launch_id"],
            "started_utc": newest["started_utc"],
            "code": {k: (newest["code"] or {}).get(k)
                     for k in ("revision", "tree", "diff_sha256")}},
        "configuration": None if newest is None else {
            "effective_sha256": newest["configuration"].get(
                "effective_sha256"),
            "routing_sha256": newest["configuration"].get("routing_sha256"),
            "address": newest["configuration_address"],
            "holds": newest["configuration_holds"]},
        "requirements": dict(requirement_set(req_folder), root=req_root),
        "tools": {"extractor": {"id": EXTRACTOR_ID,
                                "path": os.path.abspath(__file__),
                                "sha256": file_address(__file__)},
                  "checkout": source_identity(os.path.dirname(
                      os.path.dirname(here)))},
        "snapshot": {n: {k: sources[n][k] for k in (
            "sha256", "byte_count", "page_count", "page_size",
            "schema_version")} for n in DATABASES},
        "authority_journal_head": journal["head"],
        "bounds": copied, "guard": guard,
        "freeze": {"class": freeze, "basis": freeze_basis},
        "previous_scan": prev_scan, "previous_generation": prev_gen,
        "request": None if request is None else {"file": REQUEST,
                                                 "sha256": request_sha}}
    generation["generation_id"] = generation_id(generation)

    stamp = {"extractor": EXTRACTOR_ID,
             "snapshot": {n: sources[n]["sha256"] for n in DATABASES},
             "generation": generation["generation_id"]}

    def write(name, doc):
        with open(os.path.join(facts, name), "w", encoding="utf-8",
                  newline="\n") as fh:
            json.dump(dict(stamp, **doc), fh, sort_keys=True, indent=1,
                      ensure_ascii=False)
            fh.write("\n")

    write("generation.json", generation)
    write("scan.json", {
        "scan_id": os.path.basename(scan), "captured_utc": captured,
        "finished_utc": finished, "file_sources_as_of": as_of,
        "snapshot_taken_by": taken,
        "sources": sources, "lease": lease,
        "instance_lease": first(auth, "SELECT * FROM instance_lease"),
        "request": None if request is None else {
            "file": REQUEST, "sha256": request_sha,
            "reason": request.get("reason"),
            "holder": request.get("holder"),
            "guard": request.get("guard"),
            "code_revision": (request.get("code") or {}).get("revision")},
        "freeze": {"class": freeze, "basis": freeze_basis},
        "journal_head": journal["head"],
        "git": {"head": head, "dirty": sorted(p for p in (git(
            repo, "status", "--porcelain", "--untracked-files=no") or ""
        ).splitlines() if p)},
        "repo": repo, "store_root": store.root, "gate_root": args.gate_root,
        "requirements_root": req_root,
        "requirements": reqs, "eras": eras, "marks": marks})
    write("objectives.json", objectives)
    write("sequences.json", {"sequences": sequences})
    write("sessions.json", {"sessions": sessions})
    write("staging.json", {"part_bytes": PART_BYTES, "stagings": stagings})
    write("reviews.json", {"reviews": reviews})
    write("orchestration.json", {"runs": runs})
    write("parts.json", declared_parts)
    write("launches.json", launches)
    write("environment.json", environment)
    write("publication.json", publication)
    write("engineering.json", engineering)
    write("self_update.json", self_update)
    write("changes.json", changes)
    write("seats.json", seats)
    write("authority.json", authority)
    write("research.json", research)
    write("mail.json", mail)
    write("realization.json", realization)
    write("reasoning.json", reasoning)
    write("journal.json", journal)
    write("continuity.json", {"tables": continuity})
    write("objects.json", store.export())
    for c in conns.values():
        c.close()

    governed = [s for s in sessions if s["transcript"]["governed_calls"]]
    print("scan %s: %d objectives, %d sequences (%d orphan), %d sessions"
          " (%d with a readable transcript, %d with governed commands),"
          " %d stagings, %d reviews, %d orchestration runs" % (
              os.path.basename(scan), len(objectives["objectives"]),
              len(sequences), len(objectives["orphan_sequences"]),
              len(sessions), sum(1 for s in sessions
                                 if s["transcript"]["readable"]),
              len(governed), len(stagings), len(reviews), len(runs)))
    print("snapshot %s (%s): driver lease %s; journal head %s" % (
        snapdir, taken, "absent" if lease is None else "HELD",
        journal["head"][0] if journal["head"] else None))
    print("generation %s: pair guard %s%s; previous %s" % (
        generation["generation_id"], guard["result"],
        "" if guard.get("copy_matches_post", True) else
        " (the copies do not match the last bounds)",
        prev_gen or prev_scan or "none"))
    for rid, era in sorted(eras.items()):
        print("  era %s from %s (%s)" % (rid, era["start_utc"],
                                         era["basis"][:60]))
    print("extraction took %.1f s" % (time.time() - started))
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--repo", required=True)
    p.add_argument("--scan", required=True,
                   help="the scan folder (facts/ is written there)")
    p.add_argument("--from-snapshot", default=None,
                   help="use the copies in this folder instead of copying")
    p.add_argument("--online", action="store_true",
                   help="copy even while a driver holds its lease")
    p.add_argument("--requirements", default=None,
                   help="the requirement files (default:"
                        " .verification/requirements in the scan tools' own"
                        " checkout, D-TF-80)")
    p.add_argument("--gate-root", default=DEFAULT_GATE_ROOT)
    p.add_argument("--era", action="append", default=None,
                   metavar="ID=UTC",
                   help="move one requirement's era start (a control run)")
    return build(p.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
