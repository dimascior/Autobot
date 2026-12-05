"""B26: the evidence package, validated independently and sealed.

The package (package.py) is the extractor's lineage. This program is the
verifier's: it imports verify.py's own readers (its snapshot, store,
transcript reader, part cut and review-naming rule) and nothing of the
extractor or the producer. It then does five things:

1. ENVELOPE: every document names the generation the scan holds.
2. LOCATORS: every row a document cites resolves in the generation's
   copies, by its primary key, to a row of the same hash and fields.
3. CAS: every store object a document cites is present, of that address
   and size.
4. DERIVATIONS: it re-derives each claim from the copies, the store and
   the transcripts, with its own code:
   - D-TF-71: the lent terminal and the session's read-back;
   - D-TF-72: the previous result's selection, its parts, the rebuilt
     object, and line coverage;
   - D-TF-73: the citations its reviewer could not see;
   - C8: instruction carry and the review delta;
   - budget, closure and fulfillment;
   - D-TF-82: the objective's mail, each message's lifecycle, the two
     directions of a mail proof, and the verifier's mail verdicts;
   - work order 2026-12-02: the objective's realization readings, from the
     facts the verifier's reader derives and the verifier's checks, with
     the objective's subjects chosen by this program's own rule; and each
     realization record document (decisions, reasoning, assessments,
     owners, candidates, relations) read again from the copy.
5. FAULTS: it plants one fault of each kind in a copy of the package and
   checks that it catches each.
It writes independent_validation.json and adversarial_matrix.json, then
seals the package with manifest.json and manifest.sha256.

With --check-sealed FOLDER it only reads a sealed package again against
its manifest and writes nothing: run on a copy taken from Git (git
archive), it shows the commit holds the package byte for byte.

Stdlib only; it imports nothing of Autobot.

    python verification/scan/validate.py --package <package> --scan <scan>
        --repo <repository>
"""

import argparse
import copy
import hashlib
import importlib.util
import json
import os
import re
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
# v2 (work order 2026-12-02): the realization readings (REALIZATION).
VALIDATOR_ID = "scan-validator/v2"
STOP = frozenset((
    "the and that this with from have into each their these those which"
    " while when where there then than only also does should would could"
    " must every some such other more most been being were will your they"
    " them what both over under after before about above below again same"
    " just very onto upon").split())
SEALED = ("manifest.json", "manifest.sha256")


def _load(name):
    spec = importlib.util.spec_from_file_location(
        "validate_" + name, os.path.join(HERE, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


V = _load("verify")


class Fails:
    def __init__(self):
        self.items = []

    def add(self, code, where, detail=""):
        self.items.append({"code": code, "where": where,
                           "detail": str(detail)[:400]})

    def codes(self):
        return sorted({i["code"] for i in self.items})


def read_docs(folder):
    return {n: V.read_json(os.path.join(folder, n))
            for n in sorted(os.listdir(folder))
            if n.endswith(".json") and n not in SEALED + (
                "independent_validation.json", "adversarial_matrix.json")}


class Sources:
    """The generation's copies and the store, read by the verifier."""

    def __init__(self, scan, repo):
        self.scan = scan
        sdoc = V.read_json(os.path.join(scan, "facts", "scan.json"))
        self.gen = V.read_json(os.path.join(scan, "facts", "generation.json"))
        self.snaps = {n: V.Snapshot(sdoc["sources"][n]["path"])
                      for n in V.DATABASES}
        self.store = V.Store(os.path.join(repo, "store"))
        self.repo = repo        # Git, for what a request's commit holds
        self.intel, self.auth = (self.snaps["intelligence.db"],
                                 self.snaps["autobot.db"])
        self.package = None     # the folder being validated

    def package_bytes(self, name):
        """A file the package carries beside its documents (a log, a
        list), or None."""
        path = os.path.join(self.package or "", os.path.basename(name))
        if not os.path.isfile(path):
            return None
        with open(path, "rb") as fh:
            return fh.read()

    def execution(self, attempt_id):
        row = self.intel.one("SELECT execution FROM project_assignments"
                             " WHERE attempt_id = ?", (attempt_id,))
        return V.parse((row or {}).get("execution"), {}) or {}

    def transcript(self, attempt_id):
        rows = self.auth.rows(
            "SELECT content_sha256 FROM attempt_witnesses WHERE attempt_id"
            " = ? AND witness_kind = 'obj-13' ORDER BY admitted_utc,"
            " admission_id", (attempt_id,))
        data = self.store.get(rows[-1]["content_sha256"]) if rows else None
        if not data or data[:4] == b"\x28\xb5\x2f\xfd":
            return None, [], {}, []
        return V.read_transcript(data)

    def result(self, attempt_id):
        rows = self.auth.rows(
            "SELECT content_sha256 FROM attempt_artifacts WHERE attempt_id"
            " = ? ORDER BY admitted_utc, admission_id", (attempt_id,))
        return self.store.get(rows[-1]["content_sha256"]) if rows else None

    def mail_items(self):
        """The verifier's MAIL_* verdicts of this scan, one per message and
        per notice (verdicts/objectives.json)."""
        path = os.path.join(self.scan, "verdicts", "objectives.json")
        if not os.path.isfile(path):
            return []
        return V.read_json(path).get("mail") or []

    def realization_items(self):
        """The verifier's realization verdicts of this scan, one per
        subject and reading (verdicts/objectives.json)."""
        path = os.path.join(self.scan, "verdicts", "objectives.json")
        if not os.path.isfile(path):
            return []
        return V.read_json(path).get("realization") or []

    def publication_items(self):
        """The verifier's PUBLICATION_WAIT verdicts of this scan, one per
        wait (verdicts/objectives.json)."""
        path = os.path.join(self.scan, "verdicts", "objectives.json")
        if not os.path.isfile(path):
            return []
        return V.read_json(path).get("publication") or []

    def engineering_items(self):
        """The verifier's D-TF-94 verdicts of this scan, one per
        ENGINEER_ELEVATED run (verdicts/objectives.json)."""
        path = os.path.join(self.scan, "verdicts", "objectives.json")
        if not os.path.isfile(path):
            return []
        return V.read_json(path).get("engineering") or []

    def change_items(self):
        """The verifier's D-TF-100 and D-TF-101 verdicts of this scan, one
        per run, review and grant (verdicts/objectives.json)."""
        path = os.path.join(self.scan, "verdicts", "objectives.json")
        if not os.path.isfile(path):
            return []
        return V.read_json(path).get("changes") or []

    def self_update_items(self):
        """The verifier's D-TF-96 and D-TF-97 verdicts of this scan, one per
        subject (verdicts/objectives.json)."""
        path = os.path.join(self.scan, "verdicts", "objectives.json")
        if not os.path.isfile(path):
            return []
        return V.read_json(path).get("self_update") or []

    def launches(self):
        """The scan's launch facts (facts/launches.json), which the verifier
        holds to the generation's copy (FACT_MISMATCH)."""
        path = os.path.join(self.scan, "facts", "launches.json")
        if not os.path.isfile(path):
            return {"launches": []}
        return V.read_json(path)

    def authority_items(self):
        """The verifier's work order 6 readings of this scan, one per
        subject and reading (verdicts/objectives.json)."""
        path = os.path.join(self.scan, "verdicts", "objectives.json")
        if not os.path.isfile(path):
            return []
        return V.read_json(path).get("authority") or []

    def research_items(self):
        """The verifier's work order 7 research readings of this scan, one
        per subject and reading (verdicts/objectives.json)."""
        path = os.path.join(self.scan, "verdicts", "objectives.json")
        if not os.path.isfile(path):
            return []
        return V.read_json(path).get("research") or []

    def facts_doc(self, name):
        """One of the scan's facts documents, which the verifier holds to
        the generation's copy (FACT_MISMATCH), or {}."""
        path = os.path.join(self.scan, "facts", name)
        return V.read_json(path) if os.path.isfile(path) else {}


def walk(value, path, out):
    if isinstance(value, dict):
        out.append((path, value))
        for k, v in value.items():
            walk(v, path + "/" + k, out)
    elif isinstance(value, list):
        for i, v in enumerate(value):
            walk(v, "%s[%d]" % (path, i), out)


# ----------------------------------------------------------- the checks

def check_envelope(docs, src, fails):
    gid = src.gen["generation_id"]
    packages = {d.get("package") for d in docs.values()}
    objectives = {d.get("objective_id") for d in docs.values()}
    for name, doc in docs.items():
        if doc.get("generation") != gid:
            fails.add("ENVELOPE_MISMATCH", name, "names %s, the scan holds %s"
                      % (doc.get("generation"), gid))
    if len(packages) != 1 or len(objectives) != 1:
        fails.add("ENVELOPE_MISMATCH", "*", "documents disagree: %s %s" % (
            sorted(map(str, packages)), sorted(map(str, objectives))))
    return {"documents": len(docs), "generation": gid}


def check_locators(docs, src, fails):
    seen = 0
    for name, doc in docs.items():
        nodes = []
        walk(doc, "", nodes)
        for path, node in nodes:
            if not {"database", "table", "primary_key", "row_sha256"} <= set(
                    node):
                continue
            seen += 1
            snap = src.snaps.get(node["database"])
            row = snap.by_key(node["table"], node["primary_key"]) if snap \
                else None
            if row is None:
                fails.add("LOCATOR_UNRESOLVED", name + path,
                          V.canon(node["primary_key"]))
                continue
            if V.row_hash(row) != node["row_sha256"]:
                fails.add("LOCATOR_MISMATCH", name + path, "row hash")
            missing = set(node.get("fields") or []) - set(row)
            if missing:
                fails.add("LOCATOR_MISMATCH", name + path,
                          "fields not in the row: %s" % sorted(missing))
    return {"rows_resolved": seen}


def check_cas(docs, src, fails):
    seen = 0
    for name, doc in docs.items():
        nodes = []
        walk(doc, "", nodes)
        for path, node in nodes:
            if "cas" not in node or "present" not in node:
                continue
            seen += 1
            data = src.store.get(node["cas"]) if node["cas"] else None
            if bool(node["present"]) != (data is not None) or (
                    data is not None and (
                        node.get("sha256") != node["cas"] or
                        node.get("byte_count") != len(data))):
                fails.add("CAS_MISMATCH", name + path, node.get("cas"))
    return {"objects_checked": seen}


ASSIGNED = ("sequence_id", "attempt_ordinal", "attempt_id", "specialist_id",
            "seat_id", "capability", "role", "provider", "model",
            "selection_path", "decided_by", "standing_at_assignment",
            "status", "outcome", "selected_utc", "settled_utc")


def check_assignments(docs, src, fails):
    """Who the package says was staffed: every assignment of its objective's
    sequences, and no other, each as the generation's copy has it. The
    sequences are the verifier's reading of that copy."""
    stated = docs.get("assignments.json")
    if stated is None:
        return {"assignments": None}
    d = object.__new__(V.Derivation)
    d.intel, d.auth, d.store, d.repo = src.intel, src.auth, src.store, None
    derived = {}
    for o in d.objectives()["objectives"]:
        if o["objective_id"] != stated.get("objective_id"):
            continue
        for sid, _via in o["sequences"]:
            for a in src.intel.rows("SELECT * FROM project_assignments WHERE"
                                    " sequence_id = ?", (sid,)):
                derived[a["assignment_id"]] = dict((k, a.get(k))
                                                   for k in ASSIGNED)
    listed = stated.get("assignments") or []
    said = dict((a.get("assignment_id"), a) for a in listed)
    if sorted(said, key=str) != sorted(derived) or len(said) != len(listed):
        fails.add("DERIVATION_MISMATCH", "assignments",
                  "%d stated, %d derived: %s" % (
                      len(listed), len(derived),
                      sorted(set(derived) ^ set(said), key=str)[:6]))
    for aid, record in derived.items():
        for key, value in record.items():
            theirs = (said.get(aid) or {}).get(key)
            if aid in said and V.canon(theirs) != V.canon(value):
                fails.add("DERIVATION_MISMATCH",
                          "assignments[%s]/%s" % (aid, key),
                          "stated %s, derived %s" % (theirs, value))
    return {"assignments": len(derived)}


def _part_bytes(name, data):
    parts, at = [], 0
    for p in V.cut_parts(name, data):
        parts.append((p["name"] + ".md", data[at:at + p["byte_count"]]))
        at += p["byte_count"]
    return parts


def _named_reads(calls, results, events, names):
    texts, count = [], 0
    for pos, call_id, _name, text in calls:
        if any(n in V.flat(text) for n in names):
            count += 1
            texts.append((results.get(call_id) or (None, ""))[1])
    for e in events:
        if e[0] == "exec" and any(n in V.flat(e[3]) for n in names):
            count += 1
            texts.append(e[2])
    return count, V.fold_text("\n".join(texts))


def _coverage(data, text):
    lines = V.lines_for(data)
    return [sum(1 for l in lines if l in text), len(lines)]


def check_revision_inputs(docs, src, fails):
    doc = docs.get("revision_inputs.json") or {}
    out = []
    for rev in doc.get("revisions") or []:
        aid = rev["attempt_id"]
        ex = src.execution(aid)
        prev = next((i for i in ex.get("revision_inputs") or []
                     if i.get("kind") == "previous"), None)
        if prev is None:
            fails.add("DERIVATION_MISMATCH", "revision_inputs/" + aid,
                      "no previous input in the assignment")
            continue
        data = src.store.get(prev.get("content_sha256")) or b""
        name = prev.get("name")
        recorded = (ex.get("staged_parts") or {}).get(name) or []
        cut = _part_bytes(name, data)
        own_staged = bool(recorded) and [
            (p["name"] + ".md", V.addr(p.get("content_sha256")),
             p.get("byte_count")) for p in recorded] == [
                 (n, V.digest(b), len(b)) for n, b in cut] and V.digest(
                     b"".join(b for _n, b in cut)) == V.addr(
                         prev.get("content_sha256"))
        meta, calls, results, events = src.transcript(aid)
        names = [name + ".md"] + [n for n, _b in cut]
        _count, text = _named_reads(calls, results, events, names)
        strict = _coverage(data, text)
        per_part_read = all(_named_reads(calls, results, events, [n])[0]
                            for n, _b in cut) if cut else False
        own_observed = per_part_read and strict[1] > 0 and \
            strict[0] >= 0.95 * strict[1]
        stated = rev["OBSERVED_READ"]["coverage_by_reads_naming_it"]
        if [stated["numerator"], stated["denominator"]] != strict:
            fails.add("DERIVATION_MISMATCH", "revision_inputs/%s/coverage"
                      % aid, "stated %s/%s, derived %s/%s" % (
                          stated["numerator"], stated["denominator"],
                          strict[0], strict[1]))
        if (rev["STAGED"]["verdict"] == "PASS") != own_staged:
            fails.add("DERIVATION_MISMATCH", "revision_inputs/%s/STAGED"
                      % aid, rev["STAGED"]["verdict"])
        if (rev["OBSERVED_READ"]["verdict"] == "PASS") != own_observed:
            fails.add("DERIVATION_MISMATCH", "revision_inputs/%s/OBSERVED"
                      % aid, rev["OBSERVED_READ"]["verdict"])
        out.append({"attempt_id": aid, "coverage": strict,
                    "staged": own_staged, "observed": own_observed})
    return {"revisions": out}


def terminal_usage_derived(lent, reported, stated, created, used, read_back):
    """The validator's own verdict for one session of terminal_usage.json,
    from the assignment's row, the transcript and the result.

    ``lent`` and ``reported`` are the row's terminal and reported terminal
    (dicts, empty when absent), ``stated`` the result's terminal line,
    ``created`` the terminals the transcript shows the session create,
    ``used`` its calls to the lent terminal, ``read_back`` whether a read
    of the exact path returned the lent terminal's name.

    PASS: read back, reported and stated, no other created. Not judged: no
    terminal lent (NOT_APPLICABLE), none reported (OPEN), or the lent one
    used and then replaced by one the session created, reported and stated
    (NOT_APPLICABLE). Everything else fails."""
    tid = lent.get("terminal_id")
    if not tid:
        return "NOT_APPLICABLE"
    if not reported.get("terminal_id"):
        return "OPEN"
    lent_pair = [lent.get("port"), tid]
    rep_pair = [reported.get("port"), reported.get("terminal_id")]
    if rep_pair == lent_pair:
        return "PASS" if read_back and not created and stated == lent_pair \
            else "FAIL"
    replaced = read_back and used and stated == rep_pair and \
        rep_pair[1] in [c[0] for c in created]
    return "NOT_APPLICABLE" if replaced else "FAIL"


def terminal_document_verdict(verdicts):
    if "FAIL" in verdicts:
        return "FAIL"
    return "PASS" if "PASS" in verdicts else "OPEN"


def check_terminal_usage(docs, src, fails):
    doc = docs.get("terminal_usage.json") or {}
    out = []
    for s in doc.get("sessions") or []:
        aid = s["attempt_id"]
        ex = src.execution(aid)
        lent = ex.get("terminal") or {}
        tid = lent.get("terminal_id")
        meta, calls, results, events = src.transcript(aid)
        read_back = any(
            tid and tid in (results.get(cid) or (None, ""))[1]
            for _p, cid, _n, text in calls
            if ".autobot/inputs/terminal.md" in V.flat(text).replace(
                "\\", "/").lower()) or any(
            tid and tid in e[2] for e in events if e[0] == "exec" and
            ".autobot/inputs/terminal.md" in V.flat(e[3]).replace(
                "\\", "/").lower())
        rep = (ex.get("terminal_report") or {}).get("reported") or {}
        result = (src.result(aid) or b"").decode("utf-8", "replace")
        stated = V.terminal_of(result)
        created = V.terminals_created(events)
        used = sum(1 for _p, _c, _n, text in calls
                   if tid and ("/term/" + tid + "/") in V.flat(text))
        derived = terminal_usage_derived(lent, rep, stated, created, used,
                                         bool(read_back))
        if s["verdict"] != derived:
            fails.add("DERIVATION_MISMATCH", "terminal_usage/" + aid,
                      "stated %s, derived %s" % (s["verdict"], derived))
        out.append({"attempt_id": aid, "verdict": derived})
    whole = terminal_document_verdict([o["verdict"] for o in out])
    if doc.get("verdict") != whole:
        fails.add("DERIVATION_MISMATCH", "terminal_usage/verdict",
                  "stated %s, derived %s" % (doc.get("verdict"), whole))
    return {"sessions": out, "document": whole}


MD = re.compile(r"(\.autobot[/\\]inputs[/\\])?([\w.-]+?)(?:\.part\d+)?\.md\b")


def check_citations(docs, src, fails):
    doc = docs.get("citation_visibility.json") or {}
    rev, reviewer = doc.get("revision") or {}, doc.get("reviewer") or {}
    if not rev.get("attempt_id"):
        return {"checked": False}

    def inputs_of(aid):
        names, addresses = {}, set()
        for _kind, n, entry in V.staged_names(src.execution(aid)):
            names[n + ".md"] = V.addr(entry.get("content_sha256"))
            addresses.add(V.addr(entry.get("content_sha256")))
        return names, addresses

    syn_names, _ = inputs_of(rev["attempt_id"])
    rev_names, rev_addresses = inputs_of(reviewer["attempt_id"])
    reviews_given = any("review" in n for n in rev_names)
    data = src.result(rev["attempt_id"]) or b""
    failing = set()
    for number, _offset, raw in V.byte_lines(data):
        line = raw.decode("utf-8", "replace")
        if V.names_a_review(line) and not reviews_given:
            failing.add(number)
        for m in MD.finditer(line):
            name = m.group(2) + ".md"
            if "review" in name.lower():
                continue
            if m.group(1) or name in syn_names:
                seen = name in rev_names or syn_names.get(name) in \
                    rev_addresses
                if not seen:
                    failing.add(number)
    stated = set(doc.get("failing_lines") or [])
    if stated != failing:
        fails.add("DERIVATION_MISMATCH", "citation_visibility/failing_lines",
                  "only stated %s; only derived %s" % (
                      sorted(stated - failing)[:12],
                      sorted(failing - stated)[:12]))
    own = "FAIL" if failing else "PASS"
    if doc.get("verdict") != own:
        fails.add("DERIVATION_MISMATCH", "citation_visibility/verdict",
                  doc.get("verdict"))
    return {"failing_lines": len(failing), "verdict": own}


def words(text):
    return {w for w in re.findall(r"[a-z0-9][a-z0-9_-]{3,}",
                                  (text or "").lower()) if w not in STOP}


def tokens(text):
    return sorted(set(re.findall(r"\bC\d{1,3}\b", text or "")) |
                  set(re.findall(r"(?<![\w.])\d{6}(?!\w)", text or "")))


def _carried(f, instruction):
    inst = words(instruction)
    share = 0.0
    for part in (f["statement"], f["follow_up"]):
        w = words(part)
        if w:
            share = max(share, len(w & inst) / float(len(w)))
    named = [t for t in tokens("\n".join([f["statement"], f["follow_up"],
                                          f.get("affected_component") or ""]))
             if re.search(r"(?<![\w.])%s(?![\w])" % re.escape(t), instruction)]
    return share >= 0.5 or bool(named)


def check_carry_and_delta(docs, src, fails):
    history = (docs.get("review_history.json") or {}).get("reviews") or []
    carry = docs.get("instruction_carry.json") or {}
    # Each review's judgment and acceptance, re-read from its own result
    # and the journal; its findings from the rows the history cites.
    accepted_at = {}
    for e in src.auth.rows("SELECT payload, appended_utc FROM"
                           " transition_journal ORDER BY seq"):
        p = V.parse(e["payload"], {}) or {}
        if p.get("machine") == "sequence" and p.get("rule") in (
                "t-s14", "t-s20") and p.get("subject_id"):
            accepted_at.setdefault(p["subject_id"], e["appended_utc"])
    for r in history:
        text = (src.result(r["attempt_id"]) or b"").decode("utf-8", "replace")
        own = V.judgment_of(text) or V.judgment_on_first_line(text)
        if own != r["judgment"]:
            fails.add("DERIVATION_MISMATCH", "review_history/%s" %
                      r["sequence_id"], "judgment stated %s, read %s" % (
                          r["judgment"], own))
    for instr in carry.get("instructions") or []:
        prop = src.intel.one("SELECT body FROM proposals WHERE proposal_id"
                             " = ?", (instr["proposal_id"],)) or {}
        body = V.parse(prop.get("body"), {}) or {}
        text = (body.get("decision") or {}).get("description") or ""
        applicable = [f for r in history if r["judgment"] == "REJECT" and
                      (accepted_at.get(r["sequence_id"]) or "9") <=
                      instr["created_utc"] for f in r["findings"]]
        absent = [f["finding_id"] for f in applicable if not _carried(f, text)]
        if sorted(absent) != sorted(instr.get("absent") or []):
            fails.add("DERIVATION_MISMATCH", "instruction_carry/" +
                      instr["proposal_id"], "absent stated %d, derived %d" % (
                          len(instr.get("absent") or []), len(absent)))
    delta = docs.get("review_delta.json") or {}
    rows = {r["finding_id"]: r for r in delta.get("rows") or []}
    if history:
        latest, earlier = history[-1], history[:-1]
        instr = next((i for i in carry.get("instructions") or []
                      if i["proposal_id"] == delta.get(
                          "reviewed_instruction")), None)
        missing = set((instr or {}).get("absent") or [])
        for f in latest["findings"]:
            fw = words(f["statement"] + " " + f["follow_up"])
            ft = set(tokens("\n".join([f["statement"], f["follow_up"],
                                       f.get("affected_component") or ""])))
            matches = []
            for r in earlier:
                for e in r["findings"]:
                    ew = words(e["statement"] + " " + e["follow_up"])
                    sim = len(fw & ew) / float(min(len(fw), len(ew))) \
                        if fw and ew else 0.0
                    shared = ft & set(tokens("\n".join([
                        e["statement"], e["follow_up"],
                        e.get("affected_component") or ""])))
                    if shared or sim >= 0.5:
                        matches.append((e, shared, sim))
            if not matches:
                own = "NEW"
            elif any(e["finding_id"] in missing for e, _s, _m in matches):
                own = "INSTRUCTION_CARRY"
            elif any(e["finding_class"] == f["finding_class"] and (
                    s or m >= 0.6) for e, s, m in matches):
                own = "RECURRENCE"
            else:
                own = "REFINEMENT"
            if (rows.get(f["finding_id"]) or {}).get("classification") != own:
                fails.add("DERIVATION_MISMATCH", "review_delta/" +
                          f["finding_id"], "stated %s, derived %s" % (
                              (rows.get(f["finding_id"]) or {}).get(
                                  "classification"), own))
    return {"instructions": len(carry.get("instructions") or []),
            "latest_findings": len(rows)}


BUDGET_NOTES = ("budget:", "the objective's repairs budget is spent")
# PROP-46 (DEC-56): a unit retired while it waited to be staffed on a spent
# budget was refused by that budget too. The runtime reads it from the
# APPLIED RETIRE_UNIT decision's body (closure.fulfillment_of): outcome O17,
# and a reason naming a spent budget (outcomes.O17_BUDGET_WORDS).
O17_OUTCOME, O17_SPENT = "O17", "budget is spent"


def budget_exhausted(props, began):
    """The validator's own reading of what a budget refused since the run
    began, in the runtime's order. First come the proposals REJECTED with a
    budget's note, then the APPLIED RETIRE_UNIT decisions of units that
    waited to be staffed on a spent budget (O17). Each group is ordered by
    time, then id. Returns [(proposal_id, form)]."""
    since = sorted((p for p in props if p.get("created_utc") and
                    p["created_utc"] >= (began or "")),
                   key=lambda p: (p["created_utc"], p["proposal_id"]))
    refused = [(p["proposal_id"], "REFUSED_PROPOSAL") for p in since
               if p["status"] == "REJECTED" and (
                   p.get("note") or "").lower().startswith(BUDGET_NOTES)]
    for p in since:
        if p["class"] != "RETIRE_UNIT" or p["status"] != "APPLIED":
            continue
        body = V.parse(p.get("body"), {})
        if isinstance(body, dict) and body.get("outcome") == O17_OUTCOME \
                and O17_SPENT in (body.get("reason") or ""):
            refused.append((p["proposal_id"], "O17_RETIREMENT"))
    return refused


def fulfillment_derived(open_run, retired, rejected, refused, unreviewed=(),
                        blocked=()):
    """The validator's own reading of D-TF-75's rule (closure.
    fulfillment_of): NOT_TERMINATED while a run is open; FULFILLED when
    nothing was retired, rejected, left unreviewed or left without an
    admitted command; LIMIT_EXHAUSTED when work was retired or left
    rejected and a budget refused what it needed (a contract, a repair, or
    the staffing of a unit retired waiting on a spent budget, O17); else
    retired work, rejected work, or unreviewed work. The unreviewed and
    command-less units are taken as the runtime's record names them, as
    the verifier takes them."""
    if open_run:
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


def check_closure(docs, src, fails):
    oid = next(iter(docs.values())).get("objective_id")
    closure = docs.get("budget_and_closure.json") or {}
    props = src.intel.rows("SELECT * FROM proposals WHERE objective_id = ?",
                           (oid,))
    contracts = len({p["sequence_id"] for p in props if p["class"] in (
        "CREATE_TASK", "INVESTIGATE", "REQUEST_REVIEW") and p["status"] ==
        "ADMITTED" and p.get("sequence_id")})
    repairs = sum(1 for p in props if p["class"] in (
        "REPAIR_TASK", "RETRY_UNIT", "REVISE_UNIT") and
        p["status"] == "APPLIED")
    run_rows = src.intel.rows("SELECT orchestration_id, status, created_utc"
                              " FROM orchestration_runs WHERE objective_id"
                              " = ?", (oid,))
    began = min([r.get("created_utc") or "" for r in run_rows] or [""])
    # What a budget refused since the run began: a contract, a repair, or
    # the staffing of a unit retired waiting on a spent budget (O17).
    refused = budget_exhausted(props, began)
    # A retirement the Delegator was refused retired nothing: the runtime
    # names only the APPLIED ones (outcomes.unit_decisions).
    retired = [p for p in props if p["class"] == "RETIRE_UNIT" and
               p["status"] == "APPLIED"]
    budget = src.intel.one("SELECT * FROM objective_budgets WHERE"
                           " objective_id = ?", (oid,)) or {}
    stated = closure.get("usage") or {}
    if [stated.get("contracts"), stated.get("repairs")] != [contracts,
                                                           repairs]:
        fails.add("DERIVATION_MISMATCH", "budget_and_closure/usage",
                  "stated %s, derived %s" % (stated, [contracts, repairs]))
    if (closure.get("limits") or {}).get("max_contracts") != budget.get(
            "max_contracts"):
        fails.add("DERIVATION_MISMATCH", "budget_and_closure/limits")
    obj = src.intel.one("SELECT status FROM objectives WHERE objective_id"
                        " = ?", (oid,)) or {}
    history = (docs.get("review_history.json") or {}).get("reviews") or []
    reject = bool(history) and history[-1]["judgment"] == "REJECT"
    # The runtime's own record (meta outcome:<run>), when the run completed
    # under D-TF-75: the units it names unreviewed or without a command are
    # taken from it.
    record = None
    for r in run_rows:
        row = src.intel.one("SELECT value FROM meta WHERE key = ?",
                            ("outcome:" + r["orchestration_id"],))
        value = V.parse((row or {}).get("value"), None) if row else None
        if isinstance(value, dict):
            record = value
    taken = (record or {}).get("basis") or {}
    unreviewed = taken.get("unreviewed") or []
    # D-TF-94: an engineering objective's designs are governed by their
    # reviews, derived here from the generation's own copy.
    left = engineering_left_derived(src, oid) \
        if taken.get("completion_policy") == V.ER_POLICY else None
    if left is not None:
        reject = bool(left["rejected"])
        unreviewed = left["unreviewed"]
    # D-TF-100: an orchestrated run's source changes are governed by theirs.
    changed = change_left_derived(src, oid) \
        if taken.get("completion_policy") == V.CH_POLICY else None
    if changed is not None:
        reject = reject or bool(changed["rejected"])
        unreviewed = sorted(set(unreviewed) | set(changed["unreviewed"]))
    own = fulfillment_derived(
        any(r["status"] == "ACTIVE" for r in run_rows),
        retired or (left or {}).get("given_up"), reject,
        refused, unreviewed, taken.get("no_command_units") or [])
    stated_doc = docs.get("fulfillment_status.json") or {}
    stated_left = (stated_doc.get("basis") or {}).get("engineering_review")
    if "engineering_review" in (stated_doc.get("basis") or {}) and \
            V.canon(stated_left) != V.canon(left):
        fails.add("DERIVATION_MISMATCH",
                  "fulfillment_status/basis/engineering_review",
                  "stated %s, derived %s" % (stated_left, left))
    stated_changed = (stated_doc.get("basis") or {}).get("change_review")
    if "change_review" in (stated_doc.get("basis") or {}) and \
            V.canon(stated_changed) != V.canon(changed):
        fails.add("DERIVATION_MISMATCH",
                  "fulfillment_status/basis/change_review",
                  "stated %s, derived %s" % (stated_changed, changed))
    # D-TF-89, D-TF-90: an objective that requires others awaits each one not
    # fulfilled when it completed; its own work is apart. The objectives its
    # run's record requires are the ones its REQUIRED_BY relations name by
    # then.
    required = taken.get("required_objectives") or []
    whole = own
    if own == "FULFILLED" and any(
            (r or {}).get("fulfillment") != "FULFILLED" for r in required):
        whole = "AWAITING_REQUIRED_OBJECTIVES"
    if required:
        done = max([r.get("completed_utc") or "" for r in src.intel.rows(
            "SELECT completed_utc FROM orchestration_runs WHERE"
            " objective_id = ?", (oid,))] or [""])
        related = sorted({r["child_objective_id"] for r in src.intel.rows(
            "SELECT child_objective_id, created_utc FROM objective_relations"
            " WHERE parent_objective_id = ? AND kind = 'REQUIRED_BY'",
            (oid,)) if (r["created_utc"] or "") <= done})
        if sorted(r.get("objective_id") for r in required) != related:
            fails.add("DERIVATION_MISMATCH",
                      "fulfillment_status/required_objectives",
                      "recorded %s, related %s" % (required, related))
    if "own_fulfillment" in stated_doc and \
            stated_doc["own_fulfillment"] != own:
        fails.add("DERIVATION_MISMATCH",
                  "fulfillment_status/own_fulfillment",
                  "stated %s, derived %s" % (stated_doc["own_fulfillment"],
                                             own))
    status = stated_doc.get("fulfillment")
    if status != whole:
        fails.add("DERIVATION_MISMATCH", "fulfillment_status/fulfillment",
                  "stated %s, derived %s" % (status, whole))
    # The refusals the package names, and how each shows (a package made
    # before PROP-46 states no forms).
    basis = stated_doc.get("basis") or {}
    if "refused_for_budget" in basis and \
            basis["refused_for_budget"] != [pid for pid, _ in refused]:
        fails.add("DERIVATION_MISMATCH",
                  "fulfillment_status/basis/refused_for_budget",
                  "stated %s, derived %s" % (
                      basis["refused_for_budget"],
                      [pid for pid, _ in refused]))
    if "budget_exhaustion" in basis and [
            (e.get("proposal_id"), e.get("form"))
            for e in basis["budget_exhaustion"] or []] != refused:
        fails.add("DERIVATION_MISMATCH",
                  "fulfillment_status/basis/budget_exhaustion",
                  "stated %s, derived %s" % (
                      [(e.get("proposal_id"), e.get("form"))
                       for e in basis["budget_exhaustion"] or []], refused))
    # Where the runtime recorded its own reading (meta outcome:<run>), the
    # package's must be the same one: a package that derives another
    # fulfillment than the run recorded contradicts the record it cites.
    recorded = record.get("fulfillment") if record else None
    if recorded is not None and recorded != whole:
        fails.add("DERIVATION_MISMATCH",
                  "fulfillment_status/recorded_by_the_runtime",
                  "the run recorded %s, derived %s" % (recorded, whole))
    agrees = None if recorded is None else recorded == status
    if "agrees_with_the_runtime" in stated_doc and \
            stated_doc["agrees_with_the_runtime"] != agrees:
        fails.add("DERIVATION_MISMATCH",
                  "fulfillment_status/agrees_with_the_runtime",
                  "stated %s, derived %s" % (
                      stated_doc["agrees_with_the_runtime"], agrees))
    return {"contracts": contracts, "repairs": repairs,
            "objective": obj.get("status"), "fulfillment": whole,
            "own_fulfillment": own,
            "recorded_by_the_runtime": recorded}


def check_regression(docs, src, fails):
    """Each regression run the package carries, against its own log and
    known list in the package: their bytes, the failures and counts the
    log prints, and the failures the known list does not name."""
    out = []
    runs = (docs.get("regression_summary.json") or {}).get("runs") or []
    for n, r in enumerate(runs):
        log = (r.get("log") or {}).get("file")
        if not log:
            continue
        where = "regression_summary/runs/%d" % n
        raw = src.package_bytes(log)
        if raw is None:
            fails.add("CAS_MISMATCH", where, "the package lacks %s" % log)
            continue
        if "sha256:" + hashlib.sha256(raw).hexdigest() != r["log"].get(
                "sha256"):
            fails.add("CAS_MISMATCH", where, "the log's bytes")
        text = raw.decode("utf-8", "replace")
        failed = sorted({m.group(1) for m in re.finditer(
            r"(?m)^FAILED (\S+)", text)})
        if failed != r.get("failed"):
            fails.add("DERIVATION_MISMATCH", where + "/failed",
                      "stated %d, the log names %d" % (
                          len(r.get("failed") or []), len(failed)))
        m = re.search(r"(?m)^=*\s*(?:(\d+) failed, )?(\d+) passed", text)
        counts = {"failed": int(m.group(1) or 0), "passed": int(m.group(2))} \
            if m else None
        if counts != r.get("counts"):
            fails.add("DERIVATION_MISMATCH", where + "/counts",
                      "stated %s, the log %s" % (r.get("counts"), counts))
        new = None
        kf = (r.get("known_failures") or {}).get("file")
        if kf:
            kraw = src.package_bytes(kf)
            if kraw is None or "sha256:" + hashlib.sha256(kraw).hexdigest() \
                    != r["known_failures"].get("sha256"):
                fails.add("CAS_MISMATCH", where + "/known_failures", kf)
            known = {line.strip() for line in (kraw or b"").decode(
                "utf-8", "replace").splitlines() if line.strip()}
            new = sorted(set(failed) - known)
            if new != r.get("new_failures"):
                fails.add("DERIVATION_MISMATCH", where + "/new_failures",
                          "stated %s, derived %s" % (
                              r.get("new_failures"), new))
        out.append({"log": log, "failed": len(failed),
                    "new_failures": None if new is None else len(new)})
    return {"runs": out}


MAIL_TABLES = ("mail_messages", "mail_events", "mail_collections",
               "mail_deliveries", "mail_forwards", "mail_notices")


def mail_traced(messages, lives, collected, deliveries, forwards, notices):
    """The two directions of role mail, derived again with this program's
    own code: ``messages`` (rows), ``lives`` {id: [status, ...]},
    ``collected`` (ids admitted from an outbox), ``deliveries`` {id:
    [(delivery_id, mode)]}, ``forwards`` (rows), ``notices`` (rows).
    Returns {direction: (shown, the ids of its steps)}."""
    ordered = sorted(messages, key=lambda m: (m["created_utc"] or "",
                                              m["mailbox"], m["ordinal"]))
    by_id = {m["message_id"]: m for m in messages}
    read = "OBSERVED_READ"
    found_q, best_q = None, None
    for q in ordered:
        if q["kind"] != "QUESTION" or not q["mailbox"].startswith(
                "ENGINEER@") or not q["sender"].startswith("SESSION@"):
            continue
        steps = [q["message_id"], None, None, None]
        held = [q["message_id"] in collected, read in lives.get(
            q["message_id"], []), False, False, False, False]
        for f in sorted((f for f in forwards
                         if f["original_message_id"] == q["message_id"]),
                        key=lambda x: (x["created_utc"], x["forward_id"])):
            fm = by_id.get(f["forward_message_id"])
            if fm is None or f["forwarded_by"] != q["mailbox"] or \
                    not fm["mailbox"].startswith("ORCHESTRATOR@"):
                continue
            steps[1], steps[2] = f["forward_id"], fm["message_id"]
            held[2] = True
            held[3] = read in lives.get(fm["message_id"], [])
            reply = next((r for r in ordered
                          if r["in_reply_to"] == fm["message_id"] and
                          r["sender"] == fm["mailbox"] and
                          r["mailbox"] == q["sender"]), None)
            if reply is not None:
                steps[3] = reply["message_id"]
                held[4] = True
                held[5] = bool(deliveries.get(reply["message_id"]))
            break
        if best_q is None or held.count(False) < best_q[1].count(False):
            best_q = (steps, held)
        if all(held):
            found_q = (True, steps)
            break
    found_n, best_n = None, None
    for n in sorted(notices, key=lambda x: (x["created_utc"],
                                            x["notice_id"])):
        if n["scope"] != "run" or not (n["sender"] or "").startswith(
                "ORCHESTRATOR@"):
            continue
        for c in ordered:
            if c["notice_id"] != n["notice_id"] or \
                    not c["mailbox"].startswith("SESSION@"):
                continue
            launch = sorted(d for d, mode in deliveries.get(
                c["message_id"], []) if mode == "LAUNCH")
            answer = next((a for a in ordered
                           if a["in_reply_to"] == c["message_id"] and
                           a["sender"] == c["mailbox"] and
                           a["mailbox"] == c["sender"]), None)
            steps = [n["notice_id"], c["message_id"],
                     answer["message_id"] if answer else None]
            held = [bool(launch), read in lives.get(c["message_id"], []),
                    answer is not None and answer["message_id"] in collected,
                    answer is not None and "ACKNOWLEDGED" in lives.get(
                        answer["message_id"], [])]
            if best_n is None or held.count(False) < \
                    best_n[1].count(False):
                best_n = (steps, held)
            if all(held):
                found_n = (True, steps)
                break
        if found_n:
            break
    return {"session_to_engineer_to_delegator": found_q or (
                False, best_q[0] if best_q else None),
            "delegator_to_later_session": found_n or (
                False, best_n[0] if best_n else None)}


def check_mail(docs, src, fails):
    """D-TF-82: the package's mail, derived again from the generation's
    copy of the plan store: which messages the objective has and each
    one's lifecycle, the two directions, the verifier's verdict for each
    message and notice as the scan holds it, and the document's verdict."""
    stated = docs.get("mail.json")
    if stated is None:
        return {"messages": None}
    oid = stated.get("objective_id")
    have = {r["name"] for r in src.intel.rows(
        "SELECT name FROM sqlite_master WHERE type = 'table'")}
    if not set(MAIL_TABLES) <= have:
        if stated.get("verdict") != "NOT_APPLICABLE":
            fails.add("DERIVATION_MISMATCH", "mail/verdict",
                      "the copy has no mail tables; stated %s"
                      % stated.get("verdict"))
        return {"messages": 0}
    messages = src.intel.rows(
        "SELECT message_id, mailbox, ordinal, sender, kind, in_reply_to,"
        " notice_id, status, created_utc FROM mail_messages WHERE"
        " objective_id = ?", (oid,))
    lives = {}
    for e in src.intel.rows("SELECT message_id, status FROM mail_events"
                            " ORDER BY event_id"):
        lives.setdefault(e["message_id"], []).append(e["status"])
    collected = {r["message_id"] for r in src.intel.rows(
        "SELECT message_id FROM mail_collections WHERE verdict ="
        " 'ADMITTED' AND message_id IS NOT NULL")}
    deliveries = {}
    for d in src.intel.rows("SELECT message_id, delivery_id, mode FROM"
                            " mail_deliveries"):
        deliveries.setdefault(d["message_id"], []).append(
            (d["delivery_id"], d["mode"]))
    forwards = src.intel.rows("SELECT * FROM mail_forwards")
    notices = src.intel.rows("SELECT * FROM mail_notices WHERE"
                             " objective_id = ?", (oid,))
    rows = {r.get("message_id"): r for r in stated.get("messages") or []}
    ids = {m["message_id"] for m in messages}
    if set(rows) != ids:
        fails.add("DERIVATION_MISMATCH", "mail/messages",
                  "stated %d, the copy holds %d; differing: %s" % (
                      len(rows), len(ids), sorted(set(rows) ^ ids)[:5]))
    for m in messages:
        r = rows.get(m["message_id"])
        if r is None:
            continue
        own = [m["status"], lives.get(m["message_id"], [])]
        if [r.get("status"), r.get("lifecycle")] != own:
            fails.add("DERIVATION_MISMATCH",
                      "mail/messages[%s]" % m["message_id"],
                      "stated %s, derived %s" % (
                          [r.get("status"), r.get("lifecycle")], own))
    traced = mail_traced(messages, lives, collected, deliveries, forwards,
                         notices)
    keys = {"session_to_engineer_to_delegator": (
                "question", "forward", "forward_message", "reply"),
            "delegator_to_later_session": ("notice", "copy", "answer")}
    for name, (shown, steps) in traced.items():
        said = (stated.get("directions") or {}).get(name) or {}
        said_steps = [said.get(k) for k in keys[name]] \
            if steps is not None else None
        if said.get("shown") != shown or (steps is not None and
                                          said_steps != steps):
            fails.add("DERIVATION_MISMATCH", "mail/directions/" + name,
                      "stated %s %s, derived %s %s" % (
                          said.get("shown"), said_steps, shown, steps))
    # The verifier's verdict for each message and notice, as the scan
    # holds it, and the document's verdict from them and the directions.
    subjects = ids | {n["notice_id"] for n in notices}
    items = {i["subject"]: i for i in src.mail_items()
             if i.get("subject") in subjects}
    for r in list(stated.get("messages") or []) + list(
            stated.get("notices") or []):
        subject = r.get("message_id") or r.get("notice_id")
        if subject in subjects and (items.get(subject) or {}).get(
                "checks") != r.get("checks"):
            fails.add("DERIVATION_MISMATCH", "mail/checks[%s]" % subject,
                      "stated %s, the scan's verdict %s" % (
                          r.get("checks"),
                          (items.get(subject) or {}).get("checks")))
    failing = sorted(s for s, i in items.items()
                     if "FAIL" in (i.get("checks") or {}).values())
    if not subjects:
        own = "NOT_APPLICABLE"
    elif failing:
        own = "FAIL"
    elif subjects - set(items) or not all(
            shown for shown, _s in traced.values()):
        own = "OPEN"
    else:
        own = "PASS"
    if stated.get("verdict") != own:
        fails.add("DERIVATION_MISMATCH", "mail/verdict",
                  "stated %s, derived %s" % (stated.get("verdict"), own))
    return {"messages": len(ids), "notices": len(notices),
            "directions": {k: v[0] for k, v in traced.items()},
            "failing": failing, "mail": own}


def realization_derived(src):
    """The realization facts re-derived from the generation's copy by the
    verifier's own reader."""
    d = object.__new__(V.Derivation)
    d.intel, d.auth, d.store = src.intel, src.auth, src.store
    return d.realization()


def objective_subjects(doc, oid):
    """The subjects of the readings that are one objective's, on this
    program's reading: its decisions, held inputs, runs, design requests
    and planning cycles; the findings about it (by owner, else by the work
    their sequence realizes); the candidates and relations it is either
    end of."""
    runs = dict((r["orchestration_id"], r["objective_id"])
                for r in doc.get("runs") or [])
    claimed, bound = {}, {}
    for c in doc.get("sequence_claims") or []:
        claimed.setdefault(c[0], c[1])
    for seq, _node, run in doc.get("bindings") or []:
        bound.setdefault(seq, runs.get(run))
    out = set()
    for name, key in (("decisions", "decision_id"),
                      ("held_inputs", "input_id"),
                      ("runs", "orchestration_id"),
                      ("design_requests", "request_id")):
        out.update(r[key] for r in doc.get(name) or []
                   if r.get("objective_id") == oid)
    for f in doc.get("findings") or []:
        about = (f["owner"] or {}).get("objective_id") if f.get("owner") \
            else claimed.get(f["sequence_id"], bound.get(f["sequence_id"]))
        if about == oid:
            out.add(f["finding_id"])
    out.update(c["candidate_id"] for c in doc.get("candidates") or []
               if oid in (c["parent_objective_id"], c["objective_id"]))
    out.update(r["relation_id"] for r in doc.get("relations") or []
               if oid in (r["parent_objective_id"], r["child_objective_id"]))
    return out


def check_realization(docs, src, fails):
    """Work order 2026-12-02: the package's realization readings, derived
    again from the generation's copy: the facts by the verifier's reader,
    the readings by its checks; which subjects of each reading are the
    objective's (this program's own rule); the verdict of each, which must
    be the scan's; and each reading's verdict and the document's."""
    stated = docs.get("realization.json")
    if stated is None:
        return {"readings": None}
    oid = stated.get("objective_id")
    doc = realization_derived(src)
    truth = {"realization.json": doc}
    if stated.get("readings") is None:
        if V.optional_doc_holds("realization.json", truth):
            fails.add("DERIVATION_MISMATCH", "realization/verdict",
                      "the copy holds realization records; the package"
                      " states none")
        return {"readings": 0}
    family = _family_of(doc, oid)
    if stated.get("family") is not None and \
            sorted(stated["family"]) != sorted(family):
        fails.add("DERIVATION_MISMATCH", "realization/family",
                  "stated %s, derived %s" % (stated["family"],
                                             sorted(family)))
    mine = set()
    for member in family:
        mine |= objective_subjects(doc, member)
    prefixes = tuple("%s@cycle:" % m for m in family)
    derived = V.realization_checks(truth)
    # A subject has one verdict item per reading it is read by.
    scan = {}
    for i in src.realization_items():
        scan.setdefault(i["subject"], {}).update(i.get("checks") or {})
    own = {}
    for kind in V.REALIZATION_KINDS:
        rows = sorted((i["subject"], i["checks"][kind]) for i in derived
                      if kind in i["checks"] and (
                          i["subject"] in mine or
                          str(i["subject"]).startswith(prefixes)))
        said = (stated.get("readings") or {}).get(kind) or {}
        said_rows = sorted((r.get("subject"), r.get("verdict"))
                           for r in said.get("items") or [])
        if said_rows != rows:
            fails.add("DERIVATION_MISMATCH", "realization/readings/" + kind,
                      "stated %s, derived %s" % (said_rows[:4], rows[:4]))
        for subject, value in rows:
            if (scan.get(subject) or {}).get(kind) != value:
                fails.add("DERIVATION_MISMATCH",
                          "realization/checks[%s]" % subject,
                          "derived %s, the scan's verdict %s" % (
                              value, (scan.get(subject) or {}).get(kind)))
        values = [v for _s, v in rows]
        own[kind] = "NOT_APPLICABLE" if not rows else "FAIL" \
            if "FAIL" in values else "OPEN" if "OPEN" in values else "PASS"
        if said.get("verdict") != own[kind]:
            fails.add("DERIVATION_MISMATCH",
                      "realization/readings/%s/verdict" % kind,
                      "stated %s, derived %s" % (said.get("verdict"),
                                                 own[kind]))
    whole = "FAIL" if "FAIL" in own.values() else "OPEN" \
        if "OPEN" in own.values() else "NOT_APPLICABLE" if all(
            v == "NOT_APPLICABLE" for v in own.values()) else "PASS"
    if stated.get("verdict") != whole:
        fails.add("DERIVATION_MISMATCH", "realization/verdict",
                  "stated %s, derived %s" % (stated.get("verdict"), whole))
    return {"family": sorted(family), "subjects": len(mine),
            "readings": own, "realization": whole}


def _family_of(doc, oid):
    """The objective and those relations join to it, through others (this
    program's reading)."""
    family, edges = {oid}, [(r["parent_objective_id"],
                             r["child_objective_id"])
                            for r in doc.get("relations") or []]
    grew = True
    while grew:
        grew = False
        for a, b in edges:
            for x, y in ((a, b), (b, a)):
                if x in family and y not in family:
                    family.add(y)
                    grew = True
    return family


def _about(doc, f):
    """The objective a finding is about: its owner's, else the work its
    sequence realizes (a claiming proposal's, else a bound unit's run's)."""
    if f.get("owner"):
        return f["owner"].get("objective_id")
    runs = dict((r["orchestration_id"], r["objective_id"])
                for r in doc.get("runs") or [])
    for c in doc.get("sequence_claims") or []:
        if c[0] == f["sequence_id"]:
            return c[1]
    for seq, _node, run in doc.get("bindings") or []:
        if seq == f["sequence_id"]:
            return runs.get(run)
    return None


def check_realization_records(docs, src, fails):
    """Work order 2026-12-02, phase 18: each realization record document
    the package states (decisions, reasoning, assessments, owners,
    candidates, relations) is the generation's copy read again by the
    verifier's reader, for the objective and the objectives related to it
    (this program's own choice of both)."""
    stated = docs.get("coordinator_decisions.json")
    if stated is None:
        return {"documents": None}
    doc = realization_derived(src)
    if stated.get("family") is None:
        if V.optional_doc_holds("realization.json",
                                {"realization.json": doc}):
            fails.add("DERIVATION_MISMATCH", "coordinator_decisions.json",
                      "the copy holds realization records; the package"
                      " states none")
        return {"documents": 0}
    family = _family_of(doc, stated.get("objective_id"))
    if sorted(stated["family"]) != sorted(family):
        fails.add("DERIVATION_MISMATCH", "coordinator_decisions.json/family",
                  "stated %s, derived %s" % (stated["family"],
                                             sorted(family)))
    findings = [f for f in doc.get("findings") or []
                if _about(doc, f) in family]
    ids = set(f["finding_id"] for f in findings)
    cycles = set(p["cycle_id"] for p in doc.get("planning_inputs") or []
                 if p["objective_id"] in family)
    for q in doc.get("design_requests") or []:
        if q["objective_id"] in family and \
                str(q.get("decision_id") or "").startswith("cycle:"):
            cycles.add(int(q["decision_id"].split(":", 1)[1]))

    def mine(name, key="objective_id"):
        return [r for r in doc.get(name) or [] if r.get(key) in family]

    proposed = [c for c in doc.get("candidates") or []
                if c["parent_objective_id"] in family or
                c.get("objective_id") in family]
    want = {
        ("coordinator_decisions.json", "decisions"): mine("decisions"),
        ("coordinator_decisions.json", "held_inputs"): mine("held_inputs"),
        ("coordinator_decisions.json", "admission_findings"):
            mine("admission_findings"),
        ("engineering_reasoning.json", "design_requests"):
            mine("design_requests"),
        ("engineering_reasoning.json", "planning_inputs"):
            mine("planning_inputs"),
        ("engineering_reasoning.json", "cycles"):
            [c for c in doc.get("cycles") or [] if c["cycle_id"] in cycles],
        ("engineering_reasoning.json", "proposals"): mine("proposals"),
        ("engineering_assessments.json", "unit_assessments"):
            mine("unit_assessments"),
        ("finding_ownership.json", "owners"):
            [dict(f["owner"], finding_id=f["finding_id"],
                  stimuli=f["stimuli"]) for f in findings if f.get("owner")],
        ("objective_candidates.json", "candidates"): proposed,
        # D-TF-95: the record of each of them that is a problem's return.
        ("objective_candidates.json", "recurrences"):
            [r for r in doc.get("recurrences") or [] if any(
                c["candidate_id"] == r.get("candidate_id")
                for c in proposed)],
        ("objective_relations.json", "relations"):
            [r for r in doc.get("relations") or []
             if r["parent_objective_id"] in family or
             r["child_objective_id"] in family],
        ("objective_relations.json", "outcomes"): mine("outcomes")}
    compared = 0
    for (name, key), rows in sorted(want.items()):
        got = [dict((k, v) for k, v in r.items() if k != "located")
               for r in (docs.get(name) or {}).get(key) or []]
        compared += len(rows)
        if V.canon(got) != V.canon(rows):
            fails.add("DERIVATION_MISMATCH", "%s/%s" % (name, key),
                      "stated %d, derived %d, or they differ" % (
                          len(got), len(rows)))
    said = set(f.get("finding_id") for f in (
        docs.get("findings.json") or {}).get("findings") or [])
    if said != ids:
        fails.add("DERIVATION_MISMATCH", "findings.json/findings",
                  "stated %d, derived %d; differing %s" % (
                      len(said), len(ids), sorted(said ^ ids)[:5]))
    return {"family": sorted(family), "records": compared,
            "findings": len(ids)}


def publication_derived(src):
    """The publication facts re-derived from the generation's copy by the
    verifier's own reader."""
    d = object.__new__(V.Derivation)
    d.intel, d.auth, d.store = src.intel, src.auth, src.store
    return d.publication()


def check_publication(docs, src, fails):
    """Work order 4 (D-TF-92): the package's publication-boundary document,
    derived again from the generation's copy: the facts by the verifier's
    reader, the five readings by its checks, the units that are the
    objective's (this program's choice: the waits of its runs), each unit's
    verdicts (which must be the scan's), each reading's verdict, the units
    still waiting, and the document's verdict."""
    stated = docs.get("publication_wait.json")
    if stated is None:
        return {"units": None}
    doc = publication_derived(src)
    if stated.get("units") is None:
        if doc.get("waits"):
            fails.add("DERIVATION_MISMATCH", "publication_wait/verdict",
                      "the copy holds verified source-modifying units; the"
                      " package states none")
        return {"units": 0}
    oid = stated.get("objective_id")
    derived = dict((i["subject"], i) for i in V.publication_checks(
        {"publication.json": doc, "changes.json": changes_derived(src)}))
    scan = dict((i.get("subject"), i) for i in src.publication_items())
    mine = [w for w in doc.get("waits") or [] if w["objective_id"] == oid]
    said = dict((u.get("sequence_id"), u) for u in stated["units"] or [])
    if sorted(said) != sorted(w["sequence_id"] for w in mine):
        fails.add("DERIVATION_MISMATCH", "publication_wait/units",
                  "stated %s, derived %s" % (sorted(said), sorted(
                      w["sequence_id"] for w in mine)))
    waiting = []
    for w in mine:
        sid = w["sequence_id"]
        item = derived.get(sid) or {}
        u = said.get(sid) or {}
        if V.canon(u.get("checks")) != V.canon(item.get("checks")):
            fails.add("DERIVATION_MISMATCH", "publication_wait/units[%s]"
                      % sid, "stated %s, derived %s" % (
                          u.get("checks"), item.get("checks")))
        if V.canon((scan.get(sid) or {}).get("checks")) != \
                V.canon(item.get("checks")):
            fails.add("DERIVATION_MISMATCH", "publication_wait/checks[%s]"
                      % sid, "derived %s, the scan's %s" % (
                          item.get("checks"),
                          (scan.get(sid) or {}).get("checks")))
        effect = w.get("result_effect") or {}
        for key, value in (("candidate", w["candidate"]),
                           ("commit", effect.get("new_value")),
                           ("target", effect.get("target_ref")
                            or w.get("record_target")),
                           ("attempt_id", w["attempt_id"])):
            if V.canon(u.get(key)) != V.canon(value):
                fails.add("DERIVATION_MISMATCH",
                          "publication_wait/units[%s]/%s" % (sid, key),
                          "stated %s, derived %s" % (u.get(key), value))
        if item and (item.get("interval") or [None, None])[1] is None:
            waiting.append(sid)
    if sorted(stated.get("waiting_at_the_boundary") or []) != sorted(waiting):
        fails.add("DERIVATION_MISMATCH", "publication_wait/waiting",
                  "stated %s, derived %s" % (
                      stated.get("waiting_at_the_boundary"), waiting))
    own = {}
    for kind in V.PUBLICATION_KINDS:
        values = [(derived.get(w["sequence_id"]) or {}).get("checks", {}).get(
            kind) for w in mine]
        values = [v for v in values if v not in (None, "NOT_APPLICABLE")]
        own[kind] = "NOT_APPLICABLE" if not values else "FAIL" \
            if "FAIL" in values else "OPEN" if "OPEN" in values else "PASS"
        if ((stated.get("readings") or {}).get(kind) or {}).get(
                "verdict") != own[kind]:
            fails.add("DERIVATION_MISMATCH",
                      "publication_wait/readings/%s/verdict" % kind,
                      "stated %s, derived %s" % (
                          ((stated.get("readings") or {}).get(kind)
                           or {}).get("verdict"), own[kind]))
    applied = [v for v in own.values() if v != "NOT_APPLICABLE"]
    whole = "NOT_APPLICABLE" if not applied else "FAIL" if "FAIL" in \
        applied else "OPEN" if "OPEN" in applied else "PASS"
    if stated.get("verdict") != whole:
        fails.add("DERIVATION_MISMATCH", "publication_wait/verdict",
                  "stated %s, derived %s" % (stated.get("verdict"), whole))
    return {"units": len(mine), "waiting": waiting, "readings": own,
            "publication": whole}


def engineering_derived(src):
    """The engineering facts re-derived from the generation's copy by the
    verifier's own reader."""
    d = object.__new__(V.Derivation)
    d.intel, d.auth, d.store = src.intel, src.auth, src.store
    return d.engineering()


def _verdict_of(values):
    values = [v for v in values if v not in (None, "NOT_APPLICABLE")]
    return "NOT_APPLICABLE" if not values else "FAIL" if "FAIL" in values \
        else "OPEN" if "OPEN" in values else "PASS"


def engineering_left_derived(src, oid):
    """What an engineering objective's reviews leave unaccepted, re-derived
    from the generation's own copy: its current designs a review rejected,
    those no applicable review examined, and the work given up."""
    left = {"policy": V.ER_POLICY, "rejected": [], "unreviewed": [],
            "given_up": []}
    for run in engineering_derived(src).get("runs") or []:
        if run["objective_id"] != oid or (run.get("recorded") or {}).get(
                "completion_policy") != V.ER_POLICY:
            continue
        _required, designs = V.er_designs(run)
        for d in designs:
            if d["current"] and d["state"] in ("REJECTED", "UNREVIEWED"):
                left[d["state"].lower()].append(d["sequence_id"])
        left["given_up"] += [
            w["sequence_id"] for w in run.get("work") or []
            if w.get("sequence_id") and w.get("state") in V.ER_GIVEN_UP]
    return left


def changes_derived(src):
    """The facts of the source changes re-derived from the generation's copy
    by the verifier's own reader (with the acceptances its journal holds)."""
    d = object.__new__(V.Derivation)
    d.intel, d.auth, d.store = src.intel, src.auth, src.store
    d.journal()
    return d.changes()


def change_truth(src):
    """What the verifier's D-TF-100 and D-TF-101 checks read, re-derived
    from the generation's copy."""
    d = object.__new__(V.Derivation)
    d.intel, d.auth, d.store = src.intel, src.auth, src.store
    d.repo = None
    return {"changes.json": changes_derived(src),
            "self_update.json": d.self_update(),
            "sequences.json": {"sequences": src.auth.rows(
                "SELECT sequence_id, record_hash FROM sequences")}}


def change_left_derived(src, oid):
    """What the reviews of an orchestrated objective's source changes leave
    unaccepted, re-derived from the generation's own copy."""
    truth = change_truth(src)
    derived = dict((i["subject"], i) for i in V.change_checks(truth)
                   if i["kind"] == "run")
    left = {"policy": V.CH_POLICY, "rejected": [], "unreviewed": []}
    for run in truth["changes.json"].get("runs") or []:
        if run["objective_id"] != oid or (run.get("recorded") or {}).get(
                "completion_policy") != V.CH_POLICY:
            continue
        item = derived.get(run["orchestration_id"]) or {}
        for c in (item.get("derived") or {}).get("changes") or []:
            if c[2] in ("REJECTED", "UNREVIEWED"):
                left[c[2].lower()].append(c[0])
    return left


def check_changes(docs, src, fails):
    """Work order 5 (D-TF-100, D-TF-101): the package's change-review
    document, derived again from the generation's copy: the runs that are
    the objective's, their changes and recorded outcome, the reviews made of
    them, each run's, review's and grant's reading (which must be the
    scan's), each reading's verdict and the document's."""
    stated = docs.get("change_review.json")
    if stated is None:
        return {"runs": None}
    if stated.get("runs") is None:
        return {"runs": 0}
    oid = stated.get("objective_id")
    truth = change_truth(src)
    doc = truth["changes.json"]
    derived = dict(((i["kind"], i["subject"]), i)
                   for i in V.change_checks(truth))
    scan = dict(((i.get("kind"), i.get("subject")), i)
                for i in src.change_items())
    mine = [r for r in doc.get("runs") or [] if r["objective_id"] == oid]
    said = dict((r.get("orchestration_id"), r) for r in stated["runs"] or [])
    if sorted(said) != sorted(r["orchestration_id"] for r in mine):
        fails.add("DERIVATION_MISMATCH", "change_review/runs",
                  "stated %s, derived %s" % (sorted(said), sorted(
                      r["orchestration_id"] for r in mine)))
    keys = {("run", r["orchestration_id"]) for r in mine}
    reviews = set()
    for r in mine:
        u = said.get(r["orchestration_id"]) or {}
        ours = [[c["node_key"], c["status"], c["bindings"], c["reviews"]]
                for c in r["changes"]]
        for key, theirs, own in (
                ("changes", u.get("changes"), ours),
                ("recorded", u.get("recorded"), r.get("recorded"))):
            if V.canon(theirs) != V.canon(own):
                fails.add("DERIVATION_MISMATCH", "change_review/runs[%s]/%s"
                          % (r["orchestration_id"], key),
                          "stated %s, derived %s" % (theirs, own))
        for c in r["changes"]:
            keys |= {("grant", b[0]) for b in c["bindings"]}
            reviews |= {x[2] for x in c["reviews"]}
    keys |= {("review", s) for s in reviews}
    told = dict((r.get("sequence_id"), r) for r in stated.get(
        "reviews") or [])
    for r in doc.get("reviews") or []:
        if r["sequence_id"] not in reviews:
            continue
        theirs = told.pop(r["sequence_id"], {})
        for key in ("reviews_record", "before_publication", "attempt_id",
                    "specialist_id", "accepted_seq", "accepted_utc",
                    "examined", "judgment", "source_revision", "candidate",
                    "waits_for_acceptance", "prompt_names_record",
                    "commit_shown"):
            if V.canon(theirs.get(key)) != V.canon(r.get(key)):
                fails.add("DERIVATION_MISMATCH", "change_review/reviews[%s]"
                          "/%s" % (r["sequence_id"], key), "stated %s,"
                          " derived %s" % (theirs.get(key), r.get(key)))
    if told:
        fails.add("DERIVATION_MISMATCH", "change_review/reviews",
                  "stated %s, not of this objective" % sorted(told))
    subjects = dict(((s.get("kind"), s.get("subject")), s)
                    for s in stated.get("subjects") or [])
    ours = {k: i for k, i in derived.items() if k in keys}
    if sorted(subjects) != sorted(ours):
        fails.add("DERIVATION_MISMATCH", "change_review/subjects",
                  "stated %s, derived %s" % (sorted(subjects)[:6],
                                             sorted(ours)[:6]))
    for key, item in ours.items():
        theirs = (subjects.get(key) or {}).get("checks")
        if V.canon(theirs) != V.canon(item["checks"]):
            fails.add("DERIVATION_MISMATCH",
                      "change_review/subjects[%s]/checks" % key[1],
                      "stated %s, derived %s" % (theirs, item["checks"]))
        if V.canon((scan.get(key) or {}).get("checks")) != V.canon(
                item["checks"]):
            fails.add("DERIVATION_MISMATCH",
                      "change_review/checks[%s]" % key[1],
                      "derived %s, the scan's %s" % (
                          item["checks"], (scan.get(key) or {}).get(
                              "checks")))
    own = {}
    for kind in V.CH_KINDS:
        own[kind] = _verdict_of([i["checks"].get(kind)
                                 for i in ours.values()])
        said_kind = ((stated.get("readings") or {}).get(kind) or {}).get(
            "verdict")
        if said_kind != own[kind]:
            fails.add("DERIVATION_MISMATCH",
                      "change_review/readings/%s/verdict" % kind,
                      "stated %s, derived %s" % (said_kind, own[kind]))
    whole = _verdict_of(list(own.values()))
    if stated.get("verdict") != whole:
        fails.add("DERIVATION_MISMATCH", "change_review/verdict",
                  "stated %s, derived %s" % (stated.get("verdict"), whole))
    return {"runs": len(mine), "readings": own, "changes": whole}


def check_engineering(docs, src, fails):
    """Work order 5 (D-TF-94, D-TF-98): the package's engineering-review
    document, derived again from the generation's copy: the facts by the
    verifier's reader, the readings by its checks, the runs that are the
    objective's, each run's recorded outcome, its designs and their
    governing reviews, the waits it was held open in, its verdicts (which
    must be the scan's), each reading's verdict and the document's."""
    stated = docs.get("engineering_review.json")
    if stated is None:
        return {"runs": None}
    if stated.get("runs") is None:
        return {"runs": 0}
    doc = engineering_derived(src)
    oid = stated.get("objective_id")
    derived = dict((i["subject"], i) for i in V.engineering_checks(
        {"engineering.json": doc}))
    scan = dict((i.get("subject"), i) for i in src.engineering_items())
    mine = [r for r in doc.get("runs") or [] if r["objective_id"] == oid]
    said = dict((r.get("orchestration_id"), r) for r in stated["runs"] or [])
    if sorted(said) != sorted(r["orchestration_id"] for r in mine):
        fails.add("DERIVATION_MISMATCH", "engineering_review/runs",
                  "stated %s, derived %s" % (sorted(said), sorted(
                      r["orchestration_id"] for r in mine)))
    for r in mine:
        rid = r["orchestration_id"]
        item = derived.get(rid) or {}
        u = said.get(rid) or {}
        for key, theirs, ours in (
                ("checks", u.get("checks"), item.get("checks")),
                ("recorded", u.get("recorded"), r.get("recorded")),
                ("designs", (u.get("derived") or {}).get("designs"),
                 (item.get("derived") or {}).get("designs"))):
            if V.canon(theirs) != V.canon(ours):
                fails.add("DERIVATION_MISMATCH",
                          "engineering_review/runs[%s]/%s" % (rid, key),
                          "stated %s, derived %s" % (theirs, ours))
        if V.canon((scan.get(rid) or {}).get("checks")) != \
                V.canon(item.get("checks")):
            fails.add("DERIVATION_MISMATCH",
                      "engineering_review/checks[%s]" % rid,
                      "derived %s, the scan's %s" % (
                          item.get("checks"),
                          (scan.get(rid) or {}).get("checks")))
        held = sorted([w[0], (derived[w[0]].get("checks") or {}), (
            scan.get(w[0]) or {}).get("checks")]
            for w in r.get("waits") or [] if w[0] in derived)
        stated_held = sorted([h.get("subject"), h.get("checks") or {},
                              h.get("checks") or {}]
                             for h in u.get("held_waits") or [])
        if V.canon(held) != V.canon(stated_held) or V.canon(
                u.get("waits") or []) != V.canon(r.get("waits") or []):
            fails.add("DERIVATION_MISMATCH",
                      "engineering_review/runs[%s]/held_waits" % rid,
                      "stated %s, derived %s" % (stated_held, held))
    own = {}
    for kind in V.ENGINEERING_KINDS:
        own[kind] = _verdict_of([
            (derived.get(subject) or {}).get("checks", {}).get(kind)
            for r in mine for subject in [r["orchestration_id"]] + [
                w[0] for w in r.get("waits") or []]])
        said_kind = ((stated.get("readings") or {}).get(kind) or {}).get(
            "verdict")
        if said_kind != own[kind]:
            fails.add("DERIVATION_MISMATCH",
                      "engineering_review/readings/%s/verdict" % kind,
                      "stated %s, derived %s" % (said_kind, own[kind]))
    whole = _verdict_of(list(own.values()))
    if stated.get("verdict") != whole:
        fails.add("DERIVATION_MISMATCH", "engineering_review/verdict",
                  "stated %s, derived %s" % (stated.get("verdict"), whole))
    return {"runs": len(mine), "readings": own, "engineering": whole}


def check_self_update(docs, src, fails):
    """Work order 5 (D-TF-96, D-TF-97): the package's self-deployment
    document, derived again from the generation's copy: the facts by the
    verifier's reader, the four readings by its checks over them and the
    scan's launches, each subject's verdicts (which must be the scan's),
    each reading's verdict and the document's."""
    stated = docs.get("self_deployment.json")
    if stated is None:
        return {"subjects": None}
    if stated.get("subjects") is None:
        return {"subjects": 0}
    d = object.__new__(V.Derivation)
    d.intel, d.auth, d.store = src.intel, src.auth, src.store
    d.repo = None
    doc = d.self_update()
    derived = dict((i["subject"], i) for i in V.self_update_checks(
        {"self_update.json": doc, "launches.json": src.launches()}))
    scan = dict((i.get("subject"), i) for i in src.self_update_items())
    said = dict((s.get("subject"), s) for s in stated["subjects"] or [])
    if sorted(said) != sorted(derived):
        fails.add("DERIVATION_MISMATCH", "self_deployment/subjects",
                  "stated %s, derived %s" % (sorted(said)[:6],
                                             sorted(derived)[:6]))
    for subject, item in derived.items():
        theirs = (said.get(subject) or {}).get("checks")
        if V.canon(theirs) != V.canon(item.get("checks")):
            fails.add("DERIVATION_MISMATCH",
                      "self_deployment/subjects[%s]/checks" % subject,
                      "stated %s, derived %s" % (theirs, item.get("checks")))
        if V.canon((scan.get(subject) or {}).get("checks")) != \
                V.canon(item.get("checks")):
            fails.add("DERIVATION_MISMATCH",
                      "self_deployment/checks[%s]" % subject,
                      "derived %s, the scan's %s" % (
                          item.get("checks"),
                          (scan.get(subject) or {}).get("checks")))
    own = {}
    for kind in V.SU_KINDS:
        own[kind] = _verdict_of([i["checks"].get(kind)
                                 for i in derived.values()])
        said_kind = ((stated.get("readings") or {}).get(kind) or {}).get(
            "verdict")
        if said_kind != own[kind]:
            fails.add("DERIVATION_MISMATCH",
                      "self_deployment/readings/%s/verdict" % kind,
                      "stated %s, derived %s" % (said_kind, own[kind]))
    whole = _verdict_of(list(own.values()))
    if stated.get("verdict") != whole:
        fails.add("DERIVATION_MISMATCH", "self_deployment/verdict",
                  "stated %s, derived %s" % (stated.get("verdict"), whole))
    if stated.get("scope_sha256") != (doc.get("scope") or {}).get(
            "scope_sha256"):
        fails.add("DERIVATION_MISMATCH", "self_deployment/scope_sha256",
                  "stated %s" % stated.get("scope_sha256"))
    records = check_authority(stated, doc, d, src, fails)
    return {"subjects": len(derived), "readings": own, "self_update": whole,
            "authority_records": records}


def unlocated(value):
    """A stated value without its locators (which LOCATORS resolves)."""
    if isinstance(value, dict):
        return dict((k, unlocated(v)) for k, v in value.items()
                    if k != "located")
    if isinstance(value, list):
        return [unlocated(v) for v in value]
    return value


def authority_derived(doc, d, src):
    """Section 23, derived again from the generation's copy: each standing
    grant's authority record, by sequence. The grants, scope and receipts
    are the verifier's reading of the copy; the launches its own; the
    intents, the journal and the standing objective are read here."""
    d.journal()
    launches = d.launches()["launches"]
    candidates = dict((w["sequence_id"], w.get("candidate"))
                      for w in d.publication().get("waits") or [])
    scope = (doc.get("scope") or {}).get("scope") or {}
    work = (scope.get("admission") or {}).get("candidates") or {}
    place = scope.get("repository") or {}
    terms = {
        "eligible_repository": dict((k, place.get(k)) for k in (
            "repository_id", "path", "common_dir", "root_commits")),
        "eligible_refs": [place.get("canonical_ref")],
        "eligible_work": dict(
            [("rule", (scope.get("admission") or {}).get("rule"))] +
            [(k, work.get(k)) for k in ("proposers", "realizations",
                                        "finding_classes", "component")]),
        "excluded_paths": work.get("excluded_paths"),
        "publications_per_driver_start": (scope.get("deployment") or {}).get(
            "publications_per_driver_start"),
        "review": (scope.get("review") or {}).get("publication")}
    standing = None
    oid = (doc.get("standing") or {}).get("objective_id")
    if oid:
        row = src.intel.one("SELECT * FROM objectives WHERE objective_id = ?",
                            (oid,))
        if row is not None:
            standing = dict((k, row[k]) for k in (
                "objective_id", "authored_by", "created_utc", "status"))
    entries = []
    for e in src.auth.rows("SELECT * FROM transition_journal ORDER BY seq"):
        p = V.parse(e["payload"], {})
        if isinstance(p, dict) and p.get("machine") in (
                "standing_permit_state", "permit_reservation",
                "effect_intent", "sequence"):
            entries.append({
                "seq": e["seq"], "machine": p["machine"],
                "subject_id": p.get("subject_id"), "rule": p.get("rule"),
                "from_state": p.get("from_state"),
                "to_state": p.get("to_state"),
                "observation": (p.get("facts") or {}).get("observation"),
                "appended_utc": e.get("appended_utc")})
    out = {}
    for grant in doc.get("grants") or []:
        sid, said = grant["sequence_id"], grant.get("facts") or {}
        effects = [{"intent_id": i["intent_id"], "effect_id": i["effect_id"],
                    "state": i["state"], "target": i.get("target"),
                    "expected_old": i.get("expected_old"),
                    "new_value": i.get("new_value"),
                    "created_utc": i["created_utc"],
                    "reservation_id": i.get("reservation_id")}
                   for i in sorted(src.auth.rows(
                       "SELECT * FROM effect_intents WHERE sequence_id = ?",
                       (sid,)), key=lambda i: (i["created_utc"],
                                               i["intent_id"]))]
        about = set([sid] + [x for e in effects for x in (
            e["intent_id"], e["reservation_id"]) if x])
        launch = None
        for l in launches:
            if (l["started_utc"] or "") <= grant["recorded_utc"] and (
                    launch is None or l["started_utc"] >=
                    launch["started_utc"]):
                launch = l
        config = None
        if launch is not None:
            data = src.store.get(launch["configuration_address"])
            config = V.parse(data.decode("utf-8", "replace"), {}) \
                if data is not None else {}
        receipt = next((r for r in doc.get("receipts") or []
                        if r["receipt_id"] == said.get("basis")), None)
        since = (grant.get("permit") or {}).get("granted_seq")
        digest = said.get("scope_sha256")
        out[sid] = {
            "sequence_id": sid,
            "objective_id": grant.get("origin_objective_id"),
            "configured_by": {
                "standing_objective": standing,
                "scope_sha256": digest,
                "scope_recorded_utc": next(
                    (s[1] for s in doc.get("scopes") or []
                     if s[2] == digest), None),
                "launch": None if launch is None else {
                    "launch_id": launch["launch_id"],
                    "started_utc": launch["started_utc"],
                    "revision": (launch["code"] or {}).get("revision"),
                    "configuration": launch["configuration_address"],
                    "self_update": ((config or {}).get("deployment")
                                    or {}).get("self_update")}},
            "scope": terms if (doc.get("scope") or {}).get(
                "scope_sha256") == digest else None,
            "received": None if receipt is None else dict(
                (k, receipt[k]) for k in ("receipt_id", "candidate_id",
                                          "finding_ids", "rule",
                                          "created_utc")),
            "review": said.get("review"),
            "grant": dict(
                [("event_key", grant["event_key"]),
                 ("recorded_utc", grant["recorded_utc"]),
                 ("changes", grant.get("changes"))] +
                [(k, said.get(k)) for k in (
                    "rule", "basis", "attempt_id", "target_ref",
                    "expected_old", "new_value")]),
            "permit": grant.get("permit"),
            "effects": effects,
            "candidate": candidates.get(sid),
            "acceptance": d.accepted.get(sid),
            "journal": [e for e in entries if e["subject_id"] in about and
                        since is not None and e["seq"] >= since],
            "remaining": said.get("left")}
    return out


def check_authority(stated, doc, d, src, fails):
    """Section 23: the package states one authority record per standing
    grant, each as the generation's copy has it."""
    derived = authority_derived(doc, d, src) if doc.get("grants") else {}
    said = dict((r.get("sequence_id"), r)
                for r in stated.get("authority") or [])
    if sorted(said, key=str) != sorted(derived) or \
            len(said) != len(stated.get("authority") or []):
        fails.add("DERIVATION_MISMATCH", "self_deployment/authority",
                  "stated %s, derived %s" % (sorted(said, key=str),
                                             sorted(derived)))
    for sid, record in derived.items():
        theirs = unlocated(said.get(sid) or {})
        for key in sorted(set(record) | set(theirs)):
            if V.canon(theirs.get(key)) != V.canon(record.get(key)):
                fails.add("DERIVATION_MISMATCH",
                          "self_deployment/authority[%s]/%s" % (sid, key),
                          "stated %s, derived %s" % (
                              V.canon(theirs.get(key)),
                              V.canon(record.get(key))))
    return len(derived)


# Work order 6: the readings of seat support belong to the organization, so
# every package states all of them.
AUTHORITY_ORGANIZATION = ("DEMONSTRATION_CURRENT_SUPPORT",
                          "SEAT_CURRENT_SUPPORT", "STEWARDSHIP_TRIGGER")
AUTHORITY_COLLECTIONS = ("requests", "evaluations", "permits", "allowances",
                         "authorizations", "permit_state", "intents",
                         "reviews", "run_policy_results", "support_changes",
                         "support_triggers", "support_demotions",
                         "occupancy", "retries")


def authority_scope_derived(src, oid):
    """An objective's part of the authority facts: the sequences its
    admitted proposals name, its runs, its sequences' assignments."""
    sequences = sorted(set(r["sequence_id"] for r in src.intel.rows(
        "SELECT sequence_id FROM proposals WHERE objective_id = ? AND status"
        " = 'ADMITTED' AND sequence_id IS NOT NULL", (oid,))))
    mine = set(sequences)
    return {"objective_id": oid, "sequences": sequences,
            "runs": sorted(r["orchestration_id"] for r in src.intel.rows(
                "SELECT orchestration_id FROM orchestration_runs WHERE"
                " objective_id = ?", (oid,))),
            "assignments": sorted(r["assignment_id"] for r in src.intel.rows(
                "SELECT assignment_id, sequence_id FROM"
                " project_assignments") if r["sequence_id"] in mine)}


def authority_part(doc, scope):
    """The objective's facts of the verifier's reading (the package states
    the same collections by the same rule)."""
    seqs, runs = set(scope["sequences"]), set(scope["runs"])
    assigned = set(scope["assignments"])
    requests = [q for q in doc.get("requests") or []
                if q["sequence_id"] in seqs]
    permits = [p for p in doc.get("permits") or []
               if p["sequence_id"] in seqs]
    sources = set(p["source_id"] for p in permits)
    asked = set(q["request_id"] for q in requests)
    return {
        "requests": requests,
        "evaluations": [e for e in doc.get("evaluations") or []
                        if e.get("request_id") in asked],
        "permits": permits,
        "allowances": [a for a in doc.get("allowances") or []
                       if a["allowance_id"] in sources],
        "authorizations": [a for a in doc.get("authorizations") or []
                           if any(e["sequence_id"] in seqs or
                                  e["entry_id"] in sources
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
                      if a["assignment_id"] in assigned],
        "retries": [r for r in doc.get("retries") or []
                    if r["replaced_sequence"] in seqs]}


def _authority_kind(item):
    return sorted(item.get("checks") or {})[0]


def check_authority_plane(docs, src, fails):
    """Work order 6 (D-TF-110 to D-TF-119): the package's authority
    document, derived again from the generation's copy. The facts by the
    verifier's reader; the objective's part of them; the twelve readings by
    the verifier's checks over them (its own grounding of each review, the
    seats and sequences as the scan states them, which the verifier holds
    to the copy); each subject's verdicts, which must also be the scan's;
    each reading's verdict and the document's."""
    stated = docs.get("authority.json")
    if stated is None:
        return {"subjects": None}
    if stated.get("subjects") is None:
        return {"subjects": 0}
    oid = stated.get("objective_id")
    d = object.__new__(V.Derivation)
    d.intel, d.auth, d.store, d.repo = src.intel, src.auth, src.store, \
        src.repo
    doc = d.authority()
    scope = authority_scope_derived(src, oid)
    if V.canon(stated.get("scope")) != V.canon(scope):
        fails.add("DERIVATION_MISMATCH", "authority/scope",
                  "stated %s, derived %s" % (V.canon(stated.get("scope")),
                                             V.canon(scope)))
    part = authority_part(doc, scope)
    for name in AUTHORITY_COLLECTIONS:
        theirs = (stated.get("facts") or {}).get(name)
        if V.canon(theirs) != V.canon(part[name]):
            fails.add("DERIVATION_MISMATCH", "authority/facts/%s" % name,
                      "the package states another %s than the copy holds"
                      % name)
    subjects = set(q["request_id"] for q in part["requests"])
    for p in part["permits"]:
        subjects.update((p["permit_id"], "permit:" + p["permit_id"],
                         p["source_id"]))
    subjects.update(a["authorization_id"] for a in part["authorizations"])
    subjects.update(c["sequence_id"] for c in part["permit_state"])
    for r in part["reviews"]:
        subjects.update((r["sequence_id"],
                         (r.get("obligation") or {}).get("obligation_id")))
    subjects.update("run:%s:%s" % (r["run"], r["node_key"])
                    for r in part["run_policy_results"])
    subjects.update(a["assignment_id"] for a in part["occupancy"])
    subjects.update(r["proposal_id"] for r in part["retries"])
    truth = {"authority.json": doc, "authority_reground": d.reground(doc),
             "seats.json": src.facts_doc("seats.json"),
             "sequences.json": src.facts_doc("sequences.json")}
    derived = {}
    for i in V.authority_checks(truth):
        kind = _authority_kind(i)
        if kind in AUTHORITY_ORGANIZATION or i["subject"] in subjects:
            derived[(kind, str(i["subject"]))] = i
    said = dict(((s.get("kind"), str(s.get("subject"))), s)
                for s in stated.get("subjects") or [])
    scan = dict(((_authority_kind(i), str(i.get("subject"))), i)
                for i in src.authority_items())
    if sorted(said) != sorted(derived):
        fails.add("DERIVATION_MISMATCH", "authority/subjects",
                  "stated %s, derived %s" % (sorted(said)[:6],
                                             sorted(derived)[:6]))
    for key, item in derived.items():
        theirs = (said.get(key) or {}).get("checks")
        if V.canon(theirs) != V.canon(item.get("checks")):
            fails.add("DERIVATION_MISMATCH",
                      "authority/subjects[%s:%s]/checks" % key,
                      "stated %s, derived %s" % (theirs, item.get("checks")))
        if V.canon((scan.get(key) or {}).get("checks")) != \
                V.canon(item.get("checks")):
            fails.add("DERIVATION_MISMATCH",
                      "authority/checks[%s:%s]" % key,
                      "derived %s, the scan's %s" % (
                          item.get("checks"),
                          (scan.get(key) or {}).get("checks")))
    own = {}
    for kind in V.AU_KINDS:
        own[kind] = _verdict_of([i["checks"].get(kind)
                                 for (k, _s), i in derived.items()
                                 if k == kind])
        said_kind = ((stated.get("readings") or {}).get(kind) or {}).get(
            "verdict")
        if said_kind != own[kind]:
            fails.add("DERIVATION_MISMATCH",
                      "authority/readings/%s/verdict" % kind,
                      "stated %s, derived %s" % (said_kind, own[kind]))
    whole = _verdict_of(list(own.values()))
    if stated.get("verdict") != whole:
        fails.add("DERIVATION_MISMATCH", "authority/verdict",
                  "stated %s, derived %s" % (stated.get("verdict"), whole))
    return {"subjects": len(derived), "readings": own, "authority": whole}


RESEARCH_COLLECTIONS = ("questions", "budgets", "units", "catalogs",
                        "snapshots", "profiles", "launches", "packets",
                        "views", "consumption", "terminals")


def research_part(doc, oid):
    """(scope, facts): an objective's part of the research facts, by the
    rule the package states them by: its questions, their launches, and the
    snapshots, profiles and catalogs those launches name."""
    mine = sorted(q["question_id"] for q in doc.get("questions") or []
                  if q["objective_id"] == oid)
    qs = set(mine)
    launches = [x for x in doc.get("launches") or []
                if x["question_id"] in qs]
    scope = {"objective_id": oid, "questions": mine,
             "attempts": sorted(x["attempt_id"] for x in launches),
             "snapshots": sorted({x["snapshot_id"] for x in launches
                                  if x.get("snapshot_id")}),
             "profiles": sorted({x["profile_id"] for x in launches
                                 if x.get("profile_id")}),
             "catalogs": sorted({x["catalog_id"] for x in launches
                                 if x.get("catalog_id")})}
    atts = set(scope["attempts"])
    facts = {
        "questions": [q for q in doc.get("questions") or []
                      if q["question_id"] in qs],
        "budgets": [b for b in doc.get("budgets") or []
                    if b["objective_id"] == oid],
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
        "packets": [p for p in doc.get("packets") or []
                    if p["question_id"] in qs],
        "views": [v for v in doc.get("views") or []
                  if v["question_id"] in qs],
        "consumption": [c for c in doc.get("consumption") or []
                        if c["question_id"] in qs],
        "terminals": [t for t in doc.get("terminals") or []
                      if t["holder_attempt"] in atts]}
    return scope, facts


def check_research_plane(docs, src, fails):
    """Work order 7: the package's research document, derived again from
    the generation's copy. The facts by the verifier's reader; the
    objective's part of them; the sixteen research readings by the
    verifier's checks over them (its own grounding of every evidence
    reference); each subject's verdicts, which must also be the scan's;
    each reading's verdict and the document's. A package of work that asked
    no research question has no research document."""
    stated = docs.get("research.json")
    if stated is None:
        return {"subjects": None}
    oid = stated.get("objective_id")
    d = object.__new__(V.Derivation)
    d.intel, d.auth, d.store, d.repo = src.intel, src.auth, src.store, \
        src.repo
    doc = d.research()
    scope, part = research_part(doc, oid)
    if V.canon(stated.get("scope")) != V.canon(scope):
        fails.add("DERIVATION_MISMATCH", "research/scope",
                  "stated %s, derived %s" % (V.canon(stated.get("scope")),
                                             V.canon(scope)))
    for name in RESEARCH_COLLECTIONS:
        theirs = (stated.get("facts") or {}).get(name)
        if V.canon(theirs) != V.canon(part[name]):
            fails.add("DERIVATION_MISMATCH", "research/facts/%s" % name,
                      "the package states other %s than the copy holds"
                      % name)
    subjects = set()
    for q in part["questions"]:
        subjects.update((q["question_id"], q["objective_id"]))
    subjects.update(b["budget_id"] for b in part["budgets"])
    subjects.update(c["catalog_id"] for c in part["catalogs"])
    subjects.update(s["snapshot_id"] for s in part["snapshots"])
    subjects.update(p["profile_id"] for p in part["profiles"])
    subjects.update(x["attempt_id"] for x in part["launches"])
    subjects.update(p["packet_id"] for p in part["packets"])
    subjects.update(v["view_id"] for v in part["views"])
    subjects.update(c["consumption_id"] for c in part["consumption"])
    truth = {"research.json": doc,
             "research_reground": V.rs_reground(doc, src.repo)}
    derived = {}
    for i in V.research_checks(truth):
        if i["subject"] in subjects:
            derived[(_authority_kind(i), str(i["subject"]))] = i
    said = dict(((s.get("kind"), str(s.get("subject"))), s)
                for s in stated.get("subjects") or [])
    scan = dict(((_authority_kind(i), str(i.get("subject"))), i)
                for i in src.research_items())
    if sorted(said) != sorted(derived):
        fails.add("DERIVATION_MISMATCH", "research/subjects",
                  "stated %s, derived %s" % (sorted(said)[:6],
                                             sorted(derived)[:6]))
    for key, item in derived.items():
        theirs = (said.get(key) or {}).get("checks")
        if V.canon(theirs) != V.canon(item.get("checks")):
            fails.add("DERIVATION_MISMATCH",
                      "research/subjects[%s:%s]/checks" % key,
                      "stated %s, derived %s" % (theirs, item.get("checks")))
        if V.canon((scan.get(key) or {}).get("checks")) != \
                V.canon(item.get("checks")):
            fails.add("DERIVATION_MISMATCH",
                      "research/checks[%s:%s]" % key,
                      "derived %s, the scan's %s" % (
                          item.get("checks"),
                          (scan.get(key) or {}).get("checks")))
    own = {}
    for kind in V.RS_KINDS:
        own[kind] = _verdict_of([i["checks"].get(kind)
                                 for (k, _s), i in derived.items()
                                 if k == kind])
        said_kind = ((stated.get("readings") or {}).get(kind) or {}).get(
            "verdict")
        if said_kind != own[kind]:
            fails.add("DERIVATION_MISMATCH",
                      "research/readings/%s/verdict" % kind,
                      "stated %s, derived %s" % (said_kind, own[kind]))
    whole = _verdict_of(list(own.values()))
    if stated.get("verdict") != whole:
        fails.add("DERIVATION_MISMATCH", "research/verdict",
                  "stated %s, derived %s" % (stated.get("verdict"), whole))
    return {"subjects": len(derived), "readings": own, "research": whole}


CHECKS = (("ENVELOPE", check_envelope), ("LOCATORS", check_locators),
          ("CAS", check_cas), ("ASSIGNMENTS", check_assignments),
          ("D-TF-71", check_terminal_usage),
          ("D-TF-72", check_revision_inputs), ("D-TF-73", check_citations),
          ("C8", check_carry_and_delta), ("CLOSURE", check_closure),
          ("REGRESSION", check_regression), ("D-TF-82", check_mail),
          ("REALIZATION", check_realization),
          ("REALIZATION_RECORDS", check_realization_records),
          ("D-TF-92", check_publication), ("D-TF-94", check_engineering),
          ("D-TF-96/97", check_self_update),
          ("D-TF-100/101", check_changes),
          ("D-TF-110/119", check_authority_plane),
          ("D-TF-123/140", check_research_plane))


def validate(folder, src):
    src.package = folder
    docs, fails, out = read_docs(folder), Fails(), {}
    for name, check in CHECKS:
        before = len(fails.items)
        try:
            out[name] = dict(check(docs, src, fails) or {})
        except (KeyError, TypeError, IndexError, ValueError,
                AttributeError) as exc:
            fails.add("VALIDATOR_ERROR", name, "%s: %s" % (
                type(exc).__name__, exc))
            out[name] = {}
        out[name]["verdict"] = "PASS" if len(fails.items) == before \
            else "FAIL"
    return out, fails


def _first(seq, pred):
    return next(x for x in seq if pred(x))


FAULTS = [
    ("a row locator's hash changed", "LOCATOR_MISMATCH", "objective.json",
     lambda d: d["objective"]["located"].update(row_sha256="sha256:" +
                                                "1" * 64)),
    ("a store object's size changed", "CAS_MISMATCH", "revision_inputs.json",
     lambda d: d["revisions"][-1]["SELECTED"]["object"].update(
         byte_count=d["revisions"][-1]["SELECTED"]["object"]["byte_count"]
         + 1)),
    ("a revision's coverage raised", "DERIVATION_MISMATCH",
     "revision_inputs.json",
     lambda d: _first(d["revisions"], lambda r: r["OBSERVED_READ"][
         "coverage_by_reads_naming_it"]["numerator"] < r["OBSERVED_READ"][
             "coverage_by_reads_naming_it"]["denominator"])[
         "OBSERVED_READ"]["coverage_by_reads_naming_it"].update(
         numerator=10 ** 6)),
    ("a terminal verdict flipped", "DERIVATION_MISMATCH",
     "terminal_usage.json",
     lambda d: d["sessions"][0].update(verdict="FAIL" if d["sessions"][0][
         "verdict"] == "PASS" else "PASS")),
    ("the terminal document's verdict changed", "DERIVATION_MISMATCH",
     "terminal_usage.json",
     lambda d: d.update(verdict="FAIL" if d["verdict"] == "PASS"
                        else "PASS")),
    ("a failing citation line dropped", "DERIVATION_MISMATCH",
     "citation_visibility.json", lambda d: d["failing_lines"].pop()),
    ("fulfillment said FULFILLED", "DERIVATION_MISMATCH",
     "fulfillment_status.json",
     lambda d: d.update(fulfillment="FULFILLED" if d["fulfillment"] !=
                        "FULFILLED" else "LIMIT_EXHAUSTED")),
    # D-TF-94: what an engineering objective's reviews leave rejected is part
    # of its fulfillment; a package that drops it says it was accepted.
    ("an engineering objective's rejected design dropped",
     "DERIVATION_MISMATCH", "fulfillment_status.json",
     lambda d: d["basis"]["engineering_review"]["rejected"].pop()),
    # PROP-46: a unit retired waiting on a spent budget (O17) is a budget's
    # refusal; a package that drops it, or reads it as another form, fails.
    ("a budget's O17 retirement dropped from the refusals",
     "DERIVATION_MISMATCH", "fulfillment_status.json",
     lambda d: d["basis"]["refused_for_budget"].remove(_first(
         d["basis"]["budget_exhaustion"],
         lambda e: e["form"] == "O17_RETIREMENT")["proposal_id"])),
    ("a budget's O17 retirement read as a refused proposal",
     "DERIVATION_MISMATCH", "fulfillment_status.json",
     lambda d: _first(d["basis"]["budget_exhaustion"],
                      lambda e: e["form"] == "O17_RETIREMENT").update(
         form="REFUSED_PROPOSAL")),
    ("contracts used lowered", "DERIVATION_MISMATCH",
     "budget_and_closure.json",
     lambda d: d["usage"].update(contracts=d["usage"]["contracts"] - 1)),
    ("an absent finding said carried", "DERIVATION_MISMATCH",
     "instruction_carry.json",
     lambda d: _first(d["instructions"], lambda i: i["absent"])[
         "absent"].pop()),
    ("a review-7 finding reclassified", "DERIVATION_MISMATCH",
     "review_delta.json",
     lambda d: d["rows"][0].update(classification="NEW" if d["rows"][0][
         "classification"] != "NEW" else "RECURRENCE")),
    ("a document names another generation", "ENVELOPE_MISMATCH",
     "sessions.json", lambda d: d.update(generation="gen:sha256:" + "0" * 64)),
    ("a regression failure dropped", "DERIVATION_MISMATCH",
     "regression_summary.json", lambda d: d["runs"][-1]["failed"].pop()),
    # Work order 5, section 29: who was staffed.
    ("an assignment dropped", "DERIVATION_MISMATCH", "assignments.json",
     lambda d: d["assignments"].pop()),
    ("an assignment said to be another specialist's", "DERIVATION_MISMATCH",
     "assignments.json",
     lambda d: _first(d["assignments"], lambda a: True).update(
         specialist_id="sp_" + "0" * 32)),
    # D-TF-82: a package that overstates or loses any part of its mail.
    ("a mail direction's shown flag flipped", "DERIVATION_MISMATCH",
     "mail.json",
     lambda d: d["directions"]["delegator_to_later_session"].update(
         shown=not d["directions"]["delegator_to_later_session"]["shown"])),
    ("a mail message's lifecycle shortened", "DERIVATION_MISMATCH",
     "mail.json", lambda d: _first(d["messages"], lambda m: len(
         m["lifecycle"]) > 2)["lifecycle"].pop()),
    ("a mail message's verifier verdict flipped", "DERIVATION_MISMATCH",
     "mail.json",
     lambda d: _first(d["messages"], lambda m: m["checks"])["checks"].update(
         MAIL_CHAIN="FAIL" if _first(d["messages"], lambda m: m["checks"])[
             "checks"].get("MAIL_CHAIN") != "FAIL" else "PASS")),
    ("the mail document's verdict changed", "DERIVATION_MISMATCH",
     "mail.json",
     lambda d: d.update(verdict="FAIL" if d["verdict"] != "FAIL"
                        else "PASS")),
    # Work order 2026-12-02: a package that overstates or loses any part of
    # the realization readings.
    ("a realization reading's verdict changed", "DERIVATION_MISMATCH",
     "realization.json",
     lambda d: (lambda r: r.update(verdict="FAIL" if r["verdict"] != "FAIL"
                                   else "PASS"))(_first(
         d["readings"].values(), lambda r: r["items"]))),
    ("a realization subject's verifier verdict flipped",
     "DERIVATION_MISMATCH", "realization.json",
     lambda d: (lambda i: i.update(verdict="FAIL" if i["verdict"] != "FAIL"
                                   else "PASS"))(_first(
         d["readings"].values(), lambda r: r["items"])["items"][0])),
    ("a realization subject dropped from its reading", "DERIVATION_MISMATCH",
     "realization.json",
     lambda d: _first(d["readings"].values(), lambda r: r["items"])[
         "items"].pop()),
    ("the realization document's verdict changed", "DERIVATION_MISMATCH",
     "realization.json",
     lambda d: d.update(verdict="FAIL" if d["verdict"] != "FAIL"
                        else "PASS")),
    # Phase 18: a record document that states a record otherwise.
    ("a decision's route stated otherwise", "DERIVATION_MISMATCH",
     "coordinator_decisions.json",
     lambda d: (lambda x: x.update(elevation_mode="DIRECT" if x[
         "elevation_mode"] != "DIRECT" else "ORCHESTRATOR_ELEVATED"))(
         _first(d["decisions"], lambda x: True))),
    ("a finding's owner dropped", "DERIVATION_MISMATCH",
     "finding_ownership.json", lambda d: d["owners"].pop()),
    ("a planning input's constraint identity stated otherwise",
     "DERIVATION_MISMATCH", "engineering_reasoning.json",
     lambda d: _first(d["planning_inputs"], lambda p: True).update(
         constraints_sha256="sha256:" + "6" * 64)),
    ("a candidate's admission stated otherwise", "DERIVATION_MISMATCH",
     "objective_candidates.json",
     lambda d: _first(d["candidates"], lambda c: True).update(
         status="REFUSED" if _first(d["candidates"], lambda c: True)[
             "status"] != "REFUSED" else "MINTED")),
    # Work order 5 (D-TF-95): a package that loses a problem's return.
    ("a recurrence's record dropped", "DERIVATION_MISMATCH",
     "objective_candidates.json", lambda d: d["recurrences"].pop()),
    # Work order 4 (D-TF-92): a package that overstates or loses any part of
    # the publication boundary.
    ("a waiting unit's reading verdict flipped", "DERIVATION_MISMATCH",
     "publication_wait.json",
     lambda d: (lambda c: c.update(PUBLICATION_WAIT_CLOSURE="FAIL" if c.get(
         "PUBLICATION_WAIT_CLOSURE") != "FAIL" else "PASS"))(_first(
             d["units"], lambda u: u["checks"])["checks"])),
    ("a waiting unit's candidate stated otherwise", "DERIVATION_MISMATCH",
     "publication_wait.json",
     lambda d: _first(d["units"], lambda u: True)["candidate"].update(
         tree="0" * 40)),
    ("a unit said no longer waiting", "DERIVATION_MISMATCH",
     "publication_wait.json",
     lambda d: d["waiting_at_the_boundary"].pop()),
    ("the publication document's verdict changed", "DERIVATION_MISMATCH",
     "publication_wait.json",
     lambda d: d.update(verdict="FAIL" if d["verdict"] != "FAIL"
                        else "PASS")),
    # Work order 5 (D-TF-94): a package that overstates or loses any part of
    # an engineering objective's semantic completion.
    ("an engineering run's reading verdict flipped", "DERIVATION_MISMATCH",
     "engineering_review.json",
     lambda d: (lambda c: c.update(ENGINEERING_FULFILLMENT="FAIL" if c.get(
         "ENGINEERING_FULFILLMENT") != "FAIL" else "PASS"))(_first(
             d["runs"], lambda r: r["checks"])["checks"])),
    ("an engineering project's wait dropped", "DERIVATION_MISMATCH",
     "engineering_review.json",
     lambda d: _first(d["runs"], lambda r: r.get("waits"))["waits"].pop()),
    ("an engineering run's recorded fulfillment stated otherwise",
     "DERIVATION_MISMATCH", "engineering_review.json",
     lambda d: (lambda rec: rec.update(
         fulfillment="LIMIT_EXHAUSTED" if rec.get("fulfillment") !=
         "LIMIT_EXHAUSTED" else "FULFILLED"))(_first(
             d["runs"], lambda r: r.get("recorded"))["recorded"])),
    ("an engineering run's governing review stated otherwise",
     "DERIVATION_MISMATCH", "engineering_review.json",
     lambda d: _first((d_ for r in d["runs"] for d_ in (
         r.get("derived") or {}).get("designs") or []),
         lambda d_: True).update(review_sequence_id="sq_" + "f" * 32)),
    # Work order 5 (D-TF-100, D-TF-101): a package that overstates or loses
    # any part of a source change's review.
    ("a source change's reading verdict flipped", "DERIVATION_MISMATCH",
     "change_review.json",
     lambda d: (lambda s: s["checks"].update(
         {k: "FAIL" if v != "FAIL" else "PASS"
          for k, v in s["checks"].items()}))(_first(
              d["subjects"], lambda s: s["checks"]))),
    ("a source change's review judged otherwise", "DERIVATION_MISMATCH",
     "change_review.json",
     lambda d: (lambda r: r.update(
         judgment="ACCEPT" if r.get("judgment") != "ACCEPT" else "REJECT"))(
             _first(d["reviews"], lambda r: r.get("judgment")))),
    ("a source change's review said to have read another commit",
     "DERIVATION_MISMATCH", "change_review.json",
     lambda d: _first(d["reviews"], lambda r: r.get("candidate")).update(
         source_revision="0" * 40)),
    ("a source change dropped from its run", "DERIVATION_MISMATCH",
     "change_review.json",
     lambda d: _first(d["runs"], lambda r: r["changes"])["changes"].pop()),
    # Work order 5 (D-TF-96, D-TF-97).
    ("a self-update subject's reading stated otherwise",
     "DERIVATION_MISMATCH", "self_deployment.json",
     lambda d: (lambda c: c.update({k: "FAIL" if v != "FAIL" else "PASS"
                                    for k, v in c.items()}))(_first(
         d["subjects"], lambda s: s["checks"])["checks"])),
    ("the self-deployment verdict stated otherwise", "DERIVATION_MISMATCH",
     "self_deployment.json",
     lambda d: d.update(verdict="FAIL" if d.get("verdict") != "FAIL"
                        else "PASS")),
    # Section 23: an authority record that says another thing than the
    # ledger, or one that is missing.
    ("a standing grant's remaining allowance stated otherwise",
     "DERIVATION_MISMATCH", "self_deployment.json",
     lambda d: _first(d["authority"], lambda r: True).update(remaining=99)),
    ("a standing grant's publication stated otherwise",
     "DERIVATION_MISMATCH", "self_deployment.json",
     lambda d: _first((e for r in d["authority"] for e in r["effects"]),
                      lambda e: True).update(new_value="0" * 40)),
    ("a standing grant's accepting review dropped", "DERIVATION_MISMATCH",
     "self_deployment.json",
     lambda d: _first(d["authority"], lambda r: r["review"]).update(
         review=None)),
    ("a standing grant's authority record dropped", "DERIVATION_MISMATCH",
     "self_deployment.json", lambda d: d["authority"].pop()),
    # Work order 6 (D-TF-110 to D-TF-119): a package that says another thing
    # than the ledger about who authorized a publication, what a review's
    # facts showed, or what a reading found.
    ("an authority reading stated otherwise", "DERIVATION_MISMATCH",
     "authority.json",
     lambda d: (lambda c: c.update({k: "FAIL" if v != "FAIL" else "PASS"
                                    for k, v in c.items()}))(_first(
         d["subjects"], lambda s: s["checks"])["checks"])),
    ("the authority document's verdict stated otherwise",
     "DERIVATION_MISMATCH", "authority.json",
     lambda d: d.update(verdict="FAIL" if d.get("verdict") != "FAIL"
                        else "PASS")),
    ("a permit said to come from another authority source",
     "DERIVATION_MISMATCH", "authority.json",
     lambda d: _first(d["facts"]["permits"], lambda p: True).update(
         source_id="oe_" + "0" * 32)),
    ("an operator's words stated otherwise", "DERIVATION_MISMATCH",
     "authority.json",
     lambda d: _first(d["facts"]["authorizations"], lambda a: True).update(
         operator_word={"words": "another word"})),
    ("a review's grounding stated otherwise", "DERIVATION_MISMATCH",
     "authority.json",
     lambda d: (lambda r: r.update(grounding=dict(
         r["grounding"], result="REVIEW_EVIDENCE_MISMATCH"
         if r["grounding"].get("result") == "REVIEW_EVIDENCE_VALID"
         else "REVIEW_EVIDENCE_VALID")))(_first(
             d["facts"]["reviews"], lambda r: r.get("grounding")))),
    ("a publication request dropped", "DERIVATION_MISMATCH",
     "authority.json", lambda d: d["facts"]["requests"].pop()),
    # Work order 7: a package that says another thing than the ledger about
    # what research was asked, what a stream reported or what its evidence
    # grounded, or what a research reading found.
    ("a research reading stated otherwise", "DERIVATION_MISMATCH",
     "research.json",
     lambda d: (lambda c: c.update({k: "FAIL" if v != "FAIL" else "PASS"
                                    for k, v in c.items()}))(_first(
         d["subjects"], lambda s: s["checks"])["checks"])),
    ("the research document's verdict stated otherwise",
     "DERIVATION_MISMATCH", "research.json",
     lambda d: d.update(verdict="FAIL" if d.get("verdict") != "FAIL"
                        else "PASS")),
    ("a research packet's claim stated otherwise", "DERIVATION_MISMATCH",
     "research.json",
     lambda d: _first(d["facts"]["packets"], lambda p: p["payload"].get(
         "responses"))["payload"]["responses"][0].update(
         claim="another claim")),
    ("a research packet dropped", "DERIVATION_MISMATCH", "research.json",
     lambda d: d["facts"]["packets"].pop()),
    ("a reading of a research view said to be another's",
     "DERIVATION_MISMATCH", "research.json",
     lambda d: _first(d["facts"]["consumption"], lambda c: True).update(
         consumer="SOMEONE")),
]


def run_faults(folder, src):
    results = []
    for title, expected, doc, plant in FAULTS:
        work = tempfile.mkdtemp(prefix="package-fault-")
        try:
            copy_dir = os.path.join(work, "p")
            shutil.copytree(folder, copy_dir)
            path = os.path.join(copy_dir, doc)
            if not os.path.isfile(path):
                # A package made before the document existed (mail.json
                # came with D-TF-82).
                results.append({"fault": title, "expected": expected,
                                "caught": None,
                                "note": "the package has no %s" % doc})
                continue
            data = V.read_json(path)
            before = V.canon(data)
            try:
                plant(data)
            except (StopIteration, IndexError, KeyError, TypeError):
                results.append({"fault": title, "expected": expected,
                                "caught": None,
                                "note": "nothing in this package to plant"
                                        " it in"})
                continue
            if V.canon(data) == before:
                results.append({"fault": title, "expected": expected,
                                "caught": None, "note": "the plant changed"
                                                        " nothing"})
                continue
            V.write_json(path, data)
            _out, fails = validate(copy_dir, src)
            results.append({"fault": title, "expected": expected,
                            "caught": expected in fails.codes(),
                            "codes": fails.codes()})
        finally:
            shutil.rmtree(work, ignore_errors=True)
    return results


def seal(folder):
    files = {}
    for name in sealed_files(folder):
        path = os.path.join(folder, *name.split("/"))
        files[name] = {"sha256": V.hash_path(path),
                       "bytes": os.path.getsize(path)}
    raw = (json.dumps({"validator": VALIDATOR_ID, "files": files},
                      sort_keys=True, indent=1) + "\n").encode("utf-8")
    with open(os.path.join(folder, "manifest.json"), "wb") as fh:
        fh.write(raw)
    sealed = hashlib.sha256(raw).hexdigest()
    with open(os.path.join(folder, "manifest.sha256"), "w", encoding="utf-8",
              newline="\n") as fh:
        fh.write("%s  manifest.json\n" % sealed)
    return sealed


def check_sealed(folder):
    """A sealed package read again, as it was sealed: manifest.sha256 names
    manifest.json's hash, manifest.json names every other file's sha256
    and size, and the folder holds exactly those files. Run on a copy taken
    from Git (git archive) it shows the commit holds the package byte for
    byte. Returns the differences (none for a package that holds)."""
    try:
        with open(os.path.join(folder, "manifest.json"), "rb") as fh:
            raw = fh.read()
        with open(os.path.join(folder, "manifest.sha256"), "r",
                  encoding="utf-8") as fh:
            named = fh.read().strip()
    except OSError as exc:
        return ["the package is not sealed: %s" % exc]
    out = []
    if named != "%s  manifest.json" % hashlib.sha256(raw).hexdigest():
        out.append("manifest.sha256 does not name manifest.json's hash")
    try:
        files = json.loads(raw.decode("utf-8")).get("files") or {}
    except (UnicodeDecodeError, ValueError):
        return out + ["manifest.json is not one JSON object"]
    present = sealed_files(folder)
    for name in sorted(set(files) | set(present)):
        if name not in files:
            out.append("%s is not in the manifest" % name)
        elif name not in present:
            out.append("%s is missing" % name)
        else:
            path = os.path.join(folder, *name.split("/"))
            if V.hash_path(path) != files[name].get("sha256") or \
                    os.path.getsize(path) != files[name].get("bytes"):
                out.append("%s differs from the manifest" % name)
    return out


def sealed_files(folder):
    """Every file a sealed folder holds, by its path from the folder with
    "/" between parts (a package may keep files in a subfolder, as B23's
    objects/ does), leaving out the manifest itself."""
    out = []
    for root, _dirs, names in os.walk(folder):
        rel = os.path.relpath(root, folder)
        for name in names:
            path = name if rel == "." else "/".join(
                rel.split(os.sep) + [name])
            if path not in SEALED:
                out.append(path)
    return sorted(out)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--package")
    p.add_argument("--scan")
    p.add_argument("--repo")
    p.add_argument("--check-sealed", metavar="FOLDER", default=None,
                   help="only read a sealed package again against its"
                        " manifest (for a copy taken from Git), writing"
                        " nothing")
    args = p.parse_args(argv)
    if args.check_sealed:
        folder = os.path.abspath(args.check_sealed)
        diffs = check_sealed(folder)
        count = len(sealed_files(folder)) if os.path.isdir(folder) else 0
        print("sealed package %s: %s (%d files)" % (
            folder, "HOLDS" if not diffs else "DIFFERS", count))
        for d in diffs:
            print("  " + d)
        return 0 if not diffs else 1
    if not (args.package and args.scan and args.repo):
        p.error("--package, --scan and --repo are required")
    folder = os.path.abspath(args.package)
    src = Sources(os.path.abspath(args.scan), os.path.abspath(args.repo))
    checks, fails = validate(folder, src)
    faults = run_faults(folder, src)
    caught = [f["caught"] for f in faults if f["caught"] is not None]
    here = {n: V.hash_path(os.path.join(HERE, n))
            for n in ("validate.py", "verify.py", "package.py", "extract.py")}
    gid = src.gen["generation_id"]
    V.write_json(os.path.join(folder, "independent_validation.json"), {
        "validator": VALIDATOR_ID, "generation": gid, "tools": here,
        "checks": checks, "failures": fails.items,
        "verdict": "PASS" if not fails.items else "FAIL"})
    V.write_json(os.path.join(folder, "adversarial_matrix.json"), {
        "validator": VALIDATOR_ID, "generation": gid, "faults": faults,
        "caught": [sum(caught), len(caught)]})
    sealed = seal(folder)
    print("package %s: validation %s (%d failures); faults caught %d of %d;"
          " manifest %s" % (folder, "PASS" if not fails.items else "FAIL",
                            len(fails.items), sum(caught), len(caught),
                            sealed))
    for name, check in checks.items():
        print("  %-9s %s" % (name, check.get("verdict")))
    for f in fails.items[:20]:
        print("  %s %s %s" % (f["code"], f["where"], f["detail"][:200]))
    return 0 if not fails.items and all(caught) else 1


if __name__ == "__main__":
    sys.exit(main())
