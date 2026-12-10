"""The Engineer's mailbox (design 2026-11-30 revision 3, PROP-41, approved
as DEC-51; work order 2026-12-01, the second, phase 4).

``ENGINEER@<objective_id>`` belongs to the objective and outlives its runs.
One Engineer request per batch of new mail, on the same seam as engineering
problems: no mail, no prompt (as DEC-30: no problem, no prompt). The view is
plain data; its digest keys the record (``mail_reasoning``), so a replay
never asks again, and the record names every message it was shown.

The answer is typed, one action per message:
- ANSWER: text, and the sources it relied on, to whoever sent it;
- FORWARD: to the Delegator, when the question is about scope or planning:
  a new delivery edge carrying the original's provenance (mail.forward);
- DECLINE: with the reason, for example that the question asks for a change
  to the contract; told to whoever sent it;
- ACKNOWLEDGE: closed with the reason and no action;
- RAISE_PROBLEM: a reported fault becomes an engineering problem on the
  existing path, the Engineer's own finding (DEC-31), which the standing
  engineering objective's planning acts on; whoever sent it is told.
An answer may clarify the instruction's sources, the procedure and facts
about the environment. It never widens or changes the task, its acceptance
or the contract's rules (I-35). Each action records the message it answers,
the reasoning that decided it, what it sent and to whom, the sha256 of what
it said, and why (``mail_actions``). A message from a system principal takes
no reply: ACKNOWLEDGE, FORWARD or RAISE_PROBLEM.

Budget (PROP-45): ``mail_answers`` per objective, fixed with its mail
settings (I-48), counts the Engineer's answers, forwards, declines and
raised problems. Spent, each new message is closed with no prompt: a
question DECLINED "the objective's mail budget is spent", anything else
ACKNOWLEDGED; the sessions carry on.
"""

import json

from . import mail

MAIL_SHAPE = "engineer-mail/v1"
ACTIONS = ("ANSWER", "FORWARD", "DECLINE", "ACKNOWLEDGE", "RAISE_PROBLEM")
REPLYING = ("ANSWER", "DECLINE")
COUNTED = ("ANSWER", "FORWARD", "DECLINE", "RAISE_PROBLEM")
BUDGET_SPENT = "the objective's mail budget is spent"
SPENT_RULE = "mail-budget-spent"
STANDING_RULE = "standing-mail-rule"
MAIL_FINDING_ROLE = "engineer-mail"
FINDING_CLASSES = ("implementation_defect", "external_dependency",
                   "verification_gap", "documentation_mismatch",
                   "architectural_defect", "missing_requirement")


def mailbox_of(objective_id):
    return mail.principal("ENGINEER", objective_id)


def answers_used(plan, objective_id):
    """The Engineer's counted actions on this objective's mail, decided by
    its reasoning (the budget's own closings are not counted)."""
    if not mail._has_tables(plan):
        return 0
    marks = ", ".join("?" for _ in COUNTED)
    return plan.conn.execute(
        "SELECT COUNT(*) FROM mail_actions WHERE mailbox = ? AND actor = ?"
        " AND action IN (%s) AND (reason IS NULL OR reason != ?)"
        % marks, (mailbox_of(objective_id), mailbox_of(objective_id))
        + COUNTED + (BUDGET_SPENT,)).fetchone()[0]


def sender_words(plan, sender, sessions_by_attempt=None):
    """Who sent a message, in words: never a specialist, provider or
    model (I-37)."""
    kind, ident = mail.parse_principal(sender)
    if kind == "SESSION":
        s = (sessions_by_attempt or {}).get(ident) or mail.session_of(
            plan, ident) or {}
        return "the session of unit %s (%s:%s)" % (
            s.get("node_key"), s.get("capability"), s.get("role"))
    if kind == "ORCHESTRATOR":
        return "the Delegator of run %s" % ident
    if kind == "ENGINEER":
        return "the Engineer"
    return {mail.SYSTEM_DRIVER: "the driver",
            mail.SYSTEM_TASKFORCE: "the Taskforce",
            mail.SYSTEM_VERIFIER: "the verifier",
            mail.SYSTEM_ROUTER: "the router"}.get(sender, sender)


def view(plan, objective, messages, notices, answers_left):
    """The Engineer's view of its mailbox: plain data, no handles."""
    by_attempt = {s["attempt_id"]: s for s in mail.sessions(
        plan, objective_id=objective["objective_id"])}
    shown = []
    for m in messages:
        kind, ident = mail.parse_principal(m["sender"])
        s = by_attempt.get(ident) if kind == "SESSION" else None
        shown.append({
            "message_id": m["message_id"], "kind": m["kind"],
            "from": sender_words(plan, m["sender"], by_attempt),
            "sender": m["sender"], "subject": m.get("subject"),
            "body": m["body"], "body_sha256": m["body_sha256"],
            "in_reply_to": m.get("in_reply_to"),
            "forward_of": m.get("forward_of"),
            "requires_response": bool(m.get("requires_response")),
            "replyable": not mail.is_system(m["sender"]),
            "unit": (s or {}).get("node_key"),
            "run": m.get("orchestration_id"),
            "created_utc": m["created_utc"]})
    return {"objective_id": objective["objective_id"],
            "objective": objective.get("text"),
            "messages": shown,
            "your_notices_in_effect": [
                {"notice_id": n["notice_id"], "scope": n["scope"],
                 "target": n["target"], "minutes_left": n["minutes_left"],
                 "body": n["body"]} for n in notices],
            "answers_left": answers_left}


def validate_action(raw, messages_by_id):
    """One action of the Engineer's answer, or (None, why)."""
    if not isinstance(raw, dict):
        return None, "an action is an object"
    mid = raw.get("message_id")
    message = messages_by_id.get(mid)
    if message is None:
        return None, "no message %r in this batch" % (mid,)
    action = raw.get("action")
    if action not in ACTIONS:
        return None, "%s: action is one of %s" % (mid, ", ".join(ACTIONS))
    item = {"message_id": mid, "action": action}
    reason = raw.get("reason")
    if action in REPLYING:
        if not message["replyable"]:
            return None, ("%s: a message from %s takes no reply; ACKNOWLEDGE,"
                          " FORWARD or RAISE_PROBLEM" % (mid,
                                                         message["from"]))
        body = raw.get("body")
        if not (isinstance(body, str) and body.strip()):
            return None, "%s: %s needs a body" % (mid, action)
        if len(body) > mail.MAX_BODY:
            return None, "%s: a body is at most %d characters" % (
                mid, mail.MAX_BODY)
        item["body"] = body
        sources = raw.get("sources") or []
        if not isinstance(sources, list) or any(
                not isinstance(s, str) for s in sources):
            return None, "%s: sources is a list of text" % mid
        item["sources"] = sources[:20]
    if action in ("FORWARD", "DECLINE", "ACKNOWLEDGE", "RAISE_PROBLEM"):
        if not (isinstance(reason, str) and reason.strip()):
            if action == "DECLINE" and item.get("body"):
                reason = item["body"]
            else:
                return None, "%s: %s needs a reason" % (mid, action)
        item["reason"] = reason
    if action == "RAISE_PROBLEM":
        problem = raw.get("problem") or {}
        if not isinstance(problem, dict) or not (
                isinstance(problem.get("summary"), str) and
                problem["summary"].strip()):
            return None, "%s: RAISE_PROBLEM needs problem.summary" % mid
        cls = problem.get("finding_class") or "implementation_defect"
        if cls not in FINDING_CLASSES:
            return None, "%s: finding_class is one of %s" % (
                mid, ", ".join(FINDING_CLASSES))
        paths = problem.get("affected_paths") or []
        accept = problem.get("acceptance") or []
        if not isinstance(paths, list) or not isinstance(accept, list):
            return None, "%s: affected_paths and acceptance are lists" % mid
        item["problem"] = {"summary": problem["summary"],
                           "finding_class": cls,
                           "affected_paths": [str(p) for p in paths][:20],
                           "acceptance": [str(a) for a in accept][:20]}
    return item, None


def budget_rule(view_):
    """The budget is spent: no prompt. A question is declined, anything
    else acknowledged."""
    out = []
    for m in view_["messages"]:
        if m["replyable"] and m["requires_response"]:
            out.append({"message_id": m["message_id"], "action": "DECLINE",
                        "body": "The Engineer cannot answer: %s. Carry on"
                                " with what you can determine." % BUDGET_SPENT,
                        "reason": BUDGET_SPENT})
        else:
            out.append({"message_id": m["message_id"],
                        "action": "ACKNOWLEDGE", "reason": BUDGET_SPENT})
    return out


def standing_rule(view_):
    """A policy with no mail seam: every message acknowledged, saying so."""
    return [{"message_id": m["message_id"], "action": "ACKNOWLEDGE",
             "reason": "the Engineer's policy has no mail seam (%s)"
                       % STANDING_RULE}
            for m in view_["messages"]]


def raise_problem(plan, message, item, standing_objective, now):
    """RAISE_PROBLEM: the Engineer's own finding for the standing
    engineering objective (or the message's own), bound to the session
    that reported it, the path every engineering problem takes (DEC-31).
    Returns the finding id, or None when nothing binds it to work."""
    from .findings import FindingError, admit_finding
    binding = json.loads(message.get("sender_binding") or "null") or {}
    sequence_id = binding.get("sequence_id")
    attempt_id = binding.get("attempt_id")
    if not sequence_id:
        return None, "the message is bound to no session's work"
    problem = item["problem"]
    objective = standing_objective or message.get("objective_id")
    statement = (
        "Engineering problem reported by mail %s (%s), for objective %s:"
        " %s" % (message["message_id"], message["sender"], objective,
                 problem["summary"]))
    follow = problem["summary"]
    if problem["affected_paths"]:
        follow += "\nAffected paths: %s" % ", ".join(
            problem["affected_paths"])
    if problem["acceptance"]:
        follow += "\nAcceptance: %s" % "; ".join(problem["acceptance"])
    origin = json.loads(message.get("origin") or "null") or {}
    refs = [origin["address"]] if origin.get("address") else []
    finding = {"attempt_id": attempt_id or sequence_id,
               "sequence_id": sequence_id,
               "call_id": binding.get("call_id"),
               "role": MAIL_FINDING_ROLE,
               "finding_class": problem["finding_class"],
               "affected_component": ", ".join(
                   problem["affected_paths"])[:500] or "reported by mail",
               "significance": "high", "confidence": "medium",
               "relation_to_requirement": "within",
               "statement": statement[:4000],
               "suggested_follow_up": follow[:4000],
               "evidence_refs": refs}
    try:
        return admit_finding(plan, finding, now), None
    except FindingError as exc:
        return None, str(exc)[:300]


def _is_open(plan, message_id):
    row = plan.conn.execute("SELECT status FROM mail_messages WHERE"
                            " message_id = ?", (message_id,)).fetchone()
    return row is not None and row["status"] in mail.OPEN


def apply_action(router, plan, now, item, message, reasoning_id, objective,
                 standing_objective=None):
    """Carry one validated action out through the router, as the Engineer
    of ``objective``. Returns what it did."""
    box = mailbox_of(objective["objective_id"])
    mid = message["message_id"]
    result = {"message_id": mid, "action": item["action"]}
    current = plan.conn.execute("SELECT status FROM mail_messages WHERE"
                                " message_id = ?", (mid,)).fetchone()
    if current is None or current["status"] not in mail.OPEN:
        return dict(result, applied=False, note="no longer open")
    try:
        if item["action"] in REPLYING:
            body = item["body"]
            if item.get("sources"):
                body += "\nSources: " + "; ".join(item["sources"])
                body = body[:mail.MAX_BODY]
            out = router.send(now, box, item["action"], body,
                              in_reply_to=mid, action=item["action"],
                              reasoning_id=reasoning_id,
                              action_reason=item.get("reason"),
                              origin={"kind": "reasoning",
                                      "reasoning_id": reasoning_id})
            # C46 (2026-12-09): the router mints a reply it refuses (I-37)
            # REFUSED and a reply to a session that has finished EXPIRED,
            # and neither disposes of the message. Left open, it is in the
            # next step's view again: the step replays this record, sends
            # the reply again, and counts that as activity, so the driver
            # never waits and its runaway guard ends it. A refused reply
            # closes the message with why, whatever the router minted.
            if out["refused"] and _is_open(plan, mid):
                router.close(now, mid, mail.ACKNOWLEDGED,
                             "the %s was refused: %s" % (
                                 item["action"].lower(), out["refused"]),
                             actor=box, reasoning_id=reasoning_id,
                             action="ACKNOWLEDGE")
            return dict(result, applied=True, messages=out["messages"],
                        refused=out["refused"])
        if item["action"] == "FORWARD":
            run = message.get("run") or message.get("orchestration_id")
            if not run:
                runs = plan.active_orchestration_runs(
                    objective["objective_id"]) \
                    if hasattr(plan, "active_orchestration_runs") else []
                run = runs[0]["orchestration_id"] if runs else None
            if not run:
                raise mail.MailError("no run of this objective to forward"
                                     " to")
            fwd = router.forward(now, box, mid,
                                 mail.principal("ORCHESTRATOR", run),
                                 item["reason"], reasoning_id=reasoning_id)
            return dict(result, applied=True, forward=fwd)
        if item["action"] == "ACKNOWLEDGE":
            router.close(now, mid, mail.ACKNOWLEDGED, item["reason"],
                         actor=box, reasoning_id=reasoning_id,
                         action="ACKNOWLEDGE")
            return dict(result, applied=True)
        # RAISE_PROBLEM
        finding_id, why = raise_problem(plan, message, item,
                                        standing_objective, now)
        words = ("Recorded as an engineering problem (finding %s): %s" % (
            finding_id, item["problem"]["summary"])) if finding_id else (
            "Not recorded as an engineering problem: %s" % why)
        if message["replyable"]:
            out = router.send(now, box, "ANSWER", words[:mail.MAX_BODY],
                              in_reply_to=mid, action="RAISE_PROBLEM",
                              reasoning_id=reasoning_id,
                              origin={"kind": "reasoning",
                                      "reasoning_id": reasoning_id,
                                      "finding_id": finding_id})
            if out["refused"] and _is_open(plan, mid):  # C46, as above
                router.close(now, mid, mail.ACKNOWLEDGED, words, actor=box,
                             reasoning_id=reasoning_id,
                             action="RAISE_PROBLEM")
        else:
            router.close(now, mid, mail.ACKNOWLEDGED, words, actor=box,
                         reasoning_id=reasoning_id, action="RAISE_PROBLEM")
        return dict(result, applied=True, finding_id=finding_id,
                    note=why)
    except mail.MailError as exc:
        return dict(result, applied=False, note=str(exc))
