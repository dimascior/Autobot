"""Live session monitor with section-based scroll.

Usage:
    python -m intelligence.monitor [--interval 10]

Keys:
    1-5     Select section to expand (toggle)
    ↑/↓     Scroll within expanded section
    PgUp/Dn Page scroll within section
    r       Force refresh
    q       Quit
"""

import json
import os
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path


# ── helpers ──────────────────────────────────────────────────────────

def _ro(path):
    p = str(path).replace("\\", "/")
    c = sqlite3.connect("file:%s?mode=ro" % p, uri=True)
    c.row_factory = sqlite3.Row
    return c


def _read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _tail_lines(path, n=15):
    try:
        data = path.read_bytes()
        lines = data.decode("utf-8", errors="replace").splitlines()
        return lines[-n:] if lines else []
    except Exception:
        return []


def _age(utc_str):
    if not utc_str:
        return "?"
    try:
        t = datetime.fromisoformat(utc_str.replace("Z", "+00:00"))
        delta = datetime.now(timezone.utc) - t
        secs = int(delta.total_seconds())
        if secs < 0:
            return "-%ds" % abs(secs)
        if secs < 60:
            return "%ds" % secs
        if secs < 3600:
            return "%dm%02ds" % (secs // 60, secs % 60)
        return "%dh%02dm" % (secs // 3600, (secs % 3600) // 60)
    except Exception:
        return "?"


DIM = "\033[2m"
BOLD = "\033[1m"
CYAN = "\033[36m"
GREEN = "\033[32m"
YELLOW = "\033[33m"
RED = "\033[31m"
WHITE = "\033[37m"
MAGENTA = "\033[35m"
BLUE = "\033[34m"
RST = "\033[0m"
HIDE = "\033[?25l"
SHOW = "\033[?25h"
HOME = "\033[H"
CLR_BELOW = "\033[J"
INVERSE = "\033[7m"


# ── codex session reader ─────────────────────────────────────────────

def _codex_session_path(codex_root, native_session_id):
    if not codex_root or not native_session_id:
        return None
    for p in codex_root.rglob("rollout-*%s.jsonl" % native_session_id):
        return p
    return None


def _parse_session_activity(jsonl_path, max_events=50):
    if not jsonl_path or not jsonl_path.is_file():
        return []
    events = []
    try:
        data = jsonl_path.read_bytes()
        for raw_line in data.decode("utf-8", errors="replace").splitlines():
            if not raw_line.strip():
                continue
            try:
                entry = json.loads(raw_line)
            except Exception:
                continue
            ts = entry.get("timestamp", "")
            payload = entry.get("payload", {})
            ptype = payload.get("type", "")
            if ptype == "function_call":
                name = payload.get("name", "?")
                try:
                    args = json.loads(payload.get("arguments", "{}"))
                except Exception:
                    args = {}
                events.append({"ts": ts, "kind": "tool", "name": name,
                               "summary": _summarize_tool(name, args)})
            elif ptype == "function_call_output":
                output = payload.get("output", "")
                if isinstance(output, str) and len(output) > 300:
                    output = output[:297] + "..."
                events.append({"ts": ts, "kind": "result",
                               "summary": output or "(empty)"})
            elif ptype == "message" and payload.get("role") == "assistant":
                for item in (payload.get("content") or []):
                    if isinstance(item, dict) and \
                            item.get("type") == "output_text":
                        text = item.get("text", "")
                        if text.strip():
                            events.append({"ts": ts, "kind": "message",
                                           "summary": text[:500]})
    except Exception:
        pass
    return events[-max_events:]


def _summarize_tool(name, args):
    if name in ("exec_command", "shell"):
        cmd = args.get("cmd") or args.get("command", "")
        if isinstance(cmd, list):
            cmd = " ".join(cmd)
        return cmd[:120]
    if name in ("read_file", "cat"):
        return "read %s" % (args.get("path", args.get("file", "?"))[:80])
    if name in ("write_file", "apply_patch"):
        return "write %s" % (args.get("path", args.get("file", "?"))[:80])
    if name == "wait":
        return "wait cell=%s %dms" % (
            args.get("cell_id", "?"), args.get("yield_time_ms", 0))
    if name in ("send_user_message_async", "send_user_message"):
        return "msg: %s" % (args.get("msg") or args.get("message", ""))[:80]
    if name in ("spawn_agent", "followup_task"):
        return "%s: %s" % (name, (args.get("task", "") or "")[:80])
    return json.dumps(args, default=str)[:100]


def _next_action(asg_status, seq_st, att_st, has_result):
    if has_result:
        if att_st == "RUNNING":
            return "collect result"
        if att_st == "EVIDENCE_COMPLETE":
            return "verify evidence"
        if att_st == "VERIFIED":
            return "accept + release deps"
        return "settle assignment"
    if asg_status == "SELECTED":
        return "dispatch (build manifest + launch)"
    if asg_status == "DISPATCHED":
        return "adopt session (reconcile)"
    if asg_status == "EXECUTING":
        if att_st == "RUNNING":
            return "waiting for specialist to finish"
        if att_st == "DISPATCHED":
            return "waiting for session startup"
        return "executing (att=%s)" % (att_st or "?")
    if asg_status == "COLLECTED":
        if seq_st in ("VERIFIED", "ACCEPTED", "DEPENDENCIES_RELEASED",
                       "COMPLETED"):
            return "ready to settle"
        return "awaiting authority arcs"
    return "?"


# ── section builders ─────────────────────────────────────────────────

SECTIONS = [
    ("1", "⛊ TASKFORCE"),
    ("2", "▶ ACTIVE SESSIONS"),
    ("3", "◈ ORCHESTRATOR"),
    ("4", "⚙ ENGINEER"),
    ("5", "⬡ AUTHORITY"),
]


def _build_sections(db_path, authority_db_path, autoswarm_home, codex_root, W):
    c = _ro(db_path)
    ac = _ro(authority_db_path) if authority_db_path else None
    sections = {}

    # ── header ──
    now_utc = datetime.now(timezone.utc).strftime("%H:%M:%S UTC")
    header = []
    lease = c.execute(
        "SELECT * FROM driver_lease ORDER BY rowid DESC LIMIT 1"
    ).fetchone()
    if lease:
        lease = dict(lease)
        try:
            exp_t = datetime.fromisoformat(
                lease.get("expires_utc", "").replace("Z", "+00:00"))
            remaining = (exp_t - datetime.now(timezone.utc)).total_seconds()
            if remaining > 0:
                ds = "%s● running%s  lease=%dm" % (GREEN, RST, int(remaining / 60))
            else:
                ds = "%s○ stopped%s  expired %s ago" % (
                    RED, RST, _age(lease.get("expires_utc")))
        except Exception:
            ds = "?"
        header.append(" %sDRIVER%s %s   %s" % (BOLD, RST, ds, now_utc))
    sections["header"] = header

    # ── 1: taskforce ──
    tf = []
    seats = c.execute(
        "SELECT ts.status, ts.capability, s.handle, s.provider, s.model,"
        " s.specialist_id"
        " FROM taskforce_seats ts"
        " JOIN specialists s ON ts.specialist_id = s.specialist_id"
        " WHERE ts.status IN ('RETAINED','ESTABLISHED')"
        " ORDER BY ts.status, s.handle").fetchall()
    for s in seats:
        s = dict(s)
        sc = GREEN if s["status"] == "ESTABLISHED" else YELLOW
        active = c.execute(
            "SELECT count(*) as cnt FROM project_assignments"
            " WHERE specialist_id = ? AND status IN"
            " ('SELECTED','DISPATCHED','EXECUTING','COLLECTED')",
            (s["specialist_id"],)).fetchone()
        act = active["cnt"] if active else 0
        activity = "%s▶ working%s" % (GREEN, RST) if act > 0 else (
            "%s⊘ idle%s" % (DIM, RST))
        demos = c.execute(
            "SELECT count(*) as cnt FROM capability_demonstrations"
            " WHERE specialist_id = ? AND outcome = 'QUALIFYING'",
            (s["specialist_id"],)).fetchone()
        dq = demos["cnt"] if demos else 0
        tf.append("  %s%-11s%s %-18s %-15s %s  %dQ  %s/%s" % (
            sc, s["status"], RST,
            s["handle"], s["capability"],
            activity, dq, s["provider"], s["model"]))
    sections["1"] = tf

    # ── 2: active sessions ──
    sess = []
    assignments = c.execute(
        "SELECT a.*, s.handle, s.provider as sp_provider, s.model as sp_model"
        " FROM project_assignments a"
        " JOIN specialists s ON a.specialist_id = s.specialist_id"
        " WHERE a.status IN ('SELECTED','DISPATCHED','EXECUTING','COLLECTED')"
        " ORDER BY a.selected_utc DESC").fetchall()
    if not assignments:
        sess.append("  %s(no active sessions)%s" % (DIM, RST))
    for asg in assignments:
        asg = dict(asg)
        call_id = asg.get("call_id", "")
        handle = asg.get("handle", "?")
        asg_status = asg.get("status", "?")
        cap = asg.get("capability", "?")
        role = asg.get("role", "?")
        age = _age(asg.get("selected_utc"))
        seq_id = asg.get("sequence_id", "")
        seq_st, att_st = "?", "?"
        if ac:
            row = ac.execute(
                "SELECT state FROM sequences WHERE sequence_id = ?",
                (seq_id,)).fetchone()
            if row:
                seq_st = dict(row)["state"]
            aid = asg.get("attempt_id")
            if aid:
                row = ac.execute(
                    "SELECT state FROM attempts WHERE attempt_id = ?",
                    (aid,)).fetchone()
                if row:
                    att_st = dict(row)["state"]
        title = ""
        try:
            row = c.execute(
                "SELECT n.title FROM orchestration_authority_bindings ab"
                " JOIN orchestration_nodes n ON ab.node_id = n.node_id"
                " WHERE ab.sequence_id = ?", (seq_id,)).fetchone()
            if row and row["title"]:
                title = row["title"]
        except Exception:
            pass

        has_result = False
        if call_id and autoswarm_home:
            has_result = (autoswarm_home / "calls" / call_id / "result.json").is_file()
        next_act = _next_action(asg_status, seq_st, att_st, has_result)

        sc = GREEN if asg_status == "EXECUTING" else YELLOW
        seq_c = (GREEN if seq_st == "COMPLETED" else
                 YELLOW if seq_st in ("EXECUTING", "VERIFYING") else
                 RED if seq_st == "HALTED" else "")
        att_c = (GREEN if att_st == "VERIFIED" else
                 YELLOW if att_st in ("RUNNING", "EVIDENCE_COMPLETE") else
                 RED if att_st in ("FAILED", "REJECTED") else "")

        sess.append("  %s%s%-11s%s %s%s%s  %s/%s  %s" % (
            BOLD, sc, asg_status, RST,
            BOLD, handle, RST, cap, role, age))
        if title:
            sess.append("    %stask:%s %s" % (WHITE, RST, title[:W - 12]))
        sess.append("    %sauthority:%s seq=%s%s%s  att=%s%s%s" % (
            DIM, RST, seq_c, seq_st, RST, att_c, att_st, RST))
        sess.append("    %snext:%s %s%s%s" % (
            DIM, RST, MAGENTA, next_act, RST))

        if call_id and autoswarm_home:
            call_dir = autoswarm_home / "calls" / call_id
            hd = _read_json(call_dir / "handle.json")
            if hd:
                pid = hd.get("child_pid") or hd.get("pid")
                phase = hd.get("phase", "?")
                sid = hd.get("native_session_id") or ""
                sess.append("    %sprocess:%s pid=%s  phase=%s  session=%s" % (
                    DIM, RST, pid, phase,
                    sid[:16] + "…" if len(sid) > 16 else sid))
            if has_result:
                result = _read_json(call_dir / "result.json")
                if result:
                    outcome = result.get("outcome", "?")
                    oc = GREEN if outcome == "completed" else RED
                    sess.append("    %s✓ result: %s%s" % (oc, outcome, RST))
            stderr = _tail_lines(call_dir / "stderr.log", 15)
            stderr = [l for l in stderr if l.strip()]
            if stderr:
                sess.append("    %sstderr:%s" % (DIM, RST))
                for sl in stderr:
                    sess.append("      %s%s%s" % (RED, sl[:W - 8], RST))
            if codex_root and hd:
                sid = hd.get("native_session_id")
                jsonl = _codex_session_path(codex_root, sid)
                if jsonl:
                    events = _parse_session_activity(jsonl, max_events=50)
                    if events:
                        sess.append("    %ssession activity (%d events):%s" % (
                            BLUE, len(events), RST))
                        for ev in events:
                            ts = ev["ts"]
                            if isinstance(ts, str) and len(ts) > 19:
                                ts = ts[11:19]
                            bw = W - 20
                            if ev["kind"] == "tool":
                                name = ev.get("name", "?")
                                sess.append("      %s%s%s %s⚡ %s%s%s  %s" % (
                                    DIM, ts, RST, YELLOW, BOLD, name, RST,
                                    ev.get("summary", "")[:bw - len(name)]))
                            elif ev["kind"] == "result":
                                s = ev.get("summary", "")
                                sess.append("      %s%s%s %s→%s %s" % (
                                    DIM, ts, RST, GREEN, RST, s[:bw]))
                                rest = s[bw:]
                                while rest:
                                    sess.append("      %s%s%s" % (
                                        DIM, " " * 10 + rest[:bw], RST))
                                    rest = rest[bw:]
                            elif ev["kind"] == "message":
                                text = ev.get("summary", "")
                                for i, ml in enumerate(text.split("\n")):
                                    if not ml.strip():
                                        continue
                                    if i == 0:
                                        sess.append(
                                            "      %s%s%s %s💬%s %s" % (
                                                DIM, ts, RST, CYAN, RST,
                                                ml[:bw]))
                                    else:
                                        sess.append(
                                            "      %s%s%s" % (
                                                DIM, " " * 10 + ml[:bw], RST))
                    else:
                        sess.append("    %s(no tool activity yet)%s" % (
                            DIM, RST))

        sess.append(DIM + "·" * W + RST)
    sections["2"] = sess

    # ── 3: orchestrator ──
    orch = []
    runs = c.execute(
        "SELECT r.*, o.text FROM orchestration_runs r"
        " JOIN objectives o ON r.objective_id = o.objective_id"
        " WHERE r.status = 'ACTIVE'"
        " ORDER BY r.created_utc DESC LIMIT 10").fetchall()
    for run in runs:
        run = dict(run)
        nodes = c.execute(
            "SELECT status, count(*) as cnt"
            " FROM orchestration_nodes WHERE orchestration_id = ?"
            " GROUP BY status",
            (run["orchestration_id"],)).fetchall()
        sm = {dict(n)["status"]: dict(n)["cnt"] for n in nodes}
        total = sum(sm.values())
        completed = sm.get("COMPLETED", 0)
        executing = sm.get("EXECUTING", 0)
        pending = sm.get("PENDING", 0)
        parts = []
        if completed:
            parts.append("%s%dC%s" % (GREEN, completed, RST))
        if executing:
            parts.append("%s%dE%s" % (YELLOW, executing, RST))
        if pending:
            parts.append("%s%dP%s" % (DIM, pending, RST))
        text = (run.get("text") or "")[:50]
        orch.append("  %-20s %s %d/%d  %-10s %s" % (
            run["objective_id"][:20],
            run["mode"][:4], completed, total,
            " ".join(parts), text))
    sections["3"] = orch

    # ── 4: engineer ──
    eng = []
    proposals = c.execute(
        "SELECT * FROM proposals ORDER BY created_utc DESC LIMIT 10"
    ).fetchall()
    for p in proposals:
        p = dict(p)
        body = {}
        try:
            body = json.loads(p.get("body") or "{}")
        except Exception:
            pass
        cls = p.get("class", "?")
        status = p.get("status", "?")
        age = _age(p.get("created_utc"))
        title = body.get("title", body.get("guidance", ""))[:50]
        sc = (GREEN if status == "APPLIED" else
              YELLOW if status in ("CONVERGED", "ADMITTED") else
              RED if status == "REJECTED" else "")
        eng.append("  %s%-6s%s %-20s %s%-10s%s %s" % (
            DIM, age, RST, cls, sc, status, RST, title))
    sections["4"] = eng

    # ── 5: authority ──
    auth = []
    if ac:
        for label, table in [("seq", "sequences"), ("att", "attempts")]:
            rows = ac.execute(
                "SELECT state, count(*) as cnt FROM %s"
                " GROUP BY state ORDER BY cnt DESC" % table).fetchall()
            parts = []
            for r in rows:
                r = dict(r)
                st, cnt = r["state"], r["cnt"]
                color = (GREEN if st in ("COMPLETED", "VERIFIED") else
                         YELLOW if st in ("EXECUTING", "READY", "RUNNING",
                                          "EVIDENCE_COMPLETE", "VERIFYING") else
                         RED if st in ("HALTED", "FAILED", "REJECTED") else "")
                parts.append("%s%s%s=%d" % (color, st, RST, cnt))
            auth.append("  %s: %s" % (label, "  ".join(parts)))
        lr = ac.execute(
            "SELECT * FROM instance_lease WHERE lease_key = 'sequencer'"
        ).fetchone()
        if lr:
            lr = dict(lr)
            auth.append("  sequencer epoch=%s  expires=%s" % (
                lr.get("epoch", "?"), _age(lr.get("expires_utc"))))
        ac.close()
    else:
        auth.append("  %s(autobot.db not found)%s" % (DIM, RST))
    sections["5"] = auth

    c.close()
    return sections


# ── display ──────────────────────────────────────────────────────────

def compose(sections, focused, scroll_offset, term_h, term_w):
    """Build the visible lines. The focused section expands fully with
    scroll; others show a collapsed preview (first 3 lines)."""
    sep = CYAN + "━" * term_w + RST
    lines = []
    lines.extend(sections.get("header", []))
    lines.append(sep)

    collapse_limit = 3

    for key, title in SECTIONS:
        content = sections.get(key, [])
        is_focused = (key == focused)

        if is_focused:
            label = " %s%s%s %s%s%s  [%d lines]" % (
                INVERSE, key, RST, BOLD + CYAN, title, RST, len(content))
        else:
            label = " %s%s%s %s%s%s  %s(%d lines, press %s)%s" % (
                DIM, key, RST, BOLD + CYAN, title, RST,
                DIM, len(content), key, RST)

        lines.append("")
        lines.append(label)

        if is_focused:
            visible = content[scroll_offset:]
            for vl in visible:
                lines.append(vl)
        else:
            preview = content[:collapse_limit]
            for pl in preview:
                lines.append(pl)
            if len(content) > collapse_limit:
                lines.append("  %s… +%d more%s" % (
                    DIM, len(content) - collapse_limit, RST))

    lines.append(sep)
    return lines


# ── keyboard ─────────────────────────────────────────────────────────

def _kbhit():
    if sys.platform == "win32":
        import msvcrt
        return msvcrt.kbhit()
    return False


def _getch():
    if sys.platform == "win32":
        import msvcrt
        ch = msvcrt.getch()
        if ch in (b"\x00", b"\xe0"):
            ch = msvcrt.getch()
            if ch == b"H":
                return "UP"
            if ch == b"P":
                return "DOWN"
            if ch == b"I":
                return "PGUP"
            if ch == b"Q":
                return "PGDN"
            if ch == b"G":
                return "HOME"
            if ch == b"O":
                return "END"
            return None
        return ch.decode("ascii", errors="replace")
    return None


# ── main ─────────────────────────────────────────────────────────────

def main():
    import argparse
    import shutil
    parser = argparse.ArgumentParser(description="Autobot session monitor")
    parser.add_argument("--interval", type=int, default=10)
    parser.add_argument("--db", default="intelligence.db")
    parser.add_argument("--authority-db", default="autobot.db")
    parser.add_argument("--autoswarm-home", default=None)
    parser.add_argument("--codex-sessions", default=None)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()

    if sys.platform == "win32":
        os.system("")

    db_path = Path(args.db)
    if not db_path.is_absolute():
        db_path = Path.cwd() / db_path
    authority_db_path = Path(args.authority_db)
    if not authority_db_path.is_absolute():
        authority_db_path = Path.cwd() / authority_db_path
    if not authority_db_path.is_file():
        authority_db_path = None

    autoswarm_home = None
    if args.autoswarm_home:
        autoswarm_home = Path(args.autoswarm_home)
    else:
        for probe in [
            Path(os.environ.get("AUTOSWARM_HOME", "")),
            Path(os.environ.get("LOCALAPPDATA", "")) / "autoswarm",
            Path(os.environ.get("USERPROFILE", "")) / "autoswarm-home",
            Path("E:/Users") / os.environ.get("USERNAME", "") / "autoswarm-home",
            Path.home() / ".autoswarm",
        ]:
            if probe.is_dir():
                autoswarm_home = probe
                break

    codex_root = None
    if args.codex_sessions:
        codex_root = Path(args.codex_sessions)
    else:
        probe = Path.home() / ".codex" / "sessions"
        if probe.is_dir():
            codex_root = probe

    term_size = shutil.get_terminal_size((120, 40))

    if args.once:
        sections = _build_sections(
            db_path, authority_db_path, autoswarm_home, codex_root,
            term_size.columns)
        lines = compose(sections, "2", 0, term_size.lines, term_size.columns)
        print("\n".join(lines))
        return

    focused = "2"
    scroll_offset = 0
    sections = {}

    try:
        sys.stdout.write(HIDE)
        last_render = 0
        while True:
            now = time.monotonic()
            redraw = False

            if now - last_render >= args.interval:
                term_size = shutil.get_terminal_size((120, 40))
                sections = _build_sections(
                    db_path, authority_db_path, autoswarm_home, codex_root,
                    term_size.columns)
                content_len = len(sections.get(focused, []))
                if scroll_offset > content_len:
                    scroll_offset = 0
                last_render = now
                redraw = True

            if _kbhit():
                key = _getch()
                content = sections.get(focused, [])
                content_len = len(content)
                term_h = shutil.get_terminal_size((120, 40)).lines
                page = max(1, term_h - 10)

                if key == "q":
                    break
                elif key == "r":
                    last_render = 0
                elif key in ("1", "2", "3", "4", "5"):
                    if focused == key:
                        focused = None
                    else:
                        focused = key
                        scroll_offset = 0
                    redraw = True
                elif key == "UP" or key == "k":
                    scroll_offset = max(0, scroll_offset - 1)
                    redraw = True
                elif key == "DOWN" or key == "j":
                    scroll_offset = min(
                        max(0, content_len - 1), scroll_offset + 1)
                    redraw = True
                elif key == "PGUP":
                    scroll_offset = max(0, scroll_offset - page)
                    redraw = True
                elif key == "PGDN":
                    scroll_offset = min(
                        max(0, content_len - 1), scroll_offset + page)
                    redraw = True
                elif key == "HOME" or key == "g":
                    scroll_offset = 0
                    redraw = True
                elif key == "END" or key == "G":
                    scroll_offset = max(0, content_len - 1)
                    redraw = True

            if redraw and sections:
                term_size = shutil.get_terminal_size((120, 40))
                visible = compose(
                    sections, focused, scroll_offset,
                    term_size.lines, term_size.columns)
                sys.stdout.write(HOME + CLR_BELOW)
                sys.stdout.write(
                    "\n".join(visible[:term_size.lines - 2]))
                nav = " %s1-5 section  ↑↓ scroll  PgUp/Dn page  " \
                      "r refresh  q quit%s" % (DIM, RST)
                sys.stdout.write("\n" + nav)
                sys.stdout.flush()

            time.sleep(0.05)
    except KeyboardInterrupt:
        pass
    finally:
        sys.stdout.write(SHOW + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
