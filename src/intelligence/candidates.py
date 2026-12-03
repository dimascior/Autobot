"""From a finding to a distinct objective (work order 2026-12-02, phases 10
to 12: OBJECTIVE_CANDIDATE, OBJECTIVE_PROMOTION, OBJECTIVE_DEDUPLICATION,
OBJECTIVE_RELATION).

A finding never becomes work by itself. The planner that owns it
(``ownership.py``) decides what it calls for:
- work inside its own objective, which it proposes as it always has; or
- work outside that objective, which it proposes as an **ObjectiveCandidate**:
  a durable record of the finding(s) and evidence it rests on, the
  objective it proposes (text, declared realization, design constraints),
  the target it is about, why it needs an objective of its own, and how it
  relates to the objective it came from.

Only the Engineer and the Delegator propose candidates; a session
contributes findings and evidence. A candidate becomes an objective only
through ``admit_candidates``, a deterministic admission with no model in
it. It checks the candidate's provenance: its findings exist, the proposer
owns them, and they belong to the parent objective. It then either links
the candidate to an equivalent objective that already exists, or mints a
new one with the declared realization frozen. The Coordinator then routes
that objective like any other, from its declaration.

Relations, bound to fulfillment (``objective_fulfillment``):
- ``DISCOVERED_BY``: the child came from evidence in the parent. The parent
  is fulfilled or not on its own work.
- ``REQUIRED_BY``: the parent's fulfillment depends on the child. The
  parent's completion records the child in its fulfillment basis, and the
  parent is fulfilled only once the child is.

Lifecycle completion (COMPLETE) and semantic fulfillment stay distinct.

Deduplication: a candidate's ``dedup_key`` is the canonical identity of
the problem it names: its target (component and requirements), its
declared realization and its design constraints. It leaves out the
evidence and the wording, so independent findings of one problem converge
on one objective. A candidate whose key an earlier candidate already
promoted is LINKED to that objective, with the match recorded.

Tables (intelligence.db), created on first use: ``objective_candidates``
and ``objective_relations``.
"""

import hashlib
import json
import sqlite3

from . import realization

DISCOVERED_BY = "DISCOVERED_BY"
REQUIRED_BY = "REQUIRED_BY"
RELATIONS = (DISCOVERED_BY, REQUIRED_BY)

PROPOSED, MINTED, LINKED, REFUSED = "PROPOSED", "MINTED", "LINKED", "REFUSED"
PROPOSERS = ("ENGINEER", "ORCHESTRATOR")
# A chain of follow-on objectives longer than this is refused: no
# objective spawns follow-ons without bound.
MAX_DEPTH = 3
# closure.AWAITING_REQUIRED_OBJECTIVES, named here for readers of this
# module.
AWAITING_REQUIRED = "AWAITING_REQUIRED_OBJECTIVES"

DDL = (
    """CREATE TABLE IF NOT EXISTS objective_candidates (
        candidate_id TEXT PRIMARY KEY,
        parent_objective_id TEXT NOT NULL,
        originating_run_id TEXT,
        originating_node_id TEXT,
        originating_sequence_id TEXT,
        originating_attempt_id TEXT,
        finding_ids TEXT NOT NULL,
        evidence_refs TEXT NOT NULL,
        proposed_text TEXT NOT NULL,
        proposed_realization TEXT NOT NULL,
        design_constraints TEXT NOT NULL,
        constraints_sha256 TEXT NOT NULL,
        target TEXT NOT NULL,
        scope_delta TEXT NOT NULL,
        relation TEXT NOT NULL,
        created_by_role TEXT NOT NULL,
        proposer_ref TEXT NOT NULL,
        content_digest TEXT NOT NULL,
        dedup_key TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN
            ('PROPOSED','MINTED','LINKED','REFUSED')),
        objective_id TEXT,
        decision_note TEXT,
        created_utc TEXT NOT NULL,
        decided_utc TEXT)""",
    """CREATE INDEX IF NOT EXISTS idx_candidates_key
        ON objective_candidates(dedup_key, status)""",
    """CREATE TABLE IF NOT EXISTS objective_relations (
        relation_id TEXT PRIMARY KEY,
        parent_objective_id TEXT NOT NULL,
        child_objective_id TEXT NOT NULL,
        kind TEXT NOT NULL CHECK (kind IN ('DISCOVERED_BY','REQUIRED_BY')),
        candidate_id TEXT NOT NULL,
        created_utc TEXT NOT NULL,
        UNIQUE (parent_objective_id, child_objective_id, kind))""",
)


class CandidateError(ValueError):
    """A candidate that is not well formed."""


def ensure(cur):
    for ddl in DDL:
        cur.execute(ddl)


def _rows(plan, sql, args=()):
    try:
        return [dict(r) for r in plan.conn.execute(sql, args).fetchall()]
    except sqlite3.OperationalError:
        return []


def _digest(value):
    return hashlib.sha256(realization.canonical_bytes(value)).hexdigest()


def normalize_target(target):
    """A target as its identity: the component as a lower-case forward-slash
    path, and the requirement ids sorted and unique."""
    target = target or {}
    component = str(target.get("component") or "").strip()
    component = component.replace("\\", "/").lower().strip("/")
    requirements = sorted({str(r).strip() for r in
                           target.get("requirements") or [] if str(r).strip()})
    return {"component": component, "requirements": requirements}


def dedup_key(candidate):
    """The identity of the problem a candidate names (phase 12): its
    target, declared realization and design constraints. Not its wording,
    not its evidence, not who found it."""
    target = normalize_target(candidate.get("target"))
    constraints = list(candidate.get("design_constraints") or [])
    key = {"target": target,
           "realization": candidate.get("proposed_realization"),
           "constraints_sha256": realization.constraint_set_sha256(
               constraints)}
    if not target["component"] and not target["requirements"]:
        # No target named: the normalized text stands for the problem.
        key["text"] = " ".join(
            (candidate.get("proposed_text") or "").lower().split())
    return "ock_" + _digest(key)[:32]


def validate(candidate):
    """Structural checks of a proposed candidate. Raises CandidateError."""
    def need(ok, why):
        if not ok:
            raise CandidateError(why)
    need(isinstance(candidate, dict), "a candidate is a mapping")
    need(isinstance(candidate.get("proposed_text"), str)
         and candidate["proposed_text"].strip(),
         "a candidate proposes an objective's text")
    need(candidate.get("proposed_realization") in realization.MODES,
         "a candidate declares its realization: one of %s"
         % ", ".join(realization.MODES))
    need(candidate.get("relation") in RELATIONS,
         "a candidate's relation is DISCOVERED_BY or REQUIRED_BY")
    findings = candidate.get("finding_ids")
    need(isinstance(findings, list) and findings
         and all(isinstance(f, str) and f for f in findings),
         "a candidate rests on at least one finding (finding_ids)")
    need(isinstance(candidate.get("scope_delta"), str)
         and candidate["scope_delta"].strip(),
         "a candidate says why the work needs an objective of its own"
         " (scope_delta)")
    target = candidate.get("target")
    need(isinstance(target, dict), "a candidate names its target"
                                   " (component, requirements)")
    constraints = candidate.get("design_constraints") or []
    need(isinstance(constraints, list)
         and all(isinstance(c, str) and c for c in constraints),
         "design_constraints is a list of texts")
    # D-TF-108: design constraints enable the Engineer; no other route's
    # planner, builder or reviewer is shown them.
    need(not constraints or candidate["proposed_realization"] ==
         realization.ENGINEER_ELEVATED,
         "design constraints are read by Engineer.Planning alone: a candidate"
         " that states any is declared ENGINEER_ELEVATED, and one whose rules"
         " need no design states them in its text")
    refs = candidate.get("evidence_refs") or []
    need(isinstance(refs, list) and all(isinstance(r, str) for r in refs),
         "evidence_refs is a list of addresses")
    need(isinstance(candidate.get("parent_objective_id"), str)
         and candidate["parent_objective_id"],
         "a candidate names the objective it came from")


def propose(plan, candidate, created_by_role, proposer_ref, now):
    """Record one candidate PROPOSED (idempotent on its content). Returns
    the candidate's row."""
    if created_by_role not in PROPOSERS:
        raise CandidateError("only the Engineer and the Delegator propose"
                             " objective candidates")
    validate(candidate)
    constraints = list(candidate.get("design_constraints") or [])
    content = {
        "parent_objective_id": candidate["parent_objective_id"],
        "finding_ids": sorted(candidate["finding_ids"]),
        "evidence_refs": sorted(candidate.get("evidence_refs") or []),
        "proposed_text": candidate["proposed_text"],
        "proposed_realization": candidate["proposed_realization"],
        "design_constraints": constraints,
        "target": normalize_target(candidate.get("target")),
        "scope_delta": candidate["scope_delta"],
        "relation": candidate["relation"],
        "created_by_role": created_by_role}
    content_digest = "sha256:" + _digest(content)
    candidate_id = "oc_" + content_digest[len("sha256:"):][:32]
    key = dedup_key(candidate)
    origin = _origin(plan, candidate["finding_ids"])
    with plan.transaction() as cur:
        ensure(cur)
        cur.execute(
            "INSERT OR IGNORE INTO objective_candidates (candidate_id,"
            " parent_objective_id, originating_run_id, originating_node_id,"
            " originating_sequence_id, originating_attempt_id, finding_ids,"
            " evidence_refs, proposed_text, proposed_realization,"
            " design_constraints, constraints_sha256, target, scope_delta,"
            " relation, created_by_role, proposer_ref, content_digest,"
            " dedup_key, status, created_utc) VALUES (?, ?, ?, ?, ?, ?, ?,"
            " ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PROPOSED', ?)",
            (candidate_id, content["parent_objective_id"],
             origin.get("run_id"), origin.get("node_id"),
             origin.get("sequence_id"), origin.get("attempt_id"),
             json.dumps(content["finding_ids"]),
             json.dumps(content["evidence_refs"]),
             content["proposed_text"], content["proposed_realization"],
             json.dumps(constraints),
             realization.constraint_set_sha256(constraints),
             json.dumps(content["target"], sort_keys=True),
             content["scope_delta"], content["relation"], created_by_role,
             proposer_ref, content_digest, key, now))
    return candidate_row(plan, candidate_id)


def _origin(plan, finding_ids):
    """Where the first cited finding came from: its attempt, sequence, and
    the unit and run that sequence realizes."""
    rows = _rows(plan, "SELECT attempt_id, sequence_id FROM findings WHERE"
                       " finding_id = ?", (sorted(finding_ids)[0],))
    if not rows:
        return {}
    out = {"attempt_id": rows[0]["attempt_id"],
           "sequence_id": rows[0]["sequence_id"]}
    try:
        node = plan.node_of_sequence(rows[0]["sequence_id"])
    except Exception:
        node = None
    if node is not None:
        out.update(node_id=node["node_id"],
                   run_id=node["orchestration_id"])
    else:
        from .ownership import ownership
        owner = ownership(plan, sorted(finding_ids)[0]) or {}
        out["run_id"] = owner.get("orchestration_id")
    return out


def candidate_row(plan, candidate_id):
    rows = _rows(plan, "SELECT * FROM objective_candidates WHERE"
                       " candidate_id = ?", (candidate_id,))
    return rows[0] if rows else None


def candidates(plan, status=None):
    if status is None:
        return _rows(plan, "SELECT * FROM objective_candidates ORDER BY"
                           " created_utc, candidate_id")
    return _rows(plan, "SELECT * FROM objective_candidates WHERE status = ?"
                       " ORDER BY created_utc, candidate_id", (status,))


def follow_on(plan, objective_id):
    """What a planner is shown of the candidates proposed from one
    objective: each one's id, status, relation, the objective it became or
    joined, and its text."""
    return [{"candidate_id": r["candidate_id"], "status": r["status"],
             "relation": r["relation"], "objective_id": r["objective_id"],
             "objective": (r["proposed_text"] or "")[:300],
             "by": r["created_by_role"]}
            for r in _rows(plan, "SELECT * FROM objective_candidates WHERE"
                                 " parent_objective_id = ? ORDER BY"
                                 " created_utc, candidate_id",
                           (objective_id,))]


def relations(plan, parent=None, child=None):
    rows = _rows(plan, "SELECT * FROM objective_relations ORDER BY"
                       " created_utc, relation_id")
    return [r for r in rows
            if (parent is None or r["parent_objective_id"] == parent)
            and (child is None or r["child_objective_id"] == child)]


def depth_of(plan, objective_id):
    """How many follow-on links lead to an objective (0 for one you
    added)."""
    depth, seen, current = 0, set(), objective_id
    while True:
        parents = relations(plan, child=current)
        if not parents or current in seen:
            return depth
        seen.add(current)
        current = parents[0]["parent_objective_id"]
        depth += 1


def _provenance_problem(plan, row):
    """Why a candidate's provenance does not hold, or None: its findings
    exist, its proposer owns them, and they are about its parent."""
    from .ownership import ownership
    findings = json.loads(row["finding_ids"])
    for finding_id in findings:
        if not _rows(plan, "SELECT 1 FROM findings WHERE finding_id = ?",
                     (finding_id,)):
            return "finding %s does not exist" % finding_id
        owner = ownership(plan, finding_id)
        if owner is None:
            return "finding %s has no recorded owner" % finding_id
        if owner["owner_role"] != row["created_by_role"]:
            return ("finding %s is owned by %s, not by the %s that proposed"
                    " the candidate" % (finding_id, owner["owner"],
                                        row["created_by_role"]))
        if owner["objective_id"] != row["parent_objective_id"]:
            return ("finding %s is about objective %s, not the candidate's"
                    " parent %s" % (finding_id, owner["objective_id"],
                                    row["parent_objective_id"]))
    if plan.objective(row["parent_objective_id"]) is None:
        return "the parent objective %s does not exist" % (
            row["parent_objective_id"])
    return None


RECURRENCE_DDL = """CREATE TABLE IF NOT EXISTS objective_recurrences (
    recurrence_id TEXT PRIMARY KEY,
    candidate_id TEXT NOT NULL,
    dedup_key TEXT NOT NULL,
    prior_objective_id TEXT NOT NULL,
    prior_completed_utc TEXT NOT NULL,
    finding_id TEXT NOT NULL,
    finding_admitted_utc TEXT NOT NULL,
    objective_id TEXT NOT NULL,
    created_utc TEXT NOT NULL)"""


def _findings_after(plan, finding_ids, completed_utc):
    """The candidate's findings admitted after a timestamp, earliest first."""
    if not finding_ids:
        return []
    marks = ",".join("?" for _ in finding_ids)
    return _rows(plan,
        "SELECT * FROM findings WHERE finding_id IN (%s)"
        " AND admitted_utc > ? ORDER BY admitted_utc, finding_id" % marks,
        list(finding_ids) + [completed_utc])


def _distinct_promoted(plan, dedup_key):
    """Distinct objective ids promoted for a dedup_key."""
    return _rows(plan,
        "SELECT DISTINCT objective_id FROM objective_candidates"
        " WHERE dedup_key = ? AND status IN ('MINTED','LINKED')"
        " AND objective_id IS NOT NULL", (dedup_key,))


def _record_recurrence(cur, rec, now):
    """Write one recurrence row (table created on first use)."""
    cur.execute(RECURRENCE_DDL)
    rc_id = "rc_" + hashlib.sha256(
        rec["candidate_id"].encode("utf-8")).hexdigest()[:32]
    cur.execute(
        "INSERT OR IGNORE INTO objective_recurrences (recurrence_id,"
        " candidate_id, dedup_key, prior_objective_id, prior_completed_utc,"
        " finding_id, finding_admitted_utc, objective_id, created_utc)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (rc_id, rec["candidate_id"], rec["dedup_key"],
         rec["prior_objective_id"], rec["prior_completed_utc"],
         rec["finding_id"], rec["finding_admitted_utc"],
         rec["objective_id"], now))


def admit_candidates(plan, now):
    """The deterministic objective admission (phase 10): each PROPOSED
    candidate is REFUSED with the reason, LINKED to the objective an
    equivalent candidate already promoted, or MINTED as a new objective
    with its realization frozen, and its relation to the parent recorded.
    No model is consulted. Returns one entry per candidate decided."""
    out = []
    for row in candidates(plan, PROPOSED):
        problem = _provenance_problem(plan, row)
        if problem is None and depth_of(plan, row["parent_objective_id"]) \
                >= MAX_DEPTH:
            problem = ("the parent is already %d follow-on links deep (at"
                       " most %d)" % (MAX_DEPTH, MAX_DEPTH))
        if problem is not None:
            _refuse(plan, row, problem, now)
            out.append({"candidate_id": row["candidate_id"],
                        "status": REFUSED, "reason": problem})
            continue
        earlier = [r for r in _rows(
            plan, "SELECT * FROM objective_candidates WHERE dedup_key = ?"
                  " AND status IN ('MINTED','LINKED') ORDER BY decided_utc,"
                  " candidate_id", (row["dedup_key"],))
            if r["candidate_id"] != row["candidate_id"]]
        if earlier:
            objective_id = earlier[-1]["objective_id"]
            obj = plan.objective(objective_id)
            if obj is not None and obj.get("status") == "COMPLETE" \
                    and obj.get("completed_utc"):
                finding_ids = json.loads(row["finding_ids"])
                post = _findings_after(plan, finding_ids,
                                       obj["completed_utc"])
                if post:
                    base = ("obj-cand-"
                            + row["dedup_key"][len("ock_"):][:16])
                    n = 1 + len(_distinct_promoted(plan,
                                                   row["dedup_key"]))
                    new_id = base + "-r%d" % n
                    constraints = json.loads(row["design_constraints"])
                    try:
                        plan.add_objective(
                            new_id, row["proposed_text"],
                            "candidate:%s" % row["candidate_id"], now,
                            constraints=constraints or None,
                            realization=row["proposed_realization"])
                    except ValueError as exc:
                        _refuse(plan, row, str(exc), now)
                        out.append({"candidate_id": row["candidate_id"],
                                    "status": REFUSED,
                                    "reason": str(exc)})
                        continue
                    recurrence = {
                        "candidate_id": row["candidate_id"],
                        "dedup_key": row["dedup_key"],
                        "prior_objective_id": objective_id,
                        "prior_completed_utc": obj["completed_utc"],
                        "finding_id": post[0]["finding_id"],
                        "finding_admitted_utc": post[0]["admitted_utc"],
                        "objective_id": new_id,
                    }
                    note = "minted objective %s" % new_id
                    out.append(_admit(plan, row, MINTED, new_id, note,
                                     now, recurrence=recurrence))
                    continue
            if objective_id == row["parent_objective_id"]:
                _refuse(plan, row,
                        "its problem is the parent objective itself", now)
                out.append({"candidate_id": row["candidate_id"],
                            "status": REFUSED})
                continue
            note = ("equivalent to candidate %s (key %s): linked to"
                    " objective %s" % (earlier[-1]["candidate_id"],
                                       row["dedup_key"], objective_id))
            if obj is not None and obj.get("status") == "COMPLETE":
                note += "; the completed objective's result is reused"
            out.append(_admit(plan, row, LINKED, objective_id, note, now))
            continue
        objective_id = "obj-cand-" + row["dedup_key"][len("ock_"):][:16]
        constraints = json.loads(row["design_constraints"])
        existing = plan.objective(objective_id)
        try:
            plan.add_objective(objective_id, row["proposed_text"],
                               "candidate:%s" % row["candidate_id"], now,
                               constraints=constraints or None,
                               realization=row["proposed_realization"])
        except ValueError as exc:
            _refuse(plan, row, str(exc), now)
            out.append({"candidate_id": row["candidate_id"],
                        "status": REFUSED, "reason": str(exc)})
            continue
        status = MINTED if existing is None or existing["authored_by"] == \
            "candidate:%s" % row["candidate_id"] else LINKED
        note = ("minted objective %s" % objective_id) if status == MINTED \
            else ("objective %s already exists" % objective_id)
        out.append(_admit(plan, row, status, objective_id, note, now))
    return out


def _admit(plan, row, status, objective_id, note, now, recurrence=None):
    """D-TF-107: an admitted candidate's decision, its relation to its
    parent and the standing objective's receipt of it (work order 5, section
    9: the receipt makes the objective's verified fix work eligible for the
    standing publication allowance) are one transaction. Recorded apart, a
    process that ended between them left a candidate that reads decided, so
    nothing looked at it again: its REQUIRED_BY parent was never held back,
    or its fix work had no allowance."""
    from .problems import receive_candidate
    entry = {"candidate_id": row["candidate_id"], "status": status,
             "objective_id": objective_id}
    with plan.transaction() as cur:
        ensure(cur)
        _decide(cur, row, status, objective_id, note, now)
        _relate(cur, row, objective_id, now)
        if recurrence is not None:
            _record_recurrence(cur, recurrence, now)
        receipt = receive_candidate(
            plan, candidate_row(plan, row["candidate_id"]), now, cur)
    if receipt is not None:
        entry["standing_receipt"] = receipt["receipt_id"]
    return entry


def _refuse(plan, row, reason, now):
    with plan.transaction() as cur:
        _decide(cur, row, REFUSED, None, reason, now)


def _decide(cur, row, status, objective_id, note, now):
    cur.execute(
        "UPDATE objective_candidates SET status = ?, objective_id = ?,"
        " decision_note = ?, decided_utc = ? WHERE candidate_id = ? AND"
        " status = 'PROPOSED'",
        (status, objective_id, note[:2000], now, row["candidate_id"]))


def _relate(cur, row, child, now):
    relation_id = "or_" + _digest({"parent": row["parent_objective_id"],
                                   "child": child,
                                   "kind": row["relation"]})[:32]
    cur.execute(
        "INSERT OR IGNORE INTO objective_relations (relation_id,"
        " parent_objective_id, child_objective_id, kind, candidate_id,"
        " created_utc) VALUES (?, ?, ?, ?, ?, ?)",
        (relation_id, row["parent_objective_id"], child,
         row["relation"], row["candidate_id"], now))


# ----------------------------------------------------------- fulfillment

def required_children(plan, objective_id):
    """The objectives the parent's fulfillment depends on (REQUIRED_BY)."""
    return [r["child_objective_id"] for r in relations(plan,
                                                       parent=objective_id)
            if r["kind"] == REQUIRED_BY]


def own_fulfillment(plan, objective_id):
    """What the objective's own completed run recorded of its own work
    (D-TF-75), or None while it has none. A run that completed
    AWAITING_REQUIRED_OBJECTIVES did its own work in full: what it awaited
    is derived again from the objectives it requires
    (objective_fulfillment), not frozen at the completion, so the
    objective is fulfilled once they are."""
    from .closure import AWAITING_REQUIRED_OBJECTIVES, run_outcome
    rows = _rows(plan, "SELECT orchestration_id FROM orchestration_runs"
                       " WHERE objective_id = ? AND status = 'COMPLETED'"
                       " ORDER BY completed_utc DESC", (objective_id,))
    for row in rows:
        outcome = run_outcome(plan, row["orchestration_id"])
        if outcome:
            value = outcome.get("fulfillment")
            if value == AWAITING_REQUIRED_OBJECTIVES:
                from .closure import FULFILLED
                return (outcome.get("basis") or {}).get(
                    "own_fulfillment") or FULFILLED
            return value
    return None


def objective_fulfillment(plan, objective_id, _seen=None):
    """Semantic fulfillment, apart from the lifecycle (phase 11): the
    objective's own fulfillment, held back while any objective it REQUIRES
    is not itself fulfilled. A DISCOVERED_BY child never holds it back.
    Returns ``{objective_id, lifecycle, own, required, fulfillment}``."""
    from .closure import FULFILLED
    seen = set(_seen or ())
    seen.add(objective_id)
    objective = plan.objective(objective_id) or {}
    own = own_fulfillment(plan, objective_id)
    required = []
    for child in required_children(plan, objective_id):
        if child in seen:
            required.append({"objective_id": child, "fulfillment": None,
                             "note": "a cycle in REQUIRED_BY"})
            continue
        required.append(objective_fulfillment(plan, child, seen))
    held = [r for r in required if r.get("fulfillment") != FULFILLED]
    if own == FULFILLED and held:
        fulfillment = AWAITING_REQUIRED
    else:
        fulfillment = own
    return {"objective_id": objective_id,
            "lifecycle": objective.get("status"), "own": own,
            "required": [{"objective_id": r["objective_id"],
                          "fulfillment": r.get("fulfillment")}
                         for r in required],
            "fulfillment": fulfillment}
