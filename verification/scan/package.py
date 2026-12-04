"""B26: one generation promoted into repository evidence (the producer).

The producer path is the extractor's lineage. It reads one generation:
- the scan folder, which holds generation.json, the extractor's facts and
  the verifier's verdicts;
- the sources those facts name: the generation's own database copies, the
  content store, the worktrees still on disk, the transcripts (store
  objects) and git.
It writes one JSON document per question, mail.json (D-TF-82) among them.
Each document names its generation, and every value it carries names where
it came from:

  row      {database, table, primary_key, fields, row_sha256}
  cas      {cas, sha256, byte_count, present, produced_by}
  source   {commit, tree, path, blob}
  gate     {tool_use_id, verdict, decision_sha256}
  fact     {document, pointer}     a value the extractor derived
  verdict  {document, pointer}     a verdict the verifier gave

validate.py, built on the verifier's own readers, re-derives every
document from the same sources, plants faults in them, and seals the
package (independent_validation.json, adversarial_matrix.json,
manifest.json, manifest.sha256).

Stdlib only; it imports nothing of Autobot.

    python verification/scan/package.py --scan <scans>/<generation scan>
        --objective <objective id> --repo <repository> --out <package>
        [--regression-log [<name>=]<pytest log> --regression-gate <its gate>
         --known-failures <known list>] [--regression <record .json> ...]

A regression run is read from its own log, which is copied into the
package with the known list: the start, commit, tree and interpreter the
log's first lines print, its failures and counts, the gate that ran it,
and its failures against the known list.
"""

import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import sqlite3
import sys
from urllib.request import pathname2url

HERE = os.path.dirname(os.path.abspath(__file__))
PACKAGE_ID = "scan-package/v1"
COVERAGE_FLOOR = 0.95


def _load(name):
    spec = importlib.util.spec_from_file_location(
        "package_" + name, os.path.join(HERE, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


X = _load("extract")

# The kinds of citation a result line can make (D-TF-73): a review by its
# number, a staged input by its file name, a file of the repository by
# path and line, a store object by its address, a command in backticks.
INPUT_NAME = re.compile(r"(?:\.autobot[/\\]inputs[/\\])?([\w.-]+?)"
                        r"(?:\.part\d+)?\.md\b")
REPO_PATH = re.compile(r"(?<![\w/\\.])([\w./\\-]+\.(?:py|md|json|toml|txt)):"
                       r"(\d+)")
STORE_ADDRESS = re.compile(r"\b[0-9a-f]{64}\b")
COMMAND = re.compile(r"`([^`\n]{3,200})`")
# Carry and delta rules (C8): a finding's content words are its words of at
# least four characters, less these.
STOP = frozenset((
    "the and that this with from have into each their these those which"
    " while when where there then than only also does should would could"
    " must every some such other more most been being were will your they"
    " them what both over under after before about above below again same"
    " just very onto upon").split())
CARRY_SHARE = 0.5
MATCH_SHARE = 0.5
RECUR_SHARE = 0.6


def content_words(text):
    return {w for w in re.findall(r"[a-z0-9][a-z0-9_-]{3,}",
                                  (text or "").lower()) if w not in STOP}


def distinctive_tokens(text):
    """Claim ids and six-digit record numbers a finding names."""
    return sorted(set(re.findall(r"\bC\d{1,3}\b", text or "")) |
                  set(re.findall(r"(?<![\w.])\d{6}(?!\w)", text or "")))


def finding_text(f):
    return "\n".join([f["statement"], f["follow_up"],
                      f.get("affected_component") or ""])


def carry_of(finding, instruction):
    """Whether an instruction carries a finding: at least CARRY_SHARE of the
    content words of its statement or of its follow-up (the larger share)
    are in the instruction, or a distinctive token of the finding is."""
    inst = content_words(instruction)
    shares = []
    for part in (finding["statement"], finding["follow_up"]):
        words = content_words(part)
        shares.append(len(words & inst) / float(len(words)) if words else 0.0)
    share = max(shares)
    tokens = [t for t in distinctive_tokens(finding_text(finding))
              if re.search(r"(?<![\w.])%s(?![\w])" % re.escape(t),
                           instruction)]
    return {"carried": share >= CARRY_SHARE or bool(tokens),
            "statement_share": round(shares[0], 3),
            "follow_up_share": round(shares[1], 3), "tokens_named": tokens}


def similarity(a, b):
    wa = content_words(a["statement"] + " " + a["follow_up"])
    wb = content_words(b["statement"] + " " + b["follow_up"])
    if not wa or not wb:
        return 0.0
    return len(wa & wb) / float(min(len(wa), len(wb)))


def canonical(value):
    return X.canonical(value)


def address_of(data):
    return X.address_of(data)


def requirement_bytes(generation, repo, rel):
    """A requirement file as the scan read it. It lies under the root the
    generation names (the scan tools' own checkout, or the folder given to
    the extractor); a generation that names none read it from the
    repository. Its bytes must hash to what the generation recorded for it:
    the package carries what was read, never a file changed since."""
    read = generation.get("requirements") or {}
    root = read.get("root") or repo
    path = os.path.normpath(os.path.join(root, rel))
    with open(path, "rb") as fh:
        raw = fh.read()
    want = dict((name, sha) for name, sha in read.get("files") or []).get(
        os.path.basename(rel))
    if want is not None and address_of(raw) != want:
        raise SystemExit("refused: %s is not the requirement file the scan"
                         " read (it recorded %s; the file now hashes to %s)"
                         % (path, want, address_of(raw)))
    return raw


# ------------------------------------------------------------ the generation

class Generation:
    """One scan folder read whole, with the copies and the store it
    names."""

    def __init__(self, scan, repo):
        self.scan = os.path.abspath(scan)
        self.repo = os.path.abspath(repo)
        facts = os.path.join(self.scan, "facts")
        self.facts = {n: self._read(os.path.join(facts, n))
                      for n in sorted(os.listdir(facts)) if n.endswith(".json")}
        vdir = os.path.join(self.scan, "verdicts")
        self.verdicts = {n: self._read(os.path.join(vdir, n))
                         for n in sorted(os.listdir(vdir))
                         if n.endswith(".json")} if os.path.isdir(vdir) else {}
        self.generation = self.facts["generation.json"]
        self.gid = self.generation["generation_id"]
        self.conns = {}
        for name in X.DATABASES:
            path = self.facts["scan.json"]["sources"][name]["path"]
            conn = sqlite3.connect("file:" + pathname2url(os.path.abspath(
                path)) + "?mode=ro&immutable=1", uri=True)
            conn.row_factory = sqlite3.Row
            self.conns[name] = conn
        self.rows = X.Rows(self.conns)
        self.store = X.Store(os.path.join(self.repo, "store"))

    @staticmethod
    def _read(path):
        with open(path, "rb") as fh:
            return json.loads(fh.read().decode("utf-8"))

    def fetch(self, database, sql, args=()):
        return X.fetch(self.conns[database], sql, args)

    def one(self, database, sql, args=()):
        found = self.fetch(database, sql, args)
        return found[0] if found else None

    def row_ref(self, database, table, row, fields=None):
        ref = self.rows.ref(database, table, row)
        ref["fields"] = sorted(fields or row.keys())
        return ref

    def cas(self, address, role, produced_by=None):
        data = self.store.read(address, role) if address else None
        return {"cas": X.normal_address(address) if address else None,
                "sha256": address_of(data) if data is not None else None,
                "byte_count": len(data) if data is not None else None,
                "present": data is not None, "produced_by": produced_by}

    def bytes_of(self, address, role):
        return self.store.read(address, role) if address else None

    def close(self):
        for c in self.conns.values():
            c.close()


def fact(document, pointer):
    return {"document": "facts/" + document, "pointer": pointer}


def verdict(document, pointer):
    return {"document": "verdicts/" + document, "pointer": pointer}


# ------------------------------------------------------------ the objective

class Objective:
    """The objective's units, bindings, sessions and stagings, joined by
    the facts' own keys."""

    def __init__(self, g, objective_id):
        self.g, self.oid = g, objective_id
        objs = g.facts["objectives.json"]["objectives"]
        self.obj = next(o for o in objs if o["objective_id"] == objective_id)
        self.runs = [r for r in g.facts["orchestration.json"]["runs"]
                     if r["objective_id"] == objective_id]
        self.seq = {s["sequence_id"]: s
                    for s in g.facts["sequences.json"]["sequences"]}
        self.sessions = {s["attempt_id"]: s
                         for s in g.facts["sessions.json"]["sessions"]}
        self.stagings = {s["attempt_id"]: s
                         for s in g.facts["staging.json"]["stagings"]}
        self.reviews = {r["sequence_id"]: r
                        for r in g.facts["reviews.json"]["reviews"]}
        self.sequence_ids = [s for s, _ in self.obj["sequences"]]
        decisions = [d for r in self.runs for d in r.get("decisions") or []]
        self.nodes = {n["node_id"]: n for r in self.runs for n in r["nodes"]}
        self.decisions = sorted(decisions, key=lambda d: d["created_utc"])
        record_of = {s["record_hash"]: sid for sid, s in self.seq.items()
                     if s.get("record_hash")}
        self.binding_of_seq, node_of_seq = {}, {}
        for n in self.nodes.values():
            for b in n.get("bindings") or []:
                if b.get("sequence_id"):
                    self.binding_of_seq[b["sequence_id"]] = (
                        n["node_key"], b["binding_ordinal"])
                    node_of_seq[b["sequence_id"]] = n
        # The node that reviews each node: the one whose bindings' records
        # review that node's records.
        reviewer_of = {}
        for n in self.nodes.values():
            for b in n.get("bindings") or []:
                rec = (self.seq.get(b.get("sequence_id")) or {}).get(
                    "record") or {}
                for h in rec.get("review_of") or []:
                    reviewed = node_of_seq.get(record_of.get(h))
                    if reviewed is not None:
                        reviewer_of[reviewed["node_id"]] = n
        # The revised unit: a node a decision names that another node
        # reviews. A run's decisions can name other nodes too (the B26
        # production run retried three investigators after an interpreter
        # halt before it revised its synthesis): they are not the unit.
        # With several reviewed nodes named, it is the one the newest
        # decision names; with none reviewed, the first node named.
        newest = {d["origin_id"]: d["created_utc"] for d in self.decisions
                  if d.get("origin_id")}
        named = [n for n in self.nodes.values() if n["node_id"] in newest]
        reviewed = [n for n in named if n["node_id"] in reviewer_of]
        self.unit = max(reviewed, key=lambda n: newest[n["node_id"]]) \
            if reviewed else (named[0] if named else None)
        self.reviewer = reviewer_of.get((self.unit or {}).get("node_id"))
        self.units_named = sorted(n["node_key"] for n in named)
        self.record_of = record_of

    def bindings(self, node):
        return sorted((b for b in (node or {}).get("bindings") or []),
                      key=lambda b: b["binding_ordinal"])

    def accepted_attempt(self, sequence_id):
        s = self.seq.get(sequence_id) or {}
        return s.get("current_attempt_id") if s.get("acceptance") else None

    def reviewed_binding(self, review_sequence_id):
        rec = (self.seq.get(review_sequence_id) or {}).get("record") or {}
        for h in rec.get("review_of") or []:
            sid = self.record_of.get(h)
            if sid in self.binding_of_seq:
                return self.binding_of_seq[sid][1], sid, h
        return None, None, None


# --------------------------------------------------------------- transcripts

def session_events(g, session):
    """A session's tool calls, outputs and command runs, re-read from its
    transcript object."""
    address = (session.get("witnesses") or {}).get("obj-13")
    data = g.bytes_of(address, "transcript")
    data, _why = X.readable(data)
    if not data:
        return [], {}, []
    _meta, calls, outputs, order = X.tool_events(data)
    return calls, outputs, order


# ------------------------------------------------------ terminals (D-TF-71)

EXACT_TERMINAL_PATH = ".autobot/inputs/terminal.md"


def exact_probes(probes):
    """The probes that name .autobot/inputs/TERMINAL.md under the session's
    directory, with either separator and in any case (a Windows shell
    writes backslashes): the verifier's TERMINAL_EXACT_PATH rule."""
    return [p for p in probes or []
            if any(q.replace("\\", "/").lower().endswith(EXACT_TERMINAL_PATH)
                   for q in p[3] or [])]


def terminal_usage_verdict(terminal, exact, read_back):
    """One session's verdict in terminal_usage.json, and why when the
    session is not judged.

    PASS: the session read the lent terminal's file at the exact path, the
    output of that read named the terminal, and the session reported and
    stated that terminal and created no other.

    Not judged: a session that was lent no terminal (the contract has it
    create one); a session that reported none (it did not finish: OPEN);
    and a session that used its lent terminal and then reported and stated
    one it created itself. That last one took the contract's fallback for a
    lent terminal busy or gone, and the runtime retires the lent one on its
    report; the scan cannot tell whether the replacement was needed, so it
    is neither passed nor failed (the verifier's TERMINAL_CLAIM reads it
    the same way).

    Everything else fails, a session that never addressed its lent terminal
    among it: it replaced nothing, it did not find the terminal."""
    lent, reported = terminal.get("lent"), terminal.get("reported")
    if not lent:
        return "NOT_APPLICABLE", "no terminal was lent"
    if not reported:
        return "OPEN", "no terminal reported"
    found = bool(exact) and any(r["output_names_the_lent_terminal"]
                                for r in read_back)
    created = [c[0] for c in terminal.get("created") or []]
    if reported == lent:
        ok = found and not created and terminal.get("stated") == lent
        return ("PASS" if ok else "FAIL"), None
    replaced = found and bool(terminal.get("lent_calls")) and \
        reported[1] in created and terminal.get("stated") == reported
    return ("NOT_APPLICABLE", "replaced the lent terminal") if replaced \
        else ("FAIL", None)


def terminal_document_verdict(verdicts):
    """terminal_usage.json's verdict over its sessions': a failure fails
    it; with none, a pass passes it; with neither, it is open."""
    if "FAIL" in verdicts:
        return "FAIL"
    return "PASS" if "PASS" in verdicts else "OPEN"


# ----------------------------------------------------------------- claims

# What a package claims: the claim, the requirement whose row the verifier
# gives for it, and the package document and pointer that carry it. The
# words name no objective; the package says which one it is about. (They
# named Pilot 4, whose package was the first, and read wrongly in the
# package of the B26 production run.)
CLAIMS = (
    ("D-TF-71: the sessions that were lent a terminal read it from"
     " .autobot/inputs/TERMINAL.md, reported it and created no other; a"
     " reported replacement of a terminal the session had used is counted"
     " apart",
     "D-TF-71", "terminal_usage.json", "/verdict"),
    ("D-TF-72: the previous result was selected, staged in parts that"
     " rebuild it, and read",
     "D-TF-72", "revision_inputs.json", "/verdict"),
    ("D-TF-73: every citation of the revision is open to its reviewer",
     "D-TF-73", "citation_visibility.json", "/verdict"),
    ("C8: whether a revision's instruction omitted corrections that the"
     " rejecting reviews before it had asked for (true: the defect is"
     " shown in this objective)",
     "D-TF-70", "instruction_carry.json", "/c8_demonstrated"),
    ("D-TF-74: a revision's instruction is the Delegator's words and the"
     " ledger of every correction, and its decision records the ledger's"
     " provenance",
     "D-TF-74", "requirement_results.json", "/rows[requirement=D-TF-74]"),
    ("D-TF-75: the objective's lifecycle ended; its fulfillment is derived"
     " and recorded apart",
     "D-TF-75", "fulfillment_status.json", "/fulfillment"),
    ("D-TF-76: a --verify run's scans record how the run ended, the code"
     " it ran and the generation each follows",
     "D-TF-76", "requirement_results.json", "/rows[requirement=D-TF-76]"),
    ("D-TF-79: a run with nothing in flight ends: a sequence halted in"
     " verification and replaced by the plan no longer holds it open, and"
     " a launch does not repeat an end state that changed nothing",
     "D-TF-79", "requirement_results.json", "/rows[requirement=D-TF-79]"),
    ("D-TF-77: each session of a route that has its own text was given"
     " that text, and the text it was configured with, assigned and"
     " delivered is one",
     "D-TF-77", "requirement_results.json", "/rows[requirement=D-TF-77]"),
    ("D-TF-80: the launch's code, configuration and requirement set were"
     " recorded before its first step",
     "D-TF-80", "requirement_results.json", "/rows[requirement=D-TF-80]"),
    ("D-TF-82: role mail: every message of the objective's mailboxes"
     " holds its chain, binding, policy and lifecycle; a notice reaches the"
     " sessions launched while it is in effect; a read is shown by a"
     " transcript or a reasoning record; a reply goes back to its sender"
     " and a forward keeps its original's provenance",
     "D-TF-82", "mail.json", "/verdict"),
    ("D-TF-83: a message a session answered, which its transcript showed"
     " it read when the answer was collected, was recorded read before the"
     " answer disposed of it",
     "D-TF-83", "requirement_results.json", "/rows[requirement=D-TF-83]"),
    # Work order 2026-12-02.
    ("D-TF-84: the Coordinator routed the objective from its declared"
     " realization alone: the decision's input is the objective's exact"
     " frozen fields, its digest theirs, its route the declaration's",
     "D-TF-84", "realization.json",
     "/readings/OBJECTIVE_REALIZATION/verdict"),
    ("D-TF-85: an ENGINEER_ELEVATED objective's Engineer reasoning is the"
     " design request its planning cycle answered, with that cycle's"
     " recorded proposals, and the Delegator never planned it",
     "D-TF-85", "realization.json",
     "/readings/ENGINEERING_REASONING_APPLIED/verdict"),
    ("D-TF-86: each planning cycle of a design objective planned from the"
     " objective's frozen design constraints",
     "D-TF-86", "realization.json", "/readings/DESIGN_CONSTRAINTS/verdict"),
    ("D-TF-87: every unit went on only after the Engineer assessed it READY,"
     " and no contract names who executes it",
     "D-TF-87", "realization.json", "/readings/ORCHESTRATION_ROUTE/verdict"),
    ("D-TF-88: each finding has one owner, the planner of the work it came"
     " from, and only that planner took it as its stimulus",
     "D-TF-88", "realization.json", "/readings/FINDING_OWNERSHIP/verdict"),
    ("D-TF-89: a finding outside its objective became an objective only as a"
     " candidate admitted deterministically, one objective per problem, its"
     " relation bound to the parent's fulfillment",
     "D-TF-89", "realization.json", "/readings/OBJECTIVE_PROMOTION/verdict"),
    # Work order 4 (2026-12-03).
    ("D-TF-92: verified source-modifying work awaiting publication authority"
     " was a deterministic outcome, stayed bound to its verified candidate"
     " with no unit decision applied, and its run and objective stayed open"
     " while authority had not resolved the boundary",
     "D-TF-92", "publication_wait.json", "/verdict"),
    # Work order 5 (2026-12-03).
    ("D-TF-94: an engineering objective that subjected its design to an"
     " independent review was recorded fulfilled only as the reviews that"
     " govern its current designs give it, each named in its record",
     "D-TF-94", "engineering_review.json", "/verdict"),
    ("D-TF-98: a design a later one replaced held no project open: once its"
     " work was finished and every current design reviewed, the project"
     " could close",
     "D-TF-98", "engineering_review.json",
     "/readings/ENGINEERING_CLOSURE/verdict"),
    ("D-TF-99: no id of a session's gates was another session's",
     "D-TF-99", "requirement_results.json", "/rows[requirement=D-TF-99]"),
    ("D-TF-96: the standing engineering objective received exactly the"
     " self-repair objectives its rule receives, and its allowance granted"
     " publication only to that work, inside its scope, once, published as"
     " granted",
     "D-TF-96", "self_deployment.json", "/readings/STANDING_RECEIPT/verdict"),
    ("D-TF-97: a received fix was put in effect only once its objective was"
     " fulfilled, by a checked restart into the published revision, and the"
     " deployed version recorded from its own code that the fix's tests"
     " passed",
     "D-TF-97", "self_deployment.json",
     "/readings/SELF_UPDATE_EFFECTIVE/verdict"),
    ("D-TF-100: a source change its run had reviewed was governed by the"
     " newest review that examined it: the run's record names each change"
     " and its review, and is not fulfilled over one its review did not"
     " accept",
     "D-TF-100", "change_review.json", "/readings/CHANGE_REVIEW/verdict"),
    ("D-TF-101: a source change of the standing objective's work was"
     " reviewed before it was published, from its own commit, and the"
     " standing allowance published only the exact candidate an independent"
     " review accepted",
     "D-TF-101", "change_review.json",
     "/readings/SELF_UPDATE_REVIEWED/verdict"),
    ("D-TF-95: a problem proposed again after the objective that answered it"
     " completed became the problem's next objective, with a record of the"
     " recurrence, when one of its findings came after the completion, and"
     " was linked to the completed objective when none did",
     "D-TF-95", "realization.json",
     "/readings/OBJECTIVE_RECURRENCE/verdict"),
    ("D-TF-102: no commit the standing allowance granted changes a path its"
     " recorded scope excludes, as Git has the commit",
     "D-TF-102", "requirement_results.json", "/rows[requirement=D-TF-102]"),
    ("D-TF-103: each standing grant was recorded before its permit, for the"
     " exact candidate, with the authority it was made under",
     "D-TF-103", "self_deployment.json", "/authority"),
    ("D-TF-104: every publication begun was settled by what the branch shows",
     "D-TF-104", "requirement_results.json", "/rows[requirement=D-TF-104]"),
    ("D-TF-105: no deployment carried a fix whose objective was not"
     " fulfilled",
     "D-TF-105", "self_deployment.json",
     "/readings/SELF_UPDATE_DEPLOYMENT/verdict"),
    ("D-TF-106: every decision that gave a seat rests on qualifying work no"
     " review had rejected by then",
     "D-TF-106", "requirement_results.json", "/rows[requirement=D-TF-106]"),
    ("D-TF-107: every admitted candidate has its decision and its relation,"
     " recorded together",
     "D-TF-107", "realization.json",
     "/readings/OBJECTIVE_PROMOTION/verdict"),
    ("D-TF-108: no candidate states design constraints on a route whose"
     " planner does not read them",
     "D-TF-108", "realization.json",
     "/readings/CANDIDATE_CONSTRAINTS/verdict"),
    ("D-TF-109: every decision of every recorded answer of the Delegator has"
     " one result, a malformed one a refusal with its reason",
     "D-TF-109", "requirement_results.json", "/rows[requirement=D-TF-109]"),
)


# ---------------------------------------------------- fulfillment (D-TF-75)

# A proposal a budget refused: its note begins with one of these, compared
# without case as SQLite's LIKE compares ASCII (closure.fulfillment_of:
# "a contract, or a repair").
BUDGET_NOTES = ("budget:", "the objective's repairs budget is spent")
# PROP-46 (DEC-56): a unit retired while it waited to be staffed on a spent
# budget was refused by that budget too. The runtime reads it from the
# APPLIED RETIRE_UNIT decision's body (closure.fulfillment_of): outcome O17,
# and a reason naming a spent budget (outcomes.O17_BUDGET_WORDS).
O17_OUTCOME, O17_SPENT = "O17", "budget is spent"


def o17_retirement(p):
    """The reason of an APPLIED RETIRE_UNIT decision whose unit waited to
    be staffed on a spent budget (O17), or None for any other row."""
    if p.get("class") != "RETIRE_UNIT" or p.get("status") != "APPLIED":
        return None
    body = X.loads(p.get("body"), {}) or {}
    if not isinstance(body, dict):
        return None
    reason = body.get("reason") or ""
    if body.get("outcome") == O17_OUTCOME and O17_SPENT in reason:
        return reason
    return None


def budget_refusals(proposals, began):
    """What a budget refused since the objective's run began, as proposal
    rows in the runtime's order (closure.fulfillment_of). First come the
    proposals the budget REJECTED: a contract the contracts budget refused,
    or a revision or retry the repairs budget refused. Then come the units
    retired while they waited to be staffed on a spent budget (O17). Each
    group is ordered by time, then id."""
    since = [p for p in sorted(proposals, key=lambda p: (
        p.get("created_utc") or "", p["proposal_id"]))
        if p.get("created_utc") and p["created_utc"] >= (began or "")]
    return ([p for p in since if p["status"] == "REJECTED" and (
        p.get("note") or "").lower().startswith(BUDGET_NOTES)] +
        [p for p in since if o17_retirement(p) is not None])


def budget_form(p):
    """How a budget's refusal shows in the record. A refused proposal has
    the causal condition BUDGET_EXHAUSTED. A retirement waiting on a spent
    budget (O17) has the same condition, with the lifecycle cleanup
    RETIRE_UNIT."""
    reason = o17_retirement(p)
    if reason is not None:
        return {"form": "O17_RETIREMENT",
                "causal_condition": "BUDGET_EXHAUSTED",
                "lifecycle_cleanup": "RETIRE_UNIT", "reason": reason}
    return {"form": "REFUSED_PROPOSAL", "causal_condition": "BUDGET_EXHAUSTED",
            "lifecycle_cleanup": None}


def fulfillment_status(terminated, retired, rejected, refused, unreviewed=(),
                       blocked=()):
    """D-TF-75's rule over what the package derives: NOT_TERMINATED while
    a run is open; FULFILLED when nothing was retired, rejected, left
    unreviewed or left without an admitted command; LIMIT_EXHAUSTED when
    work was retired or left rejected and a budget refused what it needed;
    else retired work, rejected work, or unreviewed work. The unreviewed
    and command-less units are taken as the runtime's record names them,
    as the verifier takes them."""
    if not terminated:
        return "NOT_TERMINATED"
    if not (retired or rejected or unreviewed or blocked):
        return "FULFILLED"
    if refused and (retired or rejected):
        return "LIMIT_EXHAUSTED"
    if retired:
        return "COMPLETED_WITH_RETIRED_UNITS"
    if rejected:
        return "COMPLETED_WITH_REJECTED_WORK"
    return "COMPLETED_WITH_UNREVIEWED_WORK"


def awaiting_status(own, required):
    """What a completed run records when its objective requires others
    (REQUIRED_BY, D-TF-90): work of its own that is FULFILLED awaits each
    one not fulfilled at the completion; anything else stays what it is."""
    if own == "FULFILLED" and any(
            (r or {}).get("fulfillment") != "FULFILLED" for r in required):
        return "AWAITING_REQUIRED_OBJECTIVES"
    return own


def required_now(doc, objective_id, required):
    """Each objective the run's record requires: its fulfillment at that
    completion, and what its own newest completed run recorded since."""
    newest = {}
    for o in (doc or {}).get("outcomes") or []:
        seen = newest.get(o["objective_id"])
        if seen is None or (o.get("completed_utc") or "") >= (
                seen.get("completed_utc") or ""):
            newest[o["objective_id"]] = o
    return [{"objective_id": r.get("objective_id"),
             "at_completion": r.get("fulfillment"),
             "since": (newest.get(r.get("objective_id")) or {}).get(
                 "fulfillment"),
             "since_utc": (newest.get(r.get("objective_id")) or {}).get(
                 "completed_utc")} for r in required]


def reads_naming(calls, outputs, order, names):
    """The reads that name any of ``names`` and the folded text of their
    outputs: a tool call with its output, or a command run with its own."""
    refs, texts = [], []
    for c in calls:
        text = X._collapse(c["text"])
        named = sorted(n for n in names if n in text)
        if named:
            out = outputs.get(c["call_id"]) or {}
            refs.append({"line": c["line"], "line_sha256": c["line_sha256"],
                         "output_line": out.get("line"), "names": named})
            texts.append(out.get("text", ""))
    for k, e in order:
        if k != "exec":
            continue
        named = sorted(n for n in names if n in X._collapse(e["command"]))
        if named:
            refs.append({"line": e["line"], "line_sha256": e["line_sha256"],
                         "output_line": e["line"], "names": named})
            texts.append(e["text"])
    return refs, X.fold("\n".join(texts))


def all_output_text(outputs, order):
    return X.fold("\n".join([o["text"] for o in outputs.values()] +
                            [e["text"] for k, e in order if k == "exec"]))


def coverage(data, text):
    lines = X.distinct_lines(data)
    seen = sum(1 for line in lines if line in text)
    return {"numerator": seen, "denominator": len(lines),
            "percent": round(100.0 * seen / len(lines), 2) if lines else None,
            "unit": "distinct folded lines of at least 12 characters"}


# ---------------------------------------------------------- mail (D-TF-82)

MAIL_READ = "OBSERVED_READ"
# The two directions of role mail a production proof exercises (work order
# 2026-12-01, the second, phase 16).
ASKED, NOTICED = "session_to_engineer_to_delegator", \
    "delegator_to_later_session"


def _statuses(m):
    return [e[0] for e in m.get("events") or []]


def _in_order(messages):
    return sorted(messages, key=lambda m: (m.get("created_utc") or "",
                                           m["mailbox"], m["ordinal"]))


def mail_directions(messages, notices, doc):
    """The two directions, each traced from one objective's mail records
    (its ``messages`` and ``notices`` from facts/mail.json ``doc``):
    - ASKED: a session's QUESTION collected from its outbox into the
      Engineer's mailbox, read by the Engineer, forwarded to a Delegator
      (a forward row naming it), read there, and answered by the Delegator
      in reply to the forward, into the asking session's mailbox, where
      the answer was delivered;
    - NOTICED: a run-scope NOTICE from a Delegator whose copy was given to
      a session at its launch, read by that session, and answered from
      its outbox back to the Delegator, which acknowledged the answer.
    Each is {"shown", "missing", and the ids of its steps}; of several
    candidates, the first one shown, else the one missing least."""
    by_id = {m["message_id"]: m for m in messages}
    collected = {c["message_id"] for c in doc.get("collections") or []
                 if c.get("message_id") and c.get("verdict") == "ADMITTED"}
    deliveries = {}
    for d in doc.get("deliveries") or []:
        deliveries.setdefault(d["message_id"], []).append(d)
    forwards = {}
    for f in doc.get("forwards") or []:
        forwards.setdefault(f["original_message_id"], []).append(f)

    def better(best, trace):
        return best is None or len(trace["missing"]) < len(best["missing"])

    asked = None
    for q in _in_order(messages):
        if not (q["kind"] == "QUESTION" and q["mailbox"].startswith(
                "ENGINEER@") and q["sender"].startswith("SESSION@")):
            continue
        t = {"question": q["message_id"], "asked_by": q["sender"],
             "collected": q["message_id"] in collected,
             "engineer_read": MAIL_READ in _statuses(q),
             "forward": None, "forward_message": None,
             "delegator_read": False, "reply": None,
             "reply_delivered": False, "reply_read": False}
        for f in sorted(forwards.get(q["message_id"]) or [],
                        key=lambda x: (x["created_utc"], x["forward_id"])):
            fm = by_id.get(f["forward_message_id"])
            if fm is None or f["forwarded_by"] != q["mailbox"] or \
                    not fm["mailbox"].startswith("ORCHESTRATOR@"):
                continue
            t.update(forward=f["forward_id"], forward_message=fm["message_id"],
                     delegator_read=MAIL_READ in _statuses(fm))
            for r in _in_order(messages):
                if r.get("in_reply_to") == fm["message_id"] and \
                        r["sender"] == fm["mailbox"] and \
                        r["mailbox"] == q["sender"]:
                    t.update(reply=r["message_id"],
                             reply_delivered=bool(deliveries.get(
                                 r["message_id"])),
                             reply_read=MAIL_READ in _statuses(r))
                    break
            break
        t["missing"] = [step for step, held in (
            ("collected from the session's outbox", t["collected"]),
            ("read by the Engineer", t["engineer_read"]),
            ("forwarded to a Delegator", t["forward"] is not None),
            ("read by the Delegator", t["delegator_read"]),
            ("answered into the asking session's mailbox",
             t["reply"] is not None),
            ("the answer delivered to the session", t["reply_delivered"]))
            if not held]
        t["shown"] = not t["missing"]
        if better(asked, t):
            asked = t
        if t["shown"]:
            break
    noticed = None
    for n in sorted(notices, key=lambda x: (x["created_utc"],
                                            x["notice_id"])):
        if n.get("scope") != "run" or not str(n.get("sender") or "") \
                .startswith("ORCHESTRATOR@"):
            continue
        for c in _in_order(m for m in messages
                           if m.get("notice_id") == n["notice_id"] and
                           m["mailbox"].startswith("SESSION@")):
            launch = sorted(d["delivery_id"] for d in deliveries.get(
                c["message_id"]) or [] if d.get("mode") == "LAUNCH")
            t = {"notice": n["notice_id"], "copy": c["message_id"],
                 "session": c["mailbox"],
                 "launch_delivery": launch[0] if launch else None,
                 "session_read": MAIL_READ in _statuses(c),
                 "answer": None, "answer_collected": False,
                 "acknowledged": False}
            for a in _in_order(messages):
                if a.get("in_reply_to") == c["message_id"] and \
                        a["sender"] == c["mailbox"] and \
                        a["mailbox"] == c["sender"]:
                    t.update(answer=a["message_id"],
                             answer_collected=a["message_id"] in collected,
                             acknowledged="ACKNOWLEDGED" in _statuses(a))
                    break
            t["missing"] = [step for step, held in (
                ("given at its session's launch",
                 t["launch_delivery"] is not None),
                ("read by the session", t["session_read"]),
                ("answered from the session's outbox",
                 t["answer"] is not None and t["answer_collected"]),
                ("the answer acknowledged by the Delegator",
                 t["acknowledged"])) if not held]
            t["shown"] = not t["missing"]
            if better(noticed, t):
                noticed = t
            if t["shown"]:
                break
        if noticed is not None and noticed["shown"]:
            break
    return {
        ASKED: asked or {"shown": False, "missing": [
            "a session's QUESTION in the Engineer's mailbox"]},
        NOTICED: noticed or {"shown": False, "missing": [
            "a Delegator's run-scope NOTICE copied to a session"]}}


def mail_document(doc, items, objective_id):
    """D-TF-82 in a package: one objective's role mail from the
    generation's facts (``doc``, facts/mail.json) and the verifier's MAIL_*
    verdicts (``items``, verdicts/objectives.json's mail). Every message of
    the objective with its lifecycle, deliveries, collection and the
    actions on it; its notices with their intervals and copies; the two
    directions (mail_directions); and the verdict: NOT_APPLICABLE when the
    objective has no mail, FAIL when any of its messages or notices fails a
    check, OPEN when one has no verdict or a direction is not shown, and
    PASS otherwise."""
    messages = [m for m in doc.get("messages") or []
                if m.get("objective_id") == objective_id]
    notices = [n for n in doc.get("notices") or []
               if n.get("objective_id") == objective_id]
    checked = {i["subject"]: i for i in items or [] if i.get("subject")}
    grouped = {"deliveries": {}, "collections": {}, "actions": {}}
    for name in grouped:
        for r in doc.get(name) or []:
            if r.get("message_id"):
                grouped[name].setdefault(r["message_id"], []).append(r)

    def located(kind, key, ident):
        return {"fact": fact("mail.json", "/%s[%s=%s]" % (kind, key, ident)),
                "verdict": verdict("objectives.json", "/mail[subject=%s]"
                                   % ident) if ident in checked else None}

    rows = []
    for m in _in_order(messages):
        mid = m["message_id"]
        item = checked.get(mid) or {}
        rows.append({
            "message_id": mid, "mailbox": m["mailbox"],
            "ordinal": m["ordinal"], "sender": m["sender"],
            "kind": m["kind"], "scope": m.get("scope"),
            "notice_id": m.get("notice_id"),
            "in_reply_to": m.get("in_reply_to"),
            "forward_of": m.get("forward_of"),
            "body_sha256": m["body_sha256"], "status": m["status"],
            "lifecycle": _statuses(m), "read": m.get("read"),
            "deliveries": [[d["delivery_id"], d["mode"], d["delivery_sha256"],
                            d["delivered_utc"]]
                           for d in grouped["deliveries"].get(mid) or []],
            "collected": [[c["collection_id"], c["file_name"],
                           c["file_sha256"]]
                          for c in grouped["collections"].get(mid) or []],
            "actions": [[a["action"], a["actor"], a["reasoning_id"],
                         a["outgoing_message_id"]]
                        for a in grouped["actions"].get(mid) or []],
            "checks": item.get("checks"), "problems": item.get("problems"),
            "located": located("messages", "message_id", mid),
            "source": m.get("source")})
    copies = {}
    for m in messages:
        if m.get("notice_id"):
            copies.setdefault(m["notice_id"], []).append(m["mailbox"])
    notice_rows = []
    for n in sorted(notices, key=lambda x: (x["created_utc"],
                                            x["notice_id"])):
        item = checked.get(n["notice_id"]) or {}
        notice_rows.append({
            "notice_id": n["notice_id"], "sender": n["sender"],
            "scope": n["scope"], "target": n.get("target"),
            "body_sha256": n["body_sha256"],
            "created_utc": n["created_utc"],
            "expires_utc": n.get("expires_utc"),
            "closed_utc": n.get("closed_utc"),
            "closed_status": n.get("closed_status"),
            "intervals": n.get("intervals"),
            "copies": sorted(copies.get(n["notice_id"]) or []),
            "checks": item.get("checks"), "problems": item.get("problems"),
            "located": located("notices", "notice_id", n["notice_id"]),
            "source": n.get("source")})
    directions = mail_directions(messages, notices, doc)
    ids = [r["message_id"] for r in rows] + [n["notice_id"]
                                             for n in notice_rows]
    failing = [[i, checked[i]["problems"]] for i in ids if i in checked
               and "FAIL" in (checked[i].get("checks") or {}).values()]
    unchecked = [i for i in ids if i not in checked]
    if not ids:
        status = "NOT_APPLICABLE"
    elif failing:
        status = "FAIL"
    elif unchecked or not all(d["shown"] for d in directions.values()):
        status = "OPEN"
    else:
        status = "PASS"
    kinds, boxes = {}, {}
    for m in messages:
        kinds[m["kind"]] = kinds.get(m["kind"], 0) + 1
        box = m["mailbox"].partition("@")[0]
        boxes[box] = boxes.get(box, 0) + 1
    return {"messages": rows, "notices": notice_rows,
            "directions": directions,
            "counts": {"messages": len(rows), "by_kind": kinds,
                       "by_mailbox": boxes, "notices": len(notice_rows),
                       "deliveries": sum(len(r["deliveries"]) for r in rows),
                       "collected": sum(len(r["collected"]) for r in rows),
                       "observed_reads": sum(MAIL_READ in r["lifecycle"]
                                             for r in rows)},
            "failing": failing, "unchecked": unchecked, "verdict": status}


# ------------------------------- the publication boundary (work order 4)

PUBLICATION_READINGS = ("PUBLICATION_WAIT_OUTCOME", "PUBLICATION_WAIT_BINDING",
                        "PUBLICATION_WAIT_AUTHORITY",
                        "PUBLICATION_WAIT_CLOSURE", "PUBLICATION_WAIT_RESUME")
PUBLICATION_REQUIREMENT = "D-TF-92"


def _reading_verdict(values):
    return "NOT_APPLICABLE" if not values else "FAIL" if "FAIL" in values \
        else "OPEN" if "OPEN" in values else "PASS"


def publication_document(doc, items, objective_id):
    """D-TF-92 in a package, for one objective: each of its units that
    reached the publication boundary as the facts state it (its sequence,
    verified attempt, candidate, the commit and target its result proposes,
    its permit and the runtime's records of the wait) with the verifier's
    five readings, located in the facts and the verdicts; each reading's
    verdict (NOT_APPLICABLE with no subject, FAIL when one fails, OPEN when
    one is open, PASS otherwise); and which units still wait at the
    boundary. Waiting is apart from stuck, complete and fulfilled."""
    waits = [w for w in doc.get("waits") or []
             if w["objective_id"] == objective_id]
    by_subject = dict((i.get("subject"), i) for i in items or [])
    units = []
    for w in waits:
        i = by_subject.get(w["sequence_id"]) or {}
        effect = w.get("result_effect") or {}
        interval = i.get("interval") or [w["verified_utc"], None, None]
        units.append({
            "node_key": w["node_key"], "node_id": w["node_id"],
            "sequence_id": w["sequence_id"], "attempt_id": w["attempt_id"],
            "run_mode": w["run_mode"], "candidate": w["candidate"],
            "commit": effect.get("new_value"),
            "target": effect.get("target_ref") or w.get("record_target"),
            "verified_utc": w["verified_utc"], "permit": w["permit"],
            "authority_requirement": "PUBLICATION_PERMIT",
            "interval": interval,
            "waiting": bool(i) and interval[1] is None,
            "records": [[r["kind"], r["key"], r["recorded_utc"]]
                        for r in doc.get("records") or []
                        if any(u.get("node_id") == w["node_id"] and
                               u.get("sequence_id") == w["sequence_id"]
                               for u in r.get("units") or [])],
            "checks": i.get("checks") or {},
            "problems": i.get("problems") or [],
            "located": {
                "fact": fact("publication.json",
                             "/waits[sequence_id=%s]" % w["sequence_id"]),
                "verdict": verdict("objectives.json",
                                   "/publication[subject=%s]"
                                   % w["sequence_id"]),
                "source": w.get("source")}})
    readings = {}
    for kind in PUBLICATION_READINGS:
        rows = [{"subject": u["sequence_id"], "verdict": u["checks"][kind]}
                for u in units if u["checks"].get(kind) not in (
                    None, "NOT_APPLICABLE")]
        readings[kind] = {
            "requirement": PUBLICATION_REQUIREMENT,
            "verdict": _reading_verdict([r["verdict"] for r in rows]),
            "items": rows,
            "requirement_row": verdict("reconciliation.json",
                                       "/rows[requirement=%s]"
                                       % PUBLICATION_REQUIREMENT)}
    own = [r["verdict"] for r in readings.values()
           if r["verdict"] != "NOT_APPLICABLE"]
    return {"objective_id": objective_id, "units": units,
            "readings": readings,
            "waiting_at_the_boundary": [u["sequence_id"] for u in units
                                        if u["waiting"]],
            "verdict": _reading_verdict(own)}


# --------------------- engineering semantic completion (work order 5)

ENGINEERING_READINGS = (("ENGINEERING_REVIEW_CURRENT", "D-TF-94"),
                        ("ENGINEERING_FULFILLMENT", "D-TF-94"),
                        ("ENGINEERING_CLOSURE", "D-TF-98"))
ENGINEERING_POLICY = "engineering-review/v1"
ENGINEERING_GIVEN_UP = ("ABANDONED", "DELEGATION_REVOKED")


def engineering_left(doc, items, objective_id):
    """What an engineering objective's reviews leave unaccepted (D-TF-94),
    or None when no run of it was recorded under the engineering-review
    policy: the current designs the verifier derives as REJECTED or
    UNREVIEWED, and the work given up, each named by its sequence."""
    by_subject = dict((i.get("subject"), i) for i in items or [])
    left = None
    for r in (doc or {}).get("runs") or []:
        if r["objective_id"] != objective_id or (r.get("recorded") or {}).get(
                "completion_policy") != ENGINEERING_POLICY:
            continue
        derived = (by_subject.get(r["orchestration_id"]) or {}).get(
            "derived") or {}
        left = left or {"policy": ENGINEERING_POLICY, "rejected": [],
                        "unreviewed": [], "given_up": []}
        for d in derived.get("designs") or []:
            if d["current"] and d["state"] in ("REJECTED", "UNREVIEWED"):
                left[d["state"].lower()].append(d["sequence_id"])
        left["given_up"] += [
            w["sequence_id"] for w in r.get("work") or []
            if w.get("sequence_id") and w.get("state") in ENGINEERING_GIVEN_UP]
    return left


def engineering_document(doc, items, objective_id):
    """D-TF-94 and D-TF-98 in a package, for one objective: each of its
    ENGINEER_ELEVATED runs as the facts state it (its designs and reviews in
    proposal order, its waits for authority, the budget's refusals, the
    outcome the runtime recorded), with the verifier's readings and its
    derivation of each design's governing review, located in the facts and
    the verdicts; the waits it reads as held open by a replaced design; each
    reading's verdict; and the document's. Completing the project, an
    accepting review and the objective fulfilled are three facts."""
    by_subject = dict((i.get("subject"), i) for i in items or [])
    runs = []
    for r in doc.get("runs") or []:
        if r["objective_id"] != objective_id:
            continue
        rid = r["orchestration_id"]
        i = by_subject.get(rid) or {}
        work = r.get("work") or []
        located = {"fact": fact("engineering.json",
                                "/runs[orchestration_id=%s]" % rid),
                   "verdict": verdict("objectives.json",
                                      "/engineering[subject=%s]" % rid)}
        if r.get("recorded_source"):
            located["source"] = r["recorded_source"]
        runs.append({
            "orchestration_id": rid, "run_status": r["run_status"],
            "run_completed_utc": r.get("run_completed_utc"),
            "designs": [[w["sequence_id"], w["record_hash"], w["cycle_id"]]
                        for w in work if w["class"] != "REQUEST_REVIEW"],
            "reviews": [[w["sequence_id"], w["review_of"],
                         (w.get("review") or {}).get("verdict"),
                         (w.get("review") or {}).get("judgment")]
                        for w in work if w["class"] == "REQUEST_REVIEW"],
            "waits": r.get("waits") or [],
            "refused_for_budget": r.get("refused_for_budget") or [],
            "recorded": r.get("recorded"),
            "derived": i.get("derived") or {},
            "checks": i.get("checks") or {},
            "problems": i.get("problems") or [],
            "held_waits": [{
                "subject": w[0], "when": w[2],
                "checks": by_subject[w[0]].get("checks") or {},
                "problems": by_subject[w[0]].get("problems") or [],
                "located": {"verdict": verdict(
                    "objectives.json", "/engineering[subject=%s]" % w[0])}}
                for w in r.get("waits") or [] if w[0] in by_subject],
            "located": located})
    readings = {}
    for kind, rid in ENGINEERING_READINGS:
        rows = [{"subject": subject, "verdict": checks[kind]}
                for x in runs for subject, checks in
                [(x["orchestration_id"], x["checks"])] + [
                    (h["subject"], h["checks"]) for h in x["held_waits"]]
                if checks.get(kind) not in (None, "NOT_APPLICABLE")]
        readings[kind] = {
            "requirement": rid,
            "verdict": _reading_verdict([x["verdict"] for x in rows]),
            "items": rows,
            "requirement_row": verdict("reconciliation.json",
                                       "/rows[requirement=%s]" % rid)}
    own = [x["verdict"] for x in readings.values()
           if x["verdict"] != "NOT_APPLICABLE"]
    return {"objective_id": objective_id, "runs": runs,
            "readings": readings, "verdict": _reading_verdict(own)}


# ------------------------ a source change and its review (work order 5)

CHANGE_POLICY = "change-review/v1"
CHANGE_READINGS = (("CHANGE_REVIEW", "D-TF-100"),
                   ("REVIEW_BEFORE_PUBLICATION", "D-TF-101"),
                   ("SELF_UPDATE_REVIEWED", "D-TF-101"))


def change_left(doc, items, objective_id):
    """What the reviews of an orchestrated objective's source changes leave
    unaccepted (D-TF-100), or None when no run of it was recorded under the
    change-review policy: the changes the verifier derives as REJECTED or
    UNREVIEWED, each named by its unit."""
    by_run = dict((i.get("subject"), i) for i in items or []
                  if i.get("kind") == "run")
    left = None
    for r in (doc or {}).get("runs") or []:
        if r["objective_id"] != objective_id or (r.get("recorded") or {}).get(
                "completion_policy") != CHANGE_POLICY:
            continue
        left = left or {"policy": CHANGE_POLICY, "rejected": [],
                        "unreviewed": []}
        derived = (by_run.get(r["orchestration_id"]) or {}).get(
            "derived") or {}
        for c in derived.get("changes") or []:
            if c[2] in ("REJECTED", "UNREVIEWED"):
                left[c[2].lower()].append(c[0])
    return left


def change_document(doc, items, objective_id):
    """D-TF-100 and D-TF-101 in a package, for one objective: each of its
    orchestrated runs with source changes as the facts state it (the
    changes, their bindings and the bindings of their reviews, the outcome
    the runtime recorded), each of those reviews as the facts state it, and
    the verifier's reading of each run, review and standing grant, located
    in the verdicts; each reading's verdict and the document's. A change
    verified, reviewed, published and fulfilled are four facts."""
    runs, sequences, reviews = [], set(), set()
    for r in doc.get("runs") or []:
        if r["objective_id"] != objective_id:
            continue
        for c in r["changes"]:
            sequences.update(b[0] for b in c["bindings"])
            reviews.update(x[2] for x in c["reviews"])
        runs.append(dict(
            {k: r.get(k) for k in ("orchestration_id", "run_status",
                                   "run_completed_utc", "received",
                                   "recorded")},
            changes=[[c["node_key"], c["status"], c["bindings"],
                      c["reviews"]] for c in r["changes"]],
            located={"fact": fact("changes.json",
                                  "/runs[orchestration_id=%s]"
                                  % r["orchestration_id"])}))
    mine = {("run", r["orchestration_id"]) for r in runs} | {
        ("review", s) for s in reviews} | {("grant", s) for s in sequences}
    subjects = [{"subject": i.get("subject"), "kind": i.get("kind"),
                 "when": i.get("when"), "checks": i.get("checks") or {},
                 "problems": i.get("problems") or [],
                 "derived": i.get("derived") or {},
                 "located": {"verdict": verdict(
                     "objectives.json", "/changes[kind=%s,subject=%s]"
                     % (i.get("kind"), i.get("subject")))}}
                for i in items or []
                if (i.get("kind"), i.get("subject")) in mine]
    readings = {}
    for kind, rid in CHANGE_READINGS:
        rows = [{"subject": s["subject"], "verdict": s["checks"][kind]}
                for s in subjects if s["checks"].get(kind) not in (
                    None, "NOT_APPLICABLE")]
        readings[kind] = {
            "requirement": rid,
            "verdict": _reading_verdict([r["verdict"] for r in rows]),
            "items": rows,
            "requirement_row": verdict("reconciliation.json",
                                       "/rows[requirement=%s]" % rid)}
    own = [r["verdict"] for r in readings.values()
           if r["verdict"] != "NOT_APPLICABLE"]
    return {
        "objective_id": objective_id, "runs": runs,
        "reviews": [{k: r.get(k) for k in (
            "sequence_id", "reviews_record", "before_publication",
            "attempt_id", "specialist_id", "accepted_seq", "accepted_utc",
            "examined", "judgment", "source_revision", "candidate",
            "waits_for_acceptance", "prompt_names_record", "commit_shown")}
            for r in doc.get("reviews") or []
            if r["sequence_id"] in reviews],
        "subjects": subjects, "readings": readings,
        "verdict": _reading_verdict(own)}


# ------------------- the standing scope and self-deployment (work order 5)

SELF_UPDATE_READINGS = (("STANDING_RECEIPT", "D-TF-96"),
                        ("SELF_UPDATE_PUBLICATION", "D-TF-96"),
                        ("SELF_UPDATE_DEPLOYMENT", "D-TF-97"),
                        ("SELF_UPDATE_EFFECTIVE", "D-TF-97"))


# What a package states of each assignment (its row is located beside).
ASSIGNMENT_FIELDS = ("assignment_id", "sequence_id", "attempt_ordinal",
                     "attempt_id", "specialist_id", "seat_id", "capability",
                     "role", "provider", "model", "selection_path",
                     "decided_by", "standing_at_assignment", "status",
                     "outcome", "selected_utc", "settled_utc")


def assignments_of(g, sequence_ids):
    """Who was staffed, how and by whom, for every attempt of these
    sequences. (A unit the authority admitted as another objective's contract
    is named by its sequence, not by its row's objective.)"""
    out = []
    for sid in sequence_ids:
        for row in g.fetch("intelligence.db", "SELECT * FROM"
                           " project_assignments WHERE sequence_id = ? ORDER"
                           " BY attempt_ordinal, assignment_id", (sid,)):
            out.append(dict(
                [(k, row.get(k)) for k in ASSIGNMENT_FIELDS],
                execution_sha256=address_of(
                    (row.get("execution") or "").encode("utf-8")),
                located=g.row_ref("intelligence.db", "project_assignments",
                                  row)))
    return out


def candidate_records(doc, family):
    """The candidates these objectives proposed or came from, and the record
    of each that is a problem's return (D-TF-95)."""
    mine = set(family)
    candidates = [c for c in doc.get("candidates") or []
                  if c["parent_objective_id"] in mine
                  or c.get("objective_id") in mine]
    named = set(c["candidate_id"] for c in candidates)
    return {"candidates": candidates,
            "recurrences": [r for r in doc.get("recurrences") or []
                            if r.get("candidate_id") in named]}


# Work order 5, section 23: the authority each standing grant was made under.
AUTHORITY_MACHINES = ("standing_permit_state", "permit_reservation",
                      "effect_intent", "sequence")


def scope_terms(scope):
    """What a recorded standing scope allows: which repository and branch,
    whose work and of what kind, which paths never, how many publications
    per driver start, and which review comes first."""
    admission = scope.get("admission") or {}
    rule = admission.get("candidates") or {}
    repository = scope.get("repository") or {}
    return {
        "eligible_repository": {k: repository.get(k) for k in (
            "repository_id", "path", "common_dir", "root_commits")},
        "eligible_refs": [repository.get("canonical_ref")],
        "eligible_work": {
            "rule": admission.get("rule"),
            "proposers": rule.get("proposers"),
            "realizations": rule.get("realizations"),
            "finding_classes": rule.get("finding_classes"),
            "component": rule.get("component")},
        "excluded_paths": rule.get("excluded_paths"),
        "publications_per_driver_start": (scope.get("deployment") or {}).get(
            "publications_per_driver_start"),
        "review": (scope.get("review") or {}).get("publication")}


def launch_in_force(launches, when):
    """The newest launch that had started by ``when``, or None."""
    earlier = [l for l in launches if (l.get("started_utc") or "") <= when]
    return max(earlier, key=lambda l: l["started_utc"]) if earlier else None


def authority_records(doc, sources):
    """Section 23: one record per standing grant, in the words of the
    generation's own records. Who configured the authority (the standing
    objective, its recorded scope, and the launch in force with the
    configuration it froze); what it allows; the receipt that made the work
    eligible; the review that accepted the candidate; the grant; the
    permit's uses; the effect intents, with the branch's old and new values;
    the candidate's and the acceptance's receipts; the journal's entries
    from the grant on; and how many publications the launch had left."""
    recorded = dict((s[2], s[1]) for s in doc.get("scopes") or [])
    current = doc.get("scope") or {}
    receipts = dict((r["receipt_id"], r) for r in doc.get("receipts") or [])
    out = []
    for grant in doc.get("grants") or []:
        sid, said = grant["sequence_id"], grant.get("facts") or {}
        launch = launch_in_force(sources["launches"], grant["recorded_utc"])
        receipt = receipts.get(said.get("basis"))
        permit = grant.get("permit") or {}
        effects = sources["intents"].get(sid) or []
        about = set([sid])
        for e in effects:
            about.update(x for x in (e["intent_id"], e["reservation_id"])
                         if x)
        out.append({
            "sequence_id": sid,
            "objective_id": grant.get("origin_objective_id"),
            "configured_by": {
                "standing_objective": sources["standing"],
                "scope_sha256": said.get("scope_sha256"),
                "scope_recorded_utc": recorded.get(said.get("scope_sha256")),
                "launch": None if launch is None else {
                    "launch_id": launch["launch_id"],
                    "started_utc": launch["started_utc"],
                    "revision": (launch.get("code") or {}).get("revision"),
                    "configuration": launch.get("configuration_address"),
                    "self_update": sources["self_update"](launch),
                    "located": launch.get("source")}},
            "scope": scope_terms(current.get("scope") or {})
            if current.get("scope_sha256") == said.get("scope_sha256")
            else None,
            "received": None if receipt is None else {
                "receipt_id": receipt["receipt_id"],
                "candidate_id": receipt["candidate_id"],
                "finding_ids": receipt["finding_ids"],
                "rule": receipt["rule"],
                "created_utc": receipt["created_utc"],
                "located": receipt.get("source")},
            "review": said.get("review"),
            "grant": {
                "event_key": grant["event_key"],
                "recorded_utc": grant["recorded_utc"],
                "rule": said.get("rule"), "basis": said.get("basis"),
                "attempt_id": said.get("attempt_id"),
                "target_ref": said.get("target_ref"),
                "expected_old": said.get("expected_old"),
                "new_value": said.get("new_value"),
                "changes": grant.get("changes"),
                "located": grant.get("source")},
            "permit": grant.get("permit"),
            "effects": effects,
            "candidate": sources["candidates"].get(sid),
            "acceptance": sources["acceptances"].get(sid),
            "journal": [e for e in sources["journal"]
                        if e["subject_id"] in about and
                        permit.get("granted_seq") is not None and
                        e["seq"] >= permit["granted_seq"]],
            "remaining": said.get("left")})
    return out


def self_update_document(doc, items, authority=()):
    """D-TF-96 and D-TF-97 in a package: the standing objective and its
    scope; each receipt, standing grant and self-update as the facts state
    them, with the verifier's readings of each subject, located in the
    verdicts; each reading's verdict and the document's. Publication,
    deployment and effectiveness are three facts. ``authority`` is each
    grant's authority record (authority_records)."""
    subjects = []
    for i in items or []:
        subjects.append({
            "subject": i.get("subject"), "kind": i.get("kind"),
            "when": i.get("when"), "checks": i.get("checks") or {},
            "problems": i.get("problems") or [],
            "derived": i.get("derived") or {},
            "located": {"verdict": verdict(
                "objectives.json", "/self_update[subject=%s]"
                % i.get("subject"))}})
    readings = {}
    for kind, rid in SELF_UPDATE_READINGS:
        rows = [{"subject": s["subject"], "verdict": s["checks"][kind]}
                for s in subjects if s["checks"].get(kind) not in (
                    None, "NOT_APPLICABLE")]
        readings[kind] = {
            "requirement": rid,
            "verdict": _reading_verdict([r["verdict"] for r in rows]),
            "items": rows,
            "requirement_row": verdict("reconciliation.json",
                                       "/rows[requirement=%s]" % rid)}
    own = [r["verdict"] for r in readings.values()
           if r["verdict"] != "NOT_APPLICABLE"]
    return {
        "standing": doc.get("standing"),
        "scope_sha256": (doc.get("scope") or {}).get("scope_sha256"),
        "scopes": doc.get("scopes") or [],
        "receipts": [[r["receipt_id"], r["candidate_id"], r["objective_id"],
                      r["component"], r["created_utc"]]
                     for r in doc.get("receipts") or []],
        "grants": [[g["sequence_id"], g.get("origin_objective_id"),
                    (g.get("facts") or {}).get("basis"), g["recorded_utc"]]
                   for g in doc.get("grants") or []],
        "deployments": [[e["kind"], e["subject_id"], e["recorded_utc"]]
                        for e in doc.get("deployments") or []],
        "authority": list(authority),
        "subjects": subjects, "readings": readings,
        "verdict": _reading_verdict(own)}


# --------------------------------- the authority plane (work order 6)

# Each reading and the requirement row it is the production evidence of.
AUTHORITY_READINGS = (("PUBLICATION_REQUEST", "D-TF-110"),
                      ("PUBLICATION_AUTHORITY_SOURCE", "D-TF-111"),
                      ("PUBLICATION_PERMIT_DERIVATION", "D-TF-111"),
                      ("DELEGATION_PUBLICATION_SCOPE", "D-TF-112"),
                      ("PUBLICATION_AUTHORIZATION_BINDING", "D-TF-113"),
                      ("REVIEW_EVIDENCE_GROUNDING", "D-TF-114"),
                      ("REVIEW_OBLIGATION", "D-TF-115"),
                      ("REVIEW_POLICY_RESULT", "D-TF-116"),
                      ("DEMONSTRATION_CURRENT_SUPPORT", "D-TF-117"),
                      ("SEAT_CURRENT_SUPPORT", "D-TF-117"),
                      ("STEWARDSHIP_TRIGGER", "D-TF-118"),
                      ("ASSIGNMENT_OCCUPANCY", "D-TF-119"),
                      ("RETRY_CONTRACT", "D-TF-120"))
# Seat support belongs to the whole organization, not to one objective.
ORGANIZATION_READINGS = ("DEMONSTRATION_CURRENT_SUPPORT",
                         "SEAT_CURRENT_SUPPORT", "STEWARDSHIP_TRIGGER")


def authority_scope(rows, objective_id):
    """An objective's part of the authority facts, by one rule the validator
    applies too: the sequences its admitted proposals name, its runs, and
    the assignments of those sequences. ``rows(sql, args)`` reads the
    generation's copy of intelligence.db."""
    sequences = sorted(set(r["sequence_id"] for r in rows(
        "SELECT sequence_id FROM proposals WHERE objective_id = ? AND"
        " status = 'ADMITTED' AND sequence_id IS NOT NULL",
        (objective_id,))))
    runs = sorted(r["orchestration_id"] for r in rows(
        "SELECT orchestration_id FROM orchestration_runs WHERE"
        " objective_id = ?", (objective_id,)))
    mine = set(sequences)
    assignments = sorted(r["assignment_id"] for r in rows(
        "SELECT assignment_id, sequence_id FROM project_assignments", ())
        if r["sequence_id"] in mine)
    return {"objective_id": objective_id, "sequences": sequences,
            "runs": runs, "assignments": assignments}


def authority_facts(doc, scope):
    """The authority facts of one objective's scope: its requests and their
    evaluations, its permits with the sources they came from (a standing
    allowance, or an operator authorization with every entry it names), its
    permit counters and publication intents, its reviews bound to
    obligations, its runs' recorded policy results, and its assignments'
    places; and the organization's seat-support changes, their triggers and
    the demotions they caused."""
    seqs = set(scope["sequences"])
    runs = set(scope["runs"])
    assignments = set(scope["assignments"])
    requests = [q for q in doc.get("requests") or []
                if q["sequence_id"] in seqs]
    asked = set(q["request_id"] for q in requests)
    permits = [p for p in doc.get("permits") or []
               if p["sequence_id"] in seqs]
    sources = set(p["source_id"] for p in permits)
    return {
        "requests": requests,
        "evaluations": [e for e in doc.get("evaluations") or []
                        if e.get("request_id") in asked],
        "permits": permits,
        "allowances": [a for a in doc.get("allowances") or []
                       if a["allowance_id"] in sources],
        "authorizations": [
            a for a in doc.get("authorizations") or []
            if any(e["sequence_id"] in seqs or e["entry_id"] in sources
                   for e in a.get("entries") or [])],
        "permit_state": [c for c in doc.get("permit_state") or []
                         if c["sequence_id"] in seqs],
        "intents": [i for i in doc.get("intents") or []
                    if i["sequence_id"] in seqs],
        "reviews": [r for r in doc.get("reviews") or []
                    if r["sequence_id"] in seqs],
        "run_policy_results": [r for r in doc.get("run_policy_results")
                               or [] if r["run"] in runs],
        "support_changes": list(doc.get("support_changes") or []),
        "support_triggers": list(doc.get("support_triggers") or []),
        "support_demotions": list(doc.get("support_demotions") or []),
        "occupancy": [a for a in doc.get("occupancy") or []
                      if a["assignment_id"] in assignments],
        "retries": [r for r in doc.get("retries") or []
                    if r["replaced_sequence"] in seqs]}


def authority_subjects(facts):
    """The subjects the verifier names for one objective's facts (its
    readings of the organization's seat support are all kept)."""
    out = set(q["request_id"] for q in facts["requests"])
    for p in facts["permits"]:
        out.update((p["permit_id"], "permit:" + p["permit_id"],
                    p["source_id"]))
    out.update(a["authorization_id"] for a in facts["authorizations"])
    out.update(c["sequence_id"] for c in facts["permit_state"])
    for r in facts["reviews"]:
        out.add(r["sequence_id"])
        out.add((r.get("obligation") or {}).get("obligation_id"))
    out.update("run:%s:%s" % (r["run"], r["node_key"])
               for r in facts["run_policy_results"])
    out.update(a["assignment_id"] for a in facts["occupancy"])
    out.update(r["proposal_id"] for r in facts.get("retries") or [])
    out.discard(None)
    return out


def authority_kind(item):
    """The one reading an authority item is."""
    return sorted(item.get("checks") or {})[0]


def authority_document(objective_id, facts, items):
    """D-TF-110 to D-TF-119 in a package: one objective's authority facts,
    each verifier reading of them (located in the verdicts), each reading's
    verdict with its requirement row, and the document's verdict."""
    subjects = authority_subjects(facts)
    kept = [i for i in items or []
            if authority_kind(i) in ORGANIZATION_READINGS
            or i.get("subject") in subjects]
    stated = [{"kind": authority_kind(i), "subject": i.get("subject"),
               "when": i.get("when"), "checks": i.get("checks") or {},
               "problems": i.get("problems") or [],
               "derived": i.get("derived") or {},
               "located": {"verdict": verdict(
                   "objectives.json", "/authority[subject=%s]"
                   % i.get("subject"))}}
              for i in sorted(kept, key=lambda i: (
                  authority_kind(i), str(i.get("subject"))))]
    readings = {}
    for kind, rid in AUTHORITY_READINGS:
        rows = [{"subject": s["subject"], "verdict": s["checks"][kind]}
                for s in stated if s["kind"] == kind]
        readings[kind] = {
            "requirement": rid,
            "verdict": _reading_verdict([r["verdict"] for r in rows]),
            "items": rows,
            "requirement_row": verdict("reconciliation.json",
                                       "/rows[requirement=%s]" % rid)}
    own = [r["verdict"] for r in readings.values()
           if r["verdict"] != "NOT_APPLICABLE"]
    return {"objective_id": objective_id, "facts": facts,
            "subjects": stated, "readings": readings,
            "verdict": _reading_verdict(own)}


# --------------------------------------- the Research Fabric (work order 7)

# Each research reading and the requirement row it is the production
# evidence of.
RESEARCH_READINGS = (("RESEARCH_QUESTION", "D-TF-123"),
                     ("RESEARCH_FANOUT", "D-TF-123"),
                     ("RESEARCH_BUDGET", "D-TF-124"),
                     ("SESSION_CONTEXT_PROFILE", "D-TF-125"),
                     ("RESEARCH_CATALOG", "D-TF-126"),
                     ("REVIEW_PACKET", "D-TF-127"),
                     ("EVIDENCE_REFERENCE", "D-TF-128"),
                     ("RESEARCH_DATABASE_SNAPSHOT", "D-TF-129"),
                     ("RESEARCH_TERMINAL_ISOLATION", "D-TF-130"),
                     ("RESEARCH_ROUTE", "D-TF-131"),
                     ("EXTERNAL_EVIDENCE", "D-TF-132"),
                     ("CORROBORATION", "D-TF-134"),
                     ("RESEARCH_STREAM_INDEPENDENCE", "D-TF-137"),
                     ("RESEARCH_CONSUMPTION", "D-TF-138"),
                     ("RESEARCH_CONTEXT_EFFECTIVENESS", "D-TF-139"),
                     ("RESEARCH_PACKET_FRESHNESS", "D-TF-140"))


def research_scope(doc, objective_id):
    """An objective's part of the research facts, by one rule the validator
    applies too: its questions, their launches' attempts, and the
    snapshots, profiles and catalogs those launches name."""
    mine = sorted(q["question_id"] for q in doc.get("questions") or []
                  if q["objective_id"] == objective_id)
    launches = [x for x in doc.get("launches") or []
                if x["question_id"] in set(mine)]
    return {"objective_id": objective_id, "questions": mine,
            "attempts": sorted(x["attempt_id"] for x in launches),
            "snapshots": sorted({x["snapshot_id"] for x in launches
                                 if x.get("snapshot_id")}),
            "profiles": sorted({x["profile_id"] for x in launches
                                if x.get("profile_id")}),
            "catalogs": sorted({x["catalog_id"] for x in launches
                                if x.get("catalog_id")})}


def research_facts(doc, scope):
    """The research facts of one objective's scope."""
    qs = set(scope["questions"])
    atts = set(scope["attempts"])
    packets = [p for p in doc.get("packets") or [] if p["question_id"] in qs]
    views = [v for v in doc.get("views") or [] if v["question_id"] in qs]
    return {
        "questions": [q for q in doc.get("questions") or []
                      if q["question_id"] in qs],
        "budgets": [b for b in doc.get("budgets") or []
                    if b["objective_id"] == scope["objective_id"]],
        "units": [u for u in doc.get("units") or []
                  if u["question_id"] in qs],
        "catalogs": [c for c in doc.get("catalogs") or []
                     if c["catalog_id"] in set(scope["catalogs"])],
        "snapshots": [s for s in doc.get("snapshots") or []
                      if s["snapshot_id"] in set(scope["snapshots"])],
        "profiles": [p for p in doc.get("profiles") or []
                     if p["profile_id"] in set(scope["profiles"])],
        "launches": [x for x in doc.get("launches") or []
                     if x["attempt_id"] in atts],
        "packets": packets, "views": views,
        "consumption": [c for c in doc.get("consumption") or []
                        if c["question_id"] in qs],
        "terminals": [t for t in doc.get("terminals") or []
                      if t["holder_attempt"] in atts]}


def research_subjects(facts):
    """The subjects the verifier names for one objective's research."""
    out = set()
    for q in facts["questions"]:
        out.update((q["question_id"], q["objective_id"]))
    out.update(b["budget_id"] for b in facts["budgets"])
    out.update(c["catalog_id"] for c in facts["catalogs"])
    out.update(s["snapshot_id"] for s in facts["snapshots"])
    out.update(p["profile_id"] for p in facts["profiles"])
    out.update(x["attempt_id"] for x in facts["launches"])
    out.update(p["packet_id"] for p in facts["packets"])
    out.update(v["view_id"] for v in facts["views"])
    out.update(c["consumption_id"] for c in facts["consumption"])
    return out


def research_document(objective_id, facts, items):
    """Work order 7 in a package: one objective's research facts (its
    questions, units, launches, packets, views, consumption, and the
    snapshots, profiles and catalogs they name), each verifier reading of
    them, each reading's verdict with its requirement row, and the
    document's verdict."""
    subjects = research_subjects(facts)
    kept = [i for i in items or [] if i.get("subject") in subjects]
    stated = [{"kind": authority_kind(i), "subject": i.get("subject"),
               "when": i.get("when"), "checks": i.get("checks") or {},
               "problems": i.get("problems") or [],
               "located": {"verdict": verdict(
                   "objectives.json", "/research[subject=%s]"
                   % i.get("subject"))}}
              for i in sorted(kept, key=lambda i: (
                  authority_kind(i), str(i.get("subject"))))]
    readings = {}
    for kind, rid in RESEARCH_READINGS:
        rows = [{"subject": s["subject"], "verdict": s["checks"][kind]}
                for s in stated if s["kind"] == kind]
        readings[kind] = {
            "requirement": rid,
            "verdict": _reading_verdict([r["verdict"] for r in rows]),
            "items": rows,
            "requirement_row": verdict("reconciliation.json",
                                       "/rows[requirement=%s]" % rid)}
    own = [r["verdict"] for r in readings.values()
           if r["verdict"] != "NOT_APPLICABLE"]
    return {"objective_id": objective_id, "facts": facts,
            "subjects": stated, "readings": readings,
            "verdict": _reading_verdict(own)}


# ------------------------------------- objective realization (2026-12-02)

# Each reading, the requirement row it is the production evidence of, and
# the facts collection and key its subjects are stated under.
REALIZATION_READINGS = (
    ("OBJECTIVE_REALIZATION", "D-TF-84"),
    ("ENGINEERING_ROUTE", "D-TF-85"),
    ("ENGINEERING_REASONING_APPLIED", "D-TF-85"),
    ("DESIGN_CONSTRAINTS", "D-TF-86"),
    ("ORCHESTRATION_ROUTE", "D-TF-87"),
    ("FINDING_OWNERSHIP", "D-TF-88"),
    ("OBJECTIVE_CANDIDATE", "D-TF-89"),
    ("OBJECTIVE_PROMOTION", "D-TF-89"),
    ("OBJECTIVE_DEDUPLICATION", "D-TF-89"),
    ("OBJECTIVE_RELATION", "D-TF-89"),
    # Work order 5, sections 14 and 29.
    ("OBJECTIVE_RECURRENCE", "D-TF-95"),
    ("CANDIDATE_CONSTRAINTS", "D-TF-108"),
)
_REALIZATION_KEYS = (("decisions", "decision_id"),
                     ("held_inputs", "input_id"),
                     ("runs", "orchestration_id"),
                     ("design_requests", "request_id"),
                     ("findings", "finding_id"),
                     ("candidates", "candidate_id"),
                     ("relations", "relation_id"))


def finding_objective(doc, f):
    """The objective a finding is about: its owner's, else the first
    proposal that claimed its sequence, else the run its sequence's unit
    belongs to."""
    if f.get("owner"):
        return f["owner"].get("objective_id")
    for c in doc.get("sequence_claims") or []:
        if c[0] == f.get("sequence_id"):
            return c[1]
    runs = {r["orchestration_id"]: r["objective_id"]
            for r in doc.get("runs") or []}
    for seq, _node, run in doc.get("bindings") or []:
        if seq == f.get("sequence_id"):
            return runs.get(run)
    return None


def realization_subjects(doc, objective_id):
    """Every subject of the realization readings that belongs to one
    objective, each with the facts collection, key and source row it is
    stated under."""
    oid, out = objective_id, {}

    def add(collection, key, row):
        out[row[key]] = {"collection": collection, "key": key,
                         "source": row.get("source")}

    for collection, key in _REALIZATION_KEYS:
        for row in doc.get(collection) or []:
            mine = (row.get("objective_id") == oid
                    if collection in ("decisions", "held_inputs", "runs",
                                      "design_requests")
                    else finding_objective(doc, row) == oid
                    if collection == "findings"
                    else oid in (row.get("parent_objective_id"),
                                 row.get("objective_id"))
                    if collection == "candidates"
                    else oid in (row.get("parent_objective_id"),
                                 row.get("child_objective_id")))
            if mine:
                add(collection, key, row)
    for p in doc.get("planning_inputs") or []:
        if p["objective_id"] == oid:
            out["%s@cycle:%s" % (oid, p["cycle_id"])] = {
                "collection": "planning_inputs",
                "key": "cycle_id=%s][objective_id" % p["cycle_id"],
                "source": p.get("source")}
    return out


def objective_family(doc, objective_id):
    """The objective and every objective a relation joins to it, either
    way and through others: the objectives its findings became, and the
    one it came from."""
    family, todo = {objective_id}, [objective_id]
    relations = doc.get("relations") or []
    while todo:
        current = todo.pop()
        for r in relations:
            for a, b in ((r["parent_objective_id"], r["child_objective_id"]),
                         (r["child_objective_id"], r["parent_objective_id"])):
                if a == current and b not in family:
                    family.add(b)
                    todo.append(b)
    return sorted(family)


def realization_document(doc, items, objective_id):
    """The work order's readings in a package, for one objective and the
    objectives related to it (objective_family): for each reading, its
    requirement row, each subject of those objectives with the verifier's
    verdict and problems, located in the facts (with the row they were read
    from) and in the verdicts; and the reading's verdict: NOT_APPLICABLE
    when there is no subject of it, FAIL when one fails, OPEN when one is
    open or has no verdict, PASS otherwise."""
    family = objective_family(doc, objective_id)
    subjects = {}
    for member in family:
        subjects.update(realization_subjects(doc, member))
    body = _realization_readings(doc, items, family, subjects)
    body["family"] = family
    return body


def _realization_readings(doc, items, family, subjects):
    readings = {}
    for kind, rid in REALIZATION_READINGS:
        rows = []
        for i in items or []:
            subject = str(i.get("subject"))
            member = next((m for m in family
                           if subject.startswith("%s@cycle:" % m)), None)
            if kind not in (i.get("checks") or {}) or not (
                    subject in subjects or member):
                continue
            where = subjects.get(subject) or {
                "collection": "planning_inputs",
                "key": "cycle_id=%s][objective_id" % subject.rsplit(":", 1)[
                    -1], "source": None}
            rows.append({
                "subject": subject, "verdict": i["checks"][kind],
                "problems": i.get("problems") or [], "when": i.get("when"),
                "located": {
                    "fact": fact("realization.json", "/%s[%s=%s]" % (
                        where["collection"], where["key"],
                        subject.split("@cycle:", 1)[0]
                        if where["collection"] == "planning_inputs"
                        else subject)),
                    "verdict": verdict("objectives.json",
                                       "/realization[subject=%s]" % subject),
                    "source": where["source"]}})
        rows.sort(key=lambda r: (r["when"] or "", r["subject"]))
        values = [r["verdict"] for r in rows]
        status = "NOT_APPLICABLE" if not rows else "FAIL" \
            if "FAIL" in values else "OPEN" if "OPEN" in values else "PASS"
        readings[kind] = {"requirement": rid, "verdict": status,
                          "items": rows,
                          "requirement_row": verdict(
                              "reconciliation.json",
                              "/rows[requirement=%s]" % rid)}
    declared = dict((o["objective_id"], o.get("realization"))
                    for o in doc.get("objectives") or [])
    return {"realization": dict((member, {
                "declared": declared.get(member),
                "routed": [[d["decision_id"], d["policy_id"],
                            d["elevation_mode"]]
                           for d in doc.get("decisions") or []
                           if d["objective_id"] == member],
                "held": [h["input_id"] for h in doc.get("held_inputs") or []
                         if h["objective_id"] == member]})
                for member in family),
            "readings": readings,
            "subjects": len(subjects),
            "verdict": "FAIL" if any(r["verdict"] == "FAIL"
                                     for r in readings.values())
            else "OPEN" if any(r["verdict"] == "OPEN"
                               for r in readings.values())
            else "NOT_APPLICABLE" if all(r["verdict"] == "NOT_APPLICABLE"
                                         for r in readings.values())
            else "PASS"}


# ------------------------------------------------------------ the documents

class Package:

    def __init__(self, g, objective_id, out):
        self.g, self.o = g, Objective(g, objective_id)
        self.out = os.path.abspath(out)
        os.makedirs(self.out, exist_ok=True)
        self.written = []
        self.objects = {}

    def emit(self, name, body):
        doc = {"package": PACKAGE_ID, "document": name,
               "generation": self.g.gid, "objective_id": self.o.oid}
        doc.update(body)
        with open(os.path.join(self.out, name), "w", encoding="utf-8",
                  newline="\n") as fh:
            json.dump(doc, fh, sort_keys=True, indent=1, ensure_ascii=False)
            fh.write("\n")
        self.written.append(name)
        return doc

    def cas(self, address, role, produced_by=None):
        ref = self.g.cas(address, role, produced_by)
        if ref["cas"]:
            self.objects.setdefault(ref["cas"], dict(ref, roles=[]))
            if role not in self.objects[ref["cas"]]["roles"]:
                self.objects[ref["cas"]]["roles"].append(role)
        return ref

    # -- identity -----------------------------------------------------------
    def identity(self):
        g = self.g
        gen = g.generation
        self.emit("generation.json", {"record": gen,
                                      "located": fact("generation.json", "")})
        self.emit("snapshot_identity.json", {
            "snapshot": gen["snapshot"], "bounds": gen["bounds"],
            "guard": gen["guard"], "freeze": gen["freeze"],
            "authority_journal_head": gen["authority_journal_head"],
            "copies": {n: g.facts["scan.json"]["sources"][n]["path"]
                       for n in X.DATABASES},
            "located": fact("generation.json", "/snapshot")})
        reqs = g.facts["scan.json"]["requirements"]
        eras = g.facts["scan.json"]["eras"]
        files, sources = [], []
        for r in reqs:
            raw = requirement_bytes(gen, g.repo, r["file"])
            doc = json.loads(raw.decode("utf-8"))
            files.append({"id": r["id"], "file": r["file"],
                          "sha256": address_of(raw), "content": doc,
                          "era": eras.get(r["id"]),
                          "located": fact("scan.json", "/requirements")})
            era = eras.get(r["id"]) or {}
            for ph in doc.get("mechanism") or []:
                for which in ("commit", "parent"):
                    commit = era.get(which)
                    if not commit:
                        continue
                    blob = (X.git(g.repo, "rev-parse", "%s:%s" % (
                        commit, ph["path"])) or "").strip() or None
                    tree = (X.git(g.repo, "rev-parse", commit + "^{tree}")
                            or "").strip() or None
                    sources.append({"requirement": r["id"], "role": which,
                                    "commit": commit, "tree": tree,
                                    "path": ph["path"], "blob": blob})
        self.emit("requirement.json", {"requirements": files})
        self.emit("source_identity.json", {
            "scanned_repository": gen["source"],
            "runtime_code": gen.get("runtime_code"),
            "tools": gen["tools"], "requirement_sources": sources,
            "located": fact("generation.json", "/source")})

    # -- rows -----------------------------------------------------------------
    def records(self):
        g, o = self.g, self.o
        obj = g.one("intelligence.db", "SELECT * FROM objectives WHERE"
                    " objective_id = ?", (o.oid,))
        budget = g.one("intelligence.db", "SELECT * FROM objective_budgets"
                       " WHERE objective_id = ?", (o.oid,))
        self.emit("objective.json", {
            "objective": {"status": obj["status"],
                          "created_utc": obj["created_utc"],
                          "completed_utc": obj["completed_utc"],
                          "text_sha256": address_of(
                              (obj.get("text") or "").encode("utf-8")),
                          "located": g.row_ref("intelligence.db", "objectives",
                                               obj)},
            "budget": None if budget is None else dict(
                {k: budget[k] for k in budget if k.startswith("max_")},
                located=g.row_ref("intelligence.db", "objective_budgets",
                                  budget))})
        runs = []
        for r in o.runs:
            row = g.one("intelligence.db", "SELECT * FROM orchestration_runs"
                        " WHERE orchestration_id = ?", (r["orchestration_id"],))
            runs.append({"orchestration_id": r["orchestration_id"],
                         "status": row["status"], "mode": row["mode"],
                         "created_utc": row["created_utc"],
                         "completed_utc": row["completed_utc"],
                         "located": g.row_ref("intelligence.db",
                                              "orchestration_runs", row)})
        self.emit("orchestration_run.json", {"runs": runs})
        nodes, bindings = [], []
        for n in sorted(o.nodes.values(), key=lambda n: n["node_key"]):
            row = g.one("intelligence.db", "SELECT * FROM orchestration_nodes"
                        " WHERE node_id = ?", (n["node_id"],))
            nodes.append({"node_id": n["node_id"], "node_key": n["node_key"],
                          "status": row["status"],
                          "realization_kind": row["realization_kind"],
                          "description_sha256": address_of(
                              (row.get("description") or "").encode("utf-8")),
                          "located": g.row_ref("intelligence.db",
                                               "orchestration_nodes", row)})
            for b in o.bindings(n):
                brow = g.one("intelligence.db", "SELECT * FROM"
                             " orchestration_authority_bindings WHERE"
                             " binding_id = ?", (b["binding_id"],))
                bindings.append({
                    "node_key": n["node_key"],
                    "binding_ordinal": b["binding_ordinal"],
                    "sequence_id": brow["sequence_id"],
                    "status": brow["status"], "bound_utc": brow["bound_utc"],
                    "superseded_utc": brow.get("superseded_utc"),
                    "located": g.row_ref("intelligence.db",
                                         "orchestration_authority_bindings",
                                         brow)})
        self.emit("orchestration_nodes.json", {
            "nodes": nodes,
            # The unit the revision documents are about, its reviewer, and
            # every node a decision of the run names.
            "revised_unit": (o.unit or {}).get("node_key"),
            "reviewer": (o.reviewer or {}).get("node_key"),
            "nodes_named_by_decisions": o.units_named})
        self.emit("authority_bindings.json", {"bindings": bindings})
        self.emit("assignments.json", {
            "assignments": assignments_of(g, o.sequence_ids)})
        attempts, verifs, receipts, accepted = [], [], [], []
        for sid in o.sequence_ids:
            srow = g.one("autobot.db", "SELECT * FROM sequences WHERE"
                         " sequence_id = ?", (sid,))
            for a in g.fetch("autobot.db", "SELECT * FROM attempts WHERE"
                             " sequence_id = ? ORDER BY created_utc", (sid,)):
                attempts.append({
                    "attempt_id": a["attempt_id"], "sequence_id": sid,
                    "state": a["state"], "created_utc": a["created_utc"],
                    "binding": o.binding_of_seq.get(sid),
                    "sequence_state": srow["state"] if srow else None,
                    "located": g.row_ref("autobot.db", "attempts", a)})
                for v in g.fetch("autobot.db", "SELECT * FROM"
                                 " attempt_verifications WHERE attempt_id = ?"
                                 " ORDER BY assertion_id", (a["attempt_id"],)):
                    verifs.append({
                        "attempt_id": a["attempt_id"],
                        "assertion_id": v["assertion_id"],
                        "outcome": v["outcome"],
                        "receipt": self.cas(v["receipt_sha256"],
                                            "verification receipt",
                                            {"attempt_id": a["attempt_id"]}),
                        "located": g.row_ref("autobot.db",
                                             "attempt_verifications", v)})
                for r in g.fetch("autobot.db", "SELECT * FROM attempt_receipts"
                                 " WHERE attempt_id = ? ORDER BY admitted_utc",
                                 (a["attempt_id"],)):
                    receipts.append({
                        "attempt_id": a["attempt_id"],
                        "completeness": r["completeness"],
                        "receipt": self.cas(r["content_sha256"],
                                            "attempt receipt",
                                            {"attempt_id": a["attempt_id"]}),
                        "located": g.row_ref("autobot.db", "attempt_receipts",
                                             r)})
            acc = (o.seq.get(sid) or {}).get("acceptance")
            if acc:
                entry = g.one("autobot.db", "SELECT * FROM transition_journal"
                              " WHERE seq = ?", (acc[0],))
                accepted.append({
                    "sequence_id": sid, "binding": o.binding_of_seq.get(sid),
                    "journal_seq": acc[0], "entry_hash": acc[1],
                    "rule": acc[2], "appended_utc": acc[3],
                    "located": g.row_ref("autobot.db", "transition_journal",
                                         entry, ["seq", "entry_hash",
                                                 "payload", "appended_utc"])
                    if entry else None})
        self.emit("attempts.json", {"attempts": attempts})
        self.emit("verification_receipts.json", {"verifications": verifs,
                                                 "receipts": receipts})
        self.emit("acceptance_receipts.json", {"acceptances": accepted})
        journal = g.facts["journal.json"]
        # A journal entry names its subject by machine and subject_id: the
        # objective's sequences and their attempts.
        mine = set(o.sequence_ids) | {a["attempt_id"] for a in attempts}
        entries = []
        for e in g.fetch("autobot.db", "SELECT seq, entry_hash, previous_hash,"
                         " payload, appended_utc FROM transition_journal"
                         " ORDER BY seq"):
            payload = X.loads(e["payload"], {}) or {}
            if payload.get("subject_id") in mine:
                entries.append({"seq": e["seq"], "entry_hash": e["entry_hash"],
                                "previous_hash": e["previous_hash"],
                                "appended_utc": e["appended_utc"],
                                "machine": payload.get("machine"),
                                "rule": payload.get("rule"),
                                "subject_id": payload.get("subject_id")})
        self.emit("transition_journal.json", {
            "head": journal["head"], "count": journal["count"],
            "chain_ok": journal["chain_ok"], "entries": entries,
            "located": fact("journal.json", "/chain")})

    # -- sessions and terminals (D-TF-71) ------------------------------------
    def sessions(self):
        g, o = self.g, self.o
        rows, usage = [], []
        era71 = (g.facts["scan.json"]["eras"].get("D-TF-71") or {}).get(
            "start_utc")
        for sid in o.sequence_ids:
            for aid in (o.seq.get(sid) or {}).get("attempts") or []:
                s = o.sessions.get(aid)
                if not s:
                    continue
                st = o.stagings.get(aid) or {}
                tr = s.get("transcript") or {}
                rows.append({
                    "attempt_id": aid, "sequence_id": sid,
                    "binding": o.binding_of_seq.get(sid),
                    "provider": (s.get("call") or {}).get("provider"),
                    "role": (s.get("call") or {}).get("role"),
                    "session_id": (s.get("call") or {}).get(
                        "native_session_id"),
                    "transcript": self.cas((s.get("witnesses") or {}).get(
                        "obj-13"), "transcript", {"attempt_id": aid}),
                    "cwd": tr.get("cwd"), "format": tr.get("format"),
                    "worktree": st.get("worktree"),
                    "terminal": s.get("terminal"),
                    "staged_inputs": [{"name": f["name"],
                                       "content_sha256": f["content_sha256"],
                                       "kind": f["kind"]}
                                      for f in st.get("files") or []],
                    "governed_calls": len(tr.get("governed_calls") or []),
                    "gate_decisions_admitted": len((s.get("gate") or {}).get(
                        "admitted") or []),
                    "result": self.cas((s.get("artifact") or {}).get(
                        "content_sha256"), "result", {"attempt_id": aid}),
                    "judgment": (s.get("result") or {}).get("judgment"),
                    "located": s["source"],
                    "facts": fact("sessions.json", "/sessions[attempt_id=%s]"
                                  % aid)})
                if not era71 or s["created_utc"] < era71:
                    continue
                usage.append(self._terminal_usage(s, st))
        self.emit("sessions.json", {"sessions": rows})
        self.emit("terminal_usage.json", {
            "requirement": "D-TF-71", "era_start_utc": era71,
            "sessions": usage,
            "not_judged": [[u["attempt_id"], u["verdict"], u["not_judged"]]
                           for u in usage if u.get("not_judged")],
            "verdict": terminal_document_verdict(
                [u["verdict"] for u in usage])})

    def _terminal_usage(self, s, st):
        g = self.g
        aid = s["attempt_id"]
        arow = g.one("intelligence.db", "SELECT * FROM project_assignments"
                     " WHERE attempt_id = ?", (aid,))
        execution = X.loads((arow or {}).get("execution"), {}) or {}
        lent = execution.get("terminal") or {}
        reported = (execution.get("terminal_report") or {}).get("reported") \
            or {}
        t = s.get("terminal") or {}
        tid = lent.get("terminal_id")
        exact = exact_probes(t.get("probes"))
        # What the session read back from the exact path: the output of
        # each call or command that named it, and whether that output
        # names the lent terminal (the worktree itself may be gone).
        calls, outputs, order = session_events(g, s)
        read_back = []
        for c in calls:
            if ".autobot/inputs/terminal.md" in X._collapse(
                    c["text"]).replace("\\", "/").lower():
                out = outputs.get(c["call_id"]) or {}
                read_back.append({"line": c["line"],
                                  "line_sha256": c["line_sha256"],
                                  "output_line": out.get("line"),
                                  "output_names_the_lent_terminal": bool(
                                      tid) and tid in out.get("text", "")})
        for k, e in order:
            if k == "exec" and ".autobot/inputs/terminal.md" in X._collapse(
                    e["command"]).replace("\\", "/").lower():
                read_back.append({"line": e["line"],
                                  "line_sha256": e["line_sha256"],
                                  "output_line": e["line"],
                                  "output_names_the_lent_terminal": bool(
                                      tid) and tid in e["text"]})
        note_address = execution.get("inputs_note")
        note = g.bytes_of(note_address, "inputs note") or b""
        worktree = st.get("worktree")
        staged = {"inputs_note": self.cas(note_address, "inputs note",
                                          {"attempt_id": aid}),
                  "note_names_the_file": b"TERMINAL.md" in note,
                  "worktree": worktree,
                  "worktree_on_disk": bool(worktree) and os.path.isdir(
                      os.path.join(g.repo, worktree)),
                  "read_back": read_back}
        judged, why = terminal_usage_verdict(t, exact, read_back)
        entry = {
            "attempt_id": aid, "sequence_id": s["sequence_id"],
            "binding": self.o.binding_of_seq.get(s["sequence_id"]),
            "assigned": {"port": lent.get("port"),
                         "terminal_id": lent.get("terminal_id"),
                         "located": g.row_ref(
                             "intelligence.db", "project_assignments", arow,
                             ["execution"]) if arow else None},
            "staged": staged,
            "probes_of_the_exact_path": [{"line": p[0], "line_sha256": p[1]}
                                         for p in exact],
            "other_probes": [{"line": p[0], "line_sha256": p[1],
                              "paths": p[2]} for p in t.get("probes") or []
                             if p not in exact],
            "calls_using_the_lent_terminal": t.get("lent_calls"),
            "created": t.get("created"),
            "reported": {"port": reported.get("port"),
                         "terminal_id": reported.get("terminal_id")},
            "stated_in_result": t.get("stated"),
            "located": fact("sessions.json", "/sessions[attempt_id=%s]/terminal"
                            % aid),
            "verdict": judged}
        if why:
            entry["not_judged"] = why
        return entry

    # -- revision inputs (D-TF-72) -------------------------------------------
    def revision_inputs(self):
        g, o = self.g, self.o
        revisions = []
        era72 = (g.facts["scan.json"]["eras"].get("D-TF-72") or {}).get(
            "start_utc")
        for b in o.bindings(o.unit):
            sid = b.get("sequence_id")
            aid = o.accepted_attempt(sid) or (o.seq.get(sid) or {}).get(
                "current_attempt_id")
            s, st = o.sessions.get(aid), o.stagings.get(aid)
            if not s or not st:
                continue
            ex = X.loads((g.one("intelligence.db", "SELECT execution FROM"
                                " project_assignments WHERE attempt_id = ?",
                                (aid,)) or {}).get("execution"), {}) or {}
            prev = next((i for i in ex.get("revision_inputs") or []
                         if i.get("kind") == "previous"), None)
            if prev is None:
                continue
            revisions.append(self._revision(b, sid, aid, s, st, ex, prev,
                                            era72))
        latest = revisions[-1] if revisions else None
        self.emit("revision_inputs.json", {
            "requirement": "D-TF-72", "era_start_utc": era72,
            "revisions": revisions,
            "verdict": latest["verdict"] if latest else "OPEN",
            "verdict_of": latest["attempt_id"] if latest else None})

    def _revision(self, b, sid, aid, s, st, ex, prev, era):
        g, o = self.g, self.o
        name = prev.get("name")
        fname = name + ".md"
        psid = prev.get("sequence_id")
        selected_binding = o.binding_of_seq.get(psid)
        accepted_artifact = (o.sessions.get(o.accepted_attempt(psid)) or {}
                             ).get("artifact") or {}
        data = g.bytes_of(prev.get("content_sha256"), "previous result") or b""
        recorded = (ex.get("staged_parts") or {}).get(name) or []
        worktree = st.get("worktree")
        # The parts as the rule cuts the previous result's own object: what
        # each staged part must hold, whether or not its worktree remains.
        rule = X.rule_part_bytes(name, data)
        by_rule = {n + ".md": b for n, b in rule}
        disk_parts = []
        for p in recorded:
            pname = p["name"] + ".md"
            rb = by_rule.get(pname)
            path = os.path.join(g.repo, worktree or "", ".autobot", "inputs",
                                pname)
            raw = None
            if worktree and os.path.isfile(path):
                with open(path, "rb") as fh:
                    raw = fh.read()
            disk_parts.append({
                "name": pname,
                "recorded_sha256": p.get("content_sha256"),
                "recorded_bytes": p.get("byte_count"),
                "by_rule": None if rb is None else {
                    "sha256": address_of(rb), "byte_count": len(rb)},
                "on_disk": None if raw is None else {
                    "path": "%s/.autobot/inputs/%s" % (worktree, pname),
                    "sha256": address_of(raw), "byte_count": len(raw)}})
        joined = b"".join(b for _n, b in rule)
        calls, outputs, order = session_events(g, s)
        part_names = [p["name"] for p in disk_parts]
        refs, strict_text = reads_naming(calls, outputs, order,
                                         [fname] + part_names)
        per_part = []
        for p in disk_parts:
            prefs, ptext = reads_naming(calls, outputs, order, [p["name"]])
            per_part.append({"name": p["name"], "reads": prefs,
                             "coverage": coverage(by_rule.get(
                                 p["name"], b""), ptext)})
        strict = coverage(data, strict_text)
        lenient = coverage(data, all_output_text(outputs, order))
        selected_ok = bool(selected_binding) and prev.get(
            "content_sha256") == accepted_artifact.get("content_sha256")
        names_match = [p["name"] for p in disk_parts] == [
            n + ".md" for n, _b in rule]
        hashes_match = bool(disk_parts) and all(
            p["by_rule"] and p["by_rule"]["sha256"] == p["recorded_sha256"]
            and p["by_rule"]["byte_count"] == p["recorded_bytes"]
            for p in disk_parts)
        rebuilds = bool(joined) and address_of(joined) == X.normal_address(
            prev.get("content_sha256") or "")
        disk_agrees = all(p["on_disk"] is None or p["on_disk"]["sha256"] ==
                          p["recorded_sha256"] for p in disk_parts)
        staged_ok = names_match and hashes_match and rebuilds and disk_agrees
        observed_ok = bool(per_part) and all(
            pp["reads"] for pp in per_part) and bool(
                strict["denominator"]) and \
            strict["numerator"] >= COVERAGE_FLOOR * strict["denominator"]
        return {
            "attempt_id": aid, "sequence_id": sid,
            "binding": b["binding_ordinal"],
            "in_era": bool(era) and s["created_utc"] >= era,
            "SELECTED": {
                "name": fname, "content_sha256": prev.get("content_sha256"),
                "sequence_id": psid, "attempt_id": prev.get("attempt_id"),
                "binding": selected_binding,
                "accepted_artifact_of_that_binding": accepted_artifact.get(
                    "content_sha256"),
                "object": self.cas(prev.get("content_sha256"),
                                   "previous result",
                                   {"sequence_id": psid,
                                    "attempt_id": prev.get("attempt_id")}),
                "located": g.row_ref("intelligence.db", "project_assignments",
                                     g.one("intelligence.db", "SELECT * FROM"
                                           " project_assignments WHERE"
                                           " attempt_id = ?", (aid,)),
                                     ["execution"]),
                "verdict": "PASS" if selected_ok else "FAIL"},
            "STAGED": {
                "worktree": worktree,
                "worktree_on_disk": bool(worktree) and os.path.isdir(
                    os.path.join(g.repo, worktree)),
                "parts_by_rule": len(rule), "parts": disk_parts,
                "names_match_the_rule": names_match,
                "recorded_hashes_match_the_rule": hashes_match,
                "recorded_bytes_total": sum(p.get("byte_count") or 0
                                            for p in recorded),
                "object_bytes": len(data),
                "joined_parts_sha256": address_of(joined) if joined else None,
                "reconstructs_the_object": rebuilds,
                "verdict": "PASS" if staged_ok else "FAIL"},
            "OBSERVED_READ": {
                "reads": refs, "per_part": per_part,
                "coverage_by_reads_naming_it": strict,
                "coverage_in_any_output": lenient,
                "floor": COVERAGE_FLOOR,
                "verdict": "PASS" if observed_ok else "FAIL"},
            "located": fact("staging.json", "/stagings[attempt_id=%s]" % aid),
            "verdict": "PASS" if (selected_ok and staged_ok and observed_ok)
            else "FAIL"}

    # -- reviews (C8) ----------------------------------------------------------
    def review_history(self):
        g, o = self.g, self.o
        reviews = []
        for b in o.bindings(o.reviewer):
            sid = b.get("sequence_id")
            aid = o.accepted_attempt(sid) or (o.seq.get(sid) or {}).get(
                "current_attempt_id")
            s = o.sessions.get(aid) or {}
            art = (s.get("artifact") or {}).get("content_sha256")
            text = (g.bytes_of(art, "review result") or b"").decode(
                "utf-8", "replace")
            stated = review_findings_block(text)
            reviewed, rsid, rhash = o.reviewed_binding(sid)
            findings = []
            for f in (o.reviews.get(sid) or {}).get("findings") or []:
                row = g.one("intelligence.db", "SELECT * FROM findings WHERE"
                            " finding_id = ?", (f["finding_id"],))
                statement = (row or {}).get("statement") or ""
                follow = (row or {}).get("suggested_follow_up") or ""
                findings.append({
                    "finding_id": f["finding_id"],
                    "finding_class": f["finding_class"],
                    "significance": f["significance"],
                    "affected_component": (row or {}).get(
                        "affected_component"),
                    "statement": statement, "follow_up": follow,
                    "evidence_refs": X.loads((row or {}).get(
                        "evidence_refs"), []),
                    "tokens": X.tokens_in("\n".join(
                        [statement, follow, (row or {}).get(
                            "affected_component") or ""])),
                    "content_sha256": address_of(canonical(
                        [f["finding_class"], (row or {}).get(
                            "affected_component"), statement, follow]
                    ).encode("utf-8")),
                    "in_review_result": any(
                        x.get("statement") == statement for x in stated),
                    "located": g.row_ref("intelligence.db", "findings", row)
                    if row else None})
            reviews.append({
                "review_binding": b["binding_ordinal"], "sequence_id": sid,
                "attempt_id": aid,
                "reviewed_binding": reviewed, "reviewed_sequence_id": rsid,
                "reviewed_record": rhash,
                "judgment": (s.get("result") or {}).get("judgment") or (
                    s.get("result") or {}).get("judgment_first_line"),
                "judgment_rule": "line" if (s.get("result") or {}).get(
                    "judgment") else "first_line",
                "result": self.cas(art, "review result",
                                   {"sequence_id": sid, "attempt_id": aid}),
                "findings": findings,
                "located": fact("reviews.json", "/reviews[sequence_id=%s]"
                                % sid)})
        self.history = reviews
        self.emit("review_history.json", {"reviews": reviews})

    def instruction_carry(self):
        """Per revision instruction: each finding of the REJECT reviews
        before it, carried (its claim tokens, or its component, named in
        the instruction) or absent."""
        g, o = self.g, self.o
        out = []
        for d in o.decisions:
            if not d.get("proposal_id"):
                continue
            prow = g.one("intelligence.db", "SELECT * FROM proposals WHERE"
                         " proposal_id = ?", (d["proposal_id"],))
            body = X.loads((prow or {}).get("body"), {}) or {}
            if body.get("class") != "REVISE_UNIT":
                continue
            text = (body.get("decision") or {}).get("description") or ""
            applicable = [(r, f) for r in self.history
                          if (r["judgment"] or "") == "REJECT" and
                          self._review_time(r) <= d["created_utc"]
                          for f in r["findings"]]
            rows = []
            for r, f in applicable:
                rows.append(dict(carry_of(f, text),
                                 review_binding=r["review_binding"],
                                 finding_id=f["finding_id"]))
            out.append({
                "proposal_id": d["proposal_id"],
                "created_utc": d["created_utc"],
                "replaced_sequence": d.get("replaced_sequence"),
                "revises_binding": o.binding_of_seq.get(
                    d.get("replaced_sequence")),
                "instruction_sha256": address_of(text.encode("utf-8")),
                "provenance": body.get("corrections"),
                "findings": rows,
                "absent": [x["finding_id"] for x in rows if not x["carried"]],
                "located": g.row_ref("intelligence.db", "proposals", prow,
                                     ["body"])})
        self.carry = out
        self.emit("instruction_carry.json", {
            "rule": "an instruction carries a finding of a REJECT review"
                    " accepted before it when at least %d%% of the content"
                    " words (four or more characters, less a stop list) of"
                    " the finding's statement or of its follow-up are in the"
                    " instruction, or the instruction names a claim id or"
                    " six-digit record its statement, follow-up or component"
                    " names. A paraphrase below the share reads absent: an"
                    " instruction without provenance cannot be proved to"
                    " carry what it rewords" % int(CARRY_SHARE * 100),
            "instructions": out,
            "c8_demonstrated": any(x["absent"] for x in out),
            "instructions_with_absent_findings": [
                x["proposal_id"] for x in out if x["absent"]]})

    def _review_time(self, review):
        acc = (self.o.seq.get(review["sequence_id"]) or {}).get("acceptance")
        return acc[3] if acc else "9999"

    def review_delta(self):
        """The newest review's findings against every earlier one:
        RECURRENCE (an earlier finding with a claim id in common and the
        same class), REFINEMENT (a claim id or the component in common,
        another class), INSTRUCTION_CARRY (a recurrence or refinement whose
        earlier finding the instruction for the reviewed revision did not
        carry), NEW (nothing in common)."""
        if not self.history:
            self.emit("review_delta.json", {"latest": None, "rows": []})
            return
        latest, earlier = self.history[-1], self.history[:-1]
        reviewed = latest["reviewed_sequence_id"]
        instr = next((c for c in reversed(self.carry)
                      if self.o.binding_of_seq.get(c.get(
                          "replaced_sequence"), (None, -1))[1] ==
                      (latest["reviewed_binding"] or 0) - 1), None)
        absent = set((instr or {}).get("absent") or [])
        rows = []
        for f in latest["findings"]:
            claims = set(distinctive_tokens(finding_text(f)))
            matches = []
            for r in earlier:
                for e in r["findings"]:
                    shared = sorted(claims & set(distinctive_tokens(
                        finding_text(e))))
                    sim = similarity(f, e)
                    if shared or sim >= MATCH_SHARE:
                        matches.append({
                            "review_binding": r["review_binding"],
                            "finding_id": e["finding_id"],
                            "shared_tokens": shared,
                            "similarity": round(sim, 3),
                            "same_class": e["finding_class"] ==
                            f["finding_class"],
                            "carried_into_the_reviewed_instruction":
                            e["finding_id"] not in absent})
            if not matches:
                cls = "NEW"
            elif any(not m["carried_into_the_reviewed_instruction"]
                     for m in matches):
                cls = "INSTRUCTION_CARRY"
            elif any(m["same_class"] and (m["shared_tokens"] or m[
                    "similarity"] >= RECUR_SHARE) for m in matches):
                cls = "RECURRENCE"
            else:
                cls = "REFINEMENT"
            rows.append({"finding_id": f["finding_id"],
                         "finding_class": f["finding_class"],
                         "statement": f["statement"],
                         "tokens": sorted(claims),
                         "classification": cls, "earlier": matches})
        self.delta = rows
        self.emit("review_delta.json", {
            "rule": "an earlier finding matches when both name a claim id or"
                    " record (in statement, follow-up or component), or their"
                    " statement and follow-up content words overlap by at"
                    " least %d%% of the smaller set. NEW: no match."
                    " INSTRUCTION_CARRY: a match the instruction for the"
                    " reviewed revision did not carry. RECURRENCE: a carried"
                    " match of the same class with a shared token or at least"
                    " %d%% overlap. REFINEMENT: any other match." % (
                        int(MATCH_SHARE * 100), int(RECUR_SHARE * 100)),
            "latest_review_binding": latest["review_binding"],
            "reviewed_binding": latest["reviewed_binding"],
            "reviewed_instruction": (instr or {}).get("proposal_id"),
            "rows": rows,
            "counts": {c: sum(1 for r in rows if r["classification"] == c)
                       for c in ("NEW", "REFINEMENT", "RECURRENCE",
                                 "INSTRUCTION_CARRY")}})

    # -- citations (D-TF-73) -------------------------------------------------
    def citation_visibility(self):
        g, o = self.g, self.o
        if not self.history:
            self.emit("citation_visibility.json", {"verdict": "OPEN",
                                                   "rows": []})
            return
        latest = self.history[-1]
        syn_sid = latest["reviewed_sequence_id"]
        syn_aid = o.accepted_attempt(syn_sid)
        syn, syn_st = o.sessions.get(syn_aid) or {}, o.stagings.get(
            syn_aid) or {}
        rev_st = o.stagings.get(latest["attempt_id"]) or {}
        syn_inputs = {f["name"]: f["content_sha256"]
                      for f in syn_st.get("files") or []}
        rev_inputs = {f["name"]: f["content_sha256"]
                      for f in rev_st.get("files") or []}
        rev_addresses = set(rev_inputs.values())
        art = (syn.get("artifact") or {}).get("content_sha256")
        data = g.bytes_of(art, "result") or b""
        rows = []
        for number, (offset, raw) in enumerate(X.lines_of(data), 1):
            line = raw.decode("utf-8", "replace")
            for kind, target in citations_in(line):
                if kind == "markdown":
                    kind = "input" if (target + ".md") in syn_inputs else \
                        "file"
                if kind == "review":
                    avail_s = any("review" in n for n in syn_inputs)
                    avail_r = any("review" in n for n in rev_inputs)
                elif kind == "input":
                    addr = syn_inputs.get(target + ".md")
                    avail_s = addr is not None
                    avail_r = (target + ".md") in rev_inputs or (
                        addr is not None and addr in rev_addresses)
                else:
                    avail_s = avail_r = True
                rows.append({"line": number, "byte_offset": offset,
                             "line_sha256": address_of(raw), "kind": kind,
                             "cites": target,
                             "available_to_the_revision": avail_s,
                             "available_to_its_reviewer": avail_r,
                             "verdict": "PASS" if avail_r else "FAIL"})
        failing = [r for r in rows if r["verdict"] == "FAIL"]
        self.emit("citation_visibility.json", {
            "requirement": "D-TF-73",
            "revision": {"attempt_id": syn_aid, "sequence_id": syn_sid,
                         "binding": o.binding_of_seq.get(syn_sid),
                         "result": self.cas(art, "result",
                                            {"attempt_id": syn_aid})},
            "reviewer": {"attempt_id": latest["attempt_id"],
                         "sequence_id": latest["sequence_id"],
                         "binding": latest["review_binding"]},
            "sources_given_to_the_revision": syn_inputs,
            "sources_given_to_its_reviewer": rev_inputs,
            "also_open_to_both": ["files of the repository at the frozen"
                                  " revision", "commands either may run"],
            "rule": "a citation passes when its source is open to the"
                    " reviewer: an input given to it (by name, or by the"
                    " same content address), a file named by path, a store"
                    " object or a command; a review is open to it only when"
                    " given. A .md name is a staged input only when it is"
                    " under .autobot/inputs or among the revision's inputs",
            "rows": rows, "failing_lines": sorted({r["line"] for r in
                                                   failing}),
            "verdict": "FAIL" if failing else ("PASS" if rows else "OPEN")})

    # -- budget, closure, fulfillment ----------------------------------------
    def budget_and_closure(self):
        g, o = self.g, self.o
        intel = "intelligence.db"
        props = g.fetch(intel, "SELECT * FROM proposals WHERE objective_id = ?"
                        " ORDER BY created_utc, proposal_id", (o.oid,))
        contract = [p for p in props if p["class"] in X.CONTRACT_CLASSES]
        admitted = [p for p in contract if p["status"] == "ADMITTED"
                    and p.get("sequence_id")]
        repairs = [p for p in props if p["class"] in (
            "REPAIR_TASK", "RETRY_UNIT", "REVISE_UNIT")
            and p["status"] == "APPLIED"]
        refused = [p for p in contract if p["status"] == "REJECTED"
                   and (p.get("note") or "").startswith("budget:")]
        # A retirement the Delegator was refused retired nothing: the
        # runtime names only the APPLIED ones (outcomes.unit_decisions).
        retired = [p for p in props if p["class"] == "RETIRE_UNIT"
                   and p["status"] == "APPLIED"]
        budget = g.one(intel, "SELECT * FROM objective_budgets WHERE"
                       " objective_id = ?", (o.oid,))
        last_revise = repairs[-1] if repairs else None
        before = [p for p in admitted if last_revise is None or
                  p["created_utc"] <= last_revise["created_utc"]]
        unit_bindings = o.bindings(o.unit)
        engineering = g.fetch(intel, "SELECT * FROM"
                              " orchestration_engineering_bindings WHERE"
                              " node_id = ? ORDER BY created_utc, rowid",
                              ((o.unit or {}).get("node_id"),))
        latest_assessment = engineering[-1] if engineering else None
        meta_closing = [r for r in g.fetch(intel, "SELECT key, value FROM"
                                           " meta WHERE key LIKE 'closing:%'")]
        refusals = []
        for r in g.fetch(intel, "SELECT * FROM orchestration_reasoning WHERE"
                         " application_results IS NOT NULL ORDER BY"
                         " orchestration_cycle_id"):
            for res in X.loads(r["application_results"], []) or []:
                if res.get("class") == "COMPLETE_RUN" and any(
                        res.get("orchestration_id") in (None, run[
                            "orchestration_id"]) for run in o.runs) and \
                        res.get("status") == "REFUSED" and r[
                            "recorded_utc"] >= (last_revise or {}).get(
                                "created_utc", ""):
                    refusals.append({
                        "orchestration_cycle_id": r["orchestration_cycle_id"],
                        "recorded_utc": r["recorded_utc"],
                        "reason": res.get("reason"),
                        "located": g.row_ref(intel, "orchestration_reasoning",
                                             r, ["application_results"])})

        def pref(p, fields=("class", "status", "note", "created_utc",
                            "decided_utc", "sequence_id")):
            return {"proposal_id": p["proposal_id"], "class": p["class"],
                    "status": p["status"], "note": p.get("note"),
                    "created_utc": p["created_utc"],
                    "decided_utc": p.get("decided_utc"),
                    "sequence_id": p.get("sequence_id"),
                    "located": g.row_ref(intel, "proposals", p, list(fields))}

        run_rows = [g.one(intel, "SELECT * FROM orchestration_runs WHERE"
                          " orchestration_id = ?", (r["orchestration_id"],))
                    for r in o.runs]
        began = min([r.get("created_utc") or "" for r in run_rows if r]
                    or [""])
        refused_any = budget_refusals(props, began)
        obj = g.one(intel, "SELECT * FROM objectives WHERE objective_id = ?",
                    (o.oid,))
        self.closure = {
            "limits": {k: budget[k] for k in budget if k.startswith("max_")}
            if budget else None,
            "usage": {"contracts": len({p["sequence_id"] for p in admitted}),
                      "repairs": len(repairs)},
            "contracts_before_the_last_revision": len(
                {p["sequence_id"] for p in before}),
            "last_review": {k: self.history[-1][k] for k in (
                "review_binding", "sequence_id", "judgment")}
            if self.history else None,
            "last_revision_decision": pref(last_revise) if last_revise
            else None,
            "assessment_of_the_revised_unit": None if latest_assessment is
            None else {
                "engineering_request_id": latest_assessment.get(
                    "engineering_request_id"),
                "decision_id": latest_assessment.get(
                    "engineering_decision_id"),
                "verdict": (X.loads(latest_assessment.get("route_metadata"),
                                    {}) or {}).get("verdict"),
                "created_utc": latest_assessment.get("created_utc"),
                "adopted_utc": latest_assessment.get("adopted_utc"),
                "decision_object": self.cas(latest_assessment.get(
                    "content_sha256"), "assessment decision"),
                "located": g.row_ref(intel,
                                     "orchestration_engineering_bindings",
                                     latest_assessment)},
            "contract_refused_for_budget": [pref(p) for p in refused],
            # Everything a budget refused since the run began: the
            # contracts above, the revisions and retries the repairs budget
            # refused, and the units retired waiting on a spent budget (O17,
            # located by the body that records it).
            "refused_for_budget": [dict(pref(p) if o17_retirement(p) is None
                                        else pref(p, ("class", "status",
                                                      "body", "created_utc")),
                                        **budget_form(p))
                                   for p in refused_any],
            "bindings_of_the_revised_unit": [
                {"binding_ordinal": b["binding_ordinal"],
                 "sequence_id": b.get("sequence_id")} for b in unit_bindings],
            "next_binding_admitted": False if last_revise is None else any(
                b["bound_utc"] > last_revise["created_utc"]
                for b in unit_bindings),
            "end_state": {"closing_asked": [{"key": r["key"],
                                             "value": r["value"]}
                                            for r in meta_closing],
                          "complete_run_refused": refusals,
                          "retired": [dict(pref(p), rationale=p.get(
                              "rationale")) for p in retired
                              if last_revise is None or
                              p["created_utc"] >= last_revise["created_utc"]]},
            "final": {"runs": [{"orchestration_id": r["orchestration_id"],
                                "status": r["status"],
                                "completed_utc": r["completed_utc"],
                                "located": g.row_ref(intel,
                                                     "orchestration_runs", r,
                                                     ["status",
                                                      "completed_utc"])}
                               for r in run_rows if r],
                      "objective": {"status": obj["status"],
                                    "completed_utc": obj["completed_utc"],
                                    "located": g.row_ref(intel, "objectives",
                                                         obj,
                                                         ["status",
                                                          "completed_utc"])}}}
        self.emit("budget_and_closure.json", self.closure)

    def fulfillment(self):
        """Lifecycle and fulfillment, apart (D-TF-75). The lifecycle is the
        rows' status. Fulfillment is derived from the work itself:
        FULFILLED when every unit completed and the newest examined review
        of each reviewed unit accepted it; LIMIT_EXHAUSTED when a unit was
        retired, or its work left rejected, and a budget refused what it
        needed (a contract, or a revision or retry: the B26 production run
        retired its synthesis after the repairs budget refused both; or the
        unit's staffing, when it was retired waiting on a spent budget,
        O17);
        COMPLETED_WITH_RETIRED_UNITS when units were retired otherwise;
        NOT_TERMINATED while the run is open. An engineering objective's
        work is the designs its reviews govern (D-TF-94): its rejected and
        unreviewed designs are the ones the verifier derives. Where the
        runtime recorded its own reading, the document says whether the two
        agree."""
        g, o, c = self.g, self.o, self.closure
        # The runtime's own record (D-TF-75), when the run completed under
        # it: meta "outcome:<run>"; a run completed before B26 has none.
        recorded = None
        for r in o.runs:
            row = g.one("intelligence.db", "SELECT key, value FROM meta"
                        " WHERE key = ?", ("outcome:" + r["orchestration_id"],))
            if row:
                value = X.loads(row["value"], {}) or {}
                recorded = {"fulfillment": value.get("fulfillment"),
                            "lifecycle": value.get("lifecycle"),
                            "basis": value.get("basis"),
                            "located": g.row_ref("intelligence.db", "meta",
                                                 row)}
        runs_done = all(r["status"] != "ACTIVE" for r in c["final"]["runs"])
        retired = c["end_state"]["retired"]
        reviewed_reject = bool(self.history) and \
            self.history[-1]["judgment"] == "REJECT"
        taken = (recorded or {}).get("basis") or {}
        unreviewed = list(taken.get("unreviewed") or [])
        blocked = list(taken.get("no_command_units") or [])
        left = engineering_left(
            g.facts.get("engineering.json"),
            (g.verdicts.get("objectives.json") or {}).get("engineering"),
            o.oid)
        if left is not None:
            # D-TF-94: the objective's reviews govern its designs; its one
            # unit is the Engineer's, which no review examines.
            reviewed_reject = bool(left["rejected"])
            unreviewed = list(left["unreviewed"])
        # D-TF-100: so do the reviews of an orchestrated run's source
        # changes, beside its research.
        changes_left = change_left(
            g.facts.get("changes.json"),
            (g.verdicts.get("objectives.json") or {}).get("changes"), o.oid)
        if changes_left is not None:
            reviewed_reject = reviewed_reject or bool(
                changes_left["rejected"])
            unreviewed = sorted(set(unreviewed)
                                | set(changes_left["unreviewed"]))
        own = fulfillment_status(
            runs_done, retired or (left or {}).get("given_up"),
            reviewed_reject, c["refused_for_budget"], unreviewed, blocked)
        # An objective that requires others (D-TF-89, D-TF-90) awaits them
        # at its completion; what its own work came to is stated apart.
        required = list(taken.get("required_objectives") or [])
        status = awaiting_status(own, required)
        self.emit("fulfillment_status.json", {
            "requirement": "D-TF-75",
            "lifecycle": {"objective": c["final"]["objective"]["status"],
                          "runs": [r["status"] for r in c["final"]["runs"]],
                          "terminated": runs_done},
            "fulfillment": status,
            "own_fulfillment": own,
            "required_objectives": required_now(
                g.facts.get("realization.json"), o.oid, required),
            "basis": {
                "newest_review_of_the_revised_unit": c["last_review"],
                "unresolved_reviewed_work": reviewed_reject,
                "engineering_review": left,
                "change_review": changes_left,
                "retired_units": [r["proposal_id"] for r in retired],
                "contracts_refused_for_budget": [
                    p["proposal_id"] for p in c["contract_refused_for_budget"]],
                "refused_for_budget": [
                    p["proposal_id"] for p in c["refused_for_budget"]],
                "budget_exhaustion": [
                    {k: p.get(k) for k in ("proposal_id", "form",
                                           "causal_condition",
                                           "lifecycle_cleanup")}
                    for p in c["refused_for_budget"]],
                "taken_as_recorded": {"unreviewed": unreviewed,
                                      "no_command_units": blocked},
                "limits": c["limits"], "usage": c["usage"]},
            "recorded_by_the_runtime": recorded,
            "agrees_with_the_runtime": None if recorded is None
            else recorded["fulfillment"] == status,
            "complete_is_not_fulfilled": c["final"]["objective"]["status"] ==
            "COMPLETE" and status != "FULFILLED",
            "located": {"closure": "budget_and_closure.json"}})
        self.fulfilled = status

    # -- mail (D-TF-82) --------------------------------------------------------
    def mail(self):
        g = self.g
        doc = g.facts.get("mail.json")
        if doc is None:
            self.emit("mail.json", {
                "verdict": "NOT_APPLICABLE",
                "reason": "the generation states no mail (its extractor is"
                          " older than scan-extractor/v6)",
                "located": fact("generation.json", "/extractor")})
            return
        items = (g.verdicts.get("objectives.json") or {}).get("mail") or []
        body = mail_document(doc, items, self.o.oid)
        body["located"] = {"facts": fact("mail.json", ""),
                           "verdicts": verdict("objectives.json", "/mail")}
        self.emit("mail.json", body)

    # -- objective realization (work order 2026-12-02) -----------------------
    def realization(self):
        g = self.g
        doc = g.facts.get("realization.json")
        if doc is None:
            self.emit("realization.json", {
                "verdict": "NOT_APPLICABLE",
                "reason": "the generation states no realization facts (its"
                          " extractor is older than scan-extractor/v7)",
                "located": fact("generation.json", "/extractor")})
            return
        items = (g.verdicts.get("objectives.json") or {}).get(
            "realization") or []
        body = realization_document(doc, items, self.o.oid)
        body["located"] = {"facts": fact("realization.json", ""),
                           "verdicts": verdict("objectives.json",
                                               "/realization")}
        self.emit("realization.json", body)

    # -- the publication boundary (work order 4, D-TF-92) ---------------------
    def publication(self):
        g = self.g
        doc = g.facts.get("publication.json")
        if doc is None:
            self.emit("publication_wait.json", {
                "verdict": "NOT_APPLICABLE",
                "reason": "the generation states no publication facts (its"
                          " extractor is older than scan-extractor/v8)",
                "located": fact("generation.json", "/extractor")})
            return
        items = (g.verdicts.get("objectives.json") or {}).get(
            "publication") or []
        body = publication_document(doc, items, self.o.oid)
        body["located"] = {"facts": fact("publication.json", ""),
                           "verdicts": verdict("objectives.json",
                                               "/publication")}
        self.emit("publication_wait.json", body)

    # -- engineering semantic completion (work order 5, D-TF-94) --------------
    def engineering(self):
        g = self.g
        doc = g.facts.get("engineering.json")
        if doc is None:
            self.emit("engineering_review.json", {
                "verdict": "NOT_APPLICABLE",
                "reason": "the generation states no engineering facts (its"
                          " extractor is older than scan-extractor/v9)",
                "located": fact("generation.json", "/extractor")})
            return
        items = (g.verdicts.get("objectives.json") or {}).get(
            "engineering") or []
        body = engineering_document(doc, items, self.o.oid)
        body["located"] = {"facts": fact("engineering.json", ""),
                           "verdicts": verdict("objectives.json",
                                               "/engineering")}
        self.emit("engineering_review.json", body)

    # -- a source change and its review (work order 5, D-TF-100, D-TF-101) ----
    def changes(self):
        g = self.g
        doc = g.facts.get("changes.json")
        if doc is None:
            self.emit("change_review.json", {
                "verdict": "NOT_APPLICABLE",
                "reason": "the generation states no facts of source changes"
                          " (its extractor is older than scan-extractor/v12)",
                "located": fact("generation.json", "/extractor")})
            return
        items = (g.verdicts.get("objectives.json") or {}).get(
            "changes") or []
        body = change_document(doc, items, self.o.oid)
        body["located"] = {"facts": fact("changes.json", ""),
                           "verdicts": verdict("objectives.json",
                                               "/changes")}
        self.emit("change_review.json", body)

    # -- the standing scope and self-deployment (work order 5) -----------------
    def authority_sources(self, doc):
        """What the authority records are read from beside the self-update
        facts: the copies' own rows, the launches with the configuration
        each froze, the waits' candidates and the sequences' acceptances."""
        g = self.g
        oid = (doc.get("standing") or {}).get("objective_id")
        row = g.one("intelligence.db", "SELECT * FROM objectives WHERE"
                    " objective_id = ?", (oid,)) if oid else None
        mine = set(x["sequence_id"] for x in doc.get("grants") or [])
        intents, subjects = {}, set(mine)
        for i in g.fetch("autobot.db", "SELECT * FROM effect_intents ORDER BY"
                         " created_utc, intent_id") if mine else []:
            if i["sequence_id"] not in mine:
                continue
            intents.setdefault(i["sequence_id"], []).append({
                "intent_id": i["intent_id"], "effect_id": i["effect_id"],
                "state": i["state"], "target": i.get("target"),
                "expected_old": i.get("expected_old"),
                "new_value": i.get("new_value"),
                "created_utc": i["created_utc"],
                "reservation_id": i.get("reservation_id"),
                "located": g.row_ref("autobot.db", "effect_intents", i)})
            subjects.update(x for x in (i["intent_id"],
                                        i.get("reservation_id")) if x)
        journal = []
        for e in g.fetch("autobot.db", "SELECT * FROM transition_journal"
                         " ORDER BY seq") if subjects else []:
            if not any(s in (e["payload"] or "") for s in subjects):
                continue
            try:
                p = json.loads(e["payload"])
            except ValueError:
                continue
            if p.get("subject_id") in subjects and \
                    p.get("machine") in AUTHORITY_MACHINES:
                journal.append({
                    "seq": e["seq"], "machine": p["machine"],
                    "subject_id": p["subject_id"], "rule": p.get("rule"),
                    "from_state": p.get("from_state"),
                    "to_state": p.get("to_state"),
                    "observation": (p.get("facts") or {}).get("observation"),
                    "appended_utc": e.get("appended_utc"),
                    "located": g.row_ref("autobot.db", "transition_journal",
                                         e)})

        def frozen_self_update(launch):
            data = g.bytes_of(launch.get("configuration_address"),
                              "launch configuration")
            try:
                config = json.loads(data.decode("utf-8")) if data else {}
            except ValueError:
                config = {}
            return (config.get("deployment") or {}).get("self_update")

        return {
            "standing": None if row is None else {
                "objective_id": row["objective_id"],
                "authored_by": row["authored_by"],
                "created_utc": row["created_utc"], "status": row["status"],
                "located": g.row_ref("intelligence.db", "objectives", row)},
            "launches": (g.facts.get("launches.json") or {}).get(
                "launches") or [],
            "self_update": frozen_self_update,
            "intents": intents, "journal": journal,
            "candidates": dict(
                (w["sequence_id"], w.get("candidate")) for w in (
                    g.facts.get("publication.json") or {}).get("waits") or []
                if w["sequence_id"] in mine),
            "acceptances": dict(
                (s["sequence_id"], s.get("acceptance")) for s in (
                    g.facts.get("sequences.json") or {}).get(
                        "sequences") or [] if s["sequence_id"] in mine)}

    def self_update(self):
        g = self.g
        doc = g.facts.get("self_update.json")
        if doc is None:
            self.emit("self_deployment.json", {
                "verdict": "NOT_APPLICABLE",
                "reason": "the generation states no self-update facts (its"
                          " extractor is older than scan-extractor/v10)",
                "located": fact("generation.json", "/extractor")})
            return
        items = (g.verdicts.get("objectives.json") or {}).get(
            "self_update") or []
        body = self_update_document(doc, items, authority_records(
            doc, self.authority_sources(doc)))
        body["located"] = {"facts": fact("self_update.json", ""),
                           "verdicts": verdict("objectives.json",
                                               "/self_update")}
        self.emit("self_deployment.json", body)

    # -- the authority plane (work order 6, D-TF-110 to D-TF-119) -------------
    def authority(self):
        g = self.g
        doc = g.facts.get("authority.json")
        if doc is None:
            self.emit("authority.json", {
                "verdict": "NOT_APPLICABLE",
                "reason": "the generation states no authority facts (its"
                          " extractor is older than scan-extractor/v18)",
                "located": fact("generation.json", "/extractor")})
            return
        scope = authority_scope(
            lambda sql, args: g.fetch("intelligence.db", sql, args),
            self.o.oid)
        items = (g.verdicts.get("objectives.json") or {}).get(
            "authority") or []
        body = authority_document(self.o.oid, authority_facts(doc, scope),
                                  items)
        body["scope"] = scope
        body["located"] = {"facts": fact("authority.json", ""),
                           "verdicts": verdict("objectives.json",
                                               "/authority")}
        self.emit("authority.json", body)

    # -- the Research Fabric (work order 7) ----------------------------------
    def research(self):
        """The objective's research, when it asked any: emitted only then,
        so a package of other work keeps the documents it always had."""
        g = self.g
        doc = g.facts.get("research.json")
        if doc is None:
            return
        scope = research_scope(doc, self.o.oid)
        if not scope["questions"]:
            return
        items = (g.verdicts.get("objectives.json") or {}).get(
            "research") or []
        body = research_document(self.o.oid, research_facts(doc, scope),
                                 items)
        body["scope"] = scope
        body["located"] = {"facts": fact("research.json", ""),
                           "verdicts": verdict("objectives.json",
                                               "/research")}
        self.emit("research.json", body)

    # -- the work order's records, one document each (phase 18) --------------
    def realization_records(self):
        """The records the readings rest on, for the objective and those
        related to it: the launch and configuration identity, the
        requirement set, the Coordinator's decisions with their exact
        inputs, the Engineer's projects, its reasoning (design requests,
        the constraints each cycle planned from, the cycles), its
        assessments, the units' frozen contracts, the findings with their
        owners, and the candidates and relations."""
        g, gen = self.g, self.g.generation
        launch_id = (gen.get("launch") or {}).get("launch_id")
        obj = g.one("intelligence.db", "SELECT created_utc FROM objectives"
                    " WHERE objective_id = ?", (self.o.oid,)) or {}
        launches = [l for l in (g.facts.get("launches.json") or {}).get(
            "launches") or []
            if l["launch_id"] == launch_id or (l["started_utc"] or "") >=
            (obj.get("created_utc") or "9999")]
        self.emit("configuration_identity.json", {
            "configuration": gen.get("configuration"),
            "launch": gen.get("launch"),
            "launches": [{k: l.get(k) for k in (
                "launch_id", "started_utc", "command", "code",
                "configuration", "configuration_address",
                "configuration_holds", "routing_holds",
                "routes_from_configuration", "source")} for l in launches],
            "located": fact("generation.json", "/configuration")})
        self.emit("requirement_identity.json", {
            "requirements": gen.get("requirements"),
            "located": fact("generation.json", "/requirements")})
        doc = g.facts.get("realization.json")
        names = ("coordinator_decisions.json", "engineering_projects.json",
                 "engineering_reasoning.json", "engineering_assessments.json",
                 "contracts.json", "findings.json", "finding_ownership.json",
                 "objective_candidates.json", "objective_relations.json")
        if doc is None:
            for name in names:
                self.emit(name, {
                    "verdict": "NOT_APPLICABLE",
                    "reason": "the generation states no realization facts",
                    "located": fact("generation.json", "/extractor")})
            return
        family = objective_family(doc, self.o.oid)
        mine = set(family)

        def located(collection, key, ident):
            return fact("realization.json", "/%s[%s=%s]" % (
                collection, key, ident))

        self.emit("coordinator_decisions.json", {
            "family": family,
            "decisions": [dict(d, located=located(
                "decisions", "decision_id", d["decision_id"]))
                for d in doc.get("decisions") or []
                if d["objective_id"] in mine],
            "held_inputs": [h for h in doc.get("held_inputs") or []
                            if h["objective_id"] in mine],
            "admission_findings": [a for a in doc.get(
                "admission_findings") or [] if a["objective_id"] in mine]})
        projects = []
        for oid in family:
            for p in g.fetch("intelligence.db", "SELECT * FROM projects"
                             " WHERE objective_id = ? ORDER BY ordinal",
                             (oid,)):
                streams = g.fetch("intelligence.db", "SELECT * FROM"
                                  " project_workstreams WHERE project_id = ?"
                                  " ORDER BY created_utc, workstream_id",
                                  (p["project_id"],))
                projects.append({
                    "objective_id": oid, "project_id": p["project_id"],
                    "title": p["title"], "status": p["status"],
                    "opened_by": p["opened_by"],
                    "opened_by_proposal": p.get("opened_by_proposal"),
                    "opened_utc": p["opened_utc"],
                    "closed_utc": p.get("closed_utc"),
                    "workstreams": [{
                        "workstream_key": w["workstream_key"],
                        "proposal_id": w["proposal_id"],
                        "located": g.row_ref("intelligence.db",
                                             "project_workstreams", w)}
                        for w in streams],
                    "located": g.row_ref("intelligence.db", "projects", p)})
        self.emit("engineering_projects.json", {"family": family,
                                                "projects": projects})
        cycles_named = set()
        planning = [p for p in doc.get("planning_inputs") or []
                    if p["objective_id"] in mine]
        requests = [q for q in doc.get("design_requests") or []
                    if q["objective_id"] in mine]
        proposals = [p for p in doc.get("proposals") or []
                     if p["objective_id"] in mine]
        for p in planning:
            cycles_named.add(p["cycle_id"])
        for q in requests:
            if str(q.get("decision_id") or "").startswith("cycle:"):
                cycles_named.add(int(q["decision_id"].split(":", 1)[1]))
        self.emit("engineering_reasoning.json", {
            "family": family, "design_requests": requests,
            "planning_inputs": planning,
            "cycles": [c for c in doc.get("cycles") or []
                       if c["cycle_id"] in cycles_named],
            "proposals": proposals,
            "located": fact("realization.json", "/design_requests")})
        self.emit("engineering_assessments.json", {
            "family": family,
            "unit_assessments": [u for u in doc.get("unit_assessments") or []
                                 if u["objective_id"] in mine],
            "unit_assessments_of_routed_units": [
                {"proposal_id": p["proposal_id"],
                 "objective_id": p["objective_id"],
                 "origin_id": p["origin_id"], "assessed": p["assessed"]}
                for p in proposals if p.get("assessed")],
            "located": fact("realization.json", "/unit_assessments")})
        contracts = []
        for oid in family:
            member = Objective(g, oid) if oid != self.o.oid else self.o
            for sid in member.sequence_ids:
                s = member.seq.get(sid) or {}
                rec = s.get("record") or {}
                contracts.append({
                    "objective_id": oid, "sequence_id": sid,
                    "proposal": s.get("proposal"),
                    "record_hash": s.get("record_hash"),
                    "frozen_utc": rec.get("frozen_utc"),
                    "finalization_class": rec.get("finalization_class"),
                    "evidence_requirements": rec.get(
                        "evidence_requirements"),
                    "objective_sha256": rec.get("objective_sha256"),
                    "body": self.cas(rec.get("content_address"),
                                     "frozen contract",
                                     {"sequence_id": sid})
                    if rec.get("content_address") else None,
                    "located": fact("sequences.json",
                                    "/sequences[sequence_id=%s]" % sid)})
        self.emit("contracts.json", {"family": family,
                                     "contracts": contracts})
        findings = []
        for f in doc.get("findings") or []:
            if finding_objective(doc, f) not in mine:
                continue
            row = g.one("intelligence.db", "SELECT * FROM findings WHERE"
                        " finding_id = ?", (f["finding_id"],)) or {}
            findings.append({
                "finding_id": f["finding_id"],
                "objective_id": finding_objective(doc, f),
                "sequence_id": f["sequence_id"],
                "attempt_id": f.get("attempt_id"), "role": f["role"],
                "finding_class": row.get("finding_class"),
                "affected_component": row.get("affected_component"),
                "statement": row.get("statement"),
                "admitted_utc": f["admitted_utc"],
                "consumed_in_cycle": f["consumed_in_cycle"],
                "located": f.get("source")})
        self.emit("findings.json", {"family": family, "findings": findings})
        ids = set(f["finding_id"] for f in findings)
        self.emit("finding_ownership.json", {
            "family": family,
            "owners": [dict(f["owner"], finding_id=f["finding_id"],
                            stimuli=f["stimuli"])
                       for f in doc.get("findings") or []
                       if f["finding_id"] in ids and f.get("owner")],
            "unowned": sorted(f["finding_id"]
                              for f in doc.get("findings") or []
                              if f["finding_id"] in ids
                              and not f.get("owner"))})
        self.emit("objective_candidates.json", dict(
            candidate_records(doc, family), family=family))
        self.emit("objective_relations.json", {
            "family": family,
            "relations": [r for r in doc.get("relations") or []
                          if r["parent_objective_id"] in mine
                          or r["child_objective_id"] in mine],
            "outcomes": [o for o in doc.get("outcomes") or []
                         if o["objective_id"] in mine]})

    # -- verdicts, claims ------------------------------------------------------
    def verdicts(self, regression):
        g = self.g
        rec = g.verdicts.get("reconciliation.json") or {}
        self.emit("requirement_results.json", {
            "rows": rec.get("rows"),
            "located": verdict("reconciliation.json", "/rows")})
        self.emit("continuity.json", {
            "continuity": g.verdicts.get("continuity.json"),
            "previous_generation": g.generation.get("previous_generation"),
            "previous_scan": g.generation.get("previous_scan"),
            "located": verdict("continuity.json", "")})
        self.emit("fault_matrix.json", {
            "scan_faults": (g.verdicts.get("matrix.json") or {}).get("faults"),
            "located": verdict("matrix.json", "/faults")})
        self.emit("regression_summary.json", {"runs": regression})
        self.emit("content_objects.json", {
            "objects": sorted(self.objects.values(), key=lambda x: x["cas"])})

    def claims(self):
        rows = {r["requirement"]: r for r in (
            self.g.verdicts.get("reconciliation.json") or {}).get("rows") or []}

        def row(rid):
            r = rows.get(rid) or {}
            return {"mechanism": r.get("mechanism"),
                    "fix_shown": r.get("fix_shown"),
                    "independent_proof": r.get("independent_proof"),
                    "located": verdict("reconciliation.json",
                                       "/rows[requirement=%s]" % rid)}

        # A requirement the generation does not read has no row to stand
        # beside its claim, so the package does not make that claim.
        claims = [{"claim": text, "verifier_row": row(rid),
                   "package": {"document": document, "pointer": pointer}}
                  for text, rid, document, pointer in CLAIMS if rid in rows]
        for c in claims:
            c["chain"] = ["claim", "verifier row (verdicts/reconciliation.json)",
                          "package document", "facts of generation " +
                          self.g.gid, "row, object, session, source or gate"
                          " locators in that document"]
        self.emit("claim_reconciliation.json", {"claims": claims})


def review_findings_block(text):
    """The findings a review result states between its markers."""
    m = re.search(r"AUTOBOT_FINDINGS_BEGIN\s*(\[.*?\])\s*AUTOBOT_FINDINGS_END",
                  text, re.S)
    if not m:
        return []
    try:
        found = json.loads(m.group(1))
    except ValueError:
        return []
    return [f for f in found if isinstance(f, dict)]


def citations_in(line):
    """(kind, cited) for each citation a result line makes."""
    out = []
    for m in X.REVIEW_MENTION.finditer(line):
        out.append(("review", m.group(0).strip()))
    for m in INPUT_NAME.finditer(line):
        if "review" not in m.group(1).lower():
            # Under .autobot/inputs it names a staged file; a bare name is
            # one only when it is staged (citation_visibility decides).
            out.append(("input" if m.group(0).startswith(".autobot")
                        else "markdown", m.group(1)))
    for m in REPO_PATH.finditer(line):
        if not INPUT_NAME.fullmatch(m.group(1).split("/")[-1]):
            out.append(("repository", "%s:%s" % (m.group(1), m.group(2))))
    for m in STORE_ADDRESS.finditer(line):
        out.append(("store", m.group(0)))
    for m in COMMAND.finditer(line):
        text = m.group(1).strip()
        if " " in text and not INPUT_NAME.search(text):
            out.append(("command", text))
    seen, unique = set(), []
    for item in out:
        if item not in seen:
            seen.add(item)
            unique.append(item)
    return unique


# -- regression runs (the work order's phase 8) -----------------------------

FAILED_LINE = re.compile(r"(?m)^FAILED (\S+)")
COUNTS_LINE = re.compile(r"(?m)^=*\s*(?:(\d+) failed, )?(\d+) passed\b.*?"
                         r" in ([\d.]+)s")


def _file_ref(path, name=None):
    with open(path, "rb") as fh:
        raw = fh.read()
    return raw, {"file": name or os.path.basename(path),
                 "sha256": "sha256:" + hashlib.sha256(raw).hexdigest(),
                 "byte_count": len(raw)}


def regression_record(log_arg, gate_path, known_path, out):
    """One regression run read from its own log (``[name=]path``), copied
    into the package: the start time, commit, tree and interpreter its
    first lines print, its failures and counts, the gate that ran it, and
    its failures against the known list (copied in too)."""
    name, _, path = log_arg.partition("=") if "=" in log_arg else (
        None, None, log_arg)
    raw, log = _file_ref(path, name or None)
    shutil.copyfile(path, os.path.join(out, log["file"]))
    text = raw.decode("utf-8", "replace")
    started = re.search(r"(?m)^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ)\s*$", text)
    shas = re.findall(r"(?m)^([0-9a-f]{40})\s*$", text)
    python = re.search(r"(?m)^(Python \d+\.\d+\.\d+[^\r\n]*)", text)
    failed = sorted(set(FAILED_LINE.findall(text)))
    counts = COUNTS_LINE.search(text)
    stated_failed = int(counts.group(1) or 0) if counts else None
    record = {
        "log": log, "started_utc": started.group(1) if started else None,
        "commit": shas[0] if shas else None,
        "tree": shas[1] if len(shas) > 1 else None,
        "python": python.group(1).strip() if python else None,
        "counts": {"failed": stated_failed,
                   "passed": int(counts.group(2)) if counts else None},
        "elapsed_seconds": float(counts.group(3)) if counts else None,
        "failed": failed}
    if gate_path:
        gate_raw, ref = _file_ref(gate_path)
        gate = json.loads(gate_raw.decode("utf-8"))
        record["gate"] = dict(ref, correlation_id=gate.get("correlation_id"),
                              command=gate.get("command"),
                              command_sha256=gate.get("command_sha256"))
    if known_path:
        known_raw, ref = _file_ref(known_path)
        shutil.copyfile(known_path, os.path.join(out, ref["file"]))
        known = sorted(line.strip() for line in known_raw.decode(
            "utf-8").splitlines() if line.strip())
        record["known_failures"] = dict(ref, count=len(known))
        record["new_failures"] = sorted(set(failed) - set(known))
        record["known_not_failing"] = sorted(set(known) - set(failed))
        record["verdict"] = "PASS" if counts and not record[
            "new_failures"] and stated_failed == len(failed) else "FAIL"
    return record


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--scan", required=True)
    p.add_argument("--objective", required=True)
    p.add_argument("--repo", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--regression", action="append", default=[],
                   help="a regression record (JSON) to carry")
    p.add_argument("--regression-log", action="append", default=[],
                   help="[name=]a pytest log to read into the package")
    p.add_argument("--regression-gate", action="append", default=[],
                   help="the consumed gate that ran each --regression-log,"
                        " in the same order")
    p.add_argument("--known-failures", default=None,
                   help="the known failures, one test id per line")
    args = p.parse_args(argv)
    g = Generation(args.scan, args.repo)
    try:
        pkg = Package(g, args.objective, args.out)
        pkg.identity()
        pkg.records()
        pkg.sessions()
        pkg.revision_inputs()
        pkg.review_history()
        pkg.instruction_carry()
        pkg.review_delta()
        pkg.citation_visibility()
        pkg.budget_and_closure()
        pkg.fulfillment()
        pkg.mail()
        pkg.realization()
        pkg.realization_records()
        pkg.publication()
        pkg.engineering()
        pkg.changes()
        pkg.self_update()
        pkg.authority()
        pkg.research()
        regression = []
        for path in args.regression:
            with open(path, encoding="utf-8") as fh:
                regression.append(json.load(fh))
        for n, log in enumerate(args.regression_log):
            regression.append(regression_record(
                log, args.regression_gate[n]
                if n < len(args.regression_gate) else None,
                args.known_failures, pkg.out))
        pkg.verdicts(regression)
        pkg.claims()
    finally:
        g.close()
    print("package %s: %d documents from generation %s" % (
        args.out, len(pkg.written), g.gid))
    return 0


if __name__ == "__main__":
    sys.exit(main())
