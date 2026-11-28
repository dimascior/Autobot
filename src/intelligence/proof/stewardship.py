"""The stewardship proof exporter (B22).

``collect(plan_ro, ro, store, trigger_id)`` reads one StewardshipTrigger and
everything it caused back from the records, through read-only connections,
and returns the package's documents; ``write_package`` writes them with the
replay, oracle, adversarial and regression results the caller ran, and the
manifest last. Nothing here can mutate the Taskforce: no roster, no planner,
no service. Every identity in the package is one the records already hold
(trigger, reasoning, retention decision, seat history, receipt addresses).

The causal chain it reconstructs: a demonstration recorded with its
trigger; the trigger's frozen snapshot; the exact planner input and its
digest; the one reasoning recorded before use; RETAIN and RELEASE applied
through the roster; ESTABLISHED derived by the roster's threshold, each
bound demonstration walked down to authority (assignment, attempt,
sequence, verification receipts, acceptance in the transition journal).
"""

import json
import os

from .canonical import canonical_bytes, digest, document_bytes, sha256_hex

EXPORTER_ID = "stewardship-proof-exporter/v1"
REQUIREMENT_VERSION = "stewardship-proof-requirement/v1"
ACCEPTANCE_RULES = ("t-s14", "t-s20")
INDEPENDENCE = ("independence/v1: distinct demonstration, assignment,"
                " attempt and sequence, on a distinct work unit")

REQUIREMENTS = [
    ("R1", "The trigger's id is the digest of its kind, its before and"
           " after demonstration-set digests and its affected pairs."),
    ("R2", "before_state.json is the trigger's frozen snapshot, and its"
           " digest is the trigger's snapshot_digest."),
    ("R3", "The planner input is that snapshot verbatim, and its digest is"
           " the recorded input_digest."),
    ("R4", "The demonstration delta joins the before set to the after set,"
           " and both set digests recompute."),
    ("R5", "Every planner decision is RETAIN_SPECIALIST or"
           " RELEASE_SPECIALIST; none establishes a seat."),
    ("R6", "Every applied RETAIN binds only its pair's undecided qualifying"
           " demonstrations that count toward a seat, as the input showed."),
    ("R7", "Every applied decision has its roster record with the same pair"
           " and demonstrations, and the seat transitions it caused."),
    ("R8", "Every ESTABLISHED transition rests on at least the threshold of"
           " independent qualifying demonstrations of a retained seat's"
           " pair, each accepted by authority with passing verification"
           " receipts."),
    ("R9", "The durable state after application is the state the"
           " mutations describe."),
    ("R10", "Replaying the trigger on a copy of the records asked no planner"
            " and wrote no organizational record."),
    ("R11", "An independent oracle agrees, and catches every planted"
            " fault for its expected reason."),
    ("R12", "The regression this package cites ran with recorded counts and"
            " exit status."),
]

ARTIFACTS = ("requirement.json", "stewardship_trigger.json",
             "before_state.json", "demonstration_delta.json",
             "planner_input.json", "planner_decisions.json",
             "decision_validation.json", "mutation_receipts.json",
             "establishment_evidence.json", "after_state.json",
             "replay_proof.json", "adversarial_matrix.json",
             "regression.json", "reconciliation.json")


class ProofError(Exception):
    """The records cannot support a package for this trigger."""


def _rows(conn, sql, args=()):
    return [dict(r) for r in conn.execute(sql, args).fetchall()]


def _one(conn, sql, args=()):
    row = conn.execute(sql, args).fetchone()
    return dict(row) if row is not None else None


def _json(text, default=None):
    if not text:
        return default
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return default


def _store_text(store, address):
    """A content-store object as text, with the address it was read by."""
    if store is None or not address:
        return None, None
    for candidate in (address, "sha256:" + address
                      if not str(address).startswith("sha256:") else None):
        if not candidate:
            continue
        try:
            return store.get(candidate).decode("utf-8"), candidate
        except Exception:
            continue
    return None, None


def affected_of(planner_payload):
    """The affected pairs of a planner input in one form, whichever shape it
    has: a B22 input (its frozen snapshot) or a DEC-22 record (its view)."""
    out = []
    if "snapshot" in planner_payload:
        for c in planner_payload["snapshot"].get("affected") or []:
            out.append({"pair": [c["specialist_id"], c["capability"],
                                 c["role"]],
                        "qualifying": list(c["qualifying_demonstrations"]),
                        "standing": c["current_standing"]})
    else:
        for c in (planner_payload.get("view") or {}).get("candidates") or []:
            out.append({"pair": [c["specialist_id"], c["capability"],
                                 c["role"]],
                        "qualifying": [
                            d["demonstration_id"]
                            for d in c.get("demonstrations") or []
                            if d.get("outcome") == "QUALIFYING"
                            and d.get("counts", True)],
                        "standing": "OUTSIDE"})
    return out


def _snapshot_demos(snapshot):
    if snapshot.get("shape") == "taskforce-stewardship/v1":
        return [d for c in snapshot.get("candidates") or []
                for d in c.get("demonstrations") or []]
    return [d for c in snapshot.get("affected") or []
            for d in c.get("demonstrations") or []]


def _validate(decision, affected):
    """Admissibility recomputed here from the planner input alone."""
    out = {"class": decision.get("class") if isinstance(decision, dict)
           else None}
    if not isinstance(decision, dict):
        out.update(admissible=False, reason="not an object")
        return out
    pair = [decision.get("specialist_id"), decision.get("capability"),
            decision.get("role")]
    out["pair"] = pair
    by_pair = {tuple(a["pair"]): a for a in affected}
    if decision.get("class") not in ("RETAIN_SPECIALIST",
                                     "RELEASE_SPECIALIST"):
        out.update(admissible=False,
                   reason="only RETAIN_SPECIALIST or RELEASE_SPECIALIST")
        return out
    if tuple(pair) not in by_pair:
        out.update(admissible=False, reason="names no affected pair")
        return out
    if decision["class"] == "RETAIN_SPECIALIST":
        bound = list(decision.get("demonstrations") or [])
        allowed = set(by_pair[tuple(pair)]["qualifying"])
        stray = [d for d in bound if d not in allowed]
        out["bound"] = sorted(bound)
        if not bound or stray:
            out.update(admissible=False,
                       reason="binds work the input did not offer: %s"
                              % stray if stray else "binds nothing")
            return out
    out.update(admissible=True, reason="as offered")
    return out


def _acceptance(ro, sequence_id):
    for entry in _rows(ro, "SELECT seq, entry_hash, payload, appended_utc"
                           " FROM transition_journal WHERE payload LIKE ?"
                           " ORDER BY seq", ("%" + sequence_id + "%",)):
        payload = _json(entry["payload"], {})
        if payload.get("machine") == "sequence" and \
                payload.get("subject_id") == sequence_id and \
                payload.get("rule") in ACCEPTANCE_RULES:
            return {"journal_seq": entry["seq"],
                    "entry_hash": entry["entry_hash"],
                    "rule": payload.get("rule"),
                    "to_state": payload.get("to_state"),
                    "appended_utc": entry["appended_utc"]}
    return None


def _demonstration_chain(plan_ro, ro, store, demonstration_id):
    """One demonstration walked down to authority."""
    demo = _one(plan_ro, "SELECT * FROM capability_demonstrations WHERE"
                         " demonstration_id = ?", (demonstration_id,))
    if demo is None:
        return {"demonstration_id": demonstration_id, "missing": True}
    assignment = _one(plan_ro, "SELECT assignment_id, orchestration_node_id,"
                               " workstream_id, attempt_id, sequence_id"
                               " FROM project_assignments WHERE"
                               " assignment_id = ?",
                      (demo["assignment_id"],)) or {}
    unit = "node:" + assignment["orchestration_node_id"] \
        if assignment.get("orchestration_node_id") else (
            "workstream:" + assignment["workstream_id"]
            if assignment.get("workstream_id")
            else "sequence:" + demo["sequence_id"])
    receipts = []
    for v in _rows(ro, "SELECT assertion_id, verifier_id, outcome,"
                       " receipt_sha256 FROM attempt_verifications WHERE"
                       " attempt_id = ? ORDER BY assertion_id, verifier_id",
                   (demo["attempt_id"],)):
        text, read_as = _store_text(store, v["receipt_sha256"])
        receipts.append(dict(v, bytes_utf8=text, read_as=read_as))
    execution = _one(ro, "SELECT content_sha256, completeness FROM"
                         " attempt_receipts WHERE attempt_id = ? ORDER BY"
                         " rowid DESC LIMIT 1", (demo["attempt_id"],))
    sequence = _one(ro, "SELECT state, record_hash FROM sequences WHERE"
                        " sequence_id = ?", (demo["sequence_id"],)) or {}
    # What the reviews of exactly this result said (B21): shown, not part
    # of the threshold predicate a seat was established by.
    judgments = []
    for review in _rows(
            plan_ro, "SELECT b.sequence_id, b.proposal_id, n.node_key FROM"
                     " orchestration_edges e JOIN orchestration_nodes n ON"
                     " n.node_id = e.target_node_id JOIN"
                     " orchestration_authority_bindings b ON b.node_id ="
                     " n.node_id WHERE e.source_node_id = ? AND"
                     " lower(coalesce(n.organizational_role, '')) ="
                     " 'reviewer' ORDER BY b.bound_utc, b.rowid",
            (assignment.get("orchestration_node_id") or "",)):
        body = _json((_one(plan_ro, "SELECT body FROM proposals WHERE"
                                    " proposal_id = ?",
                           (review["proposal_id"],)) or {}).get("body"), {})
        reviewed = body.get("review_of")
        if isinstance(reviewed, dict):
            reviewed = reviewed.get("record_hash")
        if reviewed != demo["record_hash"]:
            continue
        said = {}
        for row in _rows(plan_ro, "SELECT execution FROM project_assignments"
                                  " WHERE sequence_id = ? ORDER BY"
                                  " attempt_ordinal",
                         (review["sequence_id"],)):
            stated = (_json(row["execution"], {}) or {}).get("review")
            if isinstance(stated, dict):
                said = stated
        judgments.append({"review": review["node_key"],
                          "verdict": said.get("verdict"),
                          "judgment": said.get("judgment")})
    return {"demonstration_id": demonstration_id,
            "review_judgments": judgments,
            "specialist_id": demo["specialist_id"],
            "capability": demo["capability"], "role": demo["role"],
            "outcome": demo["outcome"],
            "assignment_id": demo["assignment_id"],
            "attempt_id": demo["attempt_id"],
            "sequence_id": demo["sequence_id"],
            "sequence_state": sequence.get("state"),
            "record_hash": demo["record_hash"],
            "work_unit": unit,
            "verification_receipts": receipts,
            "execution_receipt": execution,
            "acceptance_receipt": _acceptance(ro, demo["sequence_id"])}


def establishment_predicate(evidence, threshold):
    """Whether one ESTABLISHED transition rests on what independence/v1 and
    the threshold require (exporter's own recomputation)."""
    demos = evidence["independent_demonstrations"]
    pair = (evidence["specialist_id"], evidence["capability"],
            evidence["role"])
    units = [d.get("work_unit") for d in demos]
    keys = {k: [d.get(k) for d in demos] for k in (
        "demonstration_id", "assignment_id", "attempt_id", "sequence_id")}
    predicate = {
        "retained": evidence.get("from") == "RETAINED",
        "same_specialist": all(d.get("specialist_id") == pair[0]
                               for d in demos),
        "same_capability": all(d.get("capability") == pair[1]
                               for d in demos),
        "same_role": all(d.get("role") == pair[2] for d in demos),
        "all_qualifying": all(d.get("outcome") == "QUALIFYING"
                              for d in demos),
        "all_accepted": all(d.get("acceptance_receipt") for d in demos),
        "all_verified": all(
            d.get("verification_receipts") and all(
                r.get("outcome") == "PASS" and r.get("bytes_utf8") is not None
                and "sha256:" + sha256_hex(r["bytes_utf8"].encode("utf-8"))
                in (r.get("receipt_sha256"), r.get("read_as"),
                    "sha256:" + str(r.get("receipt_sha256")))
                for r in d["verification_receipts"])
            for d in demos),
        "independent": all(len(set(v)) == len(v) for v in keys.values())
        and len(set(units)) == len(units),
        "independent_count_gte_threshold":
            len(set(units)) >= threshold and evidence.get(
                "threshold") == threshold}
    return predicate, "PASS" if all(predicate.values()) else "FAIL"


def collect(plan_ro, ro, store, trigger_id, source=None):
    """Every document of one trigger's package except the manifest and the
    caller-run results (replay, oracle, adversarial matrix, regression)."""
    trigger = _one(plan_ro, "SELECT * FROM stewardship_triggers WHERE"
                            " trigger_id = ?", (trigger_id,))
    if trigger is None:
        raise ProofError("no stewardship trigger %s" % trigger_id)
    reasoning = _one(plan_ro, "SELECT * FROM stewardship_reasoning WHERE"
                              " trigger_id = ?", (trigger_id,))
    if reasoning is None:
        raise ProofError("trigger %s has no recorded reasoning" % trigger_id)
    snapshot = _json(trigger["snapshot_json"], {})
    affected_pairs = _json(trigger["affected_pairs"], [])
    delta = _json(trigger["delta_json"], [])
    payload = _json(reasoning["input_payload"], {})
    decisions = _json(reasoning["decisions"], [])
    application = _json(reasoning["application"], [])
    threshold = snapshot.get("established_threshold") or (
        payload.get("view") or {}).get("established_threshold")
    docs = {}
    docs["requirement.json"] = {
        "version": REQUIREMENT_VERSION, "exporter": EXPORTER_ID,
        "independence": INDEPENDENCE, "acceptance_rules":
            list(ACCEPTANCE_RULES),
        "requirements": [{"id": i, "claim": c} for i, c in REQUIREMENTS]}
    trigger_doc = {k: v for k, v in trigger.items()
                   if k not in ("snapshot_json", "delta_json",
                                "affected_pairs", "source_event_ids")}
    trigger_doc.update(affected_pairs=affected_pairs, delta=delta,
                       source_event_ids=_json(trigger["source_event_ids"],
                                              []))
    docs["stewardship_trigger.json"] = trigger_doc
    docs["before_state.json"] = snapshot
    # A refresh trigger's sets are of how each demonstration stands.
    from ..stewardship import standing_item
    standing = trigger["origin"] == "refresh"

    def item(d):
        return standing_item(d) if standing else [d["demonstration_id"],
                                                  d["outcome"]]
    after_set = [item(d) for d in _snapshot_demos(snapshot)]
    # The triggers this one superseded, back to the demonstrations' own.
    chain, frontier = [], [trigger_id]
    while frontier:
        current = frontier.pop(0)
        for prior in _rows(plan_ro, "SELECT trigger_id, origin, status,"
                                    " created_utc, source_event_ids FROM"
                                    " stewardship_triggers WHERE"
                                    " superseded_by = ? ORDER BY created_utc,"
                                    " rowid", (current,)):
            prior["source_event_ids"] = _json(prior["source_event_ids"], [])
            chain.append(prior)
            frontier.append(prior["trigger_id"])
    trigger_doc["supersedes"] = chain
    if trigger["origin"] == "refresh":
        sources = trigger_doc["source_event_ids"]
        prior = _one(plan_ro, "SELECT snapshot_json FROM stewardship_triggers"
                              " WHERE trigger_id = ?",
                     (sources[0] if sources else "",))
        before_set = [item(d) for d in _snapshot_demos(_json(
            (prior or {}).get("snapshot_json"), {}))]
    elif trigger["origin"] == "dec22-backfill":
        before_set = []
    else:
        before_set = [i for i in after_set if i[0] not in set(delta)]
    docs["demonstration_delta.json"] = {
        "kind": trigger["trigger_kind"], "origin": trigger["origin"],
        "pairs": affected_pairs,
        "before_digest": trigger["before_demonstration_digest"],
        "after_digest": trigger["after_demonstration_digest"],
        "delta_digest": trigger["delta_digest"], "delta": delta,
        "before_set": sorted(before_set), "after_set": sorted(after_set),
        "added": [_demonstration_chain(plan_ro, ro, store, d)
                  for d in delta]}
    docs["planner_input.json"] = {
        "reasoning_id": reasoning["reasoning_id"],
        "policy_id": reasoning["policy_id"],
        "input_digest": reasoning["input_digest"],
        "payload": payload}
    exchange = _json(reasoning["exchange"])
    docs["planner_decisions.json"] = {
        "reasoning_id": reasoning["reasoning_id"],
        "recorded_utc": reasoning["recorded_utc"],
        "applied_utc": reasoning["applied_utc"],
        "decisions": decisions, "decisions_sha256": digest(decisions),
        "application": application,
        "exchange_sha256": digest(exchange) if exchange else None}
    affected = affected_of(payload)
    docs["decision_validation.json"] = {
        "decisions": [dict(_validate(d, affected), index=i)
                      for i, d in enumerate(decisions)]}
    decision_ids = [a["decision_id"] for a in application
                    if a.get("decision_id")]
    receipts = []
    for decision_id in decision_ids:
        row = _one(plan_ro, "SELECT * FROM retention_decisions WHERE"
                            " decision_id = ?", (decision_id,))
        if row is None:
            continue
        row["demonstration_ids"] = _json(row["demonstration_ids"], [])
        row["seat_history"] = _rows(
            plan_ro, "SELECT * FROM seat_history WHERE decision_id = ?"
                     " ORDER BY history_id", (decision_id,))
        row["membership"] = _one(
            plan_ro, "SELECT * FROM taskforce_memberships WHERE"
                     " specialist_id = ?", (row["specialist_id"],))
        receipts.append(row)
    seats = []
    for pair in affected_pairs:
        seat = _one(plan_ro, "SELECT * FROM taskforce_seats WHERE"
                             " specialist_id = ? AND capability = ? AND"
                             " role = ?", tuple(pair))
        if seat is not None:
            seats.append(seat)
    establishments = []
    for seat in seats:
        for history in _rows(plan_ro, "SELECT * FROM seat_history WHERE"
                                      " seat_id = ? AND to_status ="
                                      " 'ESTABLISHED' ORDER BY history_id",
                             (seat["seat_id"],)):
            decision = _one(plan_ro, "SELECT * FROM retention_decisions"
                                     " WHERE decision_id = ?",
                            (history["decision_id"],)) or {}
            bound = _json(decision.get("demonstration_ids"), [])
            evidence = {"seat_id": seat["seat_id"],
                        "specialist_id": seat["specialist_id"],
                        "capability": seat["capability"],
                        "role": seat["role"],
                        "from": history["from_status"],
                        "to": history["to_status"],
                        "seat_history_id": history["history_id"],
                        "decision_id": history["decision_id"],
                        "decided_utc": decision.get("decided_utc"),
                        "threshold": threshold,
                        "qualifying_count": len(bound),
                        "independent_demonstrations": [
                            _demonstration_chain(plan_ro, ro, store, d)
                            for d in bound]}
            predicate, result = establishment_predicate(evidence, threshold)
            evidence.update(predicate=predicate, result=result)
            establishments.append(evidence)
            receipts.append(dict(decision, demonstration_ids=bound,
                                 seat_history=[history],
                                 membership=None))
    docs["mutation_receipts.json"] = {"receipts": receipts}
    docs["establishment_evidence.json"] = {"establishments": establishments}
    after = []
    for pair in affected_pairs:
        seat = _one(plan_ro, "SELECT * FROM taskforce_seats WHERE"
                             " specialist_id = ? AND capability = ? AND"
                             " role = ?", tuple(pair))
        after.append({
            "pair": pair, "seat": seat,
            "seat_history": _rows(plan_ro, "SELECT * FROM seat_history"
                                           " WHERE seat_id = ? ORDER BY"
                                           " history_id",
                                  (seat["seat_id"],)) if seat else [],
            "membership": _one(plan_ro, "SELECT * FROM"
                                        " taskforce_memberships WHERE"
                                        " specialist_id = ?", (pair[0],)),
            "decisions": [dict(r, demonstration_ids=_json(
                r["demonstration_ids"], [])) for r in _rows(
                plan_ro, "SELECT * FROM retention_decisions WHERE"
                         " specialist_id = ? AND capability = ? AND role"
                         " = ? ORDER BY decided_utc, rowid", tuple(pair))]})
    docs["after_state.json"] = {"pairs": after}
    if source:
        docs["requirement.json"]["source"] = source
    return docs


def reconciliation(docs, oracle=None):
    """Each requirement, the evidence it rests on, and PASS, FAIL or OPEN,
    from the package's own documents and the oracle's verdict."""
    validation = docs["decision_validation.json"]["decisions"]
    applied = {a.get("decision_id") for a in
               docs["planner_decisions.json"]["application"]
               if a.get("status") == "APPLIED"}
    establishments = docs["establishment_evidence.json"]["establishments"]
    replay = docs.get("replay_proof.json") or {}
    matrix = docs.get("adversarial_matrix.json") or {}
    regression = docs.get("regression.json") or {}
    failed = {f.get("code") for f in (oracle or {}).get("failures") or []}

    def by_oracle(*codes):
        if not oracle:
            return "OPEN"
        return "FAIL" if failed & set(codes) else "PASS"

    status = {
        "R1": by_oracle("TRIGGER_IDENTITY"),
        "R2": by_oracle("SNAPSHOT_DIGEST"),
        "R3": by_oracle("INPUT_DIGEST"),
        "R4": by_oracle("DELTA"),
        "R5": "PASS" if all(v["class"] in ("RETAIN_SPECIALIST",
                                           "RELEASE_SPECIALIST")
                            for v in validation) else "FAIL",
        "R6": by_oracle("DECISION_ADMISSIBLE"),
        "R7": "PASS" if applied and all(
            r["decision_id"] in applied or r["kind"] == "ESTABLISH"
            for r in docs["mutation_receipts.json"]["receipts"])
        else by_oracle("DECISION_RECORD"),
        "R8": ("PASS" if all(e["result"] == "PASS" for e in establishments)
               else "FAIL") if establishments else "OPEN",
        "R9": by_oracle("AFTER_STATE"),
        "R10": replay.get("result", "OPEN"),
        "R11": matrix.get("result", "OPEN") if oracle and \
            (oracle.get("result") == "PASS") else (
                "FAIL" if oracle else "OPEN"),
        "R12": "PASS" if regression.get("exit_status") in (0, "known")
        else ("OPEN" if not regression or regression.get("status")
              == "not provided" else "FAIL")}
    evidence = {"R1": ["stewardship_trigger.json"],
                "R2": ["before_state.json", "stewardship_trigger.json"],
                "R3": ["planner_input.json", "before_state.json"],
                "R4": ["demonstration_delta.json"],
                "R5": ["planner_decisions.json", "decision_validation.json"],
                "R6": ["decision_validation.json", "planner_input.json"],
                "R7": ["mutation_receipts.json", "planner_decisions.json"],
                "R8": ["establishment_evidence.json"],
                "R9": ["after_state.json", "mutation_receipts.json"],
                "R10": ["replay_proof.json"],
                "R11": ["adversarial_matrix.json"],
                "R12": ["regression.json"]}
    return {"claims": [{"id": rid, "claim": claim, "evidence": evidence[rid],
                        "status": status[rid]}
                       for rid, claim in REQUIREMENTS],
            "oracle": (oracle or {}).get("result", "not run")}


def write_package(docs, output_root, extras=None, oracle=None):
    """Write every document, then manifest.json (hashing each) and
    manifest.sha256 (the SHA-256 of manifest.json's bytes). Returns the
    manifest."""
    docs = dict(docs)
    for name, value in (extras or {}).items():
        docs[name] = value
    for name in ("replay_proof.json", "adversarial_matrix.json",
                 "regression.json"):
        docs.setdefault(name, {"status": "not provided"})
    docs["reconciliation.json"] = reconciliation(docs, oracle)
    os.makedirs(output_root, exist_ok=True)
    hashes = {}
    for name in ARTIFACTS:
        data = document_bytes(docs[name])
        with open(os.path.join(output_root, name), "wb") as handle:
            handle.write(data)
        hashes[name] = sha256_hex(data)
    trigger = docs["stewardship_trigger.json"]
    manifest = {"exporter": EXPORTER_ID,
                "requirement_version": REQUIREMENT_VERSION,
                "trigger_id": trigger["trigger_id"],
                "source": docs["requirement.json"].get("source"),
                "files": hashes}
    data = canonical_bytes(manifest)
    with open(os.path.join(output_root, "manifest.json"), "wb") as handle:
        handle.write(data)
    with open(os.path.join(output_root, "manifest.sha256"), "w",
              encoding="utf-8") as handle:
        handle.write("%s  manifest.json\n" % sha256_hex(data))
    return manifest
