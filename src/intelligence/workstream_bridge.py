"""Bridge from organizational nodes/workstreams to executable authority proposals.

An OrchestrationNode (or legacy workstream) carries enough information
to produce a typed proposal that the existing compiler and Registry
admission path can process.

The chain:
    OrchestrationNode (realization_kind=TASK_CONTRACT)
        → node_to_proposal()
        → typed proposal
        → compile_proposal()
        → Registry.admit_payload()
        → sequence
        → orchestration_authority_binding

Legacy compatibility:
    Orchestrator CREATE_WORKSTREAM
        → durable project_workstreams row
        → workstream_to_proposal()
        → typed proposal
        → compile_proposal()
        → Registry.admit_payload()
        → sequence

For ENGINEERING nodes the Orchestrator can route through
REQUEST_ENGINEERING_DECISION to let the Engineer refine the technical
approach. For RESEARCH and GENERAL_OPERATION nodes the bridge produces
the proposal without requiring Engineer participation.
"""

from autobot.work_profile import default_execution_profile, default_finalization_class


def node_to_proposal(node, objective_text, predecessors=None,
                     guidance=None, review_of=None):
    """Convert an OrchestrationNode into a typed proposal requirement.

    The node carries generalized dimensions from Orchestrator decisions.
    Returns a dict with 'class' and 'requirement' ready for
    compile_proposal.

    ``guidance`` is the Engineer's adopted guidance for the unit: the
    session's task, seeded byte for byte (I-2). Without it the unit's
    own instruction is the guidance. The contract states the unit's
    instruction as its objective, so units with different instructions
    never share a contract (I-3). A research unit's proposal carries its
    work profile, execution profile and resource scope (I-4): the profile
    chooses the record's evidence and the frozen prompt's contracts; the
    compiler keeps all three out of the record itself (D-36).
    ``review_of`` is the frozen record a review unit reviews (PROP-11):
    the proposal is then a REQUEST_REVIEW bound to it.

    Only nodes with realization_kind=TASK_CONTRACT produce executable
    proposals. ENGINEER_REASONING and CONTROL nodes are realized
    through other paths."""
    return _to_proposal(node, objective_text, predecessors, guidance,
                        unit=True, review_of=review_of)


def _to_proposal(node, objective_text, predecessors, guidance, unit,
                 review_of=None):
    wp = node.get("work_profile")
    ep = node.get("execution_profile")
    rs = node.get("resource_scope")
    role = node.get("organizational_role", "SPECIALIST")
    key = node.get("node_key", "work")
    cp = node.get("completion_policy")
    cap = node.get("capability")

    fin_class = default_finalization_class(wp) if wp else "READ_ONLY"
    if ep is None and wp:
        ep = default_execution_profile(wp)

    if cap is None:
        cap = _infer_capability(wp, role)
    roles = _build_roles(role, cap, cp)

    obj_clean = objective_text.strip() if isinstance(objective_text, str) else objective_text
    desc = node.get("description")
    instruction = desc.strip() if isinstance(desc, str) and desc.strip() \
        else obj_clean
    if not (isinstance(guidance, str) and guidance.strip()):
        guidance = instruction
    requirement = {
        "objective": instruction if unit else obj_clean,
        "capability": cap,
        "roles": roles,
        "subsystem": key,
        "guidance": guidance,
    }

    if fin_class and fin_class != "READ_ONLY":
        requirement["finalization_class"] = fin_class
    if predecessors:
        requirement["predecessors"] = list(predecessors)
    if unit and wp == "RESEARCH":
        # The research profile reaches the proposal: the record's evidence
        # (RESEARCH_GOVERNED) and the prompt's governed read-only and
        # claims contracts follow from it (2026-11-27: dropped here, so no
        # research contract was governed as research). Other profiles stay
        # on the node until their own path is designed.
        requirement["work_profile"] = wp
        if ep:
            requirement["execution_profile"] = ep
        if rs is not None:
            requirement["resource_scope"] = _canonical_scope(rs)

    is_review = (role or "").lower() == "reviewer" and (
        predecessors or review_of)
    proposal_class = "REQUEST_REVIEW" if is_review else \
        ("INVESTIGATE" if fin_class == "READ_ONLY" else "CREATE_TASK")
    if is_review:
        # A review is READ_ONLY whatever it reviews.
        requirement.pop("finalization_class", None)

    proposal = {
        "class": proposal_class,
        "objective_id": node.get("objective_id"),
        "rationale": "OrchestrationNode %s" % key,
        "requirement": requirement,
        "node_key": key,
        "snapshot": {"entries": 0, "head_hash": "sha256:" + "0" * 64},
        "origin_kind": "ORCHESTRATION_NODE",
        "origin_id": node.get("node_id"),
    }
    if is_review and review_of:
        proposal["review_of"] = {"record_hash": review_of}
    # PROP-36 (DEC-46): a unit's declared parts reach its frozen contract,
    # so the session is given exactly the parts it was assigned.
    declared = node.get("declared_parts")
    if unit and declared:
        proposal["declared_parts"] = [dict(p) for p in declared]
    return proposal


def workstream_to_proposal(workstream, objective_text, project_id,
                           predecessors=None):
    """Convert a durable workstream into a typed proposal requirement.

    Legacy compatibility path. Delegates to node_to_proposal with
    field mapping.

    Returns a dict with 'class' and 'requirement' ready for
    compile_proposal."""
    mapped = dict(workstream)
    mapped.setdefault("node_key", workstream.get("workstream_key", "work"))
    # Legacy: the Engineer's project workstreams keep their dimensions
    # on the workstream and state the objective as the contract's.
    result = _to_proposal(mapped, objective_text, predecessors, None,
                          unit=False)
    result["workstream"] = workstream.get("workstream_key", "work")
    if "node_key" in result:
        del result["node_key"]
    result["origin_kind"] = "ENGINEER_CYCLE"
    result.pop("origin_id", None)
    return result


def _canonical_scope(scope):
    """A unit's resource scope in canonical form. A scope that is not one
    is refused here, visibly, rather than dropped."""
    from autobot.resource_scope import build_scope
    if isinstance(scope, str):
        import json
        scope = json.loads(scope)
    try:
        return build_scope(scope)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError("the unit's resource scope is not a ResourceScope:"
                         " %s" % exc)


def _infer_capability(work_profile, role):
    """Infer the capability from work profile and role."""
    role_lower = (role or "specialist").lower()
    if role_lower == "reviewer":
        return "verification"
    if work_profile == "RESEARCH":
        return "research"
    if work_profile == "GENERAL_OPERATION":
        return "operations"
    return "documentation" if role_lower == "builder" else "research"


def _build_roles(role, capability, completion_policy):
    """Build the roles dict for the proposal requirement."""
    role_key = (role or "specialist").lower()
    if role_key == "specialist":
        if capability == "research":
            role_key = "investigator"
        elif capability == "operations":
            role_key = "builder"
        else:
            role_key = "builder"

    success_outcomes = ["success"]
    if completion_policy and isinstance(completion_policy, dict):
        so = completion_policy.get("success_outcomes")
        if so:
            success_outcomes = list(so)

    return {role_key: {"required": True, "success_outcomes": success_outcomes}}


def ready_workstreams_needing_proposals(plan, project_id):
    """Find workstreams that have no executable proposal yet.

    Returns workstreams that:
    1. Belong to the project
    2. Have status ACTIVE or None
    3. Have no proposal_id that maps to an admitted contract
    """
    workstreams = plan.workstreams(project_id)
    needing = []
    for ws in workstreams:
        proposal_id = ws.get("proposal_id")
        if proposal_id:
            existing = plan.proposal(proposal_id)
            if existing and existing.get("status") in (
                    "ADMITTED", "DUPLICATE", "WAITING", "QUEUED_FOR_YOU"):
                continue
        needing.append(ws)
    return needing
