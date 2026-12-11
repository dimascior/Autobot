"""Units that cannot move on their own, and the Delegator's repairs.

Design addendum ``autobot-stuck-units-and-retention-design-20261127.md``:
PROP-12 to PROP-17, approved as DEC-15 to DEC-20 (B15, built on B16), with
the named-gaps rulings DEC-27 (OPEN-13) and DEC-28 (OPEN-14).

**Unit outcomes (DEC-15).** Every Delegator cycle, each unit of a run that
cannot progress by itself gets an outcome, derived from authority and plan
STATE, never from one-shot events: the derivation is restart-safe and
consumes nothing. An outcome names its kind, its reason in words, since
when, and the decisions it permits. The ones that permit a decision enter
the Delegator's input digest as kind and reason only, never a clock
reading, so a change asks it exactly once (I-16).

**Nothing is yours (DEC-35; DEC-19 and I-20 superseded, §22).** An outcome
whose cause needs engineering (O5, O7, O8, O9) is an engineering problem
(``problems``): the Engineer diagnoses it, and the decisions it permits
follow the problem's state (DEC-33). The permits derived here are the base
that state replaces. HALTED stays a registered human-queue state in the
ledger; the plan routes around it with new sequences and names what it
left (DEC-28).

**The three decisions (DEC-16), applied deterministically (DEC-17,
DEC-18).**

``RETRY_UNIT``
    The same instruction again. Where authority returned the sequence to
    READY (O4), the word is the AUTHORIZED seat a REPAIR_TASK writes. Where
    it cannot (O5, O7), the unit's binding becomes FAILED and the node is
    admitted again as a new sequence of the same contract
    (``force_new_sequence``, INV-54) under its next binding.
``REVISE_UNIT``
    A new instruction for the same unit. The Engineer block assesses it
    (a new engineering request); on READY it is admitted as the unit's
    next binding.
``RETIRE_UNIT``
    Give the unit up, with its reason. The node becomes CANCELLED, its
    pending outbound edges and its reviews with it, and every other
    dependent is re-assessed without its input.

Dependents admitted against a replaced record can never be released by
another record (RECORD-tier edges, ``review_of`` by record): they have not
started (BLOCKED), so their binding becomes SUPERSEDED and the node PENDING
again, to be admitted against the new record (I-19). The ledger keeps the
old sequences, inert; completions name them (DEC-27, DEC-28).

**A completed unit can be wrong (B21, 2026-11-28).** O15: the newest
examined review of a research unit judged REJECT (DEC-25, §14); the
Delegator revises, retries, has it reviewed again, or retires it. O16: the
unit's session had every command it tried refused at the gate (DEC-41), an
engineering problem the Engineer diagnoses. A retry or revision of a
COMPLETED unit runs it again as a new sequence: authority keeps the
accepted one (t-s14), the plan's binding becomes SUPERSEDED, and whatever
used the replaced result, its reviews included, runs again with the new
one (``rerun_consumers``, I-19 extended to completed dependents).

**Every correction, carried by construction (C8, D-TF-74; B26).** Pilot 4's
revision instructions were the Delegator's own words, and revisions 2 to 4
dropped corrections earlier reviews had asked for. After B23 the words
carried them in paraphrase, which nothing could check. A revision's
instruction is now the Delegator's words followed by the correction
ledger: every finding of every examined review of the unit that judged
REJECT, oldest first, each naming the review that raised it. The REVISE_UNIT
effect records the ledger's provenance (each finding, its review binding
and sequence, a hash of its statement) beside the hashes of the
Delegator's words and of the whole instruction, so the review history
offered as input, the Delegator's instruction, the material staged and
what the session read stay four separate facts.

**A finished session that froze no candidate (O18; the user's word,
2026-12-03).** The production proof of the engineering-design route
(``.verification/realization-proof``) stranded a source-modifying unit:
its session finished, its result named no candidate tree, and the Taskforce
left the attempt FINISHED, "a visible wait for the planner"
(``taskforce.collect_running``). Nothing moved it again: the Taskforce
collects RUNNING attempts only, t-a12 is RUNNING->STALE only, and no outcome
was derived, so every decision on it was refused ("not stuck") and its run
could not end. An attempt freezes its candidate in the pass that finishes
it, so an attempt FINISHED while its sequence is still EXECUTING never froze
one: its unit's outcome is O18, which permits REVISE_UNIT and RETIRE_UNIT.
Its reason names why no candidate froze and what the gate decided on the
session's commands. Either decision replaces the binding; authority keeps
the sequence EXECUTING, inert, and it is no longer in flight
(``SESSION_ONLY_SEQUENCES``), so the run can end.

**A retry of a unit that froze no candidate (work order 4, 2026-12-03).**
O18 permits RETRY_UNIT too while the contract's frozen retry policy
authorizes another attempt: authority cannot move the stranded sequence
(t-s08 retries a FAILED or STALE attempt only), so the retry is the same
contract admitted again as a new sequence (INV-54), as for O5 and O7. The
frozen ``retry_policy.max_retries`` counts the attempts of every sequence
the unit has had of that contract; the repairs budget and the objective's
attempts budget refuse the decision as for any repair (``refusal``).

**Verified work at the publication boundary (O19; work order 4,
2026-12-03).** The O18 resume (``.verification/o18-proof``) verified a
source-modifying candidate that only a publication permit could publish
(cap-36). No outcome named it, so the driver's end state retired it and
completed the run (COMPLETED_WITH_RETIRED_UNITS) with the verified
candidate unpublished. O19, VERIFIED_AWAITING_PUBLICATION_AUTHORITY, is
derived from authority state alone: an ORCHESTRATOR_ELEVATED run's
source-modifying unit whose current binding names a sequence that is
VERIFIED, with a frozen candidate, every verification PASS, no publication
begun and no permit use available. It names the attempt, the candidate
(tree and commit), the publication target, the verification identity and
the authority it needs (PUBLICATION_PERMIT); it permits no decision, since
only authority resolves it. The unit stays bound to its candidate, the run
waits at the boundary instead of ending (``publication_waits``,
``driver.end_state``), and once a permit is granted the Taskforce publishes
that same candidate through the registered finalization arcs, and O19
ceases. A DIRECT run has no Delegator and so no O19; its end state keeps
the same wait (``publication_waits``).

**A source change its review rejected (O15; work order 5, 2026-12-03).** O15
covered research alone, so on the orchestrated path a review of a source
change decided nothing. It now covers the changes their reviews govern
(``closure.reviewed_changes``, D-TF-100): a change its newest examined
review rejected permits REVISE_UNIT, REQUEST_REVIEW and RETIRE_UNIT, and one
whose reviews examined nothing is O12. In the standing objective's work the
review comes before publication (D-TF-101): a verified candidate its review
rejected, or did not examine, is then O15 or O12 and no longer O19, because
it waits for the organization's decision, not for a permit. A revision runs
the unit again as its next binding; the rejected candidate stays VERIFIED in
the ledger, inert, and nothing publishes it (``taskforce._replaced``).

**A publication interrupted or refused (O20; work order 5, 2026-12-03).** A
publication that began and was not recorded left its sequence COMMITTING, and
nothing moved it again: no arc of the Taskforce read that state, so after a
crash between the branch's move and its record the unit was retired at the end
state, the commit on the branch notwithstanding. The Taskforce now resumes it
by observation (``taskforce._resume_publications``, the registered re-entry):
the branch at the new value is recorded as published, at the old one the same
verified candidate is published again. Where the branch had moved to another
commit, or would not move in PUBLICATION_TRIES tries, the candidate can be
published by nobody: the unit's outcome is O20, which permits REVISE_UNIT and
RETIRE_UNIT, and RETRY_UNIT while the contract's frozen retry policy
authorizes another attempt (D-TF-104).

**A branch that moved before the publication began (C47, 2026-12-10).**
O20 reached only a publication that had begun. A verified candidate that no
authority covered waited at O19, and while it waited the branch moved on
past the commit it was made from: every permit source requires the target
at that commit (the operator's authorization and the standing allowance
alike), so no permit could ever be derived, and O19 permits no decision. The
fix to the runbook (obj-cand-b42c954667add949) waited that way from
2026-12-04, its base b628647 two commits behind the proof repository's main.
The Taskforce now reads the target of each such candidate (observation only)
and records once, for its verified attempt, that the target moved on: it
names a commit that descends from the candidate's base
(``TARGET_MOVED_KEY``). A target at a commit that does not descend from it,
another line of history under the same name, is not recorded, and the
candidate keeps waiting. A recorded candidate is O20, as a refused
publication is, and no longer a wait at the boundary.

**A verified candidate the operator declined (O21; C48, 2026-12-10).** The
rebuilt runbook fix (e64396e8, the first use of C47) was verified while its
new test could not pass on the machine's interpreter: verification does not
run the tests a change adds, and its review comes after publication. The
operator could only publish it or leave it waiting, because O19 takes no
decision. The operator's refusal of exact verified work is now recorded in
the plan before a run's first step (``engineer --decline-publication``, with
the operator's words and the reason given): one record per verified attempt
(``OPERATOR_DECLINED_KEY``). The Taskforce asks no permit for a declined
candidate, so it is never published, and its unit is O21, which permits
REVISE_UNIT and RETIRE_UNIT. A revision's instruction carries the operator's
words and reason after the Delegator's own (``operator_refusals``).

Not in this build: the Taskforce waits O1 to O3 (DEC-21).
"""

import hashlib
import json
import re
import sqlite3

from .proposals_util import canonical_json_digest

RETRY_UNIT = "RETRY_UNIT"
REVISE_UNIT = "REVISE_UNIT"
RETIRE_UNIT = "RETIRE_UNIT"
REQUEST_REVIEW = "REQUEST_REVIEW"
UNIT_DECISION_CLASSES = (RETRY_UNIT, REVISE_UNIT, RETIRE_UNIT)
# What the objective's ``repairs`` budget counts besides REPAIR_TASK (I-24).
REPAIR_CLASSES = (RETRY_UNIT, REVISE_UNIT)
# Which budget limits a repair class: the objective's repairs, or for a
# research unit its stream's research attempts (C39).
REPAIRS_BUDGET = "repairs"
RESEARCH_ATTEMPTS_BUDGET = "research_attempts"

LABELS = {
    "O4": "waiting for a repair word",
    "O5": "retries exhausted",
    "O6": "evidence incomplete, inside its window",
    "O7": "halted: evidence incomplete",
    "O8": "halted: integrity failed",
    "O9": "halted in verification",
    "O10": "halted: repairs spent",
    "O11": "blocked behind a stuck unit",
    "O12": "review did not examine",
    "O13": "Engineer assessed INFEASIBLE",
    "O14": "Engineer assessed NEEDS_OPERATOR",
    "O15": "review rejected",
    "O16": "no command admitted",
    "O17": "waiting for staffing",
    "O18": "finished without a candidate",
    "O19": "verified, awaiting publication authority",
    "O20": "publication refused",
    "O21": "declined by the operator",
}
# O19: what the outcome means, how it resolves and what resolves it.
O19_SEMANTIC = "VERIFIED_AWAITING_PUBLICATION_AUTHORITY"
AUTHORITY_RESOLUTION = "AUTHORITY"
PUBLICATION_PERMIT = "PUBLICATION_PERMIT"
# The run modes whose end state keeps a publication wait (the driver ends
# both, DEC-36); O19 is the Delegator's, so ORCHESTRATOR_ELEVATED only.
WAITING_RUN_MODES = ("ORCHESTRATOR_ELEVATED", "DIRECT")
# A verification that let a sequence reach VERIFIED.
PASSING_VERIFICATIONS = ("PASS", "ATTESTED")
# PROP-46 (DEC-56): an O17 whose cause is a spent budget names it in these
# words, so the run's closing names the dimension (closure.fulfillment_of).
O17_BUDGET_WORDS = "the objective's %s budget is spent"
# Outcomes of a COMPLETED unit: a retry or revision runs it again.
RERUN_OUTCOMES = ("O15", "O16")
# A retry or revision of these runs the unit again with everything that used
# its result: a review that comes before publication has finished when the
# candidate's publication is refused (O20).
RERUN_WITH_CONSUMERS = RERUN_OUTCOMES + ("O20",)
# D-TF-104: the effect a publication runs, and how often one verified
# candidate whose branch did not move is tried.
PUBLICATION_EFFECT = "eff-local-canonical-cas"
PUBLICATION_TRIES = 3
# D-TF-102: why the Taskforce froze no candidate of a finished attempt, when
# it read the proposed commit in Git (plan store meta): O18's reason.
CANDIDATE_BLOCKED_KEY = "candidate_blocked:"
# C47: the Taskforce's record that a verified candidate's target moved on
# past the commit it was made from before its publication began (a workforce
# event, keyed by sequence and verified attempt): O20's reason.
TARGET_MOVED_KEY = "publication_target_moved:"
TARGET_MOVED_KIND = "publication_target_moved"
# C48: the operator's recorded refusal to publish a verified candidate (plan
# store meta, keyed by sequence and verified attempt): O21's reason.
OPERATOR_DECLINED_KEY = "operator_declined:"

# The witness kinds a receipt can miss, in words (receipts.py:63-68).
WITNESS_WORDS = {
    "obj-11": "execution lifecycle record",
    "obj-12": "command governance decisions",
    "obj-13": "session transcript",
    "obj-14": "remote check",
}

# A dependent BLOCKED behind a unit in one of these follows it (O11).
STUCK_KINDS = ("O5", "O7", "O8", "O9", "O10", "O18", "O20", "O21")
# Sequence states authority never moves again by itself, and states it
# reports for a contract that ended (models.SEQUENCE_TERMINAL).
AUTHORITY_TERMINAL = ("COMPLETED", "SUPERSEDED", "ABANDONED",
                      "DELEGATION_REVOKED", "PUBLISHED_UNVERIFIED")
DISCHARGING_STATES = ("COMPLETED", "SUPERSEDED", "ABANDONED",
                      "DELEGATION_REVOKED")
# Attempt states whose outcome is still coming.
IN_FLIGHT_ATTEMPTS = ("DISPATCHED", "RUNNING", "FINISHED",
                      "CANDIDATE_FROZEN", "EVIDENCE_COMPLETE")
# Of those, the ones a session stands behind: launched or running, whatever
# authority says of the sequence. The others are a finished attempt on its
# way through evidence and verification.
SESSION_ATTEMPTS = ("DISPATCHED", "RUNNING")
# Sequence states in which authority has stopped: it moves nothing of the
# sequence again by itself, so a finished attempt of it has no outcome left
# to wait for. A halt in verification (t-s12) leaves its attempt
# EVIDENCE_COMPLETE for good.
HALTED_SEQUENCES = ("HALTED", "HALTED_AFTER_VERIFICATION")
# O18: the sequence states in which only a session launched or running is
# still coming. A halted sequence moves nothing again by itself. A sequence
# still EXECUTING has no attempt on its way through evidence: an attempt
# freezes its candidate in the pass that finishes it (t-a05 with t-s07), so
# one FINISHED beside an EXECUTING sequence never froze one, and nothing
# moves it again.
SESSION_ONLY_SEQUENCES = HALTED_SEQUENCES + ("EXECUTING",)
# The bindings a plan replaced or retired.
REPLACED_BINDINGS = ("FAILED", "SUPERSEDED")
_VERIFICATION_HALTS = ("unknown", "env_mismatch",
                       "bound_artifact_unavailable")

# ------------------------------------------------------- authority reads

def _one(ro, sql, args):
    if ro is None:
        return None
    row = ro.execute(sql, args).fetchone()
    return dict(row) if row is not None else None


def _all(ro, sql, args):
    if ro is None:
        return []
    return [dict(r) for r in ro.execute(sql, args).fetchall()]


def _sequence(ro, sequence_id):
    if not sequence_id:
        return None
    return _one(ro, "SELECT * FROM sequences WHERE sequence_id = ?",
                (sequence_id,))


def _attempts(ro, sequence_id):
    return _all(ro, "SELECT * FROM attempts WHERE sequence_id = ?"
                    " ORDER BY rowid", (sequence_id,))


def _attempt(ro, attempt_id):
    if not attempt_id:
        return None
    return _one(ro, "SELECT * FROM attempts WHERE attempt_id = ?",
                (attempt_id,))


def _receipt(ro, store, attempt_id):
    """The newest admitted receipt row of one attempt and its payload (the
    payload only when a content store is given), or (None, None)."""
    row = _one(ro, "SELECT * FROM attempt_receipts WHERE attempt_id = ?"
                   " ORDER BY rowid DESC LIMIT 1", (attempt_id,)) \
        if attempt_id else None
    if row is None:
        return None, None
    payload = None
    if store is not None:
        try:
            payload = json.loads(
                store.get(row["content_sha256"]).decode("utf-8"))
        except Exception:
            payload = None
    return row, payload


def _halt_entry(ro, sequence_id):
    """The journal entry that halted a sequence: its rule, facts and time.
    Journal payloads are canonical JSON, so the subject and the target
    state are matched as written, then confirmed on the parsed entry."""
    if ro is None or not sequence_id:
        return None
    rows = ro.execute(
        "SELECT payload FROM transition_journal WHERE payload LIKE ?"
        " AND payload LIKE ? ORDER BY seq DESC LIMIT 8",
        ('%"subject_id":"' + sequence_id + '"%',
         '%"to_state":"HALTED"%')).fetchall()
    for row in rows:
        try:
            entry = json.loads(row["payload"])
        except (TypeError, ValueError):
            continue
        if entry.get("machine") == "sequence" and \
                entry.get("subject_id") == sequence_id and \
                entry.get("to_state") == "HALTED":
            return entry
    return None


def _missing_words(payload):
    words = []
    for _role, entry in sorted(
            ((payload or {}).get("completeness_by_role") or {}).items()):
        for kind in (entry or {}).get("missing_kinds") or []:
            word = "%s (%s)" % (WITNESS_WORDS.get(kind, kind), kind)
            if word not in words:
                words.append(word)
    return words


def _integrity_words(payload):
    rules = []
    for item in list((payload or {}).get("integrity_failures") or []) + \
            list((payload or {}).get("contradictions") or []):
        rule = item.get("rule") if isinstance(item, dict) else None
        rule = rule or (item.get("kind") if isinstance(item, dict) else None)
        if rule and rule not in rules:
            rules.append(rule)
    inputs = (payload or {}).get("input_rehash") or {}
    if any(not (entry or {}).get("intact", True)
           for entry in inputs.values()):
        rules.append("a declared input no longer re-hashes")
    return rules


def _record_payload(ro, store, record_hash):
    """A sequence's frozen record payload, or None without a store."""
    row = _one(ro, "SELECT content_address FROM records WHERE record_hash"
                   " = ?", (record_hash,)) if record_hash else None
    if row is None or store is None:
        return None
    try:
        return json.loads(store.get(row["content_address"]).decode("utf-8"))
    except Exception:
        return None


# A source-modifying result states its effect as one JSON object naming the
# ref and the tree it proposes (C4-M1).
_EFFECT_OBJECT = re.compile(
    r'\{[^{}]*"target_ref"[^{}]*"new_value"[^{}]*\}', re.DOTALL)


def candidate_effect(text):
    """The effect a source-modifying result states, as a dict ({} when it
    states none): the whole result when it is one JSON object, else the
    first ``{... "target_ref" ... "new_value" ...}`` object in it. The
    Taskforce freezes the tree its ``new_value`` names
    (``taskforce.collect_running``), and O18 reads it the same way."""
    text = text or ""
    try:
        effect = json.loads(text) if text else None
    except ValueError:
        effect = None
    if isinstance(effect, dict):
        return effect
    found = _EFFECT_OBJECT.search(text)
    if not found:
        return {}
    try:
        effect = json.loads(found.group())
    except ValueError:
        return {}
    return effect if isinstance(effect, dict) else {}


def _retry_exhausted(plan, sequence_id, attempt_id):
    """The Taskforce recorded that this attempt's sequence has no frozen
    retries left (``retry_exhausted``, taskforce.py:1236-1272): durable
    state, read here, never consumed."""
    row = plan.conn.execute(
        "SELECT 1 FROM workforce_events WHERE event_key = ?",
        ("retry_exhausted:%s:%s" % (sequence_id, attempt_id),)).fetchone()
    return row is not None


# -------------------------------------------------------------- plan reads

def live_edges(plan, node_id, direction="inbound"):
    """A node's edges, without the ones a retirement cancelled."""
    return [e for e in plan.edges_for_node(node_id, direction)
            if e.get("status") != "CANCELLED"]


def _is_review(node):
    return (node.get("organizational_role") or "").lower() == "reviewer"


def unit_decisions(plan, node_id=None, orchestration_id=None,
                   classes=UNIT_DECISION_CLASSES, statuses=("APPLIED",)):
    """The Delegator's recorded unit decisions, oldest first, with their
    bodies parsed. Each is a proposal row (class RETRY_UNIT, REVISE_UNIT or
    RETIRE_UNIT), so the repairs budget, the once-per-unit rule and the
    names in a completion all derive from durable rows."""
    sql = ("SELECT * FROM proposals WHERE class IN (%s) AND status IN (%s)"
           % (",".join("?" for _ in classes),
              ",".join("?" for _ in statuses)))
    args = list(classes) + list(statuses)
    if node_id is not None:
        sql += " AND origin_id = ?"
        args.append(node_id)
    out = []
    for row in plan.conn.execute(sql + " ORDER BY created_utc, rowid",
                                 tuple(args)).fetchall():
        entry = dict(row)
        try:
            entry["body"] = json.loads(entry.get("body") or "{}")
        except ValueError:
            entry["body"] = {}
        if orchestration_id is not None and \
                entry["body"].get("orchestration_id") != orchestration_id:
            continue
        out.append(entry)
    return out


def retired_inputs(plan, node):
    """The units a retirement took from this node's inputs, sorted. The
    node's engineering request covers them, so the Engineer re-assesses a
    dependent that lost an input (DEC-18)."""
    out = []
    for edge in plan.edges_for_node(node["node_id"], "inbound"):
        if edge.get("status") != "CANCELLED":
            continue
        source = plan.orchestration_node(edge["source_node_id"]) or {}
        if source.get("status") == "CANCELLED":
            out.append(edge["source_node_id"])
    return sorted(set(out))


# ------------------------------------------------------------- derivation

def _outcome(node, kind, reason, since=None, permits=(), yours=None,
             sequence_id=None):
    return {"node_id": node["node_id"],
            "node_key": node.get("node_key"),
            "title": node.get("title"),
            "outcome": kind,
            "label": LABELS[kind],
            "reason": reason,
            "since": since,
            "permits": list(permits),
            "yours": yours,
            "sequence_id": sequence_id}


def _assessment_outcome(plan, node):
    from .engineer import adopted_verdict, unit_request
    request = plan.engineering_request(unit_request(plan, node)["request_id"])
    meta = adopted_verdict(request)
    if not meta:
        return None
    since = (request or {}).get("adopted_utc")
    note = meta.get("note")
    if meta.get("verdict") == "INFEASIBLE":
        return _outcome(node, "O13", note or "the Engineer found it"
                        " infeasible", since=since,
                        permits=(REVISE_UNIT, RETIRE_UNIT))
    if meta.get("verdict") == "NEEDS_OPERATOR":
        # DEC-35: nothing waits for it. The Delegator revises or retires
        # the unit, and the run's completion names what was needed.
        return _outcome(node, "O14", note or "the Engineer needs an"
                        " operator action", since=since,
                        permits=(REVISE_UNIT, RETIRE_UNIT))
    return None


def _halted_outcome(plan, ro, node, seq, store):
    sequence_id = seq["sequence_id"]
    entry = _halt_entry(ro, sequence_id) or {}
    rule = entry.get("rule")
    facts = entry.get("facts") or {}
    since = entry.get("recorded_utc") or seq.get("updated_utc")
    if rule == "t-s45":
        _row, payload = _receipt(
            ro, store, facts.get("attempt_id") or seq.get(
                "current_attempt_id"))
        if facts.get("completeness") == "INCOMPLETE":
            words = _missing_words(payload)
            reason = ("evidence incomplete: missing %s" % ", ".join(words)
                      if words else "evidence incomplete")
            return _outcome(node, "O7", reason, since=since,
                            permits=(RETRY_UNIT, REVISE_UNIT, RETIRE_UNIT),
                            sequence_id=sequence_id)
        rules = _integrity_words(payload)
        reason = ("integrity failed: %s" % ", ".join(rules) if rules
                  else "integrity failed")
        return _outcome(node, "O8", reason, since=since,
                        permits=(RETIRE_UNIT,), sequence_id=sequence_id)
    if rule == "t-s12":
        why = facts.get("reason")
        if why == "budget_exhausted":
            failed = facts.get("failed_assertion_ids") or []
            reason = "verification failed after its frozen repairs"
            if failed:
                reason += " (%s)" % ", ".join(sorted(failed))
            return _outcome(node, "O10", reason, since=since,
                            permits=(REVISE_UNIT, RETIRE_UNIT),
                            sequence_id=sequence_id)
        return _outcome(node, "O9", "verification halted: %s" % (
            why if why in _VERIFICATION_HALTS else (why or "unknown")),
            since=since, permits=(RETIRE_UNIT,), sequence_id=sequence_id)
    return _outcome(node, "O9", "halted (%s)" % (rule or "no recorded rule"),
                    since=since, permits=(RETIRE_UNIT,),
                    sequence_id=sequence_id)


def contract_attempts(plan, ro, node, seq):
    """How many attempts the unit's contract has had: those of every
    sequence the unit has been bound to that admits the same contract
    (``contract_digest``), the current one included. A retry admits the
    same contract again (INV-54), so the frozen retry policy bounds them
    all; a revision is a new contract and starts again."""
    sequence_ids = [seq["sequence_id"]]
    every = getattr(plan, "authority_bindings_for_node", None)
    if every is not None and seq.get("contract_digest"):
        for binding in every(node["node_id"]):
            other = _sequence(ro, binding.get("sequence_id"))
            if other is not None and \
                    other["sequence_id"] not in sequence_ids and \
                    other.get("contract_digest") == seq["contract_digest"]:
                sequence_ids.append(other["sequence_id"])
    return sum(len(_attempts(ro, sid)) for sid in sequence_ids)


def retry_authorized(plan, ro, node, seq, record):
    """Whether the contract's frozen retry policy still authorizes another
    attempt (``retry_policy.max_retries``: attempts beyond the first, as
    t-s06 and t-s08 count them), over every sequence of the contract the
    unit has had. Returns (authorized, facts); a record that cannot be read
    authorizes nothing."""
    retries = ((record or {}).get("retry_policy") or {}).get("max_retries")
    if not isinstance(retries, int) or isinstance(retries, bool):
        return False, {"max_retries": None, "attempts": None}
    used = contract_attempts(plan, ro, node, seq)
    return used < 1 + retries, {"max_retries": retries, "attempts": used}


def _blocked_words(plan, attempt_id):
    """Why the Taskforce froze no candidate of an attempt, as it recorded it
    when it read the proposed commit in Git (D-TF-102), or None."""
    conn = getattr(plan, "conn", None)
    if conn is None:
        return None
    row = conn.execute("SELECT value FROM meta WHERE key = ?",
                       (CANDIDATE_BLOCKED_KEY + attempt_id,)).fetchone()
    try:
        return (json.loads(row["value"]) or {}).get("words") if row else None
    except ValueError:
        return None


def _stranded_outcome(plan, ro, store, node, seq, attempt):
    """O18: the unit's attempt FINISHED, its sequence is still EXECUTING,
    and so no candidate froze. Its reason says why, read from the frozen
    record and the admitted result, and what the gate decided on the
    session's commands (its admitted obj-12 witnesses). It permits
    REVISE_UNIT and RETIRE_UNIT, and RETRY_UNIT while the contract's
    frozen retry policy authorizes another attempt: each replaces the
    binding, and authority keeps the sequence, inert."""
    from .facts import artifact_text, commands_of, commands_words
    attempt_id = attempt["attempt_id"]
    record = _record_payload(ro, store, seq.get("record_hash")) or {}
    if record.get("finalization_class") == "SOURCE_MODIFYING":
        from autobot.git_adapter import is_object_name
        text = artifact_text(ro, store, attempt_id)
        effect = candidate_effect(text) if text is not None else {}
        tree = effect.get("new_value")
        if text is None:
            cause = "its result could not be read"
        elif isinstance(tree, str) and tree:
            if not is_object_name(tree):
                why = "it is not a commit's full name"
            elif not is_object_name(effect.get("expected_old")):
                why = "the result names no commit it was made from"
            else:
                why = _blocked_words(plan, attempt_id) or (
                    "it changes a path outside the contract's allowed scope,"
                    " or no repository holds it")
            cause = ("its result names the tree %s, which was not frozen: %s"
                     % (tree[:12], why))
        else:
            cause = "its result names no candidate tree"
    else:
        cause = "its candidate was never frozen"
    reason = "its session finished, but no candidate was frozen: " + cause
    commands = commands_of(ro, store, attempt_id)
    if commands and (commands.get("admitted") or commands.get("refused")):
        reason += "; the gate on its commands: " + commands_words(commands)
    authorized, retry = retry_authorized(plan, ro, node, seq, record)
    if retry["max_retries"] is not None:
        reason += ("; its contract has had %d of %d attempt(s)"
                   % (retry["attempts"], 1 + retry["max_retries"]))
    outcome = _outcome(
        node, "O18", reason,
        since=attempt.get("updated_utc") or seq.get("updated_utc"),
        permits=((RETRY_UNIT, REVISE_UNIT, RETIRE_UNIT) if authorized
                 else (REVISE_UNIT, RETIRE_UNIT)),
        sequence_id=seq["sequence_id"])
    outcome["attempt_id"] = attempt_id
    outcome["retry"] = dict(retry, authorized=authorized)
    return outcome


# ------------------------------------------- a refused publication (O20)

def _intent_observation(ro, intent_id):
    """The observation that resolved a publication's intent, from its
    journaled transition, or None."""
    for row in _all(ro, "SELECT payload FROM transition_journal WHERE payload"
                        " LIKE ? ORDER BY seq DESC",
                    ('%"subject_id":"' + intent_id + '"%',)):
        try:
            entry = json.loads(row["payload"])
        except (TypeError, ValueError):
            continue
        if entry.get("machine") == "effect_intent" and \
                entry.get("subject_id") == intent_id:
            observation = (entry.get("facts") or {}).get("observation")
            if observation:
                return observation
    return None


def _refused_publication(plan, ro, store, node, seq):
    """O20 (D-TF-104): the unit's sequence is COMMITTING and its publication
    did not happen: the branch had moved from the commit its candidate was
    made from, or the branch did not move in PUBLICATION_TRIES tries. The
    candidate can be published by nobody; the Taskforce resumes every other
    COMMITTING sequence by observation, so it has no outcome. It permits
    REVISE_UNIT and RETIRE_UNIT, and RETRY_UNIT while the contract's frozen
    retry policy authorizes another attempt: the same contract again, from
    the branch as it is now. Authority keeps the sequence, inert, and every
    review of the replaced candidate runs again."""
    intents = _all(ro, "SELECT * FROM effect_intents WHERE sequence_id = ?"
                       " AND attempt_id = ? AND effect_id = ? ORDER BY rowid",
                   (seq["sequence_id"], seq.get("current_attempt_id"),
                    PUBLICATION_EFFECT))
    if not intents or intents[-1]["state"] != "ABSENT":
        return None
    intent = intents[-1]
    observation = _intent_observation(ro, intent["intent_id"])
    if observation == "target_other":
        reason = ("its verified candidate was made from %s, and %s had moved"
                  " on when it was published: nothing was published"
                  % ((intent["expected_old"] or "?")[:12], intent["target"]))
    elif len(intents) >= PUBLICATION_TRIES:
        reason = ("its publication to %s was tried %d times and the branch"
                  " did not move" % (intent["target"], len(intents)))
    else:
        return None  # the Taskforce tries the same candidate again
    authorized, retry = retry_authorized(
        plan, ro, node, seq,
        _record_payload(ro, store, seq.get("record_hash")) or {})
    if retry["max_retries"] is not None:
        reason += ("; its contract has had %d of %d attempt(s)"
                   % (retry["attempts"], 1 + retry["max_retries"]))
    outcome = _outcome(
        node, "O20", reason, since=seq.get("updated_utc"),
        permits=((RETRY_UNIT, REVISE_UNIT, RETIRE_UNIT) if authorized
                 else (REVISE_UNIT, RETIRE_UNIT)),
        sequence_id=seq["sequence_id"])
    outcome["attempt_id"] = seq.get("current_attempt_id")
    outcome["retry"] = dict(retry, authorized=authorized)
    outcome["publication"] = {
        "intent_id": intent["intent_id"], "target": intent["target"],
        "expected_old": intent["expected_old"],
        "new_value": intent["new_value"], "observation": observation,
        "tries": len(intents)}
    return outcome


def target_moved(plan, sequence_id, attempt_id):
    """C47: the Taskforce's record that this verified attempt's target moved
    on past the commit its candidate was made from before any publication
    of it began, as its facts (target_ref, expected_old, observed,
    new_value) with ``recorded_utc``, or None. Durable state, read here,
    never consumed."""
    conn = getattr(plan, "conn", None)
    if conn is None or not (sequence_id and attempt_id):
        return None
    try:
        row = conn.execute(
            "SELECT facts, recorded_utc FROM workforce_events WHERE"
            " event_key = ?", ("%s%s:%s" % (TARGET_MOVED_KEY, sequence_id,
                                            attempt_id),)).fetchone()
    except sqlite3.OperationalError as exc:
        # A plan store with no workforce events records nothing (as
        # research_fabric._rows reads a plan without research tables).
        if "no such table" in str(exc):
            return None
        raise
    if row is None:
        return None
    try:
        facts = json.loads(row["facts"]) if row["facts"] else {}
    except ValueError:
        facts = {}
    return dict(facts if isinstance(facts, dict) else {},
                recorded_utc=row["recorded_utc"])


def _stale_candidate(plan, ro, store, node, seq):
    """O20 (D-TF-104, C47): the unit's sequence is VERIFIED, no publication
    of it began and no permit use is available, and the Taskforce recorded
    that its target moved on past the commit its candidate was made from.
    Every permit source requires the target at that commit, so the
    candidate can be published by nobody, as when the branch moves during
    a publication. It permits REVISE_UNIT and RETIRE_UNIT, and RETRY_UNIT
    while the contract's frozen retry policy authorizes another attempt:
    the same contract again, from the branch as it is now. Authority keeps
    the sequence VERIFIED, inert: the Taskforce never publishes a replaced
    unit's work (``taskforce._replaced``)."""
    attempt = _verified_attempt(ro, seq["sequence_id"])
    if attempt is None:
        return None
    moved = target_moved(plan, seq["sequence_id"], attempt["attempt_id"])
    if moved is None:
        return None
    permit = permit_state(ro, seq["sequence_id"])
    if permit_available(permit) or (permit or {}).get("reserved_uses"):
        return None  # a permit covers it: its publication decides
    if _one(ro, "SELECT intent_id FROM effect_intents WHERE sequence_id = ?"
                " LIMIT 1", (seq["sequence_id"],)) is not None:
        return None  # begun: _refused_publication reads it
    reason = ("its verified candidate was made from %s, and %s had moved on"
              " to %s before it was published: no permit can publish it"
              % ((moved.get("expected_old") or "?")[:12],
                 moved.get("target_ref") or "its target",
                 (moved.get("observed") or "?")[:12]))
    authorized, retry = retry_authorized(
        plan, ro, node, seq,
        _record_payload(ro, store, seq.get("record_hash")) or {})
    if retry["max_retries"] is not None:
        reason += ("; its contract has had %d of %d attempt(s)"
                   % (retry["attempts"], 1 + retry["max_retries"]))
    outcome = _outcome(
        node, "O20", reason,
        since=moved.get("recorded_utc") or seq.get("updated_utc"),
        permits=((RETRY_UNIT, REVISE_UNIT, RETIRE_UNIT) if authorized
                 else (REVISE_UNIT, RETIRE_UNIT)),
        sequence_id=seq["sequence_id"])
    outcome["attempt_id"] = attempt["attempt_id"]
    outcome["retry"] = dict(retry, authorized=authorized)
    outcome["publication"] = {
        "intent_id": None, "target": moved.get("target_ref"),
        "expected_old": moved.get("expected_old"),
        "new_value": moved.get("new_value"),
        "observation": "target_moved_before_publication",
        "observed": moved.get("observed"), "tries": 0}
    return outcome


# ------------------------------------- a candidate the operator declined (O21)

def operator_declined(plan, sequence_id, attempt_id):
    """C48: the operator's recorded refusal to publish this verified
    attempt's candidate (its words, the reason given, the candidate and when
    it was recorded), or None. Durable state, read here, never consumed."""
    conn = getattr(plan, "conn", None)
    if conn is None or not (sequence_id and attempt_id):
        return None
    try:
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (
            "%s%s:%s" % (OPERATOR_DECLINED_KEY, sequence_id, attempt_id),)
        ).fetchone()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc):
            return None
        raise
    if row is None:
        return None
    try:
        value = json.loads(row["value"])
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def record_operator_decline(plan, entry, now):
    """C48: record the operator's refusal of one verified candidate, once.
    ``entry`` names the sequence, its verified attempt, the candidate
    commit and tree, the target and expected old value, the objective, the
    operator's words, the reason given and how they were given. Returns the
    record; raises ValueError when that attempt was declined already."""
    record = dict(entry, recorded_utc=now)
    key = "%s%s:%s" % (OPERATOR_DECLINED_KEY, entry["sequence_id"],
                       entry["attempt_id"])
    with plan.transaction() as cur:
        if cur.execute("SELECT 1 FROM meta WHERE key = ?",
                       (key,)).fetchone() is not None:
            raise ValueError("%s's candidate was declined already"
                             % entry["sequence_id"])
        cur.execute("INSERT INTO meta (key, value) VALUES (?, ?)",
                    (key, json.dumps(record, sort_keys=True)))
    return record


def _declined_words(declined):
    said = '"%s"' % (declined.get("words") or "").strip()
    reason = (declined.get("reason") or "").strip()
    return said + ("; the reason given: %s" % reason if reason else "")


def _declined_candidate(plan, ro, node, seq):
    """O21 (C48): the unit's sequence is VERIFIED and the operator declined
    to publish its verified candidate. It is never published (the Taskforce
    asks no permit for it). It permits REVISE_UNIT, whose instruction then
    carries the operator's words, and RETIRE_UNIT; the same instruction
    again could make the same change, so it takes no RETRY_UNIT."""
    attempt = _verified_attempt(ro, seq["sequence_id"])
    if attempt is None:
        return None
    declined = operator_declined(plan, seq["sequence_id"],
                                 attempt["attempt_id"])
    if declined is None:
        return None
    reason = ("the operator declined to publish its verified candidate"
              " (commit %s): %s" % (
                  (declined.get("candidate_commit") or "?")[:12],
                  _declined_words(declined)))
    outcome = _outcome(node, "O21", reason,
                       since=declined.get("recorded_utc")
                       or seq.get("updated_utc"),
                       permits=(REVISE_UNIT, RETIRE_UNIT),
                       sequence_id=seq["sequence_id"])
    outcome["attempt_id"] = attempt["attempt_id"]
    outcome["declined"] = {k: declined.get(k) for k in (
        "candidate_commit", "candidate_tree", "words", "reason",
        "given_through", "recorded_utc")}
    return outcome


def operator_refusals(plan, node):
    """C48: every candidate of the unit the operator declined, across every
    binding it has had, oldest first: what a revision's instruction carries
    after the Delegator's words."""
    out = []
    for binding in plan.authority_bindings_for_node(node["node_id"]):
        sequence_id = binding.get("sequence_id")
        if not sequence_id:
            continue
        prefix = "%s%s:" % (OPERATOR_DECLINED_KEY, sequence_id)
        for row in plan.conn.execute(
                "SELECT key, value FROM meta WHERE key LIKE ? ORDER BY key",
                (prefix + "%",)):
            if not row["key"].startswith(prefix):
                continue
            try:
                value = json.loads(row["value"])
            except (TypeError, ValueError):
                continue
            if isinstance(value, dict):
                out.append(dict(value,
                                binding_ordinal=binding.get(
                                    "binding_ordinal")))
    out.sort(key=lambda d: (d.get("recorded_utc") or "",
                            d.get("sequence_id") or ""))
    return out


REFUSALS_HEADING = "## What the operator declined"


def render_refusals(refusals):
    """The operator's refusals as the instruction states them: one numbered
    line each, naming the binding and the candidate declined."""
    lines = [REFUSALS_HEADING + " (generated by Autobot from the operator's"
             " recorded words; the revised change must answer each)", ""]
    for n, r in enumerate(refusals, 1):
        lines.append("%d. [binding %s, %s, commit %s] %s" % (
            n, r.get("binding_ordinal"), r.get("sequence_id"),
            (r.get("candidate_commit") or "?")[:12], _declined_words(r)))
    return "\n".join(lines)


# ------------------------------------------- the publication boundary (O19)

def _verified_attempt(ro, sequence_id):
    """A VERIFIED sequence's verified attempt: the newest VERIFIED one by
    insertion order, as the Taskforce finalizes it."""
    return _one(ro, "SELECT * FROM attempts WHERE sequence_id = ? AND state"
                    " = 'VERIFIED' ORDER BY rowid DESC LIMIT 1",
                (sequence_id,))


def frozen_candidate(ro, attempt_id):
    """The attempt's admitted candidate receipt row (one per attempt), or
    None."""
    return _one(ro, "SELECT admission_id, content_sha256, finalization_class,"
                    " candidate_tree, admitted_utc FROM attempt_candidates"
                    " WHERE attempt_id = ?", (attempt_id,))


def verification_identity(ro, attempt_id):
    """The attempt's verification results as one identity: each assertion
    with its outcome and receipt, sorted, and their digest."""
    rows = _all(ro, "SELECT assertion_id, outcome, receipt_sha256 FROM"
                    " attempt_verifications WHERE attempt_id = ? ORDER BY"
                    " assertion_id", (attempt_id,))
    entries = [[r["assertion_id"], r["outcome"], r["receipt_sha256"]]
               for r in rows]
    return {"assertions": entries,
            "sha256": "sha256:" + canonical_json_digest(entries)}


def permit_state(ro, sequence_id):
    """The sequence's permit counters, or None when none was granted."""
    return _one(ro, "SELECT permitted_uses, consumed_uses, reserved_uses"
                    " FROM permit_state WHERE sequence_id = ?",
                (sequence_id,))


def permit_available(permit):
    """Whether a permit use is available (INV-48), as the Taskforce reads
    it before it finalizes."""
    return permit is not None and \
        permit["consumed_uses"] + permit["reserved_uses"] < \
        permit["permitted_uses"]


def _run_mode(plan, node):
    read = getattr(plan, "orchestration_run", None)
    run = read(node.get("orchestration_id")) \
        if read is not None and node.get("orchestration_id") else None
    return (run or {}).get("mode")


def publication_wait(plan, ro, node, store=None):
    """The facts of one unit waiting at the publication boundary, or None.

    It waits when, from durable state alone: its node is a contract unit
    not done; its current binding names a sequence; that sequence is
    VERIFIED; its verified attempt froze a SOURCE_MODIFYING candidate;
    every verification of that attempt passed; no publication began (no
    effect intent of the sequence); and no permit use is available or
    reserved. With a content store it also names the commit and the target
    the result proposes; whether the unit waits never depends on them.
    The run's mode is not read here: see ``unit_outcome`` (O19) and
    ``publication_waits``."""
    if node.get("realization_kind") != "TASK_CONTRACT" or \
            node.get("status") in ("COMPLETED", "CANCELLED"):
        return None
    binding = plan.authority_binding_for_node(node["node_id"])
    if binding is None or binding.get("status") == "COMPLETED" or \
            not binding.get("sequence_id"):
        return None
    seq = _sequence(ro, binding["sequence_id"])
    if seq is None or seq["state"] != "VERIFIED":
        return None
    sequence_id = seq["sequence_id"]
    attempt = _verified_attempt(ro, sequence_id)
    if attempt is None:
        return None
    candidate = frozen_candidate(ro, attempt["attempt_id"])
    if candidate is None or \
            candidate.get("finalization_class") != "SOURCE_MODIFYING":
        return None
    verification = verification_identity(ro, attempt["attempt_id"])
    if any(entry[1] not in PASSING_VERIFICATIONS
           for entry in verification["assertions"]):
        return None
    permit = permit_state(ro, sequence_id)
    if permit_available(permit) or (permit or {}).get("reserved_uses"):
        return None
    if _one(ro, "SELECT intent_id FROM effect_intents WHERE sequence_id = ?"
                " LIMIT 1", (sequence_id,)) is not None:
        return None
    if target_moved(plan, sequence_id, attempt["attempt_id"]) is not None:
        return None  # C47: its target moved on; no permit can cover it (O20)
    if operator_declined(plan, sequence_id, attempt["attempt_id"]):
        return None  # C48: the operator declined it (O21)
    effect = {}
    if store is not None:
        from .facts import artifact_text
        effect = candidate_effect(artifact_text(ro, store,
                                                attempt["attempt_id"]))
    record = _record_payload(ro, store, seq.get("record_hash")) or {}
    domain = record.get("source_domain") or {}
    target = {"target_ref": effect.get("target_ref")
              or domain.get("target_ref"),
              "expected_old": effect.get("expected_old"),
              "repository_id": domain.get("repository_id"),
              "authority_location": domain.get("authority_location")}
    return {"node_id": node["node_id"],
            "node_key": node.get("node_key"),
            "orchestration_id": node.get("orchestration_id"),
            "binding_id": binding.get("binding_id"),
            "sequence_id": sequence_id,
            "attempt_id": attempt["attempt_id"],
            "candidate": {"tree": candidate.get("candidate_tree"),
                          "commit": effect.get("new_value"),
                          "admission_id": candidate.get("admission_id"),
                          "receipt_sha256": candidate.get("content_sha256")},
            "target": target,
            "verification": verification,
            "authority_requirement": PUBLICATION_PERMIT,
            "resolution_class": AUTHORITY_RESOLUTION,
            "since": seq.get("updated_utc"),
            "basis": {"sequence_state": seq["state"],
                      "finalization_class": "SOURCE_MODIFYING",
                      "binding_status": binding.get("status"),
                      "candidate_admitted_utc": candidate.get("admitted_utc"),
                      "permit": dict(permit) if permit else None,
                      "publication_begun": False}}


def _publication_outcome(plan, ro, node, store):
    """O19 on an ORCHESTRATOR_ELEVATED run: the Delegator's view of a unit
    waiting at the publication boundary. It permits nothing."""
    if _run_mode(plan, node) != "ORCHESTRATOR_ELEVATED":
        return None
    wait = publication_wait(plan, ro, node, store)
    if wait is None:
        return None
    target = wait["target"].get("target_ref") or "its target"
    reason = ("its candidate (tree %s) is verified; publishing it to %s"
              " needs a publication permit (cap-36), which is granted on"
              " the authority plane, and sequence %s has none" % (
                  (wait["candidate"]["tree"] or "?")[:12], target,
                  wait["sequence_id"]))
    outcome = _outcome(node, "O19", reason, since=wait["since"],
                       permits=(), sequence_id=wait["sequence_id"])
    outcome["semantic"] = O19_SEMANTIC
    for key in ("attempt_id", "orchestration_id", "binding_id", "candidate",
                "target", "verification", "authority_requirement",
                "resolution_class", "basis"):
        outcome[key] = wait[key]
    return outcome


def publication_waits(plan, ro, nodes, store=None):
    """Every unit of one run waiting at the publication boundary, in node
    order: on an ORCHESTRATOR_ELEVATED run its O19 outcome, on a DIRECT
    run (no Delegator) the same facts. The driver's end state keeps such a
    run open and retires none of its units (D-TF-92). A candidate its
    review before publication did not accept is not among them (D-TF-101):
    it waits for a decision, and the end state ends it as any stuck unit."""
    nodes = list(nodes)
    left = _unaccepted_candidates(plan, ro, nodes)
    out = []
    for node in nodes:
        if node["node_id"] in left:
            continue
        mode = _run_mode(plan, node)
        if mode not in WAITING_RUN_MODES:
            continue
        if mode == "ORCHESTRATOR_ELEVATED":
            entry = _publication_outcome(plan, ro, node, store)
        else:
            entry = publication_wait(plan, ro, node, store)
            if entry is not None:
                entry = dict(entry, label=LABELS["O19"], outcome=None,
                             permits=[])
        if entry is not None:
            entry["mode"] = mode
            out.append(entry)
    return out


def unit_outcome(plan, ro, node, store=None, waits=None):
    """One unit's own outcome, or None while it can move (or is done).
    O11 and O12 depend on other units: ``derive_outcomes`` adds them.
    ``waits`` is the Taskforce's read-only staffing answer for the READY
    sequences it would not staff now (PROP-46): {sequence_id: wait}."""
    if node.get("realization_kind") != "TASK_CONTRACT" or \
            node.get("status") in ("COMPLETED", "CANCELLED"):
        return None
    binding = plan.authority_binding_for_node(node["node_id"])
    if binding is None:
        if node.get("status") != "PENDING":
            return None
        return _assessment_outcome(plan, node)
    seq = _sequence(ro, binding.get("sequence_id"))
    if seq is None:
        return None
    sequence_id = seq["sequence_id"]
    state = seq["state"]
    if state == "READY":
        attempts = _attempts(ro, sequence_id)
        if not attempts:
            # PROP-46 (DEC-56): O17, a unit waiting to be staffed. Every
            # session that could take it is busy: no permits, so it asks
            # nobody and moves when a session ends. No worker offers the
            # work, or a budget it needs is spent: RETIRE_UNIT, once.
            wait = (waits or {}).get(sequence_id)
            if wait:
                return _outcome(node, "O17", wait["words"],
                                since=seq.get("updated_utc"),
                                permits=(RETIRE_UNIT,) if wait["retire"]
                                else (), sequence_id=sequence_id)
            return None
        if plan.open_authorization(sequence_id) is not None:
            return None
        last = attempts[-1]
        why = {"FAILED": "its last attempt failed at the provider",
               "STALE": "its last attempt went stale",
               "REJECTED": "its last attempt failed verification"}.get(
            last["state"], "its last attempt ended %s" % last["state"])
        return _outcome(node, "O4", why + "; authority returned it to"
                        " READY and its next attempt needs a word",
                        since=seq.get("updated_utc"),
                        permits=(RETRY_UNIT, REVISE_UNIT, RETIRE_UNIT),
                        sequence_id=sequence_id)
    if state == "EXECUTING":
        attempt = _attempt(ro, seq.get("current_attempt_id"))
        if attempt is not None and attempt["state"] in ("FAILED", "STALE") \
                and _retry_exhausted(plan, sequence_id,
                                     attempt["attempt_id"]):
            return _outcome(node, "O5", "its attempt ended %s and the"
                            " contract's frozen retries are spent"
                            % attempt["state"], since=seq.get("updated_utc"),
                            permits=(RETRY_UNIT, REVISE_UNIT, RETIRE_UNIT),
                            sequence_id=sequence_id)
        if attempt is not None and attempt["state"] == "FINISHED":
            return _stranded_outcome(plan, ro, store, node, seq, attempt)
        return None
    if state == "VERIFIED":
        # O21 (C48): the operator declined to publish its candidate.
        declined = _declined_candidate(plan, ro, node, seq)
        if declined is not None:
            return declined
        # O20 (C47): its target moved on before its publication began.
        stale = _stale_candidate(plan, ro, store, node, seq)
        if stale is not None:
            return stale
        # O19: verified source-modifying work at the publication boundary.
        return _publication_outcome(plan, ro, node, store)
    if state == "COMMITTING":
        return _refused_publication(plan, ro, store, node, seq)
    if state == "CANDIDATE_FROZEN":
        row, payload = _receipt(ro, store, seq.get("current_attempt_id"))
        if row is not None and row.get("completeness") == "INCOMPLETE":
            words = _missing_words(payload)
            reason = "evidence incomplete"
            if words:
                reason += ": missing %s" % ", ".join(words)
            reason += "; it fails at %s unless the evidence arrives" % (
                row.get("evidence_complete_by_utc"))
            return _outcome(node, "O6", reason, since=seq.get("updated_utc"),
                            sequence_id=sequence_id)
        return None
    if state == "HALTED":
        return _halted_outcome(plan, ro, node, seq, store)
    return None


def _candidate_waits(plan, ro, node):
    """Whether a source change is verified and not published: what its
    review before publication examines (D-TF-101)."""
    binding = plan.authority_binding_for_node(node["node_id"])
    if binding is None or binding.get("status") in REPLACED_BINDINGS:
        return False
    seq = _sequence(ro, binding.get("sequence_id"))
    return seq is not None and seq["state"] == "VERIFIED"


def _reviewable_now(plan, ro, node):
    """A unit its reviews have judged all there is to judge: done, or a
    verified change waiting to be published."""
    return node.get("status") == "COMPLETED" or _candidate_waits(
        plan, ro, node)


def _uncovered_reviews(plan, nodes, ro=None):
    """O12: research units no examined review covers, and source changes
    none governs, whose own reviews are finished and examined nothing, with
    no review still pending that could cover them (their own, or one of a
    unit that consumes them)."""
    from .closure import (CHANGE_UNREVIEWED, reviewed_changes,
                          unreviewed_research_units)
    from .query import review_judgment_of_sequence, review_verdict_of_sequence
    from .review_policy import grounding_words
    uncovered = {n["node_id"] for n in unreviewed_research_units(
        plan, nodes)}
    unreviewed = {c["node"]["node_id"]: c for c in reviewed_changes(
        plan, nodes) if c["state"] == CHANGE_UNREVIEWED}
    changes = set(unreviewed)
    by_id = {n["node_id"]: n for n in nodes}
    out = []
    for node in nodes:
        if node["node_id"] in changes:
            if not _reviewable_now(plan, ro, node):
                continue
        elif node["node_id"] not in uncovered or \
                node.get("status") != "COMPLETED":
            continue
        reviews, pending = [], False
        consumers = []
        for edge in live_edges(plan, node["node_id"], "outbound"):
            target = by_id.get(edge["target_node_id"]) or \
                plan.orchestration_node(edge["target_node_id"]) or {}
            if _is_review(target):
                reviews.append(target)
            else:
                consumers.append(target)
        for consumer in consumers:
            for edge in live_edges(plan, consumer.get("node_id", ""),
                                   "outbound"):
                target = by_id.get(edge["target_node_id"]) or \
                    plan.orchestration_node(edge["target_node_id"]) or {}
                if _is_review(target) and target.get("status") not in (
                        "COMPLETED", "CANCELLED"):
                    pending = True
        finished = [r for r in reviews if r.get("status") == "COMPLETED"]
        if any(r.get("status") not in ("COMPLETED", "CANCELLED")
               for r in reviews):
            pending = True
        if pending or not finished:
            continue
        said = []
        for review in finished:
            binding = plan.authority_binding_for_node(review["node_id"]) or {}
            sequence_id = binding.get("sequence_id")
            verdict = review_verdict_of_sequence(plan, sequence_id) \
                or "nothing"
            if verdict == "EXAMINED":
                # Each review is named by what it said. DEC-25: an examined
                # review with no judgment covers nothing. Work order 6
                # (launch B): under a policy that needs two reviews, one that
                # judged and counts was told as having stated no judgment.
                judgment = review_judgment_of_sequence(plan, sequence_id)
                verdict += " and judged %s" % judgment if judgment \
                    else " and stated no judgment"
            # Work order 6 (D-TF-114): a review whose facts did not hold at
            # the revision it reviewed governs nothing, whatever it judged.
            words = grounding_words(plan, sequence_id)
            if words:
                verdict += ", and %s" % words
            said.append("%s said %s" % (review.get("node_key"), verdict))
        change = unreviewed.get(node["node_id"]) or {}
        result = change.get("policy_result") or {}
        lead = "no review covers it"
        if result.get("missing_reviews"):
            # D-TF-116: the policy needs more independent reviews than the
            # change has.
            lead = "its reviews do not yet satisfy its review policy"
            said.append("review policy %s still needs %d more independent"
                        " accepting review(s), each by a reviewer not yet"
                        " counted" % (result["policy_id"],
                                      result["missing_reviews"]))
        out.append(_outcome(node, "O12", "%s: %s" % (lead, "; ".join(said)),
                            permits=(REQUEST_REVIEW, RETIRE_UNIT)))
    return out


def _review_findings(plan, sequence_id, limit=8):
    """What a review found, as its admitted findings say it, for the
    Delegator (DEC-25: it sees the review's own findings), each with the
    follow-up the review asked for. B23: up to eight, where four hid the
    rest of pilot 4's third review."""
    if not sequence_id:
        return []
    rows = plan.conn.execute(
        "SELECT affected_component, statement, significance,"
        " suggested_follow_up FROM findings WHERE sequence_id = ? ORDER BY"
        " admitted_utc, finding_id", (sequence_id,)).fetchall()
    return [{"component": r["affected_component"],
             "statement": (r["statement"] or "")[:300],
             "significance": r["significance"],
             "follow_up": (r["suggested_follow_up"] or "")[:200]}
            for r in rows[:limit]]


def _pending_review(plan, node):
    """Whether a review of ``node`` is still to finish."""
    for edge in live_edges(plan, node["node_id"], "outbound"):
        target = plan.orchestration_node(edge["target_node_id"]) or {}
        if _reviews_unit(plan, target, edge) and target.get("status") not in (
                "COMPLETED", "CANCELLED"):
            return True
    return False


def _rejected_outcomes(plan, nodes, ro=None):
    """O15 (DEC-25, I-26): a research unit its newest examined review
    rejected, with no review of it still to finish; and a source change its
    newest examined review rejected (D-TF-100), published or, before
    publication, verified (D-TF-101). Nothing repairs it by itself: the
    Delegator sees the review's findings and decides. B23: it also sees
    every earlier judged review of the unit with its findings, so a revision
    can carry all of their corrections."""
    from .closure import (CHANGE_REJECTED, rejected_research_units,
                          review_history, reviewed_changes)
    out = []
    changes = [dict(c, change=True) for c in reviewed_changes(plan, nodes)
               if c["state"] == CHANGE_REJECTED]
    for item in rejected_research_units(plan, nodes) + changes:
        node = item["node"]
        if not (_reviewable_now(plan, ro, node) if item.get("change")
                else node.get("status") == "COMPLETED") or \
                _pending_review(plan, node):
            continue
        findings = _review_findings(plan, item["review_sequence_id"])
        reason = "%s rejected it" % item["review_key"]
        if findings:
            reason += ": " + "; ".join(f["statement"] for f in findings[:2])
        binding = plan.authority_binding_for_node(node["node_id"]) or {}
        # The same instruction again would build on the rejected change, or
        # make it again: a source change takes no RETRY_UNIT here.
        outcome = _outcome(node, "O15", reason,
                           permits=(REVISE_UNIT, REQUEST_REVIEW, RETIRE_UNIT)
                           if item.get("change") else
                           (REVISE_UNIT, RETRY_UNIT, REQUEST_REVIEW,
                            RETIRE_UNIT),
                           sequence_id=binding.get("sequence_id"))
        outcome["review"] = {"node_key": item["review_key"],
                             "sequence_id": item["review_sequence_id"],
                             "judgment": "REJECT", "findings": findings,
                             "history": [
            dict(entry, findings=_review_findings(plan,
                                                  entry["sequence_id"]))
            for entry in review_history(plan, nodes, node)
            if entry["sequence_id"] != item["review_sequence_id"]]}
        out.append(outcome)
    return out


def _unaccepted_candidates(plan, ro, nodes):
    """The verified, unpublished changes their review before publication
    rejected, or did not examine (D-TF-101): their node ids."""
    return {o["node_id"] for o in _rejected_outcomes(plan, nodes, ro)
            + _uncovered_reviews(plan, nodes, ro)
            if _candidate_waits(plan, ro, o)}


def _no_command_outcomes(plan, ro, nodes, store):
    """O16 (DEC-41): a completed unit whose accepted attempt's session had
    every command it tried refused at the gate. Its cause needs
    engineering: the Engineer diagnoses it (``problems``)."""
    from .closure import no_command_units
    from .facts import commands_words
    out = []
    for item in no_command_units(plan, ro, store, nodes):
        outcome = _outcome(
            item["node"], "O16",
            "every command its session tried was refused at the gate: %s"
            % commands_words(item["commands"]),
            permits=(RETRY_UNIT, REVISE_UNIT, RETIRE_UNIT),
            sequence_id=item["sequence_id"])
        outcome["attempt_id"] = item["attempt_id"]
        out.append(outcome)
    return out


def derive_outcomes(plan, ro, nodes, store=None, waits=None):
    """Every unit of one run that cannot move on its own, in node order
    (DEC-15, I-15). ``waits``: the Taskforce's staffing answer (O17)."""
    nodes = list(nodes)
    found = {}
    for node in nodes:
        outcome = unit_outcome(plan, ro, node, store, waits=waits)
        if outcome is not None:
            found[node["node_id"]] = outcome
    by_id = {n["node_id"]: n for n in nodes}
    for node in nodes:
        if node["node_id"] in found or \
                node.get("realization_kind") != "TASK_CONTRACT" or \
                node.get("status") in ("COMPLETED", "CANCELLED"):
            continue
        binding = plan.authority_binding_for_node(node["node_id"])
        seq = _sequence(ro, (binding or {}).get("sequence_id"))
        if seq is None or seq["state"] != "BLOCKED":
            continue
        for edge in live_edges(plan, node["node_id"], "inbound"):
            source = by_id.get(edge["source_node_id"]) or \
                plan.orchestration_node(edge["source_node_id"]) or {}
            stuck = found.get(edge["source_node_id"])
            if stuck is not None and stuck["outcome"] in STUCK_KINDS:
                found[node["node_id"]] = _outcome(
                    node, "O11", "it waits on %s, which is %s" % (
                        source.get("node_key"), stuck["label"]),
                    since=seq.get("updated_utc"),
                    sequence_id=seq["sequence_id"])
                break
    # B21: a completed unit can still need a decision. Its engineering
    # cause first (O16), then its review's rejection (O15), then a review
    # that examined nothing or stated no judgment (O12).
    for outcome in _no_command_outcomes(plan, ro, nodes, store):
        found.setdefault(outcome["node_id"], outcome)
    for outcome in _rejected_outcomes(plan, nodes, ro) + \
            _uncovered_reviews(plan, nodes, ro):
        # D-TF-101: a verified candidate its review did not accept waits for
        # a decision, not for a permit.
        if (found.get(outcome["node_id"]) or {}).get("outcome") == "O19":
            del found[outcome["node_id"]]
        found.setdefault(outcome["node_id"], outcome)
    return [found[n["node_id"]] for n in nodes if n["node_id"] in found]


def _problem_key(outcome):
    problem = outcome.get("problem") or {}
    if not problem:
        return ""
    return "%s:%s" % (problem.get("problem_id"), problem.get("state"))


def digest_entries(outcomes):
    """The outcomes that permit a decision, as kind, reason and the state
    of their engineering problem only: what enters the Delegator's input
    digest (I-16). A problem's change of state asks it once (DEC-33). A
    unit waiting at the publication boundary (O19) permits nothing, yet
    enters too, so the Delegator is shown it once (D-TF-92); its reason
    names no clock reading, so a replay of the same state asks nobody."""
    return sorted((o["node_id"], o["outcome"], o["reason"],
                   tuple(o["permits"]), _problem_key(o))
                  for o in outcomes if o["permits"] or
                  o.get("resolution_class") == AUTHORITY_RESOLUTION)


def refusal(cls, node, outcome, repairs_headroom=None,
            budget=REPAIRS_BUDGET):
    """Why the Delegator's ``cls`` decision on ``node`` is refused, or None
    when it may be applied (DEC-16, DEC-19). ``repairs_headroom`` is what
    the limiting budget has left: the objective's repairs, or for a research
    unit its stream's research attempts (``budget``, C39)."""
    key = node.get("node_key") or node["node_id"]
    if outcome is None:
        return ("%s is not stuck: no outcome of it permits %s"
                % (key, cls))
    if cls not in outcome["permits"]:
        why = "%s is %s (%s)" % (key, outcome["label"], outcome["reason"])
        problem = outcome.get("problem")
        if problem:
            why += "; engineering problem %s: %s" % (
                problem["problem_id"], problem["words"])
        if outcome["permits"]:
            why += "; it permits %s" % ", ".join(outcome["permits"])
        if outcome.get("resolution_class") == AUTHORITY_RESOLUTION:
            # O19: the unit stays bound to its verified candidate until
            # authority resolves the boundary; no decision moves it.
            why += ("; it takes no decision: it waits for a %s, and the"
                    " same verified candidate is published once one is"
                    " granted" % outcome.get("authority_requirement"))
        return "%s does not permit %s" % (why, cls)
    if cls in REPAIR_CLASSES and repairs_headroom is not None and \
            repairs_headroom <= 0:
        # DEC-35: no grant is awaited; the limit was set before the run.
        if budget == RESEARCH_ATTEMPTS_BUDGET:
            return ("the research budget allows this stream no further"
                    " attempt at its question: %s is refused for the rest"
                    " of the run" % cls)
        return ("the objective's repairs budget is spent: %s is refused"
                " for the rest of the run" % cls)
    return None


# ------------------------------------------------------------- the effects

def decision_identity(cls, node, outcome, decision, status, note=None):
    core = {"class": cls, "node": node["node_id"],
            "outcome": (outcome or {}).get("outcome"),
            "sequence": (outcome or {}).get("sequence_id"),
            "reason": (outcome or {}).get("reason"),
            "description": decision.get("description")
            if cls == REVISE_UNIT else None,
            "status": status}
    if status != "APPLIED":
        core["refusal"] = note
    return "prop:" + canonical_json_digest(core)


def record_unit_decision(plan, cur, cls, node, run, outcome, decision,
                         status, now, note=None, effect=None,
                         proposal_id=None):
    """One Delegator unit decision as a durable proposal row (APPLIED or
    REJECTED, with the refusal's reason, and what applying it did).
    Returns its id; recording the same decision twice records it once."""
    proposal_id = proposal_id or decision_identity(
        cls, node, outcome, decision, status, note)
    body = {"class": cls,
            "node_id": node["node_id"],
            "node_key": node.get("node_key"),
            "orchestration_id": run["orchestration_id"],
            "objective_id": run["objective_id"],
            "outcome": (outcome or {}).get("outcome"),
            "reason": (outcome or {}).get("reason"),
            "sequence_id": (outcome or {}).get("sequence_id"),
            "rationale": decision.get("rationale") or "",
            "decision": {k: decision[k] for k in (
                "description", "capability", "organizational_role")
                if decision.get(k)}}
    if effect:
        body["effect"] = effect
    cur.execute(
        "INSERT OR IGNORE INTO proposals (proposal_id, cycle_id, class,"
        " objective_id, status, rationale, body, snapshot_entries,"
        " snapshot_head, created_utc, decided_utc, sequence_id, note,"
        " origin_kind, origin_id) VALUES (?, ?, ?, ?, ?, ?, ?, 0, NULL,"
        " ?, ?, ?, ?, 'ORCHESTRATION_NODE', ?)",
        (proposal_id, plan.orchestration_sentinel_cycle(), cls,
         run["objective_id"], status, body["rationale"] or cls,
         json.dumps(body, sort_keys=True), now, now,
         body["sequence_id"], note, node["node_id"]))
    return proposal_id


def _replace_binding(plan, cur, node, status, now):
    """The node's current binding becomes ``status`` (FAILED for a unit the
    plan replaces or retires, SUPERSEDED for a dependent re-bound to a new
    record). A COMPLETED binding stays as it is: that contract finished.
    Returns the replaced binding, or None when there was none to replace."""
    binding = plan.authority_binding_for_node(node["node_id"])
    if binding is None or binding.get("status") == "COMPLETED":
        return None
    plan.update_authority_binding(cur, binding["binding_id"], status=status,
                                  superseded_utc=now)
    return binding


def _reviews_unit(plan, review, edge):
    """Whether ``review`` is a review OF the edge's source: its REVIEW_OF
    edge, else (a reviewer with no REVIEW_OF edge) its first inbound edge,
    as admission binds it (driver._reviewed_edge)."""
    if not _is_review(review):
        return False
    if edge.get("dependency_kind") == "REVIEW_OF":
        return True
    inbound = plan.edges_for_node(review["node_id"], "inbound")
    if any(e.get("dependency_kind") == "REVIEW_OF" for e in inbound):
        return False
    return bool(inbound) and inbound[0]["edge_id"] == edge["edge_id"]


def rebind_dependents(plan, ro, cur, node_id, now, seen=None):
    """DEC-18: every dependent admitted against a record the plan just
    replaced. It has not started (BLOCKED, or READY with no attempt: a
    review before publication waits that way, D-TF-101), so its binding
    becomes SUPERSEDED and its node PENDING, to be admitted again against
    the new record. Transitive. Returns the re-bound node keys."""
    seen = set() if seen is None else seen
    out = []
    for edge in live_edges(plan, node_id, "outbound"):
        target = plan.orchestration_node(edge["target_node_id"])
        if target is None or target["node_id"] in seen or \
                target.get("status") in ("COMPLETED", "CANCELLED"):
            continue
        seen.add(target["node_id"])
        binding = plan.authority_binding_for_node(target["node_id"])
        if binding is None:
            continue
        seq = _sequence(ro, binding.get("sequence_id"))
        if seq is None or not (
                seq["state"] in ("BLOCKED", "DECLARED") or (
                    seq["state"] == "READY"
                    and not _attempts(ro, seq["sequence_id"]))):
            continue
        plan.update_authority_binding(cur, binding["binding_id"],
                                      status="SUPERSEDED",
                                      superseded_utc=now)
        plan.update_node_status(cur, target["node_id"], "PENDING")
        out.append(target.get("node_key"))
        out.extend(rebind_dependents(plan, ro, cur, target["node_id"], now,
                                     seen))
    return out


def rerun_consumers(plan, ro, cur, node_id, now, seen=None):
    """B21 (DEC-25, DEC-41): everything that used a completed unit's
    replaced result runs again with its new one, transitively: a review of
    it is re-bound to the new record (§14), a COMPLETED consumer's binding
    becomes SUPERSEDED, and one not yet started is re-bound as DEC-18 does.
    Each goes back to PENDING, to be admitted against the new record. A
    consumer still running is named, never stopped. Returns (re-run keys,
    running keys)."""
    seen = set() if seen is None else seen
    rerun, running = [], []
    for edge in live_edges(plan, node_id, "outbound"):
        target = plan.orchestration_node(edge["target_node_id"])
        if target is None or target["node_id"] in seen or \
                target.get("status") == "CANCELLED":
            continue
        seen.add(target["node_id"])
        binding = plan.authority_binding_for_node(target["node_id"])
        if binding is None:
            continue  # not admitted yet: it binds the new record
        if binding.get("status") != "COMPLETED":
            seq = _sequence(ro, binding.get("sequence_id"))
            # Not started: still BLOCKED or DECLARED, or released with no
            # attempt yet (the Taskforce staffs no replaced sequence).
            started = seq is None or not (
                seq["state"] in ("BLOCKED", "DECLARED") or (
                    seq["state"] == "READY"
                    and not _attempts(ro, seq["sequence_id"])))
            if started:
                running.append(target.get("node_key"))
                continue
        plan.update_authority_binding(cur, binding["binding_id"],
                                      status="SUPERSEDED",
                                      superseded_utc=now)
        plan.update_node_status(cur, target["node_id"], "PENDING")
        rerun.append(target.get("node_key"))
        more, also = rerun_consumers(plan, ro, cur, target["node_id"], now,
                                     seen)
        rerun.extend(more)
        running.extend(also)
    return rerun, running


def _rerun_completed(plan, ro, cur, node, outcome, now):
    """A COMPLETED unit runs again (O15, O16): authority keeps its accepted
    sequence (t-s14); the plan's binding becomes SUPERSEDED and the node
    PENDING, so admission files a new sequence of the same contract
    (INV-54); everything that used its result runs again with it."""
    binding = plan.authority_binding_for_node(node["node_id"])
    if binding is not None:
        plan.update_authority_binding(cur, binding["binding_id"],
                                      status="SUPERSEDED", superseded_utc=now)
    plan.update_node_status(cur, node["node_id"], "PENDING")
    rerun, running = rerun_consumers(plan, ro, cur, node["node_id"], now)
    effect = {"mode": "rerun_completed",
              "replaced_sequence": (binding or {}).get("sequence_id")
              or outcome.get("sequence_id"),
              "rerun": rerun}
    if running:
        effect["running_on_replaced"] = running
    return effect


def retry_unit(plan, ro, cur, node, outcome, decision_id, now):
    """DEC-17. O4: the AUTHORIZED seat for the same sequence's next attempt.
    O5, O7, O18: the binding FAILED and the node PENDING, so admission files
    a new sequence of the same contract; its BLOCKED dependents re-bound
    (O18's stranded sequence stays EXECUTING, inert, and is no longer in
    flight). O15, O16: the completed unit runs again
    (``_rerun_completed``); O20 does too, with the reviews its refused
    candidate had."""
    from . import query
    sequence_id = outcome.get("sequence_id")
    if outcome["outcome"] in RERUN_WITH_CONSUMERS:
        return _rerun_completed(plan, ro, cur, node, outcome, now)
    if outcome["outcome"] == "O4":
        work = query.work_requirement(plan, sequence_id) or {}
        seat_id = "st_" + canonical_json_digest(
            {"proposal": decision_id})[:32]
        cur.execute(
            "INSERT OR IGNORE INTO seats (seat_id, sequence_id, role,"
            " capability, provider, cycle_id, authorized_by_proposal,"
            " status, created_utc, updated_utc) VALUES (?, ?, ?, ?,"
            " 'unassigned', ?, ?, 'AUTHORIZED', ?, ?)",
            (seat_id, sequence_id, work.get("role") or "",
             node.get("capability") or work.get("capability") or "",
             plan.orchestration_sentinel_cycle(), decision_id, now, now))
        return {"mode": "same_sequence", "seat_id": seat_id,
                "sequence_id": sequence_id}
    _replace_binding(plan, cur, node, "FAILED", now)
    plan.update_node_status(cur, node["node_id"], "PENDING")
    rebound = rebind_dependents(plan, ro, cur, node["node_id"], now)
    effect = {"mode": "new_sequence", "replaced_sequence": sequence_id,
              "rebound": rebound}
    if outcome["outcome"] == "O8":
        # DEC-37: never again with the specialist whose session failed
        # integrity; the Taskforce staffs the re-run independently of it.
        from .problems import specialists_of
        effect["exclude_specialists"] = specialists_of(plan, sequence_id)
    return effect


LEDGER_HEADING = "## Every correction the rejecting reviews asked for"


def _sha256(text):
    return "sha256:" + hashlib.sha256(
        (text or "").encode("utf-8")).hexdigest()


def correction_ledger(plan, node):
    """C8 (D-TF-74): the complete applicable correction set of ``node``:
    every finding of every examined review of it that judged REJECT,
    across every binding its review units have had, oldest review first
    and each review's findings in admission order, each with the review
    that raised it. Deterministic: the same records give the same ledger.
    A finding appears once."""
    from .closure import review_history
    nodes = plan.orchestration_nodes(node["orchestration_id"])
    ledger, seen = [], set()
    for review in review_history(plan, nodes, node):
        if review["judgment"] != "REJECT":
            continue
        for row in plan.conn.execute(
                "SELECT * FROM findings WHERE sequence_id = ?"
                " ORDER BY admitted_utc, finding_id",
                (review["sequence_id"],)).fetchall():
            row = dict(row)
            if row["finding_id"] in seen:
                continue
            seen.add(row["finding_id"])
            ledger.append({
                "finding_id": row["finding_id"],
                "review_key": review["node_key"],
                "review_binding": review["binding_ordinal"],
                "review_sequence_id": review["sequence_id"],
                "finding_class": row["finding_class"],
                "significance": row["significance"],
                "statement": (row.get("statement") or "").strip(),
                "follow_up": (row.get("suggested_follow_up") or "").strip()})
    return ledger


def render_ledger(ledger):
    """The ledger as the instruction states it: one numbered line per
    finding, naming its review and binding."""
    lines = [LEDGER_HEADING + " (generated by Autobot from the review"
             " records: complete, oldest review first; each names the"
             " review that raised it)", ""]
    for n, c in enumerate(ledger, 1):
        lines.append("%d. [%s, binding %s, %s] (%s, %s) %s%s" % (
            n, c["review_key"], c["review_binding"], c["finding_id"],
            c["finding_class"], c["significance"], c["statement"],
            (" Follow-up: " + c["follow_up"]) if c["follow_up"] else ""))
    return "\n".join(lines)


def ledger_provenance(ledger, delegator_text, instruction):
    """What the REVISE_UNIT effect records of the ledger it applied."""
    entries = [{"finding_id": c["finding_id"],
                "review_binding": c["review_binding"],
                "review_sequence_id": c["review_sequence_id"],
                "statement_sha256": _sha256(c["statement"])}
               for c in ledger]
    return {"corrections": entries,
            "corrections_sha256": "sha256:" + canonical_json_digest(entries),
            "delegator_description_sha256": _sha256(delegator_text),
            "instruction_sha256": _sha256(instruction)}


def revise_unit(plan, ro, cur, node, outcome, decision, now):
    """DEC-16, DEC-17: a new instruction for the same unit. The node keeps
    its key and edges; its new instruction is a new engineering request,
    and once READY it is admitted as the unit's next binding. The
    instruction is the Delegator's words followed by the correction ledger
    (C8, D-TF-74), and the effect records the ledger's provenance."""
    words = decision["description"].strip()
    ledger = correction_ledger(plan, node)
    instruction = words + ("\n\n" + render_ledger(ledger) if ledger else "")
    # C48: what the operator declined, and why, follows.
    refusals = operator_refusals(plan, node)
    if refusals:
        instruction += "\n\n" + render_refusals(refusals)
    plan.update_node_dimension(cur, node["node_id"], "description",
                               instruction)
    for field in ("capability", "organizational_role"):
        if decision.get(field):
            plan.update_node_dimension(cur, node["node_id"], field,
                                       decision[field])
    provenance = ledger_provenance(ledger, words, instruction)
    if refusals:
        provenance["operator_refusals"] = [
            {"sequence_id": r.get("sequence_id"),
             "attempt_id": r.get("attempt_id"),
             "candidate_commit": r.get("candidate_commit"),
             "words_sha256": _sha256(r.get("words")),
             "reason_sha256": _sha256(r.get("reason"))} for r in refusals]
    if (outcome or {}).get("outcome") in RERUN_WITH_CONSUMERS:
        effect = _rerun_completed(plan, ro, cur, node, outcome, now)
        effect["mode"] = "revised"
        effect["corrections"] = provenance
        return effect
    replaced = _replace_binding(plan, cur, node, "FAILED", now)
    plan.update_node_status(cur, node["node_id"], "PENDING")
    rebound = rebind_dependents(plan, ro, cur, node["node_id"], now) \
        if replaced is not None else []
    return {"mode": "revised",
            "replaced_sequence": (replaced or {}).get("sequence_id"),
            "rebound": rebound, "corrections": provenance}


def retire_unit(plan, ro, cur, node, now, seen=None):
    """DEC-16, DEC-18: give the unit up. The node becomes CANCELLED and its
    pending outbound edges with it; a review of it is retired with it; every
    other dependent that was admitted is re-bound (its engineering request
    now covers the retired input, so the Engineer re-assesses it)."""
    seen = set() if seen is None else seen
    seen.add(node["node_id"])
    _replace_binding(plan, cur, node, "FAILED", now)
    plan.update_node_status(cur, node["node_id"], "CANCELLED")
    # PROP-36: the unit's declared parts are retired with it.
    from .parts import retire as retire_parts
    retire_parts(cur, node["node_id"], now)
    retired_with = []
    reassessed = []
    for edge in plan.edges_for_node(node["node_id"], "outbound"):
        if edge.get("status") == "PENDING":
            cur.execute("UPDATE orchestration_edges SET status = 'CANCELLED'"
                        " WHERE edge_id = ? AND status = 'PENDING'",
                        (edge["edge_id"],))
        target = plan.orchestration_node(edge["target_node_id"])
        if target is None or target["node_id"] in seen or \
                target.get("status") in ("COMPLETED", "CANCELLED"):
            continue
        if _reviews_unit(plan, target, edge):
            retire_unit(plan, ro, cur, target, now, seen)
            retired_with.append(target.get("node_key"))
            continue
        binding = plan.authority_binding_for_node(target["node_id"])
        if binding is not None:
            seq = _sequence(ro, binding.get("sequence_id"))
            if seq is not None and seq["state"] in ("BLOCKED", "DECLARED"):
                plan.update_authority_binding(
                    cur, binding["binding_id"], status="SUPERSEDED",
                    superseded_utc=now)
                plan.update_node_status(cur, target["node_id"], "PENDING")
        reassessed.append(target.get("node_key"))
    return {"mode": "retired", "retired_with": retired_with,
            "reassessed": reassessed}


# ------------------------------------------------------------- completions

def retired_units(plan, orchestration_id):
    """DEC-27: the units a run gave up, with the reason the Delegator
    stated, in order. Units retired with a reviewed unit name it."""
    out = []
    for entry in unit_decisions(plan, orchestration_id=orchestration_id,
                                classes=(RETIRE_UNIT,)):
        body = entry["body"]
        out.append({"node_key": body.get("node_key"),
                    "node_id": body.get("node_id"),
                    "reason": body.get("rationale") or "",
                    "outcome": body.get("outcome"),
                    "decided_utc": entry.get("decided_utc")})
        for key in (body.get("effect") or {}).get("retired_with") or []:
            out.append({"node_key": key, "node_id": None,
                        "reason": "retired with %s, the unit it reviews"
                                  % body.get("node_key"),
                        "outcome": None,
                        "decided_utc": entry.get("decided_utc")})
    return out


def left_in_ledger(plan, ro, nodes):
    """DEC-28: the sequences a run's units replaced or retired that the
    ledger still holds outside a terminal state (HALTED, BLOCKED, READY…):
    inert, named in the completion until you close them (OPEN-12)."""
    out = []
    for node in nodes:
        for row in plan.conn.execute(
                "SELECT * FROM orchestration_authority_bindings"
                " WHERE node_id = ? AND status IN ('FAILED','SUPERSEDED')"
                " ORDER BY binding_ordinal", (node["node_id"],)).fetchall():
            seq = _sequence(ro, row["sequence_id"])
            if seq is None or seq["state"] in AUTHORITY_TERMINAL:
                continue
            out.append({"node_key": node.get("node_key"),
                        "sequence_id": seq["sequence_id"],
                        "state": seq["state"],
                        "binding": row["status"]})
    return out
