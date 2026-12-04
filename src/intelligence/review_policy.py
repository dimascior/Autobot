"""Review obligations, policies and results for the organization (work
order 6; D-TF-114 to D-TF-116).

The deterministic pieces (an obligation's identity, a policy's result, the
grounding of a review's facts) live in ``autobot.review_evidence``; this
module reads the organization's records for them:

- **the policy** an objective's reviews follow (``policy_of``): one
  independent review unless the objective declared two;
- **the obligation** a review unit fills (``obligation_for_node``): the
  record it reviews, its independence slot (its place among the review units
  of the unit it reviews, in the order they were made, so a restart derives
  the same slot), the capability and role it needs, and whether its facts
  are lines at a commit (a source change) or an artifact;
- **whether a collected review governs** (``review_governs``): a review
  bound to an obligation governs only once its facts were grounded;
- **a change's policy result** (``change_policy_result``): its obligations'
  governing reviews, judged against the policy.

Semantic completion (closure) and the authority plane read these; this file
is a delegation-excluded authority surface
(publication_authority.DELEGATION_EXCLUDED_AUTHORITY_SURFACES).
"""

import json

from autobot import review_evidence as rev
from autobot.work_profile import default_finalization_class

POLICY_META = "review_policy:"


def _loads(text, default):
    if not text:
        return default
    try:
        return json.loads(text)
    except ValueError:
        return default


def policy_of(plan, objective_id):
    """The review policy an objective's reviews follow: the one it declared
    (``set_policy``), else one independent review."""
    if not objective_id:
        return rev.DEFAULT_POLICY
    row = plan.conn.execute("SELECT value FROM meta WHERE key = ?",
                            (POLICY_META + objective_id,)).fetchone()
    policy_id = row[0] if row else None
    return policy_id if policy_id in rev.POLICIES else rev.DEFAULT_POLICY


def set_policy(plan, objective_id, policy_id, now):
    """Declare an objective's review policy (with the objective: cap-01 is
    yours). Recorded once; a second declaration of another policy is
    refused, so a run's obligations never change policy midway."""
    if policy_id not in rev.POLICIES:
        raise ValueError("unknown review policy %r (one of %s)" % (
            policy_id, ", ".join(sorted(rev.POLICIES))))
    existing = plan.conn.execute("SELECT value FROM meta WHERE key = ?",
                                 (POLICY_META + objective_id,)).fetchone()
    if existing is not None:
        if existing[0] != policy_id:
            raise ValueError("objective %s already follows %s" % (
                objective_id, existing[0]))
        return policy_id
    with plan.transaction() as cur:
        cur.execute("INSERT INTO meta (key, value) VALUES (?, ?)",
                    (POLICY_META + objective_id, policy_id))
        plan.emit_workforce_event(
            cur, "review_policy:%s" % objective_id, "review_policy",
            objective_id, {"objective_id": objective_id,
                           "policy": rev.POLICIES[policy_id]}, now)
    return policy_id


def review_slot(plan, review_node_id, reviewed_node_id):
    """A review unit's independence slot: its place, from 1, among the
    review units of the unit it reviews, in the order the units were made
    (their creation instant, then the order they were written in)."""
    seen = []
    for row in plan.conn.execute(
            "SELECT n.node_id FROM orchestration_edges e JOIN"
            " orchestration_nodes n ON n.node_id = e.target_node_id WHERE"
            " e.source_node_id = ? AND lower(n.organizational_role) ="
            " 'reviewer' ORDER BY n.created_utc, n.rowid",
            (reviewed_node_id,)).fetchall():
        if row[0] not in seen:
            seen.append(row[0])
    return seen.index(review_node_id) + 1 if review_node_id in seen \
        else len(seen) + 1


def obligation_for_node(plan, review_node, reviewed_node, record_hash,
                        objective_id):
    """The ReviewObligation one review unit fills over the frozen record of
    the unit it reviews."""
    work_profile = (reviewed_node or {}).get("work_profile")
    subject = rev.GIT_SUBJECT if work_profile and \
        default_finalization_class(work_profile) == "SOURCE_MODIFYING" \
        else rev.ARTIFACT_SUBJECT
    return rev.obligation(
        record_hash,
        review_slot(plan, review_node["node_id"], reviewed_node["node_id"]),
        policy_id=policy_of(plan, objective_id),
        capability=review_node.get("capability") or "verification",
        role=(review_node.get("organizational_role") or "reviewer").lower(),
        subject=subject)


def execution_of(plan, sequence_id):
    """The execution record of a sequence's newest assignment, or {}."""
    if not sequence_id:
        return {}
    row = plan.conn.execute(
        "SELECT execution FROM project_assignments WHERE sequence_id = ?"
        " ORDER BY attempt_ordinal DESC, rowid DESC LIMIT 1",
        (sequence_id,)).fetchone()
    return (_loads(row[0], {}) or {}) if row else {}


def review_governs(plan, sequence_id):
    """Whether the collected review on a sequence may govern anything: a
    review bound to an obligation, only once its facts were grounded
    (``review_evidence.grounding_governs``)."""
    return rev.grounding_governs(execution_of(plan, sequence_id))


def grounding_words(plan, sequence_id):
    """Why a review's facts did not hold, in words, or None."""
    grounding = execution_of(plan, sequence_id).get("review_grounding") or {}
    if not grounding or grounding.get("result") == rev.VALID:
        return None
    reasons = grounding.get("reasons") or [grounding.get("reason") or ""]
    return "its evidence did not hold (%s: %s)" % (
        grounding.get("result"), "; ".join(r for r in reasons if r)[:400])


def change_policy_result(plan, reviews, policy_id, author_ids=()):
    """A change's result under ``policy_id``. ``reviews`` are its judged,
    governing reviews (closure's), each with its sequence; a review's slot is
    its obligation's (from its proposal), else 1. For each required slot
    the newest of its reviews governs."""
    slots = {}
    for review in sorted(reviews, key=lambda r: r["order"]):
        execution = execution_of(plan, review["sequence_id"])
        obligation_payload = execution.get("review_obligation") or {}
        slot = obligation_payload.get("independence_slot") or 1
        assignment = plan.conn.execute(
            "SELECT specialist_id, attempt_id FROM project_assignments WHERE"
            " sequence_id = ? ORDER BY attempt_ordinal DESC, rowid DESC"
            " LIMIT 1", (review["sequence_id"],)).fetchone()
        slots[slot] = {"slot": slot,
                       "obligation_id": obligation_payload.get(
                           "obligation_id"),
                       "review": {
                           "sequence_id": review["sequence_id"],
                           "attempt_id": assignment[1] if assignment
                           else None,
                           "specialist_id": assignment[0] if assignment
                           else None,
                           "judgment": review["judgment"],
                           "grounding": (execution.get("review_grounding")
                                         or {}).get("result")}}
    return rev.policy_result(policy_id,
                             [slots[s] for s in sorted(slots)], author_ids)
