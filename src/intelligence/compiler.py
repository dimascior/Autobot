"""The deterministic proposal -> TaskContractRecord compiler (cap-07).

Sits between Engineer proposals and Registry admission: it
translates one contract-class proposal into the canonical Chapter 1
TaskContractRecord shape, producing candidate values for the
requirement text, dependency edges, roles and transforms, completion
policies, retry/repair/reuse/effect policies, verification assertions,
evidence requirements, repository and delegation bindings, and the
SEM-05-derived finalization requirements.

It is a PURE function of (proposal, environment, clock): no database
handle, no store handle, no network. The Registry remains responsible
for canonical validation, identity and freeze (cap-08) — the compiler
proposes bytes; admission decides. Proposal provenance (why the Engineer
created this contract) is recorded in the plan store, never inside the
frozen payload, which keeps answering only "what exactly was
authorized?".

The environment is the planner's standing authority context: the bound
repository declaration, the active delegation you granted (cap-03), and
the registered verifier/transform registrations — exactly the objects
the Registry must already hold for the candidate to freeze (an unbound
candidate is REJECTED with ERR_UNRESOLVED_BINDING, never guessed at).
"""

from autobot.models import instant, mint_id
from contract_library import object_hash
from contract_library.grammars import utf16_key
from contract_library.validate import derived_finalization_requirements

from .proposals import CONTRACT_CLASSES, ProposalError


def _sorted_set(values):
    return sorted(values, key=utf16_key)


def _sorted_edges(edges):
    return sorted(edges, key=lambda e: utf16_key(e["edge_id"]))


def _sorted_assertions(assertions):
    return sorted(assertions, key=lambda a: utf16_key(a["assertion_id"]))


class RepositoryEnvironment:
    """The compiler's bound authority context for one repository.

    ``declaration`` and ``delegation`` are the exact payloads you
    admitted (their object hashes are RECOMPUTED here, never caller-
    claimed); ``verifier_registrations`` / ``transform_registrations``
    are the registered payloads the candidate binds; ``defaults`` carry
    the engineering profile the Engineer does not restate per
    proposal (assertions, scope, policies, protocol capability ids,
    evidence requirements, the role transform)."""

    def __init__(self, declaration, delegation, verifier_registrations,
                 transform_registrations, defaults):
        self.declaration = declaration
        self.declaration_hash = object_hash(
            "RepositoryAuthorityDeclaration", declaration)
        self.delegation = delegation
        self.delegation_hash = object_hash("DelegationContract", delegation)
        self.verifier_hashes = _sorted_set([
            object_hash("VerifierRegistration", payload)
            for payload in verifier_registrations])
        self.verifier_ids = frozenset(
            payload.get("verifier_id") for payload in verifier_registrations)
        self.transform_hashes = _sorted_set([
            object_hash("TransformRegistration", payload)
            for payload in transform_registrations])
        self.defaults = dict(defaults)

    @property
    def repository_id(self):
        return self.declaration["repository_id"]

    def floor_ids(self, finalization_class):
        floors = self.delegation.get("mandatory_floors", {})
        entry = floors.get(self.repository_id, {}).get(finalization_class, [])
        return _sorted_set(entry)


def evidence_requirements_for(environment, finalization_class,
                              work_profile=None):
    """The evidence requirements a contract of this class is compiled
    with. The engineering profile may state them per finalization class
    (``evidence_requirements_by_class``); READ_ONLY work reads through
    governed commands, so the production profile governs it, while
    SOURCE_MODIFYING work is always governed. A READ_ONLY contract whose
    WorkProfile names its own evidence
    (``evidence_requirements_by_work_profile``, RESEARCH: its transcript
    too) takes that instead. Absent both, the profile's single
    ``evidence_requirements`` applies to every class."""
    defaults = environment.defaults
    if finalization_class == "READ_ONLY" and work_profile:
        by_profile = defaults.get("evidence_requirements_by_work_profile") \
            or {}
        if by_profile.get(work_profile):
            return list(by_profile[work_profile])
    by_class = defaults.get("evidence_requirements_by_class") or {}
    return list(by_class.get(finalization_class)
                or defaults["evidence_requirements"])


def _with_research_assertion(environment, assertions):
    """A research contract binds the research verifier (PROP-10, I-13):
    assertion ``r1`` on ``research-checker``, wherever that verifier is
    registered. Where it is not, the record could not freeze (SEM-07: an
    assertion's verifier must be bound), so none is added; production's
    seed v2 registers it."""
    from .production_seed import RESEARCH_ASSERTION_ID, RESEARCH_VERIFIER_ID
    if RESEARCH_VERIFIER_ID not in getattr(environment, "verifier_ids", ()):
        return assertions
    if any(a.get("assertion_id") == RESEARCH_ASSERTION_ID
           for a in assertions):
        return assertions
    return assertions + [{"assertion_id": RESEARCH_ASSERTION_ID,
                          "verifier_id": RESEARCH_VERIFIER_ID,
                          "mode": "DETERMINISTIC"}]


def compile_proposal(proposal, environment, clock):
    """One contract-class proposal -> one canonical candidate payload."""
    cls = proposal.get("class")
    if cls not in CONTRACT_CLASSES:
        raise ProposalError(
            "class %r does not compile to a TaskContractRecord" % (cls,))
    requirement = proposal["requirement"]
    read_only = cls in ("INVESTIGATE", "REQUEST_REVIEW") or \
        requirement.get("finalization_class") == "READ_ONLY"
    fin_class = "READ_ONLY" if read_only else "SOURCE_MODIFYING"
    work_profile = requirement.get("work_profile")
    declaration = environment.declaration
    location = declaration["authority_location"]
    defaults = environment.defaults

    edges = [dict(edge) for edge in requirement.get("predecessors", [])]
    # D-TF-101: a review that comes before publication cannot wait for its
    # work's acceptance, which follows it. Its frozen prompt names the
    # reviewed record (prompts.compose_specialist_prompt), and the Taskforce
    # staffs it once that record's candidate is verified.
    if cls == "REQUEST_REVIEW" and \
            not proposal["review_of"].get("before_publication"):
        edges.append({
            "edge_id": "review-of",
            "edge_kind": "RECORD",
            "target": proposal["review_of"]["record_hash"],
            "observation_requirement": "ACCEPTANCE",
        })

    roles = requirement["roles"]
    completion_policies = {}
    for role in sorted(roles, key=utf16_key):
        policy = roles[role]
        completion_policies[role] = {
            "required": policy["required"],
            "success_outcomes": _sorted_set(policy["success_outcomes"]),
        }
    transform_id = defaults["role_transform_id"]
    role_transforms = {role: transform_id
                       for role in sorted(roles, key=utf16_key)}

    assertions = requirement.get(
        "acceptance_assertions", defaults["acceptance_assertions"])
    assertion_list = list(assertions["ids_and_environment_constraints"])
    if fin_class == "READ_ONLY" and work_profile == "RESEARCH":
        assertion_list = _with_research_assertion(environment, assertion_list)
    scope = requirement.get("allowed_scope", defaults["allowed_scope"])

    payload = {
        "schema_version": "v1",
        "kind": "TaskContractRecord",
        "task_contract_id": mint_id("tc"),
        "authored_by": "planner",
        "revision": 1,
        # DEC-17: a re-run of a unit whose sequence the plan replaced
        # forces a new sequence of the same contract (INV-54); every other
        # compile converges on a live sequence as a DUPLICATE.
        "force_new_sequence": bool(proposal.get("force_new_sequence")),
        "frozen_utc": instant(clock.now()),
        "objective": requirement["objective"],
        "finalization_class": fin_class,
        "source_domain": {
            "repository_id": environment.repository_id,
            "authority_location": location,
        },
        "predecessors": _sorted_edges(edges),
        "completion_policies": completion_policies,
        "role_transforms": role_transforms,
        "capability_requirements": _sorted_set(
            defaults["capability_requirements"]),
        "evidence_requirements": _sorted_set(
            evidence_requirements_for(environment, fin_class,
                                      work_profile)),
        "acceptance_assertions": {
            "ids_and_environment_constraints": _sorted_assertions(
                assertion_list),
        },
        "allowed_scope": {
            "paths": _sorted_set(scope.get("paths", [])),
            "artifact_paths": _sorted_set(scope.get("artifact_paths", [])),
        },
        # The schema requires these on every record; the environment's
        # default specification inputs apply when the proposal names none
        # (C4-M2: a record whose role transform must be CHECKED needs its
        # declared input — INV-44's chain starts at exact input bytes),
        # and the effect windows ride along even for READ_ONLY (which
        # never mints an intent).
        "specification_inputs": requirement.get(
            "specification_inputs",
            defaults.get("specification_inputs",
                         {"name_to_exact_byte_sha256": {}})),
        "effect_policy": dict(requirement.get(
            "effect_policy", defaults["effect_policy"])),
        "retry_policy": dict(requirement.get(
            "retry_policy", defaults["retry_policy"])),
        "repair_policy": dict(requirement.get(
            "repair_policy", defaults["repair_policy"])),
        "reuse_policy": dict(requirement.get(
            "reuse_policy", defaults["reuse_policy"])),
        "resolved_bindings": {
            "repository_authority_declaration":
                environment.declaration_hash,
            "delegation_contract": environment.delegation_hash,
            "mandatory_floor": {
                "delegation": environment.delegation_hash,
                "mandatory_assertion_ids": environment.floor_ids(fin_class),
            },
            "verifier_registrations": list(environment.verifier_hashes),
            "transform_registrations": list(environment.transform_hashes),
        },
        "delegation_id": environment.delegation["delegation_id"],
    }
    if fin_class == "SOURCE_MODIFYING":
        # SEM-03: the canonical ref is the declaration's, never invented.
        payload["source_domain"]["target_ref"] = declaration["canonical_ref"]
    # SEM-05: the exact derived requirement set for this class/location
    # (the REMOTE arms stay with their chapters; a REMOTE declaration
    # compiles only if the mode-less derivation applies).
    derived = derived_finalization_requirements(
        fin_class, location, payload.get("remote_verification_mode"))
    if derived is None:
        raise ProposalError(
            "no SEM-05 derivation for class %r at location %r"
            % (fin_class, location))
    payload["finalization_requirements"] = derived
    # The work profile, execution profile and resource scope belong to the
    # work, not to the record. They choose what the record does carry: the
    # evidence requirements (above) and the contracts of the frozen prompt
    # (engineer._freeze_prompt). A v1 TaskContractRecord has no field for
    # them, and the Registry rejects unknown fields (D-36), so none is
    # written here. (2026-11-27: they were written here, and every contract
    # that carried one was REJECTED at admission.) A scope is still checked.
    rs = requirement.get("resource_scope")
    if rs is not None:
        from autobot.resource_scope import validate_scope
        validate_scope(rs)
    return payload
