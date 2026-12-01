"""Measure an objective's sessions on one route from a scan (work order
2026-12-01, the second, phases 13 and 14).

It reads a scan's facts and verdicts and the content store, nothing else,
and changes nothing: stdlib only. For each session of the objective whose
route is ``--route``:
- the route text's identities: CONFIGURED (the newest launch identity
  recorded at or before the session), ASSIGNED (the text staged for it),
  DELIVERED (the developer messages its transcript holds) and the scan's
  own ROUTE_IDENTITY verdict, which compares the three;
- its governed commands in order, each with the gate's decision and the
  time its transcript line carries;
- the first governed command and the first one admitted, and the minutes
  from the session's creation to each;
- the refusals before the first admitted command, and in all;
- the minutes in refused cycles: from each refused command to the next
  governed command (the session's way back to the gate);
- its terminal (lent, calls to it, terminals it made, the claim's result);
- its duration: from its creation to its transcript's last timed line;
- its time split (``SPLIT``), parts that add up to its duration:
  provider_runtime (creation to the first governed command: the provider
  starting and the model's turns before any command), gate_learning (the
  first governed command to the first admitted one), refusal (after that,
  each refused command to the next decision), terminal_replacement (after
  that, each gap between two decisions in which the session made a
  terminal of its own) and useful_execution (the rest, the tail after the
  last decision included).
For each unit (sequence), every session of it on any route: its span, and
the time around its sessions: staffing_wait (from the unit being ready,
its contract frozen and every unit it takes a result from accepted, to its
first session), between_sessions (from one session's end to the next
one's creation: a retry's wait) and verification_collection (from its last
session's end to its acceptance). For the objective, planning (from its
creation to the first unit ready) and its whole span.

    python verification/scan/measure.py --scan <scan> --objective <id>
        [--route luna-6-max] [--out <file.json>]
"""

import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone


def read_json(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))


def stamp(text):
    """An ISO instant, with or without a fraction of up to seven digits."""
    if not isinstance(text, str) or not text:
        return None
    t = text.strip().replace("Z", "+00:00")
    head, sep, tail = t.partition(".")
    if sep:
        n = 0
        while n < len(tail) and tail[n].isdigit():
            n += 1
        t = head + "." + (tail[:n] + "000000")[:6] + tail[n:]
    try:
        value = datetime.fromisoformat(t)
    except ValueError:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def minutes(start, end):
    if start is None or end is None:
        return None
    return round((end - start).total_seconds() / 60.0, 2)


def store_bytes(root, address):
    if not address:
        return None
    hexpart = str(address).split(":", 1)[-1]
    path = os.path.join(root, "objects", hexpart[:2], hexpart)
    if not os.path.isfile(path):
        return None
    with open(path, "rb") as fh:
        return fh.read()


def line_times(data):
    """{line number: instant} of a JSON-lines transcript (1-based, as the
    scan numbers lines); a compressed or unreadable one gives none."""
    out = {}
    if not data or data[:4] == b"\x28\xb5\x2f\xfd":
        return out
    for number, raw in enumerate(data.split(b"\n"), 1):
        if not raw.strip():
            continue
        try:
            item = json.loads(raw.decode("utf-8"))
        except ValueError:
            continue
        if isinstance(item, dict):
            when = stamp(item.get("timestamp"))
            if when is not None:
                out[number] = when
    return out


def gate_decisions(gate_root, session_id, as_of=None):
    """[(instant, verdict, tool use id)] of the decisions the gate wrote for
    a session, in time order; a decision stamped after the scan's instant
    belongs to a later scan. None when the gate holds no folder for it."""
    if not gate_root or not session_id:
        return None
    folder = os.path.join(gate_root, "evidence", "integrity", "sessions",
                          session_id, "commands")
    if not os.path.isdir(folder):
        return None
    limit = stamp(as_of)
    out = []
    for name in sorted(os.listdir(folder)):
        if not name.endswith(".decision.json"):
            continue
        with open(os.path.join(folder, name), "rb") as fh:
            try:
                d = json.loads(fh.read().decode("utf-8-sig", "replace"))
            except ValueError:
                continue
        when = stamp(d.get("timestamp_utc"))
        if when is None or (limit is not None and when > limit):
            continue
        out.append((when, d.get("verdict"), d.get("tool_use_id")))
    out.sort(key=lambda x: (x[0], x[2] or ""))
    return out


SPLIT = ("provider_runtime", "gate_learning", "refusal",
         "terminal_replacement", "useful_execution")


def _span(start, end):
    return (end - start).total_seconds() / 60.0


def time_split(created, decisions, last, made_at=()):
    """A session's minutes from its creation to its last instant, in the
    parts of ``SPLIT``; they add up to the whole. ``decisions`` are the
    gate's (instant, verdict, id) in time order; ``made_at`` the instants
    of the lines where the session made a terminal of its own. None when
    the session has no creation or no last instant."""
    if created is None or last is None:
        return None
    out = dict.fromkeys(SPLIT, 0.0)
    if not decisions:
        out["provider_runtime"] = _span(created, last)
    else:
        out["provider_runtime"] = _span(created, decisions[0][0])
        k = next((i for i, d in enumerate(decisions) if d[1] == "ALLOW"),
                 None)
        if k is None:
            out["gate_learning"] = _span(decisions[0][0], last)
        else:
            out["gate_learning"] = _span(decisions[0][0], decisions[k][0])
            for i in range(k, len(decisions)):
                start = decisions[i][0]
                end = decisions[i + 1][0] if i + 1 < len(decisions) \
                    else last
                if decisions[i][1] != "ALLOW" and i + 1 < len(decisions):
                    key = "refusal"
                elif any(t is not None and start <= t < end
                         for t in made_at):
                    key = "terminal_replacement"
                else:
                    key = "useful_execution"
                out[key] += _span(start, end)
    return {key: round(value, 2) for key, value in out.items()}


def ready_utc(seq, by_record):
    """When a unit could start: its contract frozen and every unit it
    takes a result from accepted (a record's predecessors are those units'
    record hashes). None while one of them is not accepted."""
    rec = seq.get("record") or {}
    times = [stamp(rec.get("frozen_utc"))]
    for digest in rec.get("predecessors") or []:
        acceptance = (by_record.get(digest) or {}).get("acceptance")
        times.append(stamp(acceptance[3]) if isinstance(
            acceptance, list) and len(acceptance) > 3 else None)
    if any(t is None for t in times):
        return None
    return max(times)


def unit_split(seq, by_record, measured):
    """The time around a unit's sessions (``measured``: their rows)."""
    ready = ready_utc(seq, by_record)
    runs = sorted((stamp(m["created_utc"]), stamp(m["created_utc"])
                   + timedelta(minutes=m["duration_minutes"]))
                  for m in measured if m["created_utc"]
                  and m["duration_minutes"] is not None)
    acceptance = seq.get("acceptance")
    accepted = stamp(acceptance[3]) if isinstance(acceptance, list) \
        and len(acceptance) > 3 else None
    between = sum(max(0.0, _span(runs[i][1], runs[i + 1][0]))
                  for i in range(len(runs) - 1))
    sessions = {key: round(sum((m.get("split") or {}).get(key) or 0
                               for m in measured), 2) for key in SPLIT}
    end = max((r[1] for r in runs), default=None)
    return {
        "ready_utc": ready.isoformat() if ready else None,
        "accepted_utc": acceptance[3] if accepted else None,
        "staffing_wait": minutes(ready, runs[0][0]) if ready and runs
        else None,
        "between_sessions": round(between, 2),
        "session_split": sessions,
        "verification_collection": minutes(end, accepted)
        if accepted and end else None}


def configured_text(launches, created, route):
    covering = [l for l in launches
                if (l.get("started_utc") or "") <= (created or "")]
    if not covering:
        return None
    newest = max(covering, key=lambda l: (l["started_utc"], l["launch_id"]))
    return ((newest.get("configuration") or {}).get("routes") or {}).get(
        route)


def measure_session(s, launches, verdict, store_root, route, gate_root=None,
                    as_of=None):
    """One session's figures. The gate's own decision files give every
    command's verdict and instant, refusals included (a refused command
    never runs, so the transcript holds no call for it); the transcript
    gives the session's last instant."""
    created = stamp(s.get("created_utc"))
    times = line_times(store_bytes(store_root, (s.get("witnesses") or {})
                                   .get("obj-13")))
    decisions = gate_decisions(gate_root, (s.get("call") or {}).get(
        "native_session_id"), as_of)
    if decisions is None:
        # No folder: the transcript's governed calls and the admitted list.
        admitted = {d[0]: d[1] for d in (s.get("gate") or {}).get(
            "admitted") or []}
        decisions = sorted(
            ((times.get(line), admitted.get(call_id) or "NONE", call_id)
             for line, _sha, call_id, _kind in (s.get("transcript") or {})
             .get("governed_calls") or [] if times.get(line) is not None),
            key=lambda x: (x[0], x[2] or ""))
        source = "transcript"
    else:
        source = "gate folder"
    first = decisions[0] if decisions else None
    first_ok = next((d for d in decisions if d[1] == "ALLOW"), None)
    refused = [d for d in decisions if d[1] != "ALLOW"]
    before = [d for d in decisions if d[1] != "ALLOW" and (
        first_ok is None or d[0] < first_ok[0])]
    cycle = 0.0
    for i, d in enumerate(decisions):
        if d[1] != "ALLOW" and i + 1 < len(decisions):
            cycle += (decisions[i + 1][0] - d[0]).total_seconds() / 60.0
    last = max(times.values()) if times else None
    if decisions and (last is None or decisions[-1][0] > last):
        last = decisions[-1][0]
    ri = s.get("route_instructions") or {}
    terminal = s.get("terminal") or {}
    made_at = [times.get(c[1]) for c in terminal.get("created") or []
               if isinstance(c, (list, tuple)) and len(c) > 1]
    return {
        "split": time_split(created, decisions, last, made_at),
        "attempt_id": s["attempt_id"], "sequence_id": s["sequence_id"],
        "state": s.get("state"), "created_utc": s.get("created_utc"),
        "route": ri.get("route"),
        "route_text": {
            "configured": configured_text(launches, s.get("created_utc"),
                                          route),
            "assigned": ri.get("staged"),
            "delivered": ri.get("delivered"),
            "result": ri.get("result"),
            "route_identity": verdict.get("ROUTE_IDENTITY"),
            "route_instructions": verdict.get("ROUTE_INSTRUCTIONS")},
        "decisions_from": source,
        "governed_commands": len(decisions),
        "admitted": sum(1 for d in decisions if d[1] == "ALLOW"),
        "refusals_in_all": len(refused),
        "refusals_before_first_admitted": len(before),
        "first_governed_minutes": minutes(created, first[0]) if first
        else None,
        "first_admitted_minutes": minutes(created, first_ok[0])
        if first_ok else None,
        "refused_cycle_minutes": round(cycle, 2),
        "duration_minutes": minutes(created, last),
        "terminal": {"lent": bool(terminal.get("lent")),
                     "lent_calls": terminal.get("lent_calls"),
                     "made": len(terminal.get("created") or []),
                     "claim": terminal.get("result")}}


def measure(scan, objective_id, route, provider="codex"):
    facts = os.path.join(scan, "facts")
    sdoc = read_json(os.path.join(facts, "scan.json"))
    objectives = read_json(os.path.join(facts, "objectives.json"))
    target = next((o for o in objectives["objectives"]
                   if o["objective_id"] == objective_id), None)
    if target is None:
        raise SystemExit("no objective %s in %s" % (objective_id, scan))
    sequences = {entry[0] for entry in target.get("sequences") or []}
    sessions = read_json(os.path.join(facts, "sessions.json"))["sessions"]
    launches_path = os.path.join(facts, "launches.json")
    launches = read_json(launches_path).get("launches") or [] \
        if os.path.isfile(launches_path) else []
    verdicts = {}
    vpath = os.path.join(scan, "verdicts", "sessions.json")
    if os.path.isfile(vpath):
        verdicts = {c["attempt_id"]: c.get("checks") or {}
                    for c in read_json(vpath).get("sessions") or []}
    def on_route(s):
        # A scan from before D-TF-77 states no route: its sessions on the
        # route are those of the route's provider.
        ri = s.get("route_instructions")
        if ri is not None:
            return ri.get("route") == route
        return provider is not None and (s.get("call") or {}).get(
            "provider") == provider

    gate_root = sdoc.get("gate_root")
    as_of = sdoc.get("file_sources_as_of")
    rows = [measure_session(s, launches, verdicts.get(s["attempt_id"], {}),
                            sdoc.get("store_root"), route, gate_root, as_of)
            for s in sessions if s.get("sequence_id") in sequences
            and on_route(s)]
    rows.sort(key=lambda r: (r["created_utc"] or "", r["attempt_id"]))
    seq_rows = read_json(os.path.join(facts, "sequences.json"))["sequences"]
    by_id = {q["sequence_id"]: q for q in seq_rows}
    by_record = {q.get("record_hash"): q for q in seq_rows
                 if q.get("record_hash")}
    units = {}
    for s in sessions:
        if s.get("sequence_id") in sequences:
            units.setdefault(s["sequence_id"], []).append(s)
    for sid in sequences:
        units.setdefault(sid, [])
    spans = []
    for sid, ss in sorted(units.items()):
        measured = [measure_session(x, launches, {}, sdoc.get("store_root"),
                                    route, gate_root, as_of) for x in ss]
        starts = [stamp(m["created_utc"]) for m in measured
                  if m["created_utc"]]
        ends = [stamp(m["created_utc"]) + timedelta(
            minutes=m["duration_minutes"]) for m in measured
            if m["created_utc"] and m["duration_minutes"] is not None]
        span = {"sequence_id": sid, "sessions": len(ss),
                "unit": (by_id.get(sid) or {}).get("unit"),
                "routes": sorted({(x.get("route_instructions") or {})
                                  .get("route") or "?" for x in ss}),
                "duration_minutes": minutes(min(starts), max(ends))
                if starts and ends else None}
        if sid in by_id:
            span.update(unit_split(by_id[sid], by_record, measured))
        spans.append(span)
    totals = {k: round(sum(r[k] or 0 for r in rows), 2) for k in (
        "governed_commands", "admitted", "refusals_in_all",
        "refusals_before_first_admitted", "refused_cycle_minutes",
        "duration_minutes")}
    totals["split"] = {k: round(sum((r.get("split") or {}).get(k) or 0
                                    for r in rows), 2) for k in SPLIT}
    readies = [stamp(u["ready_utc"]) for u in spans if u.get("ready_utc")]
    began = stamp(target.get("created_utc"))
    ended = stamp(target.get("completed_utc"))
    objective = {"created_utc": target.get("created_utc"),
                 "completed_utc": target.get("completed_utc"),
                 "planning": minutes(began, min(readies)) if readies
                 else None,
                 "span": minutes(began, ended)}
    return {"scan": os.path.basename(scan), "objective_id": objective_id,
            "route": route, "sessions": rows, "units": spans,
            "objective": objective, "totals": totals,
            "route_identity_all_pass": bool(rows) and all(
                r["route_text"]["route_identity"] == "PASS" for r in rows)}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--scan", required=True)
    p.add_argument("--objective", required=True)
    p.add_argument("--route", default="luna-6-max")
    p.add_argument("--provider", default="codex",
                   help="the route's provider, for a scan that states no"
                        " route (before D-TF-77)")
    p.add_argument("--out", default=None)
    args = p.parse_args(argv)
    out = measure(os.path.abspath(args.scan), args.objective, args.route,
                  args.provider)
    text = json.dumps(out, indent=1, sort_keys=True)
    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text + "\n")
    for r in out["sessions"]:
        print("%s %s: %d commands, %d refused (%d before the first"
              " admitted at %s min), %s min in refused cycles, %s min in"
              " all; route identity %s" % (
                  r["attempt_id"][:16], r["sequence_id"][:16],
                  r["governed_commands"], r["refusals_in_all"],
                  r["refusals_before_first_admitted"],
                  r["first_admitted_minutes"], r["refused_cycle_minutes"],
                  r["duration_minutes"], r["route_text"]["route_identity"]))
        print("  split: %s" % json.dumps(r["split"], sort_keys=True))
    for u in out["units"]:
        print("unit %s %s (%s): %d session(s), ready %s, staffing wait %s"
              " min, between sessions %s min, verification/collection %s"
              " min, accepted %s" % (
                  u["sequence_id"][:16], (u.get("unit") or ["", "?"])[-1],
                  ",".join(u["routes"]), u["sessions"], u.get("ready_utc"),
                  u.get("staffing_wait"), u.get("between_sessions"),
                  u.get("verification_collection"), u.get("accepted_utc")))
    print("objective: %s" % json.dumps(out["objective"], sort_keys=True))
    print("totals: %s" % json.dumps(out["totals"], sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
