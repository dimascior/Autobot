"""Objective realization, declared and bound (work order 2026-12-02, phase
4: OBJECTIVE_REALIZATION_BOUND).

An objective says how it is realized, when you add it, beside its text,
its design constraints, its budget and who authored it:
- ``DIRECT``: one unit. The Engineer assesses it (Engineer.Assessment), and
  the Taskforce staffs and runs it.
- ``ENGINEER_ELEVATED``: the Engineer plans it (Engineer.Planning), as
  Project Manager of the work it plans. Its design constraints are the
  input that planning respects.
- ``ORCHESTRATOR_ELEVATED``: the Orchestrator (the Delegator) decomposes it
  into units. The Engineer assesses each unit, and the Taskforce staffs
  and runs it.

The declaration is frozen with the objective: the row is written once, and
adding the same objective id again with other text, constraints or
realization is refused (a changed objective is a new objective). The design
constraints stay a field of their own; the declaration does not depend on
them, nor they on it.

The Coordinator routes from the declaration and nothing else
(``coordinator.DeclaredRealizationCoordinatorPolicy``): no keyword reading
of the text, no model call, and no organizational state. Its decision's
identity is the digest of the objective's exact frozen fields
(``frozen_input``), so equivalent frozen objectives get the same decision,
whatever runs are active and whether or not a model is reachable. What it
observes of the organization (active runs and projects) is recorded beside
the decision, outside its identity.

A declaration the Coordinator cannot route is not routed by anything else:
- an objective that declares nothing, or names no mode, is HELD. No
  decision and no run are made for it, nobody plans it, and the admission
  finding says why.
- design constraints on an objective no design planner will plan (DIRECT,
  ORCHESTRATOR_ELEVATED) are routed as declared, and an admission finding
  records that no planner consumes them.

Tables (intelligence.db), created on first use as the mail tables are:
- ``coordinator_inputs``: each admission's exact frozen input (canonical
  JSON), its digest, and the observed context;
- ``admission_findings``: what the Coordinator found in a declaration, with
  its consequence (HELD or ROUTED_AS_DECLARED).
The column ``objectives.realization`` is added the same way.
"""

import hashlib
import json
import sqlite3

DIRECT = "DIRECT"
ENGINEER_ELEVATED = "ENGINEER_ELEVATED"
ORCHESTRATOR_ELEVATED = "ORCHESTRATOR_ELEVATED"
MODES = (DIRECT, ENGINEER_ELEVATED, ORCHESTRATOR_ELEVATED)

POLICY_ID = "declared-realization/v1"
INPUT_SHAPE = "coordinator-input/v1"

# What the Coordinator may find in a declaration, and what follows from it.
UNDECLARED = "REALIZATION_UNDECLARED"
INVALID = "REALIZATION_INVALID"
CONSTRAINTS_WITHOUT_DESIGN_PLANNER = "DESIGN_CONSTRAINTS_WITHOUT_DESIGN_PLANNER"
HELD = "HELD"
ROUTED_AS_DECLARED = "ROUTED_AS_DECLARED"

# The route a decision names for each mode (display only, as before).
ROUTES = {ENGINEER_ELEVATED: "opus-engineer/v1",
          ORCHESTRATOR_ELEVATED: "opus-orchestrator/v1"}

DDL = (
    """CREATE TABLE IF NOT EXISTS coordinator_inputs (
        input_id TEXT PRIMARY KEY,
        decision_id TEXT,
        objective_id TEXT NOT NULL,
        policy_id TEXT NOT NULL,
        input_digest TEXT NOT NULL,
        input_json TEXT NOT NULL,
        context_json TEXT,
        recorded_utc TEXT NOT NULL)""",
    """CREATE INDEX IF NOT EXISTS idx_coordinator_inputs_objective
        ON coordinator_inputs(objective_id)""",
    """CREATE TABLE IF NOT EXISTS admission_findings (
        admission_finding_id TEXT PRIMARY KEY,
        objective_id TEXT NOT NULL,
        decision_id TEXT,
        kind TEXT NOT NULL,
        consequence TEXT NOT NULL CHECK (consequence IN
            ('HELD','ROUTED_AS_DECLARED')),
        statement TEXT NOT NULL,
        input_digest TEXT NOT NULL,
        recorded_utc TEXT NOT NULL)""",
    """CREATE INDEX IF NOT EXISTS idx_admission_findings_objective
        ON admission_findings(objective_id)""",
)
UPGRADES = {"objectives": (("realization", "TEXT"),)}


def ensure(cur):
    for ddl in DDL:
        cur.execute(ddl)
    for table, columns in UPGRADES.items():
        have = {r[1] for r in cur.execute("PRAGMA table_info(%s)" % table)}
        for name, kind in columns:
            if name not in have:
                cur.execute("ALTER TABLE %s ADD COLUMN %s %s"
                            % (table, name, kind))


def canonical_bytes(value):
    """Canonical JSON: sorted keys, no spaces, UTF-8."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"), default=str).encode("utf-8")


def sha256_of(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def constraints_of(objective):
    """An objective's design constraints as the list it was given with
    (the store keeps them as JSON text)."""
    raw = (objective or {}).get("constraints")
    if raw in (None, ""):
        return []
    if isinstance(raw, (list, tuple)):
        return [str(c) for c in raw]
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return [str(raw)]
    return [str(c) for c in value] if isinstance(value, list) else [str(value)]


def constraint_set_sha256(constraints):
    """The identity of one exact constraint list, in the order stated."""
    return sha256_of(canonical_bytes(list(constraints or [])))


def declared(objective):
    """The objective's declared realization, or None."""
    value = (objective or {}).get("realization")
    return value if value else None


def frozen_input(plan, objective):
    """The exact objective fields the Coordinator routes on, and nothing
    else: its id, text, declared realization, design constraints with their
    identity, budget limits and author."""
    constraints = constraints_of(objective)
    objective_id = objective["objective_id"]
    try:
        budget = dict(plan.budget_limits(objective_id))
    except Exception:
        budget = None
    return {"shape": INPUT_SHAPE,
            "objective_id": objective_id,
            "text": objective.get("text") or "",
            "realization": declared(objective),
            "constraints": constraints,
            "constraints_sha256": constraint_set_sha256(constraints),
            "budget": budget,
            "authored_by": objective.get("authored_by")}


def input_digest(frozen):
    """The decision's input identity: sha256 of the frozen fields' canonical
    bytes (hex, as the decisions table has always held it)."""
    return hashlib.sha256(canonical_bytes(frozen)).hexdigest()


def validate(frozen):
    """The route a declaration takes, and what the Coordinator finds in it:
    ``(mode or None, [finding])``. None means HELD: the declaration cannot
    be routed, and nothing else routes it."""
    mode = frozen.get("realization")
    constraints = frozen.get("constraints") or []
    if mode is None:
        return None, [{
            "kind": UNDECLARED, "consequence": HELD,
            "statement": "the objective declares no realization (DIRECT,"
                         " ENGINEER_ELEVATED or ORCHESTRATOR_ELEVATED); the"
                         " Coordinator routes only what is declared, so"
                         " nobody plans it until a declared objective"
                         " replaces it"}]
    if mode not in MODES:
        return None, [{
            "kind": INVALID, "consequence": HELD,
            "statement": "the objective declares %r, which is not one of"
                         " %s" % (mode, ", ".join(MODES))}]
    findings = []
    if constraints and mode != ENGINEER_ELEVATED:
        findings.append({
            "kind": CONSTRAINTS_WITHOUT_DESIGN_PLANNER,
            "consequence": ROUTED_AS_DECLARED,
            "statement": "%d design constraint(s) (%s) are declared on a %s"
                         " objective; only Engineer.Planning consumes design"
                         " constraints, so no planner reads them on this"
                         " route" % (len(constraints),
                                     frozen.get("constraints_sha256"), mode)})
    return mode, findings


def finding_id(objective_id, kind, digest):
    return "af_" + hashlib.sha256(canonical_bytes(
        {"objective": objective_id, "kind": kind,
         "input": digest})).hexdigest()[:32]


def record_admission(cur, objective_id, decision_id, policy_id, frozen,
                     digest, context, findings, now):
    """Record one admission's exact input and its findings (idempotent).
    Returns how many findings were new."""
    ensure(cur)
    input_id = decision_id or ("held_" + digest[:32])
    cur.execute(
        "INSERT OR IGNORE INTO coordinator_inputs (input_id, decision_id,"
        " objective_id, policy_id, input_digest, input_json, context_json,"
        " recorded_utc) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (input_id, decision_id, objective_id, policy_id, digest,
         canonical_bytes(frozen).decode("utf-8"),
         json.dumps(context or {}, sort_keys=True), now))
    new = 0
    for finding in findings or []:
        cur.execute(
            "INSERT OR IGNORE INTO admission_findings (admission_finding_id,"
            " objective_id, decision_id, kind, consequence, statement,"
            " input_digest, recorded_utc) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (finding_id(objective_id, finding["kind"], digest), objective_id,
             decision_id, finding["kind"], finding["consequence"],
             finding["statement"], digest, now))
        new += cur.rowcount
    return new


def _rows(plan, sql, args=()):
    try:
        return [dict(r) for r in plan.conn.execute(sql, args).fetchall()]
    except sqlite3.OperationalError:
        return []


def admission_findings(plan, objective_id=None):
    """The admission findings, oldest first (all, or one objective's)."""
    if objective_id is None:
        return _rows(plan, "SELECT * FROM admission_findings ORDER BY"
                           " recorded_utc, admission_finding_id")
    return _rows(plan, "SELECT * FROM admission_findings WHERE"
                       " objective_id = ? ORDER BY recorded_utc,"
                       " admission_finding_id", (objective_id,))


def coordinator_inputs(plan, objective_id=None):
    if objective_id is None:
        return _rows(plan, "SELECT * FROM coordinator_inputs ORDER BY"
                           " recorded_utc, input_id")
    return _rows(plan, "SELECT * FROM coordinator_inputs WHERE"
                       " objective_id = ? ORDER BY recorded_utc, input_id",
                 (objective_id,))


def held_objectives(plan):
    """The objectives the Coordinator holds: a HELD admission finding and
    no decision. Nobody plans them."""
    held = {r["objective_id"] for r in _rows(
        plan, "SELECT objective_id FROM admission_findings WHERE consequence"
              " = 'HELD'")}
    if not held:
        return set()
    decided = {r["objective_id"] for r in _rows(
        plan, "SELECT objective_id FROM coordinator_decisions")}
    return held - decided
