"""Recognized correlation facts over producer-owned witness bytes (D-C3-5).

Producer bytes are admitted EXACTLY as produced (D-21/D-38): nothing here
rewrites, strips, normalizes or injects. Parsing is tolerant and exists
only to extract the RECOGNIZED correlation facts each registered witness
kind can carry — the fact families observed on the real producers (the
provider's task/handle/result record family for obj-11, the per-command
governance evidence record for obj-12, the session rollout/transcript for
obj-13). Unparseable bytes or absent keys contribute no facts and refuse
nothing; unknown fields grant nothing (INV-22). Recognized facts inform
the admission-time identity gate, the receipt's causal joins and the
contradiction rules (D-C3-6) — never mtime, never ordering, never agent
prose.

C3-M3 completes the D-12/INV-68 integrity classes (D-C3-8): beside
deny_then_ran, an ORPHAN execution — a governance record proving a
command executed with no recorded decision for it anywhere in the
attempt's admitted set — is a contradiction, because the governance
record family guarantees a decision precedes execution (a positive
observation of a fail-open, never an inference from absence alone).
Enforced DENYs classify nothing: DENY counts stay diagnostic.
"""

import hashlib
import json
import re

_HANDOFF_PATTERN = re.compile(
    r'^AUTOSWARM_HANDOFF_CONTEXT_V1\n.*?\nEND_AUTOSWARM_HANDOFF_CONTEXT_V1\n+',
    re.DOTALL)


def _strip_transport_framing(prompt):
    """Remove AutoSwarm handoff context framing prepended to Codex
    session prompts. The framing is transport metadata, not part of
    the engineering prompt the role-transform binds."""
    return _HANDOFF_PATTERN.sub('', prompt)


# The Helios producer verdicts that AUTHORIZE execution (the command
# proceeds). Every other non-empty verdict is a denial: DENY, DENY_FATAL,
# UNKNOWN, INTEGRITY_FAILURE all block execution at the hook. Fail-closed:
# an unrecognized verdict is a potential denial, never silent acceptance.
EXECUTION_AUTHORIZED = frozenset(("ALLOW", "PASSTHROUGH"))

# kind -> recognized fact name -> producer spellings (first present wins).
_RECOGNIZED = {
    "obj-11": {
        "call_id": ("call_id",),
        "agent_id": ("agent_id",),
        "controller_id": ("controller_id",),
        "native_session_id": ("native_session_id",),
        "provider": ("provider",),
        "outcome": ("outcome",),
        "exit_code": ("exit_code",),
        "phase": ("phase",),
    },
    "obj-12": {
        "session_id": ("session_id",),
        "tool_use_id": ("tool_use_id",),
        "correlation_id": ("correlation_id",),
        "command_sha256": ("command_sha256",),
        "decision": ("decision", "verdict"),
        "hook_event": ("hook_event",),
        "executed_utc": ("executed_utc",),
        "success": ("success",),
    },
    "obj-13": {
        "native_session_id": ("native_session_id", "session_id"),
        "call_id": ("call_id",),
        "provider": ("provider",),
    },
    "obj-14": {},
}

# The fact that names the provider-native session, per kind.
SESSION_FACT = {"obj-11": "native_session_id", "obj-12": "session_id",
                "obj-13": "native_session_id"}

def controller_well_formed(value):
    """The U-07 controller-join shape: (call|main)_<32 lowercase hex> —
    the provider contract guarantees the field; this validates it."""
    if not isinstance(value, str):
        return False
    prefix, sep, rest = value.partition("_")
    return (sep == "_" and prefix in ("call", "main") and len(rest) == 32
            and all(c in "0123456789abcdef" for c in rest))


_ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"


def _decode_obj13_payload(data):
    """Decode obj-13 producer bytes into the identity-carrying dict.

    Handles three native formats tolerantly:
    1. Single JSON document (.session.json)
    2. JSONL (.jsonl) — first line is session_meta
    3. Zstd-compressed JSONL (.jsonl.zst) — decompress then parse first line

    Returns a dict or None. Never raises."""
    raw = bytes(data)
    if raw[:4] == _ZSTD_MAGIC:
        try:
            import zstandard
            raw = zstandard.ZstdDecompressor().decompress(raw)
        except Exception:
            return None
    try:
        text = raw.decode("utf-8-sig")
    except (UnicodeDecodeError, ValueError):
        return None
    # Try single JSON first
    try:
        value = json.loads(text)
        if isinstance(value, dict):
            return value
    except (ValueError, json.JSONDecodeError):
        pass
    # Try JSONL: parse the first non-empty line
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            value = json.loads(line)
            if isinstance(value, dict):
                return value
        except (ValueError, json.JSONDecodeError):
            pass
        break
    return None


def extract_facts(witness_kind, data):
    """The tolerant recognizer: exact producer bytes in, recognized facts
    out. Returns {} for non-JSON, non-object or fact-free payloads —
    tolerance is the contract, and nothing is ever rewritten."""
    recognized = _RECOGNIZED.get(witness_kind)
    if not recognized:
        return {}
    if witness_kind == "obj-13":
        payload = _decode_obj13_payload(data)
        if payload is None:
            return {}
    else:
        try:
            payload = json.loads(bytes(data).decode("utf-8-sig"))
        except (UnicodeDecodeError, ValueError):
            return {}
        if not isinstance(payload, dict):
            return {}
    source = payload
    if witness_kind == "obj-13" and isinstance(payload.get("payload"), dict):
        merged = dict(payload["payload"])
        merged.update({k: v for k, v in payload.items() if k != "payload"})
        source = merged
    facts = {}
    for name, spellings in recognized.items():
        values = []
        for spelling in spellings:
            value = source.get(spelling)
            if isinstance(value, (str, int, bool)) and value != "":
                values.append(value)
        if not values:
            continue
        if len(values) == 1 or len(set(values)) == 1:
            facts[name] = values[0]
        elif name == "decision" and witness_kind == "obj-12":
            denial = [v for v in values
                      if isinstance(v, str)
                      and v.upper() not in EXECUTION_AUTHORIZED]
            facts[name] = denial[0] if denial else values[0]
        else:
            facts[name] = values[0]
    if witness_kind == "obj-13" and "native_session_id" not in facts:
        value = source.get("id")
        if isinstance(value, str) and value:
            facts["native_session_id"] = value
    if witness_kind == "obj-11":
        # C4-M2 (INV-49): the provider task record's persisted prompt is
        # the producer evidence of what the child actually received. The
        # recognized fact is its CONTENT IDENTITY (a derived digest, never
        # the text itself — the exact bytes stay producer-owned in the
        # CAS); the role-transform check compares it against the exact
        # registered transform's recomputed output.
        prompt = source.get("prompt")
        if isinstance(prompt, str) and prompt:
            prompt = _strip_transport_framing(prompt)
            facts["prompt_sha256"] = "sha256:" + hashlib.sha256(
                prompt.encode("utf-8")).hexdigest()
    return facts


def identity_conflicts(witness_kind, facts, call_id, native_session_id):
    """Admission-gate conflicts: recognized facts that NAME the execution
    identity must match the ledger's bound call (absence conflicts with
    nothing — missing is never contradiction)."""
    conflicts = []
    named_call = facts.get("call_id")
    if isinstance(named_call, str) and named_call != call_id:
        conflicts.append(
            "the witness names call %s but this attempt's bound call is %s"
            % (named_call, call_id))
    session_fact = SESSION_FACT.get(witness_kind)
    if session_fact and native_session_id:
        named = facts.get(session_fact)
        if isinstance(named, str) and named != native_session_id:
            conflicts.append(
                "the witness names session %s but this attempt's bound"
                " session is %s" % (named, native_session_id))
    return conflicts


def join_verdict(witness_kind, facts, call_id, native_session_id):
    """JOINED when a recognized identity fact ties the witness to the
    bound execution; UNJOINED when no identity fact is present;
    CONTRADICTED when a present fact names another execution."""
    if identity_conflicts(witness_kind, facts, call_id, native_session_id):
        return "CONTRADICTED"
    if facts.get("call_id") == call_id:
        return "JOINED"
    session_fact = SESSION_FACT.get(witness_kind)
    if (session_fact and native_session_id
            and facts.get(session_fact) == native_session_id):
        return "JOINED"
    return "UNJOINED"


def spelling_conflicts(witness_kind, data):
    """Detect contradictory authorization spellings in one witness record.

    When the same recognized fact is present under multiple producer
    spellings with DIFFERENT values, the record's authorization intent is
    ambiguous — a potential attempt to hide a denial behind an
    authorizing spelling. Returns a list of conflict dicts (empty when
    clean). Only facts with multiple registered spellings are checked;
    single-spelling facts cannot conflict."""
    recognized = _RECOGNIZED.get(witness_kind)
    if not recognized:
        return []
    try:
        payload = json.loads(bytes(data).decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError):
        return []
    if not isinstance(payload, dict):
        return []
    found = []
    for name, spellings in recognized.items():
        if len(spellings) < 2:
            continue
        values = {}
        for spelling in spellings:
            value = payload.get(spelling)
            if isinstance(value, (str, int, bool)) and value != "":
                values[spelling] = value
        if len(values) > 1 and len(set(values.values())) > 1:
            found.append({"fact": name,
                          "spellings": dict(sorted(values.items()))})
    return found


def authorization_direction_conflict(witness_kind, data):
    """Whether the record's authorization spellings disagree on whether
    execution is authorized (D-C4-14). Returns a description string when
    conflicted, else ``None``. Only obj-12 with the ``decision`` fact has
    authorization significance; same-direction disagreement (DENY vs
    DENY_FATAL, ALLOW vs PASSTHROUGH) is NOT a conflict."""
    for conflict in spelling_conflicts(witness_kind, data):
        if conflict["fact"] != "decision" or witness_kind != "obj-12":
            continue
        values = set(conflict["spellings"].values())
        authorized = set(v for v in values
                         if isinstance(v, str)
                         and v.upper() in EXECUTION_AUTHORIZED)
        if authorized and values - authorized:
            return ("the record's authorization spellings disagree: %s"
                    % ", ".join("%s=%s" % (k, v) for k, v in
                                sorted(conflict["spellings"].items())))
    return None


def deny_then_ran(entries):
    """The U-01 deterministic contradiction (D-C3-6): a governance DENY
    for (command_sha256, session) joined BY CONTENT HASH AND SESSION
    IDENTITY — never wall-clock proximity — to evidence that the same
    command executed in the same session. ``entries`` are
    (entry_key_tuple, witness_kind, facts) for one attempt's admitted set.
    A single record proving BOTH the DENY and the execution joins itself
    (F-C3-9: an elif here originally dropped the one-record case).
    Returns sorted contradiction dicts."""
    denies = []
    executions = []
    for _key, kind, facts in entries:
        if kind != "obj-12":
            continue
        sha = facts.get("command_sha256")
        if not isinstance(sha, str) or not sha:
            continue
        decision = facts.get("decision")
        if (isinstance(decision, str) and decision
                and decision.upper() not in EXECUTION_AUTHORIZED):
            denies.append((sha, facts.get("session_id")))
        if facts.get("hook_event") == "PostToolUse" \
                or facts.get("success") is True:
            executions.append((sha, facts.get("session_id")))
    found = set()
    for sha, deny_session in denies:
        for run_sha, run_session in executions:
            if run_sha != sha:
                continue
            if (isinstance(deny_session, str)
                    and isinstance(run_session, str)
                    and deny_session != run_session):
                continue  # different sessions: no join
            found.add((sha, deny_session if isinstance(deny_session, str)
                       else (run_session if isinstance(run_session, str)
                             else "")))
    return [{"rule": "deny_then_ran", "command_sha256": sha,
             "session_id": session}
            for sha, session in sorted(found)]


def execution_without_decision(entries):
    """The remaining D-12/INV-68 integrity classes (D-C3-8): an ORPHAN
    execution — a governance record proving a command EXECUTED with no
    recorded decision for it anywhere in the attempt's admitted set.
    The governance record family guarantees a decision precedes
    execution, so the execution record itself is the POSITIVE
    observation of a broken governance chain (a fail-open) — this is
    never an inference from mere absence of evidence. Joined by
    tool_use_id when the execution record carries one, else by command
    content hash and session identity exactly like deny_then_ran (equal
    or either absent) — never wall-clock. A record carrying both its
    decision and its execution facts is decided by itself; a decision
    with no execution classifies nothing (DENY counts stay diagnostic,
    D-12). Returns sorted contradiction dicts."""
    decided_tool_uses = set()
    decided_commands = []
    executions = []
    for _key, kind, facts in entries:
        if kind != "obj-12":
            continue
        decision = facts.get("decision")
        decided = isinstance(decision, str) and decision != ""
        tool_use = facts.get("tool_use_id")
        sha = facts.get("command_sha256")
        session = facts.get("session_id")
        if decided:
            if isinstance(tool_use, str) and tool_use:
                decided_tool_uses.add(tool_use)
            if isinstance(sha, str) and sha:
                decided_commands.append(
                    (sha, session if isinstance(session, str) else None))
        if (facts.get("hook_event") == "PostToolUse"
                or facts.get("success") is True) and not decided:
            executions.append((tool_use, sha, session))
    found = set()
    for tool_use, sha, session in executions:
        has_tool_use = isinstance(tool_use, str) and bool(tool_use)
        has_sha = isinstance(sha, str) and bool(sha)
        if not has_tool_use and not has_sha:
            continue  # no deterministic join key: contributes nothing
        if has_tool_use and tool_use in decided_tool_uses:
            continue
        if has_sha and any(
                decided_sha == sha
                and (not isinstance(decided_session, str)
                     or not isinstance(session, str)
                     or decided_session == session)
                for decided_sha, decided_session in decided_commands):
            continue
        found.add((tool_use if has_tool_use else "",
                   sha if has_sha else "",
                   session if isinstance(session, str) else ""))
    results = []
    for tool_use, sha, session in sorted(found):
        item = {"rule": "execution_without_decision"}
        if tool_use:
            item["tool_use_id"] = tool_use
        if sha:
            item["command_sha256"] = sha
        if session:
            item["session_id"] = session
        results.append(item)
    return results
