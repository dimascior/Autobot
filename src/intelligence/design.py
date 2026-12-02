"""The engineering-design route (work order 2026-12-02, phases 5 to 8:
ENGINEERING_REASONING_APPLIED, DESIGN_CONSTRAINTS_CONSUMED, and
Engineer.Assessment for the units the Engineer plans).

An ENGINEER_ELEVATED objective is realized by one loop:

    objective
    → EngineeringDesignRequest   the Coordinator's ENGINEER_REASONING node,
                                 filed by the driver: the objective, its
                                 declared realization, its design
                                 constraints and their identity
    → Engineer.Planning          the planning cycle that plans the
                                 objective, shown the request and the
                                 constraints; the cycle records which
                                 constraint identity it planned from
    → reasoning record           cycle_reasoning, recorded before use
    → typed proposals
    → Engineer.Assessment        each executable unit those proposals make:
                                 READY | NEEDS_OPERATOR | INFEASIBLE, the
                                 answer recorded before use; a READY unit's
                                 guidance seeds its session
    → contract admission → Taskforce → verification
    → findings and events wake Engineer.Planning again.

The request is answered by the planning loop itself. There is no separate
model call. The first planning cycle that proposes work for the objective
adopts the request: its engineering decision is that cycle (``cycle:<id>``),
its content is the sha256 of the proposals that cycle recorded, and the
node completes with that decision as its output. Every reasoning result on
this route therefore has a durable consumer: the request names the cycle,
the cycle's proposals are each disposed of as a proposal row, and an
admitted proposal names its sequence.

Tables (intelligence.db), created on first use:
- ``planning_design_inputs``: for each planning cycle and each objective it
  planned, the declared realization, the exact constraint list and its
  identity, and the design request it was shown.
- ``engineering_unit_assessments``: each unit the Engineer planned for an
  ENGINEER_ELEVATED objective, the assessment it got, the guidance its
  session was seeded with (by identity), and what became of its proposal.
"""

import hashlib
import json
import sqlite3

from . import realization
from .proposals_util import canonical_json_digest

DESIGN_REQUEST_SHAPE = "engineering-design-request/v1"
UNIT_ASSESSMENT_SHAPE = "engineer-unit-assessment/v1"

DDL = (
    """CREATE TABLE IF NOT EXISTS planning_design_inputs (
        cycle_id INTEGER NOT NULL,
        objective_id TEXT NOT NULL,
        realization TEXT,
        constraints_json TEXT NOT NULL,
        constraints_sha256 TEXT NOT NULL,
        design_request_id TEXT,
        recorded_utc TEXT NOT NULL,
        PRIMARY KEY (cycle_id, objective_id))""",
    """CREATE TABLE IF NOT EXISTS engineering_unit_assessments (
        unit_id TEXT NOT NULL,
        cycle_id INTEGER NOT NULL,
        objective_id TEXT NOT NULL,
        orchestration_id TEXT,
        proposal_class TEXT NOT NULL,
        part_id TEXT,
        requirement_sha256 TEXT NOT NULL,
        instruction_sha256 TEXT NOT NULL,
        view_digest TEXT NOT NULL,
        assessment_address TEXT,
        verdict TEXT,
        note TEXT,
        seeded_guidance_sha256 TEXT,
        proposal_id TEXT,
        proposal_status TEXT,
        recorded_utc TEXT NOT NULL,
        PRIMARY KEY (unit_id, cycle_id))""",
)


def ensure(cur):
    for ddl in DDL:
        cur.execute(ddl)


def _sha(text):
    return "sha256:" + hashlib.sha256(
        (text or "").encode("utf-8")).hexdigest()


def _rows(plan, sql, args=()):
    try:
        return [dict(r) for r in plan.conn.execute(sql, args).fetchall()]
    except sqlite3.OperationalError:
        return []


# ------------------------------------------- the EngineeringDesignRequest

def design_request(run, node, objective):
    """The design request one ENGINEER_REASONING node is realized by,
    derived from the run, the node and the frozen objective alone, so
    filing it again files nothing new."""
    constraints = realization.constraints_of(objective)
    identity = {"shape": DESIGN_REQUEST_SHAPE,
                "node": node["node_id"],
                "run": run["orchestration_id"],
                "objective": objective["objective_id"],
                "text_sha256": _sha(objective.get("text")),
                "realization": realization.declared(objective),
                "constraints_sha256":
                    realization.constraint_set_sha256(constraints)}
    return {"request_id": "edr_" + canonical_json_digest(identity)[:32],
            "node_id": node["node_id"],
            "orchestration_id": run["orchestration_id"],
            "objective_id": objective["objective_id"],
            "question": objective.get("text") or "",
            "realization": identity["realization"],
            "constraints": constraints,
            "constraints_sha256": identity["constraints_sha256"]}


def file_request(plan, cur, request, now):
    """Durably file one design request (idempotent): an engineering binding
    of the node, of the design-request shape, carrying the constraints and
    their identity."""
    plan.create_engineering_binding(
        cur, request["request_id"], request["node_id"],
        request["orchestration_id"], request["question"], now,
        constraints=request["constraints"] or None,
        resource_context=json.dumps(
            {"objective_id": request["objective_id"],
             "realization": request["realization"],
             "constraints_sha256": request["constraints_sha256"]},
            sort_keys=True),
        required_decision_shape=DESIGN_REQUEST_SHAPE)


def design_requests(plan, objective_id=None):
    """The design requests (engineering bindings of the design-request
    shape) with their objective, oldest first."""
    rows = _rows(
        plan, "SELECT b.*, r.objective_id AS objective_id FROM"
              " orchestration_engineering_bindings b JOIN"
              " orchestration_runs r ON r.orchestration_id ="
              " b.orchestration_id WHERE b.required_decision_shape = ?"
              " ORDER BY b.created_utc, b.engineering_request_id",
        (DESIGN_REQUEST_SHAPE,))
    if objective_id is not None:
        rows = [r for r in rows if r["objective_id"] == objective_id]
    return rows


def request_view(plan, objective_id):
    """What the planning view shows of an objective's design request, or
    None: its id, whether it is answered yet, and the constraint identity
    it carries."""
    rows = design_requests(plan, objective_id)
    if not rows:
        return None
    row = rows[-1]
    try:
        context = json.loads(row.get("resource_context") or "{}")
    except ValueError:
        context = {}
    return {"request_id": row["engineering_request_id"],
            "answered": bool(row.get("adopted_utc")),
            "constraints_sha256": context.get("constraints_sha256")}


def adopt_requests(plan, cur, cycle_id, input_digest, proposals, now):
    """The planning cycle answers the open design requests of the
    objectives it proposed work for: each request is adopted with the
    cycle as its engineering decision and the sha256 of the cycle's
    recorded proposals as its content, and its node completes with that
    decision as its output. A cycle that proposed nothing for an objective
    leaves its request open. Returns the request ids adopted."""
    proposed = {p.get("objective_id") for p in proposals or []
                if isinstance(p, dict)}
    content = "sha256:" + hashlib.sha256(json.dumps(
        proposals, sort_keys=True, default=str).encode("utf-8")).hexdigest()
    decision_id = "cycle:%d" % cycle_id
    adopted = []
    for row in design_requests(plan):
        if row.get("adopted_utc") or row["objective_id"] not in proposed:
            continue
        plan.adopt_engineering_decision(
            cur, row["engineering_request_id"], decision_id, content, now,
            route_metadata=json.dumps(
                {"shape": DESIGN_REQUEST_SHAPE, "cycle_id": cycle_id,
                 "proposals": sum(1 for p in proposals
                                  if p.get("objective_id")
                                  == row["objective_id"])},
                sort_keys=True),
            input_digest=input_digest)
        output_id = "out_" + canonical_json_digest(
            {"node": row["node_id"], "decision": decision_id})[:32]
        plan.record_node_output(
            cur, output_id, row["node_id"], "ENGINEERING_DECISION", now,
            content_sha256=content, engineering_decision_id=decision_id)
        plan.update_node_status(cur, row["node_id"], "COMPLETED", now)
        adopted.append(row["engineering_request_id"])
    return adopted


# ------------------------------------------- the constraints planned from

def record_planning_inputs(plan, cur, cycle_id, objectives, now):
    """DESIGN_CONSTRAINTS_CONSUMED: which constraint identity (and design
    request) each objective of this planning cycle was planned from."""
    ensure(cur)
    for objective in objectives:
        constraints = realization.constraints_of(objective)
        req = request_view(plan, objective["objective_id"])
        cur.execute(
            "INSERT OR IGNORE INTO planning_design_inputs (cycle_id,"
            " objective_id, realization, constraints_json,"
            " constraints_sha256, design_request_id, recorded_utc)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (cycle_id, objective["objective_id"],
             realization.declared(objective),
             json.dumps(constraints, sort_keys=True),
             realization.constraint_set_sha256(constraints),
             req["request_id"] if req else None, now))


def planning_inputs(plan, objective_id=None):
    if objective_id is None:
        return _rows(plan, "SELECT * FROM planning_design_inputs ORDER BY"
                           " cycle_id, objective_id")
    return _rows(plan, "SELECT * FROM planning_design_inputs WHERE"
                       " objective_id = ? ORDER BY cycle_id", (objective_id,))


def annotate_objective(plan, objective):
    """The objective as the planning view shows it: its declared
    realization, its constraints' identity and its design request."""
    out = dict(objective)
    constraints = realization.constraints_of(objective)
    out["constraints_sha256"] = realization.constraint_set_sha256(
        constraints)
    out["design_request"] = request_view(plan, objective["objective_id"])
    return out


# ------------------------------------- Engineer.Assessment of planned units

def units_of(proposal):
    """The executable units one Engineer proposal makes: one per contract
    proposal, one per part of a decomposition. Each is
    ``(part_id or None, requirement)``."""
    cls = proposal.get("class")
    if cls == "DECOMPOSE_TASK":
        return [(part.get("part_id"), part.get("requirement") or {})
                for part in proposal.get("parts") or []]
    if cls in ("CREATE_TASK", "INVESTIGATE", "REQUEST_REVIEW"):
        return [(None, proposal.get("requirement") or {})]
    return []


def unit_identity(proposal, part_id, requirement):
    """A planned unit's id: derived from what it asks, so the same unit
    proposed again names the same unit."""
    return "eu_" + canonical_json_digest({
        "objective": proposal.get("objective_id"),
        "class": proposal.get("class"),
        "workstream": proposal.get("workstream"),
        "part": part_id,
        "requirement": requirement})[:32]


def record_unit_assessment(plan, cur, row, now):
    ensure(cur)
    cur.execute(
        "INSERT OR IGNORE INTO engineering_unit_assessments (unit_id,"
        " cycle_id, objective_id, orchestration_id, proposal_class, part_id,"
        " requirement_sha256, instruction_sha256, view_digest,"
        " assessment_address, verdict, note, seeded_guidance_sha256,"
        " recorded_utc) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (row["unit_id"], row["cycle_id"], row["objective_id"],
         row.get("orchestration_id"), row["proposal_class"],
         row.get("part_id"), row["requirement_sha256"],
         row["instruction_sha256"], row["view_digest"],
         row.get("assessment_address"), row.get("verdict"), row.get("note"),
         row.get("seeded_guidance_sha256"), now))


def record_unit_disposition(plan, cur, unit_ids, cycle_id, proposal_id,
                            status):
    """What became of each assessed unit's proposal. Set once: a unit's row
    takes its first disposition and keeps it (the scan holds these columns
    to set-once)."""
    for unit_id in unit_ids:
        cur.execute(
            "UPDATE engineering_unit_assessments SET proposal_id = ?,"
            " proposal_status = ? WHERE unit_id = ? AND cycle_id = ? AND"
            " proposal_id IS NULL AND proposal_status IS NULL",
            (proposal_id, status, unit_id, cycle_id))


def unit_assessments(plan, objective_id=None):
    if objective_id is None:
        return _rows(plan, "SELECT * FROM engineering_unit_assessments"
                           " ORDER BY cycle_id, unit_id")
    return _rows(plan, "SELECT * FROM engineering_unit_assessments WHERE"
                       " objective_id = ? ORDER BY cycle_id, unit_id",
                 (objective_id,))


def sha_of_text(text):
    return _sha(text)
