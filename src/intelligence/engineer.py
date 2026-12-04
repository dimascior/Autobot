"""The Engineer service: snapshot -> reasoning -> typed proposals
-> compiled candidates -> Registry admission -> recorded outcomes.

The Engineer is Autobot's technical problem-solving intelligence: it
investigates problems, develops solutions, weighs tradeoffs and
determines the technical work a solution requires. When realizing a
solution needs coordinated work, the Engineer assumes the PROJECT MANAGER
role for that project: it opens the project, lays out its workstreams and
their dependencies, and composes a temporary team — retained Taskforce
members (it asks the Taskforce for a capability; the Taskforce resolves a
member) and outside specialists (it selects them explicitly, for this
project). Both roles speak through the same seam and the same typed
proposals; ``proposals.ACTING_AS`` says which role each class belongs to.

Three things stay separate throughout:

    the WORK        a TaskContractRecord: frozen, and independent of
                    provider, model and specialist identity
    the PROJECT     temporary: workstreams, project assignments, a team
                    that is dissolved when the project closes
    the TASKFORCE   persistent: membership and retained seats, earned only
                    through an explicit, evidence-backed retention decision

The service owns the CYCLE MECHANICS (cap-13 batch proposal, inside the
delegation you granted) and the PRINCIPAL HANDOFF: the planner authors
draft content (cap-07), this deterministic service submits it as the
authority service boundary (``SUBMITTING_PRINCIPAL``), and the Registry
alone freezes (cap-08) — the registered forbidden edge planner->registry
never exists. The REASONING lives behind the ``EngineerPolicy`` seam,
which receives a ``PlanningView`` — plain data, no database handle, no
Registry, no Sequencer — and returns typed proposals. Deterministic rule
policies drive the tests; the production policy
(``policy.ReasoningEngineerPolicy``) reasons with a model behind the same
seam. The policy CANNOT mutate authority even in error: everything it
touches is a value object.

What the Engineer decides, and what it does not. It determines what
engineering work exists and why, how it decomposes, what capability each
piece needs, what depends on what and which findings need follow-up. As
Project Manager it decides who is on the project — a capability request
the Taskforce satisfies with a retained member, or an outside specialist
it names — and, as a workforce decision, whether a specialist's
demonstrated work earns it Taskforce membership. It never selects a
provider or a model (routing is resolved downstream of staffing), never
puts a specialist into a work requirement (staffing is not contract
identity), never certifies its own conclusions (the verifiers do), and
never mutates authority (the Registry and Sequencer do).

Reasoning is exactly-once per stimulus batch. The policy's proposals are
made durable BEFORE they are disposed (``cycle_reasoning``), keyed by the
identity of what woke the planner; a cycle interrupted after that point
is REPLAYED from the record instead of reasoned again, so a model-backed
policy cannot turn one stimulus into two different batches of work.

The budget. Every objective carries an engineering-work budget (cap-47:
the limits are yours): contracts created, attempts launched, outside
specialists sourced, repairs, retention decisions. Usage is derived from
durable rows; a proposal past a limit is recorded as refused with the
reason, and the planner is told.

Restart and idempotency: proposal identity is deterministic (the
candidate's contract_digest for contract classes), the proposal row is
durable BEFORE submission, and an interrupted submission reconciles on
the next cycle — a resubmission converges at the Registry as DUPLICATE
(obj-32) and the service binds the proposal to the live sequence it
finds for that contract_digest. The same durable state change never
yields a second proposal, because planning events are keyed by journal
seq and consumed exactly once.
"""

import json

from contract_library import compute_tiers
from contract_library.grammars import NAME_ID_RE

from . import query
from . import realization
from .compiler import compile_proposal, evidence_requirements_for
from .events import pump_authority_events
from .planstore import read_rows
from .prompts import SPECIALIST_PROMPT_INPUT, compose_specialist_prompt
from .proposals import (
    CONTRACT_CLASSES,
    SEAT_CLASSES,
    WORKFORCE_CLASSES,
    WORKSTREAM_KEY_RE,
    ProposalError,
    proposal_identity,
    validate_proposal,
)
from .proposals_util import canonical_json_digest
from .workforce import TaskforceSeatResolver

# The id of the standing project-manager staffing rule (``EngineerPolicy
# .staff``'s default), recorded in the provenance of every decision it
# makes.
STANDING_RULE_ID = "standing-outside-rule/v1"

# Sequence states in which a workstream is waiting to start an attempt —
# the only states in which a project assignment can be decided for it.
WAITING_TO_START = ("DECLARED", "BLOCKED", "READY")

# The note prefix of a proposal refused by the objective budget. Unlike a
# Registry rejection it is not final: once you raise the limit, the same
# engineering intent may be proposed again.
BUDGET_NOTE = "budget: "


# The principal handoff (CORR-15; the registered forbidden edge
# "planner -> registry: the Planner authors drafts; only the Registry
# freezes"). The planner AUTHORS the candidate's content — that is
# cap-07, and the frozen payload says so (authored_by: "planner") —
# but no Registry call ever executes as the planner principal: this
# DETERMINISTIC service submits the draft over the authority service
# boundary, the registered autobot_service -> registry edge
# ("authenticated freeze requests"), and the Registry alone decides
# admission and freeze (cap-08, which forbids the planner). Authorship
# and submission identity are therefore distinct in the ledger: the
# admission row's submitted_by is the service boundary, the record's
# authored_by is the planner.
SUBMITTING_PRINCIPAL = "autobot_service"


class PlanningBudget(Exception):
    """The policy exceeded the per-cycle proposal budget (runaway guard)."""


# The Coordinator decides, once per objective, which role realizes it, and
# its decision binds (DEC-4). An ORCHESTRATOR_ELEVATED objective is broken
# into units by the Orchestrator; a DIRECT one is a single unit the
# Taskforce executes. The Engineer's planning cycle plans neither: it plans
# ENGINEER_ELEVATED objectives and objectives no Coordinator decision
# covers (the Engineer-driven flow). It still takes part where it is asked
# (an engineering request, an ENGINEER_REASONING node) and keeps the
# Taskforce's organization-wide stewardship (PROP-5).
ROUTED_AWAY_FROM_ENGINEER = frozenset(("DIRECT", "ORCHESTRATOR_ELEVATED"))

# The parts of the project_state() snapshot that list work. Everything
# else in it (the journal identity, the sequencer lease) is kept whole.
_SCOPED_AUTHORITY_KEYS = (
    "sequences", "sequences_by_state", "released_edges", "attempts",
    "live_attempts", "work_eligibility", "obligations", "permits")


def _scope_authority(authority, sequences, attempts):
    """The authority snapshot without the work of objectives the Engineer
    does not plan: every id and row tied to one of ``sequences``, or to
    one of their ``attempts``, is left out, so that work is neither shown
    as the Engineer's nor mistaken for orphaned work of its own. The
    journal identity the cycle reasons over is unchanged."""
    if not sequences and not attempts:
        return authority

    def keep(item):
        if isinstance(item, str):
            return item not in sequences and item not in attempts
        if isinstance(item, dict):
            return (item.get("sequence_id") not in sequences
                    and item.get("predecessor_sequence_id") not in sequences
                    and item.get("attempt_id") not in attempts)
        return True

    def scoped(value):
        if isinstance(value, list):
            return [item for item in value if keep(item)]
        if isinstance(value, dict):
            return {key: scoped(inner) for key, inner in value.items()}
        return value

    out = dict(authority)
    for key in _SCOPED_AUTHORITY_KEYS:
        if key in out:
            out[key] = scoped(out[key])
    return out


def _about_routed_work(event, routed, sequences, attempts):
    """Whether one workforce event is news of work the Engineer does not
    plan: its subject is that work (one of its sequences or attempts, or
    the routed objective itself), or its facts name the sequence or the
    objective it concerns (an assignment, a demonstration, a budget)."""
    subject = event.get("subject_id")
    if subject in routed or subject in sequences or subject in attempts:
        return True
    facts = event.get("facts")
    if isinstance(facts, str):
        try:
            facts = json.loads(facts)
        except ValueError:
            facts = None
    if not isinstance(facts, dict):
        return False
    return (facts.get("sequence_id") in sequences
            or facts.get("objective_id") in routed)


class PlanningView:
    """Everything the Engineer reasons over, as plain data.

    ``authority`` is the project_state() snapshot (authoritative state);
    ``evidence`` holds content-address references only; ``reasoning`` is
    the plan store's own state. The three information classes stay
    separate here by construction.

    ``taskforce`` is the persistent organization (members, retained seats
    and their availability, inactive seats, the outside specialists a
    project may draw on, available retained capabilities, active
    assignments, recent demonstrations, the specialists whose verified
    work awaits a retention decision); ``workforce_events`` are the
    workforce changes that woke this cycle; ``budget`` is each
    objective's engineering-work budget and usage; ``engineering`` is the
    per-objective artifact projection (workstreams, dependencies,
    accepted results, failed assertions, open questions, decisions
    taken). ``projects`` is the Engineer's project
    state, per objective: the current project and its solution, its
    workstreams and their dependencies, the project assignments and the
    temporary team, and the workstreams that wait for a staffing
    decision (with the outside specialists that could be selected). All
    of it is plain data built by the query layer — the policy still holds
    no handle of any kind."""

    def __init__(self, authority, snapshot, events, findings, objectives,
                 open_proposals, workstreams, taskforce=None,
                 workforce_events=None, budget=None, engineering=None,
                 projects=None):
        self.authority = authority
        self.snapshot = snapshot
        self.events = events
        self.findings = findings
        self.objectives = objectives
        self.open_proposals = open_proposals
        self.workstreams = workstreams
        self.taskforce = taskforce or {}
        self.workforce_events = list(workforce_events or [])
        self.budget = budget or {}
        self.engineering = engineering or {}
        self.projects = projects or {}


def standing_staffing_rule(view, proposals=()):
    """The standing project-manager staffing rule.

    For every workstream the Taskforce cannot staff from a retained seat
    (``PlanningView.projects[...]["needs_staffing"]``) it selects the first
    ELIGIBLE outside specialist in catalog order, free ones first, and
    returns that selection as an explicit ASSIGN_SPECIALIST proposal. It
    is a Project Manager decision like any other — typed, recorded, bound
    by the same constraints (a review stays independent of its subject) —
    made by a declared rule instead of by reasoning. Deterministic
    policies and the operator's single-task command use it; a reasoning
    policy selects for itself.

    A workstream the batch already staffs is left alone."""
    decided = set()
    for proposal in proposals or ():
        if proposal.get("class") in SEAT_CLASSES \
                and proposal.get("staffing"):
            decided.add(proposal.get("sequence_id"))
    out = []
    chosen = {}
    for objective_id in sorted(view.projects):
        project = view.projects[objective_id] or {}
        for need in project.get("needs_staffing", []):
            if need["sequence_id"] in decided:
                continue
            candidates = sorted(
                (c for c in need["outside_candidates"] if c["eligible"]),
                key=lambda c: (c["busy"] + chosen.get(c["specialist_id"],
                                                      0), c["position"]))
            if not candidates:
                continue  # nobody may be selected: the work waits, visibly
            pick = candidates[0]
            chosen[pick["specialist_id"]] = chosen.get(
                pick["specialist_id"], 0) + 1
            out.append({
                "class": "ASSIGN_SPECIALIST",
                "objective_id": objective_id,
                "rationale": "standing project-manager rule: no retained"
                             " Taskforce seat can take %s/%s (%s); the"
                             " first eligible outside specialist in"
                             " catalog order is selected for this project"
                             % (need["capability"], need["role"],
                                need["cause"]),
                "sequence_id": need["sequence_id"],
                "capability": need["capability"],
                "attempt_ordinal": need["attempt_ordinal"],
                "staffing": {"mode": "outside_specialist",
                             "specialist_id": pick["specialist_id"]},
                "snapshot": {"entries": view.snapshot["entries"],
                             "head_hash": view.snapshot["head_hash"]},
                "provenance": {"findings": [], "events": [],
                               "workforce": {"rule": STANDING_RULE_ID}},
            })
    return out


# The Engineer block (DEC-3): the Orchestrator delegates each unit of work
# and the Engineer answers it with one assessment of this shape, whose
# guidance is what the unit's session is seeded with (I-2).
ASSESSMENT_SHAPE = "research-assessment/v1"
ASSESSMENT_VERDICTS = ("READY", "NEEDS_OPERATOR", "INFEASIBLE")
ASSESSMENT_ESCALATIONS = ("none", "high_context", "deep_reasoning")
STANDING_ASSESSMENT_RULE_ID = "standing-assessment-rule/v1"
# Execution identities an assessment never names (D-TF-19, D-TF-22).
_ASSESSMENT_FORBIDDEN_KEYS = ("provider", "model", "route", "specialist",
                              "specialist_id", "specialist_handle", "handle")
_ASSESSMENT_FIELDS = ("guidance", "sources", "expected_commands",
                      "deliverables", "acceptance", "risks",
                      "operator_action", "reason")


def validate_assessment(raw, unit_ids):
    """One ``research-assessment/v1`` answer, normalized: ``(assessment,
    None)``, or ``(None, problem)`` saying what makes it unusable."""
    if not isinstance(raw, dict):
        return None, "an assessment is not an object"
    node_id = raw.get("node_id")
    if node_id not in unit_ids:
        return None, "an assessment names unknown unit %r" % (node_id,)
    verdict = raw.get("verdict")
    if verdict not in ASSESSMENT_VERDICTS:
        return None, ("unit %s: verdict must be one of %s"
                      % (node_id, ", ".join(ASSESSMENT_VERDICTS)))
    guidance = raw.get("guidance")
    if verdict == "READY" and not (
            isinstance(guidance, str) and guidance.strip()):
        return None, ("unit %s: a READY assessment carries the guidance"
                      " its session is seeded with" % node_id)
    escalation = raw.get("escalation") or "none"
    if escalation not in ASSESSMENT_ESCALATIONS:
        return None, ("unit %s: escalation must be one of %s"
                      % (node_id, ", ".join(ASSESSMENT_ESCALATIONS)))
    named = [key for key in _ASSESSMENT_FORBIDDEN_KEYS if raw.get(key)]
    if named:
        return None, ("unit %s names %s: an assessment names no provider,"
                      " model, specialist or route"
                      % (node_id, ", ".join(named)))
    out = {"node_id": node_id, "verdict": verdict}
    for key in _ASSESSMENT_FIELDS:
        if raw.get(key) not in (None, "", []):
            out[key] = raw[key]
    if escalation != "none":
        out["escalation"] = escalation
    return out, None


def standing_assessment_rule(view):
    """The standing assessment rule: a policy that does not reason about
    delegated units (the deterministic policies of the test suites)
    accepts each unit as instructed. Its guidance is the unit's own
    instruction, else the objective the unit serves; a unit with neither
    cannot be assessed and is INFEASIBLE. A reasoning policy assesses for
    itself."""
    out = []
    objective = (view.get("objective") or "").strip()
    for unit in view.get("units", []):
        guidance = (unit.get("instruction") or "").strip() or objective
        if guidance:
            out.append({"node_id": unit["node_id"], "verdict": "READY",
                        "guidance": guidance,
                        "rule": STANDING_ASSESSMENT_RULE_ID})
        else:
            out.append({"node_id": unit["node_id"],
                        "verdict": "INFEASIBLE",
                        "reason": "the unit states no instruction",
                        "rule": STANDING_ASSESSMENT_RULE_ID})
    return out


# The governed read-only rules (design §7), as an engineering request
# states them to the Engineer for a research unit.
GOVERNED_READ_ONLY_CONSTRAINTS = (
    "read-only: change nothing in the repository and create no file in it",
    "every command runs in the session's own shell and passes the Helios"
    " command gate; the gate file a refusal describes is the only file"
    " the session writes",
    "read through commands that only read, the unit's inputs included;"
    " no interpreter on inline code",
    "one session doing its own task, with no sub-agents",
    "this machine's files and the session's shell only",
    "where the unit names it, this machine's CODEAPI terminal bridge:"
    " gated Invoke-RestMethod requests from the session's shell to"
    " 127.0.0.1 reach a visible terminal, the one lent to the session"
    " (named in .autobot/inputs/TERMINAL.md in its working directory) when"
    " that one is at its prompt, else one of its own; there it runs the"
    " unit's read-only commands one per write and leaves the terminal"
    " open at its prompt when done",
    "the session starts in a working directory of its own, made at launch;"
    " the files it is given are under .autobot/inputs there and are named"
    " by that relative path; a file longer than one tool output shows is"
    " also there in parts (<name>.part1.md onward, named in"
    " .autobot/inputs/README.md), read in order",
    "cite what is relied on as path:line and say what could not be"
    " determined",
    "report findings, and claims that cite the sources they rest on",
)


def assessment_request(node, inputs=None, retired=None):
    """The engineering request for one contract unit (PROP-2), derived
    from the unit alone: the same unit with the same instruction always
    names the same request, so filing it again files nothing new.
    ``retired`` names the inputs a retirement took from the unit (DEC-18):
    the request then covers them, so the Engineer re-assesses the unit
    without them; with none, the identity is the unit's alone."""
    question = (node.get("description") or "").strip()
    identity = {"node": node["node_id"], "run": node.get("orchestration_id"),
                "shape": ASSESSMENT_SHAPE, "question": question}
    if retired:
        identity["retired_inputs"] = sorted(retired)
    request_id = "er_" + canonical_json_digest(identity)[:32]
    scope = node.get("resource_scope")
    return {
        "request_id": request_id,
        "node_id": node["node_id"],
        "orchestration_id": node.get("orchestration_id"),
        "question": question,
        "accepted_inputs": list(inputs) if inputs else None,
        "constraints": list(GOVERNED_READ_ONLY_CONSTRAINTS)
        if node.get("work_profile") == "RESEARCH" else None,
        "resource_context": json.dumps(scope, sort_keys=True)
        if scope else None,
        "required_decision_shape": ASSESSMENT_SHAPE,
    }


def file_assessment_request(plan, cur, request, now):
    """Durably file one unit's engineering request (idempotent)."""
    plan.create_engineering_binding(
        cur, request["request_id"], request["node_id"],
        request["orchestration_id"], request["question"], now,
        accepted_inputs=request["accepted_inputs"],
        constraints=request["constraints"],
        resource_context=request["resource_context"],
        required_decision_shape=request["required_decision_shape"])


def unit_request(plan, node):
    """The engineering request a unit has now: its inputs as its live edges
    name them, and the inputs a retirement took from it (DEC-18). Every
    reader of a unit's assessment goes through this, so filing,
    admission and the Delegator's view name the same request."""
    from .outcomes import retired_inputs
    return assessment_request(node, unit_inputs(plan, node),
                              retired=retired_inputs(plan, node))


def unit_inputs(plan, node):
    """The units this one consumes, from its inbound edges: what the
    Engineer is told each will deliver. An edge a retirement cancelled
    delivers nothing and is left out."""
    out = []
    for edge in plan.edges_for_node(node["node_id"], direction="inbound"):
        if edge.get("status") == "CANCELLED":
            continue
        source = plan.orchestration_node(edge["source_node_id"]) or {}
        out.append({"node_id": edge["source_node_id"],
                    "node_key": source.get("node_key"),
                    "title": source.get("title"),
                    "delivers": (source.get("description") or "")[:600],
                    "dependency_kind": edge.get("dependency_kind")})
    return sorted(out, key=lambda i: (i["node_key"] or "", i["node_id"]))


def assessment_view(objective_text, orchestration_id, units,
                    repository=None):
    """What the Engineer is shown for one batch (design §6): the
    objective as context, each unit's request, and the repository. Never
    the planning view, and no provider, model, specialist or route.
    ``units`` is ``[(node, request, inputs)]``."""
    if repository is not None and not isinstance(
            repository, (str, dict, list)):
        repository = str(repository)
    return {
        "shape": ASSESSMENT_SHAPE,
        "objective": objective_text,
        "orchestration_id": orchestration_id,
        "repository": repository,
        "units": [{
            "node_id": node["node_id"],
            "node_key": node.get("node_key"),
            "title": node.get("title"),
            "instruction": request["question"],
            "work_profile": node.get("work_profile"),
            "capability": node.get("capability"),
            "organizational_role": node.get("organizational_role"),
            "resource_scope": node.get("resource_scope"),
            "inputs": list(inputs or []),
            "constraints": request["constraints"] or [],
        } for node, request, inputs in units],
    }


def adopted_verdict(binding):
    """The adopted assessment's route metadata (verdict, note, address),
    or None while the unit awaits its assessment."""
    if not binding or not binding.get("adopted_utc"):
        return None
    try:
        meta = json.loads(binding.get("route_metadata") or "{}")
    except ValueError:
        meta = {}
    return meta if isinstance(meta, dict) else {}


class EngineerPolicy:
    """The reasoning seam. Implementations return typed proposals for one
    PlanningView; they hold no authority handles.

    The methods mirror the Engineer's roles. ``plan`` is the whole answer
    of a reasoning policy — technical work and project-management
    decisions alike. ``staff`` is where a policy that does not reason
    about staffing gets its Project Manager decisions from: by default the
    standing rule. ``assess`` is the Engineer block: the units the
    Orchestrator delegated, each answered with one assessment whose
    guidance seeds its session; by default the standing assessment rule."""

    def plan(self, view):
        raise NotImplementedError

    def staff(self, view, proposals=()):
        return standing_staffing_rule(view, proposals)

    def assess(self, view):
        return standing_assessment_rule(view)

    def diagnose(self, view):
        """The Engineer's diagnosis of engineering problems (DEC-30); by
        default the standing diagnosis rule."""
        from .problems import standing_diagnosis_rule
        return standing_diagnosis_rule(view)

    def steward(self, view):
        """The Engineer's stewardship of the Taskforce for orchestrated
        work (DEC-22): RETAIN_SPECIALIST and RELEASE_SPECIALIST decisions;
        by default none (a policy that does not reason retains nobody)."""
        from .stewardship import standing_stewardship_rule
        return standing_stewardship_rule(view)


# The name this seam carried before the organizational model was aligned
# (the Engineer was called the Chief Engineer). Kept for existing callers.
ChiefEngineerPolicy = EngineerPolicy


def _workstreams(authority):
    obligations = authority["obligations"]
    return {
        "ready": list(obligations["ready_work"]),
        "blocked": list(obligations["blocked_work"]),
        "halted": list(obligations["halted_sequences"]),
        "verification_queue": [e["attempt_id"] for e in
                               obligations["awaiting_verification"]],
        "finalization_queue": list(
            obligations["verified_awaiting_finalization"]),
        "acceptance_queue": list(
            obligations["committed_awaiting_acceptance"]),
        "release_queue": list(obligations["accepted_awaiting_release"]),
        "completed": list(obligations["completed"]),
        "released": list(obligations["dependencies_released"]),
        "in_doubt": list(obligations["intents_in_doubt"]),
        "queued_admissions": list(obligations["queued_admissions"]),
    }


class EngineerService:
    # PROP-42 (I-48): the configured [mail] settings, set by the driver when
    # the launch configures mail. An objective's first frozen contract fixes
    # them; every contract frozen while they are on carries the mail clause.
    mail_settings = None

    def __init__(self, plan, registry, environment, clock, policy,
                 max_proposals_per_cycle=16, store=None, roster=None,
                 repository_context=None, evidence=None):
        """``store`` (the content store) turns on prompt freezing: every
        contract this service submits declares its composed specialist
        prompt as a specification input. ``roster`` is the Taskforce
        roster the workforce view is read from and workforce decisions
        are applied to; without one the Engineer sees no workforce and may
        make no staffing or workforce decision. ``evidence`` is the
        content store as a READ source for the view: with it, a failed
        attempt carries what the provider itself reported."""
        self.plan = plan
        self.registry = registry
        self.environment = environment
        self.clock = clock
        self.policy = policy
        self.max_proposals_per_cycle = max_proposals_per_cycle
        self.store = store
        self.evidence = evidence if evidence is not None else store
        self.roster = roster
        # Read-only over the roster: used to CHECK a Project Manager's
        # explicit selection, never to make one.
        self.resolver = TaskforceSeatResolver(roster) if roster else None
        self.repository_context = repository_context

    # ------------------------------------------------------------- cycle

    def _planning_scope(self, ro_conn, objectives):
        """Split the active objectives by who plans them (DEC-4) and name
        the work that realizes the ones the Engineer does not plan.

        Returns ``(planned, routed_ids, sequences, attempts)``: the
        objectives this planning cycle owns, the ids of those the
        Coordinator routed to another role, and the sequences and attempts
        of their work (from the proposals that admitted it and the
        orchestration authority bindings of their runs)."""
        decisions_for = getattr(self.plan, "coordinator_decisions_for", None)
        # OBJECTIVE_REALIZATION_BOUND: an objective the Coordinator holds
        # (it declares no realization it can route) is planned by nobody.
        from .realization import held_objectives
        held = held_objectives(self.plan) if hasattr(self.plan, "conn") \
            else set()
        planned, routed = [], []
        for objective in objectives:
            decisions = decisions_for(objective["objective_id"]) \
                if decisions_for is not None else []
            mode = decisions[-1]["elevation_mode"] if decisions else None
            if mode in ROUTED_AWAY_FROM_ENGINEER or \
                    objective["objective_id"] in held:
                routed.append(objective["objective_id"])
            else:
                planned.append(objective)
        # A routed objective that has closed is still another planner's:
        # the COMPLETE_RUN that closes it lands in the same step as its last
        # findings and demonstrations, which would otherwise wake this cycle
        # with no objective to plan (pilot 1's cycle 26, pilot 3's 28).
        if decisions_for is not None:
            for row in self.plan.conn.execute(
                    "SELECT objective_id FROM objectives"
                    " WHERE status != 'ACTIVE'").fetchall():
                decisions = decisions_for(row["objective_id"])
                if decisions and decisions[-1]["elevation_mode"] in \
                        ROUTED_AWAY_FROM_ENGINEER and \
                        row["objective_id"] not in routed:
                    routed.append(row["objective_id"])
        sequences, attempts = set(), set()
        if routed:
            marks = ",".join("?" for _ in routed)
            sequences.update(
                row["sequence_id"] for row in self.plan.conn.execute(
                    "SELECT sequence_id FROM proposals WHERE sequence_id"
                    " IS NOT NULL AND objective_id IN (%s)" % marks,
                    routed))
            sequences.update(
                row["sequence_id"] for row in read_rows(
                    self.plan.conn,
                    "SELECT b.sequence_id FROM"
                    " orchestration_authority_bindings b"
                    " JOIN orchestration_nodes n"
                    "   ON n.node_id = b.node_id"
                    " JOIN orchestration_runs r"
                    "   ON r.orchestration_id = n.orchestration_id"
                    " WHERE b.sequence_id IS NOT NULL"
                    " AND r.objective_id IN (%s)" % marks, routed))
            for sequence_id in sorted(sequences):
                attempts.update(
                    row["attempt_id"] for row in ro_conn.execute(
                        "SELECT attempt_id FROM attempts"
                        " WHERE sequence_id = ?", (sequence_id,)))
        return planned, set(routed), sequences, attempts

    def _hand_over(self, events, findings, workforce_events=()):
        """Authority events, findings and workforce events about work the
        Engineer does not plan are not its stimulus. They are marked
        consumed under the orchestration sentinel cycle, where the
        orchestration path's work is recorded, so they neither wake a
        planning cycle nor wait for one; the role that owns that work reads
        it from the work itself."""
        sentinel = None
        if hasattr(self.plan, "orchestration_sentinel_cycle"):
            sentinel = self.plan.orchestration_sentinel_cycle()
        if sentinel is None or not (events or findings or workforce_events):
            return
        with self.plan.transaction() as cur:
            self.plan.consume_events(
                cur, [e["journal_seq"] for e in events], sentinel)
            self.plan.consume_findings(
                cur, [f["finding_id"] for f in findings], sentinel)
            self.plan.consume_workforce_events(
                cur, [e["event_id"] for e in workforce_events], sentinel)

    # ------------------------------------ Engineer.Assessment, design route

    def _design_run(self, objective_id):
        """The ENGINEER_ELEVATED run that realizes an objective the
        Coordinator routed to the Engineer, or None."""
        decisions_for = getattr(self.plan, "coordinator_decisions_for", None)
        if decisions_for is None:
            return None
        decisions = decisions_for(objective_id)
        if not decisions or \
                decisions[-1]["elevation_mode"] != "ENGINEER_ELEVATED":
            return None
        for run in self.plan.active_orchestration_runs(objective_id):
            if run["mode"] == "ENGINEER_ELEVATED":
                return run["orchestration_id"]
        return decisions[-1]["decision_id"]

    def _put_record(self, record):
        body = json.dumps(record, sort_keys=True, default=str)
        store = self.evidence or self.store
        if store is not None:
            return store.put(body.encode("utf-8"))
        return "inline:" + body

    def _get_record(self, address):
        if address.startswith("inline:"):
            return json.loads(address[len("inline:"):])
        store = self.evidence or self.store
        return json.loads(store.get(address).decode("utf-8"))

    def _assess_planned_units(self, proposals, cycle_id, objectives, now):
        """Engineer.Assessment for the units the Engineer planned (work
        order 2026-12-02, phase 8): every executable unit, wherever it came
        from, passes the same gate before admission.

        For each objective the Coordinator routed to the Engineer, the
        cycle's contract proposals (and each part of a decomposition) form
        one batch, assessed through the Engineer's ``assess`` seam (the
        standing assessment rule for a policy without one) on the same
        ``research-assessment/v1`` view the Delegator's units get: the
        unit's task and the Project Manager's guidance as its instruction,
        the objective's design constraints (and the governed read-only
        constraints for research), and no provider, model or specialist.
        The answer is recorded before use, keyed by the view's digest, so a
        replay never re-asks.

        A proposal whose units are all READY goes on with each unit's
        guidance seeded from its assessment. Any other is refused with the
        verdicts and reasons, and the Engineer is told (``proposal_refused``):
        INFEASIBLE, NEEDS_OPERATOR, or no usable answer. Proposals of other
        objectives, and proposals that make no unit, pass unchanged.

        Returns ``(proposals to dispose, refusal reports, {id(proposal):
        [unit ids]})``."""
        from . import design
        by_id = {o["objective_id"]: o for o in objectives}
        units = []
        for index, proposal in enumerate(proposals):
            objective_id = proposal.get("objective_id") \
                if isinstance(proposal, dict) else None
            if objective_id not in by_id:
                continue
            run_id = self._design_run(objective_id)
            if run_id is None:
                continue
            for part_id, requirement in design.units_of(proposal):
                units.append({
                    "index": index, "part_id": part_id,
                    "requirement": requirement, "run_id": run_id,
                    "objective_id": objective_id,
                    "unit_id": design.unit_identity(proposal, part_id,
                                                    requirement)})
        if not units:
            return proposals, [], {}
        policy = self.policy
        policy_id = getattr(policy, "policy_id", None) \
            or type(policy).__name__
        verdicts = {}
        for objective_id in sorted({u["objective_id"] for u in units}):
            objective = by_id[objective_id]
            constraints = realization.constraints_of(objective)
            batch = []
            for u in units:
                if u["objective_id"] != objective_id:
                    continue
                req = u["requirement"]
                roles = sorted((req.get("roles") or {}).keys())
                proposal = proposals[u["index"]]
                node = {"node_id": u["unit_id"],
                        "orchestration_id": u["run_id"],
                        "node_key": u["part_id"] or proposal.get("workstream")
                        or proposal["class"].lower(),
                        "title": req.get("objective"),
                        "work_profile": req.get("work_profile"),
                        "capability": req.get("capability"),
                        "organizational_role": roles[0] if roles else None,
                        "resource_scope": req.get("resource_scope")}
                unit_constraints = list(constraints)
                if req.get("work_profile") == "RESEARCH":
                    unit_constraints += list(GOVERNED_READ_ONLY_CONSTRAINTS)
                request = {"question": req.get("guidance") or "",
                           "constraints": unit_constraints}
                inputs = [{"node_id": e.get("edge_id"),
                           "node_key": e.get("edge_id"), "title": None,
                           "delivers": e.get("target"),
                           "dependency_kind": e.get("edge_kind")}
                          for e in req.get("predecessors") or []]
                batch.append((node, request, inputs))
                u["instruction"] = request["question"]
            view = assessment_view(objective.get("text"),
                                   batch[0][0]["orchestration_id"], batch,
                                   repository=self.repository_context)
            digest = canonical_json_digest({"policy_id": policy_id,
                                            "view": view})
            key = "unit-assessment:" + digest
            row = self.plan.conn.execute(
                "SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
            record, address = None, None
            if row is not None:
                address = row["value"]
                record = self._get_record(address)
            else:
                assess = getattr(policy, "assess", None)
                try:
                    answer = assess(view) if callable(assess) \
                        else standing_assessment_rule(view)
                except Exception as exc:
                    answer = None
                    for node, _r, _i in batch:
                        verdicts[node["node_id"]] = (
                            None, None, digest,
                            "the assessment failed: %s: %s"
                            % (type(exc).__name__, exc))
                if answer is not None:
                    record = {"shape": design.UNIT_ASSESSMENT_SHAPE,
                              "input_digest": digest,
                              "policy_id": policy_id, "view": view,
                              "assessments": list(answer or [])}
                    exchange = getattr(policy, "last_assessment_exchange",
                                       None)
                    if callable(assess) and exchange:
                        record["exchange"] = exchange
                    address = self._put_record(record)
                    with self.plan.transaction() as cur:
                        cur.execute("INSERT OR IGNORE INTO meta (key, value)"
                                    " VALUES (?, ?)", (key, address))
            if record is None:
                continue
            unit_ids = set(node["node_id"] for node, _r, _i in batch)
            answered = {}
            for raw in record.get("assessments") or []:
                item, _problem = validate_assessment(raw, unit_ids)
                if item is not None and item["node_id"] not in answered:
                    answered[item["node_id"]] = item
            for node, _r, _i in batch:
                item = answered.get(node["node_id"])
                verdicts[node["node_id"]] = (
                    item, address, digest,
                    None if item is not None
                    else "the assessment gave this unit no usable answer")
        kept, refused, unit_map = [], [], {}
        for index, proposal in enumerate(proposals):
            mine = [u for u in units if u["index"] == index]
            if not mine:
                kept.append(proposal)
                continue
            rows = []
            all_ready = True
            notes = []
            for u in mine:
                item, address, digest, problem = verdicts.get(
                    u["unit_id"], (None, None, "", "not assessed"))
                verdict = item["verdict"] if item else None
                if verdict != "READY":
                    all_ready = False
                    why = problem or item.get("reason") \
                        or item.get("operator_action") or ""
                    notes.append("%s: %s%s" % (
                        u["part_id"] or proposal.get("workstream")
                        or proposal["class"], verdict or "UNASSESSED",
                        (" (%s)" % why) if why else ""))
                rows.append({"unit_id": u["unit_id"], "cycle_id": cycle_id,
                             "objective_id": u["objective_id"],
                             "orchestration_id": u["run_id"],
                             "proposal_class": proposal["class"],
                             "part_id": u["part_id"],
                             "requirement_sha256": "sha256:"
                             + canonical_json_digest(u["requirement"]),
                             "instruction_sha256": design.sha_of_text(
                                 u.get("instruction")),
                             "view_digest": digest,
                             "assessment_address": address,
                             "verdict": verdict,
                             "note": (problem or (item or {}).get("reason")
                                      or (item or {}).get("operator_action")),
                             "item": item})
            if all_ready:
                seeded = json.loads(json.dumps(proposal))
                for u, r in zip(mine, rows):
                    guidance = r["item"]["guidance"]
                    target = seeded["requirement"] if u["part_id"] is None \
                        else next(p["requirement"] for p in seeded["parts"]
                                  if p.get("part_id") == u["part_id"])
                    if guidance.strip() != (target.get("guidance")
                                            or "").strip():
                        target["guidance"] = guidance
                    r["seeded_guidance_sha256"] = design.sha_of_text(
                        target["guidance"])
                with self.plan.transaction() as cur:
                    for r in rows:
                        design.record_unit_assessment(self.plan, cur, r, now)
                kept.append(seeded)
                unit_map[id(seeded)] = [u["unit_id"] for u in mine]
                continue
            note = "Engineer.Assessment: " + "; ".join(notes)
            refused_id = "prop:" + canonical_json_digest(
                {"assessment_refused": [u["unit_id"] for u in mine],
                 "cycle": cycle_id})
            with self.plan.transaction() as cur:
                for r in rows:
                    design.record_unit_assessment(self.plan, cur, r, now)
            refused.append(self._reject_decision(
                refused_id, cycle_id, proposal, note[:2000], now,
                "proposal_refused"))
            with self.plan.transaction() as cur:
                design.record_unit_disposition(
                    self.plan, cur, [u["unit_id"] for u in mine], cycle_id,
                    refused_id, "REJECTED")
        return kept, refused, unit_map

    def build_view(self, ro_conn, project_state_fn, events, findings,
                   objectives, workforce_events, scope=None):
        """``scope`` (routed objective ids, sequences, attempts) names the
        work of objectives the Engineer does not plan; it is left out of
        everything the view shows (DEC-4)."""
        class _View(object):
            pass

        ro = _View()
        ro.conn = ro_conn
        authority = project_state_fn(ro)
        routed = set()
        if scope:
            routed, sequences, attempts = scope
            authority = _scope_authority(authority, sequences, attempts)
        snapshot = {"entries": authority["journal"]["entries"],
                    "head_hash": authority["journal"]["head_hash"]}
        budget = {}
        for objective in objectives:
            objective_id = objective["objective_id"]
            budget[objective_id] = {
                "limits": self.plan.budget_limits(objective_id),
                "used": self.plan.budget_usage(objective_id)}
        open_proposals = [
            p for p in self.plan.proposals_by_status(
                "WAITING", "QUEUED_FOR_YOU", "EVALUATED", "SUBMITTED")
            if p.get("objective_id") not in routed]
        return PlanningView(
            authority=authority, snapshot=snapshot, events=events,
            findings=findings, objectives=objectives,
            open_proposals=open_proposals,
            workstreams=_workstreams(authority),
            taskforce=self.roster.view() if self.roster else None,
            workforce_events=workforce_events,
            budget=budget,
            engineering=query.engineering_view(
                self.plan, ro_conn, objectives),
            projects=query.project_views(
                self.plan, ro_conn, objectives, self.roster,
                store=self.evidence))

    def run_cycle(self, ro_conn, project_state_fn, now):
        """One planning cycle over the read-only authority view. Returns
        a report; opens no cycle when nothing new wakes the planner."""
        pumped = pump_authority_events(ro_conn, self.plan)
        # Only the objectives the Coordinator left to the Engineer are
        # planned here (DEC-4); the work of the others is not its stimulus
        # and is not shown to it.
        objectives, routed, foreign_sequences, foreign_attempts = \
            self._planning_scope(ro_conn, self.plan.active_objectives())
        # DESIGN_CONSTRAINTS_CONSUMED: each planned objective is shown with
        # its declared realization, its constraints' identity and its
        # design request (work order 2026-12-02, phase 7).
        from . import candidates, design, ownership
        objectives = [design.annotate_objective(self.plan, o)
                      for o in objectives]
        # OBJECTIVE_CANDIDATE (phase 10): each objective's candidates so
        # far, and the findings this planner owns for it (what a candidate
        # may cite).
        owned = ownership.ownership(self.plan)
        for objective in objectives:
            oid = objective["objective_id"]
            follow = candidates.follow_on(self.plan, oid)
            if follow:
                objective["follow_on"] = follow
            mine = sorted(o["finding_id"] for o in owned
                          if o["objective_id"] == oid
                          and o["owner_role"] == ownership.ENGINEER)
            if mine:
                objective["owned_findings"] = mine
        # DEC-32: the standing engineering objective is planned here like
        # any objective the Engineer owns; its view says which one it is.
        from .problems import PROBLEM_FINDING_ROLE, standing_objective
        standing = standing_objective(self.plan)
        for objective in objectives:
            if objective["objective_id"] == standing:
                objective["standing"] = True
        events = self.plan.unconsumed_events()
        findings = self.plan.unconsumed_findings()
        if foreign_sequences:
            foreign_events = [
                e for e in events
                if e["subject_id"] in foreign_sequences
                or e["subject_id"] in foreign_attempts]
            # I-29, I-31: the Engineer's own diagnosis of a problem a
            # routed run hit (a FIX) is its stimulus, for the standing
            # objective; every other finding of routed work is handed over.
            foreign_findings = [
                f for f in findings
                if f["sequence_id"] in foreign_sequences
                and not (standing and f.get("role") == PROBLEM_FINDING_ROLE)]
            self._hand_over(foreign_events, foreign_findings)
            handed = {e["journal_seq"] for e in foreign_events}
            events = [e for e in events if e["journal_seq"] not in handed]
            handed = {f["finding_id"] for f in foreign_findings}
            findings = [f for f in findings
                        if f["finding_id"] not in handed]
        workforce_events = self.plan.unconsumed_workforce_events()
        if routed:
            # The same holds for workforce news of that work: a unit waiting
            # for a busy reviewer, a settled demonstration, your resume. Each
            # one used to open a cycle that asked the model about no
            # objective while the loop waited (the 2026-11-27 pilot: eight
            # such cycles of one to two minutes each).
            foreign_workforce = [
                e for e in workforce_events
                if _about_routed_work(e, routed, foreign_sequences,
                                      foreign_attempts)]
            self._hand_over((), (), foreign_workforce)
            handed = {e["event_id"] for e in foreign_workforce}
            workforce_events = [e for e in workforce_events
                                if e["event_id"] not in handed]
        new_objectives = [o for o in objectives
                          if o["consumed_in_cycle"] is None]
        if not (events or findings or new_objectives or workforce_events):
            return {"cycle_id": None, "pumped": pumped, "proposals": []}

        view = self.build_view(ro_conn, project_state_fn, events, findings,
                               objectives, workforce_events,
                               scope=(routed, foreign_sequences,
                                      foreign_attempts))
        snapshot = view.snapshot
        # The identity of what woke the planner: exactly this batch of
        # authority events, findings, workforce events and new objectives.
        input_digest = canonical_json_digest({
            "events": [e["journal_seq"] for e in events],
            "findings": sorted(f["finding_id"] for f in findings),
            "workforce": [e["event_id"] for e in workforce_events],
            "objectives": sorted(o["objective_id"]
                                 for o in new_objectives)})
        interrupted = self.plan.interrupted_reasoning(input_digest)
        cycle_id = self.plan.open_cycle(now, snapshot["entries"],
                                        snapshot["head_hash"])
        policy_id = getattr(self.policy, "policy_id",
                            type(self.policy).__name__)
        if interrupted is not None:
            # A cycle over exactly this batch already reasoned and was
            # interrupted before it closed: replay its recorded
            # proposals. The policy is not asked again.
            proposals = json.loads(interrupted["proposals"])
            exchange = json.loads(interrupted["exchange"]) \
                if interrupted["exchange"] else None
            replayed_from = interrupted["cycle_id"]
            policy_id = interrupted["policy_id"]
        else:
            if hasattr(self.policy, "last_exchange"):
                self.policy.last_exchange = None
            proposals = self.policy.plan(view)
            if not isinstance(proposals, list):
                raise ProposalError(
                    "the policy must return a list of proposals")
            # The Project Manager's staffing decisions for workstreams the
            # Taskforce cannot staff from a retained seat: the policy's
            # own (``staff``), or the standing rule for a policy that has
            # none. Either way they are typed proposals like the rest.
            staff = getattr(self.policy, "staff", None)
            staffing = staff(view, proposals) if staff is not None \
                else standing_staffing_rule(view, proposals)
            proposals = proposals + list(staffing or [])
            exchange = getattr(self.policy, "last_exchange", None)
            replayed_from = None
        if not isinstance(proposals, list):
            raise ProposalError("the policy must return a list of proposals")
        if len(proposals) > self.max_proposals_per_cycle:
            raise PlanningBudget(
                "%d proposals exceed the per-cycle budget %d"
                % (len(proposals), self.max_proposals_per_cycle))
        known = {o["objective_id"] for o in objectives}
        for proposal in proposals:
            validate_proposal(proposal)
            if proposal["objective_id"] not in known:
                raise ProposalError(
                    "proposal binds unknown objective %r"
                    % (proposal["objective_id"],))
        # Durable BEFORE disposal: from here on this stimulus batch has
        # one answer, whatever happens to the process.
        self.plan.record_reasoning(cycle_id, input_digest, policy_id,
                                   proposals, exchange, now)
        if replayed_from is not None:
            self.plan.supersede_cycle(replayed_from, cycle_id, now)
        # ENGINEERING_REASONING_APPLIED, DESIGN_CONSTRAINTS_CONSUMED: the
        # constraint identity each objective was planned from, and the
        # design requests this cycle's proposals answer.
        with self.plan.transaction() as cur:
            design.record_planning_inputs(self.plan, cur, cycle_id,
                                          objectives, now)
            design.adopt_requests(self.plan, cur, cycle_id, input_digest,
                                  proposals, now)

        report = []
        # Engineer.Assessment for the units this cycle planned for an
        # ENGINEER_ELEVATED objective (phase 8): only READY units go on,
        # seeded with the assessment's guidance.
        proposals, refused, unit_map = self._assess_planned_units(
            proposals, cycle_id, objectives, now)
        report.extend(refused)
        for proposal in proposals:
            try:
                disposed = self._dispose(proposal, cycle_id, ro_conn, now)
                report.extend(disposed)
                units = unit_map.get(id(proposal))
                if units:
                    with self.plan.transaction() as cur:
                        for unit_id, entry in zip(units, disposed):
                            design.record_unit_disposition(
                                self.plan, cur, [unit_id], cycle_id,
                                entry.get("proposal_id"),
                                entry.get("status"))
            except ProposalError as exc:
                # A well-formed proposal that cannot be compiled or
                # applied is refused and recorded with the reason; it
                # never takes the cycle down — this stimulus batch
                # already has its one recorded answer.
                refused_id = "prop:" + canonical_json_digest(
                    {"refused": json.dumps(proposal, sort_keys=True,
                                           default=str)})
                report.append(self._reject_decision(
                    refused_id, cycle_id, proposal, str(exc)[:2000], now,
                    "proposal_refused"))

        with self.plan.transaction() as cur:
            self.plan.consume_events(
                cur, [e["journal_seq"] for e in events], cycle_id)
            self.plan.consume_findings(
                cur, [f["finding_id"] for f in findings], cycle_id)
            # FINDING_OWNERSHIP: these findings were this planning cycle's
            # stimulus (each planner records a finding once).
            from . import ownership
            ownership.record_stimuli(
                self.plan, cur, [f["finding_id"] for f in findings],
                ownership.ENGINEER, "cycle:%s" % cycle_id, now)
            self.plan.consume_workforce_events(
                cur, [e["event_id"] for e in workforce_events], cycle_id)
            self.plan.consume_objectives(
                cur, [o["objective_id"] for o in new_objectives], cycle_id)
        self.plan.close_cycle(cycle_id, now,
                              note="%d proposals" % len(report))
        return {"cycle_id": cycle_id, "pumped": pumped,
                "proposals": report, "snapshot": snapshot,
                "replayed_from": replayed_from}

    # ---------------------------------------------------- prompt freezing

    def _finding_summaries(self, finding_ids):
        out = []
        for finding_id in finding_ids:
            row = self.plan.conn.execute(
                "SELECT * FROM findings WHERE finding_id = ?",
                (finding_id,)).fetchone()
            if row is None:
                continue
            out.append({
                "finding_id": row["finding_id"],
                "finding_class": row["finding_class"],
                "affected_component": row["affected_component"],
                "statement": row["statement"] or "",
                "significance": row["significance"],
                "suggested_follow_up": row["suggested_follow_up"] or ""})
        return out

    def _freeze_prompt(self, proposal):
        """Compose the complete specialist prompt for one contract-class
        proposal, put its exact bytes in the content store and bind their
        address as the contract's declared specification input. Pure over
        the proposal: the same engineering intent yields the same bytes,
        so contract identity — and with it proposal identity — is stable
        across re-derivation. A proposal that already declares its
        specification inputs is left exactly as authored."""
        if self.store is None:
            return proposal
        requirement = proposal["requirement"]
        if "specification_inputs" in requirement:
            return proposal
        read_only = proposal["class"] in ("INVESTIGATE", "REQUEST_REVIEW") \
            or requirement.get("finalization_class") == "READ_ONLY"
        fin_class = "READ_ONLY" if read_only else "SOURCE_MODIFYING"
        work_profile = requirement.get("work_profile")
        scope = requirement.get(
            "allowed_scope", self.environment.defaults["allowed_scope"])
        objective = self.plan.objective(proposal["objective_id"]) or {}
        # PROP-42: whether the objective's mail is on, fixed with its first
        # frozen contract (I-48) and the same for every later one.
        mail_on = False
        if self.mail_settings is not None and proposal.get("objective_id"):
            from . import mail as mail_lib
            from autobot.models import instant
            mail_on = mail_lib.enabled_for(
                self.plan, proposal["objective_id"], self.mail_settings,
                instant(self.clock.now()))
        # Work order 7: a research stream's unit carries its question's
        # packet contract, derived from the question and the stream alone.
        research_packet = None
        if work_profile == "RESEARCH" and proposal.get("origin_id"):
            from . import research_fabric as rf
            unit = rf.unit_of_node(self.plan, proposal["origin_id"])
            row = rf.question(self.plan, unit["question_id"]) \
                if unit else None
            if row is not None:
                research_packet = rf.packet_contract(row, unit["stream_id"])
        prompt = compose_specialist_prompt(
            requirement["guidance"], fin_class,
            allowed_paths=scope.get("paths", []),
            objective=objective.get("text"),
            task=requirement["objective"],
            predecessor_findings=self._finding_summaries(
                proposal.get("provenance", {}).get("findings", [])),
            repository_context=self.repository_context,
            governed="COMMAND_GOVERNANCE" in evidence_requirements_for(
                self.environment, fin_class, work_profile),
            # Research states its conclusions as claims bound to what it
            # read, for the research verifier (DEC-6).
            research=work_profile == "RESEARCH",
            # Work with frozen predecessors (or a record it reviews) is
            # told where their accepted results will be. A review before
            # publication (D-TF-101) is told of the candidate instead.
            predecessor_inputs=bool(requirement.get("predecessors") or (
                proposal.get("review_of")
                and not proposal["review_of"].get("before_publication"))),
            candidate_record=proposal["review_of"]["record_hash"]
            if (proposal.get("review_of") or {}).get("before_publication")
            else None,
            # A review says whether it examined the work (D-TF-32).
            review=proposal["class"] == "REQUEST_REVIEW",
            # PROP-36: the unit's declared parts, each to be marked.
            declared_parts=proposal.get("declared_parts"),
            mail=mail_on,
            # Work order 6 (D-TF-115): the obligation a review fills, named
            # in its frozen prompt, so two reviews in the same words are
            # two contracts; a review of a change carries the evidence
            # contract (D-TF-114).
            obligation=(proposal.get("review_of") or {}).get("obligation")
            if proposal["class"] == "REQUEST_REVIEW" else None,
            research_packet=research_packet)
        address = self.store.put(prompt.encode("utf-8"))
        bound = dict(proposal)
        bound["requirement"] = dict(requirement)
        bound["requirement"]["specification_inputs"] = {
            "name_to_exact_byte_sha256": {SPECIALIST_PROMPT_INPUT: address}}
        return bound

    # ------------------------------------------------------------- budget

    def _budget_refusal(self, proposal, dimension):
        """None when the objective has headroom in ``dimension``, else
        the refusal note."""
        objective_id = proposal["objective_id"]
        if self.plan.budget_headroom(objective_id, dimension) > 0:
            return None
        limits = self.plan.budget_limits(objective_id)
        used = self.plan.budget_usage(objective_id)
        return "%sobjective %s has used %d of %d %s" % (
            BUDGET_NOTE, objective_id, used[dimension],
            limits["max_" + dimension], dimension)

    def _refuse_for_budget(self, proposal_id, cycle_id, proposal, note,
                           dimension, now, **insert):
        with self.plan.transaction() as cur:
            self._insert_proposal(cur, proposal_id, cycle_id, proposal,
                                  now, **insert)
            self.plan.emit_workforce_event(
                cur, "budget:%s:%s:%s" % (proposal["objective_id"],
                                          dimension, proposal_id),
                "budget_exhausted", proposal["objective_id"],
                {"dimension": dimension, "proposal_id": proposal_id,
                 "class": proposal["class"]}, now)
        self.plan.set_proposal_status(proposal_id, "REJECTED", now,
                                      note=note)
        return {"proposal_id": proposal_id, "class": proposal["class"],
                "status": "REJECTED", "note": note}

    # ----------------------------------------------------------- dispose

    def _insert_proposal(self, cur, proposal_id, cycle_id, proposal, now,
                         candidate=None, contract_digest=None):
        effective_cycle = cycle_id
        if effective_cycle is None and \
                hasattr(self.plan, "orchestration_sentinel_cycle"):
            effective_cycle = self.plan.orchestration_sentinel_cycle()
        origin_kind = proposal.get("origin_kind")
        origin_id = proposal.get("origin_id")
        if origin_kind is None and cycle_id is not None:
            origin_kind = "ENGINEER_CYCLE"
            origin_id = str(cycle_id)
        cur.execute(
            "INSERT OR IGNORE INTO proposals (proposal_id, cycle_id,"
            " class, objective_id, status, rationale, body, candidate,"
            " contract_digest, snapshot_entries, snapshot_head,"
            " created_utc, origin_kind, origin_id)"
            " VALUES (?, ?, ?, ?, 'EVALUATED', ?, ?, ?, ?,"
            " ?, ?, ?, ?, ?)",
            (proposal_id, effective_cycle, proposal["class"],
             proposal["objective_id"], proposal["rationale"],
             json.dumps(proposal, sort_keys=True),
             json.dumps(candidate, sort_keys=True) if candidate else None,
             contract_digest, proposal["snapshot"]["entries"],
             proposal["snapshot"].get("head_hash"), now,
             origin_kind, origin_id))
        return cur.rowcount == 1

    def _dispose_candidate(self, proposal, cycle_id, now):
        """PROPOSE_OBJECTIVE (work order 2026-12-02, phase 10): record the
        ObjectiveCandidate the Engineer proposes from findings it owns.
        It is no work and no objective: deterministic admission
        (``candidates.admit_candidates``) decides what becomes of it."""
        from . import candidates
        proposal_id = proposal_identity(proposal)
        with self.plan.transaction() as cur:
            self._insert_proposal(cur, proposal_id, cycle_id, proposal, now)
        candidate = dict(proposal["candidate"],
                         parent_objective_id=proposal["objective_id"])
        try:
            row = candidates.propose(self.plan, candidate, "ENGINEER",
                                     "cycle:%s" % cycle_id, now)
        except candidates.CandidateError as exc:
            self.plan.set_proposal_status(proposal_id, "REJECTED", now,
                                          note=str(exc)[:2000])
            return [{"proposal_id": proposal_id, "class": proposal["class"],
                     "status": "REJECTED", "note": str(exc)}]
        self.plan.set_proposal_status(proposal_id, "APPLIED", now,
                                      note=row["candidate_id"])
        return [{"proposal_id": proposal_id, "class": proposal["class"],
                 "status": "APPLIED", "candidate_id": row["candidate_id"]}]

    def _dispose(self, proposal, cycle_id, ro_conn, now):
        cls = proposal["class"]
        if cls == "PROPOSE_OBJECTIVE":
            return self._dispose_candidate(proposal, cycle_id, now)
        if cls == "DECOMPOSE_TASK":
            return self._dispose_decompose(proposal, cycle_id, ro_conn, now)
        if cls in CONTRACT_CLASSES:
            return [self._dispose_contract(proposal, cycle_id, ro_conn, now)]
        if cls == "OPEN_PROJECT":
            return [self._dispose_project(proposal, cycle_id, now)]
        if cls in SEAT_CLASSES:
            return [self._dispose_seat(proposal, cycle_id, ro_conn, now)]
        if cls in WORKFORCE_CLASSES:
            return [self._dispose_workforce(proposal, cycle_id, now)]
        if cls == "WAIT_FOR_AUTHORITY":
            proposal_id = proposal_identity(proposal)
            with self.plan.transaction() as cur:
                self._insert_proposal(cur, proposal_id, cycle_id, proposal,
                                      now)
            self.plan.set_proposal_status(proposal_id, "WAITING", now)
            return [{"proposal_id": proposal_id, "class": cls,
                     "status": "WAITING"}]
        # PROJECT_COMPLETE: close the project and the objective it
        # realized, and retire the objective's open authority waits (their
        # subjects are done or moot with it). Closing the project
        # dissolves its team — temporary participation ends here — while
        # Taskforce membership and seats are not project state and stay.
        #
        # The organizational closure predicate is checked here at the
        # mutation boundary, not only in the reasoning policy guard.
        # This prevents any policy (reasoning, deterministic, or custom)
        # from completing an objective with unmet obligations.
        # ro_conn is the authority reader this method already receives.
        if ro_conn is not None:
            from .closure import can_complete_objective
            eligible, reason = can_complete_objective(
                self.plan, ro_conn, proposal["objective_id"])
            if not eligible:
                proposal_id = proposal_identity(proposal)
                with self.plan.transaction() as cur:
                    self._insert_proposal(
                        cur, proposal_id, cycle_id, proposal, now)
                self.plan.set_proposal_status(
                    proposal_id, "REJECTED", now,
                    note="closure refused: %s" % reason)
                return [{"proposal_id": proposal_id, "class": cls,
                         "status": "REJECTED", "reason": reason}]
        proposal_id = proposal_identity(proposal)
        project = self.plan.active_project(proposal["objective_id"])
        from .problems import is_standing
        if is_standing(self.plan, proposal["objective_id"]):
            # DEC-32: the standing engineering objective stays: completing
            # one of its fix projects closes that project only.
            with self.plan.transaction() as cur:
                self._insert_proposal(cur, proposal_id, cycle_id, proposal,
                                      now)
                if project is not None:
                    self.plan.close_project(
                        cur, project["project_id"], "COMPLETED",
                        proposal_id, now, "project_completed")
            self.plan.set_proposal_status(proposal_id, "APPLIED", now)
            return [{"proposal_id": proposal_id, "class": cls,
                     "status": "APPLIED",
                     "project_id": project["project_id"] if project
                     else None, "objective_stays": True}]
        with self.plan.transaction() as cur:
            self._insert_proposal(cur, proposal_id, cycle_id, proposal, now)
            cur.execute(
                "UPDATE proposals SET status = 'CLOSED', decided_utc = ?"
                " WHERE objective_id = ? AND status = 'WAITING'",
                (now, proposal["objective_id"]))
        self.plan.complete_objective(
            proposal["objective_id"], now, project_status="COMPLETED",
            closed_by=proposal_id, reason="project_completed")
        self.plan.set_proposal_status(proposal_id, "APPLIED", now)
        return [{"proposal_id": proposal_id, "class": cls,
                 "status": "APPLIED",
                 "project_id": project["project_id"] if project else None}]

    # ----------------------------------------------------------- projects

    def _dispose_project(self, proposal, cycle_id, now):
        """The Engineer assumes the Project Manager role: open the project
        that realizes its solution to the objective. One project realizes
        an objective at a time; a project the service opened implicitly
        (work was proposed before any project) is adopted."""
        proposal_id = proposal_identity(proposal)
        if self.plan.proposal(proposal_id) is not None:
            existing = self.plan.proposal(proposal_id)
            return {"proposal_id": proposal_id, "class": proposal["class"],
                    "status": existing["status"], "converged": True}
        spec = proposal["project"]
        with self.plan.transaction() as cur:
            self._insert_proposal(cur, proposal_id, cycle_id, proposal, now)
            project, created = self.plan.open_project(
                cur, proposal["objective_id"], spec["title"],
                spec["solution"], "PROJECT_MANAGER", proposal_id, now)
            adopted = (not created) and self.plan.adopt_project(
                cur, project["project_id"], spec["title"],
                spec["solution"], proposal_id)
        if created or adopted:
            self.plan.set_proposal_status(proposal_id, "APPLIED", now,
                                          note=project["project_id"])
            return {"proposal_id": proposal_id, "class": proposal["class"],
                    "status": "APPLIED",
                    "project_id": project["project_id"]}
        note = ("objective %s already has the active project %s; one"
                " project realizes an objective at a time"
                % (proposal["objective_id"], project["project_id"]))
        self.plan.set_proposal_status(proposal_id, "REJECTED", now,
                                      note=note)
        return {"proposal_id": proposal_id, "class": proposal["class"],
                "status": "REJECTED", "note": note}

    def _bind_workstream(self, cur, proposal_id, proposal, now):
        """Every piece of work belongs to the objective's project: record
        the workstream this proposal creates. When work is proposed before
        any project was opened, the service opens the project implicitly
        (a policy that never assumes the Project Manager role still gets
        its work organized)."""
        objective = self.plan.objective(proposal["objective_id"]) or {}
        title = (objective.get("text") or proposal["objective_id"])[:160]
        project, _created = self.plan.open_project(
            cur, proposal["objective_id"], title, None, "IMPLICIT",
            proposal_id, now)
        return self.plan.add_workstream(
            cur, project["project_id"], proposal.get("workstream"),
            proposal_id, now)

    def _frozen_surfaces(self, proposal):
        """The frozen authority surfaces a SOURCE_MODIFYING proposal of the
        standing engineering objective may change (I-33): its allowed
        paths, or the delegation's default scope when it names none."""
        from .problems import is_standing, touches_frozen_surface
        if not is_standing(self.plan, proposal.get("objective_id")):
            return []
        requirement = proposal.get("requirement") or {}
        if proposal.get("class") in ("INVESTIGATE", "REQUEST_REVIEW") or \
                requirement.get("finalization_class") == "READ_ONLY":
            return []
        scope = requirement.get("allowed_scope") or \
            self.environment.defaults.get("allowed_scope") or {}
        return touches_frozen_surface(scope.get("paths") or [])

    def _with_obligation(self, proposal, ro_conn, classes=None):
        """Work order 6 (D-TF-115): the obligation a review fills, when its
        proposal does not carry one yet (an orchestrated review unit's comes
        from the driver, by its place among the unit's reviews): its slot is
        the one the proposal names, else 1, under its objective's review
        policy; its facts are lines at a commit when it reviews a source
        change. Every other proposal is returned as it is."""
        review_of = proposal.get("review_of")
        if not getattr(self, "review_obligations", False) or \
                proposal.get("class") != "REQUEST_REVIEW" or \
                not isinstance(review_of, dict) or \
                review_of.get("obligation") or \
                not review_of.get("record_hash"):
            return proposal
        from autobot import review_evidence as rev
        from .review_policy import policy_of
        record_hash = review_of["record_hash"]
        fin_class = (classes or {}).get(record_hash)
        if fin_class is None and ro_conn is not None and \
                self.store is not None:
            row = ro_conn.execute(
                "SELECT content_address FROM records WHERE record_hash = ?",
                (record_hash,)).fetchone()
            if row is not None:
                fin_class = json.loads(self.store.get(
                    row["content_address"]).decode("utf-8")).get(
                        "finalization_class")
        requirement = proposal.get("requirement") or {}
        roles = sorted(requirement.get("roles") or {}) or ["reviewer"]
        obligation = rev.obligation(
            record_hash, review_of.get("slot") or 1,
            policy_id=policy_of(self.plan, proposal.get("objective_id")),
            capability=requirement.get("capability") or "verification",
            role=roles[0],
            subject=rev.GIT_SUBJECT if fin_class == "SOURCE_MODIFYING"
            else rev.ARTIFACT_SUBJECT)
        return dict(proposal, review_of=dict(review_of,
                                             obligation=obligation))

    def _review_timing(self, proposal, ro_conn, classes=None):
        """D-TF-101: a review of a source change of work the standing
        objective received (or its own), under a scope that states the
        rule, comes before the change is published: it examines the
        verified candidate. Every other review waits for the reviewed
        record's acceptance. Its frozen prompt is what names the record in
        its contract, so a service that freezes none keeps the edge.
        ``classes`` names the finalization class of records not admitted
        yet (an earlier part of one decomposition)."""
        review_of = proposal.get("review_of")
        if proposal.get("class") != "REQUEST_REVIEW" or \
                not isinstance(review_of, dict) or self.store is None:
            return proposal
        from .problems import review_before_publication
        if not review_before_publication(self.plan,
                                         proposal.get("objective_id")):
            return proposal
        record_hash = review_of.get("record_hash")
        fin_class = (classes or {}).get(record_hash)
        if fin_class is None:
            row = ro_conn.execute(
                "SELECT content_address FROM records WHERE record_hash = ?",
                (record_hash,)).fetchone() if ro_conn is not None else None
            if row is None:
                return proposal
            payload = json.loads(self.store.get(
                row["content_address"]).decode("utf-8"))
            fin_class = payload.get("finalization_class")
        if fin_class != "SOURCE_MODIFYING":
            return proposal
        return dict(proposal, review_of=dict(review_of,
                                             before_publication=True))

    def _dispose_contract(self, proposal, cycle_id, ro_conn, now,
                          candidate=None):
        if candidate is None:
            proposal = self._with_obligation(proposal, ro_conn)
            proposal = self._review_timing(proposal, ro_conn)
            proposal = self._freeze_prompt(proposal)
            candidate = compile_proposal(proposal, self.environment,
                                         self.clock)
        _rd, cd, _rh = compute_tiers(candidate)
        proposal_id = proposal_identity(proposal, contract_digest=cd)
        if proposal.get("rerun_ordinal"):
            # DEC-17: a unit admitted again after the plan replaced its
            # binding. A re-run of the same contract has the same contract
            # digest, so it is its own proposal (the unit and its next
            # binding name it) and its record forces a new sequence
            # (INV-54); without both it would converge on the halted one.
            proposal_id = "prop:" + canonical_json_digest({
                "contract_digest": cd,
                "origin_id": proposal.get("origin_id"),
                "rerun_ordinal": proposal["rerun_ordinal"]})
        existing = self.plan.proposal(proposal_id)
        budget_refused = existing is not None and \
            existing["status"] == "REJECTED" and \
            (existing["note"] or "").startswith(BUDGET_NOTE)
        if existing is not None and not budget_refused and \
                existing["status"] in ("ADMITTED", "DUPLICATE",
                                       "QUEUED_FOR_YOU", "REJECTED"):
            return {"proposal_id": proposal_id, "class": proposal["class"],
                    "status": existing["status"], "converged": True,
                    "sequence_id": existing.get("sequence_id"),
                    "task_contract_id": existing.get("task_contract_id")}
        frozen = self._frozen_surfaces(proposal)
        if frozen:
            # I-33: problem-driven work never changes a frozen authority
            # surface, though the delegation's paths may cover it.
            note = ("a fix never changes a frozen authority surface (I-33):"
                    " %s" % ", ".join(frozen))
            with self.plan.transaction() as cur:
                self._insert_proposal(cur, proposal_id, cycle_id, proposal,
                                      now, candidate=candidate,
                                      contract_digest=cd)
            self.plan.set_proposal_status(proposal_id, "REJECTED", now,
                                          note=note)
            return {"proposal_id": proposal_id, "class": proposal["class"],
                    "status": "REJECTED", "reason": note}
        if existing is None or budget_refused:
            # A NEW contract spends the objective's budget; an interrupted
            # submission being reconciled already holds its row and is
            # never refused here.
            refusal = self._budget_refusal(proposal, "contracts")
            if refusal is not None:
                return self._refuse_for_budget(
                    proposal_id, cycle_id, proposal, refusal, "contracts",
                    now, candidate=candidate, contract_digest=cd)
        with self.plan.transaction() as cur:
            self._insert_proposal(cur, proposal_id, cycle_id, proposal,
                                  now, candidate=candidate,
                                  contract_digest=cd)
            if proposal.get("origin_kind") != "ORCHESTRATION_NODE":
                workstream = self._bind_workstream(cur, proposal_id,
                                                   proposal, now)
            else:
                workstream = None
        if existing is not None and existing["candidate"]:
            # A durable candidate from an interrupted cycle is resubmitted
            # byte-for-byte: identical identity, Registry convergence.
            candidate = json.loads(existing["candidate"])
        self.plan.set_proposal_status(proposal_id, "SUBMITTED", now)
        outcome = self.registry.admit_payload(
            candidate, submitted_by=SUBMITTING_PRINCIPAL)
        status = {
            "NEW_RECORD": "ADMITTED",
            "DUPLICATE": "ADMITTED",  # converged on the existing work
            "QUEUED_FOR_YOU": "QUEUED_FOR_YOU",
            "REJECTED": "REJECTED",
        }[outcome["outcome"]]
        fields = {"admission_id": outcome.get("admission_id"),
                  "task_contract_id": candidate["task_contract_id"]}
        if outcome["outcome"] == "NEW_RECORD":
            fields["sequence_id"] = outcome["sequence_id"]
        elif outcome["outcome"] == "DUPLICATE":
            row = ro_conn.execute(
                "SELECT sequence_id FROM sequences WHERE contract_digest"
                " = ? ORDER BY created_utc LIMIT 1", (cd,)).fetchone()
            if row is not None:
                fields["sequence_id"] = row["sequence_id"]
            fields["note"] = "converged as Registry DUPLICATE (obj-32)"
        elif outcome["outcome"] == "REJECTED":
            fields["note"] = json.dumps(outcome.get("issues", []))[:2000]
        if budget_refused and "note" not in fields:
            fields["note"] = "admitted after a budget grant"
        self.plan.set_proposal_status(proposal_id, status, now, **fields)
        result = {"proposal_id": proposal_id, "class": proposal["class"],
                  "status": status,
                  "sequence_id": fields.get("sequence_id"),
                  "task_contract_id": fields.get("task_contract_id")}
        if workstream is not None:
            result["project_id"] = workstream["project_id"]
            result["workstream"] = workstream["workstream_key"]
        return result

    def _dispose_decompose(self, proposal, cycle_id, ro_conn, now):
        results = []
        digests, classes = {}, {}
        for part in proposal["parts"]:
            part_id = part["part_id"]
            if not NAME_ID_RE.match(part_id):
                raise ProposalError(
                    "part_id %r is not a name id (edge ids derive from"
                    " it)" % (part_id,))
            requirement = dict(part["requirement"])
            reviewed = part.get("review_of_part")
            edges = [dict(e) for e in requirement.get("predecessors", [])]
            for dep in part.get("depends_on_parts", []):
                if dep == reviewed:
                    continue  # the review edge below already binds it
                edges.append({
                    "edge_id": "on-" + dep, "edge_kind": "RECORD",
                    "target": digests[dep],
                    "observation_requirement": "ACCEPTANCE"})
            requirement["predecessors"] = edges
            child = {
                "class": "REQUEST_REVIEW" if reviewed else "CREATE_TASK",
                "objective_id": proposal["objective_id"],
                "rationale": "%s [decomposed part %s]"
                             % (proposal["rationale"], part_id),
                "snapshot": proposal["snapshot"],
                "provenance": proposal.get("provenance", {}),
                "requirement": requirement,
            }
            if reviewed:
                # A review part is a REQUEST_REVIEW of the earlier part's
                # frozen record: READ_ONLY, blocked on that record's
                # acceptance, and independent of whoever did the work.
                requirement.pop("finalization_class", None)
                child["review_of"] = {"record_hash": digests[reviewed]}
            if WORKSTREAM_KEY_RE.match(part_id):
                # The part is the workstream: its id is the key a project
                # assignment in the same batch can name.
                child["workstream"] = part_id
            child = self._with_obligation(child, ro_conn, classes)
            child = self._review_timing(child, ro_conn, classes)
            validate_proposal(child)
            child = self._freeze_prompt(child)
            candidate = compile_proposal(child, self.environment, self.clock)
            _rd, _cd, rh = compute_tiers(candidate)
            digests[part_id] = rh
            classes[rh] = candidate["finalization_class"]
            results.append(self._dispose_contract(
                child, cycle_id, ro_conn, now, candidate=candidate))
        marker_id = "prop:" + canonical_json_digest(
            {"class": "DECOMPOSE_TASK",
             "children": sorted(r["proposal_id"] for r in results)})
        with self.plan.transaction() as cur:
            self._insert_proposal(cur, marker_id, cycle_id, proposal, now)
        self.plan.set_proposal_status(
            marker_id, "APPLIED", now,
            note=json.dumps([r["proposal_id"] for r in results]))
        results.append({"proposal_id": marker_id, "class": "DECOMPOSE_TASK",
                        "status": "APPLIED"})
        return results

    def _resolve_workstream(self, proposal):
        """A next-attempt proposal may name its workstream by the Project
        Manager's key (the work may have been proposed in this same
        batch): resolve it to the sequence. Returns (proposal, problem)."""
        if proposal.get("sequence_id"):
            return proposal, None
        key = proposal.get("workstream")
        project = self.plan.active_project(proposal["objective_id"])
        workstream = self.plan.workstream_by_key(
            project["project_id"], key) if project else None
        if workstream is None:
            return proposal, ("workstream %r is not a workstream of this"
                              " objective's project" % (key,))
        origin = self.plan.proposal(workstream["proposal_id"]) or {}
        if not origin.get("sequence_id"):
            return proposal, ("workstream %r has no admitted work to staff"
                              " (its proposal is %s)"
                              % (key, origin.get("status")))
        resolved = dict(proposal)
        resolved["sequence_id"] = origin["sequence_id"]
        return resolved, None

    def _reject_decision(self, proposal_id, cycle_id, proposal, note, now,
                         event_kind=None):
        with self.plan.transaction() as cur:
            self._insert_proposal(cur, proposal_id, cycle_id, proposal, now)
            if event_kind:
                # The Engineer is told: a refused decision is a stimulus,
                # so the next cycle sees it and decides again.
                self.plan.emit_workforce_event(
                    cur, "%s:%s" % (event_kind, proposal_id), event_kind,
                    proposal.get("sequence_id") or proposal["objective_id"],
                    {"proposal_id": proposal_id, "class": proposal["class"],
                     "staffing": proposal.get("staffing"), "note": note},
                    now)
        fields = {"note": note}
        if proposal.get("sequence_id"):
            fields["sequence_id"] = proposal["sequence_id"]
        self.plan.set_proposal_status(proposal_id, "REJECTED", now,
                                      **fields)
        return {"proposal_id": proposal_id, "class": proposal["class"],
                "status": "REJECTED", "note": note}

    def _pending_authorization(self, sequence_id):
        """The Engineer's word already given for a workstream's next
        attempt and not yet used, or None. There is at most one: a
        REPAIR_TASK for an attempt that is already ordered is refused."""
        return self.plan.open_authorization(sequence_id)

    def _dispose_seat(self, proposal, cycle_id, ro_conn, now):
        """REPAIR_TASK authorizes another attempt of existing work;
        ASSIGN_SPECIALIST is the Project Manager's staffing decision for a
        workstream's next attempt (and, for work that already ran, the
        authorization of that attempt). Either may carry a staffing word.

        The staffing word is recorded as an assignment decision the
        Taskforce pump applies when the work is ready. It is checked HERE
        against everything that binds an explicit selection — the
        specialist exists and offers the work, a review stays independent
        of its subject, the objective's outside-specialist budget — and a
        selection that fails is recorded REJECTED with the reason. Nothing
        in this path reaches the TaskContractRecord, which was frozen
        without any of it."""
        cls = proposal["class"]
        proposal, problem = self._resolve_workstream(proposal)
        if problem is not None:
            proposal_id = "prop:" + canonical_json_digest(
                {"class": cls, "objective_id": proposal["objective_id"],
                 "workstream": proposal.get("workstream"),
                 "staffing": proposal.get("staffing")})
            return self._reject_decision(proposal_id, cycle_id, proposal,
                                         problem, now, "assignment_refused")
        proposal_id = proposal_identity(proposal)
        existing = self.plan.proposal(proposal_id)
        budget_refused = existing is not None and \
            existing["status"] == "REJECTED" and \
            (existing["note"] or "").startswith(BUDGET_NOTE)
        if existing is not None and not budget_refused:
            return {"proposal_id": proposal_id, "class": cls,
                    "status": existing["status"], "converged": True}
        sequence_id = proposal["sequence_id"]
        staffing = proposal.get("staffing")
        mode = (staffing or {}).get("mode")
        work = query.work_requirement(self.plan, sequence_id) or {}
        capability = proposal.get("capability") or work.get("capability")
        sequence = ro_conn.execute(
            "SELECT state, current_attempt_id FROM sequences WHERE"
            " sequence_id = ?", (sequence_id,)).fetchone() \
            if ro_conn is not None else None
        attempts = ro_conn.execute(
            "SELECT COUNT(*) AS n FROM attempts WHERE sequence_id = ?",
            (sequence_id,)).fetchone()["n"] if ro_conn is not None else 0
        ordinal = attempts + 1
        if cls == "ASSIGN_SPECIALIST" and ro_conn is not None:
            refusal = None
            if sequence is None:
                refusal = "sequence %s is not known to authority" \
                    % sequence_id
            elif sequence["state"] not in WAITING_TO_START \
                    or sequence["current_attempt_id"] is not None:
                refusal = ("workstream %s is %s: a project assignment"
                           " staffs work that is waiting to start"
                           % (sequence_id, sequence["state"]))
            elif self.roster is not None:
                staffed = self.roster.assignment_for(sequence_id, ordinal)
                if staffed is not None and staffed["status"] != "ABANDONED":
                    refusal = ("attempt %d of %s is already staffed"
                               " (assignment %s)"
                               % (ordinal, sequence_id,
                                  staffed["assignment_id"]))
            if refusal is not None:
                return self._reject_decision(
                    proposal_id, cycle_id, proposal, refusal, now,
                    "assignment_refused")
        if mode == "outside_specialist":
            if self.resolver is None:
                return self._reject_decision(
                    proposal_id, cycle_id, proposal,
                    "no Taskforce roster is attached to this service",
                    now)
            refusal = self.resolver.check_selection(
                staffing["specialist_id"], capability, work.get("role"),
                query.review_authors(self.plan, ro_conn, work))
            if refusal is not None:
                return self._reject_decision(
                    proposal_id, cycle_id, proposal, refusal, now,
                    "assignment_refused")
            refusal = self._budget_refusal(proposal, "outside_specialists")
            if refusal is not None:
                return self._refuse_for_budget(
                    proposal_id, cycle_id, proposal, refusal,
                    "outside_specialists", now)
        if (staffing or {}).get("escalation"):
            # The ask is recorded with the assignment and resolved by
            # routing. Where the organization declares no escalation
            # route there is nothing to resolve it to, and saying so now
            # is better than silently running the work at standard depth.
            routing = getattr(getattr(self.roster, "pool", None),
                              "routing", None)
            if routing is None or routing.escalation is None:
                return self._reject_decision(
                    proposal_id, cycle_id, proposal,
                    "this organization declares no escalation route: the"
                    " assignment can only run at standard execution depth",
                    now, "assignment_refused")
        if cls == "REPAIR_TASK":
            already = self._pending_authorization(sequence_id)
            if already is not None:
                # One word per attempt. The next attempt of this
                # workstream is already authorized; a second
                # authorization would outlive it and start a later
                # attempt nobody ordered. Changing WHO does the pending
                # attempt is a staffing decision, not another order.
                return self._reject_decision(
                    proposal_id, cycle_id, proposal,
                    "the next attempt of %s is already authorized (by %s);"
                    " to change who does it, decide the assignment"
                    " (ASSIGN_SPECIALIST)"
                    % (sequence_id, already["authorized_by_proposal"]),
                    now)
            refusal = self._budget_refusal(proposal, "repairs")
            if refusal is not None:
                return self._refuse_for_budget(
                    proposal_id, cycle_id, proposal, refusal, "repairs",
                    now)
        # Work that already ran needs the Engineer's word to run again
        # (failures never re-execute themselves). REPAIR_TASK always is
        # that word; ASSIGN_SPECIALIST is when none is open yet. A first
        # attempt needs none: its work proposal authorized it.
        authorizes = cls == "REPAIR_TASK" or (
            attempts >= 1 and self.plan.open_authorization(sequence_id)
            is None)
        seat_id = "st_" + canonical_json_digest(
            {"proposal": proposal_id})[:32] if authorizes else None
        project = self.plan.workstream_of_sequence(sequence_id) or {}
        with self.plan.transaction() as cur:
            self._insert_proposal(cur, proposal_id, cycle_id, proposal, now)
            if authorizes:
                cur.execute(
                    "INSERT OR IGNORE INTO seats (seat_id, sequence_id,"
                    " role, capability, provider, cycle_id,"
                    " authorized_by_proposal, status, created_utc,"
                    " updated_utc) VALUES (?, ?, ?, ?, 'unassigned', ?, ?,"
                    " 'AUTHORIZED', ?, ?)",
                    (seat_id, sequence_id, proposal.get("role", ""),
                     capability, cycle_id, proposal_id, now, now))
            if staffing:
                self.plan.record_assignment_decision(
                    cur, proposal_id, proposal["objective_id"],
                    project.get("project_id"), sequence_id, ordinal, mode,
                    staffing.get("specialist_id"), now,
                    escalation=staffing.get("escalation"))
        self.plan.set_proposal_status(proposal_id, "APPLIED", now,
                                      sequence_id=sequence_id,
                                      note=seat_id)
        report = {"proposal_id": proposal_id, "class": cls,
                  "status": "APPLIED", "sequence_id": sequence_id}
        if seat_id:
            report["seat_id"] = seat_id
        if staffing:
            report["staffing"] = dict(staffing)
        return report

    def _dispose_workforce(self, proposal, cycle_id, now):
        """Apply one RETAIN_SPECIALIST / RELEASE_SPECIALIST decision to
        Taskforce state. The roster validates it against the demonstration
        records (retention must bind QUALIFYING demonstrations of exactly
        that specialist, capability and role); an unsupported decision is
        recorded REJECTED with the reason. Retention is what creates
        TaskforceMembership and the retained seat; releasing an outside
        specialist ends its participation in the project and changes no
        membership. No Registry or Sequencer call exists on this path: a
        workforce decision cannot touch authority."""
        proposal_id = proposal_identity(proposal)
        existing = self.plan.proposal(proposal_id)
        budget_refused = existing is not None and \
            existing["status"] == "REJECTED" and \
            (existing["note"] or "").startswith(BUDGET_NOTE)
        if existing is not None and not budget_refused and \
                existing["status"] == "REJECTED":
            return {"proposal_id": proposal_id, "class": proposal["class"],
                    "status": existing["status"], "converged": True}
        if existing is None or budget_refused:
            # Work order 6 (D-TF-118): a decision on a held seat whose
            # support changed is the organization's upkeep, not an
            # objective's retention.
            refusal = None if proposal.get("seat_review") else \
                self._budget_refusal(proposal, "retention_decisions")
            if refusal is not None:
                return self._refuse_for_budget(
                    proposal_id, cycle_id, proposal, refusal,
                    "retention_decisions", now)
            with self.plan.transaction() as cur:
                self._insert_proposal(cur, proposal_id, cycle_id, proposal,
                                      now)
        # A decision already on record is applied again, not skipped: the
        # roster converges on its own decision identity (the specialist,
        # the capability and the work it considered), so the same
        # decision is one row — and the same words about NEW work are a
        # new decision.
        if self.roster is None:
            result = {"status": "REJECTED",
                      "note": "no Taskforce roster is attached to this"
                              " planning service"}
        elif proposal["class"] == "RETAIN_SPECIALIST":
            pool_ids = {p["specialist_id"]
                        for p in self.roster.pool.profiles()}
            if proposal["specialist_id"] not in pool_ids:
                result = {"status": "REJECTED",
                          "note": "specialist is not in the current"
                                  " catalog (pool reconciliation)"}
            else:
                result = self.roster.retain(
                    proposal["specialist_id"], proposal["capability"],
                    proposal["role"], proposal["demonstrations"],
                    proposal["rationale"], now, proposal_id=proposal_id,
                    objective_id=proposal["objective_id"],
                    reaffirm=bool(proposal.get("reaffirm")))
        else:
            project = self.plan.active_project(proposal["objective_id"])
            result = self.roster.release(
                proposal["specialist_id"], proposal["capability"],
                proposal["role"], proposal["reason"],
                proposal["rationale"], now, proposal_id=proposal_id,
                objective_id=proposal["objective_id"],
                disposition=proposal.get("disposition", "RELEASE"),
                project_id=project["project_id"] if project else None)
        status = "APPLIED" if result["status"] in ("APPLIED", "CONVERGED") \
            else "REJECTED"
        self.plan.set_proposal_status(
            proposal_id, status, now,
            note=result.get("decision_id") or result.get("note"))
        seat = result.get("seat") or {}
        report = {"proposal_id": proposal_id, "class": proposal["class"],
                  "status": status,
                  "specialist_id": proposal["specialist_id"],
                  "capability": proposal["capability"],
                  "role": proposal["role"],
                  "seat_id": seat.get("seat_id")}
        if status == "REJECTED":
            report["note"] = result.get("note")
        else:
            report["decision_id"] = result.get("decision_id")
            if "membership_created" in result:
                report["membership_created"] = result["membership_created"]
            if "membership_changed" in result:
                report["membership_changed"] = result["membership_changed"]
        return report


# The name this service carried before the organizational model was
# aligned. Kept for existing callers.
ChiefEngineerService = EngineerService
