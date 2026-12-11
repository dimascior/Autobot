"""The Autobot Coordinator: admission and elevation layer.

The Coordinator is the entry point for objectives. It decides how an
objective enters the organization:

    DIRECT              — bounded work routed to Luna Max / Taskforce
    ENGINEER_ELEVATED   — focused high-complexity technical design
                          routed to Opus Engineer
    ORCHESTRATOR_ELEVATED — complex multi-domain objective routed to
                            Opus Objective Orchestrator

The Coordinator NEVER:
    - solves technical problems (the Engineer does that)
    - decomposes into work units (the Orchestrator does that for
      elevated objectives; the Taskforce handles direct ones)
    - mutates authority (the Registry and Sequencer do that)
    - assigns specialists (the Taskforce does that)

Design:
    One CoordinatorDecision per objective admission.
    One OrchestrationRun per coordinated realization, even for DIRECT.
    The organizational identity model remains uniform.

Production (work order 2026-12-02, phase 4): the objective DECLARES its
realization, and ``DeclaredRealizationCoordinatorPolicy`` routes from that
declaration alone (``realization.py``). The keyword policy and the
model-backed policy below remain for compatibility and tests; neither
decides a production route.
"""

import hashlib
import json
import logging

from .proposals_util import canonical_json_digest

log = logging.getLogger(__name__)

COORDINATOR_POLICY_ID = "coordinator-admission/v1"

ELEVATION_MODES = frozenset({
    "DIRECT",
    "ENGINEER_ELEVATED",
    "ORCHESTRATOR_ELEVATED",
})

COMPLEXITY_FEATURES = frozenset({
    "multi_domain",
    "high_work_count",
    "deep_dependencies",
    "high_parallelism",
    "large_context",
    "research_required",
    "engineering_design",
    "external_effects",
    "cross_artifact_synthesis",
    "high_uncertainty",
    "organizational_complexity",
})


class CoordinatorPolicy:
    """The admission reasoning seam.

    Implementations receive objective context and organizational state,
    return an elevation decision. They hold no persistence handles.
    """

    policy_id = COORDINATOR_POLICY_ID

    def evaluate(self, objective, context):
        """Evaluate an objective and return an elevation decision.

        Returns a dict with:
            elevation_mode: one of ELEVATION_MODES
            features: dict of complexity characteristics
            route: target route identifier
            reasoning: optional explanation
        """
        raise NotImplementedError


class DeterministicCoordinatorPolicy(CoordinatorPolicy):
    """Test policy returning pre-configured elevation decisions."""

    policy_id = "deterministic-coordinator/v1"

    def __init__(self, mode="DIRECT", features=None, route=None):
        self._mode = mode
        self._features = features or {}
        self._route = route

    def evaluate(self, objective, context):
        return {
            "elevation_mode": self._mode,
            "features": dict(self._features),
            "route": self._route,
        }


class ProductionCoordinatorPolicy(CoordinatorPolicy):
    """Production admission classifier.

    Evaluates objective complexity features and routes to the
    appropriate elevation tier. Deterministic for equivalent inputs.

    DIRECT: bounded work suited to a single specialist realization.
    ENGINEER_ELEVATED: focused complex technical reasoning.
    ORCHESTRATOR_ELEVATED: multi-domain decomposition, parallelism,
        research + engineering combinations, large-context synthesis.
    """

    policy_id = "production-coordinator/v1"

    ORCHESTRATOR_THRESHOLD = 3
    ENGINEER_KEYWORDS = frozenset({
        "architect", "architecture", "design", "redesign",
        "refactor", "migration", "schema", "protocol",
        "technical debt", "system design",
    })
    RESEARCH_KEYWORDS = frozenset({
        "research", "investigate", "analyze", "survey",
        "evaluate", "compare", "benchmark", "assess",
    })
    MULTI_DOMAIN_KEYWORDS = frozenset({
        "and", "plus", "with", "including", "across",
        "end to end", "end-to-end", "full stack", "fullstack",
    })
    COMPLEXITY_KEYWORDS = frozenset({
        "complex", "comprehensive", "extensive", "thorough",
        "multi", "parallel", "concurrent", "distributed",
        "large-scale", "enterprise", "production",
    })

    def evaluate(self, objective, context):
        from .realization import constraints_of
        text = (objective.get("text") or "").lower()
        # The store keeps constraints as JSON text: count the constraints,
        # not the characters of their text (one constraint used to read as
        # "more than 3").
        constraints = constraints_of(objective)
        features = {}
        score = 0

        if any(kw in text for kw in self.RESEARCH_KEYWORDS):
            features["research_required"] = True
            score += 1

        if any(kw in text for kw in self.ENGINEER_KEYWORDS):
            features["engineering_design"] = True
            score += 1

        if any(kw in text for kw in self.MULTI_DOMAIN_KEYWORDS):
            features["multi_domain"] = True
            score += 1

        if any(kw in text for kw in self.COMPLEXITY_KEYWORDS):
            features["organizational_complexity"] = True
            score += 1

        domains = set()
        if features.get("research_required"):
            domains.add("research")
        if features.get("engineering_design"):
            domains.add("engineering")
        if any(w in text for w in ("deploy", "operate", "effect",
                                    "filesystem", "publish")):
            domains.add("operations")
            features["external_effects"] = True
            score += 1
        if len(domains) >= 2:
            features["multi_domain"] = True
            score += 1

        if len(constraints) > 3:
            features["deep_dependencies"] = True
            score += 1

        if context.get("active_runs", 0) > 2:
            features["organizational_complexity"] = True
            score += 1

        if features.get("engineering_design") and score < self.ORCHESTRATOR_THRESHOLD:
            return {
                "elevation_mode": "ENGINEER_ELEVATED",
                "features": features,
                "route": "opus-engineer/v1",
            }

        if score >= self.ORCHESTRATOR_THRESHOLD:
            return {
                "elevation_mode": "ORCHESTRATOR_ELEVATED",
                "features": features,
                "route": "opus-orchestrator/v1",
            }

        return {
            "elevation_mode": "DIRECT",
            "features": features,
            "route": None,
        }


class DeclaredRealizationCoordinatorPolicy(CoordinatorPolicy):
    """The production Coordinator (work order 2026-12-02, phase 4;
    OBJECTIVE_REALIZATION_BOUND): the route is the objective's own declared
    realization, and nothing else.

    It reads no word of the objective's text, calls no model and weighs no
    organizational state, so equivalent frozen objectives are routed alike
    and the same objective admitted again gets the same decision. A
    declaration it cannot route is HELD with an admission finding, never
    routed some other way; a structurally odd one (design constraints with
    no design planner on the route) is routed as declared and the finding
    recorded (``realization.validate``). ``CoordinatorService`` gives it the
    frozen input (``context["frozen_input"]``) and records it."""

    policy_id = "declared-realization/v1"
    declared = True

    def evaluate(self, objective, context):
        from . import realization
        frozen = context.get("frozen_input")
        if frozen is None:
            raise ValueError("the declared-realization Coordinator routes a"
                             " frozen input only")
        mode, findings = realization.validate(frozen)
        if mode is None:
            reasoning = "held: " + "; ".join(f["statement"]
                                             for f in findings)
        else:
            reasoning = "declared realization %s, routed as declared" % mode
            if findings:
                reasoning += "; " + "; ".join(f["statement"]
                                              for f in findings)
        return {"elevation_mode": mode, "features": {},
                "route": realization.ROUTES.get(mode),
                "reasoning": reasoning, "admission_findings": findings}


class PassthroughCoordinatorPolicy(CoordinatorPolicy):
    """Routes everything directly without elevation.

    The transitional policy: the Coordinator exists but doesn't
    elevate. All work flows through the existing Engineer path."""

    policy_id = "passthrough-coordinator/v1"

    def evaluate(self, objective, context):
        return {
            "elevation_mode": "DIRECT",
            "features": {},
            "route": None,
        }


COORDINATOR_SYSTEM_PROMPT = """\
You are the Coordinator of Autobot, the admission and routing layer.

You receive one objective at a time. Your job is to decide how that \
objective enters the organization. You NEVER solve technical problems, \
decompose into work units, or assign specialists — other roles do that.

## Elevation modes

DIRECT — bounded work suited to a single specialist realization. \
No orchestrator, no engineer planning. The Taskforce dispatches it.

ENGINEER_ELEVATED — focused high-complexity technical design. \
The Engineer plans the approach and may open a project.

ORCHESTRATOR_ELEVATED — multi-domain objective requiring decomposition \
into independent work units with dependencies and parallel execution.

## Decision criteria

Evaluate the objective for these complexity features:
- research_required: the objective asks for investigation or analysis
- engineering_design: architecture, protocol, schema, or system design
- multi_domain: spans more than one technical area or data source
- high_parallelism: multiple independent streams of work
- organizational_complexity: needs workforce coordination
- external_effects: modifies files, deploys, or publishes
- deep_dependencies: work units depend on each other's results
- cross_artifact_synthesis: combines findings from multiple sources

DIRECT: 0-1 features, bounded scope, single specialist can handle it.
ENGINEER_ELEVATED: engineering_design without multi-domain decomposition.
ORCHESTRATOR_ELEVATED: 3+ features, or multi_domain + parallelism.

## Answer format

Answer with exactly one JSON object:
{
  "elevation_mode": "DIRECT" | "ENGINEER_ELEVATED" | "ORCHESTRATOR_ELEVATED",
  "features": {"feature_name": true, ...},
  "route": "opus-orchestrator/v1" | "opus-engineer/v1" | null,
  "reasoning": "One paragraph explaining why this mode was chosen."
}
"""


class OpusCoordinatorPolicy(CoordinatorPolicy):
    """Model-backed admission classifier.

    Uses a ClaudeCliReasoner to read the objective and decide the
    elevation mode with reasoning. One model call per admission."""

    policy_id = "opus-coordinator/v1"

    def __init__(self, reasoner):
        self.reasoner = reasoner

    def evaluate(self, objective, context):
        from .policy import extract_json_object, ReasonerError
        text = objective.get("text") or ""
        active = context.get("active_runs", 0)
        prompt = (
            "Objective to admit:\n\n%s\n\n"
            "Organizational state: %d active run(s), %d active project(s).\n"
            "Decide the elevation mode."
            % (text[:8000], active, context.get("active_projects", 0)))
        try:
            answer = self.reasoner(prompt)
        except ReasonerError as exc:
            log.warning("Coordinator model call failed: %s; "
                        "falling back to deterministic", exc)
            return ProductionCoordinatorPolicy().evaluate(objective, context)
        result = extract_json_object(answer)
        if not result or "elevation_mode" not in result:
            log.warning("Coordinator model returned invalid JSON; "
                        "falling back to deterministic")
            return ProductionCoordinatorPolicy().evaluate(objective, context)
        mode = result.get("elevation_mode", "DIRECT")
        if mode not in ELEVATION_MODES:
            mode = "DIRECT"
        features = {}
        raw_features = result.get("features") or {}
        for k, v in raw_features.items():
            if k in COMPLEXITY_FEATURES and v:
                features[k] = True
        route = result.get("route")
        if mode == "ORCHESTRATOR_ELEVATED" and not route:
            route = "opus-orchestrator/v1"
        elif mode == "ENGINEER_ELEVATED" and not route:
            route = "opus-engineer/v1"
        return {
            "elevation_mode": mode,
            "features": features,
            "route": route,
            "reasoning": result.get("reasoning", ""),
        }


class CoordinatorService:
    """The Coordinator's admission mechanics.

    For each objective:
    1. Build the admission context from organizational state
    2. Invoke the CoordinatorPolicy to evaluate complexity
    3. Record the durable CoordinatorDecision
    4. Create an OrchestrationRun in the appropriate mode
    5. For DIRECT, create a single OrchestrationNode
    6. For ENGINEER_ELEVATED, create an ENGINEER_REASONING node
    7. For ORCHESTRATOR_ELEVATED, hand off to the Orchestrator
    """

    def __init__(self, plan, policy, clock):
        self.plan = plan
        self.policy = policy
        self.clock = clock

    def admit_objective(self, objective_id, now=None):
        """Admit one objective into the organization.

        Returns the CoordinatorDecision and OrchestrationRun.
        Idempotent: an already-admitted objective returns its existing
        decision and run."""
        from autobot.models import instant
        if now is None:
            now = instant(self.clock.now())

        objective = self.plan.objective(objective_id)
        if objective is None:
            raise ValueError("objective %r not found" % objective_id)

        existing = self.plan.coordinator_decisions_for(objective_id)
        if existing:
            runs = self.plan.active_orchestration_runs(objective_id)
            return {
                "decision": existing[-1],
                "run": runs[0] if runs else None,
                "new": False,
            }

        context = self._build_context(objective)
        declared_policy = getattr(self.policy, "declared", False)
        if declared_policy:
            # OBJECTIVE_REALIZATION_BOUND: the decision is a function of the
            # objective's exact frozen fields; what is observed of the
            # organization is recorded beside it, outside its identity.
            from . import realization
            frozen = realization.frozen_input(self.plan, objective)
            observed = {"active_runs": context.get("active_runs", 0),
                        "active_projects": context.get("active_projects",
                                                       0)}
            context = dict(context, frozen_input=frozen)
        evaluation = self.policy.evaluate(objective, context)

        mode = evaluation["elevation_mode"]
        findings = evaluation.get("admission_findings") or []
        if declared_policy:
            input_digest = realization.input_digest(frozen)
            if mode is None:
                # HELD: no decision and no run; the finding says why, once.
                with self.plan.transaction() as cur:
                    recorded = realization.record_admission(
                        cur, objective_id, None, self.policy.policy_id,
                        frozen, input_digest, observed, findings, now)
                return {"decision": None, "run": None, "new": False,
                        "held": True, "findings": findings,
                        "recorded": bool(recorded)}
        else:
            input_digest = self._compute_input_digest(objective, context)
        if mode not in ELEVATION_MODES:
            raise ValueError("invalid elevation mode %r" % mode)

        decision_id = "cd_" + canonical_json_digest({
            "objective": objective_id,
            "digest": input_digest,
        })[:32]

        with self.plan.transaction() as cur:
            self.plan.record_coordinator_decision(
                cur, decision_id, objective_id,
                self.policy.policy_id, input_digest,
                mode, evaluation.get("features"),
                evaluation.get("route"), now,
                reasoning=evaluation.get("reasoning"))
            if declared_policy:
                realization.record_admission(
                    cur, objective_id, decision_id, self.policy.policy_id,
                    frozen, input_digest, observed, findings, now)

            run_id = "run_" + canonical_json_digest({
                "objective": objective_id,
                "decision": decision_id,
            })[:32]
            run = self.plan.create_orchestration_run(
                cur, run_id, objective_id, decision_id, mode,
                "coordinator", now)

        run = self.plan.orchestration_run(run_id)

        return {
            "decision": self.plan.coordinator_decision(decision_id),
            "run": run,
            "new": True,
            "mode": mode,
        }

    def create_initial_node(self, run, objective, now):
        """Create the initial OrchestrationNode for a run.

        DIRECT: one TASK_CONTRACT or ENGINEER_REASONING node.
        ENGINEER_ELEVATED: one ENGINEER_REASONING node.
        ORCHESTRATOR_ELEVATED: returns None (Orchestrator creates nodes).
        """
        mode = run["mode"]
        run_id = run["orchestration_id"]
        obj_text = objective.get("text", "")

        if mode == "ORCHESTRATOR_ELEVATED":
            return None

        if mode == "ENGINEER_ELEVATED":
            node_id = "nd_" + canonical_json_digest({
                "run": run_id, "key": "engineer-reasoning",
            })[:32]
            with self.plan.transaction() as cur:
                node = self.plan.create_orchestration_node(
                    cur, node_id, run_id, "engineer-reasoning", now,
                    title="Engineer reasoning for objective",
                    description=obj_text,
                    work_profile="ENGINEERING",
                    organizational_role="ENGINEER",
                    realization_kind="ENGINEER_REASONING",
                    capability="architecture",
                    execution_profile="opus-engineer/v1")
            return node

        node_id = "nd_" + canonical_json_digest({
            "run": run_id, "key": "direct-work",
        })[:32]
        with self.plan.transaction() as cur:
            node = self.plan.create_orchestration_node(
                cur, node_id, run_id, "direct-work", now,
                title="Direct execution",
                description=obj_text,
                realization_kind="TASK_CONTRACT")
        return node

    def _build_context(self, objective):
        """Build the admission context from organizational state."""
        active_runs = self.plan.active_orchestration_runs()
        active_projects = self.plan.active_projects()
        return {
            "active_runs": len(active_runs),
            "active_projects": len(active_projects),
            "objective_text": objective.get("text", ""),
            "constraints": objective.get("constraints"),
        }

    def _compute_input_digest(self, objective, context):
        data = {
            "objective_id": objective["objective_id"],
            "objective_text": objective.get("text", ""),
            "constraints": objective.get("constraints"),
            "active_runs": context.get("active_runs", 0),
        }
        canonical = json.dumps(data, sort_keys=True,
                               separators=(",", ":"))
        return hashlib.sha256(
            canonical.encode("utf-8")).hexdigest()
