"""Agent view: one box per principal over the organization's live state,
then the work executing now, the project work graph, and one activity
stream over every layer.

Every row comes from a recorded column or from a derived rule that names
itself (the review's field map and attention rules A1-A13):

- COORDINATOR: the last admission and, derived, the words each feature
  came from, then the active objectives with their age.
- ORCHESTRATOR: who plans (the Orchestrator policy, on the Engineer's
  model, and its reasoning cycles), and each run's recorded status next
  to what its objective and work are (working, stuck, waiting, done).
- ENGINEER: the newest cycle and its age, active projects and their
  progress, proposals waiting, staffing not yet applied, and whether the
  reasoning text is stored.
- TASKFORCE: every seat with its holder, standing, record through the
  seat and without it, and who works on what now, in a seat or not.
- AUTHORITY: states by full name, attempts, receipts, verifications,
  effects, witnesses, permissions, the sequencer lease and journal head.
- EXECUTING: one row per attempt with a live session (DISPATCHED or
  RUNNING): the route it runs on, who holds it, and what its own record
  says it is doing; a session that wrote its result has a stopped clock.
  Attempts past their session or not yet started are counted.
- DAG: each live project's workstreams joined by their frozen
  predecessor edges, and each Orchestrator plan's tasks by its own
  edges, with holder, age, and why halted or blocked.
- ACTIVITY: journal transitions named by workstream or task, planning,
  workforce, cycle, admission and permission events, times to the
  millisecond; a run of identical rows is one row with a count.

A line is built from whole parts. A part that does not fit moves to an
indented continuation line; only a part wider than the space left ends
in "…", and a list that does not fit ends in "+N more". From 200 columns
the four boxes stand in one row. The terminal runs in the alternate
screen with autowrap off; its size is re-read every tick, a resize
repaints the whole frame (and the next one), and so does every tenth
second.
"""

import os
import re
import shutil
import sys
import time

from .cli_stream import (
    _parse_utc, _when, _precise, _seconds, _dur, _day, OUTCOME_LABEL,
    route_desc, seat_routes, earlier_groups)
from .model import SEQUENCE_TERMINAL
from .readers import ATTEMPT_TERMINAL
from .screen import (
    Screen, HIDE_CURSOR, SHOW_CURSOR, ALT_SCREEN_ON, ALT_SCREEN_OFF,
    CLEAR_SCREEN, WRAP_OFF, WRAP_ON, ALT_SCROLL_ON, ALT_SCROLL_OFF,
    MOUSE_ON, MOUSE_OFF)

# ── 256-color palette ─────────────────────────────────────────────────

C = {
    "frame":    240, "dim":     243, "text":    252, "bright": 255,
    "accent":   75,  "success": 78,  "warn":    214, "error":  196,
    "active":   39,  "coord":   214, "orch":    135, "eng":    75,
    "tf":       78,  "auth":    252, "cas":     248, "dir":    78,
    "halted":   166, "blocked": 214, "trail1":  196, "trail2": 208,
    "trail3":   220, "trail4":  228, "flow_dim": 236, "flow_lit": 75,
    "luna":     214, "bar_fill": 78, "bar_empty": 236,
}

# Agent identities
AGENT = {
    "coord": ("◆", "COORDINATOR",  C["coord"]),
    "orch":  ("◈", "ORCHESTRATOR", C["orch"]),
    "eng":   ("⚙", "ENGINEER",     C["eng"]),
    "tf":    ("⛊", "TASKFORCE",    C["tf"]),
    "auth":  ("⬡", "AUTHORITY",    C["auth"]),
}

LAYER = {
    "coordinator": ("◆", C["coord"]), "orchestrator": ("◈", C["orch"]),
    "engineer": ("⚙", C["eng"]), "taskforce": ("⛊", C["tf"]),
    "authority": ("⬡", C["auth"]),
}

ROLE_ICON = {"investigator": "⊙", "builder": "⊕", "reviewer": "⊘"}
ROLE_SHORT = {"investigator": "inv", "builder": "bld", "reviewer": "rev"}
MODE_SHORT = {"DIRECT": "DIR", "ENGINEER_ELEVATED": "ENG",
              "ORCHESTRATOR_ELEVATED": "ORC"}
MODE_COLOR = {"DIRECT": C["dir"], "ENGINEER_ELEVATED": C["eng"],
              "ORCHESTRATOR_ELEVATED": C["orch"]}
SEAT_STATUS = {"ESTABLISHED": "EST", "RETAINED": "RET",
               "RELEASED": "RELEASED"}
HOW = {"RETAINED_SEAT": "seat", "OUTSIDE_SPECIALIST": "outside"}
_HELD = ("ESTABLISHED", "RETAINED")

EFFECTIVE = {  # a run's derived state: symbol, color, sort order
    "working": ("▶", C["accent"], 0), "stuck": ("✗", C["halted"], 1),
    "waiting": ("◫", C["blocked"], 2), "unknown": ("?", C["dim"], 3),
    "done": ("✦", C["success"], 4),
}

_COMPLETE = ("COMPLETE", "COMPLETED")
_BLOCKED = ("BLOCKED", "BLOCKED_UNSUPPORTED_FINALIZER")
_QUEUED = ("DECLARED", "READY")


def _state_mark(state):
    """Symbol and color of a work item's state: its sequence's, or, for
    an Orchestrator task with no sequence yet, PLANNED or DISPATCHING."""
    if not state:
        return "·", C["dim"]
    if state.startswith("HALTED"):
        return "✗", C["halted"]
    if state in _BLOCKED:
        return "◫", C["blocked"]
    if state == "COMPLETED":
        return "✦", C["success"]
    if state == "FAILED":
        return "!", C["error"]
    if state in SEQUENCE_TERMINAL or state == "CANCELLED":
        return "·", C["dim"]
    if state in _QUEUED or state == "PLANNED":
        return "○", C["dim"]
    return "▶", C["accent"]


def _short(text, width):
    """``text`` cut to ``width`` characters, a cut ending in "…"."""
    text = text or ""
    if width <= 0 or len(text) <= width:
        return text
    return text[:max(width - 1, 0)] + "…"


def _wrap_text(text, width, indent=0, color=None):
    """Word-wrap *text* into segment lines that fit within *width*.
    Returns a list of segment-lists (each is one rendered row)."""
    if color is None:
        color = C["text"]
    if not text:
        return []
    words = text.split()
    rows, cur, cur_len = [], [], 0
    prefix = " " * indent
    for word in words:
        wlen = len(word)
        if cur and cur_len + 1 + wlen > width:
            rows.append(cur)
            cur = [(prefix + word, color, False)] if indent else [
                (word, color, False)]
            cur_len = indent + wlen if indent else wlen
        elif not cur:
            cur = [(prefix + word, color, False)] if (indent and rows) else [
                (word, color, False)]
            cur_len = (indent + wlen if (indent and rows) else wlen)
        else:
            cur.append((" " + word, color, False))
            cur_len += 1 + wlen
    if cur:
        rows.append(cur)
    return rows


# ── segments, parts and lines ─────────────────────────────────────────
#
# A segment is (text, color, bold). A part is a list of segments that is
# never split across rows. A line is a list of parts; it wraps between
# parts.

def S(text, color=None, bold=False):
    return (text, C["text"] if color is None else color, bold)


def P(*segs):
    return [s for s in segs if s and s[0]]


def L(*parts):
    return [p for p in parts if p]


def _width(segs):
    return sum(len(t) for t, _, _ in segs)


def _clip(segs, width):
    """``segs`` cut to ``width`` cells; a cut ends in "…"."""
    if width <= 0:
        return []
    if _width(segs) <= width:
        return segs
    out, used, room = [], 0, width - 1
    for text, color, bold in segs:
        if used >= room:
            break
        take = text[:room - used]
        out.append((take, color, bold))
        used += len(take)
    out.append(("…", C["dim"], False))
    return out


def _lstrip_part(part):
    """A part moved to a continuation line loses its leading separator."""
    out, stripping = [], True
    for text, color, bold in part:
        if stripping:
            text = text.lstrip()
            if text.startswith("· "):
                text = text[2:]
            if not text:
                continue
            stripping = False
        out.append((text, color, bold))
    return out


def _wrap(line, width, indent=4):
    """One line's parts packed into rows of ``width`` cells."""
    rows, row, used = [], [], 0
    for part in line:
        w = _width(part)
        if not row or used + w <= width:
            row.extend(part)
            used += w
            continue
        rows.append(row)
        part = _lstrip_part(part)
        row = [S(" " * indent)] + part
        used = indent + _width(part)
    if row:
        rows.append(row)
    return rows


def _layout(lines, width, indent=4):
    out = []
    for line in lines:
        out.extend(_wrap(line, width, indent))
    return out


def _paint(scr, x, y, segs, width):
    cx = x
    for text, color, bold in _clip(segs, width):
        for ch in text:
            scr.put(cx, y, ch, color, bold=bold)
            cx += 1


def _ago(ts, now):
    seconds = _seconds(ts, now)
    return "?" if seconds is None else _dur(seconds) + " ago"


def _more(rows, limit):
    """At most ``limit`` rows, the last replaced by "+N more" when cut."""
    if limit <= 0:
        return []
    if len(rows) <= limit:
        return rows
    keep = rows[:limit - 1]
    return keep + [[S("  + %d more rows" % (len(rows) - len(keep)),
                      C["dim"])]]


def _sep_parts(groups, first="", sep=" · ", color=None):
    """Parts from segment groups, each led by ``sep`` (the first by
    ``first``)."""
    parts = []
    for i, group in enumerate(g for g in groups if g):
        lead = S(first if i == 0 else sep,
                 C["dim"] if color is None else color)
        parts.append([lead] + list(group) if lead[0] else list(group))
    return parts


# ── header ────────────────────────────────────────────────────────────

ATTENTION_WORD = {
    "A1": "halted", "A2": "integrity failed", "A3": "effects unknown",
    "A4": "driver stopped", "A5": "blocked behind a halt",
    "A6": "waiting",
}


def _attention_parts(snapshot):
    counts = {}
    for a in snapshot.attention:
        if a.rule in ATTENTION_WORD:
            counts[a.rule] = counts.get(a.rule, 0) + 1
    if not counts:
        return [P(S("no attention needed", C["dim"]))]
    groups = []
    for rule in sorted(counts, key=lambda r: int(r[1:])):
        critical = rule in ("A1", "A2", "A3", "A4")
        groups.append([S("%d %s" % (counts[rule], ATTENTION_WORD[rule]),
                         C["error"] if critical else C["warn"], critical)])
    parts = _sep_parts(groups)
    parts[0] = [S("⚑ ", C["error"])] + parts[0]
    return parts


def _header_parts(snapshot, now, wide=True):
    lv = snapshot.liveness
    parts = [P(S("AUTOBOT ORGANIZATION" if wide else "AUTOBOT",
                 C["bright"], True)),
             P(S("   " + now.strftime(
                 "%Y-%m-%d %H:%M:%S UTC" if wide else "%H:%M:%S UTC"),
                 C["dim"]))]
    if lv.driver_step_utc:
        expires = _parse_utc(lv.driver_expires_utc)
        live = expires is not None and expires >= now
        parts.append(P(S("   driver "),
                       S("●" if live else "○",
                         C["success"] if live else C["warn"]),
                       S(" step %s" % _ago(lv.driver_step_utc, now)),
                       S(" · lease expired", C["warn"]) if not live
                       else None))
    else:
        # the driver deletes its lease when it stops
        parts.append(P(S("   driver ○ not running", C["dim"])))
    if lv.journal_seq is not None:
        parts.append(P(S("   journal #%d · %s" % (
            lv.journal_seq, _ago(lv.journal_utc, now)), C["dim"])))
    # last accepted work: newest objective completion
    completed = [o for o in snapshot.objectives
                 if o.completed_utc and o.status in _COMPLETE]
    if completed:
        newest = max(completed, key=lambda o: o.completed_utc)
        parts.append(P(S("   last accepted work %s"
                         % _ago(newest.completed_utc, now), C["dim"])))
    return parts, _attention_parts(snapshot)


# ── boxes ─────────────────────────────────────────────────────────────

def _box(scr, x, y, w, h, agent_key):
    icon, label, color = AGENT[agent_key]
    scr.put(x, y, "╔", color)
    scr.put(x + 1, y, "═", color)
    scr.put(x + 2, y, " ", color)
    scr.put(x + 3, y, icon, color)
    for i, ch in enumerate(label):
        scr.put(x + 5 + i, y, ch, color, bold=True)
    for cx in range(x + 5 + len(label), x + w - 1):
        scr.put(cx, y, "═", color)
    scr.put(x + w - 1, y, "╗", color)
    for ry in range(y + 1, y + h - 1):
        scr.put(x, ry, "║", C["frame"])
        scr.put(x + w - 1, ry, "║", C["frame"])
    scr.put(x, y + h - 1, "╚", color)
    for cx in range(x + 1, x + w - 1):
        scr.put(cx, y + h - 1, "═", color)
    scr.put(x + w - 1, y + h - 1, "╝", color)


def _draw_box(scr, x, y, w, h, key, rows, offset=0, focused=False):
    _box(scr, x, y, w, h, key)
    if focused:
        for ry in range(y + 1, y + h - 1):
            scr.put(x, ry, "║", C["accent"])
            scr.put(x + w - 1, ry, "║", C["accent"])
    visible = h - 2
    total = len(rows)
    if offset > 0 and total > visible:
        offset = min(offset, max(0, total - visible))
        window = rows[offset:]
    else:
        offset = 0
        window = rows
    for i, segs in enumerate(_more(window, visible)):
        _paint(scr, x + 2, y + 1 + i, segs, w - 4)
    if focused and total > visible:
        indicator = " %d/%d ↕ " % (offset + 1, total)
        ix = x + w - 2 - len(indicator)
        if ix > x + 5:
            for ci, ch in enumerate(indicator):
                scr.put(ix + ci, y, ch, C["accent"], bold=True)


def _active_objectives(snapshot):
    active = [o for o in snapshot.objectives if o.status not in _COMPLETE]
    active.sort(key=lambda o: o.created_utc or "", reverse=True)
    return active


def _coord_lines(snapshot, now, width=0):
    active = _active_objectives(snapshot)
    done = len(snapshot.objectives) - len(active)
    decisions = snapshot.coordinator_decisions

    # Driver liveness — what the coordinator loop is doing right now
    lv = snapshot.liveness
    if lv.driver_step_utc:
        expires = _parse_utc(lv.driver_expires_utc)
        live = expires is not None and expires >= now
        if live:
            left = (expires - now).total_seconds()
            phase_parts = []
            # Show what each layer did in the latest step
            events = snapshot.recent_events
            if events:
                latest_by_layer = {}
                for ev in events[:20]:
                    if ev.layer not in latest_by_layer:
                        latest_by_layer[ev.layer] = ev
                for layer in ("coordinator", "orchestrator", "engineer",
                              "taskforce", "authority"):
                    ev = latest_by_layer.get(layer)
                    if ev:
                        icon, color = LAYER.get(layer, ("·", C["dim"]))
                        phase_parts.append(
                            [S("%s %s" % (icon, ev.kind), color)])
            lines = [L(P(S("DRIVER ● ", C["success"], True),
                         S("running", C["success"]),
                         S("  lease %s" % _dur(left), C["dim"]),
                         S("  step %s" % _when(lv.driver_step_utc, now),
                           C["dim"])),
                       *_sep_parts(phase_parts, first="  ", sep=" "))]
        else:
            lines = [L(P(S("DRIVER ○ ", C["warn"], True),
                         S("lease expired", C["warn"]),
                         S("  last step %s" % _ago(lv.driver_step_utc, now),
                           C["dim"])))]
    else:
        lines = [L(P(S("DRIVER ○ ", C["dim"]),
                     S("not running", C["dim"])))]
    # Admission reasoning — the Coordinator's primary output
    r_data = snapshot.latest_reasoning
    coord_r = r_data.get("coordinator") if r_data else None
    if coord_r:
        all_cd = coord_r if isinstance(coord_r, list) else [coord_r]
        for cd in all_cd:
            if not isinstance(cd, dict):
                continue
            obj = cd.get("objective_id", "?")
            mode = cd.get("elevation_mode", "?")
            route = cd.get("route") or "none"
            ts = (cd.get("created_utc") or "")[:19]
            features = cd.get("features") or {}
            feat_on = [k for k, v in sorted(features.items()) if v]
            lines.append(L(
                P(S(ts + "  ", C["dim"]),
                  S(_short(obj, 30), C["bright"]),
                  S(" → %s" % mode, C["accent"], True),
                  S(" route %s" % route, C["luna"]))))
            if feat_on:
                lines.append(L(
                    P(S("  detected: %s" % ", ".join(feat_on), C["dim"]))))
            reasoning = (cd.get("reasoning") or cd.get("rationale")
                        or cd.get("reason") or "")
            if reasoning:
                rw = max(width - 4, 20) if width else 200
                for tl in reasoning.strip().split("\n")[:8]:
                    for wr in _wrap_text(tl.strip(), rw, indent=2,
                                         color=C["dim"]):
                        lines.append(L(P(S("  ", C["frame"]), *wr)))

    # Active objectives with their current work state
    for o in active:
        cd_match = {c.objective_id: c for c in decisions}.get(o.objective_id)
        mode = cd_match.elevation_mode if cd_match else "?"
        route_str = " → %s" % cd_match.route if cd_match and cd_match.route else ""
        wcolor = (C["accent"] if o.work_state == "working"
                  else C["halted"] if o.work_state == "HALTED"
                  else C["warn"] if o.work_state in ("blocked", "queued")
                  else C["dim"])
        work_text = o.work_state or "no work"
        if o.work_note:
            work_text = "%s: %s" % (o.work_state, o.work_note)
        lines.append(L(
            P(S("● ", C["active"]),
              S(_short(o.objective_id, 30), C["bright"]),
              S("  %s" % MODE_SHORT.get(mode, mode[:3]),
                MODE_COLOR.get(mode, C["dim"]), True),
              S(route_str, C["luna"])),
            P(S("  %s" % work_text, wcolor)),
            P(S("  %s" % _dur(_seconds(o.created_utc, now)), C["dim"]))))

    # Summary
    lines.append(L(P(S("%d decisions" % len(decisions), C["dim"]),
                     S(" · %d active" % len(active), C["accent"]),
                     S(" · %d complete" % done, C["dim"]))))
    return lines


def _effective_of(run):
    return EFFECTIVE.get(run.effective_state or "unknown",
                         EFFECTIVE["unknown"])


def _effective_groups(runs):
    counts, mark = {}, {}
    for r in runs:
        k = r.effective_state or "unknown"
        if k == "waiting" and r.effective_note:
            k = "waiting (%s)" % r.effective_note.split(":")[0].strip()
        counts[k] = counts.get(k, 0) + 1
        mark[k] = _effective_of(r)
    return [[S("%d %s" % (counts[k], k), mark.get(k, mark.get(
                k.split(" (")[0], EFFECTIVE["unknown"]))[1])]
            for k in sorted(counts, key=lambda k: mark.get(k, mark.get(
                k.split(" (")[0], EFFECTIVE["unknown"]))[2])]


def _effective_counts(runs):
    """How many runs are in each derived state, in the states' order (why
    each one waits is on its own row)."""
    counts = {}
    for r in runs:
        k = r.effective_state or "unknown"
        counts[k] = counts.get(k, 0) + 1
    order = sorted(counts, key=lambda k: EFFECTIVE.get(
        k, EFFECTIVE["unknown"])[2])
    return [[S("%d %s" % (counts[k], k),
               EFFECTIVE.get(k, EFFECTIVE["unknown"])[1])] for k in order]


def _planner_lines(snapshot, o, now, narrow):
    """Who plans, first in the ORCHESTRATOR box: the model the
    Orchestrator reasons on and its policy, how often it reasoned and when
    it last did, and what became of its decisions. Before its first cycle
    the model is the one it will reason on (the Engineer's configured
    model, runtime.py)."""
    if o is None or not o.cycles:
        return [L(P(S("plans on ", C["dim"]),
                    S(snapshot.routing.planner_model or "?", C["luna"])),
                  P(S(" · no reasoning cycle yet", C["dim"])))]
    lines = [L(
        P(S("plans on ", C["dim"]), S(o.model or "?", C["luna"])),
        P(S(" · %s" % o.policy_id, C["dim"])),
        P(S(" · %d cycle%s" % (o.cycles, "" if o.cycles == 1 else "s"),
            C["dim"])),
        P(S(" · last %s (%s)" % (_when(o.last_utc, now),
                                 _ago(o.last_utc, now)), C["dim"]))
        if o.last_utc else None)]
    parts = []
    for status in ("APPLIED", "CONVERGED", "SUPERSEDED", "SKIPPED",
                   "REJECTED", "FAILED", "INVALID"):
        n = o.decision_breakdown.get(status, 0)
        if n:
            color = (C["success"] if status == "APPLIED"
                     else C["dim"] if status in ("CONVERGED", "SUPERSEDED")
                     else C["warn"])
            parts.append([S("%s %d" % (status.lower(), n), color)])
    if parts:
        lines.append(L(P(S("decisions %d " % o.decisions, C["dim"])),
                       *_sep_parts(parts, first="", sep=" · ")))
    if o.not_applied and narrow:
        lines.append(L(P(S("not applied: %d of %d decisions" % (
            sum(o.not_applied.values()), o.decisions), C["warn"]))))
    elif o.not_applied:
        lines.append(L(P(S("not applied: ", C["warn"])), *_sep_parts(
            [[S("%s ×%d" % (k, n), C["warn"])]
             for k, n in sorted(o.not_applied.items())])))
    return lines


def _orch_lines(snapshot, now, narrow=False, width=0):
    """The ORCHESTRATOR box. Who plans leads it, and its scroll buffer:
    the model the Orchestrator reasons on. Then every run's state and
    units, then the Orchestrator's decisions. The sessions that execute
    those units are the Taskforce's, shown in the TASKFORCE box and the
    EXECUTING band, never here (2026-11-27: a reviewer's Luna session led
    this box and the Opus Orchestrator sat far down its buffer)."""
    runs = list(snapshot.runs)
    lines = _planner_lines(snapshot, snapshot.orchestrator, now, narrow)
    live = snapshot.live_orchestrator_thinking
    tw = max(width - 4, 20) if width else 200
    if live:
        lines.append(L(P(S("thinking... ", C["accent"], True))))
        for tl in live.strip().split("\n")[-8:]:
            for wr in _wrap_text(tl.strip(), tw, indent=2,
                                 color=C["bright"]):
                lines.append(L(P(S("  ", C["frame"]), *wr)))
    if not runs:
        lines.append(L(P(S("no orchestration runs", C["dim"]))))
        return lines
    statuses = {}
    for r in runs:
        statuses[r.status] = statuses.get(r.status, 0) + 1
    recorded = (" %s" % next(iter(statuses)) if len(statuses) == 1
                else ": " + ", ".join("%d %s" % (n, s) for s, n
                                      in sorted(statuses.items())))
    lines.append(L(P(S("%d run%s%s" % (len(runs), "" if len(runs) == 1
                                         else "s", recorded),
                       C["bright"], True)),
                   *_sep_parts(_effective_counts(runs), first=" → "),
                   P(S(" · %d nodes" % sum(len(r.nodes) for r in runs),
                       C["dim"]))))
    lines.extend(_orch_run_lines(runs, now, narrow))
    lines.extend(_orch_history_lines(snapshot, width=width))
    return lines


def _orch_history_lines(snapshot, width=0):
    """The Orchestrator's decisions: the newest cycle that decided
    something, then every other cycle, newest first (the box's scroll
    buffer)."""
    tw = max(width - 6, 20) if width else 200
    lines = []

    # Latest cycle with substantive decisions (not just COMPLETE_RUN)
    all_orch = snapshot.all_orchestrator_reasoning
    _SUBSTANTIVE = {"CREATE_NODE", "SET_NODE_ROLE", "SET_NODE_RESOURCE_SCOPE",
                    "SET_NODE_EXECUTION_PROFILE", "ADD_EDGE", "REMOVE_NODE"}
    latest = None
    for cyc in (all_orch or []):
        decisions = cyc.get("decisions") or []
        if any(d.get("class") in _SUBSTANTIVE for d in decisions):
            latest = cyc
            break
    if latest is None:
        for cyc in (all_orch or []):
            if cyc.get("decisions"):
                latest = cyc
                break
    if latest:
        latest_ts = (latest.get("recorded_utc") or "")[:19]
        all_decisions = latest.get("decisions") or []
        app_results = latest.get("application_results") or []
        app_by_key = {}
        for ar in app_results:
            nk = ar.get("node_key")
            if nk:
                app_by_key[nk] = ar
        lines.append(L(P(
            S("decided in cycle %s  " % latest.get("cycle_id", "?"),
              C["accent"], True),
            S(latest_ts, C["dim"]),
            S("  %d decisions" % len(all_decisions), C["dim"]))))
        for d in all_decisions:
            cls = d.get("class") or "?"
            title = d.get("title") or d.get("node_key") or ""
            nk = d.get("node_key") or ""
            ar = app_by_key.get(nk)
            app_status = (" → %s" % (ar.get("status") or "applied")
                          if ar else "")
            lines.append(L(P(
                S("  %s " % cls, C["accent"]),
                S(title, C["bright"]),
                S(app_status,
                  C["success"] if "applied" in (app_status or "").lower()
                  else C["dim"]))))
            thought = d.get("description") or d.get("rationale") or ""
            if thought:
                for tl in thought.strip().split("\n")[:6]:
                    for wr in _wrap_text(tl.strip(), tw, indent=4,
                                         color=C["dim"]):
                        lines.append(L(P(S("    ", C["frame"]), *wr)))

    # The other reasoning cycles, newest first (scrollable when focused)
    others = [c for c in (all_orch or []) if c is not latest]
    if others:
        lines.append(L(P(S("── other cycles (%d) ──" % len(others),
                           C["frame"]))))
        for cycle in others:
            cycle_ts = (cycle.get("recorded_utc") or "")[:19]
            cycle_id = cycle.get("cycle_id", "?")
            cycle_decisions = cycle.get("decisions") or []
            cycle_app = cycle.get("application_results") or []
            cab = {}
            for ar in cycle_app:
                nk = ar.get("node_key")
                if nk:
                    cab[nk] = ar
            lines.append(L(P(
                S("cycle %s  " % cycle_id, C["accent"], True),
                S(cycle_ts, C["dim"]),
                S("  %d decisions" % len(cycle_decisions), C["dim"]))))
            for d in cycle_decisions:
                cls = d.get("class") or "?"
                title = d.get("title") or d.get("node_key") or ""
                nk = d.get("node_key") or ""
                ar = cab.get(nk)
                app_status = (" → %s" % (ar.get("status") or "applied")
                              if ar else "")
                lines.append(L(P(
                    S("  %s " % cls, C["accent"]),
                    S(title, C["bright"]),
                    S(app_status,
                      C["success"] if "applied"
                      in (app_status or "").lower() else C["dim"]))))
                thought = (d.get("description") or d.get("rationale")
                           or "")
                if thought:
                    for tl in thought.strip().split("\n")[:4]:
                        for wr in _wrap_text(tl.strip(), tw, indent=4,
                                             color=C["dim"]):
                            lines.append(L(P(S("    ", C["frame"]),
                                             *wr)))
    return lines


def _orch_run_lines(runs, now, narrow):
    """Every run: its recorded status next to what its objective and work
    are, then its units and their edges."""
    lines = []
    runs.sort(key=lambda r: r.created_utc or "", reverse=True)
    runs.sort(key=lambda r: _effective_of(r)[2])
    done = [r for r in runs if r.effective_state == "done"]
    shown = [r for r in runs if r.effective_state != "done"]
    ow = min(24 if narrow else 60,
             max(len(r.objective_id) for r in (shown or runs)))
    stale = any(r.status == "ACTIVE" and r.effective_state in ("done",
                                                               "stuck")
                for r in runs)
    for r in shown:
        sym, color, _ = _effective_of(r)
        since = r.effective_since_utc
        state = r.effective_state or "?"
        if r.effective_state == "working":
            note = r.effective_note or "in progress"
        elif r.effective_state == "stuck":
            note = "HALTED %s" % _when(since, now) if since else "HALTED"
        elif r.effective_state == "done":
            note = _when(since, now) if since else ""
        else:
            note = r.effective_note or ""
        head = [P(S(sym + " ", color),
                  S("%s " % MODE_SHORT.get(r.mode, r.mode[:3]),
                    MODE_COLOR.get(r.mode, C["dim"]), True),
                  S(_short(r.objective_id, ow).ljust(ow)))]
        if narrow and r.effective_state == "stuck":
            head.append(P(S("  " + note, color)))
        else:
            head.append(P(S("  %s" % state, color)))
            if note:
                head.append(P(S(" · " + note, C["dim"])))
        # node summary for this run
        if r.nodes:
            ns = {}
            for n in r.nodes:
                ns[n.status] = ns.get(n.status, 0) + 1
            node_str = " ".join("%d%s" % (v, k[0])
                                for k, v in sorted(ns.items()))
            head.append(P(S(" [%s]" % node_str, C["dim"])))
        else:
            head.append(P(S(" · 0 nodes", C["dim"])))
        lines.append(L(*head))
    if done:
        newest = max(done, key=lambda r: r.effective_since_utc or "")
        lines.append(L(P(S("✦ ", C["success"]),
                         S("%d done" % len(done), C["success"])),
                       P(S(" · newest %s %s" % (
                           newest.objective_id,
                           _when(newest.effective_since_utc, now)),
                           C["dim"]))))
    if stale:
        lines.append(L(P(S("recorded ACTIVE until an Orchestrator "
                           "COMPLETE_RUN (O2)", C["dim"]))))
    # Each run's units and their edges follow every run's row (the box's
    # scroll buffer), so the runs' states stay in view however many units
    # they hold.
    for r in shown:
        # expand nodes for non-done runs (up to 8)
        nkw = 24 if narrow else 50
        if r.nodes and r.effective_state != "done":
            lines.append(L(P(S("── %s ──" % _short(r.objective_id, ow),
                               C["frame"]))))
            for n in r.nodes[:8]:
                nsym, ncolor = _state_mark(n.status)
                binding = ""
                if n.sequence_id:
                    binding = " seq=%s [%s]" % (
                        n.sequence_id, n.binding_status or "?")
                kind_str = ""
                if n.realization_kind:
                    kind_str = " %s" % n.realization_kind
                cap_str = ""
                if n.capability:
                    cap_str = " %s" % n.capability
                wp_str = ""
                if n.work_profile:
                    wp_str = "/%s" % n.work_profile
                specialist = ""
                if n.specialist_handle:
                    specialist = " · %s" % n.specialist_handle
                output = ""
                if n.output_kind:
                    output = " → %s" % n.output_kind
                lines.append(L(
                    P(S("  %s " % nsym, ncolor),
                      S(_short(n.node_key, nkw), C["bright"] if
                        n.status not in ("COMPLETED", "CANCELLED",
                                         "SUPERSEDED") else C["dim"])),
                    P(S(kind_str, C["dim"]),
                      S(cap_str + wp_str, C["dim"]),
                      S(specialist, C["accent"]),
                      S(output, C["success"] if n.output_kind else C["dim"]),
                      S(binding, C["accent"] if n.binding_status == "ACTIVE"
                        else C["dim"]))))
            if len(r.nodes) > 8:
                lines.append(L(P(S("  + %d more nodes" % (
                    len(r.nodes) - 8), C["dim"])))
                )
        # edges for non-done runs
        if r.edges and r.effective_state != "done" and not narrow:
            ekw = 16 if narrow else 40
            node_keys = {n.node_id: n.node_key for n in r.nodes}
            for e in r.edges[:6]:
                src = node_keys.get(e.source_node_id,
                                    e.source_node_id[:12])
                tgt = node_keys.get(e.target_node_id,
                                    e.target_node_id[:12])
                lines.append(L(
                    P(S("  ╰ ", C["flow_dim"]),
                      S("%s → %s" % (
                          _short(src, ekw), _short(tgt, ekw)), C["dim"]),
                      S(" %s" % e.dependency_kind, C["dim"]),
                      S(" [%s]" % e.status,
                        C["success"] if e.status == "RELEASED"
                        else C["dim"]))))
            if len(r.edges) > 6:
                lines.append(L(P(S("  + %d more edges" % (
                    len(r.edges) - 6), C["dim"]))))
    return lines


_ROUTED_AWAY_FROM_ENGINEER = ("DIRECT", "ORCHESTRATOR_ELEVATED")


def _routed_away_from_engineer(snapshot):
    """The objectives the Coordinator's newest decision routed away from
    the Engineer (DEC-4, engineer.ROUTED_AWAY_FROM_ENGINEER): their work
    is the Orchestrator's or a direct unit's, not the Engineer's."""
    newest = {}
    for cd in snapshot.coordinator_decisions:
        held = newest.get(cd.objective_id)
        if held is None or (cd.created_utc or "") >= (held.created_utc
                                                      or ""):
            newest[cd.objective_id] = cd
    return {oid for oid, cd in newest.items()
            if cd.elevation_mode in _ROUTED_AWAY_FROM_ENGINEER}


def _reasoned_cycle(all_eng):
    """The newest Engineer cycle that reasoned or proposed (empty reflex
    cycles skipped)."""
    for cyc in (all_eng or []):
        ex = cyc.get("exchange") or {}
        if ex.get("reasoned") or cyc.get("proposals"):
            return cyc
    return None


def _eng_lines(snapshot, now, narrow=False, width=0):
    """The ENGINEER box. Who reasons leads it, and its scroll buffer: the
    model the Engineer reasons on and its policy, then its newest cycle.
    Then what it is doing and its own work; its reasoning text and other
    cycles last. Work it does not plan is not shown as its own: the
    Orchestrator's units are the ORCHESTRATOR box's (2026-11-27, as that
    box was reordered)."""
    e = snapshot.engineer
    lines = []
    planner = snapshot.routing.planner_model
    policy = next((c.get("policy_id") for c in
                   (snapshot.all_engineer_reasoning or [])
                   if c.get("policy_id")), None)
    lines.append(L(
        P(S("reasons on ", C["dim"]),
          S(planner if planner and planner != "?" else "?", C["luna"])),
        P(S(" · %s" % policy, C["dim"])) if policy else None))
    if e.cycles:
        c = e.cycles[0]
        is_open = c.status == "OPEN"
        lines.append(L(
            P(S("cycle %s " % c.cycle_id, C["bright"], True),
              S(c.status, C["accent"] if is_open else C["dim"], is_open)),
            P(S(" · started %s (%s)" % (_when(c.started_utc, now),
                                        _ago(c.started_utc, now)),
                C["dim"])),
            P(S(" · %d proposal%s" % (c.proposals,
                                      "" if c.proposals == 1 else "s")))))
    else:
        lines.append(L(P(S("no cycles recorded", C["dim"]))))

    # What the Engineer is doing now: live thinking, when it streams
    live = snapshot.live_engineer_thinking
    tw = max(width - 4, 20) if width else 200
    if live:
        lines.append(L(P(S("thinking... ", C["accent"], True))))
        for tl in live.strip().split("\n")[-5:]:
            for wr in _wrap_text(tl.strip(), tw, indent=2,
                                 color=C["bright"]):
                lines.append(L(P(S("  ", C["frame"]), *wr)))
    lines.extend(_eng_project_lines(snapshot, narrow))
    lines.extend(_eng_work_lines(snapshot, now, narrow))
    lines.extend(_eng_reasoning_lines(snapshot, width=width))
    return lines


def _eng_reasoning_lines(snapshot, width=0):
    """The Engineer's newest reasoning text, then its other cycles (the
    box's scroll buffer)."""
    tw = max(width - 4, 20) if width else 200
    lines = []
    reasoned_cycle = _reasoned_cycle(snapshot.all_engineer_reasoning)
    if reasoned_cycle:
        exchange = reasoned_cycle.get("exchange") or {}
        eng_ts = (reasoned_cycle.get("recorded_utc") or "")[:19]
        lines.append(L(P(
            S("latest reasoning · cycle %s  "
              % reasoned_cycle.get("cycle_id", "?"), C["accent"], True),
            S("reasoned" if exchange.get("reasoned") else "reflex",
              C["accent"] if exchange.get("reasoned") else C["dim"]),
            S("  %s" % eng_ts, C["dim"]))))
        attempts = exchange.get("attempts") or []
        for att in attempts[-1:]:
            thinking = (att.get("thinking") or att.get("reasoning")
                        or att.get("response") or "")
            if thinking:
                for tl in thinking.strip().split("\n")[:12]:
                    for wr in _wrap_text(tl.strip(), tw, indent=2,
                                         color=C["dim"]):
                        lines.append(L(P(S("  ", C["frame"]), *wr)))
        proposals = reasoned_cycle.get("proposals") or []
        if proposals:
            lines.append(L(P(S("  proposals:", C["accent"]))))
        for p in proposals:
            cls = p.get("class", "?")
            ws = p.get("workstream", "")
            rationale = p.get("rationale", "")
            spec_id = p.get("specialist_id", "")
            detail = ""
            if cls == "ASSIGN_SPECIALIST":
                staffing = p.get("staffing") or {}
                spec = staffing.get("specialist_id") or spec_id
                mode = staffing.get("mode", "")
                detail = " %s (%s)" % (spec, mode) if spec else ""
            elif ws:
                detail = " %s" % ws
            lines.append(L(P(S("    %s" % cls, C["accent"]),
                             S(detail, C["bright"]))))
            if rationale:
                rtw = max(tw - 6, 10)
                for tl in rationale.strip().split("\n")[:4]:
                    for wr in _wrap_text(tl.strip(), rtw, indent=6,
                                         color=C["dim"]):
                        lines.append(L(P(S("      ", C["frame"]),
                                         *wr)))
    lines.extend(_eng_other_cycles_lines(snapshot, reasoned_cycle,
                                         width=width))
    return lines


def _eng_work_lines(snapshot, now, narrow):
    """What else the Engineer has in hand: its engineering decisions (the
    Engineer block's assessments), its own proposals, and findings."""
    e = snapshot.engineer
    t = snapshot.trust
    lines = []
    if e.engineering_decisions:
        for d in e.engineering_decisions[-3:]:
            adopted = "adopted" if d.adopted_utc else "pending"
            lines.append(L(
                P(S("  eng ", C["dim"])),
                P(S(d.request_id[:20], C["bright"])),
                P(S(" %s" % adopted,
                    C["success"] if d.adopted_utc else C["warn"])),
                P(S(" %s" % _ago(d.adopted_utc or d.created_utc, now),
                    C["dim"]))))

    # Proposal breakdown: the Engineer's own (DEC-4); the Orchestrator's
    # units are counted in the ORCHESTRATOR box
    routed = _routed_away_from_engineer(snapshot)
    own = [p for p in e.recent_proposals if p.objective_id not in routed]
    if own:
        by_class = {}
        for p in own:
            by_class[p.proposal_class] = by_class.get(
                p.proposal_class, 0) + 1
        lines.append(L(P(S("recent ", C["dim"])),
                       *_sep_parts(
            [[S("%s ×%d" % (k, n), C["accent"])]
             for k, n in sorted(by_class.items())], first="", sep=" · ")))

    # Findings summary
    findings = t.findings_by_significance
    if findings:
        total_f = sum(findings.values())
        f_parts = []
        for sig in ("high", "medium", "low"):
            if sig in findings:
                color = (C["error"] if sig == "high" else
                         C["warn"] if sig == "medium" else C["dim"])
                f_parts.append([S("%d %s" % (findings[sig], sig), color)])
        lines.append(L(P(S("findings %d " % total_f, C["dim"])),
                       *_sep_parts(f_parts, first="", sep=" · ")))

    return lines


def _eng_project_lines(snapshot, narrow):
    """The Engineer's own Project Manager work, first after who reasons:
    its projects and what waits on it."""
    e = snapshot.engineer
    lines = []
    # Projects
    projects = [p for p in snapshot.projects if p.status == "ACTIVE"]
    with_work = [p for p in projects if p.items]
    closed = len(snapshot.projects) - len(projects)
    lines.append(L(P(S("projects %d active" % len(projects), C["dim"]),
                     S(" · %d closed" % closed, C["dim"]))))
    for p in sorted(with_work, key=lambda p: p.opened_utc or "",
                    reverse=True):
        done = sum(1 for it in p.items if it.state == "COMPLETED")
        total = len(p.items)
        halted = [it for it in p.items
                  if it.state and it.state.startswith("HALTED")]
        superseded = [it for it in p.items if it.state == "SUPERSEDED"]
        status_parts = "%d/%d" % (done, total)
        if halted:
            status_parts += " %d HALTED" % len(halted)
        if superseded:
            status_parts += " %d SUPERSEDED" % len(superseded)
        lines.append(L(
            P(S("  %s " % p.project_id[:7], C["dim"]),
              S(_short(p.title or "(untitled)", 40 if narrow else 50)),
              S("  %s" % status_parts,
                C["success"] if total and done == total
                else C["halted"] if halted else C["dim"]))))
        # closure blocker: show why project can't complete
        if not narrow and (halted or superseded) and done < total:
            for it in superseded:
                replacement = None
                for other in p.items:
                    if (other.state == "COMPLETED"
                            and other.workstream_key.startswith(
                                it.workstream_key.rsplit("-", 1)[0]
                                if "-" in it.workstream_key
                                else it.workstream_key)
                            and other.workstream_key != it.workstream_key):
                        replacement = other
                        break
                if replacement:
                    lines.append(L(
                        P(S("    ⚑ ", C["warn"]),
                          S(it.workstream_key, C["halted"]),
                          S(" SUPERSEDED → ", C["dim"]),
                          S(replacement.workstream_key, C["success"]),
                          S(" COMPLETED", C["success"]))))
                else:
                    lines.append(L(
                        P(S("    ⚑ ", C["warn"]),
                          S(it.workstream_key, C["halted"]),
                          S(" SUPERSEDED, authority resolution needed",
                            C["warn"]))))
            for it in halted:
                cause = it.halt_cause or it.halt_reason or ""
                lines.append(L(
                    P(S("    ⚑ ", C["warn"]),
                      S(it.workstream_key, C["halted"]),
                      S(" HALTED", C["halted"]),
                      S(" · %s" % cause, C["dim"]) if cause else None)))
    empty = len(projects) - len(with_work)
    if empty:
        lines.append(L(P(S("  + %d empty" % empty, C["dim"]))))

    # Blocked / waiting
    if e.waiting or e.staffing_open:
        parts = []
        if e.waiting:
            counts = {}
            for p in e.waiting:
                counts[p.proposal_class] = counts.get(
                    p.proposal_class, 0) + 1
            for k, n in sorted(counts.items()):
                parts.append([S("%s ×%d" % (k, n), C["warn"])])
        if e.staffing_open:
            parts.append([S("staffing ×%d" % len(e.staffing_open),
                            C["accent"])])
        lines.append(L(P(S("blocked ", C["warn"])),
                       *_sep_parts(parts, first="", sep=" · ")))
        # Expand waiting proposals with rationale
        if e.waiting and not narrow:
            for p in e.waiting[:4]:
                lines.append(L(
                    P(S("  ⚑ ", C["warn"]),
                      S(p.proposal_class, C["warn"]),
                      S(" obj=%s" % (p.objective_id or "?"), C["dim"])),
                    P(S(" %s" % _short(p.rationale or "", 60),
                        C["dim"]))))

    return lines


def _eng_other_cycles_lines(snapshot, reasoned_cycle, width=0):
    """Every Engineer cycle but the one whose text is shown, newest first
    (scrollable when focused)."""
    tw = max(width - 4, 20) if width else 200
    lines = []
    others = [c for c in (snapshot.all_engineer_reasoning or [])
              if c is not reasoned_cycle]
    if others:
        lines.append(L(P(S("── other cycles (%d) ──" % len(others),
                           C["frame"]))))
        for cycle in others:
            exchange = cycle.get("exchange") or {}
            reasoned = exchange.get("reasoned", True)
            eng_ts = (cycle.get("recorded_utc") or "")[:19]
            cycle_id = cycle.get("cycle_id", "?")
            lines.append(L(P(
                S("cycle %s  " % cycle_id, C["accent"], True),
                S("reasoned" if reasoned else "reflex",
                  C["accent"] if reasoned else C["dim"]),
                S("  %s" % eng_ts, C["dim"]))))
            attempts = exchange.get("attempts") or []
            for att in attempts[-1:]:
                thinking = (att.get("thinking") or att.get("reasoning")
                            or att.get("response") or "")
                if thinking:
                    for tl in thinking.strip().split("\n")[:6]:
                        for wr in _wrap_text(tl.strip(), tw, indent=2,
                                             color=C["dim"]):
                            lines.append(L(P(S("  ", C["frame"]), *wr)))
            proposals = cycle.get("proposals") or []
            if proposals:
                lines.append(L(P(S("  proposals:", C["accent"]))))
            for p in proposals:
                cls = p.get("class", "?")
                ws = p.get("workstream", "")
                rationale = p.get("rationale", "")
                spec_id = p.get("specialist_id", "")
                detail = ""
                if cls == "ASSIGN_SPECIALIST":
                    staffing = p.get("staffing") or {}
                    spec = staffing.get("specialist_id") or spec_id
                    mode = staffing.get("mode", "")
                    detail = " %s (%s)" % (spec, mode) if spec else ""
                elif ws:
                    detail = " %s" % ws
                lines.append(L(P(S("    %s" % cls, C["accent"]),
                                 S(detail, C["bright"]))))
                if rationale:
                    rtw = max(tw - 6, 10)
                    for tl in rationale.strip().split("\n")[:3]:
                        for wr in _wrap_text(tl.strip(), rtw, indent=6,
                                             color=C["dim"]):
                            lines.append(L(P(S("      ", C["frame"]),
                                             *wr)))

    return lines


def _qn(q, n):
    parts = []
    if q:
        parts.append("%dQ" % q)
    if n:
        parts.append("%dNQ" % n)
    return " / ".join(parts)


def _working_now(snapshot):
    """(handle, work, how) for every live session, seat or not; a seat's
    in-flight assignment without a session counts too."""
    out, seen = [], set()
    for s in snapshot.sessions:
        if s.session_state != "running" or not s.specialist_handle:
            continue
        how = "" if s.selection_path == "RETAINED_SEAT" else HOW.get(
            s.selection_path, "")
        work = s.workstream_key or s.sequence_id[:16]
        out.append((s.specialist_handle, work, how))
        seen.add((s.specialist_handle, work))
    for seat in snapshot.taskforce.seats:
        for work in seat.current_list or (
                [seat.current_work] if seat.current_work else []):
            if (seat.specialist_handle, work) not in seen:
                out.append((seat.specialist_handle, work, ""))
                seen.add((seat.specialist_handle, work))
    return out


def _tf_lines(snapshot, now, narrow=False):
    tf = snapshot.taskforce
    counts = []
    if tf.established_count:
        counts.append("%d EST" % tf.established_count)
    if tf.retained_count:
        counts.append("%d RET" % tf.retained_count)
    outside_n = len(tf.outside_pool)
    lines = [L(P(S("%d members" % tf.member_count, C["bright"], True),
                 S(" · " + " · ".join(counts) if counts else "", C["dim"])),
               P(S(" · %d outside" % outside_n, C["dim"]))
               if outside_n else None)]
    main, on = seat_routes(tf.seats)
    if main:
        sample = next(s for s in tf.seats if (
            s.route_name or "%s/%s" % (s.provider or "?", s.model or "?"))
            == main)
        held = any(s.status in _HELD for s in tf.seats)
        lead = ("specialists run on " if not held else
                "every seat runs on " if len(on) == 1 else "seats run on ")
        line = L(P(S(lead, C["dim"])), P(S(route_desc(
            sample.route_name, snapshot.routing, sample.provider,
            sample.model), C["luna"])))
        escalation = snapshot.routing.escalation_route
        if escalation and escalation != "?":
            line.append(P(S(" · escalation %s" % escalation, C["dim"])))
        lines.append(line)
    working = _working_now(snapshot)
    busy_handles = {handle for handle, _, _ in working}
    # Index sessions by sequence_id for per-task detail
    session_by_seq = {}
    session_by_handle = {}
    for s in snapshot.sessions:
        if s.specialist_handle:
            session_by_handle[s.specialist_handle] = s
            if s.sequence_id:
                session_by_seq[s.sequence_id] = s
    if working:
        lines.append(L(P(S("working now  %d tasks" % len(working),
                           C["dim"]))))
        # Group work items by specialist so each handle appears once
        by_handle = {}
        for handle, work, how in working:
            by_handle.setdefault(handle, []).append((work, how))
        for handle, tasks in sorted(by_handle.items()):
            sess_main = session_by_handle.get(handle)
            started = (sess_main.started_utc or sess_main.attempt_since_utc
                       if sess_main else None)
            dur_text = (" · session %s" % _dur(_seconds(started, now))
                        if sess_main and started else "")
            calls_text = (" · %d calls" % sess_main.activity_tools
                          if sess_main and sess_main.activity_tools else "")
            lines.append(L(
                P(S("  ", C["frame"]),
                  S(handle, C["bright"]),
                  S("  %d task%s" % (len(tasks),
                    "" if len(tasks) == 1 else "s"), C["dim"]),
                  S(dur_text, C["dim"]),
                  S(calls_text, C["dim"]))))
            for work, how in tasks:
                # Find the session for THIS specific task
                seq_id = None
                for s in snapshot.sessions:
                    if (s.specialist_handle == handle
                            and (s.workstream_key == work
                                 or (s.sequence_id
                                     and s.sequence_id[:16] == work))):
                        seq_id = s.sequence_id
                        break
                task_sess = session_by_seq.get(seq_id) if seq_id else None
                state_text = ""
                if task_sess:
                    if task_sess.session_state == "finished":
                        state_text = " ✓ result ready"
                    elif task_sess.activity_doing:
                        state_text = " · %s" % _short(
                            _strip_emoji(task_sess.activity_doing), 50)
                    elif task_sess.last_line:
                        state_text = " · %s" % _short(
                            _strip_emoji(task_sess.last_line), 50)
                lines.append(L(
                    P(S("    → ", C["accent"]),
                      S(_short(work, 36), C["bright"]),
                      S(" (%s)" % how if how else "", C["dim"]),
                      S(state_text, C["dim"]))))
            # Session's latest thinking line (once per specialist)
            thought = ""
            if sess_main:
                if sess_main.session_state == "running":
                    thought = _strip_emoji(
                        sess_main.activity_doing or sess_main.last_line or "")
                elif sess_main.session_state == "finished":
                    thought = "result ready, awaiting collection"
            if thought and len(tasks) == 1:
                pass  # already shown inline
            elif thought:
                lines.append(L(P(S("    ", C["frame"]),
                                 S(_short(thought.strip(), 90), C["dim"]))))
    else:
        lines.append(L(P(S("working now ", C["dim"]),
                         S("nobody", C["dim"]))))
    if tf.outside_pool:
        idle_handles = [h for h in tf.outside_pool
                        if h not in busy_handles]
        if idle_handles:
            lines.append(L(P(S("idle specialists", C["dim"]))))
            for handle in idle_handles:
                lines.append(L(
                    P(S("    ", C["frame"]),
                      S(handle, C["bright"]),
                      S(" [idle]", C["dim"]))))

    def label(s):
        return "%s/%s" % (s.capability, ROLE_SHORT.get(s.role, s.role))

    held = [s for s in tf.seats if s.status in _HELD]
    released = [s for s in tf.seats if s.status not in _HELD]
    held.sort(key=lambda s: (0 if s.status == "ESTABLISHED" else 1,
                             s.capability))
    if held:
        cw = min(22, max(len(label(s)) for s in held))
        hw = min(18, max(len(s.specialist_handle) for s in held))
    for s in held:
        busy = bool(s.current_work) or s.specialist_handle in busy_handles
        record = _qn(s.seat_qualifying, s.seat_not_qualifying) or "-"
        route = s.route_name or ("%s/%s" % (s.provider or "?",
                                             s.model or "?"))
        lines.append(L(
            P(S(("▶" if busy else ROLE_ICON.get(s.role, "·")) + " ",
                C["accent"] if busy else C["tf"]),
              S(label(s)[:cw].ljust(cw))),
            P(S(" " + s.specialist_handle[:hw].ljust(hw), C["bright"])),
            P(S(" %s" % SEAT_STATUS.get(s.status, s.status[:3]),
                C["dim"])),
            P(S(" " + record, C["success"])),
            P(S(" on %s" % route, C["luna"]))))
    if released:
        total_q = sum(s.seat_qualifying or 0 for s in released)
        lines.append(L(P(S("%d released seat%s" % (
            len(released), "" if len(released) == 1 else "s"), C["dim"]),
            S(" · %dQ history" % total_q, C["dim"]) if total_q else None)))
    return lines


def _census_groups(census, terminal, open_color):
    """``census`` as groups: open states first, in color."""
    groups = []
    for s in sorted(x for x in census if x not in terminal):
        color = (C["halted"] if s.startswith("HALTED") else C["blocked"]
                 if s in _BLOCKED else open_color)
        groups.append([S("%s %d" % (s, census[s]), color, True)])
    for s in sorted(x for x in census if x in terminal):
        groups.append([S("%s %d" % (s, census[s]), C["dim"])])
    return groups


def _counts(census):
    return ", ".join("%d %s" % (n, k) for k, n in sorted(census.items()))


def _auth_lines(snapshot, now):
    a = snapshot.authority
    t = snapshot.trust
    lv = snapshot.liveness
    seqs = a.sequences_by_state
    total = sum(seqs.values())
    finished = sum(n for s, n in seqs.items() if s in SEQUENCE_TERMINAL)
    lines = []

    # provenance first — the trust chains operators need most
    prov = [p for p in snapshot.sequence_provenance
            if p.state not in ("COMPLETED", "SUPERSEDED", "ABANDONED",
                               "DELEGATION_REVOKED", "PUBLISHED_UNVERIFIED")]
    if not prov:
        prov = snapshot.sequence_provenance[-5:]
    else:
        prov = prov[:8]
    if prov:
        lines.append(L(P(S("provenance:", C["dim"]))))
        for pi, p in enumerate(prov):
            name = p.workstream_key or p.sequence_id[:20]
            is_last = pi == len(prov) - 1
            branch = "└─ " if is_last else "├─ "
            sym, color = _state_mark(p.state)
            lines.append(L(P(
                S("  %s" % branch, C["frame"]),
                S("%s " % sym, color),
                S(name, C["bright"]),
                S("  %s" % p.state, color))))
            indent = "     " if is_last else "  │  "
            proposed = "cycle %d" % p.cycle_id if p.cycle_id else "?"
            lines.append(L(P(
                S("%s├─ " % indent, C["frame"]),
                S("proposed by ", C["dim"]),
                S(proposed, C["accent"]),
                S("  %s" % p.proposal_class if p.proposal_class else "",
                  C["dim"]))))
            assigned = p.specialist_handle or "unassigned"
            path = p.selection_path or ""
            lines.append(L(P(
                S("%s├─ " % indent, C["frame"]),
                S("assigned  ", C["dim"]),
                S(assigned, C["accent"]),
                S("  %s" % path if path else "", C["dim"]),
                S("  decided by %s" % p.decided_by if p.decided_by
                  else "", C["dim"]))))
            if p.provider:
                lines.append(L(P(
                    S("%s├─ " % indent, C["frame"]),
                    S("route     ", C["dim"]),
                    S("%s/%s" % (p.provider, p.model or "?"), C["luna"]),
                    S("  %s/%s" % (p.capability or "?", p.role or "?"),
                      C["dim"]))))
            if p.projection_address:
                lines.append(L(P(
                    S("%s├─ " % indent, C["frame"]),
                    S("prompt    ", C["dim"]),
                    S(p.projection_address, C["dim"]))))
            if p.assignment_outcome:
                lines.append(L(P(
                    S("%s└─ " % indent, C["frame"]),
                    S("outcome   ", C["dim"]),
                    S(p.assignment_outcome,
                      C["success"] if "ACCEPT" in (
                          p.assignment_outcome or "") else C["halted"]))))
            else:
                lines.append(L(P(
                    S("%s└─ " % indent, C["frame"]),
                    S("outcome   ", C["dim"]),
                    S("pending", C["warn"]))))

    # machine state
    lines.append(L(P(S("sequences %d/%d finished" % (finished, total),
                    C["bright"])),
               *_sep_parts(_census_groups(seqs, SEQUENCE_TERMINAL,
                                          C["accent"]), first="  ")))
    attempts = _census_groups(a.attempts_by_state, ATTEMPT_TERMINAL,
                              C["accent"])
    lines.append(L(P(S("attempts  ", C["dim"])),
                   *(_sep_parts(attempts) if attempts
                     else [P(S("none", C["dim"]))])))
    trust = []
    if t.receipts_by_completeness:
        for k, n in sorted(t.receipts_by_completeness.items()):
            bad = k != "COMPLETE"
            trust.append([S("receipts " if not trust else "", C["dim"]),
                          S("%d %s" % (n, k), C["error"] if bad else C["text"],
                            bad), S(" ⚑" if bad else "", C["error"])])
    if t.verifications_by_outcome:
        trust.append([S("verifications ", C["dim"]),
                      S(_counts(t.verifications_by_outcome))])
    if t.effects_by_state:
        trust.append([S("effects ", C["dim"]), S(
            _counts(t.effects_by_state),
            C["error"] if "UNKNOWN_OUTCOME" in t.effects_by_state
            else C["text"])])
    trust.append([S("witnesses %d" % t.witnesses, C["dim"])])
    lines.append(L(*_sep_parts(trust)))
    org = []
    if t.approvals_by_decision:
        org.append([S("permissions ", C["dim"]),
                    S(_counts(t.approvals_by_decision))])
    if t.demonstrations_by_outcome:
        org.append([S("demonstrations ", C["dim"]),
                    S(_counts(t.demonstrations_by_outcome))])
    if t.findings_by_significance:
        org.append([S("findings %d" % sum(
            t.findings_by_significance.values()), C["dim"])])
    org.append([S("CAS %d objects" % a.cas_object_count, C["dim"])])
    org.append([S("%d dependency releases" % a.released_edge_count,
                  C["dim"])])
    lines.append(L(*_sep_parts(org)))
    if lv.sequencer_epoch is not None:
        expires = _parse_utc(lv.sequencer_expires_utc)
        left = (expires - now).total_seconds() if expires else None
        lease = ("lease until %s (%s left)" % (
            _when(lv.sequencer_expires_utc, now), _dur(left))
            if left is not None and left >= 0 else "lease expired %s" % (
                _when(lv.sequencer_expires_utc, now)))
        lines.append(L(
            P(S("sequencer epoch %d · %s" % (lv.sequencer_epoch, lease),
                C["dim"])),
            P(S(" · journal #%d at %s (%s)" % (
                lv.journal_seq, _when(lv.journal_utc, now),
                _ago(lv.journal_utc, now)), C["dim"]))
            if lv.journal_seq is not None else None))
    # health: actionable authority state
    health = []
    halted_n = seqs.get("HALTED", 0)
    if halted_n:
        health.append([S("%d HALTED" % halted_n, C["halted"], True)])
    blocked_n = sum(seqs.get(s, 0) for s in _BLOCKED)
    if blocked_n:
        health.append([S("%d BLOCKED" % blocked_n, C["blocked"])])
    incomplete = a.attempts_by_state
    ec = incomplete.get("EVIDENCE_COMPLETE", 0)
    if ec:
        health.append([S("%d awaiting reconciliation" % ec, C["warn"])])
    if health:
        lines.append(L(P(S("health ", C["dim"])), *_sep_parts(
            health, first="", sep=" · ")))

    # principal attribution — tree format
    _PRINCIPAL_LABEL = {
        "coordinator": ("Coordinator", C["coord"]),
        "orchestrator": ("Orchestrator", C["orch"]),
        "planner": ("Engineer", C["eng"]),
        "agent_factory": ("Taskforce dispatch", C["tf"]),
        "collector": ("Taskforce collection", C["tf"]),
    }
    principals = snapshot.principal_activity
    if principals:
        lines.append(L(P(S("principals:", C["dim"]))))
        pkeys = sorted(principals)
        for pi, principal in enumerate(pkeys):
            acts = principals[principal]
            is_last_p = pi == len(pkeys) - 1
            branch = "└─ " if is_last_p else "├─ "
            total = 0
            for v in acts.values():
                if isinstance(v, dict):
                    total += v.get("n", 0)
                else:
                    total += v
            label, lcolor = _PRINCIPAL_LABEL.get(
                principal, (principal, C["bright"]))
            lines.append(L(P(
                S("  %s" % branch, C["frame"]),
                S(label, lcolor, True),
                S("  %d total" % total, C["dim"]))))
            items = [(k, v) for k, v in sorted(acts.items())
                     if (isinstance(v, dict) and v.get("n"))
                     or (not isinstance(v, dict) and v)]
            for ai, (k, v) in enumerate(items):
                is_last_a = ai == len(items) - 1
                indent = "     " if is_last_p else "  │  "
                sub_branch = "└─ " if is_last_a else "├─ "
                if isinstance(v, dict):
                    n = v.get("n", 0)
                    detail_items = v.get("items", [])
                else:
                    n = v
                    detail_items = []
                lines.append(L(P(
                    S("%s%s" % (indent, sub_branch), C["frame"]),
                    S("%s" % k, C["dim"]),
                    S("  %d" % n, C["accent"]))))
                # third level: every item
                if detail_items:
                    sub_indent = (indent +
                                  ("     " if is_last_a else "  │  "))
                    for di, item in enumerate(detail_items):
                        is_last_d = di == len(detail_items) - 1
                        d_branch = "└─ " if is_last_d else "├─ "
                        lines.append(L(P(
                            S("%s%s" % (sub_indent, d_branch), C["frame"]),
                            S(str(item), C["dim"]))))

    # budget gauges — active objectives only
    active_obj = {o.objective_id for o in snapshot.objectives
                  if o.status not in _COMPLETE}
    active_budgets = [b for b in snapshot.budget_state
                      if b["objective_id"] in active_obj]
    if active_budgets:
        lines.append(L(P(S("budgets:", C["dim"]))))
        for bi, b in enumerate(active_budgets):
            cu, cm = b["contracts_used"], b["contracts_max"]
            au, am = b["attempts_used"], b["attempts_max"]
            is_last = bi == len(active_budgets) - 1
            branch = "└─ " if is_last else "├─ "
            lines.append(L(P(
                S("  %s" % branch, C["frame"]),
                S(b["objective_id"], C["bright"]))))
            indent = "     " if is_last else "  │  "
            lines.append(L(P(
                S("%s├─ " % indent, C["frame"]),
                S("contracts ", C["dim"]),
                S("%d/%d" % (cu, cm),
                  C["error"] if cu >= cm else
                  C["warn"] if cu >= cm - 1 else C["dim"]))))
            lines.append(L(P(
                S("%s└─ " % indent, C["frame"]),
                S("attempts  ", C["dim"]),
                S("%d/%d" % (au, am),
                  C["error"] if au >= am else
                  C["warn"] if au >= am - 2 else C["dim"]))))

    return lines


# ── bands ─────────────────────────────────────────────────────────────

def _activity_part(s, now):
    """What a live session has done, from its own record (a Codex
    rollout), else from its stdout, else that nothing is recorded yet."""
    if s.activity_events:
        bits = ["%d tool call%s" % (s.activity_tools,
                                    "" if s.activity_tools == 1 else "s")]
        if s.activity_done:
            bits.append("task complete")
        elif s.activity_doing:
            bits.append(_short(_strip_emoji(s.activity_doing), 40))
        if s.recent_tools:
            last_tools = s.recent_tools[-3:]
            bits.append("recent: %s" % ", ".join(last_tools))
        if s.recent_files:
            last_file = s.recent_files[-1]
            name = last_file.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
            bits.append("wrote %s" % name)
        if s.activity_utc:
            bits.append("last %s" % _ago(s.activity_utc, now))
        return P(S(" · " + " · ".join(bits)))
    if s.last_line:
        return P(S(" · " + _short(_strip_emoji(s.last_line), 50), C["dim"]),
                 S(" (%s)" % _ago(s.output_utc, now), C["dim"]))
    return P(S(" · no activity recorded yet", C["dim"]))


def _exec_tail(snapshot):
    """The EXECUTING title's counts: sessions running, sessions ended but
    not collected, and attempts in flight with no live session."""
    ended = sum(1 for s in snapshot.sessions
                if s.session_state == "finished")
    bits = ["%d running" % (len(snapshot.sessions) - ended)]
    if ended:
        bits.append("%d ended, not collected" % ended)
    after = snapshot.after_session or {}
    if after:
        bits.append("%d past the session (%s)" % (
            sum(after.values()), ", ".join(
                "%s %d" % (k, n) for k, n in sorted(after.items()))))
    if snapshot.before_session:
        bits.append("%d not started" % snapshot.before_session)
    return " · ".join(bits)


def _exec_lines(snapshot, now, tree=False, expand=False):
    """EXECUTING band content. Default: step-grouped summary with
    sub-second clustering and lifecycle grouping on authority.
    s: expand sub-second clusters. t: full flat tree."""
    if tree:
        lines = _driver_step_tree(snapshot, now, expand_authority=True)
        if lines:
            return lines
    lines = _exec_default(snapshot, now, expand=expand)
    return lines if lines else _reasoning_lines(snapshot, now)


def _cluster_events(events, threshold=1.0):
    """Group consecutive events that are less than threshold seconds apart."""
    if not events:
        return []
    clusters = []
    current = [events[0]]
    for ev in events[1:]:
        gap = _seconds(ev.timestamp, current[-1].timestamp)
        if gap is not None and abs(gap) <= threshold:
            current.append(ev)
        else:
            clusters.append(current)
            current = [ev]
    clusters.append(current)
    return clusters


_LAYER_COLOR = {
    "coordinator": C["coord"], "orchestrator": C["orch"],
    "engineer": C["eng"], "taskforce": C["tf"],
    "authority": C["auth"],
}


def _ev_color(summary, layer=""):
    base = _LAYER_COLOR.get(layer, C["dim"])
    if layer == "authority":
        if "COMPLETED" in summary:
            return C["success"]
        if "HALTED" in summary:
            return C["halted"]
        if "VERIFIED" in summary:
            return C["success"]
        return base
    return base


def _step_summary(events):
    """One-line summary of what happened in a driver step."""
    parts = []
    for ev in events:
        s = ev.summary or ""
        if "COMPLETED" in s:
            name = s.split()[0] if s.split() else "?"
            if name not in parts:
                parts.append("✦ %s" % name)
        elif "-> EXECUTING" in s:
            name = s.split()[0] if s.split() else "?"
            if "▶ %s" % name not in parts:
                parts.append("▶ %s" % name)
        elif "seat assigned" in s or "staffed" in s:
            parts.append("staffed")
        elif "orchestration cycle" in s:
            parts.append("orchestrator")
        elif "cycle" in s and ev.layer == "engineer":
            parts.append("engineer")
        elif "demonstration" in s:
            parts.append("demo")
        elif "admitted" in s and ev.layer == "coordinator":
            parts.append("admitted")
    seen = set()
    unique = []
    for p in parts:
        if p not in seen:
            seen.add(p)
            unique.append(p)
    return " · ".join(unique[:5]) if unique else "%d events" % len(events)


def _layer_summary(events, layer):
    """One-line summary for a layer header."""
    if layer == "authority":
        names = set()
        completed = []
        executing = []
        for ev in events:
            s = ev.summary or ""
            name = s.split()[0] if s.split() else ""
            if name and not name.startswith("at_") and "." not in name:
                names.add(name)
            if "COMPLETED" in s:
                completed.append(name)
            elif "-> EXECUTING" in s or "-> RUNNING" in s:
                executing.append(name)
        parts = []
        if completed:
            parts.append("✦ %s" % ", ".join(
                sorted(set(completed))))
        if executing:
            parts.append("▶ %s" % ", ".join(
                sorted(set(executing))))
        remaining = sorted(names - set(completed) - set(executing))
        if remaining and not parts:
            parts.append(", ".join(remaining[:3]))
        return " · ".join(parts) if parts else "%d transitions" % len(events)
    if layer == "taskforce":
        parts = []
        for ev in events:
            s = ev.summary or ""
            if "seat assigned" in s:
                target = s.split("->")[-1].strip() if "->" in s else ""
                parts.append("staffed %s" % target if target else "staffed")
            elif "demonstration" in s:
                cap = s.split("QUALIFYING")[-1].strip() if "QUALIFYING" in s else ""
                parts.append("demo %s" % cap if cap else "demo")
            elif "tools:" in s:
                parts.append("session active")
        seen = set()
        unique = []
        for p in parts:
            if p not in seen:
                seen.add(p)
                unique.append(p)
        return " · ".join(unique[:3]) if unique else "%d events" % len(events)
    if layer == "orchestrator":
        for ev in events:
            s = ev.summary or ""
            if "orchestration cycle" in s:
                return s
        return "%d events" % len(events)
    if layer == "engineer":
        for ev in events:
            return ev.summary or "%d events" % len(events)
        return "%d events" % len(events)
    return "%d events" % len(events)


def _exec_default(snapshot, now, expand=False):
    """Default EXECUTING view: step-grouped summary. Groups recent events
    into driver steps by time gaps. Within each layer, events <1s apart
    are clustered into one line (expand=True shows them individually)."""
    events = snapshot.recent_events
    if not events:
        return _reasoning_lines(snapshot, now)

    lv = snapshot.liveness
    lines = []

    # Current sessions at top
    running = [s for s in snapshot.sessions if s.session_state == "running"]
    if running:
        for s in running:
            handle = s.specialist_handle or "?"
            work = s.workstream_key or (
                s.sequence_id[:16] if s.sequence_id else "?")
            route = s.route_name or ("%s/%s" % (
                s.provider or "?", s.model or "?"))
            started = s.started_utc or s.attempt_since_utc
            dur_text = ""
            if started:
                d = _seconds(started,
                             now.strftime("%Y-%m-%dT%H:%M:%SZ"))
                dur_text = " %s" % _dur(d) if d else ""
            lines.append(L(
                P(S("▶ ", C["accent"]),
                  S(handle, C["bright"], True),
                  S(" → %s" % work, C["accent"]),
                  S("  on %s" % route, C["luna"]),
                  S(dur_text, C["dim"]))))
            doing = _strip_emoji(
                s.activity_doing or s.last_line or "")
            if doing:
                lines.append(L(P(S("  ", C["frame"]),
                                 S(_short(doing, 100), C["dim"]))))
            if s.activity_tools:
                parts = [S("  %d tool calls" % s.activity_tools, C["dim"])]
                if s.activity_utc:
                    parts.append(S("  last %s" % _ago(s.activity_utc, now),
                                   C["dim"]))
                if s.recent_tools:
                    parts.append(S("  recent: %s" % ", ".join(
                        s.recent_tools[-5:]), C["dim"]))
                lines.append(L(P(*parts)))

    # Filter to 12-hour window
    cutoff = (now - __import__("datetime").timedelta(hours=12)) \
        .strftime("%Y-%m-%dT%H:%M:%SZ")
    windowed = [ev for ev in events if (ev.timestamp or "") >= cutoff]
    if not windowed:
        windowed = events[:30]

    # Group into steps by time gaps > 15s (all layers together)
    steps = []
    current_step = []
    for ev in reversed(windowed):
        if not ev.timestamp:
            continue
        if current_step:
            prev_ts = current_step[-1].timestamp
            gap = _seconds(prev_ts, ev.timestamp)
            if gap is not None and gap > 15:
                steps.append(current_step)
                current_step = []
        current_step.append(ev)
    if current_step:
        steps.append(current_step)

    _PHASE_ORDER = {
        "coordinator": 0, "orchestrator": 1, "engineer": 2,
        "taskforce": 3, "authority": 4,
    }

    for si, step_events in enumerate(steps[-20:]):
        if not step_events:
            continue
        oldest = min(ev.timestamp for ev in step_events)
        newest = max(ev.timestamp for ev in step_events)
        dur = _seconds(oldest, newest)
        dur_str = " %s" % _dur(dur) if dur and dur > 0 else ""
        is_last = si == len(steps[-8:]) - 1

        active = False
        if is_last and lv.driver_step_utc:
            expires = _parse_utc(lv.driver_expires_utc)
            active = expires is not None and expires >= now

        step_sym = "▶" if active else "·"
        step_color = C["accent"] if active else C["dim"]

        by_layer = {}
        for ev in step_events:
            by_layer.setdefault(ev.layer, []).append(ev)

        step_summary = _step_summary(step_events)
        lines.append(L(P(
            S("%s " % step_sym, step_color),
            S("step ", C["bright"] if active else C["dim"], active),
            S(_precise(oldest, now), C["dim"]),
            S(dur_str, C["dim"]),
            S("  %s" % step_summary, C["dim"]))))

        layers = sorted(by_layer.keys(),
                        key=lambda k: _PHASE_ORDER.get(k, 9))
        for li, layer in enumerate(layers):
            layer_events = by_layer[layer]
            is_last_layer = li == len(layers) - 1
            branch = "└─ " if is_last_layer else "├─ "
            icon, color = LAYER.get(layer, ("·", C["dim"]))
            label, lcolor = {
                "coordinator": ("COORDINATOR", C["coord"]),
                "orchestrator": ("ORCHESTRATOR", C["orch"]),
                "engineer": ("ENGINEER", C["eng"]),
                "taskforce": ("TASKFORCE", C["tf"]),
                "authority": ("AUTHORITY", C["auth"]),
            }.get(layer, (layer.upper(), C["dim"]))
            indent = "│  " if not is_last_layer else "   "

            # Authority: flat rendering, skip leases
            if layer == "authority":
                real = [ev for ev in layer_events
                        if "instance_lease" not in (ev.summary or "")]
                leases = len(layer_events) - len(real)
                if not real:
                    if leases:
                        lines.append(L(P(
                            S("  %s" % branch, C["frame"]),
                            S("%s " % icon, lcolor),
                            S(label, lcolor, True),
                            S("  lease renewal", C["dim"]))))
                    continue
                auth_summary = _layer_summary(real, "authority")
                lines.append(L(P(
                    S("  %s" % branch, C["frame"]),
                    S("%s " % icon, lcolor),
                    S(label, lcolor, True),
                    S("  %s" % auth_summary, C["dim"]))))
                for ei, ev in enumerate(real):
                    is_last_ev = ei == len(real) - 1
                    ev_branch = "└─ " if is_last_ev else "├─ "
                    summary = ev.summary or ""
                    ts = _precise(ev.timestamp, now) \
                        if ev.timestamp else ""
                    lines.append(L(P(
                        S("  %s%s" % (indent, ev_branch), C["frame"]),
                        S(ts + " " if ts else "", C["dim"]),
                        S(_short(summary, 100),
                          _ev_color(summary, layer)))))
                continue

            layer_summary = _layer_summary(layer_events, layer)
            lines.append(L(P(
                S("  %s" % branch, C["frame"]),
                S("%s " % icon, lcolor),
                S(label, lcolor, True),
                S("  %s" % layer_summary, C["dim"]))))
            for ei, ev in enumerate(layer_events):
                is_last_ev = ei == len(layer_events) - 1
                ev_branch = "└─ " if is_last_ev else "├─ "
                summary = ev.summary or ""
                ts = _precise(ev.timestamp, now) \
                    if ev.timestamp else ""
                lines.append(L(P(
                    S("  %s%s" % (indent, ev_branch), C["frame"]),
                    S(ts + " " if ts else "", C["dim"]),
                    S(_short(summary, 100),
                      _ev_color(summary, layer)))))

    # Wait indicator
    if not running and events:
        last_ev = events[0].timestamp
        if last_ev:
            idle = _seconds(last_ev,
                            now.strftime("%Y-%m-%dT%H:%M:%SZ"))
            if idle and idle > 30:
                lines.append(L(P(
                    S("◫ ", C["blocked"]),
                    S("waiting for specialists", C["blocked"]),
                    S("  %s" % _dur(idle), C["dim"]))))

    return lines if lines else _reasoning_lines(snapshot, now)


def _driver_step_tree(snapshot, now, expand_authority=False):
    """Tree-structured view of recent activity organized by layer.

    Shows all events grouped by principal layer, each event with its
    full text. Authority events use lifecycle grouping by default
    (completed sequences collapse to compact blocks). When
    expand_authority is True, authority events render flat."""

    events = snapshot.recent_events
    if not events:
        return []

    lv = snapshot.liveness
    lines = []

    # Driver state header
    if lv.driver_step_utc:
        expires = _parse_utc(lv.driver_expires_utc)
        active = expires is not None and expires >= now
        if active:
            left = (expires - now).total_seconds()
            lines.append(L(P(
                S("● ", C["success"]),
                S("driver running", C["success"], True),
                S("  step %s" % _ago(lv.driver_step_utc, now), C["dim"]),
                S("  lease %s" % _dur(left), C["dim"]))))
        else:
            lines.append(L(P(
                S("○ ", C["warn"]),
                S("driver lease expired", C["warn"]),
                S("  last step %s" % _ago(lv.driver_step_utc, now),
                  C["dim"]))))
    else:
        lines.append(L(P(S("○ ", C["dim"]),
                         S("driver not running", C["dim"]))))

    # Current sessions — what is executing right now
    running = [s for s in snapshot.sessions if s.session_state == "running"]
    if running:
        lines.append(L(P(S("▶ ", C["accent"]),
                         S("%d session%s executing" % (
                             len(running),
                             "" if len(running) == 1 else "s"),
                           C["accent"], True))))
        for s in running:
            handle = s.specialist_handle or "?"
            work = s.workstream_key or s.sequence_id[:16] if s.sequence_id else "?"
            route = s.route_name or ("%s/%s" % (s.provider or "?", s.model or "?"))
            started = s.started_utc or s.attempt_since_utc
            dur_text = ""
            if started:
                d = _seconds(started, now.strftime("%Y-%m-%dT%H:%M:%SZ"))
                dur_text = " %s" % _dur(d) if d else ""
            lines.append(L(
                P(S("  ├─ ", C["frame"]),
                  S(handle, C["bright"], True),
                  S(" → %s" % work, C["accent"]),
                  S("  on %s" % route, C["luna"]),
                  S(dur_text, C["dim"]))))
            doing = _strip_emoji(
                s.activity_doing or s.last_line or "")
            if doing:
                lines.append(L(P(S("  │  ", C["frame"]),
                                 S(_short(doing, 90), C["dim"]))))
            if s.activity_tools:
                lines.append(L(P(S("  │  ", C["frame"]),
                                 S("%d tool calls" % s.activity_tools, C["dim"]),
                                 S("  last %s" % _ago(s.activity_utc, now),
                                   C["dim"]) if s.activity_utc else None)))
            if s.recent_tools:
                lines.append(L(P(S("  │  ", C["frame"]),
                                 S("recent: %s" % ", ".join(
                                     s.recent_tools[-5:]), C["dim"]))))

    # Recent events organized by layer — the principal tree
    _LAYER_ORDER = [
        ("coordinator", "COORDINATOR", C["coord"]),
        ("orchestrator", "ORCHESTRATOR", C["orch"]),
        ("engineer", "ENGINEER", C["eng"]),
        ("taskforce", "TASKFORCE", C["tf"]),
        ("authority", "AUTHORITY", C["auth"]),
    ]

    if expand_authority:
        recent = events
    else:
        cutoff = (now - __import__("datetime").timedelta(hours=12)) \
            .strftime("%Y-%m-%dT%H:%M:%SZ")
        recent = [ev for ev in events if (ev.timestamp or "") >= cutoff]
        if not recent:
            recent = events[:30]
    by_layer = {}
    for ev in recent:
        by_layer.setdefault(ev.layer, []).append(ev)

    shown_layers = [(layer, label, color) for layer, label, color
                    in _LAYER_ORDER if layer in by_layer]

    for li, (layer, label, lcolor) in enumerate(shown_layers):
        layer_events = by_layer[layer]
        is_last = li == len(shown_layers) - 1
        branch = "└─ " if is_last else "├─ "
        icon, _ = LAYER.get(layer, ("·", C["dim"]))

        # Skip lease-only authority layers
        real_events = [ev for ev in layer_events
                       if "instance_lease" not in (ev.summary or "")]
        if not real_events and layer == "authority":
            lease_n = len(layer_events)
            lines.append(L(P(
                S(branch, C["frame"]),
                S("%s " % icon, lcolor),
                S(label, lcolor, True),
                S("  %d lease renewal%s" % (
                    lease_n, "" if lease_n == 1 else "s"), C["dim"]))))
            continue

        lines.append(L(P(
            S(branch, C["frame"]),
            S("%s " % icon, lcolor),
            S(label, lcolor, True),
            S("  %d events" % len(layer_events), C["dim"]))))

        indent = "│  " if not is_last else "   "

        if layer == "authority" and not expand_authority:
            grouped, _ = _event_lines(layer_events, now)
            for row in grouped:
                lines.append(L(P(S("  %s" % indent, C["frame"])),
                               *row))
        else:
            for ei, ev in enumerate(layer_events):
                is_last_ev = ei == len(layer_events) - 1
                ev_branch = "└─ " if is_last_ev else "├─ "
                summary = ev.summary or ""
                ts = _precise(ev.timestamp, now) if ev.timestamp else ""

                ev_color = _ev_color(summary, layer)

                lines.append(L(P(
                    S("  %s%s" % (indent, ev_branch), C["frame"]),
                    S(ts + " " if ts else "", C["dim"]),
                    S(_short(summary, 90), ev_color))))

    # Wait indicator
    if running:
        pass  # sessions are executing, no wait
    elif events:
        last_ev = events[0].timestamp
        if last_ev:
            idle = _seconds(last_ev, now.strftime("%Y-%m-%dT%H:%M:%SZ"))
            if idle and idle > 30:
                lines.append(L(P(
                    S("◫ ", C["blocked"]),
                    S("waiting for specialists", C["blocked"]),
                    S("  %s" % _dur(idle), C["dim"]))))

    return lines


def _reasoning_lines(snapshot, now):
    """The reasoning block under EXECUTING: what each principal was
    thinking when it made the decisions that led to the current work."""
    lines = []
    r = snapshot.latest_reasoning
    if not r:
        return lines

    coord = r.get("coordinator")
    if coord:
        lines.append(L(P(S("  ┌ COORDINATOR ", C["coord"], True),
                         S("admission reasoning", C["dim"]))))
        for d in (coord if isinstance(coord, list) else [coord]):
            mode = d.get("elevation_mode", "?")
            route = d.get("route") or "none"
            obj = d.get("objective_id", "?")
            ts = (d.get("created_utc") or "")[:19]
            features = d.get("features") or {}
            feat_names = ", ".join(sorted(features)) if features else "none"
            lines.append(L(P(S("  │ ", C["frame"]),
                             S(ts + "  ", C["dim"]),
                             S(obj, C["bright"]),
                             S(" → %s" % mode, C["accent"]),
                             S(" route %s" % route, C["dim"]))))
            lines.append(L(P(S("  │ ", C["frame"]),
                             S(ts + "  ", C["dim"]),
                             S("features: %s" % feat_names, C["dim"]))))

    orch = r.get("orchestrator")
    if orch:
        orch_ts = (orch.get("recorded_utc") or "")[:19]
        lines.append(L(P(S("  ├ ORCHESTRATOR ", C["orch"], True),
                         S("cycle %s" % orch.get("cycle_id", "?"), C["dim"]),
                         S("  %s" % orch.get("policy_id", ""), C["dim"]),
                         S("  %s" % orch_ts, C["dim"]))))
        decisions = orch.get("decisions") or []
        for d in decisions:
            cls = d.get("class") or "?"
            title = d.get("title") or d.get("node_key") or ""
            d_ts = (d.get("created_utc") or d.get("recorded_utc")
                    or orch_ts)[:19]
            status = ""
            app = orch.get("application_results") or []
            for ar in app:
                if ar.get("node_key") == d.get("node_key"):
                    status = " → %s" % (ar.get("status") or "applied")
                    break
            lines.append(L(P(S("  │ ", C["frame"]),
                             S(d_ts + "  ", C["dim"]),
                             S(cls, C["accent"]),
                             S(" %s" % _short(title, 50), C["bright"]),
                             S(status, C["dim"]))))
            thought = d.get("description") or d.get("rationale") \
                or d.get("question") or ""
            if thought:
                for tl in thought.strip().split("\n")[:3]:
                    lines.append(L(P(S("  │   ", C["frame"]),
                                     S("          ", C["dim"]),
                                     S(_short(tl.strip(), 70), C["dim"]))))

    live_thinking = snapshot.live_engineer_thinking
    if live_thinking:
        lines.append(L(P(S("  ├ ENGINEER ", C["eng"], True),
                         S("thinking...", C["accent"]))))
        for i, tl in enumerate(live_thinking.strip().split("\n")[-8:]):
            lines.append(L(P(S("  │ ", C["frame"]),
                             S(_short(tl.strip(), 90),
                               C["bright"] if i == 0 else C["dim"]))))

    eng = r.get("engineer")
    if eng:
        exchange = eng.get("exchange") or {}
        reasoned = exchange.get("reasoned", True)
        eng_ts = (eng.get("recorded_utc") or "")[:19]
        lines.append(L(P(S("  ├ ENGINEER ", C["eng"], True),
                         S("cycle %s" % eng.get("cycle_id", "?"), C["dim"]),
                         S("  %s" % ("reasoned" if reasoned else "reflex"),
                           C["accent"] if reasoned else C["dim"]),
                         S("  %s" % eng_ts, C["dim"]))))
        attempts = exchange.get("attempts") or []
        for att in attempts[-1:]:
            thought_text = (att.get("thinking") or att.get("reasoning")
                            or att.get("response") or "")
            if thought_text:
                for i, text_line in enumerate(
                        thought_text.strip().split("\n")[-8:]):
                    lines.append(L(P(S("  │ ", C["frame"]),
                                     S(eng_ts + "  " if i == 0
                                       else "                     ", C["dim"]),
                                     S(_short(text_line.strip(), 80),
                                       C["bright"] if i == 0
                                       else C["dim"]))))
        # proposals
        proposals = eng.get("proposals") or []
        for p in proposals:
            cls = p.get("class", "?")
            rationale = p.get("rationale", "")
            spec_id = p.get("specialist_id", "")
            ws = p.get("workstream", "")
            p_ts = (p.get("created_utc") or p.get("recorded_utc")
                    or eng_ts)[:19]
            detail = ""
            if cls == "ASSIGN_SPECIALIST":
                staffing = p.get("staffing") or {}
                spec = staffing.get("specialist_id") or spec_id
                mode = staffing.get("mode", "")
                detail = " %s (%s)" % (spec, mode) if spec else ""
            elif ws:
                detail = " %s" % ws
            lines.append(L(P(S("  │ ", C["frame"]),
                             S(p_ts + "  ", C["dim"]),
                             S(cls, C["accent"]),
                             S(detail, C["bright"]))))
            if rationale:
                lines.append(L(P(S("  │   ", C["frame"]),
                                 S("          ", C["dim"]),
                                 S(_short(rationale, 70), C["dim"]))))

    if lines:
        lines.append(L(P(S("  └", C["frame"]))))
    return lines


def _item_line(it, lead, kw, now, wide=True):
    sym, color = _state_mark(it.state)
    since = ""
    if it.since_utc:
        age = _dur(_seconds(it.since_utc, now))
        since = (" %s · %s" % (_when(it.since_utc, now), age) if wide
                 else " " + age)
    parts = [P(S("   " + lead, C["frame"]), S(sym + " ", color),
               S(_short(it.workstream_key, kw).ljust(kw) + " ", C["bright"]),
               S(it.state or "no sequence", color, True), S(since, C["dim"]))]
    if it.holder:
        how = HOW.get(it.selection_path, "")
        parts.append(P(S("   %s%s" % (it.holder, " · " + how if how else ""))))
    # orchestration node metadata — specific details
    if it.kind == "node":
        meta = []
        if it.realization_kind:
            _KIND_LABEL = {
                "TASK_CONTRACT": "contract",
                "ENGINEER_REASONING": "engineer reasoning",
                "CONTROL": "control node",
            }
            meta.append(_KIND_LABEL.get(it.realization_kind,
                                        it.realization_kind))
        if it.capability:
            meta.append(it.capability)
        if it.work_profile:
            _PROFILE_LABEL = {
                "RESEARCH": "read-only research",
                "IMPLEMENTATION": "source-modifying",
                "ENGINEERING": "engineering design",
            }
            meta.append(_PROFILE_LABEL.get(it.work_profile,
                                           it.work_profile))
        if it.output_kind:
            _OUTPUT_LABEL = {
                "RESEARCH_ARTIFACT": "produced research artifact",
                "ENGINEERING_DECISION": "produced engineering decision",
                "ACCEPTED_ARTIFACT": "produced accepted artifact",
                "REVIEW_RESULT": "produced review result",
                "EFFECT_RESULT": "produced effect result",
            }
            meta.append(_OUTPUT_LABEL.get(it.output_kind, it.output_kind))
        if it.output_sha256:
            meta.append("CAS %s" % it.output_sha256[:20])
        if it.sequence_id:
            meta.append("seq %s" % it.sequence_id[:20])
        if meta:
            parts.append(P(S("   [%s]" % " · ".join(meta), C["dim"])))
    state = it.state or ""
    if state == "PLANNED":
        parts.append(P(S(" · not started", C["dim"])))
    elif state.startswith("HALTED"):
        # the halting rule and the halt in words (the receipt state, or
        # what a reason code means); the recorded text stays in --json
        cause = it.halt_cause or ("receipt %s" % it.halt_completeness
                                  if it.halt_completeness else it.halt_reason)
        why = " ".join(x for x in (it.halt_rule, cause) if x)
        if why:
            parts.append(P(S(" · " + why, C["halted"])))
        if it.next_staffing:
            parts.append(P(S(" · next: %s" % it.next_staffing, C["dim"])))
    elif state in _BLOCKED:
        waits = [e for e in it.predecessors if not e.released_utc]
        if waits:
            parts.append(P(S(" · waits on " + ", ".join(
                "%s (%s)" % (e.predecessor_key or e.edge_id,
                             e.predecessor_state or "?") for e in waits),
                C["blocked"])))
    elif it.attempt_state:
        parts.append(P(S(" · attempt %s" % it.attempt_state, C["accent"])))
    elif state == "SUPERSEDED":
        parts.append(P(S(" · replaced", C["dim"])))
    elif state == "COMPLETED" and it.assignment_outcome:
        parts.append(P(S(" · " + OUTCOME_LABEL.get(it.assignment_outcome, (
            "", it.assignment_outcome.lower()))[1], C["success"])))
    elif state in _QUEUED:
        parts.append(P(S(" · next: %s" % (it.next_staffing or "staffing"),
                         C["dim"])))
    return parts


def _item_key(it):
    return it.item_id or it.sequence_id


def _find_replacement(superseded_it, items):
    """Find a replacement workstream for a SUPERSEDED item by name pattern."""
    base = superseded_it.workstream_key
    for it in items:
        if it.workstream_key == base:
            continue
        if (it.workstream_key.startswith(base)
                and it.state in ("COMPLETED", "EXECUTING", "READY",
                                 "DECLARED")):
            return it
        prefix = base.rsplit("-", 1)[0] if "-" in base else base
        if (it.workstream_key.startswith(prefix)
                and it.workstream_key != base
                and it.state in ("COMPLETED", "EXECUTING", "READY",
                                 "DECLARED")):
            return it
    return None


def _project_tree(project, now, wide=True):
    if not project.items:
        return []
    kw = min(36, max(len(it.workstream_key) for it in project.items))
    by_item = {_item_key(it): it for it in project.items if _item_key(it)}
    children, roots = {}, []
    for it in project.items:
        parents = [e.predecessor_item_id or e.predecessor_sequence_id
                   for e in it.predecessors
                   if (e.predecessor_item_id or e.predecessor_sequence_id)
                   in by_item
                   and (e.predecessor_item_id or e.predecessor_sequence_id)
                   != _item_key(it)]
        if parents:
            children.setdefault(parents[0], []).append(it)
        else:
            roots.append(it)
    lines, seen = [], set()
    replacement_shown = set()

    def emit(it, lead, is_last, depth):
        if id(it) in seen:
            return
        seen.add(id(it))
        branch = "" if depth == 0 else ("└▶ " if is_last else "├▶ ")
        lines.append(_item_line(it, lead + branch, kw, now, wide))
        if it.state == "SUPERSEDED":
            repl = _find_replacement(it, project.items)
            if repl:
                replacement_shown.add(id(repl))
                indent = lead + ("   " if is_last or depth == 0
                                 else "│  ")
                rsym, rcolor = _state_mark(repl.state)
                outcome = ""
                if repl.assignment_outcome:
                    outcome = " / %s" % OUTCOME_LABEL.get(
                        repl.assignment_outcome,
                        ("", repl.assignment_outcome.lower()))[1]
                lines.append(L(P(
                    S("   %s↳ " % indent, C["flow_lit"]),
                    S(repl.workstream_key, C["bright"]),
                    S(" %s%s" % (repl.state or "?", outcome),
                      rcolor))))
        kids = children.get(_item_key(it), [])
        for i, kid in enumerate(kids):
            emit(kid, lead + ("" if depth == 0 else (
                "   " if is_last else "│  ")), i == len(kids) - 1, depth + 1)

    for i, it in enumerate(roots):
        emit(it, "", i == len(roots) - 1, 0)
    for it in project.items:
        if id(it) not in seen:
            emit(it, "", True, 0)
    return lines


def _dag_lines(snapshot, now, wide=True):
    objectives = {o.objective_id: o for o in snapshot.objectives}
    live, closed = [], []
    for p in list(snapshot.projects) + list(snapshot.plans):
        o = objectives.get(p.objective_id)
        if p.status == "ACTIVE" or (o and o.status not in _COMPLETE):
            live.append(p)
        else:
            closed.append(p)

    def created(p):
        o = objectives.get(p.objective_id)
        return (o.created_utc if o else "") or ""

    live.sort(key=created, reverse=True)
    # a project with no work items next to a plan of the same objective is
    # one heading: the plan's tasks were never bound to it
    planned = {p.objective_id for p in live if p.kind == "plan" and p.items}
    unbound = {}
    for p in live:
        if p.kind == "project" and not p.items and p.objective_id in planned:
            unbound.setdefault(p.objective_id, []).append(p.project_id[:7])
    live = [p for p in live if not (p.kind == "project" and not p.items
                                    and p.objective_id in planned)]
    lines = []
    binding_hist = snapshot.node_binding_history or {}
    # a project heading is one row: the title is free text and comes last,
    # so it is what a narrow row cuts
    for p in live:
        done = sum(1 for it in p.items if it.state == "COMPLETED")
        if p.kind == "plan" and unbound.get(p.objective_id):
            where = "%s, not bound to %s" % (
                p.title, ", ".join(unbound[p.objective_id]))
        elif p.kind == "plan":
            where = "%s, no project" % p.title
        else:
            where = p.project_id[:7]
        lines.append(L(P(
            S("◆ ", C["coord"]), S(p.objective_id, C["bright"], True),
            S("  %d/%d done · %s opened %s" % (
                done, len(p.items), where, _when(p.opened_utc, now)),
                C["dim"]),
            S("  " + p.title if p.kind == "project" else ""))))
        planned = [it for it in p.items if it.state == "PLANNED"]
        if p.items and len(planned) == len(p.items):
            # nothing started: one row names the tasks
            lines.append(L(P(S("   ○ %d task%s planned, none started" % (
                len(planned), "" if len(planned) == 1 else "s"), C["dim"])),
                *_sep_parts([[S(_short(it.workstream_key, 36), C["dim"])]
                             for it in planned], first=": ", sep=", ")))
            continue
        lines.extend(_project_tree(p, now, wide) or [
            L(P(S("   no workstreams yet", C["dim"])))])
        tasks = [it for it in p.items if it.kind == "node"]
        if len(tasks) > 1 and not any(it.predecessors for it in tasks):
            lines.append(L(P(S("   no dependencies recorded between these"
                               " %d tasks" % len(tasks), C["warn"]))))
        for it in p.items:
            bindings = binding_hist.get(_item_key(it), [])
            if len(bindings) > 1:
                for b in bindings:
                    seq = b.get("sequence_id", "?")
                    bstate = b.get("state", "?")
                    holder = b.get("holder", "")
                    lines.append(L(P(
                        S("      ↻ ", C["flow_lit"]),
                        S(seq[:12], C["dim"]),
                        S(" %s" % bstate, C["dim"]),
                        S(" %s" % holder if holder else "", C["tf"]))))
    closed.sort(key=lambda p: p.closed_utc or p.opened_utc or "",
                reverse=True)
    if closed:
        lines.append(L(P(S("── closed (%d) ──" % len(closed), C["frame"]))))
    for p in closed:
        done = sum(1 for it in p.items if it.state == "COMPLETED")
        lines.append(L(P(
            S("✦ ", C["success"]), S(p.objective_id, C["bright"]),
            S("  %d/%d done · %s%s" % (
                done, len(p.items), p.status.lower(),
                " " + _when(p.closed_utc, now) if p.closed_utc else ""),
                C["dim"]),
            S("  " + p.title, C["dim"]))))
        tree = _project_tree(p, now, wide)
        if tree:
            lines.extend(tree)
        for it in p.items:
            bindings = binding_hist.get(_item_key(it), [])
            if len(bindings) > 1:
                for b in bindings:
                    seq = b.get("sequence_id", "?")
                    bstate = b.get("state", "?")
                    holder = b.get("holder", "")
                    lines.append(L(P(
                        S("      ↻ ", C["flow_lit"]),
                        S(seq[:12], C["dim"]),
                        S(" %s" % bstate, C["dim"]),
                        S(" %s" % holder if holder else "",
                          C["tf"]))))
    if not lines:
        lines.append(L(P(S("no projects", C["dim"]))))
    return lines


_SEQUENCE_STATES = frozenset({
    "DECLARED", "READY", "BLOCKED", "EXECUTING", "CANDIDATE_FROZEN",
    "VERIFYING", "VERIFIED", "ACCEPTED", "DEPENDENCIES_RELEASED",
    "COMPLETED", "SUPERSEDED", "ABANDONED", "FAILED",
    "DELEGATION_REVOKED", "PUBLISHED_UNVERIFIED",
})
_TERMINAL_STATES = frozenset({
    "COMPLETED", "SUPERSEDED", "ABANDONED", "FAILED",
    "DELEGATION_REVOKED", "PUBLISHED_UNVERIFIED",
})
_HALTED_PREFIX = "HALTED"
_SUB_MACHINES = ("witness", "verification", "receipt", "environment",
                 "artifact", "candidate")
_SUB_ABBREV = {"witness": "w", "verification": "v", "receipt": "r",
               "environment": "e", "artifact": "a", "candidate": "c"}
_STATE_SHORT = {
    "CANDIDATE_FROZEN": "FROZEN",
    "DEPENDENCIES_RELEASED": "RELEASED",
    "EVIDENCE_COMPLETE": "EVIDENCE",
}


def _event_group_key(ev):
    if ev.layer != "authority":
        return None
    parts = (ev.summary or "").split()
    if not parts:
        return None
    name = parts[0]
    if name.startswith("at_") or "." in name:
        return None
    return name


def _parse_lifecycle(name, events):
    """Extract states, sub-event counts, and notes from a group."""
    chronological = list(reversed(events))
    states = []
    sub_counts = {}
    notes = []
    for ev in chronological:
        summary = ev.summary or ""
        rest = summary[len(name):].strip() if summary.startswith(name) else summary
        if " · " in rest:
            note = rest.split(" · ", 1)[1].strip()
            if note and note not in notes:
                notes.append(note)
            rest = rest.split(" · ", 1)[0].strip()
        is_sub = False
        for sub in _SUB_MACHINES:
            if rest.startswith(sub):
                count = 1
                if "×" in summary:
                    try:
                        count = int(summary.rsplit("×", 1)[-1])
                    except ValueError:
                        pass
                sub_counts[sub] = sub_counts.get(sub, 0) + count
                is_sub = True
                break
        if is_sub:
            continue
        if rest.startswith("attempt"):
            continue
        if " -> " in rest:
            parts = rest.split(" -> ")
            from_s = parts[0].strip()
            to_s = parts[1].split("[")[0].split("·")[0].strip()
            for s in (from_s, to_s):
                if (s in _SEQUENCE_STATES or s.startswith(_HALTED_PREFIX)) \
                        and s not in states:
                    states.append(s)
    return states, sub_counts, notes


def _sub_summary(sub_counts):
    """Compact sub-event summary: 39w · 4v · r · e · a · c"""
    parts = []
    for sub in _SUB_MACHINES:
        count = sub_counts.get(sub)
        if not count:
            continue
        abbr = _SUB_ABBREV.get(sub, sub[0])
        parts.append("%d%s" % (count, abbr) if count > 1 else abbr)
    return " · ".join(parts)


def _lifecycle_compact(name, events, now):
    """One compact line for a completed lifecycle."""
    states, sub_counts, notes = _parse_lifecycle(name, events)
    final = states[-1] if states else "?"
    final_color = (C["success"] if final in _TERMINAL_STATES
                   else C["halted"] if final.startswith(_HALTED_PREFIX)
                   else C["accent"])
    timestamps = [ev.timestamp for ev in events if ev.timestamp]
    dur_str = ""
    if len(timestamps) >= 2:
        dur = _seconds(min(timestamps), max(timestamps))
        if dur is not None and dur > 0:
            dur_str = " %s" % _dur(dur)
    sym = "✦" if final == "COMPLETED" else "✗" if final.startswith("HALTED") else "·"
    parts = [P(S(_precise(events[0].timestamp, now), C["dim"]),
               S(" ⬡ ", C["auth"]),
               S("%s " % sym, final_color),
               S(name, C["bright"], True),
               S(" %s" % final, final_color, True),
               S(dur_str, C["dim"]))]
    subs = _sub_summary(sub_counts)
    if subs:
        parts.append(P(S(" · %s" % subs, C["dim"])))
    for note in notes[:1]:
        parts.append(P(S(" · %s" % note, C["dim"])))
    return [L(*parts)]


def _lifecycle_expanded(name, events, now):
    """Multi-line block for a completed lifecycle with many events."""
    states, sub_counts, notes = _parse_lifecycle(name, events)
    final = states[-1] if states else "?"
    final_color = (C["success"] if final in _TERMINAL_STATES
                   else C["halted"] if final.startswith(_HALTED_PREFIX)
                   else C["accent"])
    timestamps = [ev.timestamp for ev in events if ev.timestamp]
    dur_str = ""
    if len(timestamps) >= 2:
        dur = _seconds(min(timestamps), max(timestamps))
        if dur is not None and dur > 0:
            dur_str = " %s" % _dur(dur)
    sym = "✦" if final == "COMPLETED" else "✗" if final.startswith("HALTED") else "▶"
    lines = []
    lines.append(L(P(S(_precise(events[0].timestamp, now), C["dim"]),
                     S(" ⬡ ", C["auth"]),
                     S("%s " % sym, final_color),
                     S(name, C["bright"], True),
                     S(" %s" % final, final_color, True),
                     S(dur_str, C["dim"]),
                     S("  %d events" % len(events), C["dim"]))))
    pad = "                     "
    if len(states) > 2:
        chain = " → ".join(_STATE_SHORT.get(s, s) for s in states)
        lines.append(L(P(S(pad, C["frame"]),
                         S(chain, C["dim"]))))
    subs = _sub_summary(sub_counts)
    if subs:
        lines.append(L(P(S(pad, C["frame"]),
                         S(subs, C["dim"]))))
    for note in notes[:2]:
        lines.append(L(P(S(pad, C["frame"]),
                         S(note, C["dim"]))))
    return lines


def _flat_event_line(ev, now):
    icon, color = LAYER.get(ev.layer, ("·", C["dim"]))
    subject, _, change = (ev.summary or "").partition(" ")
    is_lease = "instance_lease" in subject or "driver_lease" in subject
    if is_lease:
        color = C["flow_dim"]
    return [L(P(S(_precise(ev.timestamp, now), C["dim"]),
                S(" "), S(icon, color if not is_lease else C["flow_dim"]),
                S(" " + subject, C["dim"] if is_lease else None)),
              P(S(" " + change, C["dim"] if is_lease else None))
              if change else None)]


def _event_lines(events, now, drilled=None):
    if not events:
        return [], {}
    drilled = drilled or set()
    lines = []
    block_map = {}
    i = 0
    while i < len(events):
        ev = events[i]
        key = _event_group_key(ev)
        if key is None:
            lines.extend(_flat_event_line(ev, now))
            i += 1
            continue
        group = [ev]
        j = i + 1
        while j < len(events) and _event_group_key(events[j]) == key:
            group.append(events[j])
            j += 1
        if len(group) >= 4:
            states, _, _ = _parse_lifecycle(key, group)
            final = states[-1] if states else ""
            is_terminal = final in _TERMINAL_STATES \
                or final.startswith(_HALTED_PREFIX)
            block_id = "%s@%s" % (key, events[i].timestamp or "")
            if is_terminal and block_id not in drilled:
                start_line = len(lines)
                if len(group) >= 10:
                    lines.extend(_lifecycle_expanded(key, group, now))
                else:
                    lines.extend(_lifecycle_compact(key, group, now))
                for li in range(start_line, len(lines)):
                    block_map[li] = block_id
            else:
                for g_ev in group:
                    start_line = len(lines)
                    lines.extend(_flat_event_line(g_ev, now))
                    if is_terminal:
                        for li in range(start_line, len(lines)):
                            block_map[li] = block_id
        else:
            for g_ev in group:
                lines.extend(_flat_event_line(g_ev, now))
        i = j
    return lines, block_map


def _activity_lines(snapshot, now):
    lines, _ = _event_lines(snapshot.recent_events, now)
    return lines or [L(P(S("no activity recorded", C["dim"])))]


# ── the ACTIVITY band: a window over the history, scrolled by keys ──────

SECTION_NAMES = ("tf", "eng", "orch", "coord", "auth", "exec", "dag", "activity")
SECTION_KEYS = {"1": "tf", "2": "eng", "3": "orch", "4": "coord",
                "5": "auth", "6": "exec", "7": "dag", "8": "activity"}


class ActivityView:
    """What the viewer has done to the ACTIVITY band of the live view: how
    far back it is scrolled (the event at its top, counted from the
    newest) and whether it fills the screen. Scrolled back, the band keeps
    the same event at its top while new ones arrive; Home follows the
    newest again."""

    def __init__(self):
        self.top = 0          # line offset in the rendered activity stream
        self.expanded = False
        self.expanded_section = None  # which section is expanded fullscreen
        self.page = 10        # lines the band showed in the last frame
        self.focus = None     # focused section name or None
        self.section_offsets = {s: 0 for s in SECTION_NAMES}
        self.drilled = set()  # lifecycle block names currently expanded inline
        self._block_map = {}  # line index -> block_id for drill-down
        self.exec_tree = False   # t: full flat tree by layer
        self.exec_expand = False # s: expand sub-second clusters
        self.session_view = False  # w: session transcript view
        self.session_focus = 0     # which box is focused (0=none, 1-N)
        self.session_offsets = {}  # per-box scroll offsets
        self.autoswarm = None      # ref to AutoSwarmReader

    def scroll(self, lines):
        if self.focus == "activity":
            self.top = max(0, self.top + lines)
        elif self.focus and self.focus in self.section_offsets:
            self.section_offsets[self.focus] = max(
                0, self.section_offsets[self.focus] + lines)
        else:
            self.top = max(0, self.top + lines)

    def newest(self):
        if self.focus == "activity":
            self.top = 0
        elif self.focus:
            self.section_offsets[self.focus] = 0
        else:
            self.top = 0

    def section_offset(self, name):
        return self.section_offsets.get(name, 0)


KEY_HELP = ("1-8 focus · j/k · J/K ×5 · PgDn/Up page "
            "· t tree · w sessions · Enter drill · d flat · a expand · Esc/q")


def apply_key(view, key):
    """Change ``view`` for one key. Returns "quit" for q."""
    if key in ("q", "Q"):
        return "quit"
    if key in ("w", "W"):
        view.session_view = not view.session_view
        view.session_focus = 0
        return None
    if view.session_view:
        if key in ("escape",):
            if view.session_focus:
                view.session_focus = 0
            else:
                view.session_view = False
            return None
        if key in ("1", "2", "3", "4", "5", "6", "7", "8", "9"):
            n = int(key)
            if view.session_focus == n:
                view.session_focus = 0
            else:
                view.session_focus = n
            return None
        if key in ("down", "j"):
            if view.session_focus:
                off = view.session_offsets.get(view.session_focus, 0)
                view.session_offsets[view.session_focus] = off + 1
            return None
        if key == "J":
            if view.session_focus:
                off = view.session_offsets.get(view.session_focus, 0)
                view.session_offsets[view.session_focus] = off + 5
            return None
        if key in ("up", "k"):
            if view.session_focus:
                off = view.session_offsets.get(view.session_focus, 0)
                view.session_offsets[view.session_focus] = max(0, off - 1)
            return None
        if key == "K":
            if view.session_focus:
                off = view.session_offsets.get(view.session_focus, 0)
                view.session_offsets[view.session_focus] = max(0, off - 5)
            return None
        if key in ("home", "g"):
            if view.session_focus:
                view.session_offsets[view.session_focus] = 0
            return None
        return None
    if key in SECTION_KEYS:
        name = SECTION_KEYS[key]
        if view.focus == name:
            view.focus = None
        else:
            view.focus = name
        return None
    if key in ("escape",):
        if view.expanded_section:
            view.expanded_section = None
            view.expanded = False
        elif view.expanded:
            view.expanded = False
        else:
            view.focus = None
        return None
    if key in ("down", "j"):
        view.scroll(1)
    elif key == "J":
        view.scroll(5)
    elif key in ("up", "k"):
        view.scroll(-1)
    elif key == "K":
        view.scroll(-5)
    elif key in ("pgdn", " "):
        view.scroll(max(1, view.page - 1))
    elif key == "pgup":
        view.scroll(-max(1, view.page - 1))
    elif key in ("home", "g"):
        view.newest()
    elif key in ("end", "G"):
        if view.focus:
            view.section_offsets[view.focus] = 10 ** 6
        else:
            view.top = 10 ** 9
    elif key in ("\r", "\n", "enter"):
        block_map = getattr(view, "_block_map", {})
        block_id = block_map.get(view.top)
        if block_id:
            if block_id in view.drilled:
                view.drilled.discard(block_id)
            else:
                view.drilled.add(block_id)
    elif key in ("t", "T"):
        if view.focus == "exec":
            view.exec_tree = not view.exec_tree
            view.exec_expand = False
    elif key in ("s", "S"):
        if view.focus == "exec":
            view.exec_expand = not view.exec_expand
    elif key in ("d", "D"):
        if view.drilled:
            view.drilled.clear()
        else:
            block_map = getattr(view, "_block_map", {})
            view.drilled.update(block_map.values())
    elif key in ("a", "A"):
        if view.expanded_section or view.expanded:
            view.expanded_section = None
            view.expanded = False
        elif view.focus:
            view.expanded_section = view.focus
            view.expanded = True
        else:
            view.expanded = not view.expanded
    return None


def _activity_window(snapshot, now, view, width, rows):
    """The band's rows from the view's scroll offset; (rows, lines shown,
    total lines). Lifecycle grouping runs on ALL events first, then scroll
    offset is applied to the rendered lines so collapsed blocks stay
    intact regardless of scroll position."""
    events = snapshot.recent_events
    drilled = view.drilled if view is not None else set()
    if events:
        all_lines, block_map = _event_lines(events, now, drilled)
    else:
        all_lines, block_map = [], {}
    if view is not None:
        view._block_map = block_map
    total = len(all_lines)
    if not all_lines:
        all_lines = [L(P(S("no activity recorded", C["dim"])))]
        total = 0

    top = 0
    if view is not None and total:
        top = max(0, min(view.top, total - 1))
        view.top = top

    visible = all_lines[top:]

    def lay(limit):
        out, shown = [], 0
        for line in visible:
            laid = _wrap(line, width, indent=16)
            if len(out) + len(laid) > limit:
                break
            out.extend(laid)
            shown += 1
        return out, shown

    out, shown = lay(rows)
    if total and top + shown < total and rows > 1:
        out, shown = lay(rows - 1)
        older = total - top - shown
        out.append([S("  ↓ %d older lines%s" % (
            older, " · PgDn" if view is not None else ""), C["dim"])])
    if view is not None:
        view.page = max(1, shown)
    return out, (shown if total else 0), total


def _activity_tail(snapshot, now, view, shown, total):
    events = snapshot.recent_events
    if not events:
        return None
    newest = events[0].timestamp
    if view is not None and view.top:
        return "line %d–%d of %d · %d events · PgUp newer · Home newest" \
            " · a %s" % (view.top + 1, view.top + shown, total,
                         len(events),
                         "back" if view.expanded else "expand")
    tail = "newest %s · %s" % (_when(newest, now), _ago(newest, now))
    if view is not None:
        tail += " · %d events · %s" % (len(events),
            KEY_HELP if not view.expanded
            else KEY_HELP.replace("a expand", "a back"))
    return tail


def _activity_band(scr, y, w, snapshot, now, view, rows):
    band_w = w - 5
    body, shown, total = _activity_window(snapshot, now, view, band_w,
                                          max(rows, 0))
    _band_title(scr, y, w, "ACTIVITY", C["accent"],
                _activity_tail(snapshot, now, view, shown, total))
    for i, segs in enumerate(body[:max(rows, 0)]):
        _paint(scr, 3, y + 1 + i, segs, band_w)


def _summary_lines(snapshot, now):
    """One line per principal, for terminals too small for the boxes."""
    active = _active_objectives(snapshot)
    stamped = [cd for cd in snapshot.coordinator_decisions if cd.created_utc]
    coord = L(P(S("◆ coord  ", C["coord"], True),
                S("%d active" % len(active), C["bright"])))
    if stamped:
        last = max(stamped, key=lambda cd: cd.created_utc)
        coord.append(P(S(" · last %s %s → %s" % (
            _when(last.created_utc, now), last.objective_id,
            MODE_SHORT.get(last.elevation_mode, "?")), C["dim"])))
    orch = L(P(S("◈ orch   ", C["orch"], True),
               S("%d runs recorded ACTIVE" % sum(
                   1 for r in snapshot.runs if r.status == "ACTIVE"),
                 C["dim"])),
             *_sep_parts(_effective_groups(snapshot.runs), first=" → "))
    e = snapshot.engineer
    eng = L(P(S("⚙ eng    ", C["eng"], True)))
    if e.cycles:
        c = e.cycles[0]
        eng.append(P(S("cycle %s %s %s (%s)" % (
            c.cycle_id, c.status, _when(c.started_utc, now),
            _ago(c.started_utc, now)))))
    eng.append(P(S(" · %d projects" % sum(
        1 for p in snapshot.projects if p.status == "ACTIVE"), C["dim"])))
    eng.append(P(S(" · %d waiting" % len(e.waiting),
                   C["warn"] if e.waiting else C["dim"])))
    eng.append(P(S(" · %d staffing open" % len(e.staffing_open), C["dim"])))
    tf = snapshot.taskforce
    working = _working_now(snapshot)
    main, _ = seat_routes(tf.seats)
    tfl = L(P(S("⛊ tf     ", C["tf"], True),
              S("%d members" % tf.member_count)),
            P(S(" · on %s" % main, C["luna"])) if main else None,
            P(S(" · working: %s" % (", ".join(
                "%s → %s" % (handle, _short(work, 30))
                for handle, work, _ in working) or "nobody"),
                C["accent"] if working else C["dim"])),
            P(S(" · outside: %s" % ", ".join(tf.outside_pool), C["dim"]))
            if tf.outside_pool else None)
    auth = L(P(S("⬡ auth   ", C["auth"], True)), *_sep_parts(_census_groups(
        snapshot.authority.sequences_by_state, SEQUENCE_TERMINAL,
        C["accent"])))
    bad = sum(n for k, n in snapshot.trust.receipts_by_completeness.items()
              if k != "COMPLETE")
    if bad:
        auth.append(P(S(" · %d receipt%s not COMPLETE" % (
            bad, "" if bad == 1 else "s"), C["error"])))
    return [coord, orch, eng, tfl, auth]


def _band_title(scr, y, w, title, color, tail=None):
    for cx in range(2, w - 2):
        scr.put(cx, y, "━", C["frame"])
    _paint(scr, 4, y, [S(" %s " % title, color, True)], w - 6)
    if tail:
        _paint(scr, 5 + len(title) + 2, y, [S(" %s " % tail, C["dim"])],
               w - 9 - len(title))


def _split_bands(rows, exec_n, dag_n, act_n):
    """Rows for the three band bodies (each band also takes a title row):
    EXECUTING first (every live session while it can), then the work
    graph, then activity. Each band gets proportional space with a minimum
    of 4 rows when content exists."""
    body = rows - 3
    if body <= 0:
        return 0, 0, 0
    e = min(max(exec_n, 1), max(1, body * 2 // 5))
    rest = body - e
    if rest <= 0:
        return e, 0, 0
    dag_want = max(dag_n, 1)
    act_want = max(act_n, 1)
    total_want = dag_want + act_want
    if total_want <= rest:
        return e, dag_want, rest - dag_want
    dag_share = max(4, rest * dag_want // total_want)
    dag_share = min(dag_share, rest - 4)
    d = min(dag_want, max(dag_share, 4))
    return e, d, rest - d


# At this width the four principals' boxes fit side by side in one row,
# which leaves their second row of height to the live bands.
FOUR_ACROSS = 200


# ── compose frame ─────────────────────────────────────────────────────

def _primary_objective_lines(snapshot, now):
    """Cross-layer status of the newest active objective."""
    active = _active_objectives(snapshot)
    if not active:
        return []
    obj = active[0]
    oid = obj.objective_id
    lines = []
    lines.append([S("PRIMARY OBJECTIVE  ", C["bright"], True),
                  S(oid, C["accent"], True)])

    # Coordinator layer
    cd = None
    for d in snapshot.coordinator_decisions:
        if d.objective_id == oid:
            cd = d
    if cd:
        lines.append([S("  Coordinator     ", C["coord"]),
                      S(MODE_SHORT.get(cd.elevation_mode,
                                       cd.elevation_mode), C["bright"]),
                      S(" → %s" % cd.route if cd.route else "", C["luna"])])

    # Orchestrator layer
    obj_runs = [r for r in snapshot.runs if r.objective_id == oid]
    if obj_runs:
        r = obj_runs[0]
        ns = {}
        for n in r.nodes:
            ns[n.status] = ns.get(n.status, 0) + 1
        node_parts = " ".join("%d %s" % (v, k)
                              for k, v in sorted(ns.items()))
        lines.append([S("  Orchestrator    ", C["orch"]),
                      S("%d/%d nodes" % (ns.get("COMPLETED", 0),
                                         len(r.nodes)), C["bright"]),
                      S("  %s" % node_parts if len(ns) > 1 else "",
                        C["dim"])])

    # Engineer layer
    obj_projects = [p for p in snapshot.projects
                    if p.objective_id == oid and p.status == "ACTIVE"]
    if obj_projects:
        prj = obj_projects[0]
        done = sum(1 for it in prj.items if it.state == "COMPLETED")
        halted = sum(1 for it in prj.items
                     if it.state and it.state.startswith("HALTED"))
        superseded = sum(1 for it in prj.items if it.state == "SUPERSEDED")
        parts = ["%d COMPLETED" % done] if done else []
        if superseded:
            parts.append("%d SUPERSEDED" % superseded)
        if halted:
            parts.append("%d HALTED" % halted)
        lines.append([S("  Engineer        ", C["eng"]),
                      S(" · ".join(parts) if parts else "no workstreams",
                        C["bright"] if not halted else C["halted"])])

    # Taskforce layer
    working = _working_now(snapshot)
    obj_working = []
    for handle, work, how in working:
        for prj in obj_projects:
            if any(it.workstream_key == work or
                   (it.holder and it.holder == handle)
                   for it in prj.items):
                obj_working.append(handle)
                break
    if obj_working:
        lines.append([S("  Taskforce       ", C["tf"]),
                      S(", ".join(obj_working) + " working", C["accent"])])
    else:
        lines.append([S("  Taskforce       ", C["tf"]),
                      S("idle", C["dim"])])

    # Closure status
    waiting = [p for p in snapshot.engineer.waiting
               if p.objective_id == oid]
    if waiting:
        reasons = set(p.proposal_class for p in waiting)
        if "WAIT_FOR_AUTHORITY" in reasons:
            lines.append([S("  Closure         ", C["warn"], True),
                          S("WAITING FOR AUTHORITY", C["halted"], True)])
        else:
            lines.append([S("  Closure         ", C["warn"], True),
                          S("BLOCKED: %s" % ", ".join(reasons),
                            C["warn"])])
    elif obj.work_state == "work finished":
        lines.append([S("  Closure         ", C["success"]),
                      S("ready to close", C["success"])])
    else:
        state_label = obj.work_state or "in progress"
        lines.append([S("  Closure         ", C["dim"]),
                      S(state_label, C["dim"])])

    return [L(P(*row)) for row in lines]


def _build_section(name, snapshot, now, w, view=None):
    """Build the lines for a section, respecting view toggles."""
    if name == "exec":
        tree = view.exec_tree if view else False
        expand = view.exec_expand if view else False
        return _layout(_exec_lines(snapshot, now, tree=tree,
                                    expand=expand), w)
    if name == "dag":
        return _layout(_dag_lines(snapshot, now, wide=True), w, indent=8)
    _BUILDERS = {
        "coord": lambda: _layout(_coord_lines(snapshot, now, width=w), w),
        "orch": lambda: _layout(_orch_lines(snapshot, now, width=w), w),
        "eng": lambda: _layout(_eng_lines(snapshot, now, width=w), w),
        "tf": lambda: _layout(_tf_lines(snapshot, now), w),
        "auth": lambda: _layout(_auth_lines(snapshot, now), w),
    }
    builder = _BUILDERS.get(name)
    return builder() if builder else []


def _expanded_section(scr, y, w, h, name, snapshot, now, view):
    """Render a single section fullscreen under the header."""
    band_w = w - 5
    rows = _build_section(name, snapshot, now, band_w, view)
    agent_key = name if name in AGENT else None
    offset = view.section_offset(name) if view else 0
    body_h = h - y
    if agent_key:
        _draw_box(scr, 2, y, w - 4, body_h, agent_key, rows,
                  offset=offset, focused=True)
    else:
        title = name.upper()
        _band_title(scr, y, w, title, C["accent"],
                    "expanded · %d lines · a/Esc to close" % len(rows))
        y += 1
        if offset > 0:
            rows = rows[offset:]
        for i, segs in enumerate(_more(rows, body_h - 1)):
            _paint(scr, 3, y + i, segs, band_w)


# ── session transcript view (w hotkey) ────────────────────────────────

_EMOJI_RE = re.compile(
    "["
    "\U0001F600-\U0001F64F"  # emoticons
    "\U0001F300-\U0001F5FF"  # symbols & pictographs
    "\U0001F680-\U0001F6FF"  # transport & map
    "\U0001F1E0-\U0001F1FF"  # flags
    "\U00002702-\U000027B0"  # dingbats
    "\U0001F900-\U0001F9FF"  # supplemental
    "\U0001FA00-\U0001FA6F"  # chess/extended-A
    "\U0001FA70-\U0001FAFF"  # extended-B
    "\U00002600-\U000026FF"  # misc
    "\U0000FE0F"             # variation selector
    "]+")


def _strip_emoji(text):
    return _EMOJI_RE.sub("", text).strip()


_PHASE_ICON = {
    "thinking":  ("...", C["dim"]),
    "reading":   ("R",  C["eng"]),
    "writing":   ("W",  C["success"]),
    "executing": ("$",  C["warn"]),
    "responding": (">", C["text"]),
    "searching": ("?",  C["eng"]),
}


def _session_box_lines(blocks, width):
    """Render transcript blocks into segment-rows for a box."""
    if not blocks:
        return [P(S("no transcript data", C["dim"]))]
    rows = []
    for b in blocks:
        phase = b.get("phase", "")
        text = _strip_emoji(b.get("text", ""))
        icon, icon_color = _PHASE_ICON.get(phase, (".", C["dim"]))
        prefix = "%s " % icon
        inner_w = max(width - len(prefix), 10)
        wrapped = _wrap_text(text, inner_w, indent=len(prefix),
                             color=C["text"])
        if wrapped:
            first = [(prefix, icon_color, False)] + wrapped[0]
            rows.append(first)
            for wr in wrapped[1:]:
                rows.append(wr)
        else:
            rows.append([(prefix + text[:inner_w], icon_color, False)])
    return rows


def _extract_cycle_text(entry):
    """Pull readable text from a reasoning cycle dict."""
    if not isinstance(entry, dict):
        return str(entry) if entry else ""
    parts = []
    cid = entry.get("cycle_id")
    ts = (entry.get("recorded_utc") or "")[:19]
    if cid is not None:
        parts.append("cycle %s  %s" % (cid, ts))
    decisions = entry.get("decisions") or []
    for d in decisions[:5]:
        cls = d.get("class", "")
        title = d.get("title") or d.get("node_key") or ""
        desc = d.get("description") or d.get("rationale") or ""
        parts.append("  %s %s" % (cls, title))
        if desc:
            parts.append("  %s" % desc[:300])
    exchange = entry.get("exchange") or {}
    for att in (exchange.get("attempts") or [])[-1:]:
        thinking = (att.get("thinking") or att.get("reasoning")
                    or att.get("response") or "")
        if thinking:
            parts.append(thinking[:400])
    if not parts:
        return entry.get("summary") or entry.get("text") or ""
    return "\n".join(parts)


def _principal_box_lines(snapshot, now, principal, width=120):
    """Render reasoning history for orchestrator or engineer."""
    if principal == "orchestrator":
        live = snapshot.live_orchestrator_thinking
        history = snapshot.all_orchestrator_reasoning
        color = C["orch"]
    else:
        live = snapshot.live_engineer_thinking
        history = snapshot.all_engineer_reasoning
        color = C["eng"]
    rows = []
    if live:
        for wr in _wrap_text(live, width, color=color):
            rows.append(wr)
        rows.append([("---", C["dim"], False)])
    for entry in (history or [])[:20]:
        text = _extract_cycle_text(entry) if isinstance(entry, dict) \
            else (entry if isinstance(entry, str) else "")
        if text:
            for tl in text.split("\n"):
                tl = tl.strip()
                if tl:
                    for wr in _wrap_text(tl, width, color=C["text"]):
                        rows.append(wr)
            rows.append([])
    if not rows:
        rows = [[(principal + ": no reasoning recorded", C["dim"], False)]]
    return rows


def _render_session_box(scr, x, y, bw, bh, label, icon, color, rows,
                        bidx, view, focused):
    """Draw one session box at (x, y) with size bw x bh."""
    inner = bw - 4
    # top border with label
    scr.put(x, y, "╔", color)
    scr.put(x + 1, y, " ", color)
    scr.put(x + 2, y, icon, color)
    lmax = min(len(label), bw - 8)
    for ci in range(lmax):
        scr.put(x + 4 + ci, y, label[ci], color, bold=True)
    idx_text = " [%d]" % bidx
    ix = x + 4 + lmax
    for ci, ch in enumerate(idx_text):
        if ix + ci < x + bw - 1:
            scr.put(ix + ci, y, ch,
                    C["accent"] if focused else C["dim"])
    for cx in range(ix + len(idx_text), x + bw - 1):
        scr.put(cx, y, "═", color)
    scr.put(x + bw - 1, y, "╗", color)
    # side borders
    for ry in range(y + 1, y + bh - 1):
        scr.put(x, ry, "║", C["accent"] if focused else C["frame"])
        scr.put(x + bw - 1, ry, "║",
                C["accent"] if focused else C["frame"])
    # bottom border
    scr.put(x, y + bh - 1, "╚", color)
    for cx in range(x + 1, x + bw - 1):
        scr.put(cx, y + bh - 1, "═", color)
    scr.put(x + bw - 1, y + bh - 1, "╝", color)
    # content
    visible = bh - 2
    total = len(rows)
    if focused:
        offset = view.session_offsets.get(bidx, 0)
        if total > visible:
            offset = min(offset, max(0, total - visible))
        else:
            offset = 0
        view.session_offsets[bidx] = offset
        window = rows[offset:]
    else:
        if total > visible:
            offset = max(0, total - visible)
            window = rows[offset:]
        else:
            offset = 0
            window = rows
    for i, segs in enumerate(window[:visible]):
        if y + 1 + i >= scr.h:
            break
        _paint(scr, x + 2, y + 1 + i, segs, inner)
    if focused and total > visible:
        indicator = " %d/%d " % (offset + 1, total)
        ipos = x + bw - 2 - len(indicator)
        if ipos > x + 4:
            for ci, ch in enumerate(indicator):
                scr.put(ipos + ci, y, ch, C["accent"], bold=True)


def _compose_session_view(scr, snapshot, now, view, autoswarm):
    """Fill the screen with per-session transcript boxes.
    Orchestrator and engineer get full-width boxes at the top.
    Taskforce sessions get smaller boxes in a grid below."""
    w, h = scr.w, scr.h
    fw = w - 4
    inner_w = fw - 4

    left, right = _header_parts(snapshot, now, wide=w >= 100)
    room = w - 4
    head = _wrap(left, room, indent=2)
    tail_w = sum(_width(p) for p in right)
    y = 0
    if len(head) == 1 and _width(head[0]) + 3 + tail_w <= room:
        _paint(scr, 2, 0, head[0], room)
        _paint(scr, 2 + room - tail_w, 0, [s for p in right for s in p],
               tail_w)
        y = 1
    else:
        for row in head + _wrap(right, room, indent=2):
            _paint(scr, 2, y, row, room)
            y += 1

    title_segs = [("SESSIONS", C["accent"], True),
                  ("  ", C["dim"], False),
                  ("w to return · 1-9 focus box · j/k scroll",
                   C["dim"], False)]
    _paint(scr, 2, y, title_segs, room)
    y += 1
    for cx in range(2, w - 2):
        scr.put(cx, y, "━", C["frame"])
    y += 1

    box_idx = 1

    # ── full-width principal boxes ────────────────────────────────
    orch_rows = _principal_box_lines(snapshot, now, "orchestrator",
                                     inner_w)
    avail = h - y
    running = [s for s in snapshot.sessions if s.session_state == "running"]
    n_tf = len(running)
    # budget: principals get up to 1/3 of remaining space each,
    # rest goes to the taskforce grid
    principal_cap = max(5, avail // 4) if n_tf else max(5, avail // 2)
    orch_h = min(principal_cap, 2 + len(orch_rows))
    orch_h = max(orch_h, 4)
    orch_h = min(orch_h, h - y - 2)
    focused = (view.session_focus == box_idx)
    _render_session_box(scr, 2, y, fw, orch_h, "ORCHESTRATOR",
                        "◈", C["orch"], orch_rows, box_idx, view, focused)
    y += orch_h
    box_idx += 1

    eng_rows = _principal_box_lines(snapshot, now, "engineer", inner_w)
    eng_h = min(principal_cap, 2 + len(eng_rows))
    eng_h = max(eng_h, 4)
    eng_h = min(eng_h, h - y - 2)
    focused = (view.session_focus == box_idx)
    _render_session_box(scr, 2, y, fw, eng_h, "ENGINEER",
                        "⚙", C["eng"], eng_rows, box_idx, view, focused)
    y += eng_h
    box_idx += 1

    # ── taskforce grid ────────────────────────────────────────────
    if not running:
        if y < h:
            _paint(scr, 3, y, [("no taskforce sessions", C["dim"], False)],
                   room)
        return

    # decide grid columns: fit 2-3 across depending on terminal width
    if fw >= 160 and n_tf >= 3:
        cols = 3
    elif fw >= 100 and n_tf >= 2:
        cols = 2
    else:
        cols = 1
    col_w = (fw - (cols - 1) * 2) // cols  # box width per column
    tf_inner = col_w - 4

    tf_boxes = []
    for s in running:
        handle = s.specialist_handle or "task-%s" % (s.sequence_id or "?")
        blocks = []
        if autoswarm and s.call_id:
            blocks = autoswarm.session_transcript_blocks(s.call_id)
        tf_rows = _session_box_lines(blocks, tf_inner)
        if not blocks and s.activity_doing:
            tf_rows = []
            for wr in _wrap_text(_strip_emoji(s.activity_doing), tf_inner,
                                 color=C["text"]):
                tf_rows.append(wr)
            if s.recent_tools:
                tf_rows.append([("tools: %s" % _short(
                    ", ".join(s.recent_tools[-5:]), tf_inner - 7),
                                 C["dim"], False)])
            if s.recent_files:
                for fp in s.recent_files[-3:]:
                    parts = fp.replace("\\", "/").split("/")
                    tf_rows.append([("  W %s" % _short(
                        "/".join(parts[-2:]), tf_inner - 4),
                                     C["success"], False)])
        tf_boxes.append((handle, tf_rows, box_idx))
        box_idx += 1

    # lay out in rows of `cols` boxes
    tf_avail = h - y - 1
    rows_of_grid = (n_tf + cols - 1) // cols
    row_h = max(8, tf_avail // max(rows_of_grid, 1))
    row_h = min(row_h, tf_avail)

    for ri in range(rows_of_grid):
        if y >= h - 1:
            break
        start = ri * cols
        end = min(start + cols, n_tf)
        actual_h = min(row_h, h - y - 1)
        actual_h = max(actual_h, 4)
        for ci, (handle, tf_rows, bidx) in enumerate(
                tf_boxes[start:end]):
            bx = 2 + ci * (col_w + 2)
            focused = (view.session_focus == bidx)
            _render_session_box(scr, bx, y, col_w, actual_h, handle,
                                "⛊", C["tf"], tf_rows, bidx, view,
                                focused)
        y += actual_h


def compose(scr, snapshot, tick=0, routing=None, view=None):
    """Write the whole frame into the screen's back buffer. ``view`` is the
    live loop's ActivityView (scroll position, expanded): None draws the
    newest activity with no key hints. ``tick`` and ``routing`` are
    accepted for compatibility: liveness now comes from recorded
    heartbeats, and each seat shows its own route."""
    w, h = scr.w, scr.h
    now = _parse_utc(snapshot.captured_utc)
    if now is None:
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc)

    left, right = _header_parts(snapshot, now, wide=w >= 100)
    room = w - 4
    head = _wrap(left, room, indent=2)
    tail_w = sum(_width(p) for p in right)
    y = 0
    if len(head) == 1 and _width(head[0]) + 3 + tail_w <= room:
        _paint(scr, 2, 0, head[0], room)
        _paint(scr, 2 + room - tail_w, 0, [s for p in right for s in p],
               tail_w)
        y = 1
    else:
        for row in head + _wrap(right, room, indent=2):
            _paint(scr, 2, y, row, room)
            y += 1
    for cx in range(2, w - 2):
        scr.put(cx, y, "━", C["frame"])
    y += 1

    if view is not None and view.session_view:
        autoswarm = getattr(view, "autoswarm", None)
        _compose_session_view(scr, snapshot, now, view, autoswarm)
        return

    if view is not None and view.expanded:
        es = view.expanded_section
        if es and es != "activity":
            _expanded_section(scr, y, w, h, es, snapshot, now, view)
            return
        _activity_band(scr, y, w, snapshot, now, view, h - y - 1)
        return

    band_w = w - 5
    tree = view.exec_tree if view else False
    expand = view.exec_expand if view else False
    exec_rows = _layout(_exec_lines(snapshot, now, tree=tree,
                                     expand=expand), band_w)
    dag_rows = _layout(_dag_lines(snapshot, now, wide=w >= 100), band_w,
                       indent=8)
    act_rows = _layout(_activity_lines(snapshot, now), band_w, indent=16)
    exec_visible = 8
    k = max(3, (h - 30) // 4)
    band_floor = (1 + min(max(len(exec_rows), 1), exec_visible)) + \
        (1 + min(max(len(dag_rows), 1), k)) + \
        (1 + min(max(len(act_rows), 1), k))

    boxes = None
    aw = w - 8
    fw = w - 4  # full-width box width
    if w >= FOUR_ACROSS:
        pw = (w - 8) // 3
        iw = pw - 4
        trio = [_layout(_tf_lines(snapshot, now, narrow=True), iw),
                _layout(_eng_lines(snapshot, now, narrow=True, width=iw),
                        iw),
                _layout(_orch_lines(snapshot, now, narrow=True, width=iw),
                        iw)]
        coord = _layout(_coord_lines(snapshot, now, width=aw), aw)
        auth = _layout(_auth_lines(snapshot, now), aw)
        for tcap, ccap, acap in ((16, 8, 6), (14, 7, 5), (12, 6, 5),
                                  (10, 5, 4), (8, 5, 4), (6, 4, 3),
                                  (4, 3, 3)):
            heights = [2 + min(max(len(b) for b in trio), tcap),
                       2 + min(len(coord), ccap),
                       2 + min(len(auth), acap)]
            if y + sum(heights) + band_floor <= h:
                boxes = ("trio", pw, trio, coord, auth, heights)
                break
    if boxes is None and w >= 100:
        pw = (w - 6) // 2
        iw = pw - 4
        pair = (_layout(_tf_lines(snapshot, now), iw),
                _layout(_eng_lines(snapshot, now, width=iw), iw))
        orch_rows = _layout(_orch_lines(snapshot, now, width=aw), aw)
        coord = _layout(_coord_lines(snapshot, now, width=aw), aw)
        auth = _layout(_auth_lines(snapshot, now), aw)
        for pcap, ocap, ccap, acap in (
                (10, 10, 8, 6), (8, 8, 7, 5), (6, 6, 6, 5),
                (5, 5, 5, 4), (4, 4, 4, 4), (3, 3, 3, 3)):
            heights = [2 + min(max(len(pair[0]), len(pair[1])), pcap),
                       2 + min(len(orch_rows), ocap),
                       2 + min(len(coord), ccap),
                       2 + min(len(auth), acap)]
            if y + sum(heights) + band_floor <= h:
                boxes = ("stack", pw, pair, orch_rows, coord, auth, heights)
                break

    def _soff(name):
        return view.section_offset(name) if view else 0

    def _sfoc(name):
        return view is not None and getattr(view, "focus", None) == name

    if boxes and boxes[0] == "trio":
        _, pw, trio, coord, auth, heights = boxes
        for i, (key, rows) in enumerate(zip(("tf", "eng", "orch"), trio)):
            _draw_box(scr, 2 + i * (pw + 2), y, pw, heights[0], key, rows,
                       offset=_soff(key), focused=_sfoc(key))
        y += heights[0]
        _draw_box(scr, 2, y, fw, heights[1], "coord", coord,
                   offset=_soff("coord"), focused=_sfoc("coord"))
        y += heights[1]
        _draw_box(scr, 2, y, fw, heights[2], "auth", auth,
                   offset=_soff("auth"), focused=_sfoc("auth"))
        y += heights[2]
    elif boxes and boxes[0] == "stack":
        _, pw, pair, orch_rows, coord, auth, heights = boxes
        x1, x2 = 2, 2 + pw + 2
        _draw_box(scr, x1, y, pw, heights[0], "tf", pair[0],
                   offset=_soff("tf"), focused=_sfoc("tf"))
        _draw_box(scr, x2, y, pw, heights[0], "eng", pair[1],
                   offset=_soff("eng"), focused=_sfoc("eng"))
        y += heights[0]
        _draw_box(scr, 2, y, fw, heights[1], "orch", orch_rows,
                   offset=_soff("orch"), focused=_sfoc("orch"))
        y += heights[1]
        _draw_box(scr, 2, y, fw, heights[2], "coord", coord,
                   offset=_soff("coord"), focused=_sfoc("coord"))
        y += heights[2]
        _draw_box(scr, 2, y, fw, heights[3], "auth", auth,
                   offset=_soff("auth"), focused=_sfoc("auth"))
        y += heights[3]
    else:
        for row in _layout(_summary_lines(snapshot, now), w - 4, indent=9):
            if y >= h:
                break
            _paint(scr, 2, y, row, w - 4)
            y += 1

    e_rows, d_rows, a_rows = _split_bands(h - y, len(exec_rows),
                                          len(dag_rows), len(act_rows))
    if y < h:
        exec_focused = view is not None and view.focus == "exec"
        exec_cap = e_rows if exec_focused else min(e_rows, exec_visible)
        total_reasoning = len(exec_rows)
        tail = _exec_tail(snapshot)
        if tree:
            tail += " · TREE (t)"
        elif expand:
            tail += " · EXPANDED (s)"
        if total_reasoning > exec_cap and not exec_focused:
            tail += " · %d lines (press 6 to scroll)" % total_reasoning
        _band_title(scr, y, w, "EXECUTING", C["trail1"], tail)
        y += 1
        exec_off = _soff("exec")
        exec_window = exec_rows[exec_off:] if exec_off > 0 else exec_rows
        for segs in _more(exec_window, exec_cap):
            _paint(scr, 3, y, segs, band_w)
            y += 1
    if y < h:
        live = sum(1 for p in snapshot.projects if p.status == "ACTIVE")
        plans = sum(1 for p in snapshot.plans if p.status == "ACTIVE")
        _band_title(scr, y, w, "DAG", C["accent"],
                    "work graph · %d active project%s%s" % (
                        live, "" if live == 1 else "s",
                        " · %d run%s without a project" % (
                            plans, "" if plans == 1 else "s")
                        if plans else ""))
        y += 1
        dag_off = _soff("dag")
        dag_window = dag_rows[dag_off:] if dag_off > 0 else dag_rows
        for segs in _more(dag_window, d_rows):
            _paint(scr, 3, y, segs, band_w)
            y += 1
    if y < h:
        _activity_band(scr, y, w, snapshot, now, view,
                       min(a_rows, h - y - 1))


# ── stream loop ───────────────────────────────────────────────────────

FULL_REPAINT_SECONDS = 10.0

# Keys: a Windows console reports a special key as "\x00" or "\xe0" and a
# scan code; a VT terminal as an escape sequence.
_WIN_KEYS = {"H": "up", "P": "down", "I": "pgup", "Q": "pgdn",
             "G": "home", "O": "end"}
_VT_KEYS = (("\x1b[5~", "pgup"), ("\x1b[6~", "pgdn"), ("\x1b[1~", "home"),
            ("\x1b[4~", "end"), ("\x1b[H", "home"), ("\x1b[F", "end"),
            ("\x1bOH", "home"), ("\x1bOF", "end"), ("\x1b[A", "up"),
            ("\x1b[B", "down"), ("\x1bOA", "up"), ("\x1bOB", "down"))


def _parse_vt(data):
    """Key names from what a VT terminal sent: named keys for the escape
    sequences above, characters for the rest (other sequences dropped).
    SGR mouse wheel events (\033[<64;…M / \033[<65;…M) become up/down."""
    keys, i = [], 0
    while i < len(data):
        for seq, name in _VT_KEYS:
            if data.startswith(seq, i):
                keys.append(name)
                i += len(seq)
                break
        else:
            if data[i] == "\x1b":
                j = i + 1
                if j < len(data) and data[j] == "[":
                    j += 1
                    # SGR mouse: \033[<btn;col;rowM
                    if j < len(data) and data[j] == "<":
                        j += 1
                        end = j
                        while end < len(data) and data[end] not in "Mm":
                            end += 1
                        if end < len(data):
                            params = data[j:end]
                            parts = params.split(";")
                            if len(parts) >= 1:
                                try:
                                    btn = int(parts[0])
                                except ValueError:
                                    btn = -1
                                if btn == 64:
                                    keys.append("up")
                                elif btn == 65:
                                    keys.append("down")
                            i = end + 1
                            continue
                    if j < len(data) and data[j] in "O[":
                        pass
                    while j < len(data) and not data[j].isalpha() \
                            and data[j] != "~":
                        j += 1
                    i = j + 1
                    continue
                if j < len(data) and data[j] == "O":
                    j += 1
                    while j < len(data) and not data[j].isalpha() \
                            and data[j] != "~":
                        j += 1
                    i = j + 1
                    continue
                keys.append("escape")
                i = j
                continue
            keys.append(data[i])
            i += 1
    return keys


_VK_MAP = {
    0x26: "up", 0x28: "down", 0x25: "left", 0x27: "right",
    0x21: "pgup", 0x22: "pgdn", 0x24: "home", 0x23: "end",
    0x1B: "escape",
}


def _read_keys(timeout):
    """The keys pressed within ``timeout`` seconds, returned as soon as one
    arrives; [] once the time is up, or when no keys can be read.

    On Windows, uses msvcrt with VK_MAP for special keys (arrows, pgup/dn).
    Mouse wheel is not available in VS Code terminals without activating
    mouse tracking, which blocks text selection — use j/k to scroll instead.
    """
    if timeout <= 0:
        timeout = 0
    if os.name == "nt":
        try:
            import msvcrt
        except ImportError:
            time.sleep(timeout)
            return []
        end = time.monotonic() + timeout
        keys = []
        while True:
            try:
                while msvcrt.kbhit():
                    ch = msvcrt.getwch()
                    if ch in ("\x00", "\xe0"):
                        scan = msvcrt.getwch()
                        name = _WIN_KEYS.get(scan)
                        if not name:
                            name = _VK_MAP.get(ord(scan))
                        if name:
                            keys.append(name)
                    elif ch == "\x1b":
                        buf = ch
                        seq_end = time.monotonic() + 0.05
                        while time.monotonic() < seq_end:
                            if msvcrt.kbhit():
                                buf += msvcrt.getwch()
                                while msvcrt.kbhit():
                                    buf += msvcrt.getwch()
                                break
                            time.sleep(0.005)
                        if len(buf) > 1:
                            keys.extend(_parse_vt(buf))
                        else:
                            keys.append("escape")
                    else:
                        keys.append(ch)
            except OSError:
                time.sleep(max(0.0, end - time.monotonic()))
                return []
            if keys or time.monotonic() >= end:
                return [k for k in keys if k]
            time.sleep(0.03)
    try:
        import select
        ready, _, _ = select.select([sys.stdin], [], [], timeout)
        if not ready:
            return []
        return _parse_vt(os.read(sys.stdin.fileno(), 64).decode(
            "utf-8", "replace"))
    except (OSError, ValueError, ImportError):
        time.sleep(timeout)
        return []


def _setup_win_console():
    """Enable ENABLE_VIRTUAL_TERMINAL_PROCESSING on stdout only.

    Without this flag, the console drops private-mode sequences like
    \\033[?1049h (alternate screen). Colors and cursor movement work
    through ConPTY anyway, but mode switches require the flag.

    Does NOT touch the input handle — ENABLE_MOUSE_INPUT and clearing
    ENABLE_QUICK_EDIT_MODE both activate mouse tracking in ConPTY,
    which blocks text selection in VS Code's terminal.

    Returns a restore function, or None.
    """
    if os.name != "nt":
        return None
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        out_h = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        out_mode = ctypes.c_ulong()
        if not kernel32.GetConsoleMode(out_h, ctypes.byref(out_mode)):
            return None
        saved = out_mode.value
        if saved & 0x0004:
            return None
        kernel32.SetConsoleMode(out_h, saved | 0x0004)
        return lambda: kernel32.SetConsoleMode(out_h, saved)
    except Exception:
        return None


def _cbreak():
    """Put a POSIX terminal's input in cbreak mode (keys arrive one by one,
    unechoed); returns the restore function, or None."""
    if os.name == "nt":
        return None
    try:
        import termios
        import tty
        fd = sys.stdin.fileno()
        saved = termios.tcgetattr(fd)
        tty.setcbreak(fd)
    except Exception:
        return None
    return lambda: termios.tcsetattr(fd, termios.TCSADRAIN, saved)


def _terminal_size():
    size = shutil.get_terminal_size((146, 53))
    return max(size.columns, 40), max(size.lines, 12)


def _write(text):
    """Write to stdout, replacing what its encoding cannot carry."""
    try:
        sys.stdout.write(text)
    except UnicodeEncodeError:
        enc = sys.stdout.encoding or "ascii"
        sys.stdout.write(text.encode(enc, "replace").decode(enc))
    sys.stdout.flush()


def stream(intelligence_path, authority_path, step_log_path=None,
           interval=0.5, once=False, ground=False, project_root=None,
           history=None):
    from pathlib import Path
    from .readers import (IntelligenceReader, AuthorityReader,
                          StepLogReader, ConfigReader, AutoSwarmReader,
                          CASReader)
    from .model import build_snapshot

    intel = IntelligenceReader(intelligence_path)
    auth = AuthorityReader(authority_path)
    step = StepLogReader(step_log_path) if step_log_path else None
    root = project_root or Path(intelligence_path).parent
    config = ConfigReader(root)
    autoswarm_home = os.environ.get("AUTOSWARM_HOME")
    if not autoswarm_home and config:
        autoswarm_home = config._load().get(
            "paths", {}).get("autoswarm_home")
    autoswarm = AutoSwarmReader(autoswarm_home) if autoswarm_home else None
    cas = CASReader(Path(authority_path).parent / "store" / "objects")

    interactive = not once and sys.stdout.isatty()
    tw, th = _terminal_size()
    scr = Screen(tw, th)
    tick = 0
    # the viewer's scroll position and expansion of ACTIVITY (live only)
    view = ActivityView() if interactive else None
    if view is not None:
        view.autoswarm = autoswarm
    # frames still to draw whole: the first one; after a resize, that frame
    # and the next (a terminal can redraw its old content late); and one
    # every FULL_REPAINT_SECONDS of snapshots, so a cell the terminal kept
    # from an earlier frame cannot stay (the diff rewrites only what it
    # thinks changed)
    repaint = 1
    full_every = max(1, int(round(FULL_REPAINT_SECONDS / interval))) \
        if interval > 0 else 1
    since_full = 0
    first_frame = True
    restore = None
    restore_console = None

    try:
        if interactive:
            restore_console = _setup_win_console()
            restore = _cbreak()
            _write(ALT_SCREEN_ON + CLEAR_SCREEN + HIDE_CURSOR + WRAP_OFF
                   + ALT_SCROLL_ON)
        snapshot, rebuild, due = None, True, 0.0
        while True:
            # a new snapshot every interval; a key redraws the last one at
            # once, so scrolling does not wait for the next poll
            built = False
            if rebuild or snapshot is None or time.monotonic() >= due:
                snapshot = build_snapshot(intel, auth, step_reader=step,
                                          config_reader=config,
                                          autoswarm_reader=autoswarm,
                                          cas_reader=cas, history=history)
                due = time.monotonic() + interval
                built = True
                since_full += 1
            if interactive:
                size = _terminal_size()
                if size != (tw, th):
                    tw, th = size
                    scr = Screen(tw, th)
                    repaint = 2
            scr.clear()
            compose(scr, snapshot, tick, view=view)

            if not interactive:
                _write("\n".join(scr.text_lines(
                    color=sys.stdout.isatty())) + "\n")
                if ground:
                    _ground(snapshot)
                break
            if repaint or (built and since_full >= full_every):
                if first_frame or repaint:
                    _write(CLEAR_SCREEN + scr.full_render())
                    first_frame = False
                else:
                    _write(scr.full_render())
                repaint = max(repaint - 1, 0)
                since_full = 0
            else:
                scr.flush(scr.render_diff(scr.diff()))
            scr.swap()
            tick += 1
            keys = _read_keys(max(0.0, due - time.monotonic()))
            rebuild = not keys
            if any(apply_key(view, k) == "quit" for k in keys):
                break
    except KeyboardInterrupt:
        pass
    finally:
        if interactive:
            _write(ALT_SCROLL_OFF + WRAP_ON + SHOW_CURSOR
                   + ALT_SCREEN_OFF)
        if restore is not None:
            restore()
        if restore_console is not None:
            restore_console()
        intel.close()
        auth.close()


def _ground(snapshot):
    sys.stdout.write("=== GROUND ===\n")
    sys.stdout.write("objectives: %d active, %d complete\n" % (
        sum(1 for o in snapshot.objectives if o.status == "ACTIVE"),
        sum(1 for o in snapshot.objectives
            if o.status in ("COMPLETE", "COMPLETED"))))
    sys.stdout.write("runs: %d  nodes: %d  CAS: %d\n" % (
        len(snapshot.runs),
        sum(len(r.nodes) for r in snapshot.runs),
        snapshot.authority.cas_object_count))
