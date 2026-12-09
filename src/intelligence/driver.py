"""The persistent loop driver.

    read ProjectState -> identify planning events -> invoke the Engineer
    -> validate typed proposals -> compile -> Registry admission ->
    project assignment (a retained member the Taskforce resolves, or an
    outside specialist the Project Manager selected) -> PromptProjection
    -> transport dispatch -> supervise -> collect outcomes -> registered
    authority arcs -> capability demonstrations -> wait for change ->
    repeat.

Restart safety is layered, never clever: the authority ledger is the
only truth (D-69 restart discipline); planning events are keyed by
journal seq; workforce events by their own identity; proposals converge
on deterministic identity and Registry DUPLICATE; reasoning is replayed
from its durable record; staffing converges on the assignment identity;
dispatch idempotency rides the Sequencer-minted call_id and the Transport
contract; witness and verification admissions are idempotent on content.
Killing this driver anywhere and starting a new one continues the same
loop without duplicating proposals, contracts, memberships, assignments
or specialist launches.

Stable means nothing is left to do AND nothing is still coming.
``run_until_stable`` is the bounded form the deterministic suites use: it
stops after consecutive quiet steps. ``run`` is the production form: a
quiet step while specialists are still executing is a WAIT, not
stability — the driver sleeps, looks again (answering permission requests
and collecting results as they arrive) and only reports a stable quiet
state once no attempt is in flight.

One driver reasons at a time (the plan store's driver lease). The
authority side needs no such guard: the Sequencer's instance lease and
single-writer transactions already fence it.
"""

import json
import time
from datetime import timedelta

from autobot import project_state
from autobot.models import instant
from autobot.publication_authority import PublicationAuthorityError

from .engineer import (
    ASSESSMENT_SHAPE,
    EngineerService,
    adopted_verdict,
    assessment_request,
    assessment_view,
    file_assessment_request,
    standing_assessment_rule,
    unit_inputs,
    unit_request,
    validate_assessment,
)
from .outcomes import (
    AUTHORITY_RESOLUTION,
    UNIT_DECISION_CLASSES,
    WAITING_RUN_MODES,
    derive_outcomes,
    live_edges,
    publication_waits,
    unit_decisions,
)
from . import candidates as candidate_lib
from . import deployment
from . import parts as part_lib
from . import research_fabric as rf
from .problems import (
    DIAGNOSIS_SHAPE,
    FIX_PUBLISHED,
    ProblemContext,
    diagnosis_note,
    diagnosis_view,
    file_problem_request,
    fix_finding,
    open_problems,
    problem_of,
    problem_request,
    received_publications,
    renew_standing_limits,
    run_problems,
    standing_diagnosis_rule,
    standing_objective,
    stuck_outcomes,
    validate_diagnosis,
)

from .stewardship import (
    STEWARDSHIP_SHAPE,
    proposal_for,
    standing_stewardship_rule,
    stewardship_view,
    validate_decision,
)

# DEC-36: why the driver ends a run nobody can move.
NO_MOVE_LEFT = "no move left within the run's limits"
# D-TF-92: the record of a run the end state found waiting at the
# publication boundary, one per waiting state: meta key
# authority_wait:<run>:<digest of its units' identities>.
AUTHORITY_WAIT_KEY = "authority_wait:"
# D-TF-92: the record of the Delegator cycle that was first shown a waiting
# state (O19): meta key authority_shown:<run>:<digest>, naming the
# reasoning record's input digest.
AUTHORITY_SHOWN_KEY = "authority_shown:"
# The fields of one waiting unit the record keeps.
_WAIT_FIELDS = ("outcome", "label", "mode", "node_id", "node_key",
                "orchestration_id", "binding_id", "sequence_id",
                "attempt_id", "candidate", "target", "verification",
                "authority_requirement", "resolution_class", "permits",
                "reason", "since", "basis")
from .coordinator import (
    CoordinatorService,
    DeclaredRealizationCoordinatorPolicy,
    PassthroughCoordinatorPolicy,
)
from .orchestrator import (
    OrchestratorService,
    OrchestrationApplicator,
    PassthroughOrchestratorPolicy,
    refused_decisions,
)
from .workstream_bridge import workstream_to_proposal, node_to_proposal
from .planstore import read_rows, readonly_view
from .taskforce import Taskforce


def _moved(ended):
    """Whether an end-state pass changed anything (DEC-36): the Delegator
    was told once that a run cannot move, or a run was completed. A run
    whose completion was refused is as it was, so trying again changes
    nothing."""
    return any(e.get("asked") or e.get("status") == "APPLIED"
               for e in ended or [])


def _unended(ended):
    """The runs an end-state pass could not end, each with the reason its
    completion was refused: named in the closing report, never tried again
    in the same launch. A run waiting at the publication boundary is not
    one of them: it is not to be ended (D-TF-92)."""
    return [{"orchestration_id": e.get("orchestration_id"),
             "objective_id": e.get("objective_id"),
             "reason": e.get("reason") or e.get("status") or "not ended"}
            for e in ended or []
            if not e.get("asked") and e.get("status") != "APPLIED"
            and not e.get("waiting")]


def wait_identity(waits):
    """The identity of a run's waiting state: each waiting unit's node,
    sequence, attempt, candidate tree and verification identity, sorted."""
    return sorted([w["node_id"], w["sequence_id"], w["attempt_id"],
                   (w.get("candidate") or {}).get("tree") or "",
                   (w.get("verification") or {}).get("sha256") or ""]
                  for w in waits)


def wait_record_fields(wait):
    """One waiting unit as the authority-wait record keeps it."""
    return {k: wait.get(k) for k in _WAIT_FIELDS}


def _any_activity(planning, sweep, orchestration=None, coordinator=None):
    if coordinator and (coordinator.get("admitted")
                        or coordinator.get("held")):
        return True
    if orchestration and (orchestration.get("closed_runs")
                          or orchestration.get("candidates")):
        return True
    if orchestration and orchestration.get("had_activity"):
        return True
    if orchestration:
        for key in ("admitted_nodes", "admitted_workstreams",
                     "engineer_nodes", "assessed_units",
                     "diagnosed_problems"):
            for entry in (orchestration.get(key) or []):
                if isinstance(entry, dict) and entry.get("result") \
                        and entry["result"].get("sequence_id"):
                    return True
                if isinstance(entry, dict) and entry.get("decision_id"):
                    return True
    if orchestration and any((e or {}).get("applied") for e in (
            orchestration.get("engineer_mail") or [])):
        return True
    if planning["cycle_id"] is not None:
        return True
    for key in ("allocated", "adopted", "collected", "verified",
                "supervised", "settled"):
        if sweep.get(key):
            return True
    # PROP-39: a session's mail moved this step.
    pumped = sweep.get("mail") or {}
    if pumped.get("collected") or pumped.get("delivered"):
        return True
    arcs = sweep["arcs"]
    return any(arcs[key] for key in arcs)


class ContinuousDriver:
    def __init__(self, plan, registry, sequencer, store, environment,
                 clock, policy, transport, runner, pool,
                 authority_db_path, repo_path=None,
                 repository_context=None, holder="chief-engineer",
                 lease_seconds=3600, max_proposals_per_cycle=16,
                 freeze_prompts=False, established_threshold=3,
                 gate_root=None, isolate_read_only=False,
                 orchestrator_policy=None,
                 coordinator_policy=None,
                 tracer=None, self_update=False, mail_settings=None,
                 launch=None, review_obligations=False,
                 start_spacing_seconds=0):
        """``pool`` is the specialist catalog (``SpecialistPool``): the
        workers that exist, whether or not any is a Taskforce member.
        ``freeze_prompts`` makes every contract
        declare its composed specialist prompt as a specification input;
        ``isolate_read_only`` gives READ_ONLY specialists a frozen source
        revision in an isolated worktree, as SOURCE_MODIFYING ones always
        have. Both are the production settings; the deterministic suites
        that script provider witnesses leave them off. ``self_update`` is
        ``[deployment] self_update``: verified fixes to this repository's
        own code are published under the standing allowance and the
        driver restarts into them (DEC-35, DEC-38). ``mail_settings`` is
        the configured [mail] and [support]; an objective keeps the values
        recorded at its first contract (I-48)."""
        self.plan = plan
        self.clock = clock
        self.holder = holder
        self.mail_settings = dict(mail_settings or {})
        self._mail_forbidden = None
        # PROP-33: the launch's start and wall bound, for DEADLINE marks
        # (set by ``run``; the bounded form has none).
        self._launch = None
        self.lease_seconds = lease_seconds
        self.ro = readonly_view(authority_db_path)
        self.taskforce = Taskforce(
            plan, sequencer, store, transport, runner, pool,
            clock, self.ro, repo_path=repo_path,
            repository_context=repository_context,
            established_threshold=established_threshold,
            gate_root=gate_root, isolate_read_only=isolate_read_only,
            start_spacing_seconds=start_spacing_seconds)
        self.engineer = EngineerService(
            plan, registry, environment, clock, policy,
            max_proposals_per_cycle=max_proposals_per_cycle,
            store=store if freeze_prompts else None,
            roster=self.taskforce.roster,
            repository_context=repository_context,
            evidence=store)
        # The attribute this service was reached by before the
        # organizational model was aligned.
        self.chief = self.engineer
        # Work order 6 (D-TF-114, D-TF-115), a production setting like
        # freeze_prompts: every review fills a named obligation, and a
        # review of a source change grounds its facts before it governs.
        # The deterministic suites that script reviews leave it off.
        self.review_obligations = bool(review_obligations)
        self.engineer.review_obligations = self.review_obligations
        # PROP-37 to PROP-42: a launch that configures mail (the runtime
        # always passes its [mail] section) gives its sessions their inbox
        # and outbox and its contracts the mail clause; without it, sessions
        # get no mail and contracts are frozen as before.
        self.mail_configured = mail_settings is not None
        if self.mail_configured:
            self.taskforce.mail_router = self.mail_router
            self.engineer.mail_settings = self.mail_settings
        self.orchestrator = OrchestratorService(
            plan=plan,
            policy=orchestrator_policy or PassthroughOrchestratorPolicy(),
            clock=clock)
        self.coordinator = CoordinatorService(
            plan=plan,
            policy=coordinator_policy or PassthroughCoordinatorPolicy(),
            clock=clock)
        # OBJECTIVE_REALIZATION_BOUND: an objective that declares its
        # realization is admitted from that declaration whatever policy
        # this launch was given; the declaration binds.
        self.declared_coordinator = self.coordinator \
            if getattr(self.coordinator.policy, "declared", False) \
            else CoordinatorService(
                plan=plan, policy=DeclaredRealizationCoordinatorPolicy(),
                clock=clock)
        self._tracer = tracer
        self._step_count = 0
        self._acquire()
        # The organization the Engineer reasons over exists before its
        # first cycle: mirror the specialist catalog now.
        self.taskforce.roster.sync_pool(instant(self.clock.now()))
        # DEC-34, DEC-38: what an engineering problem's state needs: the
        # code this driver runs and the repository fixes publish to.
        root = deployment.code_root()
        self.problem_context = ProblemContext(
            store=store, code_root=root,
            code_revision=deployment.revision(root),
            repo_path=repo_path, self_update=self_update,
            # PROP-46: O17 asks the Taskforce, read only, why a unit waits.
            staffing=self.taskforce.staffing_waits)
        # DEC-40: the standing objective's limits renew at each driver
        # start, and so does its publication allowance (DEC-35). Work order
        # 6 (D-TF-111): the allowance is an authority object, established
        # by the authority plane from this launch's frozen configuration
        # (read back from the content store by its recorded identity), for
        # this launch alone, bound to the delegation the work's contracts
        # bind. A start with no launch identity establishes none.
        renew_standing_limits(self.plan, instant(self.clock.now()))
        self.launch = launch
        self.standing_allowance = None
        publication = self.taskforce.publication
        publication.current_launch = (launch or {}).get("launch_id")
        if self.problem_context.publication and launch:
            try:
                self.standing_allowance = \
                    publication.establish_standing_allowance(
                        launch, getattr(environment, "delegation_hash",
                                        None))
            except PublicationAuthorityError as exc:
                with self.plan.transaction() as cur:
                    self.plan.emit_workforce_event(
                        cur, "standing_allowance_refused:%s" % (
                            launch.get("launch_id")),
                        "standing_allowance_refused",
                        launch.get("launch_id"),
                        {"reason": str(exc)[:500]},
                        instant(self.clock.now()))
        # Work order 5, section 11: a start that follows a DEC-38 restart
        # runs the deployed fixes' tests from its own code, once.
        if self.problem_context.self_update and \
                self.problem_context.repo_is_code:
            try:
                self.record_self_update_effect()
            except Exception as exc:  # recorded, never fatal to the start
                with self.plan.transaction() as cur:
                    self.plan.emit_workforce_event(
                        cur, "self_update_effect_error:%s" % (
                            self.problem_context.code_revision),
                        "self_update_effect_error",
                        self.problem_context.code_revision,
                        {"error": "%s: %s" % (type(exc).__name__, exc)},
                        instant(self.clock.now()))
        # DEC-25: reviews collected before the judgment line existed are
        # read once for the judgment they stated (idempotent).
        from .facts import backfill_review_judgments
        try:
            backfill_review_judgments(self.plan, self.ro, store)
        except Exception:
            pass
        # Work order 6 (D-TF-118): what each seat stands on now, read with
        # the reviews since its last acknowledgment.
        self.reconcile_seats()

    def _acquire(self):
        now_dt = self.clock.now()
        self.plan.acquire_driver_lease(
            self.holder, instant(now_dt),
            instant(now_dt + timedelta(seconds=self.lease_seconds)))

    def _renew_authority_lease(self):
        """Keep the Sequencer's instance lease alive across a long run.
        The lease is renewed only once less than half of it remains —
        each renewal is a journaled authority fact, so a loop that waits
        for hours renews a handful of times, not once per look."""
        sequencer = self.taskforce.sequencer
        if getattr(sequencer, "epoch", None) is None:
            return
        row = self.ro.execute(
            "SELECT holder, epoch, expires_utc FROM instance_lease"
            " WHERE lease_key = 'sequencer'").fetchone()
        if row is None or row["holder"] != sequencer.holder \
                or row["epoch"] != sequencer.epoch:
            return  # not ours to renew; the next transition will say so
        threshold = instant(self.clock.now()
                            + timedelta(seconds=self.lease_seconds / 2.0))
        if row["expires_utc"] <= threshold:
            sequencer.renew_lease(ttl_seconds=self.lease_seconds)

    def close(self):
        self.plan.release_driver_lease(self.holder)
        self.ro.close()

    # -------------------------------------------------------------- steps

    def step(self):
        """One loop iteration: Coordinator admission, an orchestration
        cycle, a planning cycle (when something new woke the planner),
        and one Taskforce sweep. Returns the step report; ``quiet``
        means the step changed nothing and proposed nothing."""
        self._acquire()
        self._renew_authority_lease()
        now = instant(self.clock.now())
        t = self._tracer
        self._step_count += 1
        if t:
            t.step_begin(self._step_count)

        if t:
            t.phase("coordinator_admit")
        coordinator_report = self._coordinator_admit(now)
        if t:
            adm = coordinator_report.get("admitted", [])
            if adm:
                for a in adm:
                    t.result("admitted %s -> %s" % (
                        a.get("objective_id", "?"), a.get("mode", "?")))
            for h in coordinator_report.get("held", []):
                t.result("held %s: %s" % (h.get("objective_id", "?"),
                                          ", ".join(h.get("findings")
                                                    or [])))
            if not adm and not coordinator_report.get("held"):
                t.sub("no new objectives to admit")

        # FINDING_OWNERSHIP (work order 2026-12-02, phase 9): every new
        # finding is given its owner, the planner of the work it came from,
        # before either planner looks.
        from . import ownership
        owned = ownership.assign_owners(self.plan, now)
        if t and owned:
            t.result("%d finding(s) given their owner" % len(owned))

        # DEC-29 to DEC-31: the Engineer diagnoses the engineering problems
        # stuck units hit, before the Delegator looks, so its view carries
        # the answer. No problem, no prompt (I-29).
        if t:
            t.phase("diagnose_problems")
        diagnosed = self._diagnose_problems(now)
        if t and not diagnosed:
            t.sub("no engineering problems await the Engineer's diagnosis")

        # PROP-41: the Engineer answers its mail before the Delegator looks,
        # so a forward lands in the Delegator's mailbox this step. No mail,
        # no prompt.
        if t:
            t.phase("engineer_mail")
        engineer_mail = self._answer_engineer_mail(now)
        if t and not engineer_mail:
            t.sub("no mail awaits the Engineer")

        if t:
            t.phase("orchestrator_cycles")
        orchestration = self._run_orchestration_cycles(now)
        if diagnosed:
            orchestration["diagnosed_problems"] = diagnosed
        if engineer_mail:
            orchestration["engineer_mail"] = engineer_mail
        # The Engineer's mailbox closes with its objective.
        closed_boxes = self._close_finished_mailboxes(now) \
            if getattr(self, "mail_configured", False) else []
        if closed_boxes:
            orchestration["closed_mailboxes"] = closed_boxes
        if t:
            decs = orchestration.get("decisions", [])
            if decs:
                t.result("%d decisions" % len(decs))
            else:
                t.sub("no new decisions")

        self._repair_incomplete_bindings(now)

        if t:
            t.phase("realize_engineer_nodes")
        engineer_nodes = self._realize_engineer_nodes(now)
        if t:
            if engineer_nodes:
                for en in engineer_nodes:
                    t.result("realized %s" % en.get("node_id", "?")[:20])
            else:
                t.sub("no ENGINEER_REASONING nodes pending")

        if t:
            t.phase("assess_units")
        assessed = self._assess_units(now)
        if t and not assessed:
            t.sub("no contract units await the Engineer's assessment")

        if t:
            t.phase("admit_ready_nodes")
        admitted = self._admit_ready_workstreams(now)
        node_admitted = self._admit_ready_nodes(now)
        if t:
            ws_count = len(admitted) if admitted else 0
            nd_count = len(node_admitted) if node_admitted else 0
            if node_admitted:
                for na in node_admitted:
                    nid = na.get("node_id", "?")[:20]
                    seq = (na.get("result") or {}).get("sequence_id") or "?"
                    t.result("admitted %s -> seq %s" % (nid, str(seq)[:16]))
            if not node_admitted and not admitted:
                t.sub("no PENDING nodes ready (all bound or waiting on predecessors)")
            elif admitted and not node_admitted:
                t.sub("%d workstreams admitted, 0 nodes" % ws_count)

        if engineer_nodes:
            orchestration["engineer_nodes"] = engineer_nodes
        if assessed:
            orchestration["assessed_units"] = assessed
        if admitted:
            orchestration["admitted_workstreams"] = admitted
        if node_admitted:
            orchestration["admitted_nodes"] = node_admitted

        if t:
            t.phase("engineer.run_cycle (calling Opus 4.6 [1M]...)")
        planning = self.engineer.run_cycle(self.ro, project_state, now)
        if t:
            cid = planning.get("cycle_id")
            props = planning.get("disposed", [])
            if cid:
                classes = {}
                for p in props:
                    cls = p.get("class", "?")
                    classes[cls] = classes.get(cls, 0) + 1
                if classes:
                    t.result("cycle %s: %s" % (
                        cid, ", ".join("%s x%d" % (k, n)
                                       for k, n in sorted(classes.items()))))
                else:
                    t.sub("cycle %s: 0 proposals" % cid)
            else:
                t.sub("no cycle (nothing to reason about)")

        # OBJECTIVE_PROMOTION (phase 10): the candidates either planner
        # proposed are admitted deterministically. An admitted one is a new
        # objective with its realization frozen, which the Coordinator
        # routes next step like any other.
        promoted = candidate_lib.admit_candidates(self.plan, now)
        if promoted:
            orchestration["candidates"] = promoted
            if t:
                for c in promoted:
                    t.result("candidate %s: %s%s" % (
                        c["candidate_id"][:16], c["status"],
                        " -> %s" % c["objective_id"]
                        if c.get("objective_id") else ""))

        self._renew_authority_lease()
        if t:
            t.phase("taskforce.advance")
        sweep = self.taskforce.advance(now, tracer=t)

        if t:
            t.phase("release_dependencies")
        released = self._release_accepted_dependencies(now)
        edge_releases = self._release_orchestration_edges(now)
        if t and (released or edge_releases):
            t.result("%d workstream + %d edge releases" % (
                len(released), len(edge_releases)))
        # The routes no Delegator completes: a DIRECT run when its unit is
        # done, an ENGINEER_ELEVATED run when the Engineer completed its
        # objective.
        closed_runs = self._close_realized_runs(now)
        if closed_runs:
            orchestration["closed_runs"] = closed_runs
            if t:
                for c in closed_runs:
                    t.result("closed %s run %s: %s" % (
                        c.get("mode"), str(c.get("orchestration_id"))[:24],
                        c.get("status")))

        quiet = not _any_activity(
            planning, sweep, orchestration=orchestration,
            coordinator=coordinator_report)
        if t:
            # A quiet step waits for specialists only while one is in
            # flight; otherwise nothing is left for this step to do.
            t.step_end(quiet, waiting=not quiet
                       or bool(self.taskforce.in_flight())
                       or bool(self.taskforce.paced()))

        return {"coordinator": coordinator_report,
                "orchestration": orchestration,
                "planning": planning, "sweep": sweep,
                "dependency_releases": released,
                "edge_releases": edge_releases,
                "quiet": quiet}

    def _coordinator_admit(self, now):
        """Admit ACTIVE objectives that have no current OrchestrationRun.

        For each unadmitted objective:
        1. CoordinatorService.admit_objective() → decision + run
        2. create_initial_node() for DIRECT and ENGINEER_ELEVATED
        3. ORCHESTRATOR_ELEVATED leaves node creation to the Orchestrator

        OBJECTIVE_REALIZATION_BOUND (work order 2026-12-02): an objective
        that declares its realization is always admitted from it, by the
        declared-realization Coordinator. One that declares none is admitted
        by this launch's policy: none under the PassthroughCoordinatorPolicy
        (the Engineer-driven flow handles it, as before), HELD with an
        admission finding under the declared-realization one.

        Returns a report of admissions performed and objectives held."""
        passthrough = isinstance(self.coordinator.policy,
                                 PassthroughCoordinatorPolicy)
        admissions = []
        held = []
        standing = standing_objective(self.plan)
        for objective in self.plan.active_objectives():
            oid = objective["objective_id"]
            if oid == standing:
                # DEC-32: the standing engineering objective is the
                # Engineer's own; the Coordinator never routes it.
                continue
            existing_runs = self.plan.active_orchestration_runs(oid)
            if existing_runs:
                continue
            declared = objective.get("realization")
            if passthrough and not declared:
                continue
            existing_proposals = self.plan.proposals_by_status(
                "ADMITTED", "DUPLICATE", "QUEUED_FOR_YOU",
                "WAITING", "APPLIED")
            has_prior_work = any(
                p.get("objective_id") == oid
                for p in existing_proposals)
            if has_prior_work:
                continue
            service = self.declared_coordinator if declared \
                else self.coordinator
            try:
                result = service.admit_objective(oid, now)
                if result.get("held"):
                    if result.get("recorded"):
                        held.append({
                            "objective_id": oid,
                            "findings": [f["kind"] for f in
                                         result.get("findings") or []]})
                    continue
                if not result.get("new"):
                    continue
                run = result.get("run")
                if run is None:
                    continue
                node = self.coordinator.create_initial_node(
                    run, objective, now)
                admissions.append({
                    "objective_id": oid,
                    "decision_id": result["decision"]["decision_id"],
                    "run_id": run["orchestration_id"],
                    "mode": run["mode"],
                    "initial_node": node["node_id"] if node else None,
                })
            except Exception as exc:
                admissions.append({
                    "objective_id": oid,
                    "error": "%s: %s" % (type(exc).__name__, exc),
                })
        report = {}
        if admissions:
            report["admitted"] = admissions
        if held:
            report["held"] = held
        return report

    def _close_realized_runs(self, now):
        """Complete the runs no Delegator completes (work order
        2026-12-02): before it, a DIRECT run and an ENGINEER_ELEVATED run
        stayed ACTIVE for good, since only the Delegator's COMPLETE_RUN and
        the end state of an orchestrated run completed a run.
        - DIRECT: when every unit of the run is done, the run completes
          through the same closure check and outcome record as COMPLETE_RUN
          (D-TF-75), and its project-less objective with it.
        - ENGINEER_ELEVATED: the Engineer completes its objective
          (PROJECT_COMPLETE, closure-checked); the run then completes, its
          outcome naming the Engineer's completion.
        Returns one entry per run completed or refused."""
        from .closure import DONE_NODE_STATES, OUTCOME_KEY
        out = []
        for run in self.plan.active_orchestration_runs():
            run_id = run["orchestration_id"]
            mode = run["mode"]
            if mode == "DIRECT":
                nodes = self.plan.orchestration_nodes(run_id)
                if not nodes or any(n["status"] not in DONE_NODE_STATES
                                    for n in nodes):
                    continue
                applicator = OrchestrationApplicator(
                    self.plan, orchestration_id=run_id, ro=self.ro,
                    store=self.taskforce.store,
                    context=self.problem_context)
                result = applicator._apply_complete_run(
                    {"class": "COMPLETE_RUN", "orchestration_id": run_id,
                     "objective_id": run["objective_id"],
                     "rationale": "DIRECT: every unit of the run is done"},
                    "direct-complete:%s" % run_id, now)
                if result.get("status") != "APPLIED":
                    # Refused (its closure does not hold yet): nothing
                    # moved; the end state names a DIRECT run nobody can
                    # move (DEC-36).
                    continue
                if getattr(self, "mail_configured", False):
                    self.mail_router(run["objective_id"]).close_run(
                        now, run_id)
                out.append({"orchestration_id": run_id, "mode": mode,
                            "objective_id": run["objective_id"],
                            "status": "APPLIED"})
            elif mode == "ENGINEER_ELEVATED":
                objective = self.plan.objective(run["objective_id"]) or {}
                if objective.get("status") != "COMPLETE":
                    continue
                nodes = self.plan.orchestration_nodes(run_id)
                closing = [dict(r) for r in self.plan.conn.execute(
                    "SELECT proposal_id, created_utc FROM proposals WHERE"
                    " objective_id = ? AND class = 'PROJECT_COMPLETE' AND"
                    " status = 'APPLIED' ORDER BY created_utc DESC,"
                    " proposal_id LIMIT 1", (run["objective_id"],))]
                from .closure import engineer_run_outcome
                outcome = engineer_run_outcome(self.plan, self.ro, dict(run))
                outcome["basis"]["completed_by"] = closing[0]["proposal_id"] \
                    if closing else None
                outcome["basis"]["nodes_not_done"] = [
                    n.get("node_key") for n in nodes
                    if n["status"] not in DONE_NODE_STATES]
                outcome.update(orchestration_id=run_id,
                               objective_id=run["objective_id"],
                               decision_id="engineer-complete:%s" % run_id,
                               recorded_utc=now,
                               ended_by="the Engineer's PROJECT_COMPLETE"
                               if closing else "the objective's closure,"
                               " with no PROJECT_COMPLETE")
                with self.plan.transaction() as cur:
                    self.plan.complete_orchestration_run(cur, run_id, now)
                    cur.execute(
                        "INSERT OR IGNORE INTO meta (key, value) VALUES"
                        " (?, ?)", (OUTCOME_KEY + run_id,
                                    json.dumps(outcome, sort_keys=True)))
                out.append({"orchestration_id": run_id, "mode": mode,
                            "objective_id": run["objective_id"],
                            "status": "APPLIED"})
        return out

    def _unit_refusals(self, orchestration_id, limit=10):
        """The Delegator's refused decisions on one run, newest first: what
        it is shown so it can decide otherwise. Its refused unit decisions
        (DEC-16), then what else was refused, a decision that is not well
        formed among them (D-TF-109)."""
        rows = unit_decisions(self.plan, orchestration_id=orchestration_id,
                              statuses=("REJECTED",))
        return [{"proposal_id": r["proposal_id"], "class": r["class"],
                 "node_key": r["body"].get("node_key"),
                 "reason": r.get("note") or "",
                 "decided_utc": r.get("decided_utc")}
                for r in reversed(rows)][:limit] + refused_decisions(
                    self.plan, self.plan.orchestration_run(orchestration_id),
                    limit)

    def stuck_units(self):
        """Every unit of an active orchestrated run that cannot move on its
        own, with its run, objective and engineering problem: the closing
        report's list (DEC-15, DEC-33). A unit waiting at the publication
        boundary (O19) is not stuck: ``authority_waits`` names it."""
        out = []
        for run in self.plan.active_orchestration_runs():
            if run["mode"] != "ORCHESTRATOR_ELEVATED":
                continue
            for outcome in stuck_outcomes(
                    self.plan, self.ro,
                    self.plan.orchestration_nodes(run["orchestration_id"]),
                    self.problem_context):
                if outcome.get("resolution_class") == AUTHORITY_RESOLUTION:
                    continue
                entry = dict(outcome)
                entry["orchestration_id"] = run["orchestration_id"]
                entry["objective_id"] = run["objective_id"]
                out.append(entry)
        return out

    def authority_waits(self):
        """Every unit of an active ORCHESTRATOR_ELEVATED or DIRECT run whose
        verified candidate waits for a publication permit, with its run and
        objective: the closing report's list of work waiting at the
        authority boundary (D-TF-92), apart from stuck units, completed
        runs and fulfillment."""
        out = []
        for run in self.plan.active_orchestration_runs():
            if run["mode"] not in WAITING_RUN_MODES:
                continue
            for wait in publication_waits(
                    self.plan, self.ro,
                    self.plan.orchestration_nodes(run["orchestration_id"]),
                    self.taskforce.store):
                entry = dict(wait)
                entry["objective_id"] = run["objective_id"]
                out.append(entry)
        return out

    def engineering_problems(self):
        """Every engineering problem of an active orchestrated run, with its
        state: the closing report's list (DEC-29)."""
        out = []
        for run in self.plan.active_orchestration_runs():
            if run["mode"] != "ORCHESTRATOR_ELEVATED":
                continue
            for problem in run_problems(self.plan, self.ro,
                                        run["orchestration_id"],
                                        self.problem_context):
                entry = dict(problem)
                entry["orchestration_id"] = run["orchestration_id"]
                out.append(entry)
        return out

    # ------------------------------------------------- the end state (DEC-36)

    def _closing_key(self, run_id, nodes):
        """The identity of one run's stuck state: its units not done, and
        (B21) the completed units that still need a decision, a rejected
        result (O15) or a session that admitted no command (O16), with the
        sequence each concerns."""
        from .closure import DONE_NODE_STATES
        from .outcomes import RERUN_OUTCOMES, derive_outcomes
        from .proposals_util import canonical_json_digest
        open_nodes = sorted((n["node_id"], n.get("status") or "")
                            for n in nodes
                            if n.get("status") not in DONE_NODE_STATES)
        state = open_nodes
        completed = [n for n in nodes if n.get("status") == "COMPLETED"]
        undecided = sorted(
            (o["node_id"], o["outcome"], o.get("sequence_id") or "")
            for o in derive_outcomes(self.plan, self.ro, nodes,
                                     self.taskforce.store)
            if o["outcome"] in RERUN_OUTCOMES) if completed else []
        if undecided:
            state = {"open": open_nodes, "undecided": undecided}
        return "closing:%s:%s" % (run_id, canonical_json_digest(state)[:32])

    def _closing_asked(self, run_id, nodes):
        """Whether the Delegator was told this run cannot move by itself,
        in exactly this state: its view then says so (asked once)."""
        return self.plan.conn.execute(
            "SELECT 1 FROM meta WHERE key = ?",
            (self._closing_key(run_id, nodes),)).fetchone() is not None

    def _record_authority_shown(self, run, shown, input_digest, now):
        """D-TF-92: the first Delegator cycle shown a waiting state, with
        the reasoning record it produced (by input digest) and each O19 as
        it was shown. Once per waiting state."""
        from .proposals_util import canonical_json_digest
        run_id = run["orchestration_id"]
        key = "%s%s:%s" % (AUTHORITY_SHOWN_KEY, run_id, canonical_json_digest(
            wait_identity(shown))[:32])
        record = {"orchestration_id": run_id,
                  "objective_id": run["objective_id"],
                  "input_digest": input_digest, "recorded_utc": now,
                  "rule": "D-TF-92 (O19)",
                  "units": [wait_record_fields(o) for o in shown]}
        with self.plan.transaction() as cur:
            cur.execute("INSERT OR IGNORE INTO meta (key, value) VALUES"
                        " (?, ?)", (key, json.dumps(record, sort_keys=True)))

    def _authority_wait(self, run, waits, now):
        """D-TF-92: a run with a unit whose verified candidate waits for a
        publication permit is not stuck and is not ended. Its wait is
        recorded once per waiting state (the units' identities), with each
        unit's outcome as derived, so the scan can read it against the
        authority's records; nothing of the run is retired, the run and
        its objective stay ACTIVE, and the Delegator is not told the run
        cannot move. Returns the end state's entry for the run."""
        from .proposals_util import canonical_json_digest
        run_id = run["orchestration_id"]
        key = "%s%s:%s" % (AUTHORITY_WAIT_KEY, run_id, canonical_json_digest(
            wait_identity(waits))[:32])
        record = {"orchestration_id": run_id,
                  "objective_id": run["objective_id"],
                  "mode": run["mode"], "recorded_utc": now,
                  "rule": "D-TF-92 (O19)",
                  "units": [wait_record_fields(w) for w in waits]}
        with self.plan.transaction() as cur:
            cur.execute("INSERT OR IGNORE INTO meta (key, value) VALUES"
                        " (?, ?)", (key, json.dumps(record, sort_keys=True)))
            recorded = cur.rowcount == 1
        t = self._tracer
        if t and recorded:
            say = getattr(t, "note", None) or t.result
            say("run %s waits at the authority boundary: %s" % (
                run_id[:24], "; ".join(
                    "%s (sequence %s, candidate %s) needs a %s" % (
                        w.get("node_key"), w["sequence_id"],
                        ((w.get("candidate") or {}).get("tree") or "?")[:12],
                        w.get("authority_requirement"))
                    for w in waits)))
        return {"orchestration_id": run_id,
                "objective_id": run["objective_id"],
                "waiting": True, "wait_key": key, "recorded": recorded,
                "authority_waits": waits}

    def end_state(self, now=None):
        """DEC-36 (PROP-32): every run ends by itself. At the driver's end
        state (quiet, nothing in flight) an active orchestrated run is
        stuck. The first time in a given state the Delegator is told so,
        once (its view's ``closing``). If the next end state finds the
        same state, the driver retires each unit not done, with the reason,
        and completes the run with its gaps named. A run with a unit whose
        verified candidate waits for a publication permit is neither:
        it waits at the authority boundary, recorded (D-TF-92). Returns
        what it did, one entry per run; empty when no run was left open."""
        now = now or instant(self.clock.now())
        acted = []
        for run in self.plan.active_orchestration_runs():
            # A DIRECT run has no Delegator to tell; it gets the same two
            # passes, so work still settling has one more round
            # (work order 2026-12-02: every realization path ends by
            # itself). The Engineer completes its own ENGINEER_ELEVATED
            # runs (_close_realized_runs).
            if run["mode"] not in ("ORCHESTRATOR_ELEVATED", "DIRECT"):
                continue
            run_id = run["orchestration_id"]
            nodes = self.plan.orchestration_nodes(run_id)
            if not nodes:
                continue
            waits = publication_waits(self.plan, self.ro, nodes,
                                      self.taskforce.store)
            if waits:
                acted.append(self._authority_wait(run, waits, now))
                continue
            key = self._closing_key(run_id, nodes)
            if self.plan.conn.execute("SELECT 1 FROM meta WHERE key = ?",
                                      (key,)).fetchone() is None:
                with self.plan.transaction() as cur:
                    cur.execute("INSERT OR IGNORE INTO meta (key, value)"
                                " VALUES (?, ?)", (key, now))
                acted.append({"orchestration_id": run_id,
                              "objective_id": run["objective_id"],
                              "asked": True})
                continue
            applicator = OrchestrationApplicator(
                self.plan, orchestration_id=run_id, ro=self.ro,
                store=self.taskforce.store, context=self.problem_context)
            ended = applicator.end_run(now, NO_MOVE_LEFT)
            ended["orchestration_id"] = run_id
            ended["objective_id"] = run["objective_id"]
            if ended.get("status") == "APPLIED":
                # I-43: the end state closes the run's open mail, EXPIRED
                # with the reason, and its notices with it.
                self.mail_router(run["objective_id"]).close_run(
                    now, run_id)
            acted.append(ended)
            t = self._tracer
            if t:
                # Written at once: an end state falls between two steps, and
                # a line buffered there is dropped with the next quiet step.
                say = getattr(t, "note", None) or t.result
                if ended.get("status") == "APPLIED":
                    say("run %s ended at the end state: %s" % (
                        run_id[:24],
                        ended.get("fulfillment") or "completed"))
                else:
                    say("run %s could not be ended: %s" % (
                        run_id[:24],
                        ended.get("reason") or ended.get("status")))
        return acted

    # ------------------------------------------- fixes in effect (DEC-38)

    def self_update(self, now=None):
        """DEC-38: put a published fix to this repository's own code in
        effect. With ``[deployment] self_update`` and a clean checkout, the
        driver moves its checkout to the canonical ref's commit when that
        commit holds every fix that is published but not yet run (or to the
        newest of those fixes that holds no published fix whose objective
        is not FULFILLED, D-TF-105), checks
        that the new code starts, and asks to be restarted into it. A
        failed check moves the checkout back and is recorded, so the
        problem says the fix failed the start-up check. Returns the
        restart ({"from", "to", "commits"}), or None."""
        ctx = self.problem_context
        if not (ctx.self_update and ctx.repo_is_code):
            return None
        pending = []
        for problem in self.engineering_problems():
            if problem["state"] == FIX_PUBLISHED:
                for commit in problem.get("pending_commits") or []:
                    if commit not in pending:
                        pending.append(commit)
        # Work order 5, section 11: a fix the standing objective received
        # is put in effect once its objective is FULFILLED, that is once its
        # independent review accepted it; never before.
        received = []
        try:
            received = received_publications(self.plan, self.ro, ctx)
        except Exception:
            received = []
        for entry in received:
            if entry["fulfilled"] and entry["commit"] not in pending:
                pending.append(entry["commit"])
        if not pending:
            return None
        now = now or instant(self.clock.now())
        root = ctx.code_root
        canonical = self.engineer.environment.declaration.get(
            "canonical_ref") or "refs/heads/main"
        target = deployment.ref_commit(ctx.repo_path, canonical)
        if not target or not all(deployment.is_ancestor(c, target, root)
                                 for c in pending):
            return None
        # D-TF-105: a published fix whose objective is not FULFILLED is put
        # in effect by no other fix's deployment either.
        held = [e for e in received if not e["fulfilled"]]
        if any(deployment.is_ancestor(e["commit"], target, root)
               for e in held):
            clear = [c for c in pending if not any(
                deployment.is_ancestor(e["commit"], c, root) for e in held)]
            if not clear:
                with self.plan.transaction() as cur:
                    self.plan.emit_workforce_event(
                        cur, "self_update_held:%s:%s" % (
                            target, ",".join(sorted(
                                e["commit"] for e in held))),
                        "self_update_held", target,
                        {"reason": "every fix to put in effect was made on a"
                                   " published fix whose objective is not"
                                   " fulfilled", "pending": pending,
                         "held": [dict(e) for e in held]}, now)
                return None
            # The published commits follow one another on the one ref, so
            # the newest clear one holds the others.
            target = next((c for c in clear if all(
                deployment.is_ancestor(other, c, root) for other in clear)),
                clear[-1])
            pending = [c for c in clear
                       if deployment.is_ancestor(c, target, root)]
        if not deployment.clean(root):
            with self.plan.transaction() as cur:
                self.plan.emit_workforce_event(
                    cur, "self_update_blocked:%s" % target,
                    "self_update_blocked", target,
                    {"reason": "the driver's checkout has uncommitted"
                               " changes", "code_root": str(root)}, now)
            return None
        previous = ctx.code_revision
        # The tests the published fixes carry: the start-up check runs them
        # in the new checkout, and the restarted driver runs them again as
        # its first act (SELF_UPDATE_EFFECTIVE).
        tests = deployment.changed_tests(root, previous, target)
        ok, words = deployment.checkout_detached(root, target)
        if ok:
            ok, words = deployment.self_check(root, tests=tests)
        if not ok:
            if previous:
                deployment.checkout_detached(root, previous)
            with self.plan.transaction() as cur:
                for commit in pending:
                    self.plan.emit_workforce_event(
                        cur, "self_update_failed:%s:%s" % (target, commit),
                        "self_update_failed", commit,
                        {"reason": (words or "")[-600:], "target": target,
                         "from": previous, "tests": tests}, now)
            return None
        facts = {"from": previous, "to": target, "commits": pending,
                 "tests": tests, "code_root": str(root),
                 "canonical_ref": canonical,
                 "received": [dict(e) for e in received
                              if e["commit"] in pending]}
        if held:
            facts["held"] = [dict(e) for e in held]
        with self.plan.transaction() as cur:
            self.plan.emit_workforce_event(
                cur, "self_update:%s" % target, "self_update", target,
                facts, now)
        return {"from": previous, "to": target, "commits": pending,
                "tests": tests}

    def record_self_update_effect(self, now=None):
        """Work order 5, section 11 (SELF_UPDATE_EFFECTIVE): a driver
        started by a DEC-38 restart is the deployed version. Its first act
        is to run, from its own code, the tests the fixes it deployed
        carry, and to record what they showed, once per deployed revision.
        Returns the record, or None when this start followed no restart."""
        ctx = self.problem_context
        revision = ctx.code_revision
        if not revision:
            return None
        row = self.plan.conn.execute(
            "SELECT facts FROM workforce_events WHERE event_kind ="
            " 'self_update' AND subject_id = ? ORDER BY event_id DESC"
            " LIMIT 1", (revision,)).fetchone()
        if row is None:
            return None
        done = self.plan.conn.execute(
            "SELECT 1 FROM workforce_events WHERE event_key = ?",
            ("self_update_effective:%s" % revision,)).fetchone()
        if done is not None:
            return None
        try:
            deployed = json.loads(row["facts"] or "{}") or {}
        except ValueError:
            deployed = {}
        tests = list(deployed.get("tests") or [])
        ok, words, summary = deployment.run_tests(ctx.code_root, tests)
        record = {"revision": revision, "from": deployed.get("from"),
                  "commits": deployed.get("commits") or [],
                  "code_root": str(ctx.code_root), "tests": tests,
                  "passed": bool(ok and tests), "summary": summary,
                  "output_tail": (words or "")[-1500:]}
        now = now or instant(self.clock.now())
        with self.plan.transaction() as cur:
            self.plan.emit_workforce_event(
                cur, "self_update_effective:%s" % revision,
                "self_update_effective", revision, record, now)
        return record

    # ------------------------------------- Taskforce stewardship (DEC-22)

    def _journal_snapshot(self):
        row = self.ro.execute(
            "SELECT COUNT(*) AS n FROM transition_journal").fetchone()
        head = self.ro.execute(
            "SELECT entry_hash FROM transition_journal ORDER BY seq DESC"
            " LIMIT 1").fetchone()
        return {"entries": int(row["n"] if row else 0),
                "head_hash": head["entry_hash"] if head else None}

    def stewardship_service(self):
        """B22: stewardship over frozen triggers. The Engineer's stewardship
        reasoner judges; the Engineer service's workforce path applies
        through the roster, with the objective's retention budget."""
        from .proposals import ProposalError, validate_proposal
        from .stewardship import EngineerStewardshipPolicy, StewardshipService

        def apply_decision(proposal, now):
            try:
                validate_proposal(proposal)
                return self.engineer._dispose_workforce(proposal, None, now)
            except ProposalError as exc:
                return {"class": proposal["class"], "status": "REFUSED",
                        "reason": str(exc)[:500]}

        return StewardshipService(
            self.plan, self.ro, self.taskforce.roster,
            EngineerStewardshipPolicy(self.engineer.policy),
            apply_decision=apply_decision, snapshot=self._journal_snapshot,
            tracer=self._tracer)

    def reconcile_seats(self, now=None):
        """Work order 6 (D-TF-118): each seat's current, review-aware
        support, and every support it lost recorded once (the roster's
        rule, a StewardshipTrigger, the acknowledgment), at a driver start
        and before each stewardship pass. Never fatal to the run."""
        from .seat_support import reconcile_seat_support
        now = now or instant(self.clock.now())
        try:
            return reconcile_seat_support(self.plan, self.ro,
                                          self.taskforce.roster, now)
        except Exception as exc:
            if self._tracer:
                self._tracer.warn("seat support reconciliation failed: %s"
                                  % exc)
            return [{"error": "%s: %s" % (type(exc).__name__, exc)}]

    def steward(self, now=None):
        """DEC-22 at the driver's end state, over B22's frozen triggers: the
        DEC-22 passes recorded before triggers existed are backfilled once,
        then every pending trigger is evaluated exactly once and applied
        through the roster. Returns one entry per decision; empty when there
        was nothing to decide."""
        from .stewardship import backfill_dec22
        now = now or instant(self.clock.now())
        try:
            backfill_dec22(self.plan, self.taskforce.store, now)
        except Exception as exc:
            if self._tracer:
                self._tracer.warn("DEC-22 backfill failed: %s" % exc)
        # Work order 6 (D-TF-118): reviews finished during the run may have
        # changed what a seat stands on.
        self.reconcile_seats(now)
        service = self.stewardship_service()
        try:
            return service.run_pending(now)
        except Exception as exc:
            # No answer is applied without being recorded first; what was
            # recorded is applied at the next end state.
            if self._tracer:
                self._tracer.warn("stewardship failed: %s" % exc)
            return [{"error": "%s: %s" % (type(exc).__name__, exc)}]

    def _steward_dec22(self, now=None):
        """Superseded by ``steward`` (B22); kept for its record format,
        which ``stewardship.backfill_dec22`` reads.

        DEC-22 (PROP-19): the Engineer, as steward of the Taskforce,
        decides retention for orchestrated work once at the driver's end
        state. The candidates are the undecided qualifying demonstrations
        from orchestrated assignments; the answer is recorded before use by
        the view's digest, so an unchanged candidate set is never asked
        again (I-9). Each decision is charged to the objective of its
        candidate's newest demonstration and applied by the Engineer
        service's own workforce path, with the roster's checks. Returns one
        entry per decision; empty when there was nothing to decide."""
        import json as _json
        from .proposals import ProposalError, validate_proposal
        from .proposals_util import canonical_json_digest
        view = stewardship_view(self.plan, self.ro, self.taskforce.roster)
        if not view["candidates"]:
            return []
        now = now or instant(self.clock.now())
        t = self._tracer
        store = self.taskforce.store
        policy = self.engineer.policy
        policy_id = getattr(policy, "policy_id", None) \
            or type(policy).__name__
        digest = canonical_json_digest({"policy_id": policy_id, "view": view})
        address = self.plan.stewardship_for_digest(digest)
        if address is not None:
            record = _json.loads(store.get(address).decode("utf-8"))
        else:
            if t:
                t.sub("steward %d retention candidate(s)"
                      % len(view["candidates"]))
            steward = getattr(policy, "steward", None)
            try:
                answer = steward(view) if callable(steward) \
                    else standing_stewardship_rule(view)
            except Exception as exc:
                # No answer: nothing is recorded, and the candidates are
                # asked again at the next end state.
                if t:
                    t.warn("stewardship failed: %s" % exc)
                return [{"error": "%s: %s" % (type(exc).__name__, exc)}]
            record = {"shape": STEWARDSHIP_SHAPE, "input_digest": digest,
                      "policy_id": policy_id, "view": view,
                      "decisions": list(answer or [])}
            exchange = getattr(policy, "last_stewardship_exchange", None)
            if callable(steward) and exchange:
                record["exchange"] = exchange
            address = store.put(_json.dumps(
                record, sort_keys=True, default=str).encode("utf-8"))
            with self.plan.transaction() as cur:
                self.plan.record_stewardship(cur, digest, address)
        by_key = {(c["specialist_id"], c["capability"], c["role"]): c
                  for c in view["candidates"]}
        snapshot = self._journal_snapshot()
        results, seen = [], set()
        for raw in record.get("decisions") or []:
            item, why = validate_decision(raw, view)
            if item is None:
                results.append({"status": "REFUSED", "reason": why})
                continue
            key = (item["specialist_id"], item["capability"], item["role"])
            if key in seen:
                continue
            seen.add(key)
            proposal = proposal_for(item, by_key[key], snapshot, digest)
            try:
                validate_proposal(proposal)
                result = self.engineer._dispose_workforce(proposal, None, now)
            except ProposalError as exc:
                result = {"class": item["class"], "status": "REFUSED",
                          "reason": str(exc)[:500]}
            result["charged_to"] = proposal["objective_id"]
            results.append(result)
            if t:
                t.result("stewardship %s %s %s:%s -> %s" % (
                    item["class"], item["specialist_id"][:16],
                    item["capability"], item["role"],
                    result.get("status")))
        return results

    def _findings_of(self, sequence_ids):
        """The findings specialists reported on these sequences, as plain
        rows, oldest first."""
        if not sequence_ids:
            return []
        marks = ",".join("?" for _ in sequence_ids)
        return read_rows(
            self.plan.conn,
            "SELECT * FROM findings WHERE sequence_id IN (%s)"
            " ORDER BY admitted_utc, finding_id" % marks, list(sequence_ids))

    def mail_router(self, objective_id):
        """The mail router for one objective (PROP-37): the names no
        message may carry (I-37: the catalog's workers, providers and
        models, the routing policy's routes) and the objective's mail
        settings as recorded at its first contract (I-48)."""
        from . import mail
        if self._mail_forbidden is None:
            words = set()
            for sp in self.taskforce.roster.specialists():
                words.update((sp.get("handle"), sp.get("provider"),
                              sp.get("model")))
            routing = getattr(self.taskforce.roster.pool, "routing", None)
            if routing is not None:
                for r in routing.describe().get("routes") or []:
                    words.update((r.get("name"), r.get("provider"),
                                  r.get("model")))
            self._mail_forbidden = sorted(w for w in words if w)
        return mail.Router(self.plan, forbidden_words=self._mail_forbidden,
                           settings=mail.settings_of(self.plan, objective_id)
                           or self.mail_settings,
                           store=self.taskforce.store)

    def _record_delegator_reading(self, router, run_id, mail_view, orch,
                                  now):
        """The Delegator's reasoning over its mail (work order 2026-12-01,
        the second, phase 9): a record naming each message it was shown,
        with its sender, kind and body sha256, bound to the orchestration
        reasoning's input digest. Returns its id, or None when it was shown
        no mail or reasoned on nothing new."""
        from . import mail
        shown = mail_view.get("messages") or []
        digest = orch.get("input_digest")
        if not shown or not digest:
            return None
        mailbox = mail.principal("ORCHESTRATOR", run_id)
        record = {"shape": "orchestrator-mail/v1", "input_digest": digest,
                  "mailbox": mailbox,
                  "messages": [{k: m.get(k) for k in (
                      "message_id", "sender", "kind", "body_sha256",
                      "in_reply_to", "forward_of")} for m in shown]}
        rid, address = router.record_reasoning(now, "ORCHESTRATOR", mailbox,
                                               digest, record)
        router.observed_by_role(now, mailbox,
                                [m["message_id"] for m in shown], rid,
                                address)
        return rid

    def _staffing_signals(self, run_id):
        """The Taskforce's word to a run's Delegator (SYSTEM:TASKFORCE,
        PROP-46): each unit of the run that waits to be staffed, once per
        unit and cause (the key names no clock reading, I-40)."""
        try:
            waits = self.taskforce.staffing_waits()
        except Exception:
            return []
        out = []
        for node in self.plan.orchestration_nodes(run_id) if waits else []:
            binding = self.plan.authority_binding_for_node(node["node_id"])
            wait = waits.get((binding or {}).get("sequence_id"))
            if not wait:
                continue
            out.append({"kind": "NOTICE",
                        "key": "STAFFING:%s:%s" % (node.get("node_key"),
                                                   wait.get("cause")),
                        "body": "Unit %s waits to be staffed: %s." % (
                            node.get("node_key"), wait.get("words"))})
        return out

    def _run_mail(self, run, bindings, now):
        """(router, view) of one run's mail: its settings are fixed once
        the run has admitted a contract (I-48); notices whose time ran out
        are closed; each new pace or deadline signal is sent once, from the
        driver to the run's Delegator (PROP-33); and the view holds each
        open message, its sender in words, and the Delegator's notices in
        effect with their time left (PROP-34, PROP-40)."""
        from . import mail
        from .engineer_mail import sender_words
        objective_id, run_id = run["objective_id"], run["orchestration_id"]
        if any(b.get("sequence_id") for b in bindings):
            # A launch that does not configure mail records it off: its
            # contracts carry no clause (I-48).
            configured = self.mail_settings \
                if getattr(self, "mail_configured", True) \
                else dict(self.mail_settings, enabled=False)
            mail.fix_settings(self.plan, objective_id, configured, now)
        router = self.mail_router(objective_id)
        router.sweep(now)
        mailbox = mail.principal("ORCHESTRATOR", run_id)
        signals = [(mail.SYSTEM_DRIVER, s) for s in mail.pace_signals(
            self.plan, run_id, now, self._launch, router.settings)]
        staffing = getattr(self, "_staffing_signals", None)
        signals += [(mail.SYSTEM_TASKFORCE, s)
                    for s in (staffing(run_id) if staffing else [])]
        for sender, signal in signals:
            key = "mail-signal:%s:%s" % (run_id, signal["key"])
            if self.plan.conn.execute("SELECT 1 FROM meta WHERE key = ?",
                                      (key,)).fetchone() is not None:
                continue
            out = router.send(now, sender, signal["kind"],
                              signal["body"], recipient=mailbox,
                              origin={"kind": "signal",
                                      "key": signal["key"]})
            with self.plan.transaction() as cur:
                cur.execute("INSERT OR IGNORE INTO meta (key, value) VALUES"
                            " (?, ?)", (key, ",".join(out["messages"])))
        sessions = {s["attempt_id"]: s for s in mail.sessions(
            self.plan, orchestration_id=run_id)}

        def words(sender):
            return sender_words(self.plan, sender, sessions)

        def first_sender(m):
            if not m.get("forward_of"):
                return None
            row = self.plan.conn.execute(
                "SELECT sender FROM mail_messages WHERE message_id = ?",
                (m["forward_of"],)).fetchone()
            return words(row["sender"]) if row else None

        messages = [dict(m, sender_words=words(m["sender"]),
                         first_sender_words=first_sender(m))
                    for m in router.mailbox(mailbox)]
        notices = router.notices_in_effect(now, sender=mailbox)
        return router, {"messages": messages, "notices": notices}

    def _run_orchestration_cycles(self, now):
        """Run the Orchestrator per active ORCHESTRATOR_ELEVATED run.

        Each run gets its own scoped view and a fresh applicator so
        decisions from simultaneous objectives never land in the wrong
        run."""
        combined = {
            "orchestrator_cycle": True,
            "decisions": [],
            "had_activity": False,
            "delegate_to_engineer": [],
        }
        for run in self.plan.active_orchestration_runs():
            if run["mode"] != "ORCHESTRATOR_ELEVATED":
                continue
            run_id = run["orchestration_id"]
            obj = self.plan.objective(run["objective_id"])
            if obj is None:
                continue
            # PROP-36 (DEC-46): each unit's declared parts and the run's
            # budget projections are in the Delegator's view, only where
            # there are any, so a run with none is shown exactly as before.
            run_nodes = [self._with_parts(nd) for nd in
                         self.plan.orchestration_nodes(run_id)]
            run = self._with_projections(run)
            run_edges = []
            run_bindings = []
            run_outputs = []
            for nd in run_nodes:
                run_edges.extend(
                    self.plan.edges_for_node(nd["node_id"], "inbound"))
                ab = self.plan.authority_binding_for_node(nd["node_id"])
                if ab:
                    run_bindings.append(ab)
                run_outputs.extend(
                    self.plan.outputs_for_node(nd["node_id"]))
            # The Delegator reads what its units found and what the
            # Engineer made of each unit, from the work itself.
            run_engineering = []
            for nd in run_nodes:
                eb = self._engineering_view_of(nd)
                if eb:
                    run_engineering.append(eb)
            run_findings = self._findings_of(
                [b["sequence_id"] for b in run_bindings
                 if b.get("sequence_id")])
            # FINDING_OWNERSHIP: the run's Delegator is shown the findings
            # it owns. A sequence two runs share (one contract admitted for
            # both) gives its findings one owner, and the other run's
            # Delegator is not shown them (work order 2026-12-02, phase 20).
            from . import ownership as _ownership
            elsewhere = _ownership.owned_elsewhere(
                self.plan, [f["finding_id"] for f in run_findings],
                "ORCHESTRATOR@%s" % run_id)
            run_findings = [f for f in run_findings
                            if f["finding_id"] not in elsewhere]
            # DEC-15: the units that cannot move on their own, derived from
            # state every cycle, each with its engineering problem and the
            # decisions the problem's state permits (DEC-33); the unit
            # decisions refused (DEC-16); the run's open problems; and
            # whether the run cannot move by itself (DEC-36).
            run_outcomes = stuck_outcomes(
                self.plan, self.ro, run_nodes, self.problem_context)
            run_refusals = self._unit_refusals(run_id)
            run_open = open_problems(self.plan, self.ro, run_id,
                                     self.problem_context)
            closing = self._closing_asked(run_id, run_nodes)
            # PROP-33, PROP-34, PROP-40: the run's mail, its pace and
            # deadline signals, and the Delegator's notices in effect.
            router, mail_view = self._run_mail(run, run_bindings, now)
            t = self._tracer
            if t:
                t.sub("orchestrate %s (%d nodes)" % (
                    run["objective_id"][:24], len(run_nodes)))
                for outcome in run_outcomes:
                    line = "unit %s: %s (%s)" % (
                        outcome.get("node_key"), outcome["label"],
                        outcome["reason"])
                    problem = outcome.get("problem")
                    if problem:
                        line += " · problem %s: %s" % (
                            problem["kind"], problem["words"])
                    t.sub(line)
                if closing:
                    t.sub("the run cannot move by itself: the Delegator is"
                          " asked once to retire or complete")
            # PROP-46 (DEC-56): capacity by pool, with no names, and the
            # objective's outside_specialists headroom. Not in the digest:
            # the Delegator is asked by the outcomes, not by capacity.
            taskforce_state = self.taskforce.roster.snapshot()
            taskforce_state["capacity"] = dict(
                self.taskforce.roster.capacity_by_pool(sorted({
                    (n.get("capability"), n.get("organizational_role"))
                    for n in run_nodes
                    if n.get("capability") and n.get("status") not in (
                        "COMPLETED", "CANCELLED", "SUPERSEDED")})),
                outside_specialists_headroom=self.plan.budget_headroom(
                    run["objective_id"], "outside_specialists"))
            # Work order 7 (phases 7, 8, 16): research capacity by kind, the
            # research budget beside the engineering one, and each research
            # question's newest corroboration view.
            research_rows = rf.views_for_reasoning(
                self.plan, orchestration_id=run_id)
            _rbid, rbudget = rf.budget(self.plan, run["objective_id"])
            research_state = {
                "views": [{"question_id": row["question_id"],
                           "view_id": row["view_id"],
                           "view_digest": row["view_digest"],
                           "text": text} for row, text in research_rows],
                "capacity": rf.capacity(self.taskforce.roster),
                "budget": {"budget_id": _rbid,
                           "limits": rbudget["limits"],
                           "used": rf.budget_usage(self.plan,
                                                   run["objective_id"])}}
            orch = self.orchestrator.run_cycle(
                objectives=[obj],
                projects=self.plan.projects(run["objective_id"]),
                taskforce_state=taskforce_state,
                runs=[run], nodes=run_nodes, edges=run_edges,
                authority_bindings=run_bindings,
                node_outputs=run_outputs,
                findings=run_findings,
                engineering_bindings=run_engineering,
                unit_outcomes=run_outcomes,
                refusals=run_refusals,
                open_problems=run_open,
                closing=closing,
                mail=mail_view,
                follow_on=candidate_lib.follow_on(
                    self.plan, run["objective_id"]),
                research=research_state)
            # Work order 7 (phase 17): a Delegator cycle that reasoned over
            # research views records each reading against its record.
            if research_rows and orch.get("input_digest") and \
                    not orch.get("replayed") and \
                    self.plan.orchestration_for_digest(
                        orch["input_digest"]) is not None:
                for row, _text in research_rows:
                    rf.record_consumption(
                        self.plan, row, "ORCHESTRATOR",
                        "orchestration:%s" % orch["input_digest"], now)
            # The messages the Delegator was shown: its reasoning record
            # names each one (DELIVERED, then OBSERVED_READ), and the
            # decisions it gave act on them under that record.
            mail_reasoning_id = self._record_delegator_reading(
                router, run_id, mail_view, orch, now)
            # FINDING_OWNERSHIP: the run's findings the Delegator reasoned
            # over for the first time were its planning stimulus. The
            # stimulus names a reasoning record that exists: an answer the
            # policy did not record (an empty one, from a policy that keeps
            # none) is no reasoning a reader can find.
            if run_findings and orch.get("input_digest") and \
                    not orch.get("replayed") and \
                    self.plan.orchestration_for_digest(
                        orch["input_digest"]) is not None:
                from . import ownership
                with self.plan.transaction() as cur:
                    ownership.record_stimuli(
                        self.plan, cur,
                        [f["finding_id"] for f in run_findings],
                        ownership.ORCHESTRATOR,
                        "orchestration:%s" % orch["input_digest"], now)
            # D-TF-92: the Delegator was shown a unit waiting at the
            # publication boundary (O19) in a cycle it reasoned over:
            # recorded once per waiting state, naming that reasoning record.
            shown = [o for o in run_outcomes
                     if o.get("resolution_class") == AUTHORITY_RESOLUTION]
            if shown and orch.get("input_digest") and \
                    not orch.get("replayed") and \
                    self.plan.orchestration_for_digest(
                        orch["input_digest"]) is not None:
                self._record_authority_shown(run, shown,
                                             orch["input_digest"], now)
            if orch.get("decisions") and \
                    not orch.get("already_applied"):
                if t:
                    kinds = {}
                    for d in orch["decisions"]:
                        k = d.get("class", "?")
                        kinds[k] = kinds.get(k, 0) + 1
                    t.result("opus decisions: %s" % ", ".join(
                        "%s x%d" % (k, n) for k, n in sorted(kinds.items())))
                applicator = OrchestrationApplicator(
                    self.plan, orchestration_id=run_id,
                    ro=self.ro, store=self.taskforce.store,
                    context=self.problem_context,
                    reasoning_digest=orch.get("input_digest"),
                    router=router, mail_reasoning_id=mail_reasoning_id)
                applied = applicator.apply(orch["decisions"], now)
                # I-43: a run that completed closes its open mail.
                if (self.plan.orchestration_run(run_id) or {}).get(
                        "status") != "ACTIVE":
                    router.close_run(now, run_id)
                if t:
                    for item in applied:
                        if item.get("class") in UNIT_DECISION_CLASSES:
                            t.result("%s %s: %s" % (
                                item["class"], item.get("node_key", "?"),
                                item.get("reason") or item.get("status")))
                        elif item.get("status") == "REFUSED":
                            # A refused completion says why: without it the
                            # terminal shows a run that simply stays open.
                            t.result("%s refused: %s" % (
                                item.get("class", "?"),
                                item.get("reason") or "no reason given"))
                orch["applied"] = applied
                if hasattr(self.plan,
                           "persist_orchestration_application"):
                    self.plan.persist_orchestration_application(
                        orch.get("input_digest"), applied)
            combined["decisions"].extend(
                orch.get("decisions", []))
            if orch.get("had_activity"):
                combined["had_activity"] = True
            combined["delegate_to_engineer"].extend(
                orch.get("delegate_to_engineer", []))
        return combined

    def _with_parts(self, node):
        """The unit as the Delegator sees it: with its declared parts and
        their plan status, when it declared any (PROP-36)."""
        declared = part_lib.node_parts(self.plan, node["node_id"],
                                       active_only=False)
        if not declared:
            return node
        return dict(node, parts=[
            {"name": p["name"], "part_id": p["part_id"],
             "status": p["status"]} for p in declared])

    def _with_projections(self, run):
        """The run as the Delegator sees it: with its newest budget
        projections, when it has any (PROP-36)."""
        recorded = part_lib.projections(self.plan, run["orchestration_id"])
        if not recorded:
            return run
        return dict(run, projections=[
            {"projection_id": p["projection_id"], "verdict": p["verdict"],
             "new_units": p["new_units"], "need": p["need"],
             "headroom": p["headroom"], "reason": p["reason"]}
            for p in recorded[-3:]])

    def _realize_engineer_nodes(self, now):
        """The ENGINEER_ELEVATED entry (work order 2026-12-02, phase 6;
        ENGINEERING_REASONING_APPLIED).

        The Coordinator's ENGINEER_REASONING node is realized by an
        EngineeringDesignRequest that Engineer.Planning answers
        (``design.py``): this files the request (the objective, its
        declared realization, its design constraints and their identity)
        and marks the node EXECUTING. The planning cycle that first
        proposes work for the objective adopts the request with its own
        recorded reasoning, and the node completes then.

        Before, this step asked the Engineer's reasoner the objective's
        text in a separate model call, stored the answer as the node's
        output and completed the node; nothing ever read that answer, and
        the planning cycle planned the objective on its own anyway.

        Returns one entry per request filed."""
        from . import design
        results = []
        for run in self.plan.active_orchestration_runs():
            if run["mode"] != "ENGINEER_ELEVATED":
                continue
            run_id = run["orchestration_id"]
            objective = self.plan.objective(run["objective_id"])
            if objective is None:
                continue
            nodes = self.plan.orchestration_nodes(
                run_id, status="PENDING")
            for node in nodes:
                if node.get("realization_kind") != "ENGINEER_REASONING":
                    continue
                request = design.design_request(run, node, objective)
                with self.plan.transaction() as cur:
                    design.file_request(self.plan, cur, request, now)
                    self.plan.update_node_status(
                        cur, node["node_id"], "EXECUTING", now)
                results.append({
                    "node_id": node["node_id"],
                    "decision_id": request["request_id"],
                    "design_request": request["request_id"],
                    "constraints_sha256": request["constraints_sha256"],
                })
        return results

    # ------------------------------------------------- the Engineer block

    def _engineering_view_of(self, node):
        """What the Delegator sees of the Engineer's work on one unit: a
        contract unit's assessment request, with the adopted verdict and
        its reason or operator action; otherwise the node's engineering
        binding, if any."""
        if node.get("realization_kind") == "TASK_CONTRACT":
            binding = self.plan.engineering_request(
                unit_request(self.plan, node)["request_id"])
            if binding is not None:
                binding = dict(binding)
                meta = adopted_verdict(binding)
                if meta:
                    binding["verdict"] = meta.get("verdict")
                    if meta.get("note"):
                        binding["note"] = meta["note"]
                return binding
        return self.plan.engineering_binding_for_node(node["node_id"])

    def _assess_units(self, now):
        """The Engineer block (DEC-3; PROP-2 to PROP-4; I-2, I-9).

        Every contract unit is assessed by the Engineer before it is
        admitted, and its session is seeded with the guidance the
        Engineer wrote. Per run, the units awaiting assessment form one
        batch: one view, one answer, one adopted decision per unit. The
        answer is recorded before anything uses it, keyed by the view's
        digest, so a replay never re-asks; a unit the answer leaves
        unassessed waits, visibly, until the batch changes. A policy
        without an ``assess`` seam is answered by the standing
        assessment rule.

        Returns one entry per unit considered (adopted ones carry their
        ``decision_id``) and one per batch that could not be assessed."""
        import json as _json
        from .proposals_util import canonical_json_digest
        results = []
        t = self._tracer
        store = self.taskforce.store
        policy = self.engineer.policy
        policy_id = getattr(policy, "policy_id", None) \
            or type(policy).__name__
        for run in self.plan.active_orchestration_runs():
            run_id = run["orchestration_id"]
            objective = self.plan.objective(run["objective_id"])
            if objective is None:
                continue
            batch = []
            for node in self.plan.orchestration_nodes(
                    run_id, status="PENDING"):
                if node.get("realization_kind") != "TASK_CONTRACT":
                    continue
                if self.plan.authority_binding_for_node(
                        node["node_id"]) is not None:
                    continue
                inputs = unit_inputs(self.plan, node)
                request = unit_request(self.plan, node)
                binding = self.plan.engineering_request(
                    request["request_id"])
                if binding is None:
                    # A unit the applicator did not file (the
                    # Coordinator's direct unit, or one created before
                    # requests were filed) is filed here, identically.
                    with self.plan.transaction() as cur:
                        file_assessment_request(
                            self.plan, cur, request, now)
                    binding = self.plan.engineering_request(
                        request["request_id"])
                if binding.get("adopted_utc"):
                    continue
                batch.append((node, request, inputs))
            if not batch:
                continue
            view = assessment_view(
                objective["text"], run_id, batch,
                repository=self.engineer.repository_context)
            # Work order 7 (phase 16): what the run's research streams have
            # reported, as compact corroboration views. Only when there are
            # any, so a view without research is digested as before.
            research_rows = rf.views_for_reasoning(
                self.plan, orchestration_id=run_id)
            if research_rows:
                view["research"] = [text for _row, text in research_rows]
            digest = canonical_json_digest(
                {"policy_id": policy_id, "view": view})
            address = self.plan.assessment_for_digest(digest)
            replayed = address is not None
            if replayed:
                record = _json.loads(store.get(address).decode("utf-8"))
            else:
                if t:
                    t.sub("assess %d unit(s) of %s" % (
                        len(batch), run_id[:24]))
                assess = getattr(policy, "assess", None)
                try:
                    answer = assess(view) if callable(assess) \
                        else standing_assessment_rule(view)
                except Exception as exc:
                    # No answer was given: nothing is recorded, and the
                    # batch is asked again on a later step.
                    if t:
                        t.warn("assessment of %s failed: %s" % (
                            run_id[:24], exc))
                    results.append({
                        "orchestration_id": run_id,
                        "error": "%s: %s" % (type(exc).__name__, exc)})
                    continue
                record = {"shape": ASSESSMENT_SHAPE,
                          "input_digest": digest,
                          "policy_id": policy_id,
                          "view": view,
                          "assessments": list(answer or [])}
                exchange = getattr(policy, "last_assessment_exchange", None)
                if callable(assess) and exchange:
                    record["exchange"] = exchange
                address = store.put(_json.dumps(
                    record, sort_keys=True, default=str).encode("utf-8"))
                with self.plan.transaction() as cur:
                    self.plan.record_assessment(cur, digest, address)
            # Work order 7 (phase 17): the Engineer's assessment was shown
            # these views; each reading is recorded against its record.
            for row, _text in research_rows:
                rf.record_consumption(self.plan, row, "ENGINEER",
                                      "assessment:%s" % digest, now)
            unit_ids = set(node["node_id"] for node, _r, _i in batch)
            answered = {}
            for raw in record.get("assessments") or []:
                item, _problem = validate_assessment(raw, unit_ids)
                if item is not None and item["node_id"] not in answered:
                    answered[item["node_id"]] = (
                        item, raw.get("rule") if isinstance(raw, dict)
                        else None)
            for node, request, _inputs in batch:
                hit = answered.get(node["node_id"])
                if hit is None:
                    if t:
                        t.sub("unit %s: no usable assessment; it waits"
                              % node.get("node_key", "?"))
                    results.append({
                        "node_id": node["node_id"], "assessed": False,
                        "input_digest": digest, "replayed": replayed})
                    continue
                item, rule = hit
                decision = {"shape": ASSESSMENT_SHAPE,
                            "input_digest": digest,
                            "policy_id": policy_id,
                            "engineering_request_id": request["request_id"],
                            "assessment": item}
                if rule:
                    decision["rule"] = rule
                decision_address = store.put(_json.dumps(
                    decision, sort_keys=True, default=str).encode("utf-8"))
                decision_id = "ed_" + decision_address.split(":", 1)[-1][:32]
                meta = {"verdict": item["verdict"], "policy_id": policy_id,
                        "shape": ASSESSMENT_SHAPE,
                        "address": decision_address}
                note = item.get("operator_action") or item.get("reason")
                if note:
                    meta["note"] = str(note)[:500]
                if rule:
                    meta["rule"] = rule
                with self.plan.transaction() as cur:
                    self.plan.adopt_engineering_decision(
                        cur, request["request_id"], decision_id,
                        decision_address, now,
                        route_metadata=_json.dumps(meta, sort_keys=True),
                        input_digest=digest)
                if t:
                    t.result("assessed %s -> %s" % (
                        node.get("node_key", "?"), item["verdict"]))
                results.append({"node_id": node["node_id"],
                                "decision_id": decision_id,
                                "verdict": item["verdict"],
                                "replayed": replayed})
        return results

    def _answer_engineer_mail(self, now):
        """The Engineer's mailbox (PROP-41; work order 2026-12-01, the
        second, phases 4 and 9). Per active objective with open mail in
        ``ENGINEER@<objective>``: one view, one answer, one typed action
        per message. The record (the view, every message it names, the
        answer) is kept in the store and in ``mail_reasoning`` before any
        action is taken, keyed by the view's digest, so a replay never asks
        again; the messages it names are DELIVERED and OBSERVED_READ under
        it, and each action is recorded with it. No mail, no prompt; with
        the objective's ``mail_answers`` spent, no prompt either. A policy
        without a ``answer_mail`` seam is answered by the standing rule.
        Returns one entry per objective considered."""
        from . import engineer_mail, mail
        from .proposals_util import canonical_json_digest
        results = []
        if not getattr(self, "mail_configured", False) or \
                not mail._has_tables(self.plan):
            return results
        t = self._tracer
        store = self.taskforce.store
        policy = self.engineer.policy
        policy_id = getattr(policy, "policy_id", None) \
            or type(policy).__name__
        standing = standing_objective(self.plan)
        boxes = [r["mailbox"] for r in self.plan.conn.execute(
            "SELECT DISTINCT mailbox FROM mail_messages WHERE mailbox LIKE"
            " 'ENGINEER@%' AND status IN (?, ?, ?, ?) ORDER BY mailbox",
            mail.OPEN).fetchall()]
        for box in boxes:
            objective_id = mail.parse_principal(box)[1]
            objective = self.plan.objective(objective_id)
            if objective is None or objective.get("status") != "ACTIVE":
                continue
            router = self.mail_router(objective_id)
            rows = router.mailbox(box)
            if not rows:
                continue
            left = max(0, int(router.settings.get("mail_answers", 20)) -
                       engineer_mail.answers_used(self.plan, objective_id))
            view = engineer_mail.view(
                self.plan, objective, rows,
                router.notices_in_effect(now, sender=box), left)
            digest = canonical_json_digest({"policy_id": policy_id,
                                            "view": view})
            known = self.plan.conn.execute(
                "SELECT reasoning_id, address FROM mail_reasoning WHERE"
                " input_digest = ? AND mailbox = ?",
                (digest, box)).fetchone()
            if known is not None:
                record = json.loads(store.get(known["address"]).decode(
                    "utf-8"))
                rid, address = known["reasoning_id"], known["address"]
            else:
                rule = None
                if left <= 0:
                    actions, rule = engineer_mail.budget_rule(view), \
                        engineer_mail.SPENT_RULE
                else:
                    answer = getattr(policy, "answer_mail", None)
                    if t:
                        t.sub("the Engineer answers %d message(s) of %s" % (
                            len(rows), objective_id[:24]))
                    try:
                        if callable(answer):
                            actions = answer(view)
                        else:
                            actions = engineer_mail.standing_rule(view)
                            rule = engineer_mail.STANDING_RULE
                    except Exception as exc:
                        # No answer: nothing is recorded, and the batch is
                        # asked again on a later step.
                        if t:
                            t.warn("the Engineer's mail of %s: %s" % (
                                objective_id[:24], exc))
                        results.append({"objective_id": objective_id,
                                        "error": "%s: %s" % (
                                            type(exc).__name__, exc)})
                        continue
                record = {"shape": engineer_mail.MAIL_SHAPE,
                          "input_digest": digest, "policy_id": policy_id,
                          "view": view, "messages": view["messages"],
                          "actions": list(actions or [])}
                if rule:
                    record["rule"] = rule
                exchange = getattr(policy, "last_mail_exchange", None)
                if rule is None and exchange:
                    record["exchange"] = exchange
                rid, address = router.record_reasoning(
                    now, "ENGINEER", box, digest, record)
            router.observed_by_role(now, box, [m["message_id"]
                                               for m in rows], rid, address)
            by_view = {m["message_id"]: m for m in view["messages"]}
            by_row = {m["message_id"]: m for m in rows}
            applied = []
            for raw in record.get("actions") or []:
                item, why = engineer_mail.validate_action(raw, by_view)
                if item is None:
                    applied.append({"applied": False, "note": why})
                    continue
                message = dict(by_row[item["message_id"]],
                               **by_view[item["message_id"]])
                applied.append(engineer_mail.apply_action(
                    router, self.plan, now, item, message, rid, objective,
                    standing_objective=standing))
            if t:
                for a in applied:
                    t.result("mail %s: %s%s" % (
                        a.get("message_id", "?")[:16], a.get("action", "?"),
                        "" if a.get("applied") else
                        " (not applied: %s)" % a.get("note")))
            results.append({"objective_id": objective_id,
                            "reasoning_id": rid, "input_digest": digest,
                            "replayed": known is not None,
                            "applied": [a for a in applied
                                        if a.get("applied")],
                            "not_applied": [a for a in applied
                                            if not a.get("applied")]})
        if any(a.get("finding_id") for r in results
               for a in r.get("applied") or []):
            # Work order 6 (launch A, D-TF-122): a problem raised by mail is
            # a finding admitted after this step gave its owners, and the
            # Delegator may consume it this same step. It gets its owner
            # now, so no planner consumes a finding nobody owns.
            from . import ownership
            ownership.assign_owners(self.plan, now)
        return results

    def _close_finished_mailboxes(self, now):
        """The Engineer's mailbox closes with its objective: each objective
        that is COMPLETE and still has an Engineer mailbox not closed."""
        from . import mail
        if not mail._has_tables(self.plan):
            return []
        closed = []
        for row in self.plan.conn.execute(
                "SELECT DISTINCT m.mailbox, o.objective_id FROM mail_messages"
                " m JOIN objectives o ON m.mailbox = 'ENGINEER@' ||"
                " o.objective_id WHERE o.status = 'COMPLETE' AND m.status"
                " NOT IN (?, ?, ?, ?, ?)",
                mail.FINAL + (mail.CREATED,)).fetchall():
            router = self.mail_router(row["objective_id"])
            closed.append({"objective_id": row["objective_id"],
                           "outstanding": router.close_objective(
                               now, row["objective_id"])})
        return closed

    def _diagnose_problems(self, now):
        """The Engineer's diagnosis of engineering problems (DEC-29 to
        DEC-31; I-9, I-29, I-30).

        Each stuck unit of an orchestrated run whose cause needs
        engineering files one engineering request. Per run, the problems
        awaiting a diagnosis form one batch: one view, one answer, one
        adopted decision per problem, recorded before use and keyed by the
        view's digest, so a replay never re-asks. A run with no problem
        prompts nothing. A FIX is recorded as the Engineer's own finding
        for the standing engineering objective, which its planning cycle
        acts on; without a standing objective the problem says so. A
        policy without a ``diagnose`` seam is answered by the standing
        diagnosis rule. Returns one entry per problem considered."""
        import json as _json
        from .findings import FindingError, admit_finding
        from .proposals_util import canonical_json_digest
        results = []
        t = self._tracer
        store = self.taskforce.store
        policy = self.engineer.policy
        policy_id = getattr(policy, "policy_id", None) \
            or type(policy).__name__
        standing = standing_objective(self.plan)
        for run in self.plan.active_orchestration_runs():
            if run["mode"] != "ORCHESTRATOR_ELEVATED":
                continue
            run_id = run["orchestration_id"]
            objective = self.plan.objective(run["objective_id"])
            if objective is None:
                continue
            nodes = self.plan.orchestration_nodes(run_id)
            by_id = {n["node_id"]: n for n in nodes}
            batch = []
            for outcome in derive_outcomes(self.plan, self.ro, nodes, store):
                problem = problem_of(self.plan, self.ro, outcome, store)
                if problem is None:
                    continue
                request = problem_request(problem)
                binding = self.plan.engineering_request(request["request_id"])
                if binding is None:
                    with self.plan.transaction() as cur:
                        file_problem_request(self.plan, cur, request, now)
                    binding = self.plan.engineering_request(
                        request["request_id"])
                if binding.get("adopted_utc"):
                    continue
                batch.append((problem, by_id.get(problem["node_id"]) or {},
                              request))
            if not batch:
                continue
            view = diagnosis_view(
                objective["text"], run_id,
                [(problem, node) for problem, node, _r in batch],
                repository=self.engineer.repository_context,
                standing_objective=standing)
            digest = canonical_json_digest(
                {"policy_id": policy_id, "view": view})
            address = self.plan.diagnosis_for_digest(digest)
            replayed = address is not None
            if replayed:
                record = _json.loads(store.get(address).decode("utf-8"))
            else:
                if t:
                    t.sub("diagnose %d engineering problem(s) of %s" % (
                        len(batch), run_id[:24]))
                diagnose = getattr(policy, "diagnose", None)
                try:
                    answer = diagnose(view) if callable(diagnose) \
                        else standing_diagnosis_rule(view)
                except Exception as exc:
                    # No answer: nothing is recorded, and the batch is
                    # asked again on a later step.
                    if t:
                        t.warn("diagnosis of %s failed: %s" % (
                            run_id[:24], exc))
                    results.append({
                        "orchestration_id": run_id,
                        "error": "%s: %s" % (type(exc).__name__, exc)})
                    continue
                record = {"shape": DIAGNOSIS_SHAPE,
                          "input_digest": digest,
                          "policy_id": policy_id,
                          "view": view,
                          "diagnoses": list(answer or [])}
                exchange = getattr(policy, "last_diagnosis_exchange", None)
                if callable(diagnose) and exchange:
                    record["exchange"] = exchange
                address = store.put(_json.dumps(
                    record, sort_keys=True, default=str).encode("utf-8"))
                with self.plan.transaction() as cur:
                    self.plan.record_diagnosis(cur, digest, address)
            problem_ids = set(p["problem_id"] for p, _n, _r in batch)
            answered = {}
            for raw in record.get("diagnoses") or []:
                item, _why = validate_diagnosis(raw, problem_ids)
                if item is not None and item["problem_id"] not in answered:
                    answered[item["problem_id"]] = (
                        item, raw.get("rule") if isinstance(raw, dict)
                        else None)
            for problem, node, request in batch:
                hit = answered.get(problem["problem_id"])
                if hit is None:
                    if t:
                        t.sub("problem on %s: no usable diagnosis; it waits"
                              % problem.get("node_key", "?"))
                    results.append({"problem_id": problem["problem_id"],
                                    "diagnosed": False,
                                    "input_digest": digest,
                                    "replayed": replayed})
                    continue
                item, rule = hit
                meta = {"verdict": item["verdict"], "policy_id": policy_id,
                        "shape": DIAGNOSIS_SHAPE,
                        "problem_id": problem["problem_id"],
                        "note": diagnosis_note(item)}
                if rule:
                    meta["rule"] = rule
                if item["verdict"] == "FIX" and standing:
                    try:
                        meta["finding_id"] = admit_finding(
                            self.plan, fix_finding(
                                problem, item, standing,
                                run["objective_id"]), now)
                    except FindingError as exc:
                        meta["finding_error"] = str(exc)[:300]
                    else:
                        # Work order 6 (D-TF-122): the Engineer's planning
                        # cycle may consume this finding later in this
                        # step. It gets its owner now.
                        from . import ownership
                        ownership.assign_owners(self.plan, now)
                decision = {"shape": DIAGNOSIS_SHAPE,
                            "input_digest": digest,
                            "policy_id": policy_id,
                            "engineering_request_id": request["request_id"],
                            "problem": problem,
                            "diagnosis": item}
                if rule:
                    decision["rule"] = rule
                decision_address = store.put(_json.dumps(
                    decision, sort_keys=True, default=str).encode("utf-8"))
                decision_id = "ed_" + decision_address.split(":", 1)[-1][:32]
                meta["address"] = decision_address
                with self.plan.transaction() as cur:
                    self.plan.adopt_engineering_decision(
                        cur, request["request_id"], decision_id,
                        decision_address, now,
                        route_metadata=_json.dumps(meta, sort_keys=True),
                        input_digest=digest)
                if t:
                    t.result("diagnosed %s on %s -> %s" % (
                        problem["kind"], problem.get("node_key", "?"),
                        item["verdict"]))
                results.append({"problem_id": problem["problem_id"],
                                "node_id": problem["node_id"],
                                "decision_id": decision_id,
                                "verdict": item["verdict"],
                                "replayed": replayed})
        return results

    def _adopted_guidance(self, meta):
        """The guidance of an adopted assessment, read back from its
        content-addressed decision (I-2: the bytes the session is seeded
        with are the bytes the Engineer wrote)."""
        import json as _json
        address = (meta or {}).get("address")
        if not address:
            return None
        decision = _json.loads(
            self.taskforce.store.get(address).decode("utf-8"))
        guidance = (decision.get("assessment") or {}).get("guidance")
        return guidance if isinstance(guidance, str) and guidance.strip() \
            else None

    def _repair_incomplete_bindings(self, now):
        """One-time repair: backfill missing identity tiers on existing
        authority bindings. Runs during the step that detects them."""
        import json as _json
        for run in self.plan.active_orchestration_runs():
            for node in self.plan.orchestration_nodes(
                    run["orchestration_id"]):
                binding = self.plan.authority_binding_for_node(
                    node["node_id"])
                if binding is None:
                    continue
                if binding.get("contract_digest") and \
                        binding.get("requirement_digest"):
                    continue
                seq_id = binding.get("sequence_id")
                if not seq_id:
                    continue
                updates = {}
                seq_row = self.ro.execute(
                    "SELECT contract_digest FROM sequences"
                    " WHERE sequence_id = ?",
                    (seq_id,)).fetchone()
                if seq_row and not binding.get("contract_digest"):
                    updates["contract_digest"] = seq_row[
                        "contract_digest"]
                rh = binding.get("record_hash")
                if rh and not binding.get("requirement_digest"):
                    rec = self.ro.execute(
                        "SELECT content_address FROM records"
                        " WHERE record_hash = ?",
                        (rh,)).fetchone()
                    if rec:
                        try:
                            payload = _json.loads(
                                self.taskforce.store.get(
                                    rec["content_address"]
                                ).decode("utf-8"))
                            from contract_library.digests import \
                                requirement_digest as _rd
                            updates["requirement_digest"] = _rd(payload)
                        except Exception:
                            pass
                if updates:
                    with self.plan.transaction() as cur:
                        self.plan.update_authority_binding(
                            cur, binding["binding_id"], **updates)

    def _release_accepted_dependencies(self, now):
        """When a predecessor sequence is accepted, release the
        corresponding project_workstream_dependency and bind the
        accepted artifact address. Returns list of releases."""
        releases = []
        for project in self.plan.active_projects():
            for ws in self.plan.workstreams(project["project_id"]):
                deps = self.plan.dependencies_for_workstream(
                    ws["workstream_id"])
                for dep in deps:
                    if dep.get("released_utc") is not None:
                        continue
                    source_ws = self.plan.generalized_workstream(
                        dep["source_workstream_id"])
                    if source_ws is None:
                        continue
                    source_proposal = self.plan.proposal(
                        source_ws["proposal_id"])
                    if source_proposal is None:
                        continue
                    seq_id = source_proposal.get("sequence_id")
                    if not seq_id:
                        continue
                    seq_row = self.ro.execute(
                        "SELECT state FROM sequences WHERE sequence_id = ?",
                        (seq_id,)).fetchone()
                    if seq_row is None:
                        continue
                    if seq_row["state"] not in ("ACCEPTED", "COMPLETED"):
                        continue
                    acceptance = self.ro.execute(
                        "SELECT acceptance_sha256 FROM released_edges"
                        " WHERE predecessor_sequence_id = ? LIMIT 1",
                        (seq_id,)).fetchone()
                    artifact_addr = None
                    if acceptance:
                        artifact_addr = acceptance["acceptance_sha256"]
                    with self.plan.transaction() as cur:
                        self.plan.release_workstream_dependency(
                            cur, dep["source_workstream_id"],
                            dep["target_workstream_id"],
                            now, artifact_addr)
                    releases.append({
                        "source": dep["source_workstream_id"],
                        "target": dep["target_workstream_id"],
                        "artifact": artifact_addr,
                    })
        return releases

    def _admit_ready_workstreams(self, now):
        """Find Orchestrator-created workstreams that have no authority
        sequence yet, build proposals via the bridge, compile and admit.

        Returns a list of admission results, empty when nothing was ready."""
        results = []
        for project in self.plan.active_projects():
            objective = self.plan.objective(project["objective_id"])
            if objective is None:
                continue
            for ws in self.plan.workstreams(project["project_id"]):
                if ws.get("work_profile") is None:
                    continue
                existing = self.plan.workstream_by_proposal(
                    ws["proposal_id"])
                if existing is None:
                    continue
                proposal_row = self.plan.proposal(ws["proposal_id"])
                if proposal_row and proposal_row.get("sequence_id"):
                    continue
                deps = self.plan.dependencies_for_workstream(
                    ws["workstream_id"])
                all_released = all(
                    d.get("released_utc") is not None for d in deps)
                if deps and not all_released:
                    continue
                pred_edges = []
                for dep in deps:
                    addr = dep.get("accepted_artifact_address")
                    if addr:
                        pred_edges.append({
                            "edge_id": "on-" + dep[
                                "source_workstream_id"][:16],
                            "edge_kind": "RECORD",
                            "target": addr,
                            "observation_requirement": "ACCEPTANCE",
                        })
                proposal = workstream_to_proposal(
                    ws, objective["text"], project["project_id"],
                    predecessors=pred_edges if pred_edges else None)
                proposal["objective_id"] = project["objective_id"]
                try:
                    result = self.engineer._dispose_contract(
                        proposal, None, self.ro, now)
                    results.append({
                        "workstream_id": ws["workstream_id"],
                        "result": result})
                except Exception:
                    pass
        return results

    def _admit_ready_nodes(self, now):
        """Admit TASK_CONTRACT nodes whose predecessor authority identities
        are available. Nodes are admitted as BLOCKED in the authority
        plane when predecessors exist; t-s41 releases them when
        predecessors accept.

        Eligibility: every inbound edge's source node has an authority
        binding (so its identity tier is available for predecessor
        compilation). The orchestration edge may still be PENDING —
        authority readiness, not organizational release, gates admission.

        Returns a list of admission results."""
        results = []
        t = self._tracer
        for run in self.plan.active_orchestration_runs():
            run_id = run["orchestration_id"]
            objective = self.plan.objective(run["objective_id"])
            if objective is None:
                continue
            nodes = self.plan.orchestration_nodes(
                run_id, status="PENDING")
            for node in nodes:
                if node.get("realization_kind") != "TASK_CONTRACT":
                    continue
                binding = self.plan.authority_binding_for_node(
                    node["node_id"])
                if binding is not None:
                    continue
                # DEC-17, DEC-18: a unit whose binding the plan replaced
                # (FAILED by a retry, revision or retirement upstream;
                # SUPERSEDED for a re-bound dependent) is admitted again as
                # its next binding, forcing a new sequence (INV-54).
                prior = self.plan.authority_binding_for_node(
                    node["node_id"], current_only=False)
                rerun_ordinal = int(prior.get("binding_ordinal") or 1) + 1 \
                    if prior is not None else None

                # I-2, PROP-4: only a unit the Engineer assessed READY is
                # admitted, seeded with the guidance the Engineer wrote.
                # NEEDS_OPERATOR waits for you; INFEASIBLE goes back to
                # the Delegator (it sees the verdict and the reason).
                verdict = adopted_verdict(self.plan.engineering_request(
                    unit_request(self.plan, node)["request_id"]))
                if verdict is None:
                    if t:
                        t.sub("node %s: awaiting the Engineer's assessment"
                              % node.get("node_key", "?"))
                    continue
                if verdict.get("verdict") != "READY":
                    if t:
                        t.sub("node %s: the Engineer assessed it %s"
                              % (node.get("node_key", "?"),
                                 verdict.get("verdict")))
                    continue

                # An edge a retirement cancelled delivers nothing (DEC-18).
                inbound = live_edges(self.plan, node["node_id"], "inbound")
                all_bound = all(
                    self.plan.authority_binding_for_node(
                        e["source_node_id"]) is not None
                    for e in inbound)
                if not all_bound:
                    if t:
                        t.sub("node %s: waiting on predecessor bindings"
                              % node.get("node_key", "?"))
                    continue

                # PROP-11: a review unit binds the frozen record of the
                # unit it reviews (its REVIEW_OF edge, else its first
                # inbound edge); the compiler adds that edge itself.
                reviewed_edge = self._reviewed_edge(node, inbound)
                review_of = None
                if reviewed_edge is not None:
                    reviewed_binding = self.plan.authority_binding_for_node(
                        reviewed_edge["source_node_id"]) or {}
                    review_of = reviewed_binding.get("record_hash")
                    if not review_of:
                        if t:
                            t.sub("node %s: the reviewed unit has no frozen"
                                  " record yet" % node.get("node_key", "?"))
                        continue

                pred_edges = self._compile_node_predecessors(
                    node, exclude_edge_id=reviewed_edge["edge_id"]
                    if reviewed_edge is not None else None)
                if t:
                    t.sub("node %s: predecessors compiled (%d edges)"
                          % (node.get("node_key", "?"), len(pred_edges)))

                try:
                    guidance = self._adopted_guidance(verdict)
                    if guidance is None:
                        raise ValueError(
                            "the adopted READY assessment carries no"
                            " guidance")
                    # PROP-36 (DEC-46): the unit's declared parts reach its
                    # frozen contract.
                    declared = part_lib.contract_parts(self.plan,
                                                       node["node_id"])
                    proposal = node_to_proposal(
                        dict(node, declared_parts=declared) if declared
                        else node, objective["text"],
                        predecessors=pred_edges if pred_edges else None,
                        guidance=guidance, review_of=review_of)
                    proposal["objective_id"] = run["objective_id"]
                    if self.review_obligations and \
                            proposal.get("review_of") and \
                            reviewed_edge is not None:
                        # Work order 6 (D-TF-115): the obligation this
                        # review fills, by its place among the reviews of
                        # the unit it reviews; named in its frozen prompt.
                        from . import review_policy
                        proposal["review_of"]["obligation"] = \
                            review_policy.obligation_for_node(
                                self.plan, node,
                                self.plan.orchestration_node(
                                    reviewed_edge["source_node_id"]) or {},
                                review_of, run["objective_id"])
                    if rerun_ordinal is not None:
                        proposal["force_new_sequence"] = True
                        proposal["rerun_ordinal"] = rerun_ordinal
                    result = self.engineer._dispose_contract(
                        proposal, None, self.ro, now)
                    if result and result.get("sequence_id"):
                        self._create_full_authority_binding(
                            node, result, now,
                            binding_ordinal=rerun_ordinal or 1)
                        if declared:
                            # The parts are bound to the binding's sequence.
                            bound = self.plan.authority_binding_for_node(
                                node["node_id"])
                            if bound is not None:
                                with self.plan.transaction() as cur:
                                    part_lib.record_binding(
                                        cur, node["node_id"], bound, now)
                        if t:
                            t.result("admitted %s -> seq %s (6 tiers bound%s)"
                                     % (node.get("node_key", "?"),
                                        result["sequence_id"][:16],
                                        ", binding %d" % rerun_ordinal
                                        if rerun_ordinal else ""))
                    results.append({
                        "node_id": node["node_id"],
                        "result": result})
                except Exception as exc:
                    if t:
                        t.warn("node %s: %s" % (
                            node.get("node_key", "?"), exc))
                    results.append({
                        "node_id": node["node_id"],
                        "error": "%s: %s" % (type(exc).__name__, exc),
                    })
        return results

    @staticmethod
    def _reviewed_edge(node, inbound):
        """The inbound edge naming the unit a review unit reviews: its
        REVIEW_OF edge, else (a reviewer unit with an inbound edge,
        PROP-11) its first one. None for a unit that is not a review."""
        if (node.get("organizational_role") or "").lower() != "reviewer":
            return None
        for edge in inbound:
            if edge.get("dependency_kind") == "REVIEW_OF":
                return edge
        return inbound[0] if inbound else None

    def _compile_node_predecessors(self, node, exclude_edge_id=None):
        """Compile orchestration edges into authority predecessor edges.

        Uses the source node's authority binding to determine the
        correct identity tier (record_hash, contract_digest, or
        requirement_digest). Compiles from all inbound edges regardless
        of organizational release status — authority readiness is
        determined by binding availability, not edge RELEASED state.
        ``exclude_edge_id`` is a review's own edge on the record it
        reviews, which the compiler binds as ``review-of``."""
        pred_edges = []
        inbound = [e for e in live_edges(self.plan, node["node_id"],
                                         "inbound")
                   if e["edge_id"] != exclude_edge_id]
        for edge in inbound:
            source_binding = self.plan.authority_binding_for_node(
                edge["source_node_id"])
            if source_binding is None:
                continue
            edge_kind = edge.get("authority_edge_kind") or "RECORD"
            if edge_kind == "RECORD" and source_binding.get("record_hash"):
                target = source_binding["record_hash"]
            elif edge_kind == "CONTRACT" and \
                    source_binding.get("contract_digest"):
                target = source_binding["contract_digest"]
            elif edge_kind == "REQUIREMENT" and \
                    source_binding.get("requirement_digest"):
                target = source_binding["requirement_digest"]
            elif source_binding.get("record_hash"):
                target = source_binding["record_hash"]
                edge_kind = "RECORD"
            else:
                continue
            pred_edges.append({
                "edge_id": edge["edge_id"],
                "edge_kind": edge_kind,
                "target": target,
                "observation_requirement": "ACCEPTANCE",
            })
        return pred_edges

    def _create_full_authority_binding(self, node, result, now,
                                       binding_ordinal=1):
        """Create a complete authority binding with all six identity tiers.

        Recovers every tier from the authority plane:
            proposal_id      — the intelligence-side proposal
            task_contract_id — from the TaskContractRecord payload
            requirement_digest — from the TaskContractRecord payload
            contract_digest  — from the TaskContractRecord payload
            record_hash      — from sequences
            sequence_id      — from admission result"""
        import json as _json
        from .proposals_util import canonical_json_digest
        sequence_id = result["sequence_id"]
        binding_id = "ab_" + canonical_json_digest({
            "node": node["node_id"],
            "sequence": sequence_id,
        })[:32]
        proposal_id = result.get("proposal_id")
        record_hash = None
        task_contract_id = None
        requirement_digest = None
        contract_digest = None
        seq_row = self.ro.execute(
            "SELECT record_hash, contract_digest"
            " FROM sequences WHERE sequence_id = ?",
            (sequence_id,)).fetchone()
        if seq_row:
            record_hash = seq_row["record_hash"]
            contract_digest = seq_row["contract_digest"]
        if record_hash:
            rec_row = self.ro.execute(
                "SELECT content_address FROM records"
                " WHERE record_hash = ?",
                (record_hash,)).fetchone()
            if rec_row:
                try:
                    addr = rec_row["content_address"]
                    payload = _json.loads(
                        self.taskforce.store.get(addr).decode("utf-8"))
                    task_contract_id = payload.get("task_contract_id")
                    if not contract_digest:
                        contract_digest = payload.get(
                            "contract_digest")
                    from contract_library.digests import \
                        requirement_digest as _rd
                    requirement_digest = _rd(payload)
                except Exception:
                    pass
        if not task_contract_id:
            task_contract_id = result.get("task_contract_id")
        if not contract_digest:
            proposal_row = self.plan.proposal(proposal_id)
            if proposal_row:
                contract_digest = proposal_row.get("contract_digest")
        with self.plan.transaction() as cur:
            self.plan.create_authority_binding(
                cur, binding_id, node["node_id"], now,
                binding_ordinal=binding_ordinal,
                proposal_id=proposal_id,
                task_contract_id=task_contract_id,
                requirement_digest=requirement_digest,
                contract_digest=contract_digest,
                record_hash=record_hash,
                sequence_id=sequence_id)
            self.plan.update_node_status(
                cur, node["node_id"], "EXECUTING")

    def _release_orchestration_edges(self, now):
        """Project authority acceptance onto orchestration edges.

        When a source node's authority sequence is accepted/completed,
        release its outbound orchestration edges, capture receipt
        provenance, and record the accepted node output."""
        releases = []
        for run in self.plan.active_orchestration_runs():
            run_id = run["orchestration_id"]
            for node in self.plan.orchestration_nodes(run_id):
                binding = self.plan.authority_binding_for_node(
                    node["node_id"])
                if binding is None or not binding.get("sequence_id"):
                    continue
                seq_id = binding["sequence_id"]
                seq_row = self.ro.execute(
                    "SELECT state FROM sequences WHERE sequence_id = ?",
                    (seq_id,)).fetchone()
                if seq_row is None:
                    continue
                if seq_row["state"] not in ("DEPENDENCIES_RELEASED",
                                             "COMPLETED"):
                    continue

                released_row = self.ro.execute(
                    "SELECT acceptance_sha256, release_sha256"
                    " FROM released_edges"
                    " WHERE predecessor_sequence_id = ? LIMIT 1",
                    (seq_id,)).fetchone()
                if released_row is None:
                    continue
                acc_sha = released_row["acceptance_sha256"]
                rel_sha = released_row["release_sha256"]

                outbound = self.plan.edges_for_node(
                    node["node_id"], direction="outbound")
                for edge in outbound:
                    if edge.get("status") != "PENDING":
                        continue
                    with self.plan.transaction() as cur:
                        self.plan.release_orchestration_edge(
                            cur, edge["edge_id"], now,
                            acceptance_receipt_sha256=acc_sha,
                            dependency_release_receipt_sha256=rel_sha)
                    releases.append({
                        "edge_id": edge["edge_id"],
                        "source_node": node["node_id"],
                        "acceptance": acc_sha,
                        "release": rel_sha,
                    })

                if node["status"] not in ("COMPLETED", "FAILED",
                                          "CANCELLED"):
                    artifact_sha = self._resolve_accepted_artifact(
                        seq_id, binding)
                    if artifact_sha:
                        from .proposals_util import canonical_json_digest
                        output_id = "out_" + canonical_json_digest({
                            "node": node["node_id"],
                            "artifact": artifact_sha,
                        })[:32]
                        output_kind = "RESEARCH_ARTIFACT" \
                            if node.get("work_profile") == "RESEARCH" \
                            else "ACCEPTED_ARTIFACT"
                        with self.plan.transaction() as cur:
                            self.plan.record_node_output(
                                cur, output_id, node["node_id"],
                                output_kind, now,
                                content_sha256=artifact_sha,
                                sequence_id=seq_id)
                    with self.plan.transaction() as cur:
                        self.plan.update_node_status(
                            cur, node["node_id"], "COMPLETED", now)
                        self.plan.update_authority_binding(
                            cur, binding["binding_id"],
                            status="COMPLETED")
        return releases

    def _resolve_accepted_artifact(self, sequence_id, binding):
        """Resolve the artifact from the specific accepted attempt.

        Uses the acceptance receipt to identify the exact attempt
        authority accepted, so retries/repairs don't substitute a
        different attempt's artifact. Falls back to the latest artifact
        when the receipt cannot be resolved."""
        try:
            accepted_attempt = None
            rel_row = self.ro.execute(
                "SELECT acceptance_sha256 FROM released_edges"
                " WHERE predecessor_sequence_id = ? LIMIT 1",
                (sequence_id,)).fetchone()
            if rel_row and rel_row["acceptance_sha256"]:
                try:
                    import json as _json
                    receipt_bytes = self.taskforce.store.get(
                        rel_row["acceptance_sha256"])
                    if receipt_bytes:
                        receipt = _json.loads(
                            receipt_bytes.decode("utf-8"))
                        accepted_attempt = receipt.get("attempt_id")
                except Exception:
                    pass
            if accepted_attempt:
                art_row = self.ro.execute(
                    "SELECT content_sha256 FROM attempt_artifacts"
                    " WHERE attempt_id = ? LIMIT 1",
                    (accepted_attempt,)).fetchone()
                if art_row:
                    return art_row["content_sha256"]
            row = self.ro.execute(
                "SELECT content_sha256 FROM attempt_artifacts"
                " WHERE sequence_id = ? ORDER BY rowid DESC LIMIT 1",
                (sequence_id,)).fetchone()
            return row["content_sha256"] if row else None
        except Exception:
            return None

    def _closing(self, steps, **extra):
        report = {
            "steps": len(steps),
            "reports": steps,
            "active_objectives": self.plan.active_objectives(),
            "waiting": self.plan.proposals_by_status(
                "WAITING", "QUEUED_FOR_YOU"),
            "in_flight": self.taskforce.in_flight(),
            # DEC-15: each unit that cannot move on its own, with its
            # reason, its engineering problem and the decisions open to the
            # Delegator; and every engineering problem with its state.
            "stuck_units": self.stuck_units(),
            "engineering_problems": self.engineering_problems(),
            # D-TF-92: each unit whose verified candidate waits at the
            # publication boundary: node, sequence, candidate, target and
            # the authority it needs. Waiting is not stuck, not complete
            # and not fulfilled.
            "authority_waits": self.authority_waits(),
        }
        report.update(extra)
        return report

    def run_until_stable(self, max_steps=64, quiet_steps=2,
                         end_state=False):
        """Repeat ``step`` until the loop is stable: ``quiet_steps``
        consecutive steps with no planning cycle and no Taskforce
        activity. Returns the closing report with what remains: active
        objectives and proposals waiting on YOUR registered authority.

        This form never waits: an attempt still executing at a provider
        simply leaves the loop quiet (``in_flight`` names it). ``run`` is
        the form that waits for it. With ``end_state`` this bounded form
        also ends the runs nobody can move (DEC-36), as ``run`` always
        does; without it, a stuck run stays as it is for inspection. A run
        whose completion is refused there is named in the report
        (``unended_runs``) and the loop ends: trying again changes nothing."""
        steps = []
        quiet = 0
        unended = []
        while len(steps) < max_steps:
            report = self.step()
            steps.append(report)
            quiet = quiet + 1 if report["quiet"] else 0
            if quiet >= quiet_steps:
                if end_state and not self.taskforce.in_flight() \
                        and not self.taskforce.paced():
                    ended = self.end_state()
                    if _moved(ended):
                        quiet = 0
                        continue
                    unended = _unended(ended)
                break
        else:
            raise RuntimeError(
                "no stable state within %d steps (runaway loop guard)"
                % max_steps)
        if end_state:
            # DEC-22: the steward decides retention at the end state,
            # before the closing report, so the report shows its decisions.
            return self._closing(steps, stewardship=self.steward(),
                                 unended_runs=unended)
        return self._closing(steps)

    def run(self, max_wall_seconds=3600.0, poll_seconds=15.0,
            quiet_steps=2, max_active_steps=512, sleep=None,
            on_step=None):
        """The production loop: step until a STABLE QUIET STATE — nothing
        left to do and nothing in flight.

        A quiet step with attempts still in flight is a wait: the driver
        sleeps ``poll_seconds`` and steps again, which is also what
        answers a specialist's permission requests and collects its
        result. ``max_wall_seconds`` bounds the whole run on the injected
        clock; ``max_active_steps`` is the runaway guard on steps that DID
        something (waiting does not count against it). ``sleep`` is
        injectable so the deterministic suites advance a manual clock
        instead of the wall. ``on_step`` observes each step report.

        Returns the closing report; ``stable`` says whether the quiet
        state was reached, ``timed_out`` whether the wall bound ended the
        run first (work then remains in flight and a later run resumes
        it)."""
        sleep = sleep or time.sleep
        started = self.clock.now()
        self._launch = {"started": instant(started),
                        "wall_seconds": float(max_wall_seconds)}
        steps = []
        quiet = 0
        active = 0
        waited = 0
        while True:
            report = self.step()
            steps.append(report)
            if on_step is not None:
                on_step(report)
            if not report["quiet"]:
                quiet = 0
                active += 1
                if active > max_active_steps:
                    raise RuntimeError(
                        "no stable state within %d active steps (runaway"
                        " loop guard)" % max_active_steps)
                continue
            # C43: READY work held back to space session starts is waited
            # for like a session in flight: the loop sleeps and sweeps again.
            if self.taskforce.in_flight() or self.taskforce.paced():
                quiet = 0
                elapsed = (self.clock.now() - started).total_seconds()
                if elapsed >= max_wall_seconds:
                    return self._closing(steps, stable=False,
                                         timed_out=True, waits=waited,
                                         stewardship=self.steward())
                waited += 1
                sleep(poll_seconds)
                continue
            quiet += 1
            if quiet >= quiet_steps:
                # DEC-38: a published fix to this driver's own code is put
                # in effect first, so the unit waiting on it can run again.
                restart = self.self_update()
                if restart:
                    return self._closing(steps, stable=True,
                                         timed_out=False, waits=waited,
                                         restart=restart)
                # DEC-36: every run ends by itself. A run whose completion
                # is refused is as it was: the launch ends and names it with
                # the reason, instead of trying again without end (the B26
                # production run stepped about once a second for 73 minutes
                # here, with no wall bound: nothing was in flight).
                ended = self.end_state()
                if _moved(ended):
                    quiet = 0
                    continue
                # DEC-22: the steward decides retention for orchestrated
                # work, before the closing report shows it.
                return self._closing(steps, stable=True, timed_out=False,
                                     waits=waited,
                                     stewardship=self.steward(),
                                     unended_runs=_unended(ended))
