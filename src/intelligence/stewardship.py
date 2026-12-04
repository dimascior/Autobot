"""The Engineer's stewardship of the Taskforce for orchestrated work.

Design addendum ``autobot-stuck-units-and-retention-design-20261127.md``
§11: PROP-19, approved as DEC-22 (B15), built at your word (B20, 2026-11-28:
"the last toml task finished but we still dont have engineering add
taskforce seats").

**Why it is its own seam.** Retention (RETAIN_SPECIALIST, RELEASE_SPECIALIST)
is an Engineer decision charged to an objective's retention budget. On the
Orchestrator path the Engineer plans no objective (DEC-4, I-1), so its
planning cycle has none to charge: pilot 1's cycle 26 and pilot 3's cycle 28
both decided to retain proven specialists, and every decision was refused,
"objective_id None is not an active objective []".

**The seam (DEC-22).** Beside ``assess`` and ``diagnose``:
``steward(view) -> [RETAIN_SPECIALIST | RELEASE_SPECIALIST]``, on the planner
model under a stewardship system prompt and the Engineer prompt's retention
rules, with no planning instructions.

**The view.** The retention candidates whose qualifying demonstrations came
from orchestrated assignments; for each demonstration its unit, run,
objective, outcome, whether its sequence was accepted, and what its review
said; the capability:role pairs orchestrated units asked for that no
retained seat holds; the retention budget per objective. No handle,
provider or route.

**When.** Once, when the driver reaches its end state (stable, or timed
out), with undecided candidates from orchestrated work. The answer is
recorded before use, by input digest, so an unchanged candidate set is
never asked again (I-9). Never per demonstration event.

**What counts (B21).** Each demonstration carries the judgment the review
of exactly that result stated, and whether it counts toward a seat: one
its review rejected, or whose session had every command refused at the
gate, is shown with its reason and cannot be bound (``facts``).

**Budget.** Each decision is charged to the objective of the candidate's
newest demonstration's assignment. **Applied** by the Engineer service's
existing ``_dispose_workforce``, with the roster's own checks: retention
binds QUALIFYING demonstrations of exactly that specialist, capability and
role. Retention on the engineering path is unchanged.

**The frozen trigger (B22, 2026-11-28, at your word).** Stewardship is
driven by a first-class ``StewardshipTrigger``, minted in the transaction
that records the demonstration it names (``observe_demonstration``), so a
committed demonstration always leaves the fact that stewardship must look
again. The trigger freezes the decision-relevant closure of its
specialist, capability and role (``pair_closure``). ``StewardshipService``
evaluates one trigger exactly once: the planner is given the frozen input
(``planner_input``), its answer is recorded with that exact input before
anything applies it, and the decisions go through the roster, which alone
mutates the Taskforce and alone establishes a seat. The proof exporter
(``intelligence.proof``) reads these records back; nothing here reads it.
"""

import copy
import json

from .proposals_util import canonical_json, canonical_json_digest
from .workforce import (
    MEMBER_STATES,
    OUTSIDE,
    RELEASE_REASONS,
    independence_key,
)

STEWARDSHIP_SHAPE = "taskforce-stewardship/v1"
STANDING_STEWARDSHIP_RULE_ID = "standing-stewardship-rule/v1"
WORKFORCE_DECISIONS = ("RETAIN_SPECIALIST", "RELEASE_SPECIALIST")
_FORBIDDEN_KEYS = ("provider", "model", "route", "handle",
                   "specialist_handle")


def _review_verdicts(plan, node):
    """What the reviews of one unit said: a reviewer unit's own verdict,
    otherwise each review unit's verdict on it."""
    from .query import review_verdict_of_sequence
    is_review = (node.get("organizational_role") or "").lower() == "reviewer"
    if is_review:
        binding = plan.authority_binding_for_node(node["node_id"]) or {}
        verdict = review_verdict_of_sequence(plan, binding.get("sequence_id"))
        return [verdict or "NOT_STATED"]
    out = []
    for edge in plan.edges_for_node(node["node_id"], "outbound"):
        target = plan.orchestration_node(edge["target_node_id"]) or {}
        if (target.get("organizational_role") or "").lower() != "reviewer":
            continue
        binding = plan.authority_binding_for_node(target["node_id"]) or {}
        verdict = review_verdict_of_sequence(plan, binding.get("sequence_id"))
        out.append("%s: %s" % (target.get("node_key"),
                               verdict or "not yet reviewed"))
    return out


def demonstration_context(plan, ro, roster, demonstration_id):
    """One demonstration as the steward sees it, or None when it did not
    come from orchestrated work."""
    demo = roster.demonstration(demonstration_id)
    if demo is None:
        return None
    assignment = roster.assignment(demo["assignment_id"]) or {}
    node_id = assignment.get("orchestration_node_id")
    if not node_id:
        return None
    node = plan.orchestration_node(node_id) or {}
    state = None
    if ro is not None:
        row = ro.execute("SELECT state FROM sequences WHERE sequence_id = ?",
                         (demo["sequence_id"],)).fetchone()
        state = row["state"] if row else None
    out = {"demonstration_id": demonstration_id,
           "unit": node.get("node_key"),
           "unit_title": node.get("title"),
           "run": node.get("orchestration_id"),
           "objective_id": assignment.get("objective_id"),
           "outcome": demo["outcome"],
           "sequence_state": state,
           "reviews": _review_verdicts(plan, node) if node else [],
           "recorded_utc": demo["recorded_utc"]}
    # B21 (DEC-25, DEC-41): the judgment the review of exactly this result
    # stated, and whether the demonstration counts toward a seat.
    from .closure import record_judgment
    binding = plan.authority_binding_for_sequence(demo["sequence_id"]) or {}
    judged = record_judgment(plan, node_id, binding.get("record_hash"))
    out["judgment"] = (judged or {}).get("judgment") or "not stated"
    held = roster.hold(demo)
    out["counts"] = held is None
    if held:
        out["held"] = held
    return out


def candidates(plan, ro, roster):
    """The retention candidates from orchestrated work: each (specialist,
    capability, role) with its undecided qualifying demonstrations from
    orchestrated assignments, oldest first, and the objective its newest
    one is charged to."""
    out = []
    for candidate in roster.retention_candidates():
        demos = [ctx for ctx in (
            demonstration_context(plan, ro, roster, did)
            for did in candidate["qualifying_demonstrations"]) if ctx]
        if not demos:
            continue
        demos.sort(key=lambda d: (d["recorded_utc"] or "",
                                  d["demonstration_id"]))
        experience = roster.experience(candidate["specialist_id"],
                                       candidate["capability"],
                                       candidate["role"])
        counting = [d for d in demos if d.get("counts", True)]
        out.append({"specialist_id": candidate["specialist_id"],
                    "capability": candidate["capability"],
                    "role": candidate["role"],
                    # B21: only demonstrations that count toward a seat.
                    "qualifying": len(counting),
                    "held": len(demos) - len(counting),
                    "not_qualifying": experience["not_qualifying"],
                    "demonstrations": demos,
                    "charged_to": demos[-1]["objective_id"]})
    return out


def asked_pairs(plan, roster):
    """The capability:role pairs orchestrated units asked for that no
    retained seat holds."""
    asked = set()
    for row in plan.conn.execute(
            "SELECT DISTINCT capability, organizational_role FROM"
            " orchestration_nodes WHERE realization_kind = 'TASK_CONTRACT'"
            " AND capability IS NOT NULL").fetchall():
        if row["organizational_role"]:
            asked.add((row["capability"], row["organizational_role"]))
    held = {(s["capability"], s["role"])
            for s in roster.seats(statuses=MEMBER_STATES)}
    return sorted("%s:%s" % pair for pair in asked - held)


def stewardship_view(plan, ro, roster):
    """Everything the steward reasons over (§11): the candidates, the pairs
    units asked for that no retained seat holds, each charged objective's
    retention budget, and the established threshold."""
    found = candidates(plan, ro, roster)
    budgets = {}
    for objective_id in sorted({c["charged_to"] for c in found
                                if c["charged_to"]}):
        budgets[objective_id] = {
            "limit": plan.budget_limits(objective_id)[
                "max_retention_decisions"],
            "used": plan.budget_usage(objective_id)["retention_decisions"]}
    return {"shape": STEWARDSHIP_SHAPE,
            "established_threshold": roster.established_threshold,
            "candidates": found,
            "asked_pairs": asked_pairs(plan, roster),
            "budgets": budgets}


def _candidate(view, raw):
    for candidate in view.get("candidates", []):
        if (candidate["specialist_id"], candidate["capability"],
                candidate["role"]) == (raw.get("specialist_id"),
                                       raw.get("capability"),
                                       raw.get("role")):
            return candidate
    return None


def validate_decision(raw, view):
    """One stewardship decision, normalized: ``(decision, None)``, or
    ``(None, problem)`` saying what makes it unusable."""
    if not isinstance(raw, dict):
        return None, "a decision is not an object"
    cls = raw.get("class")
    if cls not in WORKFORCE_DECISIONS:
        return None, "class must be one of %s" % ", ".join(WORKFORCE_DECISIONS)
    candidate = _candidate(view, raw)
    if candidate is None:
        return None, ("%s names %s %s:%s, which is no candidate"
                      % (cls, raw.get("specialist_id"),
                         raw.get("capability"), raw.get("role")))
    named = [key for key in _FORBIDDEN_KEYS if raw.get(key)]
    if named:
        return None, ("%s names %s: a stewardship decision names no handle,"
                      " provider, model or route" % (cls, ", ".join(named)))
    rationale = raw.get("rationale")
    if not (isinstance(rationale, str) and rationale.strip()):
        return None, "%s says why in rationale" % cls
    out = {"class": cls, "specialist_id": candidate["specialist_id"],
           "capability": candidate["capability"], "role": candidate["role"],
           "rationale": rationale.strip()[:4000]}
    known = [d["demonstration_id"] for d in candidate["demonstrations"]]
    held = {d["demonstration_id"]: d.get("held")
            for d in candidate["demonstrations"]
            if not d.get("counts", True)}
    if cls == "RETAIN_SPECIALIST":
        demos = raw.get("demonstrations")
        if not (isinstance(demos, list) and demos):
            return None, ("RETAIN_SPECIALIST binds the qualifying"
                          " demonstrations that support it")
        stray = [d for d in demos if d not in known]
        if stray:
            return None, ("RETAIN_SPECIALIST binds %s, which are not this"
                          " candidate's qualifying demonstrations" % stray)
        uncounted = [d for d in demos if d in held]
        if uncounted:
            return None, ("RETAIN_SPECIALIST binds %s, which do not count"
                          " toward a seat: %s" % (uncounted, "; ".join(
                              held[d] for d in uncounted)))
        out["demonstrations"] = sorted(set(demos))
    else:
        reason = raw.get("reason")
        if reason not in RELEASE_REASONS:
            return None, ("RELEASE_SPECIALIST reason must be one of %s"
                          % ", ".join(RELEASE_REASONS))
        out["reason"] = reason
        out["demonstrations"] = sorted(known)
    return out, None


def standing_stewardship_rule(view):
    """A policy that does not reason decides nobody's retention: the
    roster takes retention only on an explicit decision (§11)."""
    return []


def proposal_for(decision, candidate, snapshot, digest):
    """The typed proposal one decision is applied as, charged to the
    objective of the candidate's newest demonstration."""
    proposal = {"class": decision["class"],
                "objective_id": candidate["charged_to"],
                "rationale": decision["rationale"],
                "snapshot": snapshot,
                "provenance": {"findings": [], "events": []},
                "specialist_id": decision["specialist_id"],
                "capability": decision["capability"],
                "role": decision["role"],
                "demonstrations": list(decision["demonstrations"]),
                "origin_kind": "STEWARDSHIP",
                "origin_id": digest[:32]}
    if decision["class"] == "RELEASE_SPECIALIST":
        proposal["reason"] = decision["reason"]
        proposal["disposition"] = "RELEASE"
    return proposal


# ============================================== B22: the frozen trigger

DEMONSTRATION_SET_CHANGED = "DEMONSTRATION_SET_CHANGED"
DEMONSTRATION_INVALIDATED = "DEMONSTRATION_INVALIDATED"
TRIGGER_KINDS = (DEMONSTRATION_SET_CHANGED, DEMONSTRATION_INVALIDATED,
                 "ORGANIZATIONAL_DEMAND_CHANGED", "SEAT_STATE_CHANGED")
SNAPSHOT_SHAPE = "stewardship-snapshot/v1"
PLANNER_INPUT_SHAPE = "stewardship-planner-input/v1"
STEWARD_POLICY_ID = "organizational-steward/v1"
INDEPENDENCE_RULE = (
    "independence/v1: distinct demonstration, assignment, attempt and"
    " sequence, on a distinct work unit (its orchestration node, else its"
    " workstream, else its sequence)")
DEC22_BACKFILL = "dec22-backfill"


def standing_item(demonstration):
    """One demonstration as it stands: its id and outcome, whether it counts
    toward a seat, its review judgment and what its reviews said."""
    return [demonstration["demonstration_id"], demonstration["outcome"],
            bool(demonstration.get("counts", True)),
            demonstration.get("judgment") or "",
            sorted(demonstration.get("reviews") or [])]


def demonstration_set_digest(pairs, demonstrations, with_standing=False):
    """The identity of a set of demonstrations of some (specialist,
    capability, role) pairs: each one's id and outcome, and with
    ``with_standing`` how it stands (``standing_item``)."""
    items = sorted(standing_item(d) if with_standing
                   else [d["demonstration_id"], d["outcome"]]
                   for d in demonstrations)
    return canonical_json_digest({"pairs": sorted(list(p) for p in pairs),
                                  "demonstrations": items})


def trigger_identity(kind, before, after, affected):
    """The same organizational change is one trigger, however often it is
    observed (B22)."""
    return "trg:" + canonical_json_digest({
        "kind": kind, "before": before, "after": after,
        "affected": sorted(list(p) for p in affected)})


def reasoning_identity(trigger_id, input_digest, policy_id):
    return "srn:" + canonical_json_digest({
        "trigger": trigger_id, "input": input_digest, "policy": policy_id})


def _pair_demonstrations(plan, pair):
    return [dict(r) for r in plan.conn.execute(
        "SELECT * FROM capability_demonstrations WHERE specialist_id = ?"
        " AND capability = ? AND role = ? ORDER BY demonstration_id",
        tuple(pair)).fetchall()]


def _considered(roster, pair):
    seen = set()
    for decision in roster.decisions(specialist_id=pair[0],
                                     capability=pair[1], role=pair[2]):
        try:
            seen.update(json.loads(decision["demonstration_ids"] or "[]"))
        except ValueError:
            continue
    return seen


def pair_closure(plan, ro, roster, pair):
    """Everything stewardship may decide one (specialist, capability, role)
    on: its standing, membership and seat, each of its demonstrations (with
    the unit, review judgment and hold of an orchestrated one), which are
    qualifying, held, not qualifying or already considered, its latest
    workforce decision, the units that ask for the pair, and the retention
    budget it would be charged to."""
    specialist_id, capability, role = pair
    seat = roster.seat_for(specialist_id, capability, role)
    membership = plan.conn.execute(
        "SELECT membership_id, status FROM taskforce_memberships WHERE"
        " specialist_id = ?", (specialist_id,)).fetchone()
    considered = _considered(roster, pair)
    demos = []
    for row in _pair_demonstrations(plan, pair):
        ctx = demonstration_context(plan, ro, roster, row["demonstration_id"])
        held = roster.hold(row) if row["outcome"] == "QUALIFYING" else None
        entry = {"demonstration_id": row["demonstration_id"],
                 "outcome": row["outcome"],
                 "assignment_id": row["assignment_id"],
                 "attempt_id": row["attempt_id"],
                 "sequence_id": row["sequence_id"],
                 "work_unit": independence_key(plan.conn, row),
                 "orchestrated": ctx is not None,
                 "considered": row["demonstration_id"] in considered,
                 "counts": held is None,
                 "recorded_utc": row["recorded_utc"]}
        if held:
            entry["held"] = held
        if ctx is not None:
            for key in ("unit", "unit_title", "run", "objective_id",
                        "sequence_state", "reviews", "judgment"):
                entry[key] = ctx.get(key)
        demos.append(entry)
    demos.sort(key=lambda d: (d["recorded_utc"] or "", d["demonstration_id"]))
    open_demos = [d for d in demos if d["orchestrated"]
                  and not d["considered"]]
    charged = [d.get("objective_id") for d in demos if d["orchestrated"]]
    charged_to = charged[-1] if charged else None
    budget = None
    if charged_to and plan.objective(charged_to) is not None:
        budget = {"limit": plan.budget_limits(charged_to)[
                      "max_retention_decisions"],
                  "used": plan.budget_usage(charged_to)[
                      "retention_decisions"]}
    latest = (roster.decisions(specialist_id=specialist_id,
                               capability=capability, role=role) or [None])[-1]
    asking = [r[0] for r in plan.conn.execute(
        "SELECT node_key FROM orchestration_nodes WHERE capability = ? AND"
        " organizational_role = ? AND realization_kind = 'TASK_CONTRACT'"
        " ORDER BY node_key LIMIT 20", (capability, role)).fetchall()]
    support = None
    if seat is not None and seat["status"] in MEMBER_STATES:
        # Work order 6 (D-TF-117): what the seat stands on now, read with
        # the reviews of each demonstration's own result.
        from .seat_support import seat_support
        support = seat_support(plan, ro, roster, seat)
    return {
        "specialist_id": specialist_id, "capability": capability,
        "role": role,
        "current_standing": roster.standing(specialist_id, capability, role),
        "current_membership": {"membership_id": membership[0],
                               "status": membership[1]}
        if membership else None,
        "current_seat": {"seat_id": seat["seat_id"], "status": seat["status"]}
        if seat else None,
        "demonstrations": demos,
        "qualifying_demonstrations": [
            d["demonstration_id"] for d in open_demos
            if d["outcome"] == "QUALIFYING" and d["counts"]],
        "held_demonstrations": [
            d["demonstration_id"] for d in open_demos
            if d["outcome"] == "QUALIFYING" and not d["counts"]],
        "not_qualifying_demonstrations": [
            d["demonstration_id"] for d in demos
            if d["outcome"] == "NOT_QUALIFYING"],
        "considered_demonstrations": [
            d["demonstration_id"] for d in demos if d["considered"]],
        "latest_workforce_decision": {
            "decision_id": latest["decision_id"], "kind": latest["kind"],
            "decided_utc": latest["decided_utc"]} if latest else None,
        "organizational_demand": {"asked": bool(asking), "units": asking},
        "charged_to": charged_to,
        "retention_budget": budget,
        "seat_support": support}


def _decision_facts(closure):
    """The part of a closure a decision rests on: standing, seat and each
    demonstration as it stands (``standing_item``: outcome, hold, review
    judgment and verdicts) and whether it was considered. A change here
    makes a frozen snapshot stale (a demonstration is recorded before its
    review finishes); demand and budgets are context."""
    return [{"pair": [c["specialist_id"], c["capability"], c["role"]],
             "standing": c["current_standing"],
             "seat": (c["current_seat"] or {}).get("status"),
             "demonstrations": [standing_item(d) + [d["considered"]]
                                for d in c["demonstrations"]]}
            for c in closure]


def _scope(closure, support=False):
    """Whether stewardship has anything to decide on a closure: an OUTSIDE
    pair with undecided qualifying work from orchestrated units, or (a
    trigger the support reconciliation minted, work order 6) a seat whose
    support lost what it stood on."""
    for c in closure:
        if c["current_standing"] == OUTSIDE and c["qualifying_demonstrations"]:
            return "PENDING", None
        if support and c["current_standing"] in MEMBER_STATES and \
                (c.get("seat_support") or {}).get("lost"):
            return "PENDING", None
    reasons = []
    for c in closure:
        if c["current_standing"] != OUTSIDE:
            reasons.append("%s:%s holds a %s seat: establishing it is the"
                           " roster's own rule" % (c["capability"], c["role"],
                                                   c["current_standing"]))
        else:
            reasons.append("%s:%s has no undecided qualifying work from"
                           " orchestrated units" % (c["capability"],
                                                    c["role"]))
    return "OUT_OF_SCOPE", "; ".join(reasons)


def _trigger_row(row):
    out = dict(row)
    for key in ("delta_json", "snapshot_json", "affected_pairs",
                "source_event_ids"):
        out[key] = json.loads(out[key]) if out.get(key) else None
    out["snapshot"] = out.pop("snapshot_json")
    out["delta"] = out.pop("delta_json")
    return out


class StewardshipTriggerBuilder(object):
    """Mints triggers inside the caller's transaction (B22): the
    demonstration and the fact that stewardship must look again commit
    together, or not at all."""

    def __init__(self, plan, ro, roster):
        self.plan = plan
        self.ro = ro
        self.roster = roster

    def observe_demonstration(self, cur, demonstration_id, event_key, now,
                              origin="demonstration"):
        """The trigger for one newly recorded demonstration: its pair's
        demonstration set before and after it, and the pair's closure."""
        row = cur.execute("SELECT * FROM capability_demonstrations WHERE"
                          " demonstration_id = ?",
                          (demonstration_id,)).fetchone()
        if row is None:
            return None
        pair = (row["specialist_id"], row["capability"], row["role"])
        after = _pair_demonstrations(self.plan, pair)
        before = [d for d in after if d["demonstration_id"] != demonstration_id]
        return self.mint(cur, DEMONSTRATION_SET_CHANGED, [pair], before, after,
                         [demonstration_id], [event_key], now, origin)

    def mint(self, cur, kind, pairs, before, after, delta_ids, sources, now,
             origin, with_standing=False):
        pairs = sorted(tuple(p) for p in pairs)
        before_digest = demonstration_set_digest(pairs, before, with_standing)
        after_digest = demonstration_set_digest(pairs, after, with_standing)
        trigger_id = trigger_identity(kind, before_digest, after_digest, pairs)
        closure = [pair_closure(self.plan, self.ro, self.roster, p)
                   for p in pairs]
        snapshot = {"shape": SNAPSHOT_SHAPE,
                    "established_threshold": self.roster.established_threshold,
                    "independence": INDEPENDENCE_RULE,
                    "affected": closure}
        delta = sorted(delta_ids)
        status, note = _scope(closure,
                              support=origin == "support-reconciliation")
        cur.execute(
            "INSERT OR IGNORE INTO stewardship_triggers (trigger_id,"
            " trigger_kind, before_demonstration_digest,"
            " after_demonstration_digest, delta_digest, delta_json,"
            " snapshot_digest, snapshot_json, affected_pairs,"
            " source_event_ids, status, status_note, origin, created_utc)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (trigger_id, kind, before_digest, after_digest,
             canonical_json_digest(delta), json.dumps(delta),
             canonical_json_digest(snapshot),
             canonical_json(snapshot).decode("utf-8"),
             json.dumps([list(p) for p in pairs]),
             json.dumps(sorted(sources)), status, note, origin, now))
        return trigger_id


def observe_demonstration(plan, ro, roster, cur, demonstration_id, event_key,
                          now):
    """B22's hook in ``DemonstrationRecorder``: inside its transaction."""
    return StewardshipTriggerBuilder(plan, ro, roster).observe_demonstration(
        cur, demonstration_id, event_key, now)


def planner_input(trigger, policy_id):
    """The exact input the planner is given for one trigger: its frozen
    snapshot, verbatim, with what names it."""
    return {"shape": PLANNER_INPUT_SHAPE,
            "trigger_id": trigger["trigger_id"],
            "trigger_kind": trigger["trigger_kind"],
            "policy_id": policy_id,
            "snapshot": trigger["snapshot"]}


def view_of(planner_input_payload):
    """A planner input as the stewardship view the Engineer's stewardship
    prompt reads (DEC-22): one candidate per affected OUTSIDE pair with
    undecided qualifying work, listing that work and what is held."""
    snapshot = planner_input_payload["snapshot"]
    candidates, asked, budgets = [], [], {}
    for c in snapshot.get("affected") or []:
        support = c.get("seat_support") or {}
        if c["current_standing"] in MEMBER_STATES and support.get("lost"):
            # Work order 6 (D-TF-118): a held seat whose support lost what
            # it stood on: keep the specialist (on what counts now) or
            # release.
            demos = [{"demonstration_id": e["demonstration_id"],
                      "support": e["support"], "counts": e["counts"],
                      "review": e.get("review"),
                      "held": None if e["counts"]
                      else e.get("held") or e["support"]}
                     for e in support.get("demonstrations") or []]
            candidates.append({
                "specialist_id": c["specialist_id"],
                "capability": c["capability"], "role": c["role"],
                "seat": {"seat_id": support["seat_id"],
                         "status": c["current_standing"],
                         "established": support.get("established")},
                "support_review": True,
                "acknowledged_support": support["acknowledged"],
                "current_support": support["counted"],
                "lost_support": support["lost"],
                "qualifying": support["count"],
                "held": len([d for d in demos if not d["counts"]]),
                "not_qualifying": len(c["not_qualifying_demonstrations"]),
                "demonstrations": demos,
                "charged_to": c["charged_to"]})
            continue
        if c["current_standing"] != OUTSIDE:
            continue
        listed = set(c["qualifying_demonstrations"]) | set(
            c["held_demonstrations"])
        if not c["qualifying_demonstrations"]:
            continue
        candidates.append({
            "specialist_id": c["specialist_id"],
            "capability": c["capability"], "role": c["role"],
            "qualifying": len(c["qualifying_demonstrations"]),
            "held": len(c["held_demonstrations"]),
            "not_qualifying": len(c["not_qualifying_demonstrations"]),
            "demonstrations": [d for d in c["demonstrations"]
                               if d["demonstration_id"] in listed],
            "charged_to": c["charged_to"]})
        if c["organizational_demand"]["asked"]:
            asked.append("%s:%s" % (c["capability"], c["role"]))
        if c["charged_to"] and c.get("retention_budget"):
            budgets[c["charged_to"]] = c["retention_budget"]
    return {"shape": STEWARDSHIP_SHAPE,
            "established_threshold": snapshot["established_threshold"],
            "candidates": candidates, "asked_pairs": sorted(set(asked)),
            "budgets": budgets}


def validate_planner_decision(raw, planner_input_payload):
    """One planner decision against the frozen input it answered: RETAIN
    binds only that pair's undecided qualifying work that counts; ESTABLISH
    is never the planner's (the roster establishes a seat by its own
    threshold)."""
    if isinstance(raw, dict) and raw.get("class") in ("ESTABLISH",
                                                      "ESTABLISH_SEAT"):
        return None, ("ESTABLISH is never a stewardship decision: the roster"
                      " establishes a retained seat by its own threshold")
    return validate_decision(raw, view_of(planner_input_payload))


class StewardshipPolicy(object):
    """Judgment only (B22): given one frozen planner input, which pairs the
    organization keeps (RETAIN_SPECIALIST) or lets go (RELEASE_SPECIALIST).
    Returns ``(decisions, exchange)``. Retains nobody by default."""

    policy_id = STEWARD_POLICY_ID

    def evaluate(self, planner_input_payload):
        return [], None


class EngineerStewardshipPolicy(StewardshipPolicy):
    """The Engineer's stewardship reasoner (DEC-22) on a frozen planner
    input, shown as the stewardship view its prompt reads."""

    def __init__(self, engineer_policy):
        self.engineer_policy = engineer_policy
        base = getattr(engineer_policy, "policy_id", None) \
            or type(engineer_policy).__name__
        self.policy_id = "%s+%s" % (STEWARD_POLICY_ID, base)

    def evaluate(self, planner_input_payload):
        steward = getattr(self.engineer_policy, "steward", None)
        view = view_of(planner_input_payload)
        if not callable(steward) or not view["candidates"]:
            return standing_stewardship_rule(view), None
        decisions = steward(view)
        exchange = getattr(self.engineer_policy, "last_stewardship_exchange",
                           None)
        return list(decisions or []), exchange


class StewardshipService(object):
    """Stewardship as a service over triggers (B22).

    ``pending`` lists the triggers awaiting a decision; ``evaluate`` freezes
    one trigger's planner input and records the planner's answer before
    anything uses it (exactly once: a trigger with a reasoning returns it);
    ``apply`` applies a recorded reasoning through ``apply_decision`` (the
    Engineer service's ``_dispose_workforce``, so the roster alone mutates
    the Taskforce and establishes seats), once."""

    def __init__(self, plan, ro, roster, policy, apply_decision=None,
                 snapshot=None, tracer=None):
        self.plan = plan
        self.ro = ro
        self.roster = roster
        self.policy = policy or StewardshipPolicy()
        self.apply_decision = apply_decision
        self.snapshot = snapshot or (lambda: {"entries": 0, "head": None})
        self.tracer = tracer
        self.builder = StewardshipTriggerBuilder(plan, ro, roster)

    # ------------------------------------------------------------ reads

    def trigger(self, trigger_id):
        row = self.plan.conn.execute(
            "SELECT * FROM stewardship_triggers WHERE trigger_id = ?",
            (trigger_id,)).fetchone()
        return _trigger_row(row) if row else None

    def triggers(self, status=None):
        sql = "SELECT * FROM stewardship_triggers"
        args = ()
        if status:
            sql += " WHERE status = ?"
            args = (status,)
        return [_trigger_row(r) for r in self.plan.conn.execute(
            sql + " ORDER BY created_utc, rowid", args).fetchall()]

    def pending(self):
        return self.triggers("PENDING")

    def reasoning(self, reasoning_id):
        row = self.plan.conn.execute(
            "SELECT * FROM stewardship_reasoning WHERE reasoning_id = ?",
            (reasoning_id,)).fetchone()
        return _reasoning_row(row) if row else None

    def reasoning_for(self, trigger_id):
        row = self.plan.conn.execute(
            "SELECT * FROM stewardship_reasoning WHERE trigger_id = ?",
            (trigger_id,)).fetchone()
        return _reasoning_row(row) if row else None

    # ---------------------------------------------------------- writes

    def _set_status(self, trigger_id, status, now, **fields):
        sets = ["status = ?"]
        args = [status]
        for key in ("consumed_utc", "reasoning_id", "superseded_by",
                    "status_note"):
            if key in fields:
                sets.append("%s = ?" % key)
                args.append(fields[key])
        with self.plan.transaction() as cur:
            cur.execute("UPDATE stewardship_triggers SET %s WHERE trigger_id"
                        " = ?" % ", ".join(sets), args + [trigger_id])

    def _newer_pending(self, trigger):
        pairs = {tuple(p) for p in trigger["affected_pairs"]}
        later = False
        for other in self.pending():
            if other["trigger_id"] == trigger["trigger_id"]:
                later = True
                continue
            if later and pairs & {tuple(p) for p in other["affected_pairs"]}:
                return other
        return None

    def _refresh(self, trigger, now):
        """When the facts a trigger froze have moved (a review since rejected
        a demonstration, or one was recorded with no trigger), mint the
        trigger of the state as it is now and supersede this one. None
        when the snapshot still holds."""
        pairs = [tuple(p) for p in trigger["affected_pairs"]]
        current = [pair_closure(self.plan, self.ro, self.roster, p)
                   for p in sorted(pairs)]
        frozen = (trigger["snapshot"] or {}).get("affected") or []
        if _decision_facts(current) == _decision_facts(frozen):
            return None
        was = {d["demonstration_id"]: d for c in frozen
               for d in c["demonstrations"]}
        now_demos = [d for c in current for d in c["demonstrations"]]
        invalidated = [d["demonstration_id"] for d in now_demos
                       if d["demonstration_id"] in was and not d["counts"]
                       and was[d["demonstration_id"]].get("counts", True)]
        kind = DEMONSTRATION_INVALIDATED if invalidated \
            else DEMONSTRATION_SET_CHANGED
        before = [d for c in frozen for d in c["demonstrations"]]
        # The delta: every demonstration that is new or stands otherwise.
        delta = sorted(
            d["demonstration_id"] for d in now_demos
            if d["demonstration_id"] not in was
            or standing_item(d) != standing_item(was[d["demonstration_id"]]))
        with self.plan.transaction() as cur:
            fresh = self.builder.mint(
                cur, kind, pairs, before, now_demos, delta,
                [trigger["trigger_id"]], now, "refresh", with_standing=True)
        if fresh == trigger["trigger_id"]:
            return None
        self._set_status(trigger["trigger_id"], "SUPERSEDED", now,
                         superseded_by=fresh)
        return fresh if (self.trigger(fresh) or {}).get("status") \
            == "PENDING" else None

    def observe_untriggered(self, now):
        """Undecided qualifying orchestrated work with no trigger on its
        current state (recorded before triggers existed): its trigger is
        minted now, as observed. Returns the new trigger ids."""
        minted = []
        for candidate in self.roster.retention_candidates():
            pair = (candidate["specialist_id"], candidate["capability"],
                    candidate["role"])
            after = _pair_demonstrations(self.plan, pair)
            digest = demonstration_set_digest([pair], after)
            known = self.plan.conn.execute(
                "SELECT 1 FROM stewardship_triggers WHERE affected_pairs = ?"
                " AND after_demonstration_digest = ? LIMIT 1",
                (json.dumps([list(pair)]), digest)).fetchone()
            if known is not None:
                continue
            ids = set(candidate["qualifying_demonstrations"])
            before = [d for d in after if d["demonstration_id"] not in ids]
            with self.plan.transaction() as cur:
                trigger_id = self.builder.mint(
                    cur, DEMONSTRATION_SET_CHANGED, [pair], before, after,
                    sorted(ids), ["observed:%s:%s:%s" % pair], now,
                    "observed")
            if (self.trigger(trigger_id) or {}).get("status") == "PENDING":
                minted.append(trigger_id)
        return minted

    def evaluate(self, trigger_id, now):
        """The planner's answer to one trigger, recorded with its exact
        input before anything applies it. None when the trigger is not
        pending, or was superseded by a newer one."""
        existing = self.reasoning_for(trigger_id)
        if existing is not None:
            return existing
        trigger = self.trigger(trigger_id)
        if trigger is None or trigger["status"] != "PENDING":
            return None
        newer = self._newer_pending(trigger)
        if newer is not None:
            self._set_status(trigger_id, "SUPERSEDED", now,
                             superseded_by=newer["trigger_id"])
            return None
        fresh = self._refresh(trigger, now)
        if fresh is not None:
            return self.evaluate(fresh, now)
        if self.trigger(trigger_id)["status"] != "PENDING":
            return None
        policy_id = getattr(self.policy, "policy_id", STEWARD_POLICY_ID)
        payload = planner_input(trigger, policy_id)
        input_digest = canonical_json_digest(payload)
        reasoning_id = reasoning_identity(trigger_id, input_digest, policy_id)
        decisions, exchange = self.policy.evaluate(copy.deepcopy(payload))
        with self.plan.transaction() as cur:
            cur.execute(
                "INSERT OR IGNORE INTO stewardship_reasoning (reasoning_id,"
                " trigger_id, input_digest, policy_id, input_payload,"
                " decisions, exchange, recorded_utc) VALUES (?, ?, ?, ?, ?,"
                " ?, ?, ?)",
                (reasoning_id, trigger_id, input_digest, policy_id,
                 canonical_json(payload).decode("utf-8"),
                 canonical_json(list(decisions or [])).decode("utf-8"),
                 json.dumps(exchange, sort_keys=True, default=str)
                 if exchange else None, now))
            cur.execute("UPDATE stewardship_triggers SET reasoning_id = ?"
                        " WHERE trigger_id = ?", (reasoning_id, trigger_id))
        return self.reasoning(reasoning_id)

    def apply(self, reasoning_id, now):
        """Apply one recorded reasoning, once: each decision validated
        against the frozen input it answered, then disposed through the
        roster. The trigger is CONSUMED. Returns one result per decision."""
        reasoning = self.reasoning(reasoning_id)
        if reasoning is None:
            return []
        if reasoning["applied_utc"]:
            return reasoning["application"] or []
        payload = reasoning["input_payload"]
        closures = {(c["specialist_id"], c["capability"], c["role"]): c
                    for c in payload["snapshot"].get("affected") or []}
        results, seen = [], set()
        for raw in reasoning["decisions"] or []:
            item, why = validate_planner_decision(raw, payload)
            if item is None:
                results.append({"status": "REFUSED", "reason": why,
                                "class": (raw or {}).get("class")
                                if isinstance(raw, dict) else None})
                continue
            key = (item["specialist_id"], item["capability"], item["role"])
            if key in seen:
                continue
            seen.add(key)
            charged_to = closures[key]["charged_to"]
            proposal = proposal_for(item, {"charged_to": charged_to},
                                    self.snapshot(),
                                    reasoning_id.split(":", 1)[-1])
            if closures[key]["current_standing"] in MEMBER_STATES:
                # Work order 6 (D-TF-118): a decision on a held seat whose
                # support changed: keeping it is recorded on what supports
                # it now; it is the organization's upkeep, charged to no
                # objective's retention budget.
                proposal["seat_review"] = True
                if item["class"] == "RETAIN_SPECIALIST":
                    proposal["reaffirm"] = True
            result = dict(self.apply_decision(proposal, now)
                          if self.apply_decision else
                          {"status": "REFUSED",
                           "reason": "no workforce path is attached"})
            result.update(charged_to=charged_to, trigger_id=reasoning[
                "trigger_id"], reasoning_id=reasoning_id)
            if result.get("proposal_id"):
                row = self.plan.conn.execute(
                    "SELECT decision_id FROM retention_decisions WHERE"
                    " proposal_id = ? ORDER BY rowid DESC LIMIT 1",
                    (result["proposal_id"],)).fetchone()
                if row is not None:
                    result["decision_id"] = row[0]
            results.append(result)
        with self.plan.transaction() as cur:
            cur.execute("UPDATE stewardship_reasoning SET application = ?,"
                        " applied_utc = ? WHERE reasoning_id = ? AND"
                        " applied_utc IS NULL",
                        (json.dumps(results, sort_keys=True, default=str),
                         now, reasoning_id))
            cur.execute("UPDATE stewardship_triggers SET status = 'CONSUMED',"
                        " consumed_utc = ?, reasoning_id = ? WHERE trigger_id"
                        " = ? AND status = 'PENDING'",
                        (now, reasoning_id, reasoning["trigger_id"]))
        return results

    def run_pending(self, now):
        """Apply what was answered but not applied (a stop between the
        two), observe untriggered work, then answer and apply every pending
        trigger. Returns every decision's result."""
        out = []
        for row in self.plan.conn.execute(
                "SELECT reasoning_id FROM stewardship_reasoning WHERE"
                " applied_utc IS NULL ORDER BY recorded_utc, rowid"
                ).fetchall():
            out.extend(self.apply(row[0], now))
        self.observe_untriggered(now)
        for trigger in self.pending():
            reasoning = self.evaluate(trigger["trigger_id"], now)
            if reasoning is not None:
                out.extend(self.apply(reasoning["reasoning_id"], now))
        return out


def _reasoning_row(row):
    out = dict(row)
    for key in ("input_payload", "decisions", "exchange", "application"):
        out[key] = json.loads(out[key]) if out.get(key) else None
    return out


def backfill_dec22(plan, store, now):
    """B22: the DEC-22 stewardship passes recorded before triggers existed
    (meta ``stewardship:<digest>``), each as one CONSUMED trigger with its
    recorded reasoning, so the proof exporter can reconstruct them. The
    snapshot is the view the planner was shown, verbatim; the input is
    ``{"policy_id", "view"}``, whose digest is the one DEC-22 recorded;
    the application is the retention decisions that pass applied.
    Idempotent. Returns the trigger ids."""
    out = []
    for key, address in plan.conn.execute(
            "SELECT key, value FROM meta WHERE key LIKE 'stewardship:%'"
            " ORDER BY key").fetchall():
        try:
            record = json.loads(store.get(address).decode("utf-8"))
        except Exception:
            continue
        view = record.get("view") or {}
        digest = key.split(":", 1)[1]
        pairs = sorted((c["specialist_id"], c["capability"], c["role"])
                       for c in view.get("candidates") or [])
        after = [d for c in view.get("candidates") or []
                 for d in c.get("demonstrations") or []]
        before_digest = demonstration_set_digest(pairs, [])
        after_digest = demonstration_set_digest(pairs, after)
        trigger_id = trigger_identity(DEMONSTRATION_SET_CHANGED,
                                      before_digest, after_digest, pairs)
        payload = {"policy_id": record.get("policy_id"), "view": view}
        reasoning_id = reasoning_identity(trigger_id, digest,
                                          record.get("policy_id"))
        applied = [dict(r) for r in plan.conn.execute(
            "SELECT r.* FROM retention_decisions r JOIN proposals p ON"
            " p.proposal_id = r.proposal_id WHERE p.origin_kind ="
            " 'STEWARDSHIP' AND p.origin_id = ? ORDER BY r.decided_utc,"
            " r.rowid", (digest[:32],)).fetchall()]
        consumed = applied[0]["decided_utc"] if applied else now
        application = [{"status": "APPLIED", "class": {
            "RETAIN": "RETAIN_SPECIALIST",
            "RELEASE": "RELEASE_SPECIALIST",
            "RELEASE_OUTSIDE": "RELEASE_SPECIALIST"}.get(r["kind"], r["kind"]),
            "decision_id": r["decision_id"],
            "proposal_id": r["proposal_id"],
            "specialist_id": r["specialist_id"],
            "capability": r["capability"], "role": r["role"],
            "charged_to": r["objective_id"]} for r in applied]
        delta = sorted(d["demonstration_id"] for d in after)
        with plan.transaction() as cur:
            cur.execute(
                "INSERT OR IGNORE INTO stewardship_triggers (trigger_id,"
                " trigger_kind, before_demonstration_digest,"
                " after_demonstration_digest, delta_digest, delta_json,"
                " snapshot_digest, snapshot_json, affected_pairs,"
                " source_event_ids, status, status_note, origin,"
                " created_utc, consumed_utc, reasoning_id) VALUES (?, ?, ?,"
                " ?, ?, ?, ?, ?, ?, ?, 'CONSUMED', ?, ?, ?, ?, ?)",
                (trigger_id, DEMONSTRATION_SET_CHANGED, before_digest,
                 after_digest, canonical_json_digest(delta), json.dumps(delta),
                 canonical_json_digest(view),
                 canonical_json(view).decode("utf-8"),
                 json.dumps([list(p) for p in pairs]),
                 json.dumps(["demonstration:" + d for d in delta]),
                 "the DEC-22 pass recorded as %s (content %s)"
                 % (key, address), DEC22_BACKFILL, consumed, consumed,
                 reasoning_id))
            cur.execute(
                "INSERT OR IGNORE INTO stewardship_reasoning (reasoning_id,"
                " trigger_id, input_digest, policy_id, input_payload,"
                " decisions, exchange, recorded_utc, application,"
                " applied_utc) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (reasoning_id, trigger_id, digest, record.get("policy_id"),
                 canonical_json(payload).decode("utf-8"),
                 canonical_json(record.get("decisions") or []).decode(
                     "utf-8"),
                 json.dumps(record.get("exchange"), sort_keys=True,
                            default=str) if record.get("exchange") else None,
                 consumed, json.dumps(application, sort_keys=True), consumed))
        out.append(trigger_id)
    return out
