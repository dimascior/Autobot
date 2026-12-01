"""Environment evidence (work order 2026-12-01, phase 9; D-TF-81).

The B26 production run halted three verifications with t-s12 env_mismatch.
Its first launch ran CPython 3.12.11, so every contract it admitted required
3.12.11: production_seed.production_defaults freezes the LIVE interpreter
into the assertions' environment constraint. The registered verifier
closures pin the interpreter that seeded them, 3.8.10
(production_seed._make_closure), and the resumed driver ran 3.8.10. The
halt recorded the bare reason, env_mismatch, and the refusal's own words
were lost. The Engineer, shown "verification halted: env_mismatch",
diagnosed a sandboxed provider that could not reach the local environment,
and nothing at start-up compared the interpreters.

This module states the environment's facts deterministically, with no
model, and records them apart from any diagnosis, in
``environment_evidence`` (intelligence.db, created on first use):
- LAUNCH: at start-up, the live interpreter is set against every registered
  python closure's pin, and against what the active objectives' unfinished
  contracts require. A launch whose interpreter no closure accepts can
  verify nothing, and is refused before its first step (CLOSURE_MISMATCH).
  Contracts frozen with another interpreter will halt; the launch says so,
  and goes on (CONTRACT_MISMATCH): the plan can replace them.
- HALT: at an env_mismatch halt, the refusal's words, the contract's
  constraints, the attempt's capture and the live identity, with a verdict:
  INTERPRETER_MISMATCH when the interpreter is what differs, else
  OTHER_MISMATCH.
The Engineer is shown the evidence with the problem. Its diagnosis is its
own record and never changes the evidence. The scan derives the same
verdict from the authority's own records, and reads the diagnosis against
it (ENVIRONMENT_EVIDENCE, ENVIRONMENT_DIAGNOSIS).
"""

import hashlib
import json

DDL = """CREATE TABLE IF NOT EXISTS environment_evidence (
    evidence_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    subject TEXT NOT NULL,
    verdict TEXT NOT NULL,
    facts TEXT NOT NULL,
    recorded_utc TEXT NOT NULL)"""

LAUNCH, HALT = "LAUNCH", "HALT"
CONSISTENT = "CONSISTENT"
CLOSURE_MISMATCH = "CLOSURE_MISMATCH"
CONTRACT_MISMATCH = "CONTRACT_MISMATCH"
INTERPRETER_MISMATCH = "INTERPRETER_MISMATCH"
OTHER_MISMATCH = "OTHER_MISMATCH"
REGISTRATION_KINDS = ("VerifierRegistration", "TransformRegistration")
# The sequence states of a contract that will not be verified again.
DONE = ("VERIFIED", "ACCEPTED", "DEPENDENCIES_RELEASED", "COMPLETED",
        "HALTED", "HALTED_AFTER_VERIFICATION", "FAILED", "CANCELLED",
        "REJECTED")


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, default=str)


def identity_parts(identity):
    """``cpython-3.8.10-windows-x86_64`` as its implementation and
    version."""
    parts = str(identity or "").split("-")
    return {"implementation": parts[0] or None if parts else None,
            "version": parts[1] if len(parts) > 1 else None}


def interpreter_constraints(record):
    """Each interpreter constraint a frozen record's assertions declare,
    [{assertion, implementations, versions}], in their order."""
    out = []
    assertions = ((record or {}).get("acceptance_assertions") or {}).get(
        "ids_and_environment_constraints") or []
    for a in assertions:
        c = ((a or {}).get("environment_constraint") or {}).get(
            "interpreter")
        if isinstance(c, dict):
            out.append({"assertion": a.get("assertion_id") or a.get("id"),
                        "implementations": sorted(
                            c.get("implementations") or []),
                        "versions": sorted(c.get("versions") or [])})
    return out


def admits(constraints, implementation, version):
    """Whether an interpreter satisfies every constraint (an empty list in
    a constraint admits anything)."""
    for c in constraints:
        if c["implementations"] and implementation not in \
                c["implementations"]:
            return False
        if c["versions"] and version not in c["versions"]:
            return False
    return True


def closure_pins(ro, store):
    """The interpreter each registered python closure pins:
    [{kind, id, interpreter_id}], from the authority's objects."""
    pins = []
    for kind in REGISTRATION_KINDS:
        for row in ro.execute("SELECT content_address FROM objects WHERE"
                              " kind = ? ORDER BY minted_utc",
                              (kind,)).fetchall():
            try:
                payload = json.loads(store.get(
                    row["content_address"]).decode("utf-8"))
            except (AttributeError, TypeError, ValueError):
                continue
            closure = payload.get("closure") or {}
            if closure.get("kind") == "python":
                pins.append({"kind": kind,
                             "id": payload.get("verifier_id")
                             or payload.get("transform_id"),
                             "interpreter_id": closure.get(
                                 "interpreter_id")})
    return pins


def record_of(ro, store, record_hash):
    """A frozen record's payload, as the Taskforce reads it (the records
    row names its content address), or None."""
    row = ro.execute("SELECT content_address FROM records WHERE"
                     " record_hash = ?", (record_hash,)).fetchone()
    if row is None:
        return None
    try:
        return json.loads(store.get(row["content_address"]).decode("utf-8"))
    except (AttributeError, TypeError, ValueError):
        return None


def capture_of(ro, store, attempt_id):
    """The environment an attempt's verification captured (obj-18), or
    None."""
    row = ro.execute("SELECT content_sha256 FROM attempt_environments WHERE"
                     " attempt_id = ?", (attempt_id,)).fetchone()
    if row is None:
        return None
    try:
        return json.loads(store.get(row["content_sha256"]).decode("utf-8"))
    except (AttributeError, TypeError, ValueError):
        return None


def unfinished_contracts(ro, store, sequence_ids):
    """[(sequence_id, constraints)] of the contracts that may still be
    verified, among the given sequences (the active objectives' contracts,
    which the plan names): their frozen records' interpreter
    constraints."""
    out = []
    for sid in sorted(set(s for s in sequence_ids if s)):
        row = ro.execute("SELECT state, record_hash FROM sequences WHERE"
                         " sequence_id = ?", (sid,)).fetchone()
        if row is None or row["state"] in DONE:
            continue
        record = record_of(ro, store, row["record_hash"])
        if record is not None:
            out.append((sid, interpreter_constraints(record)))
    return out


def launch_check(live, pins, contracts):
    """(verdict, facts) for a launch: the live interpreter identity against
    the closures' pins and the unfinished contracts' constraints."""
    parts = identity_parts(live)
    refused = sorted({p["interpreter_id"] for p in pins
                      if p["interpreter_id"] != live})
    excluded = sorted(seq for seq, cons in contracts
                      if not admits(cons, parts["implementation"],
                                    parts["version"]))
    facts = {"live": live, "closure_pins": pins,
             "closures_refusing_live": refused,
             "contracts_checked": len(contracts),
             "contracts_requiring_another_interpreter": excluded}
    if refused:
        return CLOSURE_MISMATCH, facts
    if excluded:
        return CONTRACT_MISMATCH, facts
    return CONSISTENT, facts


def mismatch(constraints, implementation, version):
    """Exactly what differs: one entry per constraint field the captured
    interpreter does not meet, with what was required and what ran."""
    out = []
    for c in constraints:
        if c["implementations"] and implementation not in \
                c["implementations"]:
            out.append({"assertion": c["assertion"],
                        "field": "implementation",
                        "required": c["implementations"],
                        "captured": implementation})
        if c["versions"] and version not in c["versions"]:
            out.append({"assertion": c["assertion"], "field": "version",
                        "required": c["versions"], "captured": version})
    return out


def halt_evidence(record, capture, live, refusal, pins=()):
    """(verdict, facts) for a verification halted with env_mismatch: the
    contract's constraints against the capture's interpreter and the live
    one, what exactly differs, and the classification the code gives it
    (work order 2026-12-01, the second, phase 12)."""
    constraints = interpreter_constraints(record)
    captured = ((capture or {}).get("interpreter") or {})
    cap_impl = captured.get("implementation")
    cap_version = captured.get("version")
    facts = {"refusal": str(refusal or "")[:1200],
             "required": constraints,
             "captured": {"implementation": cap_impl,
                          "version": cap_version},
             "live": live,
             "closure_pins": sorted({p["interpreter_id"] for p in pins}),
             "mismatch": mismatch(constraints, cap_impl, cap_version)}
    verdict = INTERPRETER_MISMATCH if constraints and not admits(
        constraints, cap_impl, cap_version) else OTHER_MISMATCH
    facts["classification"] = {"halt_reason": "env_mismatch",
                               "verdict": verdict}
    return verdict, facts


def engineer_facts(evidence):
    """The deterministic facts of one env_mismatch halt, as the Engineer is
    shown them beside its problem (phase 12): the interpreter the contract
    required and the one that ran; the verification environment expected
    (the registered closures' pins, the contract's constraint) and the one
    captured (the capture, the driver's interpreter); the constraint; the
    environment receipt; exactly what differs; and the work it concerns
    (assignment, attempt, provider and session). The classification is the
    code's verdict, recorded before any diagnosis: a diagnosis is the
    Engineer's own record and never changes it."""
    if not evidence:
        return None
    f = evidence.get("facts") or {}
    required = f.get("required") or []
    return {
        "classification": {"halt_reason": "env_mismatch",
                           "verdict": evidence.get("verdict"),
                           "evidence_id": evidence.get("evidence_id"),
                           "recorded_utc": evidence.get("recorded_utc")},
        "expected_interpreter": [{"implementations": c["implementations"],
                                  "versions": c["versions"]}
                                 for c in required],
        "actual_interpreter": f.get("captured"),
        "expected_verification_environment": {
            "closure_pins": f.get("closure_pins") or [],
            "contract_constraint": required},
        "actual_verification_environment": {
            "captured": f.get("captured"), "driver": f.get("live")},
        "environment_constraint": required,
        "environment_receipt": f.get("capture_address"),
        "exact_mismatch": f.get("mismatch") if "mismatch" in f else mismatch(
            required, (f.get("captured") or {}).get("implementation"),
            (f.get("captured") or {}).get("version")),
        "assignment": f.get("assignment_id"),
        "attempt": f.get("attempt_id"),
        "sequence": f.get("sequence_id"),
        "provider": f.get("provider"),
        "call_id": f.get("call_id"),
        "session": f.get("native_session_id"),
        "refusal": f.get("refusal")}


def evidence_id(kind, subject):
    return "ev_" + hashlib.sha256(_canonical(
        {"kind": kind, "subject": subject}).encode("utf-8")).hexdigest()[:32]


def record(plan, now, kind, subject, verdict, facts):
    """Record one piece of evidence once (the same kind and subject keep
    their first record); returns its id."""
    if not now:
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[
            :-3] + "Z"
    eid = evidence_id(kind, subject)
    with plan.transaction() as cur:
        cur.execute(DDL)
        cur.execute("INSERT OR IGNORE INTO environment_evidence"
                    " (evidence_id, kind, subject, verdict, facts,"
                    " recorded_utc) VALUES (?, ?, ?, ?, ?, ?)",
                    (eid, kind, subject, verdict,
                     _canonical(facts), now))
    return eid


def evidence_of(plan, kind, subject):
    """The recorded evidence of one subject, parsed, or None. Reads only:
    it may be asked inside another transaction."""
    if plan.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name ="
            " 'environment_evidence'").fetchone() is None:
        return None
    row = plan.conn.execute(
        "SELECT * FROM environment_evidence WHERE evidence_id = ?",
        (evidence_id(kind, subject),)).fetchone()
    if row is None:
        return None
    out = dict(row)
    out["facts"] = json.loads(out["facts"])
    return out


def halt_words(evidence):
    """The evidence in words, for the problem the Engineer is shown."""
    if not evidence:
        return None
    f = evidence["facts"]
    if evidence["verdict"] == INTERPRETER_MISMATCH:
        need = "; ".join("%s %s" % ("/".join(c["implementations"]) or "any",
                                    "/".join(c["versions"]) or "any")
                         for c in f.get("required") or [])
        cap = f.get("captured") or {}
        return ("the contract requires the interpreter %s; its verification"
                " ran %s %s (the driver's interpreter is %s; the registered"
                " verifiers pin %s)" % (
                    need, cap.get("implementation"), cap.get("version"),
                    f.get("live"), ", ".join(f.get("closure_pins") or [])
                    or "none"))
    return "the environment differs: %s" % f.get("refusal")
