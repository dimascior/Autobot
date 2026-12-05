"""What a collected attempt showed, beyond its acceptance (B21).

Built at your word, 2026-11-28 ("Yes, build all four"), after pilot 3:

**Review judgments (DEC-25; design addendum §14, PROP-22).** A review
states its judgment on a fixed line (``prompts.JUDGMENT_MARK``); the
Taskforce records it beside the examined line on the review's assignment
(``execution.review.judgment``). Reviews collected before the line existed
are read once by ``backfill_review_judgments``: their response's first line,
when it is one judgment word (``findings.legacy_review_judgment``).

**Commands admitted (DEC-41).** Pilot 3's execution_layer session had both
of its commands refused at the gate and finished with no catalog read; its
result was accepted and nothing raised it. What the gate decided on a
session's commands is read here from the obj-12 witnesses authority
admitted for its attempt: each is one Helios decision file whose verdict is
ALLOW or DENY. A unit whose accepted attempt had every command refused (at
least one refusal, no admission) is an engineering problem (O16).

**Demonstration holds.** A demonstration stays the recorded fact it is. The
organization does not count it toward a seat when its unit's examined review
rejected that result, or its session admitted no command
(``demonstration_hold``): retention cannot bind it, and it does not make a
seat established.
"""

import json

from .prompts import JUDGMENT_REJECT

# Attempt states in which a session may still be at work.
LIVE_ATTEMPT_STATES = ("DECLARED", "RESERVED", "DISPATCHED", "RUNNING")
_ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"


def _text(data):
    if not data:
        return None
    raw = bytes(data)
    if raw[:4] == _ZSTD_MAGIC:
        try:
            import zstandard
            raw = zstandard.ZstdDecompressor().decompress(raw)
        except Exception:
            return None
    try:
        return raw.decode("utf-8-sig")
    except (UnicodeDecodeError, ValueError):
        return None


def gate_decision(data):
    """One Helios decision file (an obj-12 witness) as ``{"verdict",
    "code", "shell", "tier"}``, or None when the bytes are not one."""
    text = _text(data)
    if text is None:
        return None
    try:
        payload = json.loads(text)
    except ValueError:
        return None
    if not isinstance(payload, dict) or \
            payload.get("verdict") not in ("ALLOW", "DENY"):
        return None
    out = {"verdict": payload["verdict"], "tier": payload.get("tier")}
    reason = payload.get("reason")
    if isinstance(reason, str):
        head, _, rest = reason.partition("\n")
        words = head.split()
        if len(words) >= 3:
            out["code"] = words[2]
        try:
            detail = json.loads(rest) if rest.strip() else None
        except ValueError:
            detail = None
        if isinstance(detail, dict):
            if detail.get("code"):
                out["code"] = detail["code"]
            if detail.get("shell"):
                out["shell"] = detail["shell"]
    return out


def command_decisions(blobs):
    """What the gate decided on a session's commands, from its obj-12
    witnesses: how many it admitted and refused, the witnesses that are not
    one decision, the refusals' codes and the shells the gate named."""
    out = {"admitted": 0, "refused": 0, "unread": 0, "codes": {},
           "shells": []}
    for data in blobs:
        decision = gate_decision(data)
        if decision is None:
            out["unread"] += 1
            continue
        if decision["verdict"] == "ALLOW":
            out["admitted"] += 1
            continue
        out["refused"] += 1
        code = decision.get("code") or "unknown"
        out["codes"][code] = out["codes"].get(code, 0) + 1
        shell = decision.get("shell")
        if shell and shell not in out["shells"]:
            out["shells"].append(shell)
    return out


def no_command_admitted(commands):
    """DEC-41: the session tried commands and the gate admitted none."""
    return bool(commands) and commands.get("admitted") == 0 and \
        (commands.get("refused") or 0) > 0


def accepted_attempt(ro, sequence_id):
    """The attempt authority accepted for a sequence (its last VERIFIED
    one), else its last attempt; None when it has none."""
    if ro is None or not sequence_id:
        return None
    row = ro.execute(
        "SELECT attempt_id FROM attempts WHERE sequence_id = ? AND"
        " state = 'VERIFIED' ORDER BY rowid DESC LIMIT 1",
        (sequence_id,)).fetchone()
    if row is None:
        row = ro.execute("SELECT attempt_id FROM attempts WHERE"
                         " sequence_id = ? ORDER BY rowid DESC LIMIT 1",
                         (sequence_id,)).fetchone()
    return row[0] if row is not None else None


def commands_of(ro, store, attempt_id):
    """``command_decisions`` over the obj-12 witnesses authority admitted
    for one attempt, or None when they cannot be read."""
    if ro is None or store is None or not attempt_id:
        return None
    blobs = []
    for row in ro.execute(
            "SELECT content_sha256 FROM attempt_witnesses WHERE attempt_id"
            " = ? AND witness_kind = 'obj-12' ORDER BY rowid",
            (attempt_id,)).fetchall():
        try:
            blobs.append(store.get(row[0]))
        except Exception:
            blobs.append(None)
    return command_decisions(blobs)


def commands_words(commands):
    """The gate's decisions on a session's commands, in words."""
    if not commands:
        return "no gate decision was read"
    text = "%d refused, %d admitted" % (commands.get("refused") or 0,
                                        commands.get("admitted") or 0)
    codes = commands.get("codes") or {}
    if codes:
        text += " (%s)" % ", ".join("%s x%d" % (code, n) for code, n in
                                    sorted(codes.items()))
    return text


# ------------------------------------------------- review judgments (DEC-25)

def artifact_text(ro, store, attempt_id):
    """An attempt's result as text (its last admitted artifact), or None."""
    if ro is None or store is None or not attempt_id:
        return None
    row = ro.execute("SELECT content_sha256 FROM attempt_artifacts WHERE"
                     " attempt_id = ? ORDER BY rowid DESC LIMIT 1",
                     (attempt_id,)).fetchone()
    if row is None:
        return None
    try:
        return _text(store.get(row[0]))
    except Exception:
        return None


def backfill_review_judgments(plan, ro, store):
    """DEC-25: give every review collected before the judgment line
    existed the judgment it stated, read once from its result: the fixed
    line when it has one, else its first line (``legacy_review_judgment``).
    Recorded beside its examined line, with the rule that read it;
    idempotent. Returns how many reviews it read."""
    from .findings import extract_review_judgment, legacy_review_judgment
    if ro is None or store is None:
        return 0
    rows = plan.conn.execute(
        "SELECT assignment_id, attempt_id, execution FROM"
        " project_assignments WHERE attempt_id IS NOT NULL").fetchall()
    read = 0
    for row in rows:
        try:
            execution = json.loads(row["execution"]) if row["execution"] \
                else {}
        except ValueError:
            continue
        review = (execution or {}).get("review")
        if not isinstance(review, dict) or "judgment" in review:
            continue
        text = artifact_text(ro, store, row["attempt_id"])
        if text is None:
            continue
        judgment, rule = extract_review_judgment(text), "line"
        if judgment is None:
            judgment = legacy_review_judgment(text)
            rule = "first_line" if judgment else None
        updated = dict(review, judgment=judgment, judgment_rule=rule)
        merged = dict(execution, review=updated)
        with plan.transaction() as cur:
            cur.execute("UPDATE project_assignments SET execution = ? WHERE"
                        " assignment_id = ?",
                        (json.dumps(merged, sort_keys=True),
                         row["assignment_id"]))
        read += 1
    return read


# ----------------------------------------------------- demonstration holds

def demonstration_hold(plan, ro, store, demo):
    """Why one demonstration does not count toward a seat, or None: the
    examined review of exactly the result it demonstrates rejected it
    (DEC-25; on the Engineer's path too, D-TF-106), or its session's every
    command was refused at the gate (DEC-41)."""
    from .closure import design_judgment, record_judgment
    if not demo:
        return None
    row = plan.conn.execute(
        "SELECT attempt_id, sequence_id, orchestration_node_id FROM"
        " project_assignments WHERE assignment_id = ?",
        (demo.get("assignment_id"),)).fetchone()
    if row is None:
        return None
    sequence_id = row["sequence_id"] or demo.get("sequence_id")
    if row["orchestration_node_id"] and sequence_id:
        binding = plan.authority_binding_for_sequence(sequence_id) or {}
        judged = record_judgment(plan, row["orchestration_node_id"],
                                 binding.get("record_hash"))
        if judged and judged["judgment"] == JUDGMENT_REJECT:
            return "its review %s rejected it" % judged["review_key"]
    elif sequence_id:
        judged = design_judgment(plan, ro, sequence_id)
        if judged and judged["judgment"] == JUDGMENT_REJECT:
            return "its review %s rejected it" % judged["review_sequence_id"]
    commands = commands_of(ro, store, row["attempt_id"])
    if no_command_admitted(commands):
        return ("its session's every command was refused at the gate (%s)"
                % commands_words(commands))
    return None
