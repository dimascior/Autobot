"""Mail between the organization's principals (design 2026-11-30, revision
3, PROP-37, PROP-38 and PROP-48, approved as DEC-47, DEC-48 and DEC-58;
work order 2026-12-01, phase 8; D-TF-82).

Mailboxes, one per principal instance:
- ``ORCHESTRATOR@<orchestration_id>``: each Orchestrator run's;
- ``ENGINEER@<objective_id>``: the Engineer serving each objective (OPEN-28,
  DEC-51: one per objective);
- ``SESSION@<attempt_id>``: each running session's, seated or outside
  (I-44);
- ``DRIVER`` and ``ROUTER`` send only: the driver's pace and deadline
  signals and notices; the router's word on a refusal.
There is no mailbox for the Taskforce or for a seat (I-45), none for you,
and none for any session the Taskforce did not staff (I-47).

Every message is minted here, chained in its mailbox and recorded before
it is delivered (I-36). A message's id is the sha256 of its mailbox, its
ordinal, its sender, its kind, what it replies to and its body's sha256;
ordinals are gapless per mailbox, and each message names the one before it.
``mail_events`` records every status a message takes, append-only.

Who may write to whom (PROP-38): a session to the Engineer of its objective
and the Delegator of its run; the Engineer and the Delegator to any session
of their objective or run, and to each other. A peer NOTE is not in a first
build (OPEN-32). Refused, recorded with the reason and told to the sender:
across objectives, to a finished session (EXPIRED), to anyone who is not a
principal of the run, over the limits (20 sent per session, 200 per run by
default). No message names a provider, model, route or specialist, or
carries a credential (I-37). Nothing waits on mail (I-39).

Scopes (PROP-48): a session, a unit (its live session), a line of work
(every live session of one capability and role in a run) or a run (every
live session of it). The router expands a scope to session mailboxes and
records one message per session. A NOTICE to a unit, a line or a run stays
in effect until its sender withdraws it, its time runs out (``notice_hours``
after it was sent, 2 by default, unless renewed), or the run reaches its
end state (I-43). A session of that scope launched while it is in effect
finds it in its inbox at launch.

An objective's mail settings are fixed when its first contract is admitted,
and every later launch uses the recorded values (I-48).

Tables (intelligence.db), created on first use as the terminal ledger's
are: mail_messages, mail_events, mail_notices, mail_settings.
"""

import hashlib
import json
import re
from datetime import datetime, timedelta, timezone

DDL = (
    """CREATE TABLE IF NOT EXISTS mail_messages (
        message_id TEXT PRIMARY KEY,
        mailbox TEXT NOT NULL,
        ordinal INTEGER NOT NULL,
        previous_message_id TEXT,
        sender TEXT NOT NULL,
        recipient TEXT NOT NULL,
        kind TEXT NOT NULL,
        scope TEXT,
        notice_id TEXT,
        in_reply_to TEXT,
        body TEXT NOT NULL,
        body_sha256 TEXT NOT NULL,
        objective_id TEXT,
        orchestration_id TEXT,
        created_utc TEXT NOT NULL,
        delivered_utc TEXT,
        status TEXT NOT NULL,
        status_reason TEXT,
        status_utc TEXT NOT NULL,
        UNIQUE (mailbox, ordinal))""",
    """CREATE TABLE IF NOT EXISTS mail_events (
        event_id INTEGER PRIMARY KEY AUTOINCREMENT,
        message_id TEXT NOT NULL,
        status TEXT NOT NULL,
        reason TEXT,
        recorded_utc TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS mail_notices (
        notice_id TEXT PRIMARY KEY,
        sender TEXT NOT NULL,
        scope TEXT NOT NULL,
        target TEXT NOT NULL,
        objective_id TEXT,
        orchestration_id TEXT,
        body TEXT NOT NULL,
        body_sha256 TEXT NOT NULL,
        created_utc TEXT NOT NULL,
        expires_utc TEXT NOT NULL,
        renewals INTEGER NOT NULL DEFAULT 0,
        closed_utc TEXT,
        closed_status TEXT,
        closed_reason TEXT)""",
    """CREATE TABLE IF NOT EXISTS mail_settings (
        objective_id TEXT PRIMARY KEY,
        settings TEXT NOT NULL,
        settings_sha256 TEXT NOT NULL,
        recorded_utc TEXT NOT NULL)""",
)

KINDS = ("QUESTION", "ANSWER", "FORWARD", "SCOPE_REPORT", "SUPPORT_REQUEST",
         "PROGRESS", "HAND_OFF", "NOTICE", "NOTE", "PACE", "DEADLINE")
QUEUED, DELIVERED, ANSWERED, ACKNOWLEDGED = (
    "QUEUED", "DELIVERED", "ANSWERED", "ACKNOWLEDGED")
WITHDRAWN, EXPIRED, REFUSED = "WITHDRAWN", "EXPIRED", "REFUSED"
OPEN = (QUEUED, DELIVERED)
CLOSED = (ANSWERED, ACKNOWLEDGED, WITHDRAWN, EXPIRED, REFUSED)
SCOPES = ("session", "unit", "line", "run")
LIVE_ASSIGNMENTS = ("DISPATCHED", "EXECUTING")
DRIVER, ROUTER = "DRIVER", "ROUTER"
MAX_BODY = 4000
DEFAULTS = {"enabled": True, "notice_hours": 2.0,
            "session_messages": 20, "run_messages": 200,
            "slow_factor": 2.0, "slow_floor_minutes": 90,
            "deadline_marks": [0.5, 0.75]}
# What a session may send, and to whom (PROP-38): its Engineer, its
# Delegator. Each kind to its principal.
SESSION_KINDS = {"QUESTION": "ENGINEER", "SCOPE_REPORT": "ORCHESTRATOR",
                 "SUPPORT_REQUEST": "ORCHESTRATOR", "PROGRESS": "ORCHESTRATOR"}
ENGINEER_KINDS = ("ANSWER", "FORWARD", "NOTICE", "QUESTION")
ORCHESTRATOR_KINDS = ("ANSWER", "NOTICE", "QUESTION", "HAND_OFF")
DRIVER_KINDS = ("PACE", "DEADLINE", "NOTICE")
# I-37: what may never be in a message besides the organization's own
# names (the routing policy's routes, providers, models and the catalog's
# specialists, given to the router).
_CREDENTIAL = re.compile(
    r"(?i)(password\s*[:=]|passwd\s*[:=]|secret\s*[:=]|api[_-]?key\s*[:=]|"
    r"token\s*[:=]|-----BEGIN [A-Z ]*PRIVATE KEY-----|\bsk-[A-Za-z0-9]{16,})")


class MailError(ValueError):
    """A message the router refuses to mint at all (malformed)."""


def _utc(now):
    return now if isinstance(now, str) else now.strftime(
        "%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _parse(stamp):
    text = str(stamp).replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return datetime.strptime(str(stamp)[:19], "%Y-%m-%dT%H:%M:%S").replace(
            tzinfo=timezone.utc)


def _sha(text):
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, default=str)


def principal(kind, ident):
    return "%s@%s" % (kind, ident)


def parse_principal(name):
    """(kind, id) of a mailbox name, or (name, None) for DRIVER, ROUTER
    and anything else."""
    head, sep, tail = str(name or "").partition("@")
    return (head, tail) if sep and tail else (head, None)


def message_id(mailbox, ordinal, sender, kind, in_reply_to, body_sha256):
    return "mm_" + hashlib.sha256(_canonical(
        [mailbox, ordinal, sender, kind, in_reply_to, body_sha256]).encode(
            "utf-8")).hexdigest()[:32]


def ensure(cur):
    for ddl in DDL:
        cur.execute(ddl)


def _has_tables(plan):
    return plan.conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name ="
        " 'mail_messages'").fetchone() is not None


# ------------------------------------------------------------ settings

def fix_settings(plan, objective_id, configured, now):
    """I-48: the objective's mail settings, recorded when its first
    contract is admitted and returned unchanged after. ``configured`` is
    the launch's own (``[mail]`` and ``[support]``), used only the first
    time. Returns (settings, changed): ``changed`` names the keys a later
    launch configured differently, for its start-up line."""
    wanted = dict(DEFAULTS)
    wanted.update({k: v for k, v in (configured or {}).items()
                   if k in DEFAULTS})
    with plan.transaction() as cur:
        ensure(cur)
        row = cur.execute("SELECT settings FROM mail_settings WHERE"
                          " objective_id = ?", (objective_id,)).fetchone()
        if row is None:
            text = _canonical(wanted)
            cur.execute("INSERT INTO mail_settings (objective_id, settings,"
                        " settings_sha256, recorded_utc) VALUES"
                        " (?, ?, ?, ?)",
                        (objective_id, text, _sha(text), _utc(now)))
            return wanted, []
    fixed = json.loads(row["settings"])
    return fixed, sorted(k for k in wanted if wanted[k] != fixed.get(k))


def settings_of(plan, objective_id):
    if not _has_tables(plan):
        return None
    row = plan.conn.execute("SELECT settings FROM mail_settings WHERE"
                            " objective_id = ?", (objective_id,)).fetchone()
    return json.loads(row["settings"]) if row else None


# ---------------------------------------------------------- the directory

def sessions(plan, orchestration_id=None, objective_id=None):
    """The sessions the Taskforce staffed, as the router addresses them:
    {attempt_id, sequence_id, objective_id, orchestration_id, node_id,
    node_key, capability, role, live}. Live while the assignment is
    DISPATCHED or EXECUTING."""
    rows = plan.conn.execute(
        "SELECT pa.attempt_id, pa.sequence_id, pa.objective_id,"
        " pa.capability, pa.role, pa.status, b.node_id, n.node_key,"
        " n.orchestration_id FROM project_assignments pa LEFT JOIN"
        " orchestration_authority_bindings b ON b.sequence_id ="
        " pa.sequence_id LEFT JOIN orchestration_nodes n ON n.node_id ="
        " b.node_id WHERE pa.attempt_id IS NOT NULL ORDER BY"
        " pa.selected_utc, pa.assignment_id").fetchall()
    out = []
    for r in rows:
        r = dict(r)
        if orchestration_id and r["orchestration_id"] != orchestration_id:
            continue
        if objective_id and r["objective_id"] != objective_id:
            continue
        r["live"] = r.pop("status") in LIVE_ASSIGNMENTS
        out.append(r)
    return out


def _session_of(plan, attempt_id):
    for s in sessions(plan):
        if s["attempt_id"] == attempt_id:
            return s
    return None


def _orchestration_objective(plan, orchestration_id):
    row = plan.conn.execute("SELECT objective_id FROM orchestration_runs"
                            " WHERE orchestration_id = ?",
                            (orchestration_id,)).fetchone()
    return row["objective_id"] if row else None


# ---------------------------------------------------------------- router

class Router(object):
    """The one minter of mail (I-36)."""

    def __init__(self, plan, forbidden_words=(), settings=None):
        self.plan = plan
        self.forbidden = sorted({w for w in forbidden_words
                                 if w and len(w) >= 3}, key=len,
                                reverse=True)
        self.settings = dict(DEFAULTS, **(settings or {}))

    # -- what may be said -------------------------------------------------
    def _body_refusal(self, body):
        if not isinstance(body, str) or not body.strip():
            return "a message needs a body"
        if len(body) > MAX_BODY:
            return "a message is at most %d characters" % MAX_BODY
        if _CREDENTIAL.search(body):
            return "a message never carries a credential (I-37)"
        low = body.lower()
        for word in self.forbidden:
            if word.lower() in low:
                return ("a message never names a provider, model, route or"
                        " specialist (I-37)")
        return None

    def _route_refusal(self, sender, recipient, kind, session=None,
                       target=None):
        """Why ``sender`` may not send ``kind`` to ``recipient``, or None.
        ``session`` is the sending session's directory entry; ``target``
        the recipient session's."""
        s_kind, s_id = parse_principal(sender)
        r_kind, r_id = parse_principal(recipient)
        if r_kind not in ("ORCHESTRATOR", "ENGINEER", "SESSION") or \
                r_id is None:
            return "%s is not a principal of the run (I-47)" % recipient
        if s_kind == "SESSION":
            if session is None:
                return "the sending session is not one the Taskforce staffed"
            if kind == "NOTE":
                return "a session-to-session NOTE is not in a first build" \
                       " (OPEN-32)"
            want = SESSION_KINDS.get(kind)
            if want is None:
                return "a session does not send %s" % kind
            if r_kind != want:
                return "a session sends %s to its %s" % (
                    kind, "Engineer" if want == "ENGINEER" else "Delegator")
            if want == "ENGINEER" and r_id != session["objective_id"]:
                return "a session writes only to the Engineer of its" \
                       " objective"
            if want == "ORCHESTRATOR" and \
                    r_id != session["orchestration_id"]:
                return "a session writes only to the Delegator of its run"
            return None
        if s_kind == "ENGINEER":
            if kind not in ENGINEER_KINDS:
                return "the Engineer does not send %s" % kind
            if r_kind == "SESSION":
                if target is None or target["objective_id"] != s_id:
                    return "across objectives"
            elif r_kind == "ORCHESTRATOR":
                if _orchestration_objective(self.plan, r_id) != s_id:
                    return "across objectives"
            else:
                return "the Engineer writes to sessions and the Delegator"
            return None
        if s_kind == "ORCHESTRATOR":
            if kind not in ORCHESTRATOR_KINDS:
                return "the Delegator does not send %s" % kind
            if r_kind == "SESSION":
                if target is None or target["orchestration_id"] != s_id:
                    return "a Delegator writes only to its run's sessions"
            elif r_kind == "ENGINEER":
                if _orchestration_objective(self.plan, s_id) != r_id:
                    return "across objectives"
            else:
                return "the Delegator writes to sessions and the Engineer"
            return None
        if sender == DRIVER:
            if kind not in DRIVER_KINDS:
                return "the driver does not send %s" % kind
            if kind in ("PACE", "DEADLINE") and r_kind != "ORCHESTRATOR":
                return "pace and deadline go to the Delegator"
            return None
        if sender == ROUTER:
            return None if kind == "NOTICE" else "the router sends notices"
        return "%s is not a principal of the run (I-47)" % sender

    # -- minting ------------------------------------------------------------
    def _mint(self, cur, now, mailbox, sender, kind, body, status,
              reason=None, scope=None, notice_id=None, in_reply_to=None,
              objective_id=None, orchestration_id=None):
        last = cur.execute("SELECT message_id, ordinal FROM mail_messages"
                           " WHERE mailbox = ? ORDER BY ordinal DESC LIMIT"
                           " 1", (mailbox,)).fetchone()
        ordinal = (last["ordinal"] + 1) if last else 1
        body_sha = _sha(body)
        mid = message_id(mailbox, ordinal, sender, kind, in_reply_to,
                         body_sha)
        stamp = _utc(now)
        cur.execute(
            "INSERT INTO mail_messages (message_id, mailbox, ordinal,"
            " previous_message_id, sender, recipient, kind, scope,"
            " notice_id, in_reply_to, body, body_sha256, objective_id,"
            " orchestration_id, created_utc, delivered_utc, status,"
            " status_reason, status_utc) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?,"
            " ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?)",
            (mid, mailbox, ordinal, last["message_id"] if last else None,
             sender, mailbox, kind, scope, notice_id, in_reply_to, body,
             body_sha, objective_id, orchestration_id, stamp, status,
             reason, stamp))
        cur.execute("INSERT INTO mail_events (message_id, status, reason,"
                    " recorded_utc) VALUES (?, ?, ?, ?)",
                    (mid, status, reason, stamp))
        return mid

    def _sent_count(self, cur, sender=None, orchestration_id=None):
        """Messages sent and not refused: by one sender, or in one run.
        The router's own word on a refusal counts for neither."""
        if sender is not None:
            return cur.execute("SELECT COUNT(*) FROM mail_messages WHERE"
                               " sender = ? AND status != ?",
                               (sender, REFUSED)).fetchone()[0]
        return cur.execute("SELECT COUNT(*) FROM mail_messages WHERE"
                           " orchestration_id = ? AND status != ? AND"
                           " sender != ?",
                           (orchestration_id, REFUSED, ROUTER)).fetchone()[0]

    def send(self, now, sender, kind, body, recipient=None, scope=None,
             target=None, in_reply_to=None):
        """Send one message: to ``recipient`` (a mailbox), or to a
        ``scope`` (session, unit, line or run) and its ``target`` (an
        attempt id, a node id, "<run>:<capability>:<role>" or a run id).
        Returns {"messages": [ids], "refused": reason or None,
        "notice_id": id or None}. A refusal is recorded and told to a
        sending session as a NOTICE (PROP-38)."""
        if kind not in KINDS:
            raise MailError("unknown kind %r" % (kind,))
        with self.plan.transaction() as cur:
            ensure(cur)
            return self._send(cur, now, sender, kind, body, recipient,
                              scope, target, in_reply_to)

    def _send(self, cur, now, sender, kind, body, recipient, scope, target,
              in_reply_to):
        s_kind, s_id = parse_principal(sender)
        session = _session_of(self.plan, s_id) if s_kind == "SESSION" \
            else None
        run_id = session["orchestration_id"] if session else (
            s_id if s_kind == "ORCHESTRATOR" else None)
        recipients, notice_id = [], None
        refusal = self._body_refusal(body)
        if scope is not None:
            if scope not in SCOPES:
                raise MailError("unknown scope %r" % (scope,))
            if s_kind == "SESSION":
                refusal = refusal or "a session sends to a principal, not" \
                                     " a scope"
            recipients = self._expand(scope, target)
            if run_id is None and recipients:
                run_id = recipients[0]["orchestration_id"]
            if scope != "session" and kind == "NOTICE" and refusal is None:
                notice_id = self._notice(cur, now, sender, scope, target,
                                         body, run_id)
        elif recipient is not None:
            r_kind, r_id = parse_principal(recipient)
            target_session = _session_of(self.plan, r_id) \
                if r_kind == "SESSION" else None
            recipients = [{"mailbox": recipient, "session": target_session}]
        else:
            raise MailError("a message needs a recipient or a scope")
        if not recipients and refusal is None:
            refusal = "no live session in that scope"
        ids, refused = [], refusal
        for r in recipients:
            mailbox = r.get("mailbox") or principal("SESSION",
                                                    r["attempt_id"])
            tgt = r.get("session") if "mailbox" in r else r
            why = refusal or self._route_refusal(sender, mailbox, kind,
                                                 session=session, target=tgt)
            if why is None and tgt is not None and not tgt["live"]:
                ids.append(self._mint(
                    cur, now, mailbox, sender, kind, body, EXPIRED,
                    "the session has finished", scope=scope,
                    notice_id=notice_id, in_reply_to=in_reply_to,
                    objective_id=tgt["objective_id"],
                    orchestration_id=tgt["orchestration_id"]))
                refused = refused or "the session has finished"
                continue
            if why is None:
                limit_run = run_id or (tgt or {}).get("orchestration_id")
                if s_kind == "SESSION" and self._sent_count(
                        cur, sender=sender) >= \
                        self.settings["session_messages"]:
                    why = "the session's mail limit (%d) is spent" % \
                          self.settings["session_messages"]
                elif limit_run and self._sent_count(
                        cur, orchestration_id=limit_run) >= \
                        self.settings["run_messages"]:
                    why = "the run's mail limit (%d) is spent" % \
                          self.settings["run_messages"]
            r_kind, r_id = parse_principal(mailbox)
            objective_id = (tgt or {}).get("objective_id") or (
                r_id if r_kind == "ENGINEER" else (
                    session or {}).get("objective_id") or (
                    _orchestration_objective(self.plan, r_id)
                    if r_kind == "ORCHESTRATOR" else None))
            orchestration_id = (tgt or {}).get("orchestration_id") or (
                r_id if r_kind == "ORCHESTRATOR" else run_id)
            if why is not None:
                ids.append(self._mint(
                    cur, now, mailbox, sender, kind, body, REFUSED, why,
                    scope=scope, notice_id=notice_id,
                    in_reply_to=in_reply_to, objective_id=objective_id,
                    orchestration_id=orchestration_id))
                refused = refused or why
                if s_kind == "SESSION":
                    self._mint(cur, now, sender, ROUTER, "NOTICE",
                               "Your %s to %s was not sent: %s." % (
                                   kind, mailbox.partition("@")[0].title(),
                                   why), QUEUED,
                               objective_id=session["objective_id"],
                               orchestration_id=session["orchestration_id"])
                continue
            ids.append(self._mint(
                cur, now, mailbox, sender, kind, body, QUEUED, scope=scope,
                notice_id=notice_id, in_reply_to=in_reply_to,
                objective_id=objective_id,
                orchestration_id=orchestration_id))
        return {"messages": ids, "refused": refused, "notice_id": notice_id}

    def _expand(self, scope, target):
        """The sessions a scope reaches now."""
        if scope == "session":
            s = _session_of(self.plan, target)
            return [s] if s else []
        if scope == "unit":
            return [s for s in sessions(self.plan)
                    if s["node_id"] == target and s["live"]]
        if scope == "line":
            run, _, line = str(target).partition(":")
            capability, _, role = line.partition(":")
            return [s for s in sessions(self.plan, orchestration_id=run)
                    if s["live"] and s["capability"] == capability
                    and s["role"] == role]
        if scope == "run":
            return [s for s in sessions(self.plan, orchestration_id=target)
                    if s["live"]]
        return []

    # -- notices in effect --------------------------------------------------
    def _notice(self, cur, now, sender, scope, target, body, run_id):
        hours = float(self.settings["notice_hours"])
        created = _utc(now)
        nid = "mn_" + hashlib.sha256(_canonical(
            [sender, scope, target, _sha(body), created]).encode(
                "utf-8")).hexdigest()[:32]
        expires = _utc(_parse(created) + timedelta(hours=hours))
        cur.execute("INSERT OR IGNORE INTO mail_notices (notice_id, sender,"
                    " scope, target, objective_id, orchestration_id, body,"
                    " body_sha256, created_utc, expires_utc) VALUES"
                    " (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (nid, sender, scope, str(target),
                     _orchestration_objective(self.plan, run_id)
                     if run_id else None, run_id, body, _sha(body),
                     created, expires))
        return nid

    def sweep(self, now):
        """Close the notices whose time ran out (EXPIRED, with the
        reason); returns their ids."""
        stamp = _utc(now)
        with self.plan.transaction() as cur:
            ensure(cur)
            due = [r["notice_id"] for r in cur.execute(
                "SELECT notice_id FROM mail_notices WHERE closed_utc IS NULL"
                " AND expires_utc <= ?", (stamp,)).fetchall()]
            for nid in due:
                self._close_notice(cur, stamp, nid, EXPIRED,
                                   "its time ran out")
        return due

    def _close_notice(self, cur, stamp, notice_id, status, reason):
        cur.execute("UPDATE mail_notices SET closed_utc = ?, closed_status"
                    " = ?, closed_reason = ? WHERE notice_id = ? AND"
                    " closed_utc IS NULL",
                    (stamp, status, reason, notice_id))
        for r in cur.execute("SELECT message_id FROM mail_messages WHERE"
                             " notice_id = ? AND status IN (?, ?)",
                             (notice_id,) + OPEN).fetchall():
            self._set(cur, stamp, r["message_id"], status, reason)

    def withdraw(self, now, sender, notice_id, reason):
        """The sender withdraws its notice (WITHDRAWN)."""
        with self.plan.transaction() as cur:
            ensure(cur)
            row = cur.execute("SELECT sender FROM mail_notices WHERE"
                              " notice_id = ?", (notice_id,)).fetchone()
            if row is None or row["sender"] != sender:
                raise MailError("%s has no notice %s" % (sender, notice_id))
            self._close_notice(cur, _utc(now), notice_id, WITHDRAWN,
                               reason or "withdrawn by its sender")

    def renew(self, now, sender, notice_id):
        """Another ``notice_hours`` for a notice still in effect."""
        with self.plan.transaction() as cur:
            ensure(cur)
            row = cur.execute("SELECT * FROM mail_notices WHERE notice_id ="
                              " ? AND closed_utc IS NULL",
                              (notice_id,)).fetchone()
            if row is None or row["sender"] != sender:
                raise MailError("%s has no notice %s in effect"
                                % (sender, notice_id))
            expires = _utc(_parse(_utc(now)) + timedelta(
                hours=float(self.settings["notice_hours"])))
            cur.execute("UPDATE mail_notices SET expires_utc = ?, renewals"
                        " = renewals + 1 WHERE notice_id = ?",
                        (expires, notice_id))
        return expires

    def notices_in_effect(self, now, sender=None, orchestration_id=None):
        """The notices in effect, with the time each has left."""
        if not _has_tables(self.plan):
            return []
        stamp = _utc(now)
        out = []
        for r in self.plan.conn.execute(
                "SELECT * FROM mail_notices WHERE closed_utc IS NULL AND"
                " expires_utc > ? ORDER BY created_utc, notice_id",
                (stamp,)).fetchall():
            if sender and r["sender"] != sender:
                continue
            if orchestration_id and r["orchestration_id"] != \
                    orchestration_id:
                continue
            left = (_parse(r["expires_utc"]) - _parse(stamp)).total_seconds()
            out.append(dict(r, minutes_left=int(left // 60)))
        return out

    def deliver_at_launch(self, now, attempt_id):
        """A session launched while notices of its scope are in effect
        finds them in its inbox (PROP-48): one message per notice, once.
        Returns the ids minted."""
        s = _session_of(self.plan, attempt_id)
        if s is None:
            return []
        mailbox = principal("SESSION", attempt_id)
        ids = []
        for n in self.notices_in_effect(
                now, orchestration_id=s["orchestration_id"]):
            reaches = (n["scope"] == "run" and n["target"] ==
                       s["orchestration_id"]) or (
                n["scope"] == "unit" and n["target"] == s["node_id"]) or (
                n["scope"] == "line" and n["target"] == "%s:%s:%s" % (
                    s["orchestration_id"], s["capability"], s["role"]))
            if not reaches:
                continue
            with self.plan.transaction() as cur:
                ensure(cur)
                if cur.execute("SELECT 1 FROM mail_messages WHERE mailbox ="
                               " ? AND notice_id = ?",
                               (mailbox, n["notice_id"])).fetchone():
                    continue
                ids.append(self._mint(
                    cur, now, mailbox, n["sender"], "NOTICE", n["body"],
                    QUEUED, scope=n["scope"], notice_id=n["notice_id"],
                    objective_id=s["objective_id"],
                    orchestration_id=s["orchestration_id"]))
        return ids

    # -- reading and closing ------------------------------------------------
    def mailbox(self, mailbox, statuses=OPEN):
        if not _has_tables(self.plan):
            return []
        marks = ", ".join("?" for _ in statuses)
        return [dict(r) for r in self.plan.conn.execute(
            "SELECT * FROM mail_messages WHERE mailbox = ? AND status IN"
            " (%s) ORDER BY ordinal" % marks,
            (mailbox,) + tuple(statuses)).fetchall()]

    def _set(self, cur, stamp, message_id, status, reason=None):
        cur.execute("UPDATE mail_messages SET status = ?, status_reason = ?,"
                    " status_utc = ? WHERE message_id = ?",
                    (status, reason, stamp, message_id))
        cur.execute("INSERT INTO mail_events (message_id, status, reason,"
                    " recorded_utc) VALUES (?, ?, ?, ?)",
                    (message_id, status, reason, stamp))

    def delivered(self, now, message_ids):
        """Mark messages delivered: shown to their principal, or written
        to their session's inbox."""
        stamp = _utc(now)
        with self.plan.transaction() as cur:
            ensure(cur)
            for mid in message_ids:
                if cur.execute("SELECT 1 FROM mail_messages WHERE message_id"
                               " = ? AND status = ?",
                               (mid, QUEUED)).fetchone():
                    cur.execute("UPDATE mail_messages SET delivered_utc = ?"
                                " WHERE message_id = ?", (stamp, mid))
                    self._set(cur, stamp, mid, DELIVERED)

    def close(self, now, message_id, status, reason):
        """Close an open message: ANSWERED or ACKNOWLEDGED, with the
        reason (every message is closed by a decision, PROP-40)."""
        if status not in (ANSWERED, ACKNOWLEDGED):
            raise MailError("a decision closes a message ANSWERED or"
                            " ACKNOWLEDGED")
        with self.plan.transaction() as cur:
            ensure(cur)
            row = cur.execute("SELECT status FROM mail_messages WHERE"
                              " message_id = ?", (message_id,)).fetchone()
            if row is None or row["status"] not in OPEN:
                raise MailError("message %s is not open" % message_id)
            self._set(cur, _utc(now), message_id, status, reason)

    def close_run(self, now, orchestration_id, reason="the run reached its"
                                                      " end state"):
        """I-43: at a run's end state its open mail is closed EXPIRED with
        the reason, and its notices with it. Returns the ids closed."""
        if not _has_tables(self.plan):
            return []
        stamp = _utc(now)
        with self.plan.transaction() as cur:
            for n in cur.execute("SELECT notice_id FROM mail_notices WHERE"
                                 " orchestration_id = ? AND closed_utc IS"
                                 " NULL", (orchestration_id,)).fetchall():
                self._close_notice(cur, stamp, n["notice_id"], EXPIRED,
                                   reason)
            open_ = [r["message_id"] for r in cur.execute(
                "SELECT message_id FROM mail_messages WHERE"
                " orchestration_id = ? AND status IN (?, ?)",
                (orchestration_id,) + OPEN).fetchall()]
            for mid in open_:
                self._set(cur, stamp, mid, EXPIRED, reason)
        return open_

    def open_mail(self, orchestration_id):
        """Every message of a run still open, for the closing report."""
        if not _has_tables(self.plan):
            return []
        return [dict(r) for r in self.plan.conn.execute(
            "SELECT message_id, mailbox, sender, kind, status, created_utc"
            " FROM mail_messages WHERE orchestration_id = ? AND status IN"
            " (?, ?) ORDER BY created_utc, message_id",
            (orchestration_id,) + OPEN).fetchall()]


# ------------------------------------------------- pace and deadline

def _minutes(start, end):
    return (_parse(_utc(end)) - _parse(_utc(start))).total_seconds() / 60.0


def pace_signals(plan, orchestration_id, now, launch, settings):
    """PROP-33 (DEC-44): the driver's signals for one run, derived each
    step with no model. SLOW for a running unit whose session has run
    longer than max(slow_factor x the median duration of its finished
    peers, slow_floor_minutes); peers are the run's units with the same
    capability and role (with none finished, only the floor applies).
    DEADLINE for the launch at each mark of its wall bound, naming the
    units still running and what each blocks. Returns [{kind, unit, mark,
    key, body}]: the key (kind, unit and mark, never a clock reading) is
    what is sent once (I-40)."""
    settings = dict(DEFAULTS, **(settings or {}))
    rows = [dict(r) for r in plan.conn.execute(
        "SELECT pa.attempt_id, pa.capability, pa.role, pa.status,"
        " pa.selected_utc, pa.settled_utc, n.node_id, n.node_key FROM"
        " project_assignments pa JOIN orchestration_authority_bindings b ON"
        " b.sequence_id = pa.sequence_id JOIN orchestration_nodes n ON"
        " n.node_id = b.node_id WHERE n.orchestration_id = ?",
        (orchestration_id,)).fetchall()]
    blocks = {}
    for e in plan.conn.execute(
            "SELECT e.source_node_id, t.node_key, t.status FROM"
            " orchestration_edges e JOIN orchestration_nodes t ON t.node_id"
            " = e.target_node_id WHERE e.orchestration_id = ? AND e.status"
            " = 'PENDING'", (orchestration_id,)).fetchall():
        if e["status"] not in ("COMPLETED", "CANCELLED", "SUPERSEDED"):
            blocks.setdefault(e["source_node_id"], []).append(e["node_key"])
    finished = {}
    for r in rows:
        if r["status"] == "SETTLED" and r["settled_utc"]:
            finished.setdefault((r["capability"], r["role"]), []).append(
                _minutes(r["selected_utc"], r["settled_utc"]))
    running = [r for r in rows if r["status"] in LIVE_ASSIGNMENTS]
    out = []
    floor = float(settings["slow_floor_minutes"])
    for r in running:
        peers = sorted(finished.get((r["capability"], r["role"]), []))
        median = None
        if peers:
            mid = len(peers) // 2
            median = peers[mid] if len(peers) % 2 else \
                (peers[mid - 1] + peers[mid]) / 2.0
        threshold = max(float(settings["slow_factor"]) * median, floor) \
            if median is not None else floor
        elapsed = _minutes(r["selected_utc"], now)
        if elapsed <= threshold:
            continue
        blocked = sorted(set(blocks.get(r["node_id"], [])))
        out.append({
            "kind": "PACE", "unit": r["node_key"], "mark": "slow",
            "key": "PACE:%s:slow" % r["node_key"],
            "body": "Unit %s (%s:%s) has run %d minutes; %s, so its mark is"
                    " %d minutes. It blocks %s." % (
                        r["node_key"], r["capability"], r["role"], elapsed,
                        "its finished peers' median is %d minutes" % median
                        if median is not None else "no peer has finished",
                        threshold, ", ".join(blocked) or "nothing")})
    if launch and launch.get("wall_seconds"):
        used = _minutes(launch["started"], now) * 60.0 / float(
            launch["wall_seconds"])
        for mark in sorted(float(m) for m in settings["deadline_marks"]):
            if used < mark:
                continue
            listed = "; ".join("%s (%d minutes, blocks %s)" % (
                r["node_key"], _minutes(r["selected_utc"], now),
                ", ".join(sorted(set(blocks.get(r["node_id"], []))))
                or "nothing") for r in running) or "none"
            out.append({
                "kind": "DEADLINE", "unit": None, "mark": "%g" % mark,
                "key": "DEADLINE:%s:%g" % (launch["started"], mark),
                "body": "This launch has used %d%% of its wall time. Units"
                        " running: %s." % (int(mark * 100), listed)})
    return out


def chain_holds(plan, mailbox):
    """Whether a mailbox's chain is intact: gapless ordinals from 1, each
    naming the one before it, each id its own digest."""
    previous, n = None, 0
    for r in plan.conn.execute("SELECT * FROM mail_messages WHERE mailbox ="
                               " ? ORDER BY ordinal", (mailbox,)).fetchall():
        n += 1
        if r["ordinal"] != n or r["previous_message_id"] != previous or \
                r["message_id"] != message_id(
                    r["mailbox"], r["ordinal"], r["sender"], r["kind"],
                    r["in_reply_to"], r["body_sha256"]) or \
                r["body_sha256"] != _sha(r["body"]):
            return False
        previous = r["message_id"]
    return True
