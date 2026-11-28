"""An independent oracle for stewardship proof packages (B22).

A second implementation, on purpose: it imports nothing of Autobot (no
StewardshipService, no TaskforceRoster, no validation helper, no exporter)
and reads only a package's exported facts. From them it recomputes every
identity and digest, the admissibility of each decision, the roster record
behind each applied one, and the threshold predicate behind each
ESTABLISHED seat, then says PASS, or FAIL with a reason code per failure.

``FAULTS`` plants one fault each into a copy of a package's facts; every
one must make ``verify`` fail for its expected reason (``run_matrix``).

Usage: python verification/stewardship_oracle.py <package directory>
"""

import copy
import hashlib
import json
import os
import sys

ACCEPTANCE_RULES = ("t-s14", "t-s20")
DECISION_CLASSES = ("RETAIN_SPECIALIST", "RELEASE_SPECIALIST")


def _canon(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":")).encode("utf-8")


def _digest(value):
    return hashlib.sha256(_canon(value)).hexdigest()


def load_package(directory):
    docs = {}
    for name in os.listdir(directory):
        if name.endswith(".json"):
            with open(os.path.join(directory, name), "rb") as handle:
                docs[name] = json.loads(handle.read().decode("utf-8"))
    return docs


def verify_manifest(directory):
    """The manifest's own hash, and every file's hash against it."""
    failures = []
    with open(os.path.join(directory, "manifest.json"), "rb") as handle:
        raw = handle.read()
    with open(os.path.join(directory, "manifest.sha256"), "r",
              encoding="utf-8") as handle:
        stated = handle.read().split()[0]
    if hashlib.sha256(raw).hexdigest() != stated:
        failures.append({"code": "MANIFEST_MISMATCH",
                         "detail": "manifest.sha256 is not manifest.json's"})
    manifest = json.loads(raw.decode("utf-8"))
    for name, expected in sorted(manifest.get("files", {}).items()):
        path = os.path.join(directory, name)
        if not os.path.exists(path):
            failures.append({"code": "MANIFEST_MISMATCH",
                             "detail": "%s is missing" % name})
            continue
        with open(path, "rb") as handle:
            if hashlib.sha256(handle.read()).hexdigest() != expected:
                failures.append({"code": "MANIFEST_MISMATCH",
                                 "detail": "%s changed" % name})
    return failures


def _affected(payload):
    if "snapshot" in payload:
        return {tuple([c["specialist_id"], c["capability"], c["role"]]): set(
            c["qualifying_demonstrations"])
            for c in payload["snapshot"].get("affected") or []}
    return {tuple([c["specialist_id"], c["capability"], c["role"]]): set(
        d["demonstration_id"] for d in c.get("demonstrations") or []
        if d.get("outcome") == "QUALIFYING" and d.get("counts", True))
        for c in (payload.get("view") or {}).get("candidates") or []}


def _set_digest(pairs, items):
    return _digest({"pairs": sorted(list(p) for p in pairs),
                    "demonstrations": sorted(items)})


def _receipt_ok(receipt, attempt_id):
    text = receipt.get("bytes_utf8")
    if text is None or receipt.get("outcome") != "PASS":
        return False
    actual = "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()
    named = str(receipt.get("receipt_sha256") or "")
    if actual not in (named, "sha256:" + named):
        return False
    try:
        body = json.loads(text)
    except ValueError:
        return False
    # A receipt that names its attempt must name this one.
    named_attempt = body.get("attempt_id") if isinstance(body, dict) else None
    return named_attempt in (None, attempt_id)


def verify(docs):
    failures = []

    def fail(code, detail):
        failures.append({"code": code, "detail": detail})

    trigger = docs["stewardship_trigger.json"]
    before = docs["before_state.json"]
    delta = docs["demonstration_delta.json"]
    planner = docs["planner_input.json"]
    decided = docs["planner_decisions.json"]
    receipts = docs["mutation_receipts.json"]["receipts"]
    evidence = docs["establishment_evidence.json"]["establishments"]

    # R1: the trigger's identity.
    expected = "trg:" + _digest({
        "kind": trigger["trigger_kind"],
        "before": trigger["before_demonstration_digest"],
        "after": trigger["after_demonstration_digest"],
        "affected": sorted(list(p) for p in trigger["affected_pairs"])})
    if expected != trigger["trigger_id"]:
        fail("TRIGGER_IDENTITY", "the trigger's id does not recompute")
    # R2: the frozen snapshot.
    if _digest(before) != trigger["snapshot_digest"]:
        fail("SNAPSHOT_DIGEST", "before_state.json is not the frozen"
                                " snapshot the trigger names")
    # R3: the planner input.
    payload = planner["payload"]
    if _digest(payload) != planner["input_digest"]:
        fail("INPUT_DIGEST", "the planner input does not hash to its"
                             " recorded input_digest")
    frozen = payload.get("snapshot", payload.get("view"))
    if frozen != before:
        fail("INPUT_DIGEST", "the planner input is not the frozen snapshot")
    # R4: the demonstration delta.
    pairs = [tuple(p) for p in trigger["affected_pairs"]]
    if _set_digest(pairs, delta["before_set"]) != delta["before_digest"] or \
            _set_digest(pairs, delta["after_set"]) != delta["after_digest"]:
        fail("DELTA", "a demonstration-set digest does not recompute")
    if delta["origin"] not in ("refresh", "dec22-backfill"):
        joined = sorted(delta["before_set"] + [
            i for i in delta["after_set"] if i[0] in set(delta["delta"])])
        if joined != sorted(delta["after_set"]):
            fail("DELTA", "the before set and the delta do not make the"
                          " after set")
    # R5, R6: the decisions.
    if _digest(decided["decisions"]) != decided["decisions_sha256"]:
        fail("DECISIONS_DIGEST", "the planner's decisions changed after"
                                 " they were recorded")
    affected = _affected(payload)
    applied = [a for a in decided["application"]
               if a.get("status") == "APPLIED"]
    for decision in decided["decisions"]:
        if not isinstance(decision, dict) or \
                decision.get("class") not in DECISION_CLASSES:
            fail("DECISION_CLASS", "a decision of class %r" % (
                (decision or {}).get("class")
                if isinstance(decision, dict) else decision))
            continue
        pair = (decision.get("specialist_id"), decision.get("capability"),
                decision.get("role"))
        if pair not in affected:
            continue
        if decision["class"] == "RETAIN_SPECIALIST":
            bound = set(decision.get("demonstrations") or [])
            if not bound or not bound <= affected[pair]:
                if any(tuple([a.get("specialist_id"), a.get("capability"),
                              a.get("role")]) == pair for a in applied):
                    fail("DECISION_ADMISSIBLE", "an applied RETAIN binds"
                                                " work the input did not"
                                                " offer")
    # Exactly once: one applied decision per pair, one record each.
    seen = {}
    for entry in applied:
        key = (entry.get("specialist_id"), entry.get("capability"),
               entry.get("role"))
        seen[key] = seen.get(key, 0) + 1
    if any(n > 1 for n in seen.values()):
        fail("EXACTLY_ONCE", "a pair was decided twice for one trigger")
    # R7: the roster's record of each applied decision.
    by_id = {r["decision_id"]: r for r in receipts}
    decisions = {(d.get("specialist_id"), d.get("capability"),
                  d.get("role")): d for d in decided["decisions"]
                 if isinstance(d, dict)}
    for entry in applied:
        record = by_id.get(entry.get("decision_id"))
        key = (entry.get("specialist_id"), entry.get("capability"),
               entry.get("role"))
        if record is None:
            fail("DECISION_RECORD", "applied decision %s has no roster"
                                    " record" % entry.get("decision_id"))
            continue
        if (record["specialist_id"], record["capability"],
                record["role"]) != key:
            fail("DECISION_RECORD", "the roster record names another pair")
        decision = decisions.get(key) or {}
        if record["kind"] == "RETAIN" and sorted(
                record["demonstration_ids"]) != sorted(
                decision.get("demonstrations") or []):
            fail("DECISION_RECORD", "the roster bound other demonstrations"
                                    " than the decision")
        if record["kind"] == "RETAIN" and not any(
                h.get("to_status") == "RETAINED"
                for h in record.get("seat_history") or []):
            fail("DECISION_RECORD", "a RETAIN with no RETAINED transition")
    # R8: each ESTABLISHED seat, recomputed.
    threshold = before.get("established_threshold")
    for item in evidence:
        demos = item["independent_demonstrations"]
        pair = (item["specialist_id"], item["capability"], item["role"])
        units = [d.get("work_unit") for d in demos]
        ok = (item.get("from") == "RETAINED"
              and item.get("threshold") == threshold
              and all((d.get("specialist_id"), d.get("capability"),
                       d.get("role")) == pair for d in demos)
              and all(d.get("outcome") == "QUALIFYING" for d in demos)
              and all((d.get("acceptance_receipt") or {}).get("rule")
                      in ACCEPTANCE_RULES for d in demos)
              and all(d.get("verification_receipts") and all(
                  _receipt_ok(r, d.get("attempt_id"))
                  for r in d["verification_receipts"]) for d in demos)
              and len(set(units)) == len(units)
              and all(len(set(d.get(k) for d in demos)) == len(demos)
                      for k in ("demonstration_id", "assignment_id",
                                "attempt_id", "sequence_id"))
              and len(set(units)) >= (threshold or 0))
        if not ok:
            fail("ESTABLISH_PREDICATE", "seat %s's ESTABLISHED does not"
                                        " rest on %s independent accepted"
                                        " qualifying demonstrations"
                                        % (item.get("seat_id"), threshold))
    # R9: the after state.
    for entry in docs["after_state.json"]["pairs"]:
        seat = entry.get("seat") or {}
        history = entry.get("seat_history") or []
        if seat and history and history[-1]["to_status"] != seat["status"]:
            fail("AFTER_STATE", "seat %s's status is not its last"
                                " transition" % seat.get("seat_id"))
    # R10: the replay.
    replay = docs.get("replay_proof.json") or {}
    if replay.get("status") != "not provided" and (
            replay.get("result") != "PASS"
            or any((replay.get("delta") or {}).values())
            or replay.get("planner_asked")):
        fail("REPLAY", "replaying the trigger asked a planner or wrote a"
                       " record")
    return {"result": "FAIL" if failures else "PASS", "failures": failures}


# ------------------------------------------------------------- the faults

def _first_establishment(docs):
    items = docs["establishment_evidence.json"]["establishments"]
    return items[0] if items else None


def _f_remove_demo(docs):
    item = _first_establishment(docs)
    item["independent_demonstrations"].pop()


def _f_change(field, value):
    def plant(docs):
        item = _first_establishment(docs)
        item["independent_demonstrations"][0][field] = value
    return plant


def _f_duplicate(docs):
    demos = _first_establishment(docs)["independent_demonstrations"]
    demos[-1] = copy.deepcopy(demos[0])


def _f_no_acceptance(docs):
    _first_establishment(docs)["independent_demonstrations"][0][
        "acceptance_receipt"] = None


def _f_replace_receipt(docs):
    receipt = _first_establishment(docs)["independent_demonstrations"][0][
        "verification_receipts"][0]
    receipt["bytes_utf8"] = (receipt.get("bytes_utf8") or "") + " "


def _f_threshold(docs):
    _first_establishment(docs)["threshold"] = docs["before_state.json"][
        "established_threshold"] + 1


def _f_input_after_digest(docs):
    docs["planner_input.json"]["payload"]["tampered"] = True


def _f_decision_after_recording(docs):
    decisions = docs["planner_decisions.json"]["decisions"]
    decisions[0]["rationale"] = "changed after it was recorded"


def _f_request_establish(docs):
    decided = docs["planner_decisions.json"]
    decided["decisions"].append({
        "class": "ESTABLISH", "specialist_id": "sp_x",
        "capability": "research", "role": "investigator",
        "rationale": "establish it"})
    decided["decisions_sha256"] = _digest(decided["decisions"])


def _f_replay_consumed(docs):
    decided = docs["planner_decisions.json"]
    applied = [a for a in decided["application"]
               if a.get("status") == "APPLIED"]
    again = copy.deepcopy(applied[0])
    again["decision_id"] = (again.get("decision_id") or "") + "-again"
    decided["application"].append(again)


def _f_trigger_identity(docs):
    trigger = docs["stewardship_trigger.json"]
    trigger["affected_pairs"] = trigger["affected_pairs"] + [
        ["sp_planted", "research", "investigator"]]


def _f_remove_record(docs):
    docs["mutation_receipts.json"]["receipts"] = [
        r for r in docs["mutation_receipts.json"]["receipts"]
        if r.get("kind") != "RETAIN"]


FAULTS = [
    ("remove one demonstration", _f_remove_demo, "ESTABLISH_PREDICATE",
     True),
    ("change a demonstration's specialist",
     _f_change("specialist_id", "sp_planted"), "ESTABLISH_PREDICATE", True),
    ("change a demonstration's capability",
     _f_change("capability", "planted"), "ESTABLISH_PREDICATE", True),
    ("change a demonstration's role", _f_change("role", "planted"),
     "ESTABLISH_PREDICATE", True),
    ("QUALIFYING becomes NOT_QUALIFYING",
     _f_change("outcome", "NOT_QUALIFYING"), "ESTABLISH_PREDICATE", True),
    ("duplicate one demonstration", _f_duplicate, "ESTABLISH_PREDICATE",
     True),
    ("remove an acceptance receipt", _f_no_acceptance,
     "ESTABLISH_PREDICATE", True),
    ("replace a verification receipt", _f_replace_receipt,
     "ESTABLISH_PREDICATE", True),
    ("change the threshold", _f_threshold, "ESTABLISH_PREDICATE", True),
    ("change the planner input after its digest", _f_input_after_digest,
     "INPUT_DIGEST", False),
    ("change a planner decision after it was recorded",
     _f_decision_after_recording, "DECISIONS_DIGEST", False),
    ("directly request ESTABLISH", _f_request_establish, "DECISION_CLASS",
     False),
    ("replay a consumed trigger", _f_replay_consumed, "EXACTLY_ONCE",
     False),
    ("change the trigger's affected pairs", _f_trigger_identity,
     "TRIGGER_IDENTITY", False),
    ("remove a RETAIN's roster record", _f_remove_record, "DECISION_RECORD",
     False),
]


def run_matrix(docs):
    """Each fault planted into a copy of the facts: PASS when ``verify``
    fails for the expected reason. A fault that needs an ESTABLISHED seat
    or an applied decision the package lacks is NOT_APPLICABLE."""
    rows = []
    applied = any(a.get("status") == "APPLIED"
                  for a in docs["planner_decisions.json"]["application"])
    for name, plant, code, needs_establishment in FAULTS:
        if needs_establishment and not _first_establishment(docs):
            rows.append({"fault": name, "expected": code,
                         "result": "NOT_APPLICABLE"})
            continue
        if code in ("EXACTLY_ONCE", "DECISION_RECORD") and not applied:
            rows.append({"fault": name, "expected": code,
                         "result": "NOT_APPLICABLE"})
            continue
        planted = copy.deepcopy(docs)
        plant(planted)
        verdict = verify(planted)
        codes = sorted({f["code"] for f in verdict["failures"]})
        rows.append({"fault": name, "expected": code, "observed": codes,
                     "result": "PASS" if code in codes else "FAIL"})
    result = "PASS" if all(r["result"] in ("PASS", "NOT_APPLICABLE")
                           for r in rows) else "FAIL"
    return {"rows": rows, "result": result,
            "oracle": "verification/stewardship_oracle.py"}


def main(argv):
    directory = argv[1]
    docs = load_package(directory)
    verdict = verify(docs)
    verdict["failures"] = verify_manifest(directory) + verdict["failures"]
    verdict["result"] = "FAIL" if verdict["failures"] else "PASS"
    print(json.dumps(verdict, indent=1, sort_keys=True))
    return 0 if verdict["result"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
