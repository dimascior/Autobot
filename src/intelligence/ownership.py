"""Finding ownership (work order 2026-12-02, phase 9: FINDING_OWNERSHIP).

A finding is information, never work (findings.py). Which planner it
informs follows from the work it came from, and that is now recorded, so a
reader can tell why a finding appeared in one planning view and not the
other:

    finding from ORCHESTRATOR_ELEVATED work → the Delegator of its run
    finding from ENGINEER_ELEVATED work     → Engineer.Planning of its
                                              objective
    finding from the Engineer-driven flow   → Engineer.Planning (as before)
    the Engineer's own problem diagnosis    → Engineer.Planning of the
      (role "engineer", I-29/I-31)            standing objective
    finding from DIRECT work                → no planner: the route has none

Each finding gets one owner when the driver first sees it unconsumed, from
the route its sequence realizes. Each planner that is shown a finding as
something new records it once as its planning stimulus: the Engineer's
planning cycle that consumes it, or the Delegator's first reasoning that
was shown it. One finding has one owning stimulus, by its owner.

Tables (intelligence.db), created on first use:
- ``finding_ownership``: finding_id, the objective and sequence it is
  about, the owner (role and principal), the route and its basis.
- ``finding_stimuli``: each planner's first stimulus by a finding: the
  planner, the reasoning it was in, and when.
"""

import json
import sqlite3

ENGINEER = "ENGINEER"
ORCHESTRATOR = "ORCHESTRATOR"
NONE = "NONE"
ROLES = (ENGINEER, ORCHESTRATOR, NONE)

ENGINEER_CYCLE = "ENGINEER_CYCLE"
ORCHESTRATION_CYCLE = "ORCHESTRATION_CYCLE"

DDL = (
    """CREATE TABLE IF NOT EXISTS finding_ownership (
        finding_id TEXT PRIMARY KEY,
        objective_id TEXT,
        sequence_id TEXT,
        orchestration_id TEXT,
        owner_role TEXT NOT NULL CHECK (owner_role IN
            ('ENGINEER','ORCHESTRATOR','NONE')),
        owner TEXT NOT NULL,
        route TEXT NOT NULL,
        basis TEXT NOT NULL,
        assigned_utc TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS finding_stimuli (
        finding_id TEXT NOT NULL,
        planner TEXT NOT NULL,
        reasoning_ref TEXT NOT NULL,
        recorded_utc TEXT NOT NULL,
        PRIMARY KEY (finding_id, planner, reasoning_ref))""",
)


def ensure(cur):
    for ddl in DDL:
        cur.execute(ddl)


def _rows(plan, sql, args=()):
    try:
        return [dict(r) for r in plan.conn.execute(sql, args).fetchall()]
    except sqlite3.OperationalError:
        return []


def owner_of(plan, finding):
    """The owner one finding's work gives it: ``{objective_id, sequence_id,
    orchestration_id, owner_role, owner, route, basis}``."""
    from .problems import PROBLEM_FINDING_ROLE, standing_objective
    sequence_id = finding.get("sequence_id")
    out = {"sequence_id": sequence_id, "objective_id": None,
           "orchestration_id": None}
    standing = standing_objective(plan)
    if finding.get("role") == PROBLEM_FINDING_ROLE and standing:
        out.update(objective_id=standing, owner_role=ENGINEER,
                   owner="ENGINEER@%s" % standing, route="STANDING",
                   basis="the Engineer's own diagnosis of an engineering"
                         " problem (I-29, I-31)")
        return out
    node = None
    try:
        node = plan.node_of_sequence(sequence_id) if sequence_id else None
    except Exception:
        node = None
    if node is not None:
        run = plan.orchestration_run(node["orchestration_id"]) or {}
        out.update(objective_id=run.get("objective_id"),
                   orchestration_id=node["orchestration_id"])
        mode = run.get("mode")
        if mode == "ORCHESTRATOR_ELEVATED":
            out.update(owner_role=ORCHESTRATOR,
                       owner="ORCHESTRATOR@%s" % node["orchestration_id"],
                       route=mode, basis=run.get("coordinator_decision_id")
                       or "the run's decision")
        elif mode == "DIRECT":
            out.update(owner_role=NONE, owner=NONE, route=mode,
                       basis="a DIRECT run has no planner")
        else:
            out.update(owner_role=ENGINEER,
                       owner="ENGINEER@%s" % run.get("objective_id"),
                       route=mode or "UNKNOWN",
                       basis=run.get("coordinator_decision_id")
                       or "the run's decision")
        return out
    rows = _rows(plan, "SELECT objective_id FROM proposals WHERE sequence_id"
                       " = ? ORDER BY created_utc LIMIT 1", (sequence_id,))
    if not rows:
        out.update(owner_role=NONE, owner=NONE, route="UNKNOWN",
                   basis="no proposal or unit realizes the sequence")
        return out
    objective_id = rows[0]["objective_id"]
    out["objective_id"] = objective_id
    decisions = plan.coordinator_decisions_for(objective_id) \
        if hasattr(plan, "coordinator_decisions_for") else []
    mode = decisions[-1]["elevation_mode"] if decisions else None
    if mode in (None, "ENGINEER_ELEVATED"):
        runs = [r for r in plan.active_orchestration_runs(objective_id)
                if r["mode"] == "ENGINEER_ELEVATED"] if mode else []
        out.update(orchestration_id=runs[0]["orchestration_id"]
                   if runs else None,
                   owner_role=ENGINEER, owner="ENGINEER@%s" % objective_id,
                   route=mode or "ENGINEER_DRIVEN",
                   basis=decisions[-1]["decision_id"] if decisions
                   else "no Coordinator decision: the Engineer-driven flow")
    else:
        out.update(owner_role=NONE, owner=NONE, route=mode,
                   basis="an Engineer proposal of an objective routed %s"
                         % mode)
    return out


def assign_owners(plan, now):
    """Give every unconsumed finding without an owner its owner. Returns
    the assignments made."""
    findings = _rows(plan, "SELECT * FROM findings WHERE consumed_in_cycle"
                           " IS NULL ORDER BY admitted_utc, finding_id")
    if not findings:
        return []
    known = {r["finding_id"] for r in _rows(
        plan, "SELECT finding_id FROM finding_ownership")}
    made = []
    for finding in findings:
        if finding["finding_id"] in known:
            continue
        owner = owner_of(plan, finding)
        made.append(dict(owner, finding_id=finding["finding_id"]))
    if made:
        with plan.transaction() as cur:
            ensure(cur)
            for m in made:
                cur.execute(
                    "INSERT OR IGNORE INTO finding_ownership (finding_id,"
                    " objective_id, sequence_id, orchestration_id,"
                    " owner_role, owner, route, basis, assigned_utc) VALUES"
                    " (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (m["finding_id"], m["objective_id"], m["sequence_id"],
                     m["orchestration_id"], m["owner_role"], m["owner"],
                     m["route"], m["basis"], now))
    return made


def record_stimuli(plan, cur, finding_ids, planner, reasoning_ref, now):
    """Record that ``planner`` was first stimulated by these findings in
    ``reasoning_ref`` (a planner's later views of the same finding are not
    stimuli). Returns the finding ids newly recorded."""
    ensure(cur)
    recorded = []
    for finding_id in finding_ids:
        seen = cur.execute(
            "SELECT 1 FROM finding_stimuli WHERE finding_id = ? AND"
            " planner = ?", (finding_id, planner)).fetchone()
        if seen is not None:
            continue
        cur.execute(
            "INSERT OR IGNORE INTO finding_stimuli (finding_id, planner,"
            " reasoning_ref, recorded_utc) VALUES (?, ?, ?, ?)",
            (finding_id, planner, reasoning_ref, now))
        recorded.append(finding_id)
    return recorded


def ownership(plan, finding_id=None):
    if finding_id is None:
        return _rows(plan, "SELECT * FROM finding_ownership ORDER BY"
                           " assigned_utc, finding_id")
    rows = _rows(plan, "SELECT * FROM finding_ownership WHERE finding_id"
                       " = ?", (finding_id,))
    return rows[0] if rows else None


def stimuli(plan, finding_id=None):
    if finding_id is None:
        return _rows(plan, "SELECT * FROM finding_stimuli ORDER BY"
                           " recorded_utc, finding_id, planner")
    return _rows(plan, "SELECT * FROM finding_stimuli WHERE finding_id = ?"
                       " ORDER BY recorded_utc, planner", (finding_id,))


def owned_elsewhere(plan, finding_ids, principal):
    """Of these findings, the ids another principal owns. A finding with no
    recorded owner (one from before ownership was recorded) is nobody
    else's."""
    ids = list(finding_ids or [])
    if not ids:
        return set()
    marks = ",".join("?" for _ in ids)
    return {r["finding_id"] for r in _rows(
        plan, "SELECT finding_id, owner FROM finding_ownership WHERE"
              " finding_id IN (%s)" % marks, ids)
        if r["owner"] != principal}


def owned_by(plan, role, principal=None):
    """The finding ids a role (or one principal of it) owns."""
    rows = _rows(plan, "SELECT finding_id, owner FROM finding_ownership"
                       " WHERE owner_role = ?", (role,))
    return {r["finding_id"] for r in rows
            if principal is None or r["owner"] == principal}


def describe(plan, finding_id):
    """One finding's owner and stimuli, for a report."""
    owner = ownership(plan, finding_id)
    return {"finding_id": finding_id, "owner": owner,
            "stimuli": stimuli(plan, finding_id),
            "owner_json": json.dumps(owner, sort_keys=True)
            if owner else None}
