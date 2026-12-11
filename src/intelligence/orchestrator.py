"""The Objective Orchestrator service.

The Orchestrator answers: "What work must the organization perform?"

It sits above the Engineer in the reasoning hierarchy. Where the Engineer
solves technical problems and manages projects, the Orchestrator interprets
objectives, identifies domains, creates projects, constructs the Project
Work Graph, and determines when objectives are complete.

Responsibilities:
    - interpret objective text into actionable project structure
    - identify which domains (engineering, research, operations) are needed
    - create projects with appropriate WorkProfile assignments
    - construct the Project Work Graph with workstream dependencies
    - assign ResourceScope and ExecutionProfile to workstreams
    - invoke the Engineer for technical reasoning within engineering domains
    - consume accepted artifacts and determine cross-profile propagation
    - respond to findings by restructuring the graph when required
    - determine project and objective completion

The Orchestrator NEVER:
    - selects a provider or model (routing is downstream)
    - assigns specialists to work (the Taskforce and Project Manager do that)
    - mutates authority (the Registry and Sequencer do that)
    - certifies results (the verifiers do that)

Design:
    role:              ORCHESTRATOR
    model:             claude-opus-4-6[1m]
    execution_profile: opus-orchestrator/v1

The service owns the ORCHESTRATION CYCLE: it reads accepted state through
a curated OrchestratorPlanningView, invokes the OrchestratorPolicy behind
the reasoning seam, and returns typed orchestration decisions. The policy
holds no authority handle — it receives plain data and returns proposals.

Deterministic policies drive the tests; the production policy reasons with
a model behind the same seam.
"""

import hashlib
import json
import sqlite3

from autobot.planning_view import build_orchestrator_view, enrich_view
from autobot.work_profile import VALID_PROFILES
from autobot.resource_scope import RESOURCE_KINDS, ACTIVITY_CLASSES


ORCHESTRATOR_POLICY_ID = "reasoning-orchestrator/v1"

ORCHESTRATOR_ROLE = "ORCHESTRATOR"

ORCHESTRATOR_DECISION_CLASSES = frozenset({
    # Node-oriented (canonical v2)
    "CREATE_NODE",
    "SET_NODE_WORK_PROFILE",
    "SET_NODE_RESOURCE_SCOPE",
    "SET_NODE_EXECUTION_PROFILE",
    "SET_NODE_ROLE",
    "SET_NODE_REALIZATION_KIND",
    "ADD_EDGE",
    "CREATE_PROJECT",
    "BIND_NODE_TO_PROJECT",
    "COMPLETE_NODE",
    "COMPLETE_RUN",
    "RESTRUCTURE_RUN",
    "REQUEST_ENGINEERING_DECISION",
    "REQUEST_CAPABILITY",
    "REQUEST_REVIEW",
    # The Delegator's repairs of units that cannot move (DEC-16).
    "RETRY_UNIT",
    "REVISE_UNIT",
    "RETIRE_UNIT",
    # Its mail (PROP-40, DEC-50): send, answer, renew or withdraw a
    # notice; acknowledge with a reason; forward to the Engineer with the
    # message's provenance. Every message is closed by one.
    "SEND_MESSAGE",
    "ACKNOWLEDGE",
    "FORWARD_MESSAGE",
    # Work order 2026-12-02, phase 10: a finding of the run reveals work
    # outside its objective. The decision proposes an ObjectiveCandidate
    # (candidates.py); deterministic admission decides what becomes of it.
    "PROPOSE_OBJECTIVE",
    # Work order 7: a research question fanned out to research streams. It
    # records a ResearchQuestion and one research unit per stream; what
    # they report reaches the Delegator and the Engineer as a
    # CorroborationView (research_fabric). It authorizes nothing.
    "REQUEST_RESEARCH",
    # Compatibility aliases (v1 → v2 mapping)
    "CREATE_WORKSTREAM",
    "SET_WORK_PROFILE",
    "SET_RESOURCE_SCOPE",
    "SET_EXECUTION_PROFILE",
    "SET_ROLE",
    "ADD_DEPENDENCY",
    "COMPLETE_WORKSTREAM",
    "COMPLETE_PROJECT",
    "RESTRUCTURE_PROJECT",
})

_V1_TO_V2 = {
    "CREATE_WORKSTREAM": "CREATE_NODE",
    "ADD_DEPENDENCY": "ADD_EDGE",
    "COMPLETE_WORKSTREAM": "COMPLETE_NODE",
    "COMPLETE_PROJECT": "COMPLETE_RUN",
    "RESTRUCTURE_PROJECT": "RESTRUCTURE_RUN",
    "SET_WORK_PROFILE": "SET_NODE_WORK_PROFILE",
    "SET_RESOURCE_SCOPE": "SET_NODE_RESOURCE_SCOPE",
    "SET_EXECUTION_PROFILE": "SET_NODE_EXECUTION_PROFILE",
    "SET_ROLE": "SET_NODE_ROLE",
}

REALIZATION_KINDS = frozenset({
    "TASK_CONTRACT",
    "ENGINEER_REASONING",
    "CONTROL",
})

DEPENDENCY_KINDS = frozenset({
    "ACCEPTED_ARTIFACT",
    "ACCEPTED_DECISION",
    "REVIEW_OF",
    "COMPLETION",
})


def _decision_digest(decision):
    """Deterministic identity for an orchestration decision."""
    canonical = json.dumps(decision, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _plans_refused_unit(decision, refused):
    """Whether a decision creates a unit the batch's budget projection
    refused, or adds an edge to or from one."""
    cls = decision.get("class")
    if cls in ("CREATE_NODE", "CREATE_WORKSTREAM", "REQUEST_REVIEW"):
        return (decision.get("node_key")
                or decision.get("workstream_key")) in refused
    if cls in ("ADD_EDGE", "ADD_DEPENDENCY"):
        return bool({decision.get("source_node"),
                     decision.get("target_node"),
                     decision.get("review_of")} & refused)
    return False


def _projection_refusal(decision, projection):
    """PROP-36: the result of a decision the budget projection refused."""
    return {"decision_id": "orc_" + _decision_digest(decision)[:32],
            "class": decision.get("class"),
            "node_key": decision.get("node_key")
            or decision.get("workstream_key"),
            "status": "REFUSED",
            "projection_id": projection["projection_id"],
            "reason": "the budget projection refused this plan: %s"
                      % projection["reason"]}


def _taskforce_digest_input(taskforce):
    """Extract digest-safe representation from taskforce state.
    Handles both the structured format (lists of dicts) and simple
    count format (ints) for backwards compatibility."""
    members_raw = taskforce.get("members") or []
    seats_raw = taskforce.get("seats") or []
    if isinstance(members_raw, (int, float)):
        members = [str(members_raw)]
    elif isinstance(members_raw, list):
        members = sorted(
            m.get("specialist_id", "") if isinstance(m, dict)
            else str(m) for m in members_raw)
    else:
        members = [str(members_raw)]
    if isinstance(seats_raw, (int, float)):
        seats = [str(seats_raw)]
    elif isinstance(seats_raw, list):
        seats = sorted(
            (s.get("seat_id", ""), s.get("capability", ""),
             s.get("status", "")) if isinstance(s, dict)
            else (str(s),) for s in seats_raw)
    else:
        seats = [str(seats_raw)]
    return {"members": members, "seats": seats}


def _outcome_digest_input(outcomes):
    """The unit outcomes that permit a decision, as kind and reason only
    (DEC-15, I-16)."""
    from .outcomes import digest_entries
    return [list(entry) for entry in digest_entries(
        [o for o in (outcomes or []) if isinstance(o, dict)])]


class OrchestrationDecisionError(Exception):
    """A typed orchestration decision failed structural validation."""


def normalize_decision(decision):
    """Normalize a v1 decision class to v2 if applicable.

    Returns a copy with the canonical v2 class and original v1 class
    preserved as 'original_class' when translated."""
    d = dict(decision)
    cls = d.get("class")
    if cls in _V1_TO_V2:
        d["original_class"] = cls
        d["class"] = _V1_TO_V2[cls]
        if cls == "CREATE_WORKSTREAM" and "workstream_key" in d \
                and "node_key" not in d:
            d["node_key"] = d["workstream_key"]
        if cls == "ADD_DEPENDENCY":
            if "source_workstream" in d and "source_node" not in d:
                d["source_node"] = d["source_workstream"]
            if "target_workstream" in d and "target_node" not in d:
                d["target_node"] = d["target_workstream"]
        if cls == "COMPLETE_WORKSTREAM" and "workstream_id" in d \
                and "node_id" not in d:
            d["node_id"] = d["workstream_id"]
    return d


def _backfill_context(decisions, objectives):
    """Normalize model output before validation.

    The Opus model may use alternative field names or omit context
    that the validation contract requires. This bridges the model's
    natural output to the strict decision schema."""
    oid = objectives[0].get("objective_id") if objectives else None
    for d in decisions:
        if not isinstance(d, dict):
            continue
        cls = d.get("class", "")
        if not d.get("objective_id") and oid:
            d["objective_id"] = oid
        if cls == "CREATE_PROJECT":
            if not d.get("title"):
                obj_text = objectives[0].get("text", "") if objectives else ""
                d["title"] = (d.get("name") or d.get("project_name")
                              or obj_text[:120] or "Orchestrated project")
        if cls in ("CREATE_NODE", "CREATE_WORKSTREAM"):
            if not d.get("node_key"):
                for alt in ("key", "name", "id", "node_name",
                            "workstream_key"):
                    if d.get(alt):
                        d["node_key"] = d[alt]
                        break
            # The unit's instruction is its description. A model that
            # names it otherwise (2026-11-27: "intent") is understood,
            # never silently dropped.
            if not d.get("description"):
                for alt in ("instruction", "instructions", "intent", "task",
                            "objective", "goal", "summary", "details"):
                    if isinstance(d.get(alt), str) and d[alt].strip():
                        d["description"] = d[alt]
                        break
            if not d.get("title"):
                for alt in ("label", "heading", "name"):
                    if isinstance(d.get(alt), str) and d[alt].strip():
                        d["title"] = d[alt]
                        break
            if d.get("resource_scope") is None:
                for alt in ("resources", "scope"):
                    if d.get(alt) is not None:
                        d["resource_scope"] = d[alt]
                        break
            if not d.get("organizational_role") and d.get("role"):
                d["organizational_role"] = d["role"]
            if not d.get("realization_kind"):
                d.setdefault("realization_kind", "TASK_CONTRACT")
            if not d.get("work_profile"):
                role = (d.get("organizational_role") or "").lower()
                if role == "reviewer":
                    d.setdefault("work_profile", "RESEARCH")
                elif d.get("capability") in ("research", "verification"):
                    d.setdefault("work_profile", "RESEARCH")
                else:
                    d.setdefault("work_profile", "RESEARCH")
        if cls in ("ADD_EDGE", "ADD_DEPENDENCY"):
            for src in ("source", "from", "from_node", "predecessor"):
                if not d.get("source_node") and d.get(src):
                    d["source_node"] = d[src]
            for tgt in ("target", "to", "to_node", "successor"):
                if not d.get("target_node") and d.get(tgt):
                    d["target_node"] = d[tgt]
        if cls == "BIND_NODE_TO_PROJECT":
            if not d.get("node_id"):
                for alt in ("node", "id", "node_key"):
                    if d.get(alt):
                        d["node_id"] = d[alt]
                        break
            if not d.get("project_id"):
                for alt in ("project", "project_name"):
                    if d.get(alt):
                        d["project_id"] = d[alt]
                        break
        if cls.startswith("SET_NODE_") or cls.startswith("SET_"):
            if not d.get("node_id"):
                for alt in ("node", "id", "node_key", "workstream_id"):
                    if d.get(alt):
                        d["node_id"] = d[alt]
                        break
            if not d.get("organizational_role") and d.get("role"):
                d["organizational_role"] = d["role"]
            if not d.get("resource_scope"):
                for alt in ("scope", "resources"):
                    if d.get(alt):
                        d["resource_scope"] = d[alt]
                        break
            if not d.get("execution_profile") and d.get("profile"):
                d["execution_profile"] = d["profile"]
            if not d.get("work_profile"):
                for alt in ("profile", "work_type"):
                    if d.get(alt) and not d.get("execution_profile"):
                        d["work_profile"] = d[alt]
                        break
            if "value" in d:
                field_map = {
                    "SET_NODE_ROLE": "organizational_role",
                    "SET_ROLE": "organizational_role",
                    "SET_NODE_RESOURCE_SCOPE": "resource_scope",
                    "SET_RESOURCE_SCOPE": "resource_scope",
                    "SET_NODE_EXECUTION_PROFILE": "execution_profile",
                    "SET_EXECUTION_PROFILE": "execution_profile",
                    "SET_NODE_WORK_PROFILE": "work_profile",
                    "SET_WORK_PROFILE": "work_profile",
                }
                target_field = field_map.get(cls)
                if target_field and not d.get(target_field):
                    d[target_field] = d["value"]


# Execution identities no orchestration decision may name (I-8): which
# provider, model, specialist or route runs a unit is decided downstream of
# the plan, by staffing and the routing policy.
EXECUTION_IDENTITY_KEYS = ("provider", "model", "route", "specialist",
                           "specialist_id", "specialist_handle", "handle")


def _validated_scope(value):
    """``(scope, None)`` for a ResourceScope in its canonical form, or
    ``(None, reason)`` when the value is not one."""
    from autobot.resource_scope import build_scope
    if not isinstance(value, list):
        return None, ("resource_scope must be a list of entries with kind,"
                      " identity, activity_class and constraints")
    try:
        return build_scope(value), None
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        return None, "resource_scope refused: %s" % exc


def validate_orchestration_decision(decision):
    """Validate the structure of one orchestration decision."""
    if not isinstance(decision, dict):
        raise OrchestrationDecisionError("decision must be a dict")
    cls = decision.get("class")
    if cls not in ORCHESTRATOR_DECISION_CLASSES:
        raise OrchestrationDecisionError(
            "unknown decision class %r" % cls)

    if cls == "CREATE_NODE" or cls == "CREATE_WORKSTREAM":
        if not (decision.get("node_key") or decision.get("workstream_key")):
            raise OrchestrationDecisionError(
                "%s requires node_key" % cls)
    elif cls == "CREATE_PROJECT":
        if not decision.get("objective_id"):
            raise OrchestrationDecisionError(
                "CREATE_PROJECT requires objective_id")
        if not decision.get("title"):
            raise OrchestrationDecisionError(
                "CREATE_PROJECT requires title")
    elif cls in ("SET_WORK_PROFILE", "SET_NODE_WORK_PROFILE"):
        wp = decision.get("work_profile")
        if not isinstance(wp, str) or wp not in VALID_PROFILES:
            raise OrchestrationDecisionError(
                "%s requires valid work_profile, got %r" % (cls, wp))
    elif cls in ("ADD_DEPENDENCY", "ADD_EDGE"):
        src = decision.get("source_node") or decision.get("source_workstream")
        tgt = decision.get("target_node") or decision.get("target_workstream")
        if not src:
            raise OrchestrationDecisionError(
                "%s requires source_node" % cls)
        if not tgt:
            raise OrchestrationDecisionError(
                "%s requires target_node" % cls)
        dk = decision.get("dependency_kind")
        if dk not in DEPENDENCY_KINDS:
            raise OrchestrationDecisionError(
                "%s requires valid dependency_kind, got %r" % (cls, dk))
    elif cls == "REQUEST_ENGINEERING_DECISION":
        if not decision.get("question"):
            raise OrchestrationDecisionError(
                "REQUEST_ENGINEERING_DECISION requires question")
    elif cls == "SET_NODE_REALIZATION_KIND":
        rk = decision.get("realization_kind")
        if rk not in REALIZATION_KINDS:
            raise OrchestrationDecisionError(
                "SET_NODE_REALIZATION_KIND requires valid realization_kind,"
                " got %r" % rk)
    elif cls in ("RETRY_UNIT", "REVISE_UNIT", "RETIRE_UNIT"):
        if not (decision.get("node_key") or decision.get("node_id")):
            raise OrchestrationDecisionError(
                "%s requires node_key" % cls)
        if cls == "REVISE_UNIT" and not (
                isinstance(decision.get("description"), str)
                and decision["description"].strip()):
            raise OrchestrationDecisionError(
                "REVISE_UNIT requires the new description")
    elif cls == "SEND_MESSAGE":
        if decision.get("withdraws") or decision.get("renews"):
            return decision
        if decision.get("kind") not in ("NOTICE", "QUESTION", "ANSWER"):
            raise OrchestrationDecisionError(
                "SEND_MESSAGE requires kind NOTICE, QUESTION or ANSWER")
        if not (isinstance(decision.get("body"), str)
                and decision["body"].strip()):
            raise OrchestrationDecisionError("SEND_MESSAGE requires a body")
        if not (decision.get("in_reply_to") or decision.get("to") ==
                "ENGINEER" or decision.get("scope") in ("unit", "line",
                                                        "run")):
            raise OrchestrationDecisionError(
                "SEND_MESSAGE requires in_reply_to, to ENGINEER, or a scope"
                " (unit, line or run)")
    elif cls == "ACKNOWLEDGE":
        ids = decision.get("message_ids")
        if not (isinstance(ids, list) and ids):
            raise OrchestrationDecisionError(
                "ACKNOWLEDGE requires message_ids")
        if not (isinstance(decision.get("reason"), str)
                and decision["reason"].strip()):
            raise OrchestrationDecisionError("ACKNOWLEDGE requires a reason")
    elif cls == "FORWARD_MESSAGE":
        if not (isinstance(decision.get("message_id"), str)
                and decision["message_id"].strip()):
            raise OrchestrationDecisionError(
                "FORWARD_MESSAGE requires message_id")
        if not (isinstance(decision.get("reason"), str)
                and decision["reason"].strip()):
            raise OrchestrationDecisionError(
                "FORWARD_MESSAGE requires a reason")
    elif cls == "PROPOSE_OBJECTIVE":
        from .candidates import CandidateError, validate as validate_candidate
        candidate = decision.get("candidate")
        if not isinstance(candidate, dict):
            raise OrchestrationDecisionError(
                "PROPOSE_OBJECTIVE requires the candidate")
        try:
            validate_candidate(dict(
                candidate, parent_objective_id=decision.get("objective_id")
                or candidate.get("parent_objective_id") or "unbound"))
        except CandidateError as exc:
            raise OrchestrationDecisionError("PROPOSE_OBJECTIVE: %s" % exc)
    elif cls == "REQUEST_RESEARCH":
        from .research_fabric import ResearchError, validate_request
        try:
            validate_request(decision)
        except ResearchError as exc:
            raise OrchestrationDecisionError("REQUEST_RESEARCH: %s" % exc)
    return decision


def validate_orchestration_decisions(decisions):
    """Validate a batch of orchestration decisions; the first that is not
    well formed raises."""
    return [validate_orchestration_decision(d) for d in decisions]


def decision_problem(decision):
    """Why one decision is not well formed, or None (D-TF-109)."""
    try:
        validate_orchestration_decision(decision)
    except (OrchestrationDecisionError, AttributeError, TypeError,
            ValueError) as exc:
        return str(exc) or type(exc).__name__
    return None


def mark_malformed(decisions):
    """D-TF-109: a model's answer as it is recorded. A decision that is not
    well formed stays in it, marked with the reason, and the application
    refuses it; before, it was dropped here: no record held it, and the
    Delegator, asked once per organizational state, was never told."""
    out = []
    for decision in decisions:
        # The mark is this function's word, never the model's.
        decision = {k: v for k, v in decision.items() if k != "malformed"}
        problem = decision_problem(decision)
        out.append(dict(decision, malformed=problem) if problem
                   else decision)
    return out


def _malformed_refusal(decision):
    """The result of a decision that is not well formed."""
    return {"decision_id": "orc_" + _decision_digest(decision)[:32],
            "class": decision.get("class"),
            "node_key": decision.get("node_key")
            or decision.get("workstream_key"),
            "status": "REFUSED", "malformed": True,
            "reason": "not well formed: %s" % decision["malformed"]}


# How many of a run's refusals are shown, and how many distinct ones may ask
# the Delegator again: a model that keeps writing new malformed decisions is
# not asked without end.
REFUSALS_SHOWN = 10
REFUSALS_ASKED = 10


def refused_decisions(plan, run, limit=REFUSALS_SHOWN):
    """D-TF-109: one run's decisions that were not applied and that no
    proposal row and no budget projection states, newest first, each
    distinct refusal (its class, unit and reason) once. ``asks`` is set on
    those that ask the Delegator again, the first ten of them: a malformed
    decision, a repair that names no unit of the run, and a refused
    objective candidate, since nothing else of the run's state changes when
    one is refused."""
    if plan is None or run is None:
        return []
    found, asked = {}, 0
    for row in plan.conn.execute(
            "SELECT objectives, application_results, recorded_utc FROM"
            " orchestration_reasoning WHERE application_results IS NOT NULL"
            " AND recorded_utc >= ? ORDER BY orchestration_cycle_id",
            (run.get("created_utc") or "",)).fetchall():
        try:
            objectives = json.loads(row["objectives"] or "[]")
            results = json.loads(row["application_results"] or "[]")
        except ValueError:
            continue
        if run.get("objective_id") not in (objectives or []):
            continue
        for r in results if isinstance(results, list) else []:
            if not isinstance(r, dict) or r.get("status") not in (
                    "REFUSED", "SKIPPED", "UNKNOWN") or \
                    r.get("proposal_id") or r.get("projection_id"):
                continue
            unit = r.get("node_key") or r.get("node_id")
            reason = r.get("reason") or r.get("note") or r["status"]
            refusal_id = "rf_" + _decision_digest(
                {"class": r.get("class"), "unit": unit,
                 "reason": reason})[:32]
            if refusal_id in found:
                continue
            asks = bool(r.get("malformed")) or r.get("class") in (
                "PROPOSE_OBJECTIVE", "RETRY_UNIT", "REVISE_UNIT",
                "RETIRE_UNIT")
            if asks:
                asked += 1
            found[refusal_id] = {
                "proposal_id": refusal_id, "class": r.get("class"),
                "node_key": unit, "reason": reason,
                "decided_utc": row["recorded_utc"],
                "asks": asks and asked <= REFUSALS_ASKED}
    # Those that ask stay in the view: one leaving it would ask again.
    newest = list(reversed(list(found.values())))
    kept = [r["proposal_id"] for r in newest if not r["asks"]][:limit]
    return [r for r in newest if r["asks"] or r["proposal_id"] in kept]


class OrchestratorPolicy:
    """The orchestration reasoning seam.

    Implementations return typed orchestration decisions for one
    OrchestratorPlanningView; they hold no authority handles.
    """

    policy_id = ORCHESTRATOR_POLICY_ID
    lenient_validation = False

    def interpret(self, view):
        """Given the orchestrator's planning view, return orchestration
        decisions: project creation, workstream layout, domain assignment,
        dependency specification, delegation to Engineer, completion."""
        raise NotImplementedError

    def should_delegate_to_engineer(self, view, project):
        """Determine whether a project requires Engineer reasoning.

        Returns True when the project contains engineering work that
        needs technical problem-solving beyond the Orchestrator's scope."""
        wp = project.get("work_profile")
        if wp == "ENGINEERING":
            return True
        workstreams = project.get("workstreams", [])
        return any(ws.get("work_profile") == "ENGINEERING"
                   for ws in workstreams)


class DeterministicOrchestratorPolicy(OrchestratorPolicy):
    """A test policy that returns pre-scripted orchestration decisions."""

    policy_id = "deterministic-orchestrator/v1"

    def __init__(self, decisions=None):
        self._decisions = list(decisions or [])

    def interpret(self, view):
        return list(self._decisions)


class PassthroughOrchestratorPolicy(OrchestratorPolicy):
    """Passes objectives directly to the Engineer unchanged.

    This is the transitional policy: the Orchestrator exists in the loop
    but all reasoning still flows through the Engineer. It preserves the
    exact pre-Orchestrator behavior while the integration is proven."""

    policy_id = "passthrough-orchestrator/v1"

    def interpret(self, view):
        return []

    def should_delegate_to_engineer(self, view, project):
        return True


class OrchestratorPlanningView:
    """Everything the Orchestrator reasons over, as plain data.

    Built from authority-accepted state, the intelligence store, and the
    Taskforce roster. The canonical view is now OrchestrationRun/Node
    oriented. Projects appear as optional bindings.
    """

    def __init__(self, objectives, projects, taskforce_state,
                 accepted_artifacts=None, findings=None,
                 failed_attempts=None, effect_outcomes=None,
                 work_profiles=None, resource_scopes=None,
                 execution_profiles=None, dependency_state=None,
                 runs=None, nodes=None, edges=None,
                 authority_bindings=None, engineering_bindings=None,
                 project_bindings=None, node_outputs=None,
                 unit_outcomes=None, refusals=None, open_problems=None,
                 closing=False, mail=None, follow_on=None, research=None):
        # Work order 7: the run's research questions as compact
        # corroboration views, with research capacity and budget.
        self.research = dict(research or {})
        # PROP-34, PROP-40: the run's mailbox (each open message) and the
        # notices the Delegator has in effect, with the time each has left.
        self.mail = dict(mail or {})
        # Work order 2026-12-02, phase 10: the objective candidates already
        # proposed from this run's objective, and what admission made of
        # them.
        self.follow_on = list(follow_on or [])
        self.objectives = list(objectives)
        self.projects = list(projects)
        self.taskforce = dict(taskforce_state) if taskforce_state else {}
        self.accepted_artifacts = list(accepted_artifacts or [])
        self.findings = list(findings or [])
        self.failed_attempts = list(failed_attempts or [])
        self.effect_outcomes = list(effect_outcomes or [])
        self.work_profiles = dict(work_profiles or {})
        self.resource_scopes = dict(resource_scopes or {})
        self.execution_profiles = dict(execution_profiles or {})
        self.dependency_state = dict(dependency_state or {})
        self.runs = list(runs or [])
        self.nodes = list(nodes or [])
        self.edges = list(edges or [])
        self.authority_bindings = list(authority_bindings or [])
        self.engineering_bindings = list(engineering_bindings or [])
        self.project_bindings = list(project_bindings or [])
        self.node_outputs = list(node_outputs or [])
        # DEC-15: the units that cannot move on their own, each with its
        # reason and the decisions it permits; and the Delegator's unit
        # decisions that were refused, with why (DEC-16).
        self.unit_outcomes = list(unit_outcomes or [])
        self.refusals = list(refusals or [])
        # DEC-33: the run's engineering problems a new unit could still
        # hit; DEC-36: the run cannot move by itself (asked once).
        self.open_problems = list(open_problems or [])
        self.closing = bool(closing)

    def for_objective(self, objective_id):
        """Return the view narrowed to one objective."""
        obj = next((o for o in self.objectives
                    if o.get("objective_id") == objective_id), None)
        if obj is None:
            return None
        projects = [p for p in self.projects
                    if p.get("objective_id") == objective_id]
        run_ids = {r.get("orchestration_id") for r in self.runs
                   if r.get("objective_id") == objective_id}
        return OrchestratorPlanningView(
            objectives=[obj],
            projects=projects,
            taskforce_state=self.taskforce,
            accepted_artifacts=[a for a in self.accepted_artifacts
                                if a.get("objective_id") == objective_id],
            findings=[f for f in self.findings
                      if f.get("objective_id") == objective_id],
            failed_attempts=[a for a in self.failed_attempts
                             if a.get("objective_id") == objective_id],
            effect_outcomes=self.effect_outcomes,
            work_profiles=self.work_profiles,
            resource_scopes=self.resource_scopes,
            execution_profiles=self.execution_profiles,
            dependency_state=self.dependency_state,
            runs=[r for r in self.runs
                  if r.get("objective_id") == objective_id],
            nodes=[n for n in self.nodes
                   if n.get("orchestration_id") in run_ids],
            edges=[e for e in self.edges
                   if e.get("orchestration_id") in run_ids],
            authority_bindings=self.authority_bindings,
            engineering_bindings=self.engineering_bindings,
            project_bindings=self.project_bindings,
            node_outputs=self.node_outputs,
            unit_outcomes=[o for o in self.unit_outcomes
                           if o.get("node_id") in {
                               n.get("node_id") for n in self.nodes
                               if n.get("orchestration_id") in run_ids}],
            refusals=self.refusals,
            open_problems=self.open_problems,
            closing=self.closing,
            mail=self.mail,
            follow_on=self.follow_on,
            research=self.research,
        )

    def to_dict(self):
        """Plain-data representation for the reasoning seam."""
        data = {
            "role": ORCHESTRATOR_ROLE,
            "mail": self.mail,
            "objectives": self.objectives,
            "projects": self.projects,
            "taskforce": self.taskforce,
            "accepted_artifacts": self.accepted_artifacts,
            "findings": self.findings,
            "failed_attempts": self.failed_attempts,
            "effect_outcomes": self.effect_outcomes,
            "work_profiles": self.work_profiles,
            "resource_scopes": self.resource_scopes,
            "execution_profiles": self.execution_profiles,
            "dependency_state": self.dependency_state,
            "runs": self.runs,
            "nodes": self.nodes,
            "edges": self.edges,
            "authority_bindings": self.authority_bindings,
            "engineering_bindings": self.engineering_bindings,
            "project_bindings": self.project_bindings,
            "node_outputs": self.node_outputs,
            "unit_outcomes": self.unit_outcomes,
            "refusals": self.refusals,
            "open_problems": self.open_problems,
            "closing": self.closing,
        }
        # Only when there are any: a view without candidates is shown, and
        # digested, exactly as before.
        if self.follow_on:
            data["follow_on"] = self.follow_on
        if self.research.get("views") or any(
                (self.research.get("capacity") or {}).get(k, {}).get(
                    "capacity") for k in ("INTERNAL", "BROWSER")):
            data["research"] = self.research
        return data


class OrchestratorService:
    """The Orchestrator's cycle mechanics.

    Each cycle:
    1. Build the OrchestratorPlanningView from accepted state
    2. Invoke the OrchestratorPolicy to interpret objectives
    3. For projects requiring engineering, delegate to the Engineer
    4. Return the combined orchestration + delegation decisions

    The service holds no authority handle. Its output is orchestration
    decisions that the driver integrates into the existing proposal path.
    """

    def __init__(self, plan, policy, clock=None):
        self.plan = plan
        self.policy = policy
        self.clock = clock
        self._last_cycle = None

    def build_view(self, objectives, projects, taskforce_state, **kwargs):
        return OrchestratorPlanningView(
            objectives=objectives,
            projects=projects,
            taskforce_state=taskforce_state,
            **kwargs)

    def _compute_organizational_digest(self, view):
        """Canonical digest over all state that can change an orchestration
        decision. Two materially different organizational states must
        produce different digests. Uses Run/Node state as primary."""
        state = self._digest_state(view)
        # DEC-15, I-16: an outcome that permits a decision asks the
        # Delegator once, as kind and reason only (no clock reading); a
        # refused unit decision asks it once more, with the reason. Both
        # enter only when present, so a state without them keeps the
        # digest it always had and is never asked again.
        outcomes = _outcome_digest_input(view.unit_outcomes)
        if outcomes:
            state["unit_outcomes"] = outcomes
        # D-TF-109: a refusal that only informs (asks False) asks nobody.
        refusals = sorted(r.get("proposal_id", "") for r in view.refusals
                          if isinstance(r, dict) and r.get("asks", True))
        if refusals:
            state["refusals"] = refusals
        # DEC-33, DEC-36: a change in the run's open engineering problems,
        # and the run's end state, ask the Delegator once each; neither
        # enters a digest when absent.
        problems = sorted((p.get("problem_id", ""), p.get("state", ""))
                          for p in view.open_problems if isinstance(p, dict))
        if problems:
            state["open_problems"] = problems
        if view.closing:
            state["closing"] = True
        # PROP-36 (DEC-46): a budget projection asks the Delegator once. A
        # refused plan created nothing, so without this the state would be
        # unchanged and the Delegator never shown why. Only when present.
        projections = sorted(
            p.get("projection_id", "") for r in view.runs
            if isinstance(r, dict) for p in (r.get("projections") or []))
        if projections:
            state["projections"] = projections
        # PROP-40 (I-9, I-16): each open message by its id, so a new message
        # asks the Delegator once (its delivery, QUEUED to DELIVERED, keeps
        # it open and asks nobody again); a pace or deadline signal is one
        # message, sent once (PROP-33). Only when present.
        mail = sorted(m.get("message_id", "")
                      for m in (view.mail or {}).get("messages") or []
                      if isinstance(m, dict))
        if mail:
            state["mail"] = mail
        # Phase 10: a candidate's admission (MINTED, LINKED, REFUSED) asks
        # the Delegator once. Only when present.
        follow_on = sorted((c.get("candidate_id", ""), c.get("status", ""))
                           for c in getattr(view, "follow_on", []) or []
                           if isinstance(c, dict))
        if follow_on:
            state["follow_on"] = follow_on
        # Work order 7: a new corroboration view (a packet arrived) asks the
        # Delegator once. Only when present.
        research = sorted(v.get("view_id", "") for v in (
            getattr(view, "research", {}) or {}).get("views") or []
            if isinstance(v, dict))
        if research:
            state["research"] = research
        return _decision_digest(state)

    def _digest_state(self, view):
        return dict({
            "objectives": sorted(
                (o.get("objective_id", ""), o.get("status", ""))
                for o in view.objectives),
            "runs": sorted(
                (r.get("orchestration_id", ""), r.get("mode", ""),
                 r.get("status", ""))
                for r in view.runs),
            "nodes": sorted(
                (n.get("node_id", ""), n.get("node_key", ""),
                 n.get("work_profile") or "", n.get("status") or "",
                 n.get("realization_kind") or "",
                 n.get("organizational_role") or "",
                 n.get("execution_profile") or "",
                 n.get("capability") or "")
                for n in view.nodes),
            "edges": sorted(
                (e.get("edge_id", ""), e.get("source_node_id", ""),
                 e.get("target_node_id", ""), e.get("status") or "",
                 e.get("dependency_kind") or "")
                for e in view.edges),
            "authority_bindings": sorted(
                (b.get("node_id", ""), b.get("sequence_id") or "",
                 b.get("status") or "")
                for b in view.authority_bindings),
            "projects": sorted(
                (p.get("project_id", ""), p.get("status", ""))
                for p in view.projects),
            "workstreams": sorted(
                (w.get("workstream_id", ""), w.get("workstream_key", ""),
                 w.get("work_profile") or "", w.get("status") or "",
                 w.get("execution_profile") or "")
                for p in view.projects
                for w in (p.get("workstreams") or [])),
            "dependencies": sorted(
                str(d) for d in (view.dependency_state or {}).items()),
            "accepted_artifacts": sorted(
                a.get("content_sha256", "") if isinstance(a, dict)
                else str(a) for a in view.accepted_artifacts),
            "node_outputs": sorted(
                (o.get("node_id", ""), o.get("output_kind", ""),
                 o.get("content_sha256") or "")
                for o in view.node_outputs),
            "findings": sorted(
                f.get("finding_id", "") if isinstance(f, dict)
                else str(f) for f in view.findings),
            "failed_attempts": sorted(
                a.get("attempt_id", "") if isinstance(a, dict)
                else str(a) for a in view.failed_attempts),
            "engineering": sorted(
                (b.get("node_id", ""), b.get("engineering_decision_id") or "",
                 b.get("verdict") or "")
                for b in view.engineering_bindings if isinstance(b, dict)),
            "taskforce": _taskforce_digest_input(view.taskforce),
        })

    def _answer(self, view, objectives):
        """The policy's decisions as they are recorded. A model's answer
        (lenient_validation) keeps a malformed decision, marked (D-TF-109);
        another policy's raises."""
        decisions = self.policy.interpret(view)
        if not decisions:
            return decisions
        _backfill_context(decisions, objectives)
        if self.policy.lenient_validation:
            return mark_malformed(
                [d for d in decisions if isinstance(d, dict)])
        return validate_orchestration_decisions(decisions)

    def run_cycle(self, objectives, projects, taskforce_state, **kwargs):
        """One orchestration cycle.

        Returns a report with orchestration decisions and which projects
        should be delegated to the Engineer for technical reasoning.

        Exactly-once semantics: if a durable reasoning record exists for
        the same organizational input digest AND its decisions have been
        applied, those decisions are not re-applied. If the input digest
        is new, the policy is invoked and decisions are recorded before
        application."""
        if not objectives:
            return {
                "orchestrator_cycle": True,
                "decisions": [],
                "delegate_to_engineer": [],
                "policy_id": self.policy.policy_id,
                "had_activity": False,
            }

        view = self.build_view(objectives, projects, taskforce_state,
                               **kwargs)

        input_digest = self._compute_organizational_digest(view)

        replayed = False
        already_applied = False
        if self.plan and hasattr(self.plan, "orchestration_for_digest"):
            existing = self.plan.orchestration_for_digest(input_digest)
            if existing is not None:
                decisions = json.loads(existing["decisions"])
                replayed = True
                already_applied = existing.get("application_results") \
                    is not None
            else:
                decisions = self._answer(view, objectives)
        else:
            decisions = self._answer(view, objectives)

        delegate = []
        for project in projects:
            if self.policy.should_delegate_to_engineer(view, project):
                delegate.append(project.get("project_id")
                                or project.get("title", "unnamed"))

        had_activity = bool(decisions) and not replayed
        # An answer is recorded before it is used, an empty one included,
        # when the policy reasons with a model: the same organizational
        # state is then never asked twice (I-9; 2026-11-27 an unrecorded
        # empty answer was asked again on every waiting step).
        record = had_activity or (
            not replayed
            and getattr(self.policy, "records_empty_answers", False))

        if record and self.plan and \
                hasattr(self.plan, "record_orchestration_reasoning"):
            from autobot.models import instant
            now = instant(self.clock.now()) if self.clock else None
            if now:
                self.plan.record_orchestration_reasoning(
                    input_digest=input_digest,
                    policy_id=self.policy.policy_id,
                    decisions_json=json.dumps(decisions, sort_keys=True),
                    now=now,
                    objectives=[o.get("objective_id")
                                for o in objectives])

        self._last_cycle = {
            "orchestrator_cycle": True,
            "decisions": decisions if not already_applied else [],
            "delegate_to_engineer": delegate,
            "policy_id": self.policy.policy_id,
            "input_digest": input_digest,
            "objectives_count": len(objectives),
            "projects_count": len(projects),
            "had_activity": had_activity,
            "replayed": replayed,
            "already_applied": already_applied,
        }
        return dict(self._last_cycle)


def _complete_projectless_objective(cur, objective_id, now):
    """Complete the objective of a run that COMPLETE_RUN has just
    completed, when nothing else realizes that objective.

    The Delegator's COMPLETE_RUN means "the objective is achieved"
    (orchestrator_policy.py). A project-bound run closes its objective
    together with its project. A run on the Coordinator's project-less path
    has no project, and until 2026-11-28 its objective stayed ACTIVE after
    the run completed: the Engineer never plans a routed objective, so only
    an operator's `objectives --close` ended it (run 2,
    obj-eng-20261128013329).

    The objective closes only when no other run of it is ACTIVE and no
    project of it is ACTIVE. Otherwise it stays ACTIVE and the reason is
    returned. The caller runs this only after can_complete_run has passed,
    and that check includes the objective's full obligations
    (closure._full_obligations), so this writer keeps the closure invariant.

    Returns (status, note): the objective's status after the call, and why
    it stays ACTIVE when it does."""
    active_runs = cur.execute(
        "SELECT COUNT(*) FROM orchestration_runs"
        " WHERE objective_id = ? AND status = 'ACTIVE'",
        (objective_id,)).fetchone()[0]
    if active_runs:
        return "ACTIVE", ("%d other run(s) of the objective are ACTIVE"
                          % active_runs)
    active_projects = cur.execute(
        "SELECT COUNT(*) FROM projects"
        " WHERE objective_id = ? AND status = 'ACTIVE'",
        (objective_id,)).fetchone()[0]
    if active_projects:
        return "ACTIVE", ("%d ACTIVE project(s) of the objective; a"
                          " project's completion closes it" % active_projects)
    cur.execute(
        "UPDATE objectives SET status = 'COMPLETE', completed_utc = ?"
        " WHERE objective_id = ? AND status = 'ACTIVE'",
        (now, objective_id))
    row = cur.execute(
        "SELECT status FROM objectives WHERE objective_id = ?",
        (objective_id,)).fetchone()
    return (row[0] if row is not None else None), None


class OrchestrationApplicator:
    """Apply validated orchestration decisions to durable organizational state.

    The Orchestrator produces typed decisions. This layer persists them
    to both the new OrchestrationNode model and the legacy workstream
    model (for backward compatibility with the existing driver and
    Taskforce paths).

    The Orchestrator itself holds no persistence handle.
    """

    def __init__(self, plan, orchestration_id=None, ro=None, store=None,
                 context=None, reasoning_digest=None, router=None,
                 mail_reasoning_id=None):
        self.plan = plan
        self.orchestration_id = orchestration_id
        self._ro = ro
        # PROP-40: the mail router the Delegator's mail goes through (the
        # driver's, which knows the names no message may carry, I-37).
        self._router = router
        # The record naming the mail this cycle's Delegator was shown
        # (mail_reasoning): every mail action these decisions take is
        # recorded under it.
        self._mail_reasoning = mail_reasoning_id
        # The Delegator cycle these decisions came from (its recorded
        # reasoning's input digest): what a declared part names as the
        # reasoning that created it (PROP-36).
        self._reasoning = reasoning_digest
        # The content store, read for a unit outcome's reason in words
        # (the receipt's missing evidence); outcomes derive without it.
        self._store = store
        # What an engineering problem's state needs (DEC-33, DEC-34): the
        # driver's own; a default one otherwise.
        if context is None:
            from .problems import ProblemContext
            context = ProblemContext(store=store)
        elif context.store is None:
            context.store = store
        self._context = context

    def end_run(self, now, reason):
        """DEC-36 (PROP-32): end a run nobody can move. The Delegator was
        asked once at this state and nothing moved: every unit not done is
        retired with ``reason`` (and what was stuck), and the run completes
        with its gaps named. A research unit no accepting review covers is
        named unreviewed instead of holding the run open (I-21, §22.10);
        one its review rejected, and a unit whose session admitted no
        command, are named the same way (B21). A run with a unit verified
        and awaiting publication authority is not ended: it waits
        (status WAITING, D-TF-92)."""
        from . import outcomes as units
        from .closure import DONE_NODE_STATES
        from .problems import stuck_outcomes
        run_id = self.orchestration_id
        run = self.plan.orchestration_run(run_id)
        if run is None or run.get("status") != "ACTIVE":
            return {"status": "SKIPPED", "reason": "the run is not active"}
        nodes = self.plan.orchestration_nodes(run_id)
        # D-TF-92 (O19): a unit whose verified candidate waits for a
        # publication permit is not stuck. The run waits at the authority
        # boundary: nothing of it is retired and it does not complete.
        waits = units.publication_waits(self.plan, self._ro, nodes,
                                        self._store)
        if waits:
            return {"status": "WAITING", "authority_waits": waits,
                    "reason": "%d unit(s) verified, awaiting publication"
                              " authority: %s" % (len(waits), ", ".join(
                                  w.get("node_key") or w["node_id"]
                                  for w in waits))}
        stuck = {o["node_id"]: o for o in stuck_outcomes(
            self.plan, self._ro, nodes, self._context)}
        retired = []
        for node in nodes:
            node = self.plan.orchestration_node(node["node_id"]) or node
            if node.get("status") in DONE_NODE_STATES:
                continue
            outcome = stuck.get(node["node_id"])
            why = reason
            if outcome is not None:
                why = "%s: %s (%s)" % (reason, outcome["label"],
                                       outcome["reason"])
                problem = outcome.get("problem")
                if problem:
                    why += "; engineering problem %s: %s" % (
                        problem["problem_id"], problem["words"])
                    if problem.get("note"):
                        why += " (%s)" % problem["note"]
            else:
                why = "%s: the unit was %s" % (reason, node.get("status"))
            decision = {"class": units.RETIRE_UNIT,
                        "node_key": node.get("node_key"), "rationale": why}
            proposal_id = units.decision_identity(
                units.RETIRE_UNIT, node, outcome, decision, "APPLIED")
            with self.plan.transaction() as cur:
                effect = units.retire_unit(self.plan, self._ro, cur, node,
                                           now)
                effect["by"] = "driver/end-state (DEC-36)"
                units.record_unit_decision(
                    self.plan, cur, units.RETIRE_UNIT, node, run, outcome,
                    decision, "APPLIED", now, effect=effect,
                    proposal_id=proposal_id)
            retired.append(node.get("node_key"))
        completion = self._apply_complete_run(
            {"class": "COMPLETE_RUN", "orchestration_id": run_id,
             "rationale": reason},
            "end-state:%s" % run_id, now, end_state=True)
        completion["retired_by_driver"] = retired
        return completion

    def apply(self, decisions, now):
        """Apply a batch of validated orchestration decisions.

        Returns a list of application results, one per decision.

        Builds a symbolic→database ID mapping as it goes so that
        BIND_NODE_TO_PROJECT and SET_NODE_* decisions can reference
        nodes and projects by the symbolic IDs the model assigned
        in earlier CREATE_NODE / CREATE_PROJECT decisions.

        PROP-36 (DEC-46): a batch that plans contract units is admitted
        only on a budget projection of the run's whole declared work graph.
        Refused, none of the batch's new units is created, nor any edge to
        or from one, and each says why.

        A decision marked malformed (D-TF-109) is refused with its reason
        and plans nothing."""
        self._batch_refs = {}
        projection = self._project(
            [normalize_decision(d) for d in decisions
             if not d.get("malformed")], now)
        refused = set(projection["new_units"]) \
            if projection and projection["verdict"] == "REFUSED" else set()
        results = []
        for decision in decisions:
            normalized = normalize_decision(decision)
            if normalized.get("malformed"):
                results.append(_malformed_refusal(normalized))
                continue
            self._resolve_batch_refs(normalized)
            if refused and _plans_refused_unit(normalized, refused):
                result = _projection_refusal(normalized, projection)
            else:
                result = self._apply_one(normalized, now)
                if projection and result.get("status") == "CREATED" and \
                        result.get("node_key") in projection["new_units"]:
                    result["projection_id"] = projection["projection_id"]
            self._capture_batch_refs(normalized, result)
            results.append(result)
        self._batch_refs = {}
        self._file_assessment_requests(results, now)
        return results

    def _project(self, decisions, now):
        """The batch's budget projection (PROP-36), recorded; None when it
        plans no contract unit or there is no run to plan in."""
        orch_id = self.orchestration_id
        if not orch_id or not hasattr(self.plan, "orchestration_run"):
            return None
        run = self.plan.orchestration_run(orch_id)
        if run is None or not run.get("objective_id"):
            return None
        from . import parts
        return parts.project_decomposition(
            self.plan, self._ro, run, decisions, now,
            reasoning=self._reasoning)

    def _file_assessment_requests(self, results, now):
        """PROP-2: every contract unit this batch created gets exactly one
        engineering request, filed here, deterministically, rather than
        left to the model. Filed after the whole batch, so the edges the
        batch added name the unit's inputs."""
        if not (hasattr(self.plan, "create_engineering_binding")
                and hasattr(self.plan, "orchestration_node")
                and hasattr(self.plan, "edges_for_node")):
            return
        from .engineer import (
            assessment_request, file_assessment_request, unit_inputs)
        for result in results:
            # Work order 7: each research unit a REQUEST_RESEARCH created is
            # a contract unit too, assessed like any other.
            if result.get("class") == "REQUEST_RESEARCH" and \
                    result.get("status") in ("CREATED", "EXISTS"):
                fresh = set(result.get("units_created") or [])
                filed = []
                for node_id, key in zip(result.get("node_ids") or [],
                                        result.get("node_keys") or []):
                    if key not in fresh:
                        continue
                    node = self.plan.orchestration_node(node_id)
                    if node is None:
                        continue
                    request = assessment_request(
                        node, unit_inputs(self.plan, node))
                    with self.plan.transaction() as cur:
                        file_assessment_request(self.plan, cur, request, now)
                    filed.append(request["request_id"])
                if filed:
                    result["engineering_request_ids"] = filed
                continue
            if result.get("class") not in ("CREATE_NODE", "REQUEST_REVIEW") \
                    or result.get("status") != "CREATED":
                continue
            node = self.plan.orchestration_node(result["node_id"])
            if node is None or node.get("realization_kind") != \
                    "TASK_CONTRACT":
                continue
            request = assessment_request(node, unit_inputs(self.plan, node))
            with self.plan.transaction() as cur:
                file_assessment_request(self.plan, cur, request, now)
            result["engineering_request_id"] = request["request_id"]

    def _capture_batch_refs(self, decision, result):
        """After a CREATE, record symbolic→database ID mapping."""
        if result.get("status") not in ("CREATED", "EXISTS"):
            return
        cls = decision.get("class", "")
        if cls in ("CREATE_NODE", "REQUEST_REVIEW"):
            sym = decision.get("id") or decision.get("node_key")
            db_id = result.get("node_id")
            if sym and db_id and sym != db_id:
                self._batch_refs[sym] = db_id
        elif cls == "CREATE_PROJECT":
            sym = decision.get("id") or decision.get("project_name") \
                or decision.get("name")
            db_id = result.get("project_id")
            if sym and db_id and sym != db_id:
                self._batch_refs[sym] = db_id

    def _resolve_batch_refs(self, decision):
        """Resolve symbolic IDs in a decision using the batch mapping."""
        if not self._batch_refs:
            return
        for field in ("node_id", "project_id"):
            val = decision.get(field)
            if val and val in self._batch_refs:
                decision[field] = self._batch_refs[val]

    def _resolve_node_ref(self, ref, orchestration_id):
        """Resolve a node reference to a node_id.

        Accepts either a node_id (returned as-is) or a node_key
        (looked up within the given run). This lets the Opus
        Orchestrator use node_keys in ADD_EDGE decisions for nodes
        it created in the same batch."""
        if hasattr(self.plan, "orchestration_node"):
            node = self.plan.orchestration_node(ref)
            if node is not None:
                return ref
        if orchestration_id and \
                hasattr(self.plan, "orchestration_nodes"):
            for n in self.plan.orchestration_nodes(orchestration_id):
                if n.get("node_key") == ref:
                    return n["node_id"]
        return ref

    def _apply_one(self, decision, now):
        cls = decision["class"]
        decision_id = "orc_" + _decision_digest(decision)[:32]

        # I-8: an orchestration decision names no provider, model,
        # specialist or route. A name it carries is dropped — never applied,
        # never persisted — and the rest of the decision stands, so a unit
        # is not lost to a stray field (2026-11-27: the seven-stream
        # objective asked the Delegator to name a specialist for each unit,
        # and refusing the whole decision would have dropped the unit).
        named = [key for key in EXECUTION_IDENTITY_KEYS if decision.get(key)]
        if named:
            decision = {key: value for key, value in decision.items()
                        if key not in EXECUTION_IDENTITY_KEYS}
        result = self._apply_class(cls, decision, decision_id, now)
        if named:
            result["dropped"] = named
            note = ("dropped %s: an orchestration decision names no"
                    " provider, model, specialist or route"
                    % ", ".join(named))
            result["note"] = "%s; %s" % (result["note"], note) \
                if result.get("note") else note
        return result

    def _apply_class(self, cls, decision, decision_id, now):
        if cls == "CREATE_PROJECT":
            return self._apply_create_project(decision, decision_id, now)
        elif cls == "CREATE_NODE":
            return self._apply_create_node(decision, decision_id, now)
        elif cls == "ADD_EDGE":
            return self._apply_add_edge(decision, decision_id, now)
        elif cls in ("SET_NODE_WORK_PROFILE", "SET_WORK_PROFILE"):
            return self._apply_set_node_dimension(
                decision, decision_id, "work_profile", now)
        elif cls in ("SET_NODE_RESOURCE_SCOPE", "SET_RESOURCE_SCOPE"):
            return self._apply_set_node_dimension(
                decision, decision_id, "resource_scope", now)
        elif cls in ("SET_NODE_EXECUTION_PROFILE", "SET_EXECUTION_PROFILE"):
            return self._apply_set_node_dimension(
                decision, decision_id, "execution_profile", now)
        elif cls in ("SET_NODE_ROLE", "SET_ROLE"):
            return self._apply_set_node_dimension(
                decision, decision_id, "organizational_role", now)
        elif cls == "SET_NODE_REALIZATION_KIND":
            return self._apply_set_node_dimension(
                decision, decision_id, "realization_kind", now)
        elif cls in ("COMPLETE_NODE", "COMPLETE_WORKSTREAM"):
            return self._apply_complete_node(
                decision, decision_id, now)
        elif cls in ("COMPLETE_RUN", "COMPLETE_PROJECT"):
            return self._apply_complete_run(
                decision, decision_id, now)
        elif cls == "BIND_NODE_TO_PROJECT":
            return self._apply_bind_to_project(
                decision, decision_id, now)
        elif cls == "REQUEST_ENGINEERING_DECISION":
            return self._apply_engineering_request(
                decision, decision_id, now)
        elif cls == "REQUEST_CAPABILITY":
            return self._apply_capability_request(
                decision, decision_id, now)
        elif cls == "REQUEST_REVIEW":
            return self._apply_review_request(
                decision, decision_id, now)
        elif cls in ("RESTRUCTURE_RUN", "RESTRUCTURE_PROJECT"):
            return self._apply_restructure(
                decision, decision_id, now)
        elif cls in ("RETRY_UNIT", "REVISE_UNIT", "RETIRE_UNIT"):
            return self._apply_unit_decision(cls, decision, decision_id, now)
        elif cls == "SEND_MESSAGE":
            return self._apply_send_message(decision, decision_id, now)
        elif cls == "ACKNOWLEDGE":
            return self._apply_acknowledge(decision, decision_id, now)
        elif cls == "FORWARD_MESSAGE":
            return self._apply_forward(decision, decision_id, now)
        elif cls == "PROPOSE_OBJECTIVE":
            return self._apply_propose_objective(decision, decision_id, now)
        elif cls == "REQUEST_RESEARCH":
            return self._apply_research_request(decision, decision_id, now)
        return {"decision_id": decision_id, "class": cls,
                "status": "UNKNOWN"}

    def _apply_research_request(self, decision, decision_id, now,
                                created_by="ORCHESTRATOR"):
        """REQUEST_RESEARCH (work order 7): record one ResearchQuestion and
        create one research unit per requested stream. Each unit is an
        ordinary TASK_CONTRACT unit (work profile RESEARCH, capability
        research, the stream's role), so its stream session runs on the
        authority path like any other. The question's identity is a digest
        of the objective, the run, the question, its subquestions and its
        streams: the same request again (a replay, or the same intent after
        a restart) converges on the same question and the same units. The
        research budget decides whether a new question fits; the
        engineering budget is never spent on research."""
        from . import research_fabric as rf
        from .proposals_util import canonical_json_digest
        orch_id = self.orchestration_id or decision.get("orchestration_id")
        refusal = {"decision_id": decision_id, "class": "REQUEST_RESEARCH",
                   "status": "REFUSED"}
        run = self.plan.orchestration_run(orch_id) \
            if orch_id and hasattr(self.plan, "orchestration_run") else None
        if run is None or not run.get("objective_id"):
            refusal["reason"] = "REQUEST_RESEARCH needs a run to research in"
            return refusal
        try:
            request = rf.validate_request(decision)
        except rf.ResearchError as exc:
            refusal["reason"] = str(exc)
            return refusal
        objective_id = run["objective_id"]
        _bid, budget = rf.budget(self.plan, objective_id)
        qid = rf.question_id_of(rf.question_payload(
            objective_id, orch_id, request, _bid))
        existing = rf.question(self.plan, qid)
        if existing is None:
            why = rf.budget_refusal(self.plan, objective_id, request)
            if why:
                refusal["reason"] = "the research budget refused it: %s" % why
                refusal["question_key"] = request["question_key"]
                return refusal
        created, keys, ids = [], [], []
        with self.plan.transaction() as cur:
            question_id, fresh = rf.record_question(
                self.plan, cur, objective_id, orch_id, request, created_by,
                decision_id, now)
        row = rf.question(self.plan, question_id)
        with self.plan.transaction() as cur:
            for stream_id in request["streams"]:
                stream = rf.STREAMS_BY_ID[stream_id]
                key = rf.unit_key(request["question_key"], stream_id)
                node_id = "nd_" + canonical_json_digest({
                    "run": orch_id, "key": key})[:32]
                if self.plan.orchestration_node(node_id) is None:
                    created.append(key)
                self.plan.create_orchestration_node(
                    cur, node_id, orch_id, key, now,
                    title="%s: %s" % (stream["theme"],
                                      request["question"][:80]),
                    description=rf.unit_description(row, stream_id),
                    work_profile="RESEARCH",
                    organizational_role=stream["role"],
                    realization_kind="TASK_CONTRACT",
                    capability=rf.CAPABILITY,
                    created_by_decision=decision_id)
                rf.record_unit(cur, node_id, question_id, stream_id, key,
                               now)
                keys.append(key)
                ids.append(node_id)
        return {"decision_id": decision_id, "class": "REQUEST_RESEARCH",
                "status": "CREATED" if fresh else "EXISTS",
                "question_id": question_id,
                "question_key": request["question_key"],
                "budget_id": _bid, "node_keys": keys, "node_ids": ids,
                "units_created": created,
                "note": "research budget %s: %s" % (
                    _bid, ", ".join("%s %s" % (k, v) for k, v in sorted(
                        budget["limits"].items())))}

    def _apply_propose_objective(self, decision, decision_id, now):
        """PROPOSE_OBJECTIVE (work order 2026-12-02, phase 10): the
        Delegator records an ObjectiveCandidate from findings of its own
        run. It creates no work and no objective; deterministic admission
        (``candidates.admit_candidates``) decides what becomes of it."""
        from . import candidates
        run = self.plan.orchestration_run(self.orchestration_id) \
            if self.orchestration_id else None
        parent = (run or {}).get("objective_id") \
            or decision.get("objective_id")
        candidate = dict(decision.get("candidate") or {},
                         parent_objective_id=parent)
        try:
            row = candidates.propose(
                self.plan, candidate, "ORCHESTRATOR",
                "orchestration:%s" % (self._reasoning or decision_id), now)
        except candidates.CandidateError as exc:
            return {"decision_id": decision_id, "class": "PROPOSE_OBJECTIVE",
                    "status": "REFUSED", "reason": str(exc)}
        return {"decision_id": decision_id, "class": "PROPOSE_OBJECTIVE",
                "status": "APPLIED", "candidate_id": row["candidate_id"]}

    # -- mail (PROP-40, DEC-50) ------------------------------------------
    def _mail(self):
        if self._router is None:
            from . import mail
            self._router = mail.Router(self.plan)
        return self._router

    def _apply_send_message(self, decision, decision_id, now):
        """SEND_MESSAGE: the Delegator answers a message (``in_reply_to``,
        to its sender), asks the Engineer (``to`` ENGINEER), tells a scope a
        NOTICE or QUESTION (``scope`` unit by node key, line by
        "capability:role", or run), or renews or withdraws its notice. An
        answer closes the message it answers. The router refuses what the
        policy forbids, with the reason."""
        from . import mail
        router = self._mail()
        run_id = self.orchestration_id
        sender = mail.principal("ORCHESTRATOR", run_id)
        result = {"decision_id": decision_id, "class": "SEND_MESSAGE"}
        try:
            if decision.get("withdraws"):
                router.withdraw(now, sender, decision["withdraws"],
                                decision.get("reason") or decision.get(
                                    "body"))
                return dict(result, status="APPLIED",
                            note="notice %s withdrawn"
                                 % decision["withdraws"])
            if decision.get("renews"):
                until = router.renew(now, sender, decision["renews"])
                return dict(result, status="APPLIED",
                            note="notice %s renewed until %s"
                                 % (decision["renews"], until))
        except mail.MailError as exc:
            return dict(result, status="REJECTED", note=str(exc))
        kind, body = decision.get("kind") or "ANSWER", decision["body"]
        replied = None
        extra = {"requires_response": decision.get("requires_response")
                 if isinstance(decision.get("requires_response"), bool)
                 else None,
                 "subject": decision.get("subject")
                 if isinstance(decision.get("subject"), str) else None,
                 "reasoning_id": self._mail_reasoning,
                 "origin": {"kind": "decision", "decision_id": decision_id,
                            "reasoning_id": self._mail_reasoning}}
        if decision.get("in_reply_to"):
            replied = self.plan.conn.execute(
                "SELECT * FROM mail_messages WHERE message_id = ? AND"
                " mailbox = ?", (decision["in_reply_to"], sender)).fetchone() \
                if mail._has_tables(self.plan) else None
            if replied is None:
                return dict(result, status="REJECTED",
                            note="no message %s in this run's mailbox"
                                 % decision["in_reply_to"])
            # The router sends a reply to whoever sent the message (a
            # forward's first sender) and disposes of it (RESPONDED).
            out = router.send(now, sender, kind, body,
                              in_reply_to=replied["message_id"],
                              action="ANSWER", **extra)
        elif decision.get("to") == "ENGINEER":
            run = self.plan.orchestration_run(run_id) or {}
            out = router.send(now, sender, kind, body,
                              recipient=mail.principal(
                                  "ENGINEER", run.get("objective_id")),
                              **extra)
        else:
            scope, target = decision.get("scope"), decision.get("target")
            if scope == "unit":
                node = next((n for n in self.plan.orchestration_nodes(run_id)
                             if n.get("node_key") == target), None)
                if node is None:
                    return dict(result, status="REJECTED",
                                note="no unit %r in this run" % (target,))
                target = node["node_id"]
            elif scope == "line":
                target = "%s:%s" % (run_id, target)
            elif scope == "run":
                target = run_id
            out = router.send(now, sender, kind, body, scope=scope,
                              target=target, **extra)
        if out["refused"] and not [m for m in out["messages"]]:
            return dict(result, status="REJECTED", note=out["refused"])
        return dict(result, status="REJECTED" if out["refused"] and len(
            out["messages"]) == 1 else "APPLIED",
            messages=out["messages"], notice_id=out["notice_id"],
            note=out["refused"])

    def _apply_acknowledge(self, decision, decision_id, now):
        """ACKNOWLEDGE: close messages of this run's mailbox with a reason
        and no action."""
        from . import mail
        router = self._mail()
        mailbox = mail.principal("ORCHESTRATOR", self.orchestration_id)
        open_ids = {m["message_id"] for m in router.mailbox(mailbox)}
        closed, refused = [], []
        for mid in decision["message_ids"]:
            if mid in open_ids:
                router.close(now, mid, mail.ACKNOWLEDGED, decision["reason"],
                             actor=mailbox,
                             reasoning_id=self._mail_reasoning)
                closed.append(mid)
            else:
                refused.append(mid)
        return {"decision_id": decision_id, "class": "ACKNOWLEDGE",
                "status": "APPLIED" if closed else "REJECTED",
                "closed": closed,
                "note": "not open in this run's mailbox: %s"
                        % ", ".join(refused) if refused else None}

    def _apply_forward(self, decision, decision_id, now):
        """FORWARD_MESSAGE: a message of this run's mailbox goes on to the
        Engineer of its objective, with its provenance (mail.forward): the
        original stays as it was and becomes FORWARDED."""
        from . import mail
        router = self._mail()
        sender = mail.principal("ORCHESTRATOR", self.orchestration_id)
        run = self.plan.orchestration_run(self.orchestration_id) or {}
        result = {"decision_id": decision_id, "class": "FORWARD_MESSAGE"}
        try:
            out = router.forward(now, sender, decision["message_id"],
                                 mail.principal("ENGINEER",
                                                run.get("objective_id")),
                                 decision["reason"],
                                 reasoning_id=self._mail_reasoning)
        except mail.MailError as exc:
            return dict(result, status="REJECTED", note=str(exc))
        return dict(result, status="APPLIED", messages=[out["message_id"]],
                    forward_id=out["forward_id"])

    def _apply_unit_decision(self, cls, decision, decision_id, now):
        """DEC-16 to DEC-19: one of the Delegator's repairs of a unit that
        cannot move on its own. It applies only when the unit's outcome
        permits it and, for RETRY_UNIT and REVISE_UNIT, while the
        objective's repairs budget lasts (I-24). Otherwise it is refused
        with the reason, recorded, and shown in the Delegator's next view.
        Applied or refused, the decision is a durable proposal row."""
        from . import outcomes as units
        orch_id = self.orchestration_id or decision.get("orchestration_id")
        ref = decision.get("node_key") or decision.get("node_id")
        result = {"decision_id": decision_id, "class": cls}
        run = self.plan.orchestration_run(orch_id) \
            if orch_id and hasattr(self.plan, "orchestration_run") else None
        node = self.plan.orchestration_node(
            self._resolve_node_ref(ref, orch_id)) \
            if run is not None and ref else None
        if run is None or node is None or \
                node.get("orchestration_id") != orch_id:
            result.update(status="REFUSED",
                          reason="%s names no unit of this run (%r)"
                                 % (cls, ref))
            return result
        result.update(node_id=node["node_id"], node_key=node.get("node_key"))
        # DEC-33: what a stuck unit permits follows its engineering
        # problem's state, exactly as the Delegator's view showed it.
        from .problems import stuck_outcomes
        outcome = next((o for o in stuck_outcomes(
            self.plan, self._ro, self.plan.orchestration_nodes(orch_id),
            self._context) if o["node_id"] == node["node_id"]), None)
        # A research unit's retry or revision is a research attempt: the
        # research budget limits it, per question and stream, and it spends
        # none of the objective's engineering repairs (C39).
        from . import research_fabric as rf
        headroom, budget = None, units.REPAIRS_BUDGET
        if cls in units.REPAIR_CLASSES:
            research = rf.unit_of_node(self.plan, node["node_id"])
            if research is not None:
                headroom = rf.research_attempts_left(
                    self.plan, run["objective_id"], research["question_id"],
                    research["stream_id"])
                budget = units.RESEARCH_ATTEMPTS_BUDGET
            else:
                headroom = self.plan.budget_headroom(run["objective_id"],
                                                     "repairs")
        why = units.refusal(cls, node, outcome, headroom, budget=budget)
        if outcome is not None:
            result["outcome"] = outcome["outcome"]
        if why is not None:
            with self.plan.transaction() as cur:
                result["proposal_id"] = units.record_unit_decision(
                    self.plan, cur, cls, node, run, outcome, decision,
                    "REJECTED", now, note=why)
            result.update(status="REFUSED", reason=why)
            return result
        proposal_id = units.decision_identity(cls, node, outcome, decision,
                                              "APPLIED")
        # PROP-36: a revision may restate the unit's parts. A malformed
        # restatement leaves them as they are, and the effect says why.
        restated, parts_note = None, None
        if cls == units.REVISE_UNIT and decision.get("parts") is not None:
            from . import parts
            restated, why = parts.validate_parts(decision["parts"])
            if why is None and restated:
                why = parts.check_takeovers(self.plan, orch_id, restated)
            if why is not None:
                restated, parts_note = None, "parts refused: %s" % why
        with self.plan.transaction() as cur:
            if cls == units.RETRY_UNIT:
                effect = units.retry_unit(self.plan, self._ro, cur, node,
                                          outcome, proposal_id, now)
            elif cls == units.REVISE_UNIT:
                effect = units.revise_unit(self.plan, self._ro, cur, node,
                                           outcome, decision, now)
                if restated is not None:
                    from . import parts
                    effect["parts"] = parts.revise(cur, node, restated,
                                                   proposal_id, now)
                elif parts_note:
                    effect["parts_note"] = parts_note
            else:
                effect = units.retire_unit(self.plan, self._ro, cur, node,
                                           now)
            units.record_unit_decision(
                self.plan, cur, cls, node, run, outcome, decision, "APPLIED",
                now, effect=effect, proposal_id=proposal_id)
        if cls == units.REVISE_UNIT:
            # The revised instruction is a new engineering request: the
            # Engineer block assesses it before anything is admitted.
            from .engineer import file_assessment_request, unit_request
            revised = self.plan.orchestration_node(node["node_id"])
            request = unit_request(self.plan, revised)
            with self.plan.transaction() as cur:
                file_assessment_request(self.plan, cur, request, now)
            effect["engineering_request_id"] = request["request_id"]
        result.update(status="APPLIED", proposal_id=proposal_id,
                      effect=effect)
        return result

    def _apply_create_project(self, decision, decision_id, now):
        objective_id = decision["objective_id"]
        title = decision["title"]
        solution = decision.get("solution", "")
        with self.plan.transaction() as cur:
            project, created = self.plan.open_project(
                cur, objective_id, title, solution,
                "IMPLICIT", decision_id, now)
        return {"decision_id": decision_id, "class": "CREATE_PROJECT",
                "status": "CREATED" if created else "EXISTS",
                "project_id": project["project_id"],
                "opened_by_orchestrator": True}

    def _apply_create_node(self, decision, decision_id, now):
        from .proposals_util import canonical_json_digest
        node_key = decision.get("node_key") \
            or decision.get("workstream_key")
        wp = decision.get("work_profile")
        ep = decision.get("execution_profile")
        rs = decision.get("resource_scope")
        scope_note = None
        if rs is not None:
            rs, scope_note = _validated_scope(rs)
        role = decision.get("organizational_role")
        rk = decision.get("realization_kind")
        cap = decision.get("capability")
        cp = decision.get("completion_policy")
        project_id = decision.get("project_id")

        orch_id = self.orchestration_id or decision.get("orchestration_id")

        if orch_id:
            node_id = "nd_" + canonical_json_digest({
                "run": orch_id, "key": node_key,
            })[:32]
            # PROP-36 (DEC-46): the unit's declared parts, recorded with
            # it. A malformed declaration does not lose the unit: it is
            # created without parts and the note says why.
            declared, parts_note = self._declared_parts(
                decision, orch_id, node_id)
            with self.plan.transaction() as cur:
                node = self.plan.create_orchestration_node(
                    cur, node_id, orch_id, node_key, now,
                    title=decision.get("title"),
                    description=decision.get("description"),
                    work_profile=wp, organizational_role=role,
                    realization_kind=rk, capability=cap,
                    resource_scope=rs, execution_profile=ep,
                    completion_policy=cp,
                    created_by_decision=decision_id)
                part_ids = []
                if declared:
                    from . import parts
                    run = self.plan.orchestration_run(orch_id) \
                        if hasattr(self.plan, "orchestration_run") else None
                    part_ids = parts.declare(
                        cur, {"node_id": node_id, "orchestration_id": orch_id,
                              "node_key": node_key},
                        declared, decision_id, now,
                        reasoning=self._reasoning,
                        objective_id=(run or {}).get("objective_id"))
            result = {"decision_id": decision_id, "class": "CREATE_NODE",
                      "status": "CREATED", "node_id": node_id,
                      "node_key": node_key}
            if part_ids:
                result["parts"] = part_ids
            notes = [n for n in (scope_note, parts_note) if n]
            if notes:
                result["note"] = "; ".join(notes)
        else:
            result = {"decision_id": decision_id, "class": "CREATE_NODE",
                      "status": "SKIPPED",
                      "note": "no orchestration_id available"}

        if project_id and hasattr(self.plan, "add_workstream"):
            with self.plan.transaction() as cur:
                ws = self.plan.add_workstream(
                    cur, project_id, node_key, decision_id, now,
                    work_profile=wp, organizational_role=role,
                    resource_scope=rs, execution_profile=ep,
                    completion_policy=cp)
            result["workstream_id"] = ws["workstream_id"]

        return result

    def _declared_parts(self, decision, orch_id, node_id):
        """``(parts, note)``: the decision's declared parts in canonical
        form (none when it declares none), or no parts and why they were
        refused. A unit that exists already keeps its parts: only a
        REVISE_UNIT changes them."""
        raw = decision.get("parts")
        if raw is None:
            return [], None
        from . import parts
        if self.plan.orchestration_node(node_id) is not None:
            return [], ("parts not changed: the unit exists, and only"
                        " REVISE_UNIT restates its parts")
        declared, why = parts.validate_parts(raw)
        if why is None and declared:
            why = parts.check_takeovers(self.plan, orch_id, declared)
        if why is not None:
            return [], "parts refused: %s" % why
        return declared, None

    def _apply_add_edge(self, decision, decision_id, now):
        source = decision.get("source_node") \
            or decision.get("source_workstream")
        target = decision.get("target_node") \
            or decision.get("target_workstream")
        kind = decision["dependency_kind"]
        orch_id = self.orchestration_id or decision.get("orchestration_id")
        if orch_id:
            source = self._resolve_node_ref(source, orch_id)
            target = self._resolve_node_ref(target, orch_id)

        if orch_id and hasattr(self.plan, "create_orchestration_edge"):
            from .proposals_util import canonical_json_digest
            edge_id = "oe_" + canonical_json_digest({
                "source": source, "target": target, "kind": kind,
            })[:32]
            with self.plan.transaction() as cur:
                self.plan.create_orchestration_edge(
                    cur, edge_id, orch_id, source, target, kind)

        if hasattr(self.plan, "add_workstream_dependency"):
            try:
                with self.plan.transaction() as cur:
                    self.plan.add_workstream_dependency(
                        cur, source, target, kind)
            except Exception:
                pass

        return {"decision_id": decision_id, "class": "ADD_EDGE",
                "status": "CREATED",
                "source": source, "target": target}

    def _apply_set_node_dimension(self, decision, decision_id, field, now):
        node_id = decision.get("node_id") or decision.get("workstream_id")
        if node_id:
            node_id = self._resolve_node_ref(
                node_id, self.orchestration_id)
        value = decision.get(field)
        if not node_id or value is None:
            return {"decision_id": decision_id, "class": decision["class"],
                    "status": "SKIPPED",
                    "note": "missing node_id or value"}
        if field == "resource_scope":
            value, reason = _validated_scope(value)
            if value is None:
                return {"decision_id": decision_id,
                        "class": decision["class"], "status": "REFUSED",
                        "node_id": node_id, "reason": reason}
        # A role decision may carry the capability the role is for; both
        # are the unit's (2026-11-27: the capability was dropped).
        extra = {}
        if field == "organizational_role" and decision.get("capability"):
            extra["capability"] = decision["capability"]

        # The decision is applied when it set a unit (or a v1 workstream),
        # and only then: a unit there is none of, or a write that failed, is
        # refused with its reason (D-TF-109: nothing disappears silently).
        changed, why = 0, "there is no unit %s" % node_id
        if hasattr(self.plan, "update_node_dimension"):
            try:
                with self.plan.transaction() as cur:
                    changed = self.plan.update_node_dimension(
                        cur, node_id, field, value)
                    for extra_field, extra_value in extra.items():
                        self.plan.update_node_dimension(
                            cur, node_id, extra_field, extra_value)
            except sqlite3.Error as exc:
                changed, why = 0, "it could not be set (%s)" % exc

        serialized = json.dumps(value, sort_keys=True) \
            if isinstance(value, (list, dict)) else value
        try:
            with self.plan.transaction() as cur:
                cur.execute(
                    "UPDATE project_workstreams SET %s = ?"
                    " WHERE workstream_id = ?" % field,
                    (serialized, node_id))
                changed += cur.rowcount
        except sqlite3.OperationalError:
            pass    # a dimension a v1 workstream does not have

        if not changed:
            return {"decision_id": decision_id, "class": decision["class"],
                    "status": "REFUSED", "node_id": node_id, "reason": why}
        return {"decision_id": decision_id, "class": decision["class"],
                "status": "APPLIED", "node_id": node_id,
                "field": field, "value": value}

    def _apply_complete_node(self, decision, decision_id, now):
        node_id = decision.get("node_id") or decision.get("workstream_id")
        if node_id:
            node_id = self._resolve_node_ref(
                node_id, self.orchestration_id)
        if not node_id:
            return {"decision_id": decision_id,
                    "class": "COMPLETE_NODE",
                    "status": "SKIPPED", "note": "missing node_id"}

        if self.plan:
            from .closure import can_complete_node
            eligible, reason = can_complete_node(
                self.plan, self._ro, node_id)
            if not eligible:
                return {"decision_id": decision_id,
                        "class": "COMPLETE_NODE",
                        "status": "REFUSED", "reason": reason}

        if hasattr(self.plan, "update_node_status"):
            with self.plan.transaction() as cur:
                self.plan.update_node_status(
                    cur, node_id, "COMPLETED", now)

        try:
            with self.plan.transaction() as cur:
                cur.execute(
                    "UPDATE project_workstreams SET status = 'COMPLETED'"
                    " WHERE workstream_id = ? AND status != 'COMPLETED'",
                    (node_id,))
        except Exception:
            pass

        return {"decision_id": decision_id, "class": "COMPLETE_NODE",
                "status": "APPLIED", "node_id": node_id}

    def _apply_complete_run(self, decision, decision_id, now,
                            end_state=False):
        """COMPLETE_RUN. ``end_state`` is the driver's own completion of a
        run nobody can move (``end_run``, DEC-36), never a Delegator's."""
        run_id = decision.get("orchestration_id") \
            or decision.get("run_id") or decision.get("project_id") \
            or self.orchestration_id
        if not run_id:
            # A completion that names no run completes nothing; it is
            # refused, never reported as applied (2026-11-27).
            return {"decision_id": decision_id, "class": "COMPLETE_RUN",
                    "status": "REFUSED",
                    "reason": "COMPLETE_RUN names no run"}

        closure_checked = False
        unreviewed = []
        rejected = []
        blocked = []
        unreviewed_changes = []
        rejected_changes = []
        if run_id and self.plan and self._ro:
            from .closure import (CHANGE_REJECTED, CHANGE_UNREVIEWED,
                                  can_complete_run, no_command_units,
                                  rejected_research_units, reviewed_changes,
                                  unreviewed_research_units)
            eligible, reason, objective_id = can_complete_run(
                self.plan, self._ro, run_id, end_state=end_state,
                store=self._store)
            if not eligible:
                return {"decision_id": decision_id,
                        "class": "COMPLETE_RUN",
                        "status": "REFUSED",
                        "reason": reason}
            closure_checked = True
            if end_state:
                run_nodes = self.plan.orchestration_nodes(run_id)
                unreviewed = [n.get("node_key") or n["node_id"]
                              for n in unreviewed_research_units(
                                  self.plan, run_nodes)]
                # B21: named in the completion, as unreviewed research is.
                rejected = [{"node_key": r["node"].get("node_key"),
                             "review": r["review_key"]}
                            for r in rejected_research_units(
                                self.plan, run_nodes)]
                blocked = [b["node"].get("node_key")
                           for b in no_command_units(
                               self.plan, self._ro, self._store, run_nodes)]
                # D-TF-100: source changes, as research is.
                changes = reviewed_changes(self.plan, run_nodes)
                unreviewed_changes = [
                    c["node"].get("node_key") or c["node"]["node_id"]
                    for c in changes if c["state"] == CHANGE_UNREVIEWED]
                rejected_changes = [
                    {"node_key": c["node"].get("node_key"),
                     "review": c["review_key"]}
                    for c in changes if c["state"] == CHANGE_REJECTED]
        elif run_id and self.plan:
            objective_id = decision.get("objective_id")
            if self._ro is None:
                return {"decision_id": decision_id,
                        "class": "COMPLETE_RUN",
                        "status": "REFUSED",
                        "reason": "no authority connection for closure check"}
        else:
            objective_id = decision.get("objective_id")

        project_id = decision.get("project_id")
        objective_status = objective_note = None
        outcome = self._run_outcome(
            run_id, objective_id, decision_id, now, end_state,
            rejected + rejected_changes, unreviewed + unreviewed_changes,
            blocked) if closure_checked else None
        if run_id and hasattr(self.plan, "complete_orchestration_run"):
            with self.plan.transaction() as cur:
                self.plan.complete_orchestration_run(cur, run_id, now)
                # A run on the Coordinator's project-less path completes
                # its objective in the same transaction; a project-bound
                # run closes it with its project below.
                if objective_id and closure_checked and not project_id:
                    objective_status, objective_note = \
                        _complete_projectless_objective(
                            cur, objective_id, now)
                if outcome is not None:
                    # D-TF-75: the lifecycle ended; whether the work was
                    # done is recorded beside it, once.
                    from .closure import OUTCOME_KEY
                    cur.execute(
                        "INSERT OR IGNORE INTO meta (key, value)"
                        " VALUES (?, ?)", (OUTCOME_KEY + run_id,
                                           json.dumps(outcome,
                                                      sort_keys=True)))

        if project_id:
            with self.plan.transaction() as cur:
                cur.execute(
                    "UPDATE projects SET status = 'COMPLETED',"
                    " closed_utc = ?, closed_by = ?"
                    " WHERE project_id = ? AND status = 'ACTIVE'",
                    (now, decision_id, project_id))
                if objective_id:
                    cur.execute(
                        "UPDATE objectives SET status = 'COMPLETE',"
                        " completed_utc = ?"
                        " WHERE objective_id = ? AND status = 'ACTIVE'",
                        (now, objective_id))

        result = {"decision_id": decision_id, "class": "COMPLETE_RUN",
                  "status": "APPLIED",
                  "orchestration_id": run_id,
                  "project_id": project_id}
        if closure_checked and hasattr(self.plan, "orchestration_nodes"):
            # DEC-27: the completion names the units the run gave up, with
            # their reasons. DEC-28: and the sequences its units replaced
            # that the ledger still holds, inert (OPEN-12 closes them).
            from . import outcomes as units
            retired = units.retired_units(self.plan, run_id)
            if retired:
                result["retired_units"] = retired
            left = units.left_in_ledger(
                self.plan, self._ro, self.plan.orchestration_nodes(run_id))
            if left:
                result["left_in_ledger"] = left
            if end_state:
                result["ended_by"] = "driver/end-state (DEC-36)"
            if unreviewed:
                # §22.10: named, instead of holding the run open.
                result["unreviewed_research"] = unreviewed
            if rejected:
                result["rejected_research"] = rejected
            if unreviewed_changes:
                result["unreviewed_changes"] = unreviewed_changes
            if rejected_changes:
                result["rejected_changes"] = rejected_changes
            if blocked:
                result["no_command_units"] = blocked
        if objective_status is not None:
            result["objective_id"] = objective_id
            result["objective_status"] = objective_status
            if objective_note:
                result["note"] = "objective stays ACTIVE: " + objective_note
        if outcome is not None:
            result["fulfillment"] = outcome["fulfillment"]
        return result

    def _run_outcome(self, run_id, objective_id, decision_id, now, end_state,
                     rejected, unreviewed, blocked):
        """D-TF-75: the completing run's fulfillment record. What the end
        state named is used as it is; a Delegator's completion is read the
        same way, from the run's units."""
        from . import outcomes as units
        from .closure import (CHANGE_REJECTED, CHANGE_REVIEW_POLICY,
                              CHANGE_UNREVIEWED, change_review_basis,
                              fulfillment_of, no_command_units,
                              rejected_research_units, reviewed_changes,
                              unreviewed_research_units)
        nodes = self.plan.orchestration_nodes(run_id)
        run = dict(self.plan.orchestration_run(run_id) or {})
        run.setdefault("objective_id", objective_id)
        # D-TF-100: the run's source changes its reviews govern.
        changes = reviewed_changes(self.plan, nodes) \
            if run.get("mode") == "ORCHESTRATOR_ELEVATED" else []
        if not end_state:
            rejected = [{"node_key": r["node"].get("node_key"),
                         "review": r["review_key"]}
                        for r in rejected_research_units(self.plan, nodes)]
            unreviewed = [n.get("node_key") or n["node_id"]
                          for n in unreviewed_research_units(self.plan,
                                                             nodes)]
            blocked = [b["node"].get("node_key") for b in no_command_units(
                self.plan, self._ro, self._store, nodes)]
            rejected += [{"node_key": c["node"].get("node_key"),
                          "review": c["review_key"]} for c in changes
                         if c["state"] == CHANGE_REJECTED]
            unreviewed += [c["node"].get("node_key") or c["node"]["node_id"]
                           for c in changes
                           if c["state"] == CHANGE_UNREVIEWED]
        outcome = fulfillment_of(self.plan, run,
                                 units.retired_units(self.plan, run_id),
                                 rejected, unreviewed, blocked)
        if changes:
            outcome["basis"]["completion_policy"] = CHANGE_REVIEW_POLICY
            outcome["basis"]["change_review"] = change_review_basis(changes)
        outcome.update(orchestration_id=run_id,
                       objective_id=run.get("objective_id"),
                       decision_id=decision_id, recorded_utc=now,
                       ended_by="driver/end-state (DEC-36)" if end_state
                       else "COMPLETE_RUN")
        return outcome

    def _apply_bind_to_project(self, decision, decision_id, now):
        node_id = decision.get("node_id")
        project_id = decision.get("project_id")
        if node_id:
            node_id = self._resolve_node_ref(
                node_id, self.orchestration_id)
        if not node_id or not project_id:
            return {"decision_id": decision_id,
                    "class": "BIND_NODE_TO_PROJECT",
                    "status": "SKIPPED",
                    "note": "missing node_id or project_id"}
        with self.plan.transaction() as cur:
            self.plan.create_project_binding(
                cur, node_id, project_id, now,
                binding_reason=decision.get("reason"))
        return {"decision_id": decision_id,
                "class": "BIND_NODE_TO_PROJECT",
                "status": "APPLIED",
                "node_id": node_id, "project_id": project_id}

    def _apply_engineering_request(self, decision, decision_id, now):
        node_id = decision.get("node_id") or decision.get("workstream_id")
        if node_id:
            node_id = self._resolve_node_ref(
                node_id, self.orchestration_id)
        question = decision.get("question", "")
        orch_id = self.orchestration_id or decision.get("orchestration_id")

        if node_id and orch_id and \
                hasattr(self.plan, "create_engineering_binding"):
            from .proposals_util import canonical_json_digest
            req_id = "er_" + canonical_json_digest({
                "node": node_id, "question": question,
            })[:32]
            with self.plan.transaction() as cur:
                self.plan.create_engineering_binding(
                    cur, req_id, node_id, orch_id, question, now)

        # A question to the Engineer about a unit a specialist carries out
        # (TASK_CONTRACT) changes nothing about who carries it out: its role
        # stays, so a later admission of the same unit (a retry, a
        # revision) is staffed as before. Work order 6, launch A: the role
        # was rewritten to ENGINEER, and the retried build asked for
        # research:engineer, which no worker offers. Only a unit the
        # Engineer itself reasons out takes the Engineer's role.
        node = self.plan.orchestration_node(node_id) if node_id else None
        if node_id and (node or {}).get("realization_kind") != \
                "TASK_CONTRACT":
            try:
                with self.plan.transaction() as cur:
                    self.plan.update_node_dimension(
                        cur, node_id, "organizational_role", "ENGINEER")
            except Exception:
                pass
            try:
                with self.plan.transaction() as cur:
                    cur.execute(
                        "UPDATE project_workstreams"
                        " SET organizational_role = 'ENGINEER'"
                        " WHERE workstream_id = ?", (node_id,))
            except Exception:
                pass

        return {"decision_id": decision_id,
                "class": "REQUEST_ENGINEERING_DECISION",
                "status": "APPLIED",
                "node_id": node_id, "question": question}

    def _apply_capability_request(self, decision, decision_id, now):
        return {"decision_id": decision_id,
                "class": "REQUEST_CAPABILITY",
                "status": "APPLIED",
                "capability": decision.get("capability"),
                "node_id": decision.get("node_id")
                or decision.get("workstream_id")}

    def _apply_review_request(self, decision, decision_id, now):
        """PROP-11: an independent review of one unit's accepted result is
        a contract unit of its own: a reviewer node (verification,
        read-only) with a REVIEW_OF edge from the unit it reviews. Once
        that unit is admitted, the review's contract binds its frozen
        record (``review_of``), waits for its acceptance, carries the
        review contract and is staffed independently of its authors
        (D-TF-15). (2026-11-27: applied as a no-op.)"""
        from .proposals_util import canonical_json_digest
        orch_id = self.orchestration_id or decision.get("orchestration_id")
        reviewed_ref = next((decision.get(k) for k in (
            "review_of", "reviews", "subject", "node_id", "workstream_id",
            "target_node") if decision.get(k)), None)
        refusal = {"decision_id": decision_id, "class": "REQUEST_REVIEW",
                   "status": "REFUSED"}
        if not orch_id or not reviewed_ref \
                or not hasattr(self.plan, "orchestration_node"):
            refusal["reason"] = "REQUEST_REVIEW names no unit to review"
            return refusal
        reviewed_id = self._resolve_node_ref(reviewed_ref, orch_id)
        reviewed = self.plan.orchestration_node(reviewed_id)
        if reviewed is None or reviewed.get("orchestration_id") != orch_id:
            refusal["reason"] = ("the unit to review (%s) is not in this run"
                                 % reviewed_ref)
            return refusal
        if reviewed.get("realization_kind") != "TASK_CONTRACT":
            refusal["reason"] = ("only a contract unit's accepted result can"
                                 " be reviewed (%s is %s)" % (
                                     reviewed_ref,
                                     reviewed.get("realization_kind")))
            return refusal
        key = decision.get("node_key") or "review-%s" % reviewed["node_key"]
        title = decision.get("title") or "Review of %s" % (
            reviewed.get("title") or reviewed["node_key"])
        description = decision.get("description") or (
            "Independently review the accepted result of unit %s (%s):"
            " whether it does what its instruction asked, and whether each"
            " of its conclusions rests on what it read." % (
                reviewed["node_key"], reviewed.get("title") or "-"))
        node_id = "nd_" + canonical_json_digest({
            "run": orch_id, "key": key})[:32]
        edge_id = "oe_" + canonical_json_digest({
            "source": reviewed_id, "target": node_id,
            "kind": "REVIEW_OF"})[:32]
        with self.plan.transaction() as cur:
            self.plan.create_orchestration_node(
                cur, node_id, orch_id, key, now,
                title=title, description=description,
                work_profile="RESEARCH"
                if reviewed.get("work_profile") == "RESEARCH" else None,
                organizational_role="reviewer",
                realization_kind="TASK_CONTRACT",
                capability="verification",
                resource_scope=reviewed.get("resource_scope"),
                created_by_decision=decision_id)
            if hasattr(self.plan, "create_orchestration_edge"):
                self.plan.create_orchestration_edge(
                    cur, edge_id, orch_id, reviewed_id, node_id,
                    "REVIEW_OF")
        return {"decision_id": decision_id, "class": "REQUEST_REVIEW",
                "status": "CREATED", "node_id": node_id, "node_key": key,
                "reviews": reviewed_id}

    def _apply_restructure(self, decision, decision_id, now):
        return {"decision_id": decision_id,
                "class": "RESTRUCTURE_RUN",
                "status": "APPLIED",
                "rationale": decision.get("rationale", ""),
                "orchestration_id": decision.get("orchestration_id")
                or decision.get("project_id")}
