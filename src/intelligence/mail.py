"""Mail between the organization's principals (design 2026-11-30, revision
3: PROP-37 to PROP-43 and PROP-48, approved as DEC-47 to DEC-53 and DEC-58;
work orders of 2026-12-01: phase 8 of the first, phases 4 to 9 of the
second; D-TF-82).

Mailboxes, one per principal instance, each owned by the role that answers
for what arrives in it:
- ``ORCHESTRATOR@<orchestration_id>``: one Orchestrator run's. It closes
  with the run (its end state, I-43).
- ``ENGINEER@<objective_id>``: the Engineer serving one objective (OPEN-28,
  DEC-51). It outlives the objective's runs, revisions included, and closes
  when the objective completes.
- ``SESSION@<attempt_id>``: one session the Taskforce staffed, seated or
  outside (I-44). It closes with its run.

System principals send and own no mailbox. Each keeps its identity through
routing and evidence:
- ``SYSTEM:DRIVER``: pace and deadline signals (PROP-33);
- ``SYSTEM:TASKFORCE``: staffing signals, and its outbox collector's word
  on a file it could not send;
- ``SYSTEM:VERIFIER``: deterministic evidence for the Engineer, such as an
  environment mismatch;
- ``SYSTEM:ROUTER``: the router's word on a refusal.
There is no mailbox for the Taskforce or a seat (I-45), none for you, and
none for any session the Taskforce did not staff (I-47).

Every message is minted here, chained in its mailbox and recorded before it
is delivered (I-36). A message's id is the sha256 of its mailbox, its
ordinal, its sender, its kind, what it replies to and its body's sha256;
ordinals are gapless per mailbox, and each message names the one before it.

Its lifecycle is ``mail_events``, append-only, each transition one NEXT
allows:
- CREATED: the sender's exact bytes (for a session, the outbox file, kept
  in the store); then ADMITTED or REFUSED by the router.
- For a session: STAGED, written into its inbox (``.autobot/inbox/``), the
  file's exact bytes and sha256 in ``mail_deliveries``; DELIVERED, its
  session runs on that input (launched with it, or live when it was
  written).
- For a role: DELIVERED, its reasoning was asked with the message.
- OBSERVED_READ: a session's transcript shows the message's id and its
  text (the INPUTS_READ rule), read before the Taskforce collects the
  session's outbox, so that a read precedes the answer it led to
  (D-TF-83); a role's reasoning record names the message
  (``mail_reasoning``).
- One disposition, each an action in ``mail_actions`` by the mailbox's
  owner: RESPONDED (a reply that references it was admitted), ACKNOWLEDGED
  (closed with a reason), FORWARDED (sent on with its provenance,
  ``mail_forwards``).
- At the end: EXPIRED (no disposition when its time, its session or its
  mailbox ended), WITHDRAWN (a notice its sender withdrew), or CLOSED (its
  mailbox closed after its disposition, or after its delivery when it asked
  no response).

Who may write to whom (PROP-38): a session to the Engineer of its objective
and the Delegator of its run, and a reply to a message it received; the
Engineer and the Delegator to any session of their objective or run, and to
each other; a forward only through ``forward``, with its provenance. A
session never writes to another session in a first build (OPEN-32).
Refused, recorded with the reason and told to the sender: across
objectives, to a finished session (EXPIRED), to anyone who is not a
principal of the run, over the limits (20 sent per session, 200 per run by
default). No message names a provider, model, route or specialist, or
carries a credential (I-37). Nothing waits on mail (I-39).

Scopes (PROP-48): a session, a unit (its live session), a line of work
(every live session of one capability and role in a run) or a run (every
live session of it). The router expands a scope to session mailboxes and
records one message per session. A NOTICE to a unit, a line or a run stays
in effect until its sender withdraws it, its time runs out (``notice_hours``
after it was sent, 2 by default; a renewal opens a new interval of that
length, ``mail_notice_intervals``), or the run reaches its end state
(I-43). A session of that scope launched while it is in effect finds it in
its inbox at launch.

An objective's mail settings are fixed when its first contract is frozen,
and every later launch uses the recorded values (I-48).

Tables (intelligence.db), created on first use as the terminal ledger's
are: mail_messages, mail_events, mail_notices, mail_notice_intervals,
mail_settings, mail_deliveries, mail_collections, mail_forwards,
mail_actions, mail_reasoning.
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
        subject TEXT,
        urgency TEXT,
        refs TEXT,
        requires_response INTEGER NOT NULL DEFAULT 0,
        sender_binding TEXT,
        forward_of TEXT,
        origin TEXT,
        UNIQUE (mailbox, ordinal))""",
    """CREATE TABLE IF NOT EXISTS mail_events (
        event_id INTEGER PRIMARY KEY AUTOINCREMENT,
        message_id TEXT NOT NULL,
        status TEXT NOT NULL,
        reason TEXT,
        recorded_utc TEXT NOT NULL,
        actor TEXT,
        evidence TEXT)""",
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
    """CREATE TABLE IF NOT EXISTS mail_notice_intervals (
        notice_id TEXT NOT NULL,
        start_utc TEXT NOT NULL,
        end_utc TEXT NOT NULL,
        kind TEXT NOT NULL,
        PRIMARY KEY (notice_id, start_utc))""",
    """CREATE TABLE IF NOT EXISTS mail_settings (
        objective_id TEXT PRIMARY KEY,
        settings TEXT NOT NULL,
        settings_sha256 TEXT NOT NULL,
        recorded_utc TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS mail_deliveries (
        delivery_id TEXT PRIMARY KEY,
        message_id TEXT NOT NULL,
        attempt_id TEXT NOT NULL,
        call_id TEXT,
        mode TEXT NOT NULL,
        file_name TEXT NOT NULL,
        delivery_sha256 TEXT NOT NULL,
        address TEXT,
        index_sha256 TEXT,
        index_address TEXT,
        staged_utc TEXT NOT NULL,
        delivered_utc TEXT,
        UNIQUE (message_id, attempt_id))""",
    """CREATE TABLE IF NOT EXISTS mail_collections (
        collection_id TEXT PRIMARY KEY,
        attempt_id TEXT NOT NULL,
        call_id TEXT,
        file_name TEXT NOT NULL,
        file_sha256 TEXT NOT NULL,
        address TEXT,
        collected_utc TEXT NOT NULL,
        verdict TEXT NOT NULL,
        reason TEXT,
        message_id TEXT,
        UNIQUE (attempt_id, file_sha256))""",
    """CREATE TABLE IF NOT EXISTS mail_forwards (
        forward_id TEXT PRIMARY KEY,
        original_message_id TEXT NOT NULL,
        original_sender TEXT NOT NULL,
        original_recipient TEXT NOT NULL,
        original_body_sha256 TEXT NOT NULL,
        forwarded_by TEXT NOT NULL,
        destination TEXT NOT NULL,
        reason TEXT NOT NULL,
        forward_message_id TEXT NOT NULL,
        reasoning_id TEXT,
        created_utc TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS mail_actions (
        action_id TEXT PRIMARY KEY,
        message_id TEXT NOT NULL,
        mailbox TEXT NOT NULL,
        actor TEXT NOT NULL,
        reasoning_id TEXT,
        action TEXT NOT NULL,
        outgoing_message_id TEXT,
        content_sha256 TEXT,
        recipient TEXT,
        reason TEXT,
        effect TEXT,
        created_utc TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS mail_reasoning (
        reasoning_id TEXT PRIMARY KEY,
        input_digest TEXT NOT NULL,
        role TEXT NOT NULL,
        mailbox TEXT NOT NULL,
        address TEXT NOT NULL,
        message_ids TEXT NOT NULL,
        recorded_utc TEXT NOT NULL,
        UNIQUE (input_digest, mailbox))""",
)
# Columns a table made by an earlier build lacks (cf27fa9 had none of them).
UPGRADES = {
    "mail_messages": (("subject", "TEXT"), ("urgency", "TEXT"),
                      ("refs", "TEXT"),
                      ("requires_response", "INTEGER NOT NULL DEFAULT 0"),
                      ("sender_binding", "TEXT"), ("forward_of", "TEXT"),
                      ("origin", "TEXT")),
    "mail_events": (("actor", "TEXT"), ("evidence", "TEXT")),
}

KINDS = ("QUESTION", "ANSWER", "DECLINE", "FORWARD", "SCOPE_REPORT",
         "SUPPORT_REQUEST", "PROGRESS", "HAND_OFF", "NOTICE", "NOTE", "PACE",
         "DEADLINE")
# The kinds that ask for a response unless their sender says otherwise.
ASKING = ("QUESTION", "SUPPORT_REQUEST")

CREATED, ADMITTED, STAGED, DELIVERED = (
    "CREATED", "ADMITTED", "STAGED", "DELIVERED")
OBSERVED_READ, RESPONDED, ACKNOWLEDGED, FORWARDED = (
    "OBSERVED_READ", "RESPONDED", "ACKNOWLEDGED", "FORWARDED")
EXPIRED, WITHDRAWN, REFUSED, CLOSED = (
    "EXPIRED", "WITHDRAWN", "REFUSED", "CLOSED")
# The names of the first build (cf27fa9, 71a57f9).
QUEUED, ANSWERED = ADMITTED, RESPONDED
OPEN = (ADMITTED, STAGED, DELIVERED, OBSERVED_READ)
DISPOSED = (RESPONDED, ACKNOWLEDGED, FORWARDED)
FINAL = (EXPIRED, WITHDRAWN, REFUSED, CLOSED)
STATUSES = (CREATED,) + OPEN + DISPOSED + FINAL
# Each status, and the statuses that may follow it.
NEXT = {
    None: (CREATED,),
    CREATED: (ADMITTED, REFUSED, EXPIRED),
    ADMITTED: (STAGED, DELIVERED, EXPIRED, WITHDRAWN),
    STAGED: (DELIVERED, EXPIRED, WITHDRAWN),
    DELIVERED: (OBSERVED_READ,) + DISPOSED + (EXPIRED, WITHDRAWN, CLOSED),
    OBSERVED_READ: DISPOSED + (EXPIRED, WITHDRAWN, CLOSED),
    RESPONDED: (CLOSED,), ACKNOWLEDGED: (CLOSED,), FORWARDED: (CLOSED,),
    EXPIRED: (), WITHDRAWN: (), REFUSED: (), CLOSED: (),
}

SCOPES = ("session", "unit", "line", "run")
LIVE_ASSIGNMENTS = ("DISPATCHED", "EXECUTING")
SYSTEM_DRIVER = "SYSTEM:DRIVER"
SYSTEM_TASKFORCE = "SYSTEM:TASKFORCE"
SYSTEM_VERIFIER = "SYSTEM:VERIFIER"
SYSTEM_ROUTER = "SYSTEM:ROUTER"
SYSTEM_PRINCIPALS = (SYSTEM_DRIVER, SYSTEM_TASKFORCE, SYSTEM_VERIFIER,
                     SYSTEM_ROUTER)
DRIVER, ROUTER = SYSTEM_DRIVER, SYSTEM_ROUTER
MAX_BODY = 4000
MAX_SUBJECT = 200
DEFAULTS = {"enabled": True, "notice_hours": 2.0,
            "session_messages": 20, "run_messages": 200,
            "mail_answers": 20,
            "slow_factor": 2.0, "slow_floor_minutes": 90,
            "deadline_marks": [0.5, 0.75]}
# What a session may send, and to whom (PROP-38): its Engineer, its
# Delegator. Each kind to its principal; an ANSWER only as a reply.
SESSION_KINDS = {"QUESTION": "ENGINEER", "SCOPE_REPORT": "ORCHESTRATOR",
                 "SUPPORT_REQUEST": "ORCHESTRATOR", "PROGRESS": "ORCHESTRATOR"}
ENGINEER_KINDS = ("ANSWER", "DECLINE", "NOTICE", "QUESTION")
ORCHESTRATOR_KINDS = ("ANSWER", "NOTICE", "QUESTION", "HAND_OFF")
# What each system principal says, and to which kind of mailbox.
SYSTEM_ROUTES = {
    SYSTEM_DRIVER: {"PACE": ("ORCHESTRATOR",), "DEADLINE": ("ORCHESTRATOR",),
                    "NOTICE": ("ORCHESTRATOR", "SESSION")},
    SYSTEM_TASKFORCE: {"NOTICE": ("ORCHESTRATOR", "SESSION")},
    SYSTEM_VERIFIER: {"NOTICE": ("ENGINEER", "ORCHESTRATOR")},
    SYSTEM_ROUTER: {"NOTICE": ("SESSION",)},
}
# I-37: what may never be in a message besides the organization's own
# names (the routing policy's routes, providers, models and the catalog's
# specialists, given to the router).
_CREDENTIAL = re.compile(
    r"(?i)(password\s*[:=]|passwd\s*[:=]|secret\s*[:=]|api[_-]?key\s*[:=]|"
    r"token\s*[:=]|-----BEGIN [A-Z ]*PRIVATE KEY-----|\bsk-[A-Za-z0-9]{16,})")
_MESSAGE_ID = re.compile(r"^mm_[0-9a-f]{32}$")

# Where a session's mail lives in its working directory (PROP-39).
INBOX_DIR = (".autobot", "inbox")
OUTBOX_DIR = (".autobot", "outbox")
INDEX_FILE = "INDEX.json"
MESSAGE_SCHEMA = "autobot.mail.message/v1"
INDEX_SCHEMA = "autobot.mail.inbox/v1"
OUTBOX_SCHEMA = "autobot.mail.outbox/v1"
OUTBOX_TYPES = ("QUESTION", "SCOPE_REPORT", "SUPPORT_REQUEST", "PROGRESS",
                "ANSWER")
OUTBOX_KEYS = ("type", "to", "subject", "body", "in_reply_to", "urgency",
               "refs", "schema")
# Keys a session may write that are never trusted: the collector binds the
# sender from the assignment, and keeps what was claimed in the origin.
CLAIMED_KEYS = ("from", "sender")
URGENCIES = ("normal", "high")
# MAIL_READ (PROP-43): a message was read when its id and this share of its
# body's lines appear in its session's transcript (the INPUTS_READ rule).
READ_SHARE = 0.95


class MailError(ValueError):
    """A message the router refuses to mint at all (malformed), or a
    transition its lifecycle does not allow."""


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


def sha_bytes(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, default=str)


def _json(value):
    return None if value is None else _canonical(value)


def principal(kind, ident):
    return "%s@%s" % (kind, ident)


def parse_principal(name):
    """(kind, id) of a mailbox name, or (name, None) for a system principal
    and anything else."""
    head, sep, tail = str(name or "").partition("@")
    return (head, tail) if sep and tail else (head, None)


def is_system(name):
    return name in SYSTEM_PRINCIPALS


def message_id(mailbox, ordinal, sender, kind, in_reply_to, body_sha256):
    return "mm_" + hashlib.sha256(_canonical(
        [mailbox, ordinal, sender, kind, in_reply_to, body_sha256]).encode(
            "utf-8")).hexdigest()[:32]


def ensure(cur):
    for ddl in DDL:
        cur.execute(ddl)
    for table, columns in UPGRADES.items():
        have = {r[1] for r in cur.execute("PRAGMA table_info(%s)" % table)}
        for name, kind in columns:
            if name not in have:
                cur.execute("ALTER TABLE %s ADD COLUMN %s %s"
                            % (table, name, kind))


def _has_tables(plan):
    return plan.conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name ="
        " 'mail_messages'").fetchone() is not None


# ------------------------------------------------------------ settings

def fix_settings(plan, objective_id, configured, now):
    """I-48: the objective's mail settings, recorded when its first
    contract is frozen and returned unchanged after. ``configured`` is the
    launch's own (``[mail]``), used only the first time. Returns
    (settings, changed): ``changed`` names the keys a later launch
    configured differently, for its start-up line."""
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
    fixed = dict(DEFAULTS, **json.loads(row["settings"]))
    return fixed, sorted(k for k in wanted if wanted[k] != fixed.get(k))


def settings_of(plan, objective_id):
    if not _has_tables(plan):
        return None
    row = plan.conn.execute("SELECT settings FROM mail_settings WHERE"
                            " objective_id = ?", (objective_id,)).fetchone()
    return dict(DEFAULTS, **json.loads(row["settings"])) if row else None


def enabled_for(plan, objective_id, configured, now):
    """Whether the objective's contracts carry the mail clause: its fixed
    settings, fixed now from ``configured`` when it has none (I-48)."""
    settings, _changed = fix_settings(plan, objective_id, configured, now)
    return bool(settings.get("enabled"))


# ---------------------------------------------------------- the directory

def sessions(plan, orchestration_id=None, objective_id=None):
    """The sessions the Taskforce staffed, as the router addresses them:
    {attempt_id, assignment_id, sequence_id, objective_id,
    orchestration_id, node_id, node_key, capability, role, live}. Live
    while the assignment is DISPATCHED or EXECUTING."""
    rows = plan.conn.execute(
        "SELECT pa.attempt_id, pa.assignment_id, pa.sequence_id,"
        " pa.objective_id, pa.capability, pa.role, pa.status, b.node_id,"
        " n.node_key, n.orchestration_id FROM project_assignments pa LEFT"
        " JOIN orchestration_authority_bindings b ON b.sequence_id ="
        " pa.sequence_id LEFT JOIN orchestration_nodes n ON n.node_id ="
        " b.node_id WHERE pa.attempt_id IS NOT NULL ORDER BY"
        " pa.selected_utc, pa.assignment_id").fetchall()
    out, seen = [], set()
    for r in rows:
        r = dict(r)
        if r["attempt_id"] in seen:
            continue
        seen.add(r["attempt_id"])
        if orchestration_id and r["orchestration_id"] != orchestration_id:
            continue
        if objective_id and r["objective_id"] != objective_id:
            continue
        r["live"] = r.pop("status") in LIVE_ASSIGNMENTS
        out.append(r)
    return out


def session_of(plan, attempt_id):
    for s in sessions(plan):
        if s["attempt_id"] == attempt_id:
            return s
    return None


_session_of = session_of


def _orchestration_objective(plan, orchestration_id):
    row = plan.conn.execute("SELECT objective_id FROM orchestration_runs"
                            " WHERE orchestration_id = ?",
                            (orchestration_id,)).fetchone()
    return row["objective_id"] if row else None


def owner_of(plan, mailbox):
    """The (objective_id, orchestration_id) a mailbox belongs to, or None
    when it names no principal of the organization."""
    kind, ident = parse_principal(mailbox)
    if kind == "ENGINEER" and ident:
        return ident, None
    if kind == "ORCHESTRATOR" and ident:
        objective = _orchestration_objective(plan, ident)
        return (objective, ident) if objective else None
    if kind == "SESSION" and ident:
        s = session_of(plan, ident)
        return (s["objective_id"], s["orchestration_id"]) if s else None
    return None


# ---------------------------------------------------------------- router

class Router(object):
    """The one minter of mail (I-36), and the keeper of its lifecycle."""

    def __init__(self, plan, forbidden_words=(), settings=None, store=None):
        self.plan = plan
        self.forbidden = sorted({w for w in forbidden_words
                                 if w and len(w) >= 3}, key=len,
                                reverse=True)
        self.settings = dict(DEFAULTS, **(settings or {}))
        self.store = store

    # -- what may be said -------------------------------------------------
    def _body_refusal(self, body, subject=None):
        if not isinstance(body, str) or not body.strip():
            return "a message needs a body"
        if len(body) > MAX_BODY:
            return "a message is at most %d characters" % MAX_BODY
        if subject is not None and (not isinstance(subject, str) or
                                    len(subject) > MAX_SUBJECT):
            return "a subject is text of at most %d characters" % MAX_SUBJECT
        text = body + "\n" + (subject or "")
        if _CREDENTIAL.search(text):
            return "a message never carries a credential (I-37)"
        low = text.lower()
        for word in self.forbidden:
            if word.lower() in low:
                return ("a message never names a provider, model, route or"
                        " specialist (I-37)")
        return None

    def _route_refusal(self, sender, recipient, kind, session=None,
                       target=None, parent=None):
        """Why ``sender`` may not send ``kind`` to ``recipient``, or None.
        ``session`` is the sending session's directory entry; ``target``
        the recipient session's; ``parent`` the message replied to."""
        s_kind, s_id = parse_principal(sender)
        r_kind, r_id = parse_principal(recipient)
        if r_kind not in ("ORCHESTRATOR", "ENGINEER", "SESSION") or \
                r_id is None:
            return "%s is not a principal of the run (I-47)" % recipient
        if kind == "FORWARD":
            return "a forward is sent only with its provenance (forward)"
        if s_kind == "SESSION":
            if session is None:
                return "the sending session is not one the Taskforce staffed"
            if kind == "NOTE" or r_kind == "SESSION":
                return "a session-to-session message is not in a first" \
                       " build (OPEN-32)"
            if kind == "ANSWER":
                if parent is None:
                    return "a session answers only a message it received"
                want = r_kind
            else:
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
        if sender in SYSTEM_ROUTES:
            allowed = SYSTEM_ROUTES[sender].get(kind)
            if allowed is None:
                return "%s does not send %s" % (sender, kind)
            if r_kind not in allowed:
                return "%s sends %s only to %s" % (
                    sender, kind, " or ".join(a.lower() for a in allowed))
            return None
        return "%s is not a principal of the run (I-47)" % sender

    # -- the lifecycle --------------------------------------------------------
    def _event(self, cur, stamp, message_id, status, reason=None,
               actor=None, evidence=None):
        cur.execute("INSERT INTO mail_events (message_id, status, reason,"
                    " recorded_utc, actor, evidence) VALUES (?, ?, ?, ?, ?,"
                    " ?)", (message_id, status, reason, stamp, actor,
                            _json(evidence)))

    def _set(self, cur, stamp, message_id, status, reason=None, actor=None,
             evidence=None):
        row = cur.execute("SELECT status FROM mail_messages WHERE"
                          " message_id = ?", (message_id,)).fetchone()
        if row is None:
            raise MailError("no message %s" % message_id)
        if status not in NEXT.get(row["status"], ()):
            raise MailError("message %s is %s; it cannot become %s" % (
                message_id, row["status"], status))
        cur.execute("UPDATE mail_messages SET status = ?, status_reason = ?,"
                    " status_utc = ? WHERE message_id = ?",
                    (status, reason, stamp, message_id))
        self._event(cur, stamp, message_id, status, reason, actor, evidence)

    def _mint(self, cur, now, mailbox, sender, kind, body, status,
              reason=None, scope=None, notice_id=None, in_reply_to=None,
              objective_id=None, orchestration_id=None, subject=None,
              urgency=None, refs=None, requires_response=None,
              sender_binding=None, forward_of=None, origin=None):
        """One message, CREATED from its sender's bytes and then given
        ``status`` (ADMITTED, REFUSED or EXPIRED) with ``reason``."""
        last = cur.execute("SELECT message_id, ordinal FROM mail_messages"
                           " WHERE mailbox = ? ORDER BY ordinal DESC LIMIT"
                           " 1", (mailbox,)).fetchone()
        ordinal = (last["ordinal"] + 1) if last else 1
        body_sha = _sha(body)
        mid = message_id(mailbox, ordinal, sender, kind, in_reply_to,
                         body_sha)
        stamp = _utc(now)
        if requires_response is None:
            requires_response = kind in ASKING
        cur.execute(
            "INSERT INTO mail_messages (message_id, mailbox, ordinal,"
            " previous_message_id, sender, recipient, kind, scope,"
            " notice_id, in_reply_to, body, body_sha256, objective_id,"
            " orchestration_id, created_utc, delivered_utc, status,"
            " status_reason, status_utc, subject, urgency, refs,"
            " requires_response, sender_binding, forward_of, origin) VALUES"
            " (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, NULL, ?,"
            " ?, ?, ?, ?, ?, ?, ?)",
            (mid, mailbox, ordinal, last["message_id"] if last else None,
             sender, mailbox, kind, scope, notice_id, in_reply_to, body,
             body_sha, objective_id, orchestration_id, stamp, CREATED,
             stamp, subject, urgency, _json(refs),
             1 if requires_response else 0, _json(sender_binding),
             forward_of, _json(origin)))
        self._event(cur, stamp, mid, CREATED, None, sender,
                    {"body_sha256": body_sha, "origin": origin})
        self._set(cur, stamp, mid, status, reason, actor=SYSTEM_ROUTER)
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
                           (orchestration_id, REFUSED, SYSTEM_ROUTER)
                           ).fetchone()[0]

    def _record_action(self, cur, stamp, message_id, mailbox, actor,
                       action, reasoning_id=None, outgoing=None,
                       content_sha256=None, recipient=None, reason=None,
                       effect=None):
        aid = "ma_" + hashlib.sha256(_canonical(
            [message_id, actor, action, outgoing, reasoning_id,
             stamp]).encode("utf-8")).hexdigest()[:32]
        cur.execute("INSERT OR IGNORE INTO mail_actions (action_id,"
                    " message_id, mailbox, actor, reasoning_id, action,"
                    " outgoing_message_id, content_sha256, recipient, reason,"
                    " effect, created_utc) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?,"
                    " ?, ?, ?)",
                    (aid, message_id, mailbox, actor, reasoning_id, action,
                     outgoing, content_sha256, recipient, reason,
                     _json(effect), stamp))
        return aid

    # -- sending --------------------------------------------------------------
    def send(self, now, sender, kind, body, recipient=None, scope=None,
             target=None, in_reply_to=None, subject=None, urgency=None,
             refs=None, requires_response=None, sender_binding=None,
             origin=None, action=None, reasoning_id=None,
             action_reason=None):
        """Send one message: to ``recipient`` (a mailbox), or to a
        ``scope`` (session, unit, line or run) and its ``target`` (an
        attempt id, a node id, "<run>:<capability>:<role>" or a run id). A
        reply (``in_reply_to``) answers a message in the sender's own
        mailbox and goes to whoever sent it; a reply to a forward goes to
        the message's first sender. An admitted reply disposes of its
        message (RESPONDED, with the replier's ``action`` recorded).
        Returns {"messages": [ids], "refused": reason or None,
        "notice_id": id or None}. A refusal is recorded and told to a
        sending session as a NOTICE (PROP-38)."""
        if kind not in KINDS:
            raise MailError("unknown kind %r" % (kind,))
        with self.plan.transaction() as cur:
            ensure(cur)
            return self._send(cur, now, sender, kind, body, recipient,
                              scope, target, in_reply_to, subject, urgency,
                              refs, requires_response, sender_binding,
                              origin, action, reasoning_id, action_reason)

    def _reply_target(self, cur, parent):
        """Who a reply to ``parent`` goes to: its sender, or for a forward
        the forwarded message's first sender."""
        if parent["kind"] == "FORWARD" and parent["forward_of"]:
            first = cur.execute("SELECT sender FROM mail_messages WHERE"
                                " message_id = ?",
                                (parent["forward_of"],)).fetchone()
            if first is not None:
                return first["sender"]
        return parent["sender"]

    def _send(self, cur, now, sender, kind, body, recipient, scope, target,
              in_reply_to, subject=None, urgency=None, refs=None,
              requires_response=None, sender_binding=None, origin=None,
              action=None, reasoning_id=None, action_reason=None):
        s_kind, s_id = parse_principal(sender)
        session = session_of(self.plan, s_id) if s_kind == "SESSION" \
            else None
        run_id = session["orchestration_id"] if session else (
            s_id if s_kind == "ORCHESTRATOR" else None)
        recipients, notice_id = [], None
        refusal = self._body_refusal(body, subject)
        if urgency is not None and urgency not in URGENCIES:
            refusal = refusal or "urgency is one of %s" % ", ".join(URGENCIES)
        parent = None
        if in_reply_to is not None:
            parent = cur.execute("SELECT * FROM mail_messages WHERE"
                                 " message_id = ?",
                                 (in_reply_to,)).fetchone()
            if parent is None:
                refusal = refusal or "no message %s to reply to" % in_reply_to
            elif parent["mailbox"] != sender:
                refusal = refusal or ("a reply answers a message in the"
                                      " replier's own mailbox")
            else:
                to = self._reply_target(cur, parent)
                if is_system(to):
                    # No mailbox to record it in: refused, not minted.
                    refusal = refusal or ("a message from %s takes no reply"
                                          % to)
                    to = None
                elif recipient is not None and recipient != to:
                    refusal = refusal or "a reply goes to %s" % to
                recipient = to
            if parent is None or parent["mailbox"] != sender:
                recipient = None if refusal else recipient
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
            target_session = session_of(self.plan, r_id) \
                if r_kind == "SESSION" else None
            recipients = [{"mailbox": recipient, "session": target_session}]
        elif refusal is None:
            raise MailError("a message needs a recipient or a scope")
        else:
            # A reply to nothing it could answer: no mailbox to record it
            # in. The sending session is told.
            if s_kind == "SESSION" and session is not None:
                self._mint(cur, now, sender, SYSTEM_ROUTER, "NOTICE",
                           "Your %s was not sent: %s." % (kind, refusal),
                           ADMITTED, objective_id=session["objective_id"],
                           orchestration_id=session["orchestration_id"])
            return {"messages": [], "refused": refusal, "notice_id": None}
        if not recipients and refusal is None:
            refusal = "no live session in that scope"
        extra = dict(subject=subject, urgency=urgency, refs=refs,
                     requires_response=requires_response,
                     sender_binding=sender_binding, origin=origin)
        ids, refused = [], refusal
        for r in recipients:
            mailbox = r.get("mailbox") or principal("SESSION",
                                                    r["attempt_id"])
            tgt = r.get("session") if "mailbox" in r else r
            why = refusal or self._route_refusal(sender, mailbox, kind,
                                                 session=session, target=tgt,
                                                 parent=parent)
            owner = owner_of(self.plan, mailbox)
            if why is None and owner is None:
                why = "%s is not a principal of the run (I-47)" % mailbox
            objective_id, orchestration_id = owner or (None, None)
            if parse_principal(mailbox)[0] == "ENGINEER":
                # The Engineer's mailbox belongs to the objective; the run a
                # message came from is kept for the record.
                orchestration_id = (tgt or {}).get("orchestration_id") or \
                    run_id
            if why is None and tgt is not None and not tgt["live"]:
                ids.append(self._mint(
                    cur, now, mailbox, sender, kind, body, EXPIRED,
                    "the session has finished", scope=scope,
                    notice_id=notice_id, in_reply_to=in_reply_to,
                    objective_id=objective_id,
                    orchestration_id=orchestration_id, **extra))
                refused = refused or "the session has finished"
                continue
            if why is None:
                limit_run = run_id or orchestration_id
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
            if why is not None:
                ids.append(self._mint(
                    cur, now, mailbox, sender, kind, body, REFUSED, why,
                    scope=scope, notice_id=notice_id,
                    in_reply_to=in_reply_to, objective_id=objective_id,
                    orchestration_id=orchestration_id, **extra))
                refused = refused or why
                if s_kind == "SESSION":
                    self._mint(cur, now, sender, SYSTEM_ROUTER, "NOTICE",
                               "Your %s to %s was not sent: %s." % (
                                   kind, mailbox.partition("@")[0].title(),
                                   why), ADMITTED,
                               objective_id=session["objective_id"],
                               orchestration_id=session["orchestration_id"])
                continue
            mid = self._mint(
                cur, now, mailbox, sender, kind, body, ADMITTED, scope=scope,
                notice_id=notice_id, in_reply_to=in_reply_to,
                objective_id=objective_id,
                orchestration_id=orchestration_id, **extra)
            ids.append(mid)
            if parent is not None:
                stamp = _utc(now)
                self._record_action(
                    cur, stamp, parent["message_id"], parent["mailbox"],
                    sender, action or "REPLY", reasoning_id=reasoning_id,
                    outgoing=mid, content_sha256=_sha(body),
                    recipient=mailbox, reason=action_reason)
                if parent["status"] in OPEN:
                    if parent["status"] in (ADMITTED, STAGED):
                        # Answered before it was shown: shown now.
                        self._set(cur, stamp, parent["message_id"],
                                  DELIVERED, "answered by its recipient",
                                  actor=sender)
                    self._set(cur, stamp, parent["message_id"], RESPONDED,
                              "answered by %s" % mid, actor=sender,
                              evidence={"reply": mid,
                                        "action": action or "REPLY"})
        return {"messages": ids, "refused": refused, "notice_id": notice_id}

    def _expand(self, scope, target):
        """The sessions a scope reaches now."""
        if scope == "session":
            s = session_of(self.plan, target)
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

    # -- forwarding (with provenance) -------------------------------------
    def forward(self, now, forwarder, message_id, destination, reason,
                reasoning_id=None):
        """A role sends a message of its own mailbox on to the other role:
        the Engineer to the Delegator of the message's run (or its
        objective's run), a Delegator to the Engineer of its objective. The
        forward is a new message in the destination's mailbox, kind
        FORWARD, with the original's body byte for byte; ``mail_forwards``
        keeps the original's id, sender, recipient and body sha256, the
        forwarder, the destination, the reason and the reasoning that
        decided it. The original, unchanged, becomes FORWARDED. Returns
        {"forward_id", "message_id"}."""
        if not (isinstance(reason, str) and reason.strip()):
            raise MailError("a forward needs its reason")
        stamp = _utc(now)
        with self.plan.transaction() as cur:
            ensure(cur)
            orig = cur.execute("SELECT * FROM mail_messages WHERE"
                               " message_id = ?", (message_id,)).fetchone()
            if orig is None or orig["mailbox"] != forwarder:
                raise MailError("%s holds no message %s" % (forwarder,
                                                            message_id))
            if orig["status"] not in OPEN:
                raise MailError("message %s is %s, not open" % (
                    message_id, orig["status"]))
            f_kind, f_id = parse_principal(forwarder)
            d_kind, d_id = parse_principal(destination)
            if f_kind == "ENGINEER" and d_kind == "ORCHESTRATOR":
                ok = _orchestration_objective(self.plan, d_id) == f_id
            elif f_kind == "ORCHESTRATOR" and d_kind == "ENGINEER":
                ok = _orchestration_objective(self.plan, f_id) == d_id
            else:
                ok = False
            if not ok:
                raise MailError(
                    "a forward goes from the Engineer to its objective's"
                    " Delegator, or from a Delegator to its objective's"
                    " Engineer")
            objective_id, orchestration_id = owner_of(self.plan,
                                                      destination)
            if d_kind == "ENGINEER":
                orchestration_id = orig["orchestration_id"]
            if orchestration_id and self._sent_count(
                    cur, orchestration_id=orchestration_id) >= \
                    self.settings["run_messages"]:
                raise MailError("the run's mail limit (%d) is spent"
                                % self.settings["run_messages"])
            if orig["status"] in (ADMITTED, STAGED):
                self._set(cur, stamp, message_id, DELIVERED,
                          "forwarded by its recipient", actor=forwarder)
            subject = orig["subject"] or "%s from %s" % (orig["kind"],
                                                         orig["sender"])
            fwd = self._mint(
                cur, now, destination, forwarder, "FORWARD", orig["body"],
                ADMITTED, objective_id=objective_id,
                orchestration_id=orchestration_id,
                subject=("Fwd: " + subject)[:MAX_SUBJECT],
                urgency=orig["urgency"], refs=json.loads(orig["refs"])
                if orig["refs"] else None,
                requires_response=bool(orig["requires_response"]),
                forward_of=message_id,
                origin={"kind": "forward", "of": message_id,
                        "reasoning_id": reasoning_id})
            forward_id = "mf_" + hashlib.sha256(_canonical(
                [message_id, forwarder, destination, fwd]).encode(
                    "utf-8")).hexdigest()[:32]
            cur.execute("INSERT INTO mail_forwards (forward_id,"
                        " original_message_id, original_sender,"
                        " original_recipient, original_body_sha256,"
                        " forwarded_by, destination, reason,"
                        " forward_message_id, reasoning_id, created_utc)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (forward_id, message_id, orig["sender"],
                         orig["recipient"], orig["body_sha256"], forwarder,
                         destination, reason, fwd, reasoning_id, stamp))
            self._record_action(cur, stamp, message_id, forwarder,
                                forwarder, "FORWARD",
                                reasoning_id=reasoning_id, outgoing=fwd,
                                content_sha256=orig["body_sha256"],
                                recipient=destination, reason=reason,
                                effect={"forward_id": forward_id})
            self._set(cur, stamp, message_id, FORWARDED, reason,
                      actor=forwarder,
                      evidence={"forward_id": forward_id,
                                "forward_message_id": fwd,
                                "destination": destination})
        return {"forward_id": forward_id, "message_id": fwd}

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
        cur.execute("INSERT OR IGNORE INTO mail_notice_intervals"
                    " (notice_id, start_utc, end_utc, kind) VALUES"
                    " (?, ?, ?, 'SENT')", (nid, created, expires))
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
        """A notice stops being in effect; its copies not yet delivered
        (or still awaiting the response it asked) take ``status``. Returns
        the ids of the copies it closed."""
        cur.execute("UPDATE mail_notices SET closed_utc = ?, closed_status"
                    " = ?, closed_reason = ? WHERE notice_id = ? AND"
                    " closed_utc IS NULL",
                    (stamp, status, reason, notice_id))
        closed = []
        for r in cur.execute("SELECT message_id, status, requires_response"
                             " FROM mail_messages WHERE notice_id = ? AND"
                             " status IN (?, ?, ?, ?)",
                             (notice_id,) + OPEN).fetchall():
            if status == EXPIRED and r["status"] in (
                    DELIVERED, OBSERVED_READ) and \
                    not r["requires_response"]:
                # A copy its session was given has done its work: kept as
                # delivered (or read) until its mailbox closes.
                continue
            self._set(cur, stamp, r["message_id"], status, reason,
                      actor=SYSTEM_ROUTER if status == EXPIRED else None)
            closed.append(r["message_id"])
        return closed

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
        """Another ``notice_hours`` for a notice still in effect: a new
        interval from now."""
        stamp = _utc(now)
        with self.plan.transaction() as cur:
            ensure(cur)
            row = cur.execute("SELECT * FROM mail_notices WHERE notice_id ="
                              " ? AND closed_utc IS NULL",
                              (notice_id,)).fetchone()
            if row is None or row["sender"] != sender:
                raise MailError("%s has no notice %s in effect"
                                % (sender, notice_id))
            expires = _utc(_parse(stamp) + timedelta(
                hours=float(self.settings["notice_hours"])))
            cur.execute("UPDATE mail_notices SET expires_utc = ?, renewals"
                        " = renewals + 1 WHERE notice_id = ?",
                        (expires, notice_id))
            cur.execute("INSERT OR IGNORE INTO mail_notice_intervals"
                        " (notice_id, start_utc, end_utc, kind) VALUES"
                        " (?, ?, ?, 'RENEWED')", (notice_id, stamp, expires))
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
        s = session_of(self.plan, attempt_id)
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
                    ADMITTED, scope=n["scope"], notice_id=n["notice_id"],
                    objective_id=s["objective_id"],
                    orchestration_id=s["orchestration_id"],
                    origin={"kind": "notice", "notice_id": n["notice_id"],
                            "at_launch": True}))
        return ids

    # -- a session's inbox (PROP-39) ----------------------------------------
    def project_inbox(self, now, attempt_id, call_id=None, mode="LAUNCH"):
        """Stage a session's new mail: each ADMITTED message of its mailbox
        as one file, ``<ordinal>-<kind>.json``, its exact bytes kept in the
        store and their sha256 in ``mail_deliveries`` (STAGED), with
        ``INDEX.json`` listing every message its inbox holds. ``mode`` is
        LAUNCH (written when the session is launched) or LIVE (written into
        a running session's inbox). Returns {"files": [(name, bytes)],
        "message_ids": [...]} with names relative to the inbox, or an empty
        list of files when there is nothing new."""
        s = session_of(self.plan, attempt_id)
        if s is None or not _has_tables(self.plan):
            return {"files": [], "message_ids": []}
        mailbox = principal("SESSION", attempt_id)
        stamp = _utc(now)
        files, staged = [], []
        with self.plan.transaction() as cur:
            ensure(cur)
            fresh = cur.execute("SELECT * FROM mail_messages WHERE mailbox ="
                                " ? AND status = ? ORDER BY ordinal",
                                (mailbox, ADMITTED)).fetchall()
            if not fresh:
                return {"files": [], "message_ids": []}
            for m in fresh:
                data = render_message(m, s, self._notice_expiry(
                    cur, m["notice_id"]))
                name = message_file(m)
                files.append((name, data))
                staged.append((m, name, data))
            index = [dict(r) for r in cur.execute(
                "SELECT m.ordinal, m.message_id, m.kind, d.file_name,"
                " d.delivery_sha256, m.requires_response, m.in_reply_to FROM"
                " mail_deliveries d JOIN mail_messages m ON m.message_id ="
                " d.message_id WHERE d.attempt_id = ? ORDER BY m.ordinal",
                (attempt_id,)).fetchall()]
            index += [{"ordinal": m["ordinal"], "message_id": m["message_id"],
                       "kind": m["kind"], "file_name": name,
                       "delivery_sha256": sha_bytes(data),
                       "requires_response": m["requires_response"],
                       "in_reply_to": m["in_reply_to"]}
                      for m, name, data in staged]
            index_bytes = render_index(mailbox, index)
            index_sha = sha_bytes(index_bytes)
            index_address = self.store.put(index_bytes) \
                if self.store is not None else None
            files.append((INDEX_FILE, index_bytes))
            for m, name, data in staged:
                address = self.store.put(data) \
                    if self.store is not None else None
                did = "md_" + hashlib.sha256(_canonical(
                    [m["message_id"], attempt_id]).encode(
                        "utf-8")).hexdigest()[:32]
                cur.execute("INSERT INTO mail_deliveries (delivery_id,"
                            " message_id, attempt_id, call_id, mode,"
                            " file_name, delivery_sha256, address,"
                            " index_sha256, index_address, staged_utc)"
                            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (did, m["message_id"], attempt_id, call_id, mode,
                             name, sha_bytes(data), address, index_sha,
                             index_address, stamp))
                self._set(cur, stamp, m["message_id"], STAGED,
                          "written into the session's inbox",
                          actor=SYSTEM_TASKFORCE,
                          evidence={"delivery_id": did, "file": name,
                                    "delivery_sha256": sha_bytes(data),
                                    "address": address,
                                    "index_sha256": index_sha,
                                    "mode": mode})
        return {"files": files, "message_ids": [m["message_id"]
                                                for m, _n, _d in staged]}

    def _notice_expiry(self, cur, notice_id):
        if not notice_id:
            return None
        row = cur.execute("SELECT expires_utc FROM mail_notices WHERE"
                          " notice_id = ?", (notice_id,)).fetchone()
        return row["expires_utc"] if row else None

    def session_delivered(self, now, attempt_id, message_ids,
                          reason="its session runs on this input"):
        """The staged messages reached their session: launched with them,
        or written into its running workspace (DELIVERED)."""
        stamp = _utc(now)
        with self.plan.transaction() as cur:
            ensure(cur)
            for mid in message_ids:
                row = cur.execute("SELECT status FROM mail_messages WHERE"
                                  " message_id = ?", (mid,)).fetchone()
                if row is None or row["status"] != STAGED:
                    continue
                cur.execute("UPDATE mail_deliveries SET delivered_utc = ?"
                            " WHERE message_id = ? AND attempt_id = ?",
                            (stamp, mid, attempt_id))
                cur.execute("UPDATE mail_messages SET delivered_utc = ?"
                            " WHERE message_id = ?", (stamp, mid))
                self._set(cur, stamp, mid, DELIVERED, reason,
                          actor=SYSTEM_TASKFORCE,
                          evidence={"attempt_id": attempt_id})

    def unstaged(self, now, attempt_id, message_ids, reason):
        """Staged messages whose session never ran on them (EXPIRED)."""
        stamp = _utc(now)
        with self.plan.transaction() as cur:
            ensure(cur)
            for mid in message_ids:
                row = cur.execute("SELECT status FROM mail_messages WHERE"
                                  " message_id = ?", (mid,)).fetchone()
                if row is not None and row["status"] == STAGED:
                    self._set(cur, stamp, mid, EXPIRED, reason,
                              actor=SYSTEM_TASKFORCE)

    # -- a session's outbox (PROP-39) ---------------------------------------
    def collect_outbox(self, now, attempt_id, call_id, files):
        """The Taskforce's collector: each file a session wrote in its
        outbox, as (name, bytes). Every file is kept in the store with its
        sha256 (``mail_collections``), whatever becomes of it; a file
        collected before (the same bytes) is passed over. A file that is
        not a message envelope is INVALID and the session is told why. A
        valid one is sent with its sender bound from the assignment, never
        from what the file claims, and is ADMITTED or REFUSED. Returns one
        {"file", "verdict", "reason", "message_id"} per new file."""
        s = session_of(self.plan, attempt_id)
        out = []
        if s is None:
            return out
        sender = principal("SESSION", attempt_id)
        binding = {"attempt_id": attempt_id,
                   "assignment_id": s.get("assignment_id"),
                   "sequence_id": s.get("sequence_id"), "call_id": call_id,
                   "unit": s.get("node_key")}
        for name, data in files:
            file_sha = sha_bytes(data)
            stamp = _utc(now)
            with self.plan.transaction() as cur:
                ensure(cur)
                if cur.execute("SELECT 1 FROM mail_collections WHERE"
                               " attempt_id = ? AND file_sha256 = ?",
                               (attempt_id, file_sha)).fetchone():
                    out.append({"file": name, "verdict": "DUPLICATE",
                                "reason": "collected before",
                                "message_id": None})
                    continue
                address = self.store.put(data) \
                    if self.store is not None else None
                env, why = parse_envelope(data)
                origin = {"kind": "outbox", "file": name,
                          "file_sha256": file_sha, "address": address}
                if env is not None and env.get("claimed"):
                    origin["claimed"] = env["claimed"]
                mid, verdict = None, "INVALID"
                if why is None:
                    to = env.get("to")
                    recipient = None
                    if to == "ENGINEER":
                        recipient = principal("ENGINEER", s["objective_id"])
                    elif to == "ORCHESTRATOR":
                        recipient = principal("ORCHESTRATOR",
                                              s["orchestration_id"])
                    result = self._send(
                        cur, now, sender, env["type"], env["body"],
                        recipient, None, None, env.get("in_reply_to"),
                        subject=env.get("subject"),
                        urgency=env.get("urgency"), refs=env.get("refs"),
                        sender_binding=binding, origin=origin,
                        action="REPLY")
                    mid = result["messages"][0] if result["messages"] \
                        else None
                    why = result["refused"]
                    verdict = "REFUSED" if why else "ADMITTED"
                else:
                    self._mint(cur, now, sender, SYSTEM_TASKFORCE, "NOTICE",
                               "Your outbox file %s was not sent: %s." % (
                                   name, why), ADMITTED,
                               objective_id=s["objective_id"],
                               orchestration_id=s["orchestration_id"],
                               origin={"kind": "collector", "file": name,
                                       "file_sha256": file_sha})
                cid = "mc_" + hashlib.sha256(_canonical(
                    [attempt_id, file_sha]).encode("utf-8")).hexdigest()[:32]
                cur.execute("INSERT INTO mail_collections (collection_id,"
                            " attempt_id, call_id, file_name, file_sha256,"
                            " address, collected_utc, verdict, reason,"
                            " message_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?,"
                            " ?)", (cid, attempt_id, call_id, name, file_sha,
                                    address, stamp, verdict, why, mid))
                out.append({"file": name, "verdict": verdict,
                            "reason": why, "message_id": mid})
        return out

    # -- reading ------------------------------------------------------------
    def observe_session_reads(self, now, attempt_id, transcript,
                              transcript_address=None, live=False):
        """OBSERVED_READ for each message delivered to a session whose id
        and at least READ_SHARE of its body's lines appear in the text of
        the session's transcript (``transcript``: its bytes). At the
        session's end the transcript is the witness admitted for it
        (``transcript_address``). While it runs (``live``) it is the
        provider's record as it stands, before the Taskforce collects the
        session's outbox: an answer disposes of what it answers, and no
        read can be recorded after that (D-TF-83). Either way the evidence
        names the bytes read (``transcript_prefix``: their length and
        sha256), with which the admitted witness must begin. Returns the
        ids marked."""
        corpus = transcript_text(transcript)
        if corpus is None or not _has_tables(self.plan):
            return []
        data = transcript if isinstance(transcript, bytes) else str(
            transcript).encode("utf-8")
        prefix = {"bytes": len(data), "sha256": sha_bytes(data)}
        mailbox = principal("SESSION", attempt_id)
        stamp = _utc(now)
        marked = []
        with self.plan.transaction() as cur:
            ensure(cur)
            for m in cur.execute("SELECT * FROM mail_messages WHERE mailbox"
                                 " = ? AND status = ? ORDER BY ordinal",
                                 (mailbox, DELIVERED)).fetchall():
                seen, total = read_evidence(m["message_id"], m["body"],
                                            corpus)
                if total and m["message_id"] in corpus and \
                        seen >= READ_SHARE * total:
                    self._set(cur, stamp, m["message_id"], OBSERVED_READ,
                              "its text is in the session's transcript",
                              actor=mailbox,
                              evidence={"transcript": None if live
                                        else transcript_address,
                                        "transcript_prefix": prefix,
                                        "observed": "LIVE" if live
                                        else "AT_COLLECTION",
                                        "lines_seen": seen,
                                        "lines_total": total,
                                        "rule": "the message id and %d%% of"
                                                " its body's lines" % int(
                                                    READ_SHARE * 100)})
                    marked.append(m["message_id"])
        return marked

    def record_reasoning(self, now, role, mailbox, input_digest, record):
        """A role's reasoning over its mail: ``record`` (plain data naming
        each message it was shown) kept in the store and in
        ``mail_reasoning``. Returns (reasoning_id, address); recording the
        same reasoning twice records it once."""
        data = (_canonical(record) + "\n").encode("utf-8")
        address = self.store.put(data) if self.store is not None else \
            sha_bytes(data)
        rid = "mr_" + hashlib.sha256(_canonical(
            [role, mailbox, input_digest]).encode("utf-8")).hexdigest()[:32]
        ids = [m.get("message_id") for m in record.get("messages") or []]
        with self.plan.transaction() as cur:
            ensure(cur)
            cur.execute("INSERT OR IGNORE INTO mail_reasoning (reasoning_id,"
                        " input_digest, role, mailbox, address, message_ids,"
                        " recorded_utc) VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (rid, input_digest, role, mailbox, address,
                         _canonical(ids), _utc(now)))
        return rid, address

    def observed_by_role(self, now, mailbox, message_ids, reasoning_id,
                         address):
        """The role whose mailbox holds these messages was asked with them
        (DELIVERED) and its reasoning record names them (OBSERVED_READ)."""
        stamp = _utc(now)
        marked = []
        with self.plan.transaction() as cur:
            ensure(cur)
            for mid in message_ids:
                row = cur.execute("SELECT status, mailbox FROM mail_messages"
                                  " WHERE message_id = ?", (mid,)).fetchone()
                if row is None or row["mailbox"] != mailbox:
                    continue
                evidence = {"reasoning_id": reasoning_id,
                            "address": address}
                if row["status"] in (ADMITTED, STAGED):
                    cur.execute("UPDATE mail_messages SET delivered_utc = ?"
                                " WHERE message_id = ?", (stamp, mid))
                    self._set(cur, stamp, mid, DELIVERED,
                              "shown to its role's reasoning", actor=mailbox,
                              evidence=evidence)
                if row["status"] in (ADMITTED, STAGED, DELIVERED):
                    self._set(cur, stamp, mid, OBSERVED_READ,
                              "named by its role's reasoning record",
                              actor=mailbox, evidence=evidence)
                    marked.append(mid)
        return marked

    # -- the mailboxes ------------------------------------------------------
    def mailbox(self, mailbox, statuses=OPEN):
        if not _has_tables(self.plan):
            return []
        marks = ", ".join("?" for _ in statuses)
        return [dict(r) for r in self.plan.conn.execute(
            "SELECT * FROM mail_messages WHERE mailbox = ? AND status IN"
            " (%s) ORDER BY ordinal" % marks,
            (mailbox,) + tuple(statuses)).fetchall()]

    def delivered(self, now, message_ids, actor=None, evidence=None):
        """Messages shown to their role (DELIVERED)."""
        stamp = _utc(now)
        with self.plan.transaction() as cur:
            ensure(cur)
            for mid in message_ids:
                if cur.execute("SELECT 1 FROM mail_messages WHERE message_id"
                               " = ? AND status IN (?, ?)",
                               (mid, ADMITTED, STAGED)).fetchone():
                    cur.execute("UPDATE mail_messages SET delivered_utc = ?"
                                " WHERE message_id = ?", (stamp, mid))
                    self._set(cur, stamp, mid, DELIVERED, actor=actor,
                              evidence=evidence)

    def close(self, now, message_id, status, reason, actor=None,
              reasoning_id=None, action=None):
        """Close an open message by its mailbox's owner: ACKNOWLEDGED with
        the reason (or RESPONDED, the name the first build gave an
        answered message), recorded as an action of ``actor``."""
        if status not in (RESPONDED, ACKNOWLEDGED):
            raise MailError("a decision closes a message RESPONDED or"
                            " ACKNOWLEDGED")
        stamp = _utc(now)
        with self.plan.transaction() as cur:
            ensure(cur)
            row = cur.execute("SELECT status, mailbox FROM mail_messages"
                              " WHERE message_id = ?",
                              (message_id,)).fetchone()
            if row is None or row["status"] not in OPEN:
                raise MailError("message %s is not open" % message_id)
            actor = actor or row["mailbox"]
            if actor != row["mailbox"]:
                raise MailError("only %s closes its messages"
                                % row["mailbox"])
            if row["status"] in (ADMITTED, STAGED):
                self._set(cur, stamp, message_id, DELIVERED,
                          "closed by its recipient", actor=actor)
            self._record_action(cur, stamp, message_id, row["mailbox"],
                                actor, action or (
                                    "ACKNOWLEDGE" if status == ACKNOWLEDGED
                                    else "ANSWER"),
                                reasoning_id=reasoning_id, reason=reason)
            self._set(cur, stamp, message_id, status, reason, actor=actor,
                      evidence={"reasoning_id": reasoning_id}
                      if reasoning_id else None)

    def _close_box(self, cur, stamp, box, reason):
        """A mailbox closes: each message disposed of, or delivered when it
        asked no response, is CLOSED; each still awaiting a disposition is
        EXPIRED, outstanding. Returns (closed, expired) ids."""
        closed, expired = [], []
        for r in cur.execute("SELECT message_id, status, requires_response"
                             " FROM mail_messages WHERE mailbox = ? ORDER BY"
                             " ordinal", (box,)).fetchall():
            if r["status"] in FINAL or r["status"] == CREATED:
                continue
            if r["status"] in DISPOSED or (
                    r["status"] in (DELIVERED, OBSERVED_READ) and
                    not r["requires_response"]):
                self._set(cur, stamp, r["message_id"], CLOSED, reason,
                          actor=SYSTEM_ROUTER)
                closed.append(r["message_id"])
            else:
                self._set(cur, stamp, r["message_id"], EXPIRED,
                          "%s; outstanding" % reason, actor=SYSTEM_ROUTER)
                expired.append(r["message_id"])
        return closed, expired

    def close_run(self, now, orchestration_id, reason="the run reached its"
                                                      " end state"):
        """I-43: at a run's end state its notices close, and so do the
        mailboxes it owns: its Delegator's and its sessions'. The Engineer's
        mailbox belongs to the objective and stays open. Returns the ids
        that were still awaiting a disposition (now EXPIRED)."""
        if not _has_tables(self.plan):
            return []
        stamp = _utc(now)
        expired = []
        with self.plan.transaction() as cur:
            ensure(cur)
            for n in cur.execute("SELECT notice_id FROM mail_notices WHERE"
                                 " orchestration_id = ? AND closed_utc IS"
                                 " NULL", (orchestration_id,)).fetchall():
                expired += self._close_notice(cur, stamp, n["notice_id"],
                                              EXPIRED, reason)
            boxes = [principal("ORCHESTRATOR", orchestration_id)] + [
                principal("SESSION", s["attempt_id"])
                for s in sessions(self.plan,
                                  orchestration_id=orchestration_id)]
            for box in boxes:
                expired += self._close_box(cur, stamp, box, reason)[1]
        return expired

    def close_objective(self, now, objective_id,
                        reason="the objective completed"):
        """The Engineer's mailbox closes with its objective. Returns the
        ids that were still awaiting a disposition (now EXPIRED)."""
        if not _has_tables(self.plan):
            return []
        with self.plan.transaction() as cur:
            ensure(cur)
            return self._close_box(cur, _utc(now),
                                   principal("ENGINEER", objective_id),
                                   reason)[1]

    def _run_boxes(self, orchestration_id):
        return [principal("ORCHESTRATOR", orchestration_id)] + [
            principal("SESSION", s["attempt_id"])
            for s in sessions(self.plan, orchestration_id=orchestration_id)]

    def open_mail(self, orchestration_id):
        """Every message of a run's own mailboxes still open, for the
        closing report."""
        if not _has_tables(self.plan):
            return []
        boxes = self._run_boxes(orchestration_id)
        marks = ", ".join("?" for _ in boxes)
        return [dict(r) for r in self.plan.conn.execute(
            "SELECT message_id, mailbox, sender, kind, status, created_utc"
            " FROM mail_messages WHERE mailbox IN (%s) AND status IN"
            " (?, ?, ?, ?) ORDER BY created_utc, message_id" % marks,
            tuple(boxes) + OPEN).fetchall()]

    def closing_report(self, orchestration_id=None, objective_id=None):
        """Each message of a run's mailboxes, or of an objective's Engineer
        mailbox, with its final disposition (the last status before
        CLOSED), and the outstanding ones (EXPIRED with none)."""
        if not _has_tables(self.plan):
            return {"messages": [], "outstanding": []}
        boxes = self._run_boxes(orchestration_id) if orchestration_id \
            else [principal("ENGINEER", objective_id)]
        rows = []
        for box in boxes:
            for m in self.plan.conn.execute(
                    "SELECT message_id, mailbox, sender, kind, status,"
                    " status_reason FROM mail_messages WHERE mailbox = ?"
                    " ORDER BY ordinal", (box,)).fetchall():
                statuses = [e["status"] for e in self.plan.conn.execute(
                    "SELECT status FROM mail_events WHERE message_id = ?"
                    " ORDER BY event_id", (m["message_id"],)).fetchall()]
                final = [s for s in statuses if s != CLOSED]
                rows.append(dict(m, disposition=final[-1] if final
                                 else m["status"]))
        return {"messages": rows,
                "outstanding": [r for r in rows if r["status"] == EXPIRED
                                and r["disposition"] == EXPIRED]}


# ---------------------------------------------- inbox and outbox formats

def message_file(m):
    return "%04d-%s.json" % (m["ordinal"], str(m["kind"]).lower())


def render_message(m, session, expires_utc=None):
    """One message as its session's inbox holds it: canonical JSON bytes
    naming the message, its sender and recipient, its objective, run, unit
    and assignment, when it was made and (a notice) when it stops being in
    effect, and its body's sha256. What the file's own bytes hash to is
    the delivery sha256, kept in the index and in ``mail_deliveries``."""
    data = {"schema": MESSAGE_SCHEMA,
            "message_id": m["message_id"], "ordinal": m["ordinal"],
            "mailbox": m["mailbox"], "sender": m["sender"],
            "recipient": m["recipient"], "kind": m["kind"],
            "subject": m["subject"], "body": m["body"],
            "in_reply_to": m["in_reply_to"], "forward_of": m["forward_of"],
            "requires_response": bool(m["requires_response"]),
            "objective_id": m["objective_id"],
            "orchestration_id": m["orchestration_id"],
            "unit": (session or {}).get("node_key"),
            "assignment_id": (session or {}).get("assignment_id"),
            "created_utc": m["created_utc"], "expires_utc": expires_utc,
            "content_sha256": m["body_sha256"]}
    if m["requires_response"]:
        data["respond"] = (
            "Write one file in .autobot/outbox/ (any name ending in .json)"
            ' with {"type": "ANSWER", "in_reply_to": "%s", "body": "<your'
            ' answer>"}.' % m["message_id"])
    return (json.dumps(data, sort_keys=True, indent=1, ensure_ascii=False)
            + "\n").encode("utf-8")


def render_index(mailbox, entries):
    data = {"schema": INDEX_SCHEMA, "mailbox": mailbox,
            "newest_ordinal": max([e["ordinal"] for e in entries] or [0]),
            "messages": [{"ordinal": e["ordinal"],
                          "message_id": e["message_id"], "kind": e["kind"],
                          "file": e["file_name"],
                          "sha256": e["delivery_sha256"],
                          "requires_response": bool(e["requires_response"]),
                          "in_reply_to": e["in_reply_to"]}
                         for e in entries]}
    return (json.dumps(data, sort_keys=True, indent=1, ensure_ascii=False)
            + "\n").encode("utf-8")


def parse_envelope(data):
    """A session's outbox file as a message envelope, or (None, why).
    {"type", "to", "subject", "body", "in_reply_to", "urgency", "refs"}:
    type is one of OUTBOX_TYPES; to is ENGINEER or ORCHESTRATOR (an ANSWER
    goes to whoever sent what it answers and needs in_reply_to); refs names
    units and artifacts. A "from" or "sender" the file states is kept as
    claimed and never used."""
    try:
        raw = json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError):
        return None, "the file is not one JSON object"
    if not isinstance(raw, dict):
        return None, "the file is not one JSON object"
    unknown = sorted(k for k in raw if k not in OUTBOX_KEYS + CLAIMED_KEYS)
    if unknown:
        return None, "unknown keys: %s" % ", ".join(unknown)
    env = {"claimed": {k: raw[k] for k in CLAIMED_KEYS if k in raw}}
    kind = raw.get("type")
    if kind not in OUTBOX_TYPES:
        return None, "type is one of %s" % ", ".join(OUTBOX_TYPES)
    env["type"] = kind
    to = raw.get("to")
    if kind == "ANSWER":
        if not isinstance(raw.get("in_reply_to"), str):
            return None, "an ANSWER needs in_reply_to"
        if to is not None and to not in ("ENGINEER", "ORCHESTRATOR"):
            return None, "to is ENGINEER or ORCHESTRATOR"
    elif to not in ("ENGINEER", "ORCHESTRATOR"):
        return None, "to is ENGINEER or ORCHESTRATOR"
    env["to"] = None if kind == "ANSWER" else to
    body = raw.get("body")
    if not (isinstance(body, str) and body.strip()):
        return None, "body is the message's text"
    env["body"] = body
    for key, limit in (("subject", MAX_SUBJECT),):
        if raw.get(key) is not None:
            if not isinstance(raw[key], str) or len(raw[key]) > limit:
                return None, "%s is text of at most %d characters" % (
                    key, limit)
            env[key] = raw[key]
    if raw.get("in_reply_to") is not None:
        if not (isinstance(raw["in_reply_to"], str) and
                _MESSAGE_ID.match(raw["in_reply_to"])):
            return None, "in_reply_to is a message id (mm_...)"
        env["in_reply_to"] = raw["in_reply_to"]
    if raw.get("urgency") is not None:
        if raw["urgency"] not in URGENCIES:
            return None, "urgency is one of %s" % ", ".join(URGENCIES)
        env["urgency"] = raw["urgency"]
    refs = raw.get("refs")
    if refs is not None:
        if not isinstance(refs, dict) or any(
                k not in ("units", "artifacts") for k in refs) or any(
                not isinstance(v, list) or len(v) > 20 or any(
                    not isinstance(x, str) or len(x) > 200 for x in v)
                for v in refs.values()):
            return None, ("refs is {\"units\": [...], \"artifacts\":"
                          " [...]}, each a list of at most 20 names")
        env["refs"] = refs
    return env, None


# ------------------------------------------------------ read evidence

def _strings(value, out):
    if isinstance(value, str):
        out.append(value)
    elif isinstance(value, dict):
        for v in value.values():
            _strings(v, out)
    elif isinstance(value, list):
        for v in value:
            _strings(v, out)


def fold(text):
    return " ".join(str(text).split())


def transcript_text(data):
    """Every string a transcript holds, one per line, whitespace folded: a
    JSON document or JSON lines (a Codex rollout, a Claude Code session).
    None for no transcript or a compressed one."""
    if not data or data[:4] == b"\x28\xb5\x2f\xfd":
        return None
    text = data.decode("utf-8", "replace") if isinstance(data, bytes) \
        else str(data)
    strings = []
    try:
        _strings(json.loads(text), strings)
    except ValueError:
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                _strings(json.loads(line), strings)
            except ValueError:
                strings.append(line)
    return "\n".join(fold(s) for s in strings)


def read_evidence(message_id, body, corpus):
    """(lines seen, lines in all) of a message body's non-empty lines,
    folded, in a transcript's folded text: as the line reads, or as the
    message file writes it inside its JSON string (quotes and backslashes
    escaped), since a session may show the file as it is."""
    lines = [fold(line) for line in str(body).splitlines() if fold(line)]
    seen = sum(1 for line in lines if line in corpus or json.dumps(
        line, ensure_ascii=False)[1:-1] in corpus)
    return seen, len(lines)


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


def lifecycle_holds(plan, message_id_):
    """Whether a message's events follow NEXT from CREATED, and its row's
    status is its last event's."""
    previous = None
    for e in plan.conn.execute("SELECT status FROM mail_events WHERE"
                               " message_id = ? ORDER BY event_id",
                               (message_id_,)).fetchall():
        if e["status"] not in NEXT.get(previous, ()):
            return False
        previous = e["status"]
    row = plan.conn.execute("SELECT status FROM mail_messages WHERE"
                            " message_id = ?", (message_id_,)).fetchone()
    return row is not None and row["status"] == previous
