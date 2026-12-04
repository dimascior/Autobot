"""Current, review-aware support of Taskforce seats (work order 6;
D-TF-117, D-TF-118).

A CapabilityDemonstration records what one specialist verifiably did, at
the time the authority plane accepted it. It is never rewritten. What a
later review decided about that same result changes how much the
demonstration supports a seat *now*:

    SUPPORTED           an examined review of exactly that result accepted it
    REJECTED_BY_REVIEW  an examined review of exactly that result rejected it
    SUPERSEDED          the plan replaced that unit's work without a review
                        rejecting it (it was verified and accepted: it counts)
    UNREVIEWED          no review judged that result (its authority evidence
                        stands: it counts)
    HELD                it counts toward no seat for another recorded reason
                        (DEC-41: every command its session tried was refused)

A seat's current support is the demonstrations that count, one per sequence
and per work unit (independence/v1), the rule that established the seat.
Reconciliation compares it with the support the organization last
acknowledged for the seat (the demonstrations its establishment, or its
latest support review, rested on): a demonstration that counted then and
does not now is support the seat lost. Each such change is recorded once:
the roster's own rule moves an ESTABLISHED seat below the threshold back to
RETAINED, a StewardshipTrigger asks the planner whether to keep or release
the specialist, and the change is acknowledged, all in one transaction.
The same facts always give the same trigger, so a restart or a repeated
reconciliation converges on it.
"""

from .proposals_util import canonical_json_digest
from .workforce import MEMBER_STATES, independence_key

SUPPORTED = "SUPPORTED"
REJECTED_BY_REVIEW = "REJECTED_BY_REVIEW"
SUPERSEDED = "SUPERSEDED"
UNREVIEWED = "UNREVIEWED"
HELD = "HELD"
NOT_QUALIFYING = "NOT_QUALIFYING"
SUPPORT_CLASSES = (SUPPORTED, REJECTED_BY_REVIEW, SUPERSEDED, UNREVIEWED,
                   HELD, NOT_QUALIFYING)
COUNTING = (SUPPORTED, UNREVIEWED, SUPERSEDED)
SUPPORT_RULE = "seat-current-support/v1"
SUPPORT_EVENT = "seat_support_changed"
SUPPORT_ORIGIN = "support-reconciliation"


def demonstration_support(plan, ro, roster, demo):
    """How one demonstration supports a seat now: its class, whether it
    counts, and the review that decided it (if any). The demonstration's
    own record is read, never changed."""
    from .closure import design_judgment, record_judgment
    out = {"demonstration_id": demo["demonstration_id"],
           "outcome": demo["outcome"], "sequence_id": demo["sequence_id"],
           "recorded_utc": demo.get("recorded_utc")}
    if demo["outcome"] != "QUALIFYING":
        return dict(out, support=NOT_QUALIFYING, counts=False)
    row = plan.conn.execute(
        "SELECT orchestration_node_id, sequence_id FROM project_assignments"
        " WHERE assignment_id = ?", (demo.get("assignment_id"),)).fetchone()
    sequence_id = (row[1] if row else None) or demo.get("sequence_id")
    binding = plan.authority_binding_for_sequence(sequence_id) or {} \
        if sequence_id else {}
    judged = None
    if row is not None and row[0] and sequence_id:
        judged = record_judgment(plan, row[0], binding.get("record_hash"))
    elif sequence_id:
        judged = design_judgment(plan, ro, sequence_id)
    if judged:
        out["review"] = {k: judged[k] for k in judged}
    if judged and judged["judgment"] == "REJECT":
        support = REJECTED_BY_REVIEW
    else:
        held = roster.hold(demo)
        if held:
            out["held"] = held
            support = HELD
        elif binding.get("status") == "SUPERSEDED":
            support = SUPERSEDED
        elif judged:
            support = SUPPORTED
        else:
            support = UNREVIEWED
    return dict(out, support=support, counts=support in COUNTING)


def _pair_rows(plan, seat):
    return [dict(r) for r in plan.conn.execute(
        "SELECT * FROM capability_demonstrations WHERE specialist_id = ? AND"
        " capability = ? AND role = ? ORDER BY recorded_utc, rowid",
        (seat["specialist_id"], seat["capability"], seat["role"])).fetchall()]


def _latest_decision(plan, seat, kinds):
    row = plan.conn.execute(
        "SELECT * FROM retention_decisions WHERE specialist_id = ? AND"
        " capability = ? AND role = ? AND kind IN (%s) ORDER BY decided_utc"
        " DESC, rowid DESC LIMIT 1" % ",".join("?" for _ in kinds),
        (seat["specialist_id"], seat["capability"], seat["role"])
        + tuple(kinds)).fetchone()
    return dict(row) if row else None


def _ids(text):
    import json
    try:
        return sorted(json.loads(text or "[]"))
    except ValueError:
        return []


def acknowledged_support(plan, seat):
    """The support the organization last acknowledged for a seat: the
    demonstrations of its latest support review, else those its
    establishment bound, else those its retention bound. ``(ids, basis)``."""
    import json
    event = plan.conn.execute(
        "SELECT facts, recorded_utc FROM workforce_events WHERE event_kind ="
        " ? AND subject_id = ? ORDER BY event_id DESC LIMIT 1",
        (SUPPORT_EVENT, seat["seat_id"])).fetchone()
    if event is not None:
        facts = json.loads(event[0] or "{}")
        return sorted(facts.get("counted") or []), {
            "kind": SUPPORT_EVENT, "recorded_utc": event[1],
            "support_digest": facts.get("support_digest")}
    decision = _latest_decision(plan, seat, ("ESTABLISH",)) or \
        _latest_decision(plan, seat, ("RETAIN",))
    if decision is None:
        return [], None
    return _ids(decision["demonstration_ids"]), {
        "kind": decision["kind"], "decision_id": decision["decision_id"],
        "decided_utc": decision["decided_utc"],
        "decided_by": decision["decided_by"]}


def seat_support(plan, ro, roster, seat):
    """A seat's current support (``seat-current-support/v1``): each of its
    pair's demonstrations as it stands now, the independent ones that
    count, the support last acknowledged, and what was lost since."""
    entries = [demonstration_support(plan, ro, roster, row)
               for row in _pair_rows(plan, seat)]
    by_id = {r["demonstration_id"]: r for r in _pair_rows(plan, seat)}
    counted, units, sequences = [], set(), set()
    for entry in entries:
        if not entry["counts"] or entry["sequence_id"] in sequences:
            continue
        unit = independence_key(plan.conn, by_id[entry["demonstration_id"]])
        if unit in units:
            continue
        units.add(unit)
        sequences.add(entry["sequence_id"])
        counted.append(entry["demonstration_id"])
    counted = sorted(counted)
    acknowledged, basis = acknowledged_support(plan, seat)
    established = _latest_decision(plan, seat, ("ESTABLISH",))
    threshold = roster.established_threshold
    return {"rule": SUPPORT_RULE, "seat_id": seat["seat_id"],
            "specialist_id": seat["specialist_id"],
            "capability": seat["capability"], "role": seat["role"],
            "status": seat["status"], "threshold": threshold,
            "established": {"decision_id": established["decision_id"],
                            "decided_utc": established["decided_utc"],
                            "decided_by": established["decided_by"],
                            "demonstrations": _ids(
                                established["demonstration_ids"])}
            if established else None,
            "demonstrations": entries, "counted": counted,
            "count": len(counted), "acknowledged": acknowledged,
            "acknowledged_basis": basis,
            "lost": sorted(set(acknowledged) - set(counted)),
            "below_threshold": len(counted) < threshold,
            "support_digest": "sha256:" + canonical_json_digest(
                {"seat": seat["seat_id"], "counted": counted})}


def reconcile_seat_support(plan, ro, roster, now):
    """Record every seat's lost support, once per change (D-TF-118). For a
    seat whose counted demonstrations lost one the organization had
    acknowledged: in one transaction, an ESTABLISHED seat below the
    threshold moves back to RETAINED (the roster's own rule,
    ``support_below_threshold``), a StewardshipTrigger
    (DEMONSTRATION_INVALIDATED) freezes the pair as it now stands for the
    planner, and the new support is acknowledged. Returns one entry per
    change recorded."""
    from .stewardship import (DEMONSTRATION_INVALIDATED,
                              StewardshipTriggerBuilder)
    out = []
    for seat in roster.seats(statuses=MEMBER_STATES):
        support = seat_support(plan, ro, roster, seat)
        if not support["lost"]:
            continue
        pair = (seat["specialist_id"], seat["capability"], seat["role"])
        rows = {r["demonstration_id"]: r for r in _pair_rows(plan, seat)}
        before = [dict(rows[i], counts=True)
                  for i in support["acknowledged"] if i in rows]
        after = [dict(rows[e["demonstration_id"]], counts=e["counts"],
                      judgment=(e.get("review") or {}).get("judgment") or "")
                 for e in support["demonstrations"]]
        with plan.transaction() as cur:
            demoted = False
            if seat["status"] == "ESTABLISHED" and support["below_threshold"]:
                roster._transition(cur, seat, "RETAINED", now)
                demoted = True
            trigger_id = StewardshipTriggerBuilder(plan, ro, roster).mint(
                cur, DEMONSTRATION_INVALIDATED, [pair], before, after,
                support["lost"], ["%s:%s:%s" % (SUPPORT_EVENT,
                                                seat["seat_id"],
                                                support["support_digest"])],
                now, SUPPORT_ORIGIN, with_standing=True)
            facts = {"rule": SUPPORT_RULE, "seat_id": seat["seat_id"],
                     "specialist_id": seat["specialist_id"],
                     "capability": seat["capability"], "role": seat["role"],
                     "status_before": seat["status"],
                     "status_after": "RETAINED" if demoted
                     else seat["status"],
                     "threshold": support["threshold"],
                     "acknowledged_before": support["acknowledged"],
                     "acknowledged_basis": support["acknowledged_basis"],
                     "counted": support["counted"], "lost": support["lost"],
                     "count": support["count"], "demoted": demoted,
                     "established": support["established"],
                     "support": [{k: e[k] for k in (
                         "demonstration_id", "support", "counts")}
                         for e in support["demonstrations"]],
                     "support_digest": support["support_digest"],
                     "trigger_id": trigger_id}
            plan.emit_workforce_event(
                cur, "%s:%s:%s" % (SUPPORT_EVENT, seat["seat_id"],
                                   support["support_digest"]),
                SUPPORT_EVENT, seat["seat_id"], facts, now)
        out.append(facts)
    return out
