"""Organizational closure predicates.

Authority determines whether each result satisfied its frozen contract.
Organization determines whether the collection of accepted results is
sufficient to finish the objective. These are separate questions.

This module answers the organizational question at the mutation boundary.
Every writer that can mark a node COMPLETED, a run COMPLETED, or an
objective COMPLETE calls these predicates first. The authority plane
(Sequencer, Verifier, acceptance, t-s41, publication permits) never
calls them and is never changed by them.

A NOT_EXAMINED review is valid authority work (VERIFIED, ACCEPTED,
COMPLETED). It does not satisfy the organization's review coverage.

Discharged work (design addendum PROP-17, DEC-20). A node is done when it
is COMPLETED, or CANCELLED by the Delegator's RETIRE_UNIT with a reason.
An admitted contract is discharged when its sequence is COMPLETED or
authority-terminal (SUPERSEDED, ABANDONED, DELEGATION_REVOKED), or when the
plan replaced or retired it (its binding is FAILED or SUPERSEDED) and no
attempt of it is in flight (a finished attempt of a halted sequence is not:
``attempts_in_flight``). Orchestrated research is covered by the run's
rule (I-14: an examined review of it, or of a unit that consumes it), not
by a review of its own record, so one finished review that examined
nothing does not hold the objective open when another covers the unit.
"""

import json

from .prompts import ACCEPTING_JUDGMENTS, JUDGMENT_REJECT
from .query import (
    REVIEW_CLASS,
    completion_obligations_from_work,
    design_answers,
    review_judgment_of_sequence,
    review_verdict_of_sequence,
    tasks,
    unexamined_reviews,
)
from .realization import (
    CONSTRAINTS_WITHOUT_DESIGN_PLANNER,
    admission_findings,
)

# A node that needs nothing more: done, or retired with a reason.
DONE_NODE_STATES = ("COMPLETED", "CANCELLED")

# D-TF-75 (B26): a completed run's fulfillment, kept apart from its
# lifecycle. Pilot 4's objective read COMPLETE when the driver's end state
# retired its rejected synthesis after the contracts budget refused the
# revision: the lifecycle ended, the work was not done.
FULFILLED = "FULFILLED"
LIMIT_EXHAUSTED = "LIMIT_EXHAUSTED"
COMPLETED_WITH_RETIRED_UNITS = "COMPLETED_WITH_RETIRED_UNITS"
COMPLETED_WITH_REJECTED_WORK = "COMPLETED_WITH_REJECTED_WORK"
COMPLETED_WITH_UNREVIEWED_WORK = "COMPLETED_WITH_UNREVIEWED_WORK"
# Work order 2026-12-02, phase 11: the run's own work is done, and an
# objective it REQUIRES (candidates.REQUIRED_BY) is not yet fulfilled.
AWAITING_REQUIRED_OBJECTIVES = "AWAITING_REQUIRED_OBJECTIVES"
FULFILLMENT_STATES = (FULFILLED, LIMIT_EXHAUSTED, COMPLETED_WITH_RETIRED_UNITS,
                      COMPLETED_WITH_REJECTED_WORK,
                      COMPLETED_WITH_UNREVIEWED_WORK,
                      AWAITING_REQUIRED_OBJECTIVES)
OUTCOME_KEY = "outcome:"
REPAIRS_SPENT = "the objective's repairs budget is spent"


def fulfillment_of(plan, run, retired, rejected, unreviewed, blocked):
    """D-TF-75: whether a run that has completed fulfilled its engineering
    obligations. FULFILLED when nothing was retired, rejected, left
    unreviewed or left without an admitted command;
    LIMIT_EXHAUSTED when work was retired or left rejected and a budget
    refused what it needed since the run began (a contract, or a repair);
    else COMPLETED_WITH_RETIRED_UNITS, COMPLETED_WITH_REJECTED_WORK or
    COMPLETED_WITH_UNREVIEWED_WORK, in that order. Returns the record the
    completion keeps: {lifecycle, fulfillment, basis}."""
    refused = [dict(r) for r in plan.conn.execute(
        "SELECT proposal_id, class, note, created_utc FROM proposals"
        " WHERE objective_id = ? AND status = 'REJECTED'"
        " AND created_utc >= ? AND (note LIKE 'budget:%' OR note LIKE ?)"
        " ORDER BY created_utc, proposal_id",
        (run["objective_id"], run.get("created_utc") or "",
         REPAIRS_SPENT + "%")).fetchall()]
    # PROP-46 (DEC-56): a unit retired while it waited to be staffed on a
    # spent budget (O17) was refused by that budget too, whether the
    # Delegator retired it or the driver's end state did (DEC-36).
    for r in plan.conn.execute(
            "SELECT proposal_id, class, body, created_utc FROM proposals"
            " WHERE objective_id = ? AND class = 'RETIRE_UNIT' AND status ="
            " 'APPLIED' AND created_utc >= ? ORDER BY created_utc,"
            " proposal_id", (run["objective_id"],
                             run.get("created_utc") or "")).fetchall():
        try:
            body = json.loads(r["body"] or "{}")
        except ValueError:
            continue
        reason = body.get("reason") or ""
        if body.get("outcome") == "O17" and "budget is spent" in reason:
            refused.append({"proposal_id": r["proposal_id"],
                            "class": r["class"],
                            "note": "waiting for staffing: %s" % reason,
                            "created_utc": r["created_utc"]})
    if not (retired or rejected or unreviewed or blocked):
        status = FULFILLED
    elif refused and (retired or rejected):
        status = LIMIT_EXHAUSTED
    elif retired:
        status = COMPLETED_WITH_RETIRED_UNITS
    elif rejected:
        status = COMPLETED_WITH_REJECTED_WORK
    else:
        status = COMPLETED_WITH_UNREVIEWED_WORK
    basis = {"retired": [r.get("node_key") for r in retired],
             "rejected": [r.get("node_key") for r in rejected],
             "unreviewed": list(unreviewed),
             "no_command_units": list(blocked),
             "refused_for_budget": [
                 {"proposal_id": r["proposal_id"],
                  "class": r["class"], "note": r["note"]}
                 for r in refused]}
    # D-TF-108: what the admission found of the objective's design
    # constraints, that no planner on its route reads them, is part of what
    # its fulfillment rests on.
    unread = [f["statement"]
              for f in admission_findings(plan, run["objective_id"])
              if f["kind"] == CONSTRAINTS_WITHOUT_DESIGN_PLANNER]
    if unread:
        basis["constraints_no_planner_read"] = unread
    # OBJECTIVE_RELATION (phase 11): the objectives this one REQUIRES are
    # part of its fulfillment basis. While one is not fulfilled, work done
    # here is not the objective fulfilled. A DISCOVERED_BY child never
    # appears here.
    required = required_basis(plan, run.get("objective_id"))
    if required:
        basis["required_objectives"] = required
        # What the run's own work came to, apart from what it awaits: the
        # objective is fulfilled once what it requires is
        # (candidates.objective_fulfillment derives that again later; the
        # record here is the state at the completion).
        basis["own_fulfillment"] = status
        if status == FULFILLED and any(
                r["fulfillment"] != FULFILLED for r in required):
            status = AWAITING_REQUIRED_OBJECTIVES
    return {"lifecycle": "COMPLETED", "fulfillment": status, "basis": basis}


GIVEN_UP_STATES = ("ABANDONED", "DELEGATION_REVOKED")

# D-TF-94 (work order 5): an engineering objective's semantic completion.
# The Engineer decides when its project closes (PROJECT_COMPLETE); whether
# the objective is fulfilled follows its independent reviews. The
# realization proof's design objective closed after three REJECT reviews
# and was recorded FULFILLED: PROJECT_COMPLETE, review ACCEPT and
# FULFILLED are three different facts.
ENGINEERING_REVIEW_POLICY = "engineering-review/v1"
DESIGN_ACCEPTED = "ACCEPTED"
DESIGN_REJECTED = "REJECTED"
DESIGN_UNREVIEWED = "UNREVIEWED"


# D-TF-100 (work order 5): the same on the orchestrated path. A source
# change its run had reviewed is governed by those reviews, as research is
# (I-14, I-25). Until then only research was: a run whose review rejected a
# change completed FULFILLED. A change of the standing objective's work must
# have a review (D-TF-101).
CHANGE_REVIEW_POLICY = "change-review/v1"
CHANGE_ACCEPTED, CHANGE_REJECTED, CHANGE_UNREVIEWED = (
    DESIGN_ACCEPTED, DESIGN_REJECTED, DESIGN_UNREVIEWED)


def _review_identity(row):
    attempts = row.get("attempts") or []
    return {"sequence_id": row.get("sequence_id"),
            "proposal_id": row.get("proposal_id"),
            "attempt_id": attempts[-1]["attempt_id"] if attempts else None,
            "verdict": row.get("review_verdict"),
            "judgment": row.get("review_judgment"),
            "reviews_record": row.get("reviews_record")}


def engineering_review_state(plan, work):
    """D-TF-94: the semantic completion of an objective's engineering work,
    read from its admitted work alone (``query.tasks`` rows, in proposal
    order), the same on every derivation.

    A design is a non-review contract of the objective that froze a record;
    a review is a REQUEST_REVIEW of a record. A review applies when it
    finished (COMPLETED), examined the work (EXAMINED), stated a judgment,
    and its frozen ``review_of`` names a design record of this objective.
    Every other finished review is named as excluded, with why (it
    reviewed no work of this objective, did not examine it, or stated no
    judgment).

    A design is superseded when a later design of the objective answers a
    review of it (``query.design_answers``): the later proposal names one of
    that review's findings in its provenance, or was made in the Engineer
    cycle that consumed one (findings.consumed_in_cycle;
    proposals.cycle_id). A review that did not examine the work, or judged
    nothing, is answered only by naming its findings (D-TF-98). A review
    that reported no finding cannot be answered. The current designs are
    those that were reviewed or revise a reviewed design, and were not
    superseded. Each current design is governed by its newest applicable
    review: ACCEPTED (ACCEPT or ACCEPT_WITH_NOTES), REJECTED (REJECT), or
    UNREVIEWED (none yet).

    The policy applies (``required``) once the objective subjected one of
    its designs to an independent review; it is ``satisfied`` when every
    current design is ACCEPTED."""
    designs, order = {}, {}
    for index, row in enumerate(work):
        if row.get("class") == REVIEW_CLASS or not row.get("record_hash") \
                or not row.get("sequence_id"):
            continue
        designs[row["record_hash"]] = row
        order[row["record_hash"]] = index
    applicable, excluded, targeted = {}, [], set()
    for index, row in enumerate(work):
        if row.get("class") != REVIEW_CLASS or row.get("state") != "COMPLETED":
            continue
        target = row.get("reviews_record")
        if target in designs:
            targeted.add(target)
        why = None
        if target not in designs:
            why = "it reviews no design record of this objective"
        elif row.get("review_verdict") != "EXAMINED":
            why = "it did not examine the work (%s)" % (
                row.get("review_verdict") or "nothing stated")
        elif row.get("review_judgment") is None:
            why = "it stated no judgment"
        elif row.get("review_governs") is False:
            # Work order 6 (D-TF-114): its facts did not hold.
            why = "its evidence did not hold at the revision it reviewed"
        if why is not None:
            excluded.append(dict(_review_identity(row), reason=why))
            continue
        applicable.setdefault(target, []).append((index, row))
    superseded_by, revisions = {}, set()
    for record, answers in design_answers(plan, work).items():
        superseded_by[record] = designs[answers[0]].get("sequence_id")
        revisions.update(answers)
    required = bool(targeted)
    lineage = sorted(targeted | revisions | set(superseded_by),
                     key=lambda record: order[record])
    entries = []
    for record in lineage:
        row = designs[record]
        reviews = applicable.get(record) or []
        governing = max(reviews, key=lambda pair: pair[0])[1] \
            if reviews else None
        if governing is None:
            state = DESIGN_UNREVIEWED
        elif governing.get("review_judgment") in ACCEPTING_JUDGMENTS:
            state = DESIGN_ACCEPTED
        else:
            state = DESIGN_REJECTED
        entries.append({
            "sequence_id": row.get("sequence_id"),
            "proposal_id": row.get("proposal_id"),
            "record_hash": record,
            "current": record not in superseded_by,
            "superseded_by": superseded_by.get(record),
            "state": state,
            "review": _review_identity(governing) if governing else None,
            "reviews": [r.get("sequence_id") for _i, r in reviews]})
    current = [e for e in entries if e["current"]]
    return {"policy": ENGINEERING_REVIEW_POLICY,
            "required": required,
            "satisfied": bool(required and current and all(
                e["state"] == DESIGN_ACCEPTED for e in current)),
            "designs": entries,
            "excluded_reviews": excluded}


def engineer_run_outcome(plan, ro, run):
    """D-TF-75 for an ENGINEER_ELEVATED run, which completes with its
    objective: the Engineer completed that objective under the closure
    check (no work unfinished, every review examined). The check counts
    work given up (ABANDONED, DELEGATION_REVOKED) as discharged, yet it was
    never done: it is the run's retired work, and the run is not FULFILLED
    (work order 2026-12-02, phase 20 review). Each reviewed record's latest
    judgment is named in the basis. An objective the run's objective
    REQUIRES holds it back (phase 11).

    D-TF-94: once the objective subjected a design to an independent
    review, its fulfillment follows ``engineering_review_state``. A current
    design whose governing review judged REJECT is rejected work (the run is
    COMPLETED_WITH_REJECTED_WORK, or LIMIT_EXHAUSTED when a budget refused
    what it needed), one with no applicable review is unreviewed work; the
    Engineer's PROJECT_COMPLETE still closes the organizational work. The
    basis names the policy, the project, and each design with the review
    that governs it."""
    from .query import tasks
    work = tasks(plan, ro, run["objective_id"]) if ro is not None else []
    given_up = [{"node_key": w["sequence_id"]} for w in work
                if w.get("sequence_id") and w.get("state") in GIVEN_UP_STATES]
    judged = {}
    for w in work:
        if w.get("reviews_record") and w.get("review_judgment"):
            judged[w["reviews_record"]] = w["review_judgment"]
    review = engineering_review_state(plan, work)
    rejected, unreviewed = [], []
    if review["required"]:
        for entry in review["designs"]:
            if not entry["current"]:
                continue
            if entry["state"] == DESIGN_REJECTED:
                rejected.append({"node_key": entry["sequence_id"]})
            elif entry["state"] == DESIGN_UNREVIEWED:
                unreviewed.append(entry["sequence_id"])
    outcome = fulfillment_of(plan, run, given_up, rejected, unreviewed, [])
    outcome["basis"]["review_judgments"] = sorted(
        [record, judgment] for record, judgment in judged.items())
    if review["required"]:
        projects = [r["project_id"] for r in plan.conn.execute(
            "SELECT project_id FROM projects WHERE objective_id = ? ORDER BY"
            " ordinal", (run["objective_id"],)).fetchall()]
        outcome["basis"]["completion_policy"] = ENGINEERING_REVIEW_POLICY
        outcome["basis"]["engineering_review"] = dict(
            review, objective_id=run["objective_id"], projects=projects)
    return outcome


def required_basis(plan, objective_id):
    """The objectives ``objective_id`` REQUIRES, each with its semantic
    fulfillment now (candidates.objective_fulfillment); [] when none."""
    if not objective_id:
        return []
    from . import candidates
    out = []
    for child in candidates.required_children(plan, objective_id):
        state = candidates.objective_fulfillment(plan, child,
                                                 _seen={objective_id})
        out.append({"objective_id": child,
                    "fulfillment": state.get("fulfillment")})
    return out


def run_outcome(plan, orchestration_id):
    """The outcome a completed run recorded (D-TF-75), or None (a run that
    is open, or that completed before B26)."""
    row = plan.conn.execute("SELECT value FROM meta WHERE key = ?",
                            (OUTCOME_KEY + orchestration_id,)).fetchone()
    return json.loads(row["value"]) if row else None


_NODE_COMPLETION_RULES = {
    "TASK_CONTRACT": "authority_sequence_completed",
    "ENGINEER_REASONING": "engineering_decision_adopted",
    "CONTROL": "always_eligible",
}


def can_complete_node(plan, ro, node_id):
    """Whether a node may be marked COMPLETED.

    Completion semantics are keyed by realization_kind:
        TASK_CONTRACT       authority sequence COMPLETED
        ENGINEER_REASONING  EngineeringDecision adopted
        CONTROL             always eligible (organizational marker)

    Missing node identity is a refusal.
    Missing authority context for a realization that requires it is a refusal.

    Returns (eligible, reason)."""
    if not node_id:
        return False, "missing node_id"

    node = plan.orchestration_node(node_id) if hasattr(
        plan, "orchestration_node") else None
    if node is None:
        return False, "node %s not found" % node_id

    if node["status"] == "COMPLETED":
        return True, "already completed"

    kind = node.get("realization_kind")
    rule = _NODE_COMPLETION_RULES.get(kind)

    if rule is None:
        return False, "realization kind %s has no registered completion rule" % kind

    if rule == "authority_sequence_completed":
        binding = plan.authority_binding_for_node(node_id)
        if binding is None:
            return False, "no authority binding"
        seq_id = binding.get("sequence_id")
        if not seq_id:
            return False, "no sequence"
        if ro is None:
            return False, "no authority reader for sequence check"
        seq = ro.execute(
            "SELECT state FROM sequences WHERE sequence_id = ?",
            (seq_id,)).fetchone()
        if seq is None:
            return False, "sequence not found"
        if seq["state"] != "COMPLETED":
            return False, "sequence %s is %s" % (seq_id, seq["state"])
        return True, "sequence COMPLETED"

    if rule == "engineering_decision_adopted":
        binding = plan.engineering_binding_for_node(node_id)
        if binding is None:
            return False, "no engineering binding"
        if not binding.get("adopted_utc"):
            return False, "engineering decision not adopted"
        return True, "decision adopted"

    if rule == "always_eligible":
        return True, "CONTROL node"

    return False, "unrecognized rule %s" % rule


def can_complete_run(plan, ro, orchestration_id, end_state=False,
                     store=None):
    """Whether a run may be marked COMPLETED.

    Derives the objective_id from the durable run record (never trusts
    the decision payload). Checks that every node is COMPLETED and that
    organizational obligations are satisfied. ``end_state`` is the
    driver's completion of a run nobody can move (DEC-36): a research unit
    no accepting review covers, one its review rejected (DEC-25) and one
    whose session admitted no command (DEC-41) are then named in the
    completion instead of holding the run open (§22.10); everything else
    holds as written. ``store`` lets the check read the gate's decisions on
    each unit's commands; without it that check is skipped.

    Returns (eligible, reason, objective_id)."""
    run = plan.orchestration_run(orchestration_id) if hasattr(
        plan, "orchestration_run") else None
    if run is None:
        return False, "run not found", None

    objective_id = run.get("objective_id")

    nodes = plan.orchestration_nodes(orchestration_id)
    for node in nodes:
        if node["status"] not in DONE_NODE_STATES:
            return (False,
                    "node %s is %s" % (node["node_id"], node["status"]),
                    objective_id)

    if run.get("mode") == "ORCHESTRATOR_ELEVATED" and not end_state:
        unreviewed = unreviewed_research_units(plan, nodes)
        if unreviewed:
            return (False,
                    "%d research unit(s) without an EXAMINED review that"
                    " accepts it: %s" % (len(unreviewed), ", ".join(
                        n.get("node_key") or n["node_id"]
                        for n in unreviewed)),
                    objective_id)
        rejected = rejected_research_units(plan, nodes)
        if rejected:
            return (False,
                    "%d research unit(s) their review rejected: %s" % (
                        len(rejected), ", ".join(
                            "%s (by %s)" % (r["node"].get("node_key"),
                                            r["review_key"])
                            for r in rejected)),
                    objective_id)
        left = [c for c in reviewed_changes(plan, nodes)
                if c["state"] != CHANGE_ACCEPTED]
        if left:
            return False, left_changes_words(left), objective_id
        blocked = no_command_units(plan, ro, store, nodes)
        if blocked:
            return (False,
                    "%d unit(s) whose session admitted no command: %s" % (
                        len(blocked), ", ".join(
                            b["node"].get("node_key") for b in blocked)),
                    objective_id)

    if objective_id:
        obligations = _full_obligations(plan, ro, objective_id,
                                        end_state=end_state, store=store)
        if not obligations["eligible"]:
            reasons = _format_reasons(obligations)
            return False, reasons, objective_id

    return True, "all nodes COMPLETED, obligations met", objective_id


def _is_review_unit(node):
    return (node.get("organizational_role") or "").lower() == "reviewer"


def _research_units(nodes, plan=None):
    # A retired unit needs no review: it was given up, with its reason.
    # Work order 7: a research-fabric stream's unit is evidence for the
    # Engineer and the Delegator, read through its question's
    # CorroborationView, never an accepted result a review must cover.
    fabric = set()
    if plan is not None:
        from .research_fabric import research_node_ids
        fabric = research_node_ids(plan)
    return [n for n in nodes
            if n.get("realization_kind") == "TASK_CONTRACT"
            and n.get("work_profile") == "RESEARCH"
            and n.get("status") != "CANCELLED"
            and not _is_review_unit(n)
            and n["node_id"] not in fabric]


def _judged_reviews(plan, nodes):
    """The finished review units of a run that examined their work and
    stated a judgment (DEC-25): each with the units it reviews directly
    (its REVIEW_OF edge, else its first inbound edge), its judgment, its
    sequence and when its binding was made."""
    out = []
    for node in nodes:
        if not _is_review_unit(node) or node["status"] != "COMPLETED":
            continue
        binding = plan.authority_binding_for_node(node["node_id"]) or {}
        sequence_id = binding.get("sequence_id")
        if review_verdict_of_sequence(plan, sequence_id) != "EXAMINED":
            continue
        judgment = review_judgment_of_sequence(plan, sequence_id)
        if judgment is None:
            continue
        # Work order 6 (D-TF-114): a review bound to an obligation governs
        # only once its facts were grounded; one whose facts did not hold
        # stays on record and governs nothing.
        from .review_policy import review_governs
        if not review_governs(plan, sequence_id):
            continue
        inbound = plan.edges_for_node(node["node_id"], "inbound")
        reviewed = [e for e in inbound
                    if e.get("dependency_kind") == "REVIEW_OF"] \
            or inbound[:1]
        out.append({"node": node,
                    "reviews": [e["source_node_id"] for e in reviewed],
                    "judgment": judgment, "sequence_id": sequence_id,
                    "order": _binding_order(plan, binding)})
    return out


def _binding_order(plan, binding):
    """When a binding was made: its time, then the order it was written in
    (one clock reading can stamp two)."""
    row = plan.conn.execute(
        "SELECT rowid FROM orchestration_authority_bindings WHERE"
        " binding_id = ?", (binding.get("binding_id"),)).fetchone() \
        if binding.get("binding_id") else None
    return (binding.get("bound_utc") or "", row[0] if row else 0)


def _newest_judgments(judged):
    """For each directly reviewed unit, its newest judged review: a second
    review is the Delegator's deliberate decision (OPEN-19's recommended
    reading)."""
    newest = {}
    for review in judged:
        for source in review["reviews"]:
            if source not in newest or \
                    review["order"] > newest[source]["order"]:
                newest[source] = review
    return newest


def _reviewed_sources(plan, review):
    """The units a review unit reviews directly: its REVIEW_OF edges, else
    its first inbound edge (as ``_judged_reviews`` reads them)."""
    inbound = plan.edges_for_node(review["node_id"], "inbound")
    reviewed = [e for e in inbound
                if e.get("dependency_kind") == "REVIEW_OF"] or inbound[:1]
    return [e["source_node_id"] for e in reviewed]


def review_history(plan, nodes, node):
    """Every finished review of ``node`` that examined it and stated a
    judgment, across every binding its review units have had, oldest
    first (B23, after pilot 4: each revision was told only its newest
    review's corrections, so the next one undid earlier fixes). Each entry
    names the review unit, its binding ordinal, its sequence and its
    judgment."""
    out = []
    for review in nodes:
        if not _is_review_unit(review) or \
                node["node_id"] not in _reviewed_sources(plan, review):
            continue
        for binding in plan.authority_bindings_for_node(review["node_id"]):
            sequence_id = binding.get("sequence_id")
            if not sequence_id or review_verdict_of_sequence(
                    plan, sequence_id) != "EXAMINED":
                continue
            judgment = review_judgment_of_sequence(plan, sequence_id)
            if judgment is None:
                continue
            out.append({"node_key": review.get("node_key"),
                        "binding_ordinal": binding.get("binding_ordinal"),
                        "sequence_id": sequence_id, "judgment": judgment,
                        "order": _binding_order(plan, binding)})
    out.sort(key=lambda entry: entry["order"])
    for entry in out:
        del entry["order"]
    return out


def unreviewed_research_units(plan, nodes):
    """I-14, sharpened by I-25 (DEC-25): the research units of an
    orchestrated run whose accepted result no examined review covers. A
    unit is covered when the newest finished review of it that examined it
    and stated a judgment judged it ACCEPT or ACCEPT_WITH_NOTES, or when
    such a review (whatever its judgment) reviews a unit that consumes it:
    a synthesis review is given what the synthesis was given. Both review
    granularities of OPEN-8 cover every unit. A review that said
    NOT_EXAMINED, nothing, or no judgment covers none. A unit its review
    rejected is not listed here: ``rejected_research_units`` names it."""
    research = _research_units(nodes, plan)
    if not research:
        return []
    judged = _judged_reviews(plan, nodes)
    newest = _newest_judgments(judged)
    covered = {source for source, review in newest.items()
               if review["judgment"] in ACCEPTING_JUDGMENTS}
    rejected = {source for source, review in newest.items()
                if review["judgment"] == JUDGMENT_REJECT}
    for review in judged:
        for source in review["reviews"]:
            covered.update(e["source_node_id"]
                           for e in plan.edges_for_node(source, "inbound"))
    return [n for n in research
            if n["node_id"] not in covered and n["node_id"] not in rejected]


def rejected_research_units(plan, nodes):
    """DEC-25 (I-25, I-26): the research units whose newest examined review
    of them judged REJECT, each with that review: ``{"node", "review",
    "review_key", "review_sequence_id"}``, in node order."""
    research = _research_units(nodes, plan)
    if not research:
        return []
    newest = _newest_judgments(_judged_reviews(plan, nodes))
    out = []
    for node in research:
        review = newest.get(node["node_id"])
        if review is None or review["judgment"] != JUDGMENT_REJECT:
            continue
        out.append({"node": node, "review": review["node"],
                    "review_key": review["node"].get("node_key"),
                    "review_sequence_id": review["sequence_id"]})
    return out


def _change_units(nodes):
    """The source changes of a run: its contract units whose profile makes
    them SOURCE_MODIFYING (workstream_bridge), reviews and units given up
    excepted."""
    from autobot.work_profile import default_finalization_class
    return [n for n in nodes
            if n.get("realization_kind") == "TASK_CONTRACT"
            and n.get("status") != "CANCELLED"
            and not _is_review_unit(n)
            and n.get("work_profile")
            and default_finalization_class(n["work_profile"]) ==
            "SOURCE_MODIFYING"]


def _live_reviews(plan, nodes, node):
    """The review units of a run that review ``node`` directly and were not
    retired."""
    from .outcomes import _reviews_unit, live_edges
    by_id = {n["node_id"]: n for n in nodes}
    out = []
    for edge in live_edges(plan, node["node_id"], "outbound"):
        review = by_id.get(edge["target_node_id"])
        if review is not None and review.get("status") != "CANCELLED" and \
                _reviews_unit(plan, review, edge):
            out.append(review)
    return out


def reviewed_changes(plan, nodes):
    """D-TF-100: each source change of an orchestrated run that its reviews
    govern, in node order: one the run had reviewed, and every one of the
    standing objective's work, which must be (``required``). Its newest
    finished review that examined it and stated a judgment makes it
    ACCEPTED (ACCEPT or ACCEPT_WITH_NOTES) or REJECTED; without one it is
    UNREVIEWED. A change run again is reviewed again: its reviews' bindings
    follow it, so an earlier result's judgment never counts for it."""
    changes = _change_units(nodes)
    if not changes:
        return []
    from autobot import review_evidence as rev
    from .problems import review_before_publication
    from .review_policy import change_policy_result, policy_of
    judged = _judged_reviews(plan, nodes)
    newest = _newest_judgments(judged)
    out = []
    for node in changes:
        run = plan.orchestration_run(node.get("orchestration_id") or "") \
            if hasattr(plan, "orchestration_run") else None
        objective_id = (run or {}).get("objective_id")
        required = review_before_publication(plan, objective_id)
        if not required and not _live_reviews(plan, nodes, node):
            continue
        binding = plan.authority_binding_for_node(node["node_id"]) or {}
        review = newest.get(node["node_id"])
        policy_id = policy_of(plan, objective_id)
        result = None
        if policy_id != rev.ONE_REVIEW:
            # Work order 6 (D-TF-116): a policy of more than one review is
            # satisfied by each of its slots' governing reviews, by
            # reviewers independent of the change and of each other.
            mine = [r for r in judged if node["node_id"] in r["reviews"]]
            authors = [row[0] for row in plan.conn.execute(
                "SELECT specialist_id FROM project_assignments WHERE"
                " sequence_id = ? AND status != 'ABANDONED'",
                (binding.get("sequence_id"),)).fetchall()]
            result = change_policy_result(plan, mine, policy_id, authors)
            state = {rev.SATISFIED: CHANGE_ACCEPTED,
                     rev.REJECTED: CHANGE_REJECTED}.get(
                         result["result"], CHANGE_UNREVIEWED)
        elif review is None:
            state = CHANGE_UNREVIEWED
        elif review["judgment"] in ACCEPTING_JUDGMENTS:
            state = CHANGE_ACCEPTED
        else:
            state = CHANGE_REJECTED
        entry = {
            "node": node, "state": state, "required": required,
            "sequence_id": binding.get("sequence_id"),
            "record_hash": binding.get("record_hash"),
            "review": review["node"] if review else None,
            "review_key": review["node"].get("node_key") if review else None,
            "review_sequence_id": review["sequence_id"] if review else None,
            "judgment": review["judgment"] if review else None,
            "policy": policy_id}
        if result is not None:
            entry["policy_result"] = result
        out.append(entry)
    return out


def left_changes_words(changes):
    """Why source changes hold a run open, in words."""
    unreviewed = [c["node"].get("node_key") or c["node"]["node_id"]
                  for c in changes if c["state"] == CHANGE_UNREVIEWED]
    rejected = ["%s (by %s)" % (c["node"].get("node_key"), c["review_key"])
                for c in changes if c["state"] == CHANGE_REJECTED]
    words = []
    if unreviewed:
        words.append("%d source change(s) without an EXAMINED review that"
                     " accepts it: %s" % (len(unreviewed),
                                          ", ".join(unreviewed)))
    if rejected:
        words.append("%d source change(s) their review rejected: %s" % (
            len(rejected), ", ".join(rejected)))
    return "; ".join(words)


def change_review_basis(changes):
    """What a completed run records of its reviewed changes (D-TF-100): the
    policy, and each change with the review that governs it."""
    out = {"policy": CHANGE_REVIEW_POLICY, "changes": []}
    for c in changes:
        entry = {"node_key": c["node"].get("node_key"),
                 "sequence_id": c["sequence_id"],
                 "record_hash": c["record_hash"],
                 "required": c["required"], "state": c["state"],
                 "review_key": c["review_key"],
                 "review_sequence_id": c["review_sequence_id"],
                 "judgment": c["judgment"]}
        # Work order 6 (D-TF-116): the review policy, and under one of more
        # than one review its result, with the exact obligations, reviews
        # and judgments that decided it.
        if c.get("policy"):
            entry["review_policy"] = c["policy"]
        if c.get("policy_result"):
            entry["policy_result"] = c["policy_result"]
        out["changes"].append(entry)
    return out


def no_command_units(plan, ro, store, nodes):
    """DEC-41: the completed contract units whose accepted attempt's
    session had every command it tried refused at the gate, each with the
    gate's decisions: ``{"node", "sequence_id", "attempt_id",
    "commands"}``. Empty without the stores to read them from."""
    from .facts import accepted_attempt, commands_of, no_command_admitted
    if ro is None or store is None:
        return []
    out = []
    for node in nodes:
        if node.get("realization_kind") != "TASK_CONTRACT" or \
                node.get("status") != "COMPLETED":
            continue
        binding = plan.authority_binding_for_node(node["node_id"]) or {}
        sequence_id = binding.get("sequence_id")
        attempt_id = accepted_attempt(ro, sequence_id)
        commands = commands_of(ro, store, attempt_id)
        if no_command_admitted(commands):
            out.append({"node": node, "sequence_id": sequence_id,
                        "attempt_id": attempt_id, "commands": commands})
    return out


def _reviewed_record(plan, binding):
    """The record a review binding's contract reviews (its proposal's
    ``review_of``), or None."""
    proposal = plan.proposal(binding.get("proposal_id")) \
        if binding.get("proposal_id") and hasattr(plan, "proposal") else None
    try:
        body = json.loads((proposal or {}).get("body") or "{}")
    except (TypeError, ValueError):
        return None
    review_of = body.get("review_of")
    if isinstance(review_of, dict):
        return review_of.get("record_hash")
    return review_of if isinstance(review_of, str) else None


def record_judgment(plan, node_id, record_hash):
    """The newest judgment an examined review stated on exactly one record
    of a unit (any binding of any review unit of it, current or replaced),
    with the review's key: ``{"judgment", "review_key"}``; None when no
    examined review of that record stated one. A demonstration is held on
    this (``facts.demonstration_hold``), not on the unit's current reviews,
    which follow its re-runs."""
    from .outcomes import _reviews_unit, live_edges
    if not (node_id and record_hash):
        return None
    best = None
    for edge in live_edges(plan, node_id, "outbound"):
        review = plan.orchestration_node(edge["target_node_id"])
        if review is None or not _reviews_unit(plan, review, edge):
            continue
        for binding in plan.conn.execute(
                "SELECT * FROM orchestration_authority_bindings WHERE"
                " node_id = ? ORDER BY binding_ordinal",
                (review["node_id"],)).fetchall():
            binding = dict(binding)
            if _reviewed_record(plan, binding) != record_hash:
                continue
            sequence_id = binding.get("sequence_id")
            if review_verdict_of_sequence(plan, sequence_id) != "EXAMINED":
                continue
            judgment = review_judgment_of_sequence(plan, sequence_id)
            if judgment is None:
                continue
            order = _binding_order(plan, binding)
            if best is None or order > best[0]:
                best = (order, {"judgment": judgment,
                                "review_key": review.get("node_key")})
    return best[1] if best else None


def design_judgment(plan, ro, sequence_id):
    """D-TF-106: the newest judgment a finished, examined review stated on
    exactly the record of work no orchestration unit realizes (the
    Engineer's own), with that review's sequence: ``{"judgment",
    "review_sequence_id"}``; None when none did. Whether a later design
    replaced it plays no part: a demonstration is of that result."""
    if ro is None or not sequence_id:
        return None
    mine = ro.execute("SELECT record_hash FROM sequences WHERE sequence_id"
                      " = ?", (sequence_id,)).fetchone()
    if mine is None or not mine["record_hash"]:
        return None
    best = None
    for p in plan.conn.execute(
            "SELECT sequence_id, body FROM proposals WHERE class = ? AND"
            " sequence_id IS NOT NULL ORDER BY created_utc, rowid",
            (REVIEW_CLASS,)).fetchall():
        try:
            review_of = (json.loads(p["body"] or "{}") or {}).get("review_of")
        except (TypeError, ValueError):
            continue
        if isinstance(review_of, dict):
            review_of = review_of.get("record_hash")
        if review_of != mine["record_hash"]:
            continue
        state = ro.execute("SELECT state FROM sequences WHERE sequence_id"
                           " = ?", (p["sequence_id"],)).fetchone()
        if state is None or state["state"] != "COMPLETED" or \
                review_verdict_of_sequence(
                    plan, p["sequence_id"]) != "EXAMINED":
            continue
        judgment = review_judgment_of_sequence(plan, p["sequence_id"])
        if judgment is not None:
            best = {"judgment": judgment,
                    "review_sequence_id": p["sequence_id"]}
    return best


def can_complete_objective(plan, ro, objective_id):
    """Whether an objective may be marked COMPLETE.

    Checks all organizational obligations: unfinished work, unexamined
    reviews, pending nodes. Returns (eligible, reason)."""
    obligations = _full_obligations(plan, ro, objective_id)
    if not obligations["eligible"]:
        return False, _format_reasons(obligations)
    return True, "eligible"


def _binding_of_sequence(plan, sequence_id):
    if not sequence_id or not hasattr(plan, "authority_binding_for_sequence"):
        return None
    return plan.authority_binding_for_sequence(sequence_id)


def attempts_in_flight(item):
    """The attempts of one admitted contract (a ``query.task`` row) whose
    outcome is still coming: a session launched or running, or a finished
    attempt on its way through evidence and verification.

    Authority moves nothing of a halted sequence again by itself, so a
    finished attempt of one is not in flight. A halt in verification (t-s12:
    an environment mismatch, an inconclusive assertion) leaves its attempt
    EVIDENCE_COMPLETE for good; counted as in flight, the sequence the plan
    replaced would never be discharged and its run could never complete
    (the B26 production run, 2026-12-01: "3 unfinished").

    O18 (2026-12-03): an attempt FINISHED beside a sequence still EXECUTING
    froze no candidate, and nothing moves it again; counted as in flight,
    the unit the plan retired or revised would hold its run open (the
    realization proof's implement-fix, "1 unfinished")."""
    from .outcomes import (
        IN_FLIGHT_ATTEMPTS, SESSION_ATTEMPTS, SESSION_ONLY_SEQUENCES)
    coming = SESSION_ATTEMPTS \
        if item.get("state") in SESSION_ONLY_SEQUENCES \
        else IN_FLIGHT_ATTEMPTS
    return [a for a in item.get("attempts") or []
            if a.get("state") in coming]


def discharged(plan, item):
    """DEC-20: whether one admitted contract (a ``query.task`` row) needs
    nothing more — COMPLETED or authority-terminal, or replaced or retired
    by the plan with no attempt of it in flight."""
    from .outcomes import DISCHARGING_STATES, REPLACED_BINDINGS
    if item.get("state") in DISCHARGING_STATES:
        return True
    binding = _binding_of_sequence(plan, item.get("sequence_id"))
    if binding is None or binding.get("status") not in REPLACED_BINDINGS:
        return False
    return not attempts_in_flight(item)


def _full_obligations(plan, ro, objective_id, end_state=False, store=None):
    """The complete organizational obligations for an objective,
    including both authority-admitted work and orchestration nodes.
    ``end_state``: unreviewed or rejected orchestrated research, and units
    whose session admitted no command, are named, not blocking (DEC-36,
    §22.10)."""
    work = tasks(plan, ro, objective_id)
    live = [w for w in work if not discharged(plan, w)]
    result = completion_obligations_from_work(live)
    result["has_work"] = bool(work)
    # Orchestrated research is covered by its run's rule (I-14), checked
    # below over the run's units; the per-record rule stays the
    # engineering path's (design addendum §14). It reads finished
    # reviews, so it runs over all the work, not only what is unfinished.
    result["unexamined_reviews"] = unexamined_reviews(
        [w for w in work
         if _binding_of_sequence(plan, w.get("sequence_id")) is None])
    result["eligible"] = (result["has_work"]
                          and not result["unfinished_work"]
                          and not result["unexamined_reviews"])

    pending_nodes = []
    completed_nodes = []
    unreviewed = []
    rejected = []
    blocked = []
    changes = []
    if hasattr(plan, "active_orchestration_runs"):
        for run in plan.active_orchestration_runs(objective_id):
            nodes = plan.orchestration_nodes(run["orchestration_id"])
            for node in nodes:
                if node["status"] not in DONE_NODE_STATES:
                    pending_nodes.append({
                        "node_id": node["node_id"],
                        "node_key": node.get("node_key"),
                        "status": node["status"]})
                elif node["status"] == "COMPLETED":
                    completed_nodes.append(node["node_id"])
            if run.get("mode") == "ORCHESTRATOR_ELEVATED":
                unreviewed.extend(
                    n.get("node_key") or n["node_id"]
                    for n in unreviewed_research_units(plan, nodes))
                rejected.extend(
                    r["node"].get("node_key") or r["node"]["node_id"]
                    for r in rejected_research_units(plan, nodes))
                blocked.extend(
                    b["node"].get("node_key") or b["node"]["node_id"]
                    for b in no_command_units(plan, ro, store, nodes))
                for c in reviewed_changes(plan, nodes):
                    if c["state"] != CHANGE_ACCEPTED:
                        changes.append(c)
    if pending_nodes:
        result["pending_nodes"] = pending_nodes
        result["eligible"] = False
    named = False
    for key, units in (("unreviewed_research", unreviewed),
                       ("rejected_research", rejected),
                       ("unaccepted_changes", [left_changes_words(changes)]
                        if changes else []),
                       ("no_command_units", blocked)):
        if units:
            result[key] = units
            named = True
            if not end_state:
                result["eligible"] = False
    if completed_nodes and not result["has_work"]:
        result["has_work"] = True
        if not result["unfinished_work"] and not result.get(
                "unexamined_reviews") and not pending_nodes \
                and (end_state or not named):
            result["eligible"] = True
    return result


def _format_reasons(obligations):
    reasons = []
    if obligations.get("unfinished_work"):
        reasons.append("%d unfinished" % len(obligations["unfinished_work"]))
    if obligations.get("unexamined_reviews"):
        reasons.append("%d unexamined review(s)" % len(
            obligations["unexamined_reviews"]))
    if obligations.get("pending_nodes"):
        reasons.append("%d pending node(s)" % len(
            obligations["pending_nodes"]))
    if obligations.get("unreviewed_research"):
        reasons.append("research without an EXAMINED review that accepts"
                       " it: %s" % ", ".join(
                           obligations["unreviewed_research"]))
    if obligations.get("rejected_research"):
        reasons.append("research its review rejected: %s" % ", ".join(
            obligations["rejected_research"]))
    if obligations.get("unaccepted_changes"):
        reasons += obligations["unaccepted_changes"]
    if obligations.get("no_command_units"):
        reasons.append("units whose session admitted no command: %s"
                       % ", ".join(obligations["no_command_units"]))
    if not obligations.get("has_work") and not obligations.get("pending_nodes"):
        reasons.append("no admitted work")
    return "; ".join(reasons) or "not eligible"
