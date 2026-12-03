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

    python audit.py --scan SCAN --out FOLDER

It reads the scan's facts, verdicts and copy of the plan store, derives each
completed run's fulfillment with the verifier's rules (verify.py), and writes
FOLDER/fulfillment_audit.json and FOLDER/fulfillment_audit.md. It reads no
live database and writes nothing else.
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


def main(argv=None):
    p = argparse.ArgumentParser(description="the semantic fulfillment audit"
                                            " of one scan")
    p.add_argument("--scan", required=True)
    p.add_argument("--out", required=True)
    args = p.parse_args(argv)
    doc = audit(args.scan)
    os.makedirs(args.out, exist_ok=True)
    for name, text in (
            ("fulfillment_audit.json", json.dumps(
                doc, indent=1, sort_keys=True, ensure_ascii=False) + "\n"),
            ("fulfillment_audit.md", markdown(doc))):
        with open(os.path.join(args.out, name), "w", encoding="utf-8",
                  newline="\n") as fh:
            fh.write(text)
    print(json.dumps(doc["semantic"], sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
