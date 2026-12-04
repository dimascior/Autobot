"""Declared parts (PROP-36, approved as DEC-46; requirement D-TF-78).

A unit's work is often several independent items: operations, seeds, files
or questions. The Delegator declares them when it plans the unit
(``CREATE_NODE.parts``), so every later reader names the same items:
- the session's frozen contract lists exactly its unit's parts and asks for
  one mark per part in its result (``prompts.parts_contract``);
- the Taskforce staffs the unit with its parts named on the assignment;
- a consumer, and a review, are given a structured view of what each input
  declared, produced, accepted, retired, missed and replaced
  (``inputs_view``).

Identity. A part is ``pt_`` + digest(run, unit key, part name), so the same
unit's part keeps its identity through retries and revisions. A revision
that redefines a part records REDEFINED with the new definition's digest.
A part that another unit's part takes over (``replaces``) names its
successor, and the successor names its predecessor. Only a part that is no
longer active can be taken over: moving the parts of a live unit is a
support decision (PROP-35), which is deferred.

Durable state. ``work_parts`` holds each part's definition and its plan
status (ACTIVE, SUPERSEDED or RETIRED). ``work_part_events`` holds every
transition with the decision, reasoning, binding, sequence or assignment it
came from: DECLARED, REDEFINED, BOUND, ASSIGNED, DROPPED, SUPERSEDED,
TAKES_OVER, RETIRED. What a session produced and what authority accepted
are read from their own records (``part_marks`` over the accepted result),
never copied here.

Budget projection. A batch that plans contract units is admitted only when
the run's whole declared work graph fits the objective's budget.
``project_decomposition`` records the projection that justified the
admission, or the refusal with its numbers.

No schema version: the tables are created on first use, as the terminal
ledger's are (``terminals``), so older code opening the same database is
unaffected.
"""

import json
import re

from .proposals_util import canonical_json_digest

DDL = (
    """CREATE TABLE IF NOT EXISTS work_parts (
        part_id TEXT PRIMARY KEY,
        orchestration_id TEXT NOT NULL,
        objective_id TEXT,
        node_id TEXT NOT NULL,
        node_key TEXT NOT NULL,
        name TEXT NOT NULL,
        ordinal INTEGER NOT NULL,
        definition TEXT NOT NULL,
        definition_sha256 TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN
            ('ACTIVE','SUPERSEDED','RETIRED')),
        created_by_decision TEXT NOT NULL,
        created_by_reasoning TEXT,
        supersedes_part_id TEXT,
        superseded_by_part_id TEXT,
        created_utc TEXT NOT NULL,
        updated_utc TEXT NOT NULL)""",
    """CREATE INDEX IF NOT EXISTS idx_work_parts_node
        ON work_parts(node_id, ordinal)""",
    """CREATE TABLE IF NOT EXISTS work_part_events (
        event_id INTEGER PRIMARY KEY AUTOINCREMENT,
        part_id TEXT NOT NULL,
        event TEXT NOT NULL,
        decision_id TEXT,
        reasoning_digest TEXT,
        binding_id TEXT,
        sequence_id TEXT,
        assignment_id TEXT,
        detail TEXT,
        recorded_utc TEXT NOT NULL)""",
    """CREATE UNIQUE INDEX IF NOT EXISTS idx_work_part_events_once
        ON work_part_events(part_id, event, COALESCE(decision_id, ''),
                            COALESCE(binding_id, ''),
                            COALESCE(assignment_id, ''))""",
    """CREATE TABLE IF NOT EXISTS decomposition_projections (
        projection_id TEXT PRIMARY KEY,
        orchestration_id TEXT NOT NULL,
        objective_id TEXT,
        reasoning_digest TEXT,
        new_units TEXT NOT NULL,
        declared_parts INTEGER NOT NULL,
        need TEXT NOT NULL,
        headroom TEXT NOT NULL,
        verdict TEXT NOT NULL CHECK (verdict IN ('ADMITTED','REFUSED')),
        reason TEXT,
        recorded_utc TEXT NOT NULL)""",
)

# The line a session's final response carries for each declared part.
PART_MARK = "AUTOBOT_PART"
DONE = "DONE"
NOT_DONE = "NOT_DONE"
_MARK = re.compile(r"^[ \t>*`-]*%s[ \t]+(pt_[0-9a-f]{32})[ \t]+(%s|%s)"
                   r"(?:[ \t]*:[ \t]*(.*?))?[ \t`*]*$"
                   % (PART_MARK, NOT_DONE, DONE), re.MULTILINE)

MAX_PARTS = 24
MAX_TEXT = 600
_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
_TEXT_FIELDS = ("purpose", "expected_result", "acceptance", "scope")
_DEFINITION_FIELDS = _TEXT_FIELDS + ("depends_on", "order")
STATUSES = ("ACTIVE", "SUPERSEDED", "RETIRED")
VIEW_SCHEMA = "parts-view/v1"
# The staged name: the transport writes it as PARTS.md beside the inputs.
PARTS_FILE = "PARTS"
VIEW_DATA_START = "```json parts-view"
VIEW_DATA_END = "```"
_CONTRACT_UNIT = ("CREATE_NODE", "CREATE_WORKSTREAM")
_DONE_NODES = ("COMPLETED", "CANCELLED")


class PartsError(ValueError):
    """A declaration the plan cannot record as it stands."""


def _ensure(cur):
    for ddl in DDL:
        cur.execute(ddl)


def ensure(plan):
    """Create the tables (idempotent): readers call this before a query
    on a database no declaration has touched yet. Once per plan store."""
    if getattr(plan, "_work_parts_ready", False):
        return
    with plan.transaction() as cur:
        _ensure(cur)
    try:
        plan._work_parts_ready = True
    except AttributeError:
        pass


def part_id(orchestration_id, node_key, name):
    """A part's identity: the same unit's part keeps it through retries
    and revisions."""
    return "pt_" + canonical_json_digest(
        {"run": orchestration_id, "unit": node_key, "part": name})[:32]


# ------------------------------------------------------------ validation

def validate_parts(raw):
    """``(parts, None)``, the declared parts in canonical form and
    declaration order, or ``(None, reason)``. A part is an object with a
    ``name`` (a short lowercase key unique in the unit) and optionally
    ``purpose``, ``expected_result``, ``acceptance``, ``scope``,
    ``depends_on`` (other parts of the same unit), ``order`` and
    ``replaces`` ("<unit key>/<part name>"). A bare string is a name."""
    if raw is None:
        return [], None
    if not isinstance(raw, list):
        return None, "parts must be a list of objects"
    if len(raw) > MAX_PARTS:
        return None, "at most %d parts may be declared" % MAX_PARTS
    out, names = [], set()
    for i, item in enumerate(raw, 1):
        if isinstance(item, str):
            item = {"name": item}
        if not isinstance(item, dict):
            return None, "part %d is not an object" % i
        name = item.get("name")
        name = name.strip() if isinstance(name, str) else name
        if not isinstance(name, str) or not _NAME.match(name):
            return None, ("part %d: name must be a short lowercase key"
                          " ([a-z0-9_-], at most 48 characters)" % i)
        if name in names:
            return None, "part %r is declared twice" % name
        names.add(name)
        part = {"name": name}
        for field in _TEXT_FIELDS:
            value = item.get(field)
            if value is None or value == "" or value == []:
                continue
            if field == "scope" and isinstance(value, list):
                value = "; ".join(str(v) for v in value)
            if not isinstance(value, str):
                return None, "part %r: %s must be text" % (name, field)
            value = " ".join(value.split())
            if len(value) > MAX_TEXT:
                return None, ("part %r: %s is longer than %d characters"
                              % (name, field, MAX_TEXT))
            part[field] = value
        deps = item.get("depends_on") or []
        if isinstance(deps, str):
            deps = [deps]
        if not isinstance(deps, list) or \
                not all(isinstance(d, str) for d in deps):
            return None, ("part %r: depends_on must be a list of part names"
                          % name)
        part["depends_on"] = sorted(set(d.strip() for d in deps))
        order = item.get("order")
        if order is not None:
            if isinstance(order, bool) or not isinstance(order, int) or \
                    order < 0:
                return None, ("part %r: order must be a non-negative"
                              " integer" % name)
            part["order"] = order
        replaces = item.get("replaces")
        if replaces not in (None, ""):
            if not isinstance(replaces, str) or replaces.count("/") != 1 \
                    or not all(s.strip() for s in replaces.split("/")):
                return None, ('part %r: replaces must be "<unit key>/<part'
                              ' name>"' % name)
            part["replaces"] = "/".join(s.strip()
                                        for s in replaces.split("/"))
        out.append(part)
    for part in out:
        if part["name"] in part["depends_on"]:
            return None, "part %r depends on itself" % part["name"]
        unknown = [d for d in part["depends_on"] if d not in names]
        if unknown:
            return None, ("part %r depends on parts the unit does not"
                          " declare: %s" % (part["name"],
                                            ", ".join(unknown)))
    if _cyclic(out):
        return None, "the parts' dependencies form a cycle"
    return out, None


def _cyclic(parts):
    graph = {p["name"]: p["depends_on"] for p in parts}
    state = {}

    def visit(name):
        if state.get(name) == 1:
            return True
        if state.get(name) == 2:
            return False
        state[name] = 1
        if any(visit(dep) for dep in graph.get(name, ())):
            return True
        state[name] = 2
        return False

    return any(visit(name) for name in graph)


def definition(part):
    """What a part is, without its name or takeover reference: the text
    its definition digest covers."""
    return {k: part[k] for k in _DEFINITION_FIELDS if k in part}


def _digest(value):
    return "sha256:" + canonical_json_digest(value)


def check_takeovers(plan, orchestration_id, parts):
    """The reason a declaration's ``replaces`` cannot be honored, or None.
    Only a part that is no longer active may be taken over."""
    ensure(plan)
    for part in parts:
        ref = part.get("replaces")
        if not ref:
            continue
        unit_key, name = ref.split("/", 1)
        row = plan.conn.execute(
            "SELECT status, superseded_by_part_id FROM work_parts"
            " WHERE part_id = ?",
            (part_id(orchestration_id, unit_key, name),)).fetchone()
        if row is None:
            return "part %r replaces %s, which this run does not declare" % (
                part["name"], ref)
        if row["status"] == "ACTIVE":
            return ("part %r replaces %s, which is still active: moving a"
                    " live unit's parts is a support decision (PROP-35),"
                    " deferred" % (part["name"], ref))
    return None


# ------------------------------------------------------------ recording

def _event(cur, pid, event, now, decision_id=None, reasoning=None,
           binding_id=None, sequence_id=None, assignment_id=None,
           detail=None):
    cur.execute(
        "INSERT OR IGNORE INTO work_part_events (part_id, event,"
        " decision_id, reasoning_digest, binding_id, sequence_id,"
        " assignment_id, detail, recorded_utc)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (pid, event, decision_id, reasoning, binding_id, sequence_id,
         assignment_id,
         json.dumps(detail, sort_keys=True) if detail is not None else None,
         now))


def declare(cur, node, parts, decision_id, now, reasoning=None,
            objective_id=None):
    """Record ``node``'s declared parts, as its creating (or revising)
    decision states them. Returns the part ids in declaration order.
    Idempotent: the same decision applied again records nothing new."""
    _ensure(cur)
    run, key = node["orchestration_id"], node["node_key"]
    ids = []
    for ordinal, part in enumerate(parts, 1):
        pid = part_id(run, key, part["name"])
        body = definition(part)
        digest = _digest(body)
        row = cur.execute("SELECT * FROM work_parts WHERE part_id = ?",
                          (pid,)).fetchone()
        if row is None:
            cur.execute(
                "INSERT INTO work_parts (part_id, orchestration_id,"
                " objective_id, node_id, node_key, name, ordinal,"
                " definition, definition_sha256, status,"
                " created_by_decision, created_by_reasoning, created_utc,"
                " updated_utc) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'ACTIVE',"
                " ?, ?, ?, ?)",
                (pid, run, objective_id, node["node_id"], key, part["name"],
                 ordinal, json.dumps(body, sort_keys=True), digest,
                 decision_id, reasoning, now, now))
            _event(cur, pid, "DECLARED", now, decision_id=decision_id,
                   reasoning=reasoning,
                   detail={"definition_sha256": digest, "ordinal": ordinal})
        else:
            row = dict(row)
            if (row["definition_sha256"], row["ordinal"], row["status"]) \
                    != (digest, ordinal, "ACTIVE"):
                cur.execute(
                    "UPDATE work_parts SET definition = ?,"
                    " definition_sha256 = ?, ordinal = ?, status = 'ACTIVE',"
                    " updated_utc = ? WHERE part_id = ?",
                    (json.dumps(body, sort_keys=True), digest, ordinal, now,
                     pid))
                _event(cur, pid, "REDEFINED", now, decision_id=decision_id,
                       reasoning=reasoning,
                       detail={"definition_sha256": digest,
                               "previous_sha256": row["definition_sha256"],
                               "ordinal": ordinal})
        if part.get("replaces"):
            _take_over(cur, run, pid, part["replaces"], decision_id, now)
        ids.append(pid)
    return ids


def _take_over(cur, run, successor, ref, decision_id, now):
    unit_key, name = ref.split("/", 1)
    predecessor = part_id(run, unit_key, name)
    row = cur.execute("SELECT * FROM work_parts WHERE part_id = ?",
                      (predecessor,)).fetchone()
    if row is None or predecessor == successor:
        raise PartsError("%s names no other part of this run" % ref)
    if row["status"] == "ACTIVE":
        raise PartsError("%s is still active (PROP-35 is deferred)" % ref)
    cur.execute("UPDATE work_parts SET supersedes_part_id = ?"
                " WHERE part_id = ?", (predecessor, successor))
    cur.execute("UPDATE work_parts SET superseded_by_part_id = ?,"
                " updated_utc = ? WHERE part_id = ?",
                (successor, now, predecessor))
    _event(cur, predecessor, "SUPERSEDED", now, decision_id=decision_id,
           detail={"successor": successor})
    _event(cur, successor, "TAKES_OVER", now, decision_id=decision_id,
           detail={"predecessor": predecessor,
                   "predecessor_status": row["status"]})


def revise(cur, node, parts, decision_id, now):
    """A REVISE_UNIT that restates the unit's parts: the parts it names
    keep their identity (redefined where their text changed), and the
    active parts it leaves out are dropped, each with the decision."""
    keep = set(declare(cur, node, parts, decision_id, now))
    for row in cur.execute(
            "SELECT part_id FROM work_parts WHERE node_id = ? AND"
            " status = 'ACTIVE'", (node["node_id"],)).fetchall():
        if row["part_id"] in keep:
            continue
        cur.execute("UPDATE work_parts SET status = 'SUPERSEDED',"
                    " updated_utc = ? WHERE part_id = ?",
                    (now, row["part_id"]))
        _event(cur, row["part_id"], "DROPPED", now, decision_id=decision_id,
               detail={"by": "REVISE_UNIT"})
    return sorted(keep)


def retire(cur, node_id, now, decision_id=None):
    """The unit was retired: its active parts are retired with it."""
    _ensure(cur)
    retired = []
    for row in cur.execute(
            "SELECT part_id FROM work_parts WHERE node_id = ? AND"
            " status = 'ACTIVE'", (node_id,)).fetchall():
        cur.execute("UPDATE work_parts SET status = 'RETIRED',"
                    " updated_utc = ? WHERE part_id = ?",
                    (now, row["part_id"]))
        _event(cur, row["part_id"], "RETIRED", now, decision_id=decision_id)
        retired.append(row["part_id"])
    return retired


def record_binding(cur, node_id, binding, now):
    """The unit was admitted: its active parts are bound to the
    binding's sequence."""
    _ensure(cur)
    for row in cur.execute(
            "SELECT part_id FROM work_parts WHERE node_id = ? AND"
            " status = 'ACTIVE'", (node_id,)).fetchall():
        _event(cur, row["part_id"], "BOUND", now,
               binding_id=binding.get("binding_id"),
               sequence_id=binding.get("sequence_id"),
               detail={"binding_ordinal": binding.get("binding_ordinal"),
                       "record_hash": binding.get("record_hash")})


def record_assignment(cur, node_id, assignment, now):
    """The Taskforce staffed the unit: its active parts are named on the
    assignment."""
    _ensure(cur)
    for row in cur.execute(
            "SELECT part_id FROM work_parts WHERE node_id = ? AND"
            " status = 'ACTIVE'", (node_id,)).fetchall():
        _event(cur, row["part_id"], "ASSIGNED", now,
               assignment_id=assignment.get("assignment_id"),
               sequence_id=assignment.get("sequence_id"))


# -------------------------------------------------------------- reading

def node_parts(plan, node_id, active_only=True):
    """A unit's declared parts, in declaration order, each with its
    definition."""
    ensure(plan)
    sql = "SELECT * FROM work_parts WHERE node_id = ?"
    if active_only:
        sql += " AND status = 'ACTIVE'"
    out = []
    for row in plan.conn.execute(sql + " ORDER BY ordinal, part_id",
                                 (node_id,)).fetchall():
        row = dict(row)
        row["definition"] = json.loads(row["definition"])
        out.append(row)
    return out


def contract_parts(plan, node_id):
    """What the unit's contract states of its parts: identity, name and
    definition, in declaration order."""
    return [dict({"part_id": p["part_id"], "name": p["name"]},
                 **p["definition"]) for p in node_parts(plan, node_id)]


def events(plan, part_ids=None):
    """Every recorded transition, oldest first."""
    ensure(plan)
    rows = plan.conn.execute(
        "SELECT * FROM work_part_events ORDER BY event_id").fetchall()
    out = [dict(r) for r in rows]
    if part_ids is not None:
        wanted = set(part_ids)
        out = [e for e in out if e["part_id"] in wanted]
    return out


def part_marks(text):
    """``{part_id: {"mark": DONE|NOT_DONE, "reason": text}}`` from a
    result's AUTOBOT_PART lines; the last line for a part counts."""
    marks = {}
    for m in _MARK.finditer(text or ""):
        marks[m.group(1)] = {"mark": m.group(2),
                             "reason": (m.group(3) or "").strip()}
    return marks


def review_coverage(plan, node):
    """The review units whose REVIEW_OF edge names the unit, or a unit
    that consumes its result (a review of a synthesis covers what the
    synthesis consumed, I-14)."""
    subjects = {node["node_id"]}
    for edge in plan.edges_for_node(node["node_id"], "outbound"):
        if edge.get("status") != "CANCELLED" and \
                edge.get("dependency_kind") != "REVIEW_OF":
            subjects.add(edge["target_node_id"])
    out = []
    for subject in sorted(subjects):
        for edge in plan.edges_for_node(subject, "outbound"):
            if edge.get("dependency_kind") != "REVIEW_OF" or \
                    edge.get("status") == "CANCELLED":
                continue
            review = plan.orchestration_node(edge["target_node_id"]) or {}
            subject_node = plan.orchestration_node(subject) or {}
            out.append({"review": review.get("node_key"),
                        "review_status": review.get("status"),
                        "reviews": subject_node.get("node_key")})
    return sorted(out, key=lambda r: (r["review"] or "", r["reviews"] or ""))


def inputs_view(plan, inputs):
    """What became of the declared parts of each staged input: the
    structured view a consumer, and a review, are given. ``inputs`` are
    the staged accepted results (``name``, ``sequence_id``,
    ``content_sha256``, ``bytes``). An input whose unit declared no parts
    is left out; with none, the view is None."""
    ensure(plan)
    units = []
    for item in inputs:
        binding = plan.authority_binding_for_sequence(item["sequence_id"])
        if binding is None:
            continue
        node = plan.orchestration_node(binding["node_id"])
        if node is None:
            continue
        rows = node_parts(plan, node["node_id"], active_only=False)
        if not rows:
            continue
        data = item.get("bytes") or b""
        marks = part_marks(data.decode("utf-8", "replace")
                           if isinstance(data, bytes) else str(data))
        entries = []
        for row in rows:
            mark = marks.get(row["part_id"])
            produced = bool(mark) and mark["mark"] == DONE
            if row["status"] == "RETIRED":
                state = "RETIRED"
            elif row["status"] == "SUPERSEDED":
                state = "REPLACED" if row["superseded_by_part_id"] \
                    else "SUPERSEDED"
            elif produced:
                state = "ACCEPTED"
            else:
                state = "MISSING"
            entry = {"part_id": row["part_id"], "name": row["name"],
                     "state": state, "produced": produced,
                     "declared_by": row["created_by_decision"],
                     "definition_sha256": row["definition_sha256"]}
            if mark is not None:
                entry["mark"] = mark["mark"]
                if mark["reason"]:
                    entry["mark_reason"] = mark["reason"][:300]
            if row["supersedes_part_id"]:
                entry["takes_over"] = row["supersedes_part_id"]
            if row["superseded_by_part_id"]:
                entry["replaced_by"] = row["superseded_by_part_id"]
            entries.append(entry)
        units.append({
            "unit": node["node_key"], "node_id": node["node_id"],
            "input": item.get("name"), "sequence_id": item["sequence_id"],
            "attempt_id": item.get("attempt_id"),
            "content_sha256": item.get("content_sha256"),
            "declared": [e["part_id"] for e in entries],
            "produced": [e["part_id"] for e in entries if e["produced"]],
            "accepted": [e["part_id"] for e in entries
                         if e["state"] == "ACCEPTED"],
            "retired": [e["part_id"] for e in entries
                        if e["state"] == "RETIRED"],
            "missing": [e["part_id"] for e in entries
                        if e["state"] == "MISSING"],
            "replaced": [e["part_id"] for e in entries
                         if e["state"] == "REPLACED"],
            "parts": entries,
            "review_coverage": review_coverage(plan, node)})
    if not units:
        return None
    return {"schema": VIEW_SCHEMA, "units": units}


def render_view(view):
    """The view as the consumer reads it: one section per input unit."""
    lines = ["# Declared parts of your inputs", "",
             "Each input below was planned as declared parts. A part is"
             " ACCEPTED when the accepted result marks it done, MISSING"
             " when the accepted result does not, RETIRED with its unit,"
             " REPLACED when another part took it over, and SUPERSEDED when"
             " a revision dropped it. Say in your result which of your"
             " conclusions rest on which parts, and name what is missing."]
    for unit in view["units"]:
        lines += ["", "## %s (input file %s, %s)" % (
            unit["unit"], unit["input"], unit["content_sha256"])]
        for e in unit["parts"]:
            line = "- %s `%s`: %s" % (e["name"], e["part_id"], e["state"])
            if e.get("mark_reason"):
                line += " (%s)" % e["mark_reason"]
            if e.get("replaced_by"):
                line += ", replaced by `%s`" % e["replaced_by"]
            if e.get("takes_over"):
                line += ", takes over `%s`" % e["takes_over"]
            lines.append(line)
        coverage = ", ".join("%s (%s, reviews %s)" % (
            c["review"], c["review_status"], c["reviews"])
            for c in unit["review_coverage"]) or "no review yet"
        lines.append("Review coverage: %s." % coverage)
    lines += ["", "The same, as data:", VIEW_DATA_START,
              view_bytes(view).decode("utf-8").rstrip("\n"), VIEW_DATA_END]
    return ("\n".join(lines) + "\n").encode("utf-8")


def view_bytes(view):
    """The view as data: canonical JSON, so its digest is stable."""
    return (json.dumps(view, sort_keys=True, indent=1) + "\n").encode(
        "utf-8")


def view_from_file(data):
    """The view a staged PARTS.md carries as data, or None."""
    text = data.decode("utf-8", "replace") if isinstance(data, bytes) \
        else str(data)
    start = text.find(VIEW_DATA_START)
    if start < 0:
        return None
    body = text[start + len(VIEW_DATA_START):]
    end = body.rfind("\n" + VIEW_DATA_END)
    if end < 0:
        return None
    try:
        return json.loads(body[:end])
    except ValueError:
        return None


# --------------------------------------------------- budget projection

def _contract_decisions(batch, existing_keys):
    out = []
    for decision in batch:
        cls = decision.get("class")
        key = decision.get("node_key") or decision.get("workstream_key")
        if not key or key in existing_keys:
            continue
        if cls in _CONTRACT_UNIT and \
                decision.get("realization_kind") == "TASK_CONTRACT":
            out.append(decision)
        elif cls == "REQUEST_REVIEW":
            out.append(decision)
    return out


def _attempted(ro, sequence_id):
    if ro is None or not sequence_id:
        return False
    row = ro.execute("SELECT COUNT(*) FROM attempts WHERE sequence_id = ?",
                     (sequence_id,)).fetchone()
    return bool(row and row[0])


def project_decomposition(plan, ro, run, batch, now, reasoning=None):
    """The projection a batch that plans contract units is admitted on:
    every contract unit of the run still to be admitted, and every one
    still to be attempted, against the objective's remaining contracts and
    attempts. Recorded either way; None when the batch plans no contract
    unit."""
    nodes = plan.orchestration_nodes(run["orchestration_id"])
    existing = {n["node_key"] for n in nodes}
    new = _contract_decisions(batch, existing)
    if not new:
        return None
    unadmitted = unattempted = 0
    # Work order 7 (phase 7): research units are counted against the
    # research budget, not the engineering budget this projection guards.
    from .research_fabric import research_node_ids
    research = research_node_ids(plan)
    for node in nodes:
        if node.get("realization_kind") != "TASK_CONTRACT" or \
                node.get("status") in _DONE_NODES or \
                node["node_id"] in research:
            continue
        binding = plan.authority_binding_for_node(node["node_id"])
        if binding is None:
            unadmitted += 1
        elif not _attempted(ro, binding.get("sequence_id")):
            unattempted += 1
    declared = sum(len(d.get("parts") or []) for d in new)
    need = {"contracts": len(new) + unadmitted,
            "attempts": len(new) + unadmitted + unattempted}
    objective_id = run.get("objective_id")
    headroom = {dim: plan.budget_headroom(objective_id, dim)
                for dim in ("contracts", "attempts")}
    over = [dim for dim in ("contracts", "attempts")
            if need[dim] > headroom[dim]]
    verdict = "REFUSED" if over else "ADMITTED"
    reason = None
    if over:
        reason = "; ".join(
            "the plan needs %d %s and %d remain" % (need[d], d, headroom[d])
            for d in over)
    keys = sorted(d.get("node_key") or d.get("workstream_key") for d in new)
    # The identity leaves out the reasoning: the same plan on the same
    # budget is the same projection, so a plan proposed again after its
    # refusal records nothing new and asks the Delegator nothing new (I-9).
    projection = {
        "projection_id": "pj_" + canonical_json_digest({
            "run": run["orchestration_id"], "units": keys, "need": need,
            "headroom": headroom})[:32],
        "orchestration_id": run["orchestration_id"],
        "objective_id": objective_id, "reasoning_digest": reasoning,
        "new_units": keys, "declared_parts": declared, "need": need,
        "headroom": headroom, "verdict": verdict, "reason": reason}
    with plan.transaction() as cur:
        _ensure(cur)
        cur.execute(
            "INSERT OR IGNORE INTO decomposition_projections"
            " (projection_id, orchestration_id, objective_id,"
            " reasoning_digest, new_units, declared_parts, need, headroom,"
            " verdict, reason, recorded_utc)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (projection["projection_id"], run["orchestration_id"],
             objective_id, reasoning, json.dumps(keys), declared,
             json.dumps(need, sort_keys=True),
             json.dumps(headroom, sort_keys=True), verdict, reason, now))
    return projection


def projections(plan, orchestration_id):
    """A run's recorded projections, oldest first."""
    ensure(plan)
    out = []
    for row in plan.conn.execute(
            "SELECT * FROM decomposition_projections WHERE"
            " orchestration_id = ? ORDER BY recorded_utc, projection_id",
            (orchestration_id,)).fetchall():
        row = dict(row)
        for field in ("new_units", "need", "headroom"):
            row[field] = json.loads(row[field])
        out.append(row)
    return out
