"""The semantic fulfillment audit of one scan (work order 5, section 24).

One entry per objective of the ledger: its declared realization and the route
the Coordinator gave it, who plans on that route, its units and the states of
their sequences, its reviews and what each judged, what it published and what
waits at the publication authority, its runs, what its newest completed run
recorded of its fulfillment and what the verifier derives, its relations to
other objectives, and two words that are kept apart:

- lifecycle: the objective's own status (ACTIVE or COMPLETE);
- semantic: what the work came to, from the run's record, the verifier's own
  derivation of it, the reviews that govern the work and the objectives it
  requires (SEMANTIC below). A completed lifecycle never stands for it.

And the requirement reconciliation (section 25): one entry per requirement
row, from the scan's own reconciliation: mechanism, fix and proof; before and
after by check; era and scope; its current verdict (CURRENT below); and, for
each row that is not PASS, the reason stated in the file ``--reasons`` names.
With that file given, a row that is not PASS and has no reason is refused.

    python audit.py --scan SCAN --out FOLDER [--reasons FILE]

It reads the scan's facts, verdicts and copy of the plan store and the
requirement files the scan read (refused when they have changed since),
derives each completed run's fulfillment with the verifier's rules
(verify.py), and writes fulfillment_audit and requirement_reconciliation
(.json and .md) into FOLDER. It reads no live database and writes nothing
else.
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import verify as V  # noqa: E402

AUDIT_ID = "fulfillment-audit/v1"

# What an objective's work came to.
SEMANTIC = {
    "STANDING": "the standing objective: open by design, it plans nothing"
                " of its own",
    "OPEN": "its run is open",
    "WAITING_AT_AUTHORITY": "its verified candidate waits at the publication"
                            " authority",
    "FULFILLED": "its work is done and, where reviews govern it, accepted",
    "FULFILLED_SINCE": "its own work was done and awaited objectives it"
                       " requires, each fulfilled since",
    "AWAITING": "its own work is done; an objective it requires is not"
                " fulfilled",
    "REJECTED": "it closed with work its reviews reject",
    "RETIRED": "it closed with units retired",
    "UNREVIEWED": "it closed with work no review examined",
    "BOUNDED_INCOMPLETE": "a budget ended before its work was accepted",
    "NOT_FULFILLED_BY_ITS_REVIEWS": "its record says FULFILLED; the reviews"
                                    " that govern its work say otherwise",
    "RECORD_DISPUTED": "its record and what the verifier derives from its"
                       " facts differ; both are beside it",
    "NOT_RECORDED": "it completed before fulfillment was recorded (D-TF-75);"
                    " what the verifier derives and what its newest review"
                    " judged are beside it",
}
BY_RECORD = {"COMPLETED_WITH_REJECTED_WORK": "REJECTED",
             "COMPLETED_WITH_RETIRED_UNITS": "RETIRED",
             "COMPLETED_WITH_UNREVIEWED_WORK": "UNREVIEWED",
             "LIMIT_EXHAUSTED": "BOUNDED_INCOMPLETE"}
DONE = ("FULFILLED", "FULFILLED_SINCE")
PLANNERS = {"ENGINEER_ELEVATED": "Engineer.Planning",
            "ORCHESTRATOR_ELEVATED": "the Delegator",
            "DIRECT": "no planner (Engineer.Assessment only)"}
# A binding whose unit is still its run's: what it holds is still waiting.
BOUND = ("BOUND", "ACTIVE")


def semantic(status, standing, waits, record, derived, contradicted,
             children):
    """One objective's semantic word. ``record`` is its newest completed
    run's recorded fulfillment (None when none was recorded), ``derived``
    the verifier's, ``contradicted`` whether the reviews that govern its
    work contradict its record, and ``children`` the words of the
    objectives it requires."""
    if standing:
        return "STANDING"
    if status == "ACTIVE":
        return "WAITING_AT_AUTHORITY" if waits else "OPEN"
    if record is None:
        return "NOT_RECORDED"
    if contradicted and record == "FULFILLED":
        return "NOT_FULFILLED_BY_ITS_REVIEWS"
    if derived != record:
        return "RECORD_DISPUTED"
    if record == "AWAITING_REQUIRED_OBJECTIVES":
        return "FULFILLED_SINCE" if children and all(
            c in DONE for c in children) else "AWAITING"
    return BY_RECORD.get(record, record)


def load(scan):
    facts = {}
    for name in sorted(os.listdir(os.path.join(scan, "facts"))):
        if name.endswith(".json"):
            facts[name] = V.read_json(os.path.join(scan, "facts", name))
    verdicts = V.read_json(os.path.join(scan, "verdicts", "objectives.json"))
    return facts, verdicts


def _by(rows, key):
    out = {}
    for r in rows or []:
        out.setdefault(r.get(key), []).append(r)
    return out


def _planner(decisions, standing):
    if standing:
        return "nobody (it plans nothing)"
    if not decisions:
        return "the Engineer (no Coordinator decision)"
    mode = decisions[-1].get("elevation_mode")
    return PLANNERS.get(mode, mode)


def entries(facts, verdicts, intel):
    """One entry per objective, in the order they were created."""
    realization = facts.get("realization.json") or {}
    declared = {o["objective_id"]: o for o in realization.get("objectives")
                or []}
    decisions = _by(realization.get("decisions"), "objective_id")
    modes = {r["orchestration_id"]: r for r in realization.get("runs") or []}
    relations = realization.get("relations") or []
    standing = realization.get("standing_objective")
    runs_of = _by(facts["orchestration.json"]["runs"], "objective_id")
    seqs = {s["sequence_id"]: s for s in facts["sequences.json"]["sequences"]}
    sessions = {s["attempt_id"]: s
                for s in facts["sessions.json"]["sessions"]}
    accepted = V.accepted_attempts(facts)
    reviewing = {r["sequence_id"] for r in facts["reviews.json"]["reviews"]}
    publication = facts.get("publication.json") or {}
    waits = _by(publication.get("waits"), "objective_id")
    effects = _by(publication.get("effects"), "sequence_id")
    items = {rid: (verdict, detail) for _when, rid, verdict, detail
             in V.fulfillment_items(facts, intel)}
    engineering = {c["subject"]: c for c in verdicts.get("engineering") or []}
    changes = {c["subject"]: c for c in verdicts.get("changes") or []
               if c.get("kind") == "run"}
    out = []
    for o in facts["objectives.json"]["objectives"]:
        oid = o["objective_id"]
        mine = sorted(runs_of.get(oid) or [], key=lambda r: (
            modes.get(r["orchestration_id"]) or {}).get("created_utc") or "")
        done = [r["orchestration_id"] for r in mine
                if r["orchestration_id"] in items]
        final = done[-1] if done else None
        verdict, detail = items.get(final) or (None, {})
        eng, chg = engineering.get(final) or {}, changes.get(final) or {}
        # What contradicts a FULFILLED record: a design or a source change
        # its governing review rejected. A record made before a policy names
        # none, and is not contradicted by that alone.
        contradicted = (eng.get("checks") or {}).get(
            "ENGINEERING_FULFILLMENT") == "FAIL" or any(
            c[2] == "REJECTED" for c in (chg.get("derived") or {}).get(
                "changes") or [])
        units, states, judged, published = {}, {}, [], []
        for sid, _how in o["sequences"]:
            s = seqs.get(sid) or {}
            name = (s.get("unit") or [None, sid])[1]
            units.setdefault(name, []).append(s.get("state"))
            states[s.get("state")] = states.get(s.get("state"), 0) + 1
            if sid in reviewing and sid in accepted:
                res = (sessions.get(accepted[sid][0]) or {}).get(
                    "result") or {}
                judged.append([(s.get("acceptance") or [None] * 4)[3] or "",
                               name, res.get("judgment") or
                               res.get("judgment_first_line")])
            published += [[name, e["state"], e.get("new_value"),
                           e.get("target")] for e in effects.get(sid) or []]
        judged.sort(key=lambda j: (j[0], j[1] or ""))
        out.append({
            "objective_id": oid, "lifecycle": o["status"],
            "created_utc": o["created_utc"],
            "completed_utc": o.get("completed_utc"),
            "authored_by": o.get("authored_by"),
            "declared": (declared.get(oid) or {}).get("realization"),
            "constraints": len((declared.get(oid) or {}).get("constraints")
                               or []),
            "routed": [[d["elevation_mode"], d["policy_id"]]
                       for d in decisions.get(oid) or []],
            "planned_by": _planner(decisions.get(oid), oid == standing),
            "units": {k: units[k] for k in sorted(units, key=str)},
            "sequence_states": states,
            "reviews": [[name, j] for _at, name, j in judged],
            "newest_review": ([[name, j] for _at, name, j in judged if j] or
                              [None])[-1],
            "published": published,
            "waits": [[w.get("node_key"), w.get("sequence_id")]
                      for w in waits.get(oid) or []
                      if w.get("run_status") == "ACTIVE" and
                      w.get("binding_status") in BOUND and
                      w.get("sequence_state") == "VERIFIED"],
            "runs": [[r["orchestration_id"], (modes.get(
                r["orchestration_id"]) or {}).get("mode"), r["status"]]
                for r in mine],
            "recorded": detail.get("recorded"), "own": detail.get("own"),
            "derived": detail.get("derived"),
            "reviews_give": (eng.get("derived") or {}).get("fulfillment"),
            "required": detail.get("required_objectives") or [],
            "record_verdict": verdict,
            "record_problems": (detail.get("problems") or []) +
            (eng.get("problems") or []) + (chg.get("problems") or []),
            "relations": sorted(
                [["requires" if r["kind"] == "REQUIRED_BY" else "discovered",
                  r["child_objective_id"]] for r in relations
                 if r["parent_objective_id"] == oid] +
                [["required by" if r["kind"] == "REQUIRED_BY"
                  else "discovered by", r["parent_objective_id"]]
                 for r in relations if r["child_objective_id"] == oid]),
            "semantic": None, "_standing": oid == standing,
            "_contradicted": contradicted})
    known, word = {e["objective_id"]: e for e in out}, {}

    def of(oid):
        # An objective's word rests on those it requires. A cycle among
        # them (the runtime refuses one) would read as not fulfilled.
        if oid not in word:
            word[oid] = None
            e = known[oid]
            word[oid] = semantic(
                e["lifecycle"], e["_standing"], e["waits"], e["recorded"],
                e["derived"], e["_contradicted"],
                [of(c) if c in known else None for kind, c in e["relations"]
                 if kind == "requires"])
        return word[oid]

    for e in out:
        e["semantic"] = of(e["objective_id"])
    for e in out:
        del e["_standing"], e["_contradicted"]
    return sorted(out, key=lambda e: (e["created_utc"], e["objective_id"]))


def audit(scan):
    facts, verdicts = load(scan)
    snap = V.Snapshot(
        facts["scan.json"]["sources"]["intelligence.db"]["path"])
    try:
        rows = entries(facts, verdicts, snap)
    finally:
        snap.conn.close()
    return {"audit": AUDIT_ID,
            "scan": os.path.basename(os.path.normpath(scan)),
            "generation": facts["objectives.json"].get("generation"),
            "objectives": rows,
            "semantic": {w: sum(1 for r in rows if r["semantic"] == w)
                         for w in sorted({r["semantic"] for r in rows})},
            "words": SEMANTIC}


def _cell(text):
    return str(text if text not in (None, "") else "-").replace("|", "/")


def markdown(doc):
    """The audit as a table, one row per objective."""
    lines = ["# Semantic fulfillment audit", "",
             "Scan `%s`, generation `%s`. Lifecycle and semantic are kept"
             " apart: a COMPLETE objective is not a fulfilled one by that"
             " alone." % (doc["scan"], doc["generation"]), "",
             "| Objective | Realization | Planned by | Units (sequence"
             " states) | Reviews | Published | Lifecycle | Recorded |"
             " Semantic | Relations |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for e in doc["objectives"]:
        recorded = e["recorded"] or ("none (derived %s; newest review %s)" % (
            e["derived"], " ".join(e["newest_review"] or ["none"]))
            if e["derived"] else "-")
        if e["record_verdict"] == "FAIL" and e["recorded"]:
            recorded += " (derived %s)" % e["derived"]
        if e["reviews_give"] and e["reviews_give"] != e["recorded"]:
            recorded += " (its reviews give %s)" % e["reviews_give"]
        lines.append("| %s |" % " | ".join(_cell(c) for c in (
            "`%s`" % e["objective_id"],
            e["declared"] or ("undeclared; routed %s" % e["routed"][-1][0]
                              if e["routed"] else "-"),
            e["planned_by"],
            "; ".join("%s: %s" % (k, ", ".join(str(s) for s in v))
                      for k, v in e["units"].items()),
            "; ".join("%s %s" % (n, j) for n, j in e["reviews"]),
            "; ".join("%s %s %s" % (n, s, (v or "")[:8])
                      for n, s, v, _t in e["published"]),
            e["lifecycle"], recorded, e["semantic"],
            "; ".join("%s %s" % (k, c) for k, c in e["relations"]))))
    lines += ["", "What each semantic word means, with how many objectives"
              " it is said of:", ""]
    lines += ["- %s (%d): %s" % (w, n, SEMANTIC.get(w, w))
              for w, n in sorted(doc["semantic"].items())]
    return "\n".join(lines) + "\n"


# ------------------------------------------- the requirements (section 25)

RECONCILIATION_ID = "requirement-reconciliation/v1"

# What a requirement comes to in this generation.
CURRENT = {
    "PASS": "its mechanism, its fix and its proof read PASS",
    "PASS_FOR_NEW_WORK": "its mechanism and proof read PASS, and so does"
                         " every check over the objectives begun after its"
                         " era; what fails after the era belongs to"
                         " objectives begun before it, whose older work came"
                         " across",
    "OPEN": "nothing after its era to read; its tests stand for it",
    "FAIL": "a check fails over work begun after its era, or its mechanism"
            " or proof does not hold",
}


def current_of(row):
    """One requirement row's current verdict (CURRENT)."""
    if row.get("missing") or row.get("mechanism") != "PASS" or \
            row.get("independent_proof") != "PASS":
        return "FAIL"
    if row.get("fix_shown") == "PASS":
        return "PASS"
    for e in row.get("production_evidence") or []:
        after = e.get("after") or e.get("era_consistent")
        if after == "FAIL" and e.get("after_fresh") != "PASS":
            return "FAIL"
    return "OPEN" if row.get("fix_shown") == "OPEN" else "PASS_FOR_NEW_WORK"


def requirement_rows(reconciliation, requirements, reasons=None):
    """One entry per requirement row, by its number. ``requirements`` are
    the row files as the scan read them (verify.read_requirements);
    ``reasons`` names why each row that is not PASS is not."""
    out, unexplained = [], []
    for r in sorted(reconciliation["rows"], key=lambda r: int(
            r["requirement"].rsplit("-", 1)[1])):
        rid, doc = r["requirement"], requirements.get(r["requirement"]) or {}
        checks = []
        for p, e in zip(doc.get("production") or [],
                        r.get("production_evidence") or []):
            apart = e.get("after_carried")
            failing = e.get("failing_after_fresh") if apart else e.get(
                "failing_after", e.get("inconsistent"))
            checks.append({
                "check": e["check"], "scope": p.get("applies_to", "any"),
                "before": e.get("before"),
                "after": e.get("after") or e.get("era_consistent"),
                "after_for_new_work": e.get("after_fresh"),
                "items_before": e.get("items_before"),
                "items_after": e.get("items_after", e.get("items")),
                "not_applicable": (e.get("not_applicable_before") or 0) +
                (e.get("not_applicable_after") or 0),
                "carried_objectives": (apart or {}).get("objectives") or [],
                "failing_now": [f[0] if isinstance(f, list) else f
                                for f in failing or []]})
        current = current_of(r)
        reason = (reasons or {}).get(rid)
        if reasons is not None and current != "PASS" and not reason:
            unexplained.append(rid)
        out.append({
            "requirement": rid, "asks": doc.get("requirement"),
            "commit": r.get("commit"),
            "era_start_utc": (r.get("era") or {}).get("start_utc"),
            "era_basis": (r.get("era") or {}).get("basis"),
            "mechanism": r.get("mechanism"), "fix": r.get("fix_shown"),
            "proof": r.get("independent_proof"), "checks": checks,
            "current": current,
            "reason": reason if current != "PASS" else None})
    if unexplained:
        raise SystemExit("refused: no reason stated for %s"
                         % ", ".join(unexplained))
    return out


def reconcile(scan, reasons=None):
    facts, _verdicts = load(scan)
    # The files lie under the root the generation names: the checkout of the
    # tools that made the scan, whose line endings may be its own.
    read = facts["generation.json"].get("requirements") or {}
    requirements = V.read_requirements(
        read.get("root") or os.path.dirname(os.path.dirname(HERE)),
        facts["scan.json"])
    held = dict((name, sha) for name, sha in read.get("files") or [])
    for rid, doc in sorted(requirements.items()):
        want = held.get(os.path.basename(doc.get("_file") or doc["file"]))
        if want is not None and doc.get("_sha256") != want:
            raise SystemExit("refused: %s is not the file the scan read"
                             % (doc.get("_file") or doc["file"]))
    rows = requirement_rows(V.read_json(os.path.join(
        scan, "verdicts", "reconciliation.json")), requirements, reasons)
    return {"reconciliation": RECONCILIATION_ID,
            "scan": os.path.basename(os.path.normpath(scan)),
            "generation": facts["objectives.json"].get("generation"),
            "requirements": rows,
            "current": {w: sum(1 for r in rows if r["current"] == w)
                        for w in sorted({r["current"] for r in rows})},
            "words": CURRENT}


def reconciliation_markdown(doc):
    """The reconciliation as a table, one row per requirement."""
    lines = ["# Requirement reconciliation", "",
             "Scan `%s`, generation `%s`. Before and after are each check's"
             " readings before and after the row's era, with how many records"
             " it read." % (doc["scan"], doc["generation"]), "",
             "| Requirement | Commit | Era from | Scope | Mechanism | Fix |"
             " Proof | Before and after, by check | Current | Reason |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for r in doc["requirements"]:
        said = []
        for c in r["checks"]:
            text = "%s: %s" % (c["check"], c["after"] if c["before"] is None
                               else "%s (%s) then %s (%s)" % (
                                   c["before"], c["items_before"],
                                   c["after"], c["items_after"]))
            if c["after_for_new_work"]:
                text += "; new work %s" % c["after_for_new_work"]
            if c["not_applicable"]:
                text += "; not applicable to %d" % c["not_applicable"]
            said.append(text)
        lines.append("| %s |" % " | ".join(_cell(v) for v in (
            r["requirement"], "`%s`" % (r["commit"] or "")[:7],
            r["era_start_utc"], ", ".join(sorted(set(
                c["scope"] for c in r["checks"]))),
            r["mechanism"], r["fix"], r["proof"], "; ".join(said),
            r["current"], r["reason"])))
    lines += ["", "What each current verdict means, with how many rows have"
              " it:", ""]
    lines += ["- %s (%d): %s" % (w, n, CURRENT.get(w, w))
              for w, n in sorted(doc["current"].items())]
    return "\n".join(lines) + "\n"


def _write(folder, name, doc, text):
    for suffix, body in ((".json", json.dumps(
            doc, indent=1, sort_keys=True, ensure_ascii=False) + "\n"),
            (".md", text)):
        with open(os.path.join(folder, name + suffix), "w",
                  encoding="utf-8", newline="\n") as fh:
            fh.write(body)


def main(argv=None):
    p = argparse.ArgumentParser(description="the semantic fulfillment audit"
                                            " and the requirement"
                                            " reconciliation of one scan")
    p.add_argument("--scan", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--reasons", help="a JSON object: why each requirement"
                                     " that is not PASS is not")
    args = p.parse_args(argv)
    doc = audit(args.scan)
    rows = reconcile(args.scan, V.read_json(args.reasons)
                     if args.reasons else None)
    os.makedirs(args.out, exist_ok=True)
    _write(args.out, "fulfillment_audit", doc, markdown(doc))
    _write(args.out, "requirement_reconciliation", rows,
           reconciliation_markdown(rows))
    print(json.dumps(doc["semantic"], sort_keys=True))
    print(json.dumps(rows["current"], sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
