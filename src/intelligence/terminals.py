"""The CODEAPI terminals the organization lends to its sessions (DEC-43).

Built at your word (B21, 2026-11-28: "Yes, build all four") after pilot 3.
Run 2 and pilot 3 left ten CODEAPI terminals open in the swarm-coordinator
window, one per session that read the catalog; the objective said the
operator closes them after the run, and nobody did. Closing one is the
risk: on 2026-11-28 a terminal's DELETE was followed 0.7 s later by the
window's extension host dying of heap corruption (0xC0000374), and every
terminal in it died too, the operator's own included
(``prompts.TERMINAL_BRIDGE_RULES``).

**The ledger.** A terminal enters it when a session reports it (its final
response's ``AUTOBOT_TERMINAL: <port> <id>`` line, read at collection) or
when you adopt one (``taskforce --adopt-terminal PORT:ID``). The driver
never calls CODEAPI: every request to it stays a gated command of a
session, with its evidence.

**Lending.** A governed read-only assignment is lent one terminal at
launch, named in its working directory's ``.autobot/inputs/TERMINAL.md``:
the most recently reported terminal not retired whose holder's attempt is
no longer live. One holder at a time; the pool grows only when every
terminal is held, so it settles at the peak number of sessions that read
at once. The session checks the terminal itself (a prompt after the last
finish marker) and creates its own when the lent one is busy or gone.

**Reports.** At collection the attempt's lease ends, and the terminal its
session reports is recorded, added or refreshed. When that is not the one
lent to it, the lent one is retired, with the report as its reason. Nothing
is ever closed.
"""

from .facts import LIVE_ATTEMPT_STATES

DDL = """CREATE TABLE IF NOT EXISTS codeapi_terminals (
    port INTEGER NOT NULL,
    terminal_id TEXT NOT NULL,
    added_utc TEXT NOT NULL,
    added_by TEXT NOT NULL,
    last_reported_utc TEXT NOT NULL,
    last_reported_by TEXT,
    holder_attempt TEXT,
    lent_utc TEXT,
    retired_utc TEXT,
    retired_reason TEXT,
    PRIMARY KEY (port, terminal_id))"""

_ORDER = " ORDER BY last_reported_utc DESC, port, terminal_id"


class TerminalError(ValueError):
    """A terminal named in a form the ledger cannot hold."""


def _ensure(cur):
    cur.execute(DDL)


def _key(port, terminal_id):
    import re
    try:
        port = int(port)
    except (TypeError, ValueError):
        raise TerminalError("a port is a number: %r" % (port,))
    if not 0 < port < 65536:
        raise TerminalError("a port is 1 to 65535: %d" % port)
    if not isinstance(terminal_id, str) or \
            re.match(r"^t[0-9a-z]{4,32}$", terminal_id) is None:
        raise TerminalError("a CODEAPI terminal id looks like tmx0ddv1o9:"
                            " %r" % (terminal_id,))
    return port, terminal_id


def _live(ro, attempt_id):
    if ro is None or not attempt_id:
        return False
    row = ro.execute("SELECT state FROM attempts WHERE attempt_id = ?",
                     (attempt_id,)).fetchone()
    return row is not None and row[0] in LIVE_ATTEMPT_STATES


def ledger(plan):
    """Every terminal the organization knows of: the ones it can lend
    first, newest report first, then the retired ones."""
    with plan.transaction() as cur:
        _ensure(cur)
        rows = cur.execute(
            "SELECT * FROM codeapi_terminals ORDER BY retired_utc IS NOT"
            " NULL, last_reported_utc DESC, port, terminal_id").fetchall()
    return [dict(r) for r in rows]


def adopt(plan, port, terminal_id, now, by="operator"):
    """Add one terminal you name to the ledger (or return a retired one to
    it). Returns its row."""
    port, terminal_id = _key(port, terminal_id)
    with plan.transaction() as cur:
        _ensure(cur)
        cur.execute(
            "INSERT OR IGNORE INTO codeapi_terminals (port, terminal_id,"
            " added_utc, added_by, last_reported_utc, last_reported_by)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (port, terminal_id, now, by, now, by))
        cur.execute(
            "UPDATE codeapi_terminals SET retired_utc = NULL, retired_reason"
            " = NULL, last_reported_utc = ?, last_reported_by = ? WHERE port"
            " = ? AND terminal_id = ?", (now, by, port, terminal_id))
        row = cur.execute("SELECT * FROM codeapi_terminals WHERE port = ?"
                          " AND terminal_id = ?",
                          (port, terminal_id)).fetchone()
    return dict(row)


def lend(plan, ro, attempt_id, now):
    """Lend one terminal to an attempt: the one it already holds, else the
    most recently reported one not retired whose holder is no longer live.
    None when every terminal is held (the session creates its own)."""
    with plan.transaction() as cur:
        _ensure(cur)
        held = cur.execute(
            "SELECT * FROM codeapi_terminals WHERE holder_attempt = ? AND"
            " retired_utc IS NULL", (attempt_id,)).fetchone()
        if held is not None:
            return dict(held)
        for row in cur.execute("SELECT * FROM codeapi_terminals WHERE"
                               " retired_utc IS NULL" + _ORDER).fetchall():
            if row["holder_attempt"] and _live(ro, row["holder_attempt"]):
                continue
            cur.execute(
                "UPDATE codeapi_terminals SET holder_attempt = ?, lent_utc"
                " = ? WHERE port = ? AND terminal_id = ?",
                (attempt_id, now, row["port"], row["terminal_id"]))
            out = dict(row)
            out.update(holder_attempt=attempt_id, lent_utc=now)
            return out
    return None


def note(lent):
    """The ``TERMINAL.md`` a lent terminal is named in, as bytes."""
    port, terminal_id = int(lent["port"]), lent["terminal_id"]
    lines = [
        "The CODEAPI terminal lent to you", "",
        "Terminal: %s" % terminal_id,
        "Port: %d, the CODEAPI runtime of the VS Code window that holds it"
        " (http://127.0.0.1:%d)." % (port, port),
        "Last reported: %s, by %s." % (lent.get("last_reported_utc") or "-",
                                       lent.get("last_reported_by") or "-"),
        "",
        "Read the end of its output first, with"
        " (Invoke-RestMethod -Uri 'http://127.0.0.1:%d/term/%s/read?tail=2000')"
        ".buffer. It is yours for this assignment when its last command's"
        " finish marker (ESC]633;D) is followed by a prompt. When it is busy"
        " or gone, create a terminal of your own as your instructions say."
        " Name the terminal you used last in your final response."
        % (port, terminal_id)]
    return ("\n".join(lines) + "\n").encode("utf-8")


def report(plan, attempt_id, reported, now):
    """At collection: end the attempt's lease and record the terminal its
    session reported (``(port, terminal_id)``, or None). The lent terminal
    is retired when the session reported another in its place. Returns what
    changed: ``lent``, ``reported``, ``retired``."""
    with plan.transaction() as cur:
        _ensure(cur)
        lent = cur.execute("SELECT * FROM codeapi_terminals WHERE"
                           " holder_attempt = ?", (attempt_id,)).fetchone()
        out = {}
        if reported is not None:
            port, terminal_id = _key(*reported)
            cur.execute(
                "INSERT OR IGNORE INTO codeapi_terminals (port, terminal_id,"
                " added_utc, added_by, last_reported_utc, last_reported_by)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (port, terminal_id, now, attempt_id, now, attempt_id))
            cur.execute(
                "UPDATE codeapi_terminals SET last_reported_utc = ?,"
                " last_reported_by = ?, retired_utc = NULL, retired_reason ="
                " NULL WHERE port = ? AND terminal_id = ?",
                (now, attempt_id, port, terminal_id))
            out["reported"] = {"port": port, "terminal_id": terminal_id}
        if lent is not None:
            out["lent"] = {"port": lent["port"],
                           "terminal_id": lent["terminal_id"]}
            if reported is not None and (lent["port"], lent["terminal_id"]) \
                    != (out["reported"]["port"],
                        out["reported"]["terminal_id"]):
                cur.execute(
                    "UPDATE codeapi_terminals SET retired_utc = ?,"
                    " retired_reason = ? WHERE port = ? AND terminal_id = ?",
                    (now, "its session (attempt %s) reported %d %s in its"
                          " place" % (attempt_id, out["reported"]["port"],
                                      out["reported"]["terminal_id"]),
                     lent["port"], lent["terminal_id"]))
                out["retired"] = out["lent"]
        cur.execute("UPDATE codeapi_terminals SET holder_attempt = NULL"
                    " WHERE holder_attempt = ?", (attempt_id,))
    return out
