"""Replay one consumed trigger on a copy of the records (B22, R10).

The live stores are never written: ``intelligence.db`` is copied with
SQLite's online backup into a scratch directory and the authority database
is opened read-only. On the copy, the trigger's processing runs again
exactly as the driver would run it: the service is asked to evaluate the
trigger (its planner raises if it is asked at all), to apply the recorded
reasoning (its workforce path raises if it is used at all), the trigger's
source demonstrations are observed again, and every applied retention is
put to the roster again. The proof is that no organizational record is
added: the row counts before and after are equal.
"""

import json
import os
import sqlite3

ORGANIZATIONAL_TABLES = (
    "stewardship_triggers", "stewardship_reasoning", "retention_decisions",
    "seat_history", "taskforce_seats", "taskforce_memberships", "proposals",
    "workforce_events", "capability_demonstrations")


class ReplayAsked(AssertionError):
    """A replay reached a planner or a workforce path it must not reach."""


def _counts(conn):
    out = {}
    for table in ORGANIZATIONAL_TABLES:
        try:
            out[table] = conn.execute(
                "SELECT COUNT(*) FROM %s" % table).fetchone()[0]
        except sqlite3.OperationalError:
            out[table] = None
    return out


def copy_database(source_path, target_path):
    """A consistent copy of a live SQLite database (WAL included), read
    through a read-only connection."""
    source = sqlite3.connect("file:%s?mode=ro" % str(source_path).replace(
        "\\", "/"), uri=True)
    target = sqlite3.connect(str(target_path))
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()


def replay(intelligence_db, ro, store, trigger_id, workdir):
    """Returns the replay's facts: what was asked, what was returned, the
    organizational row counts before and after, and PASS when nothing was
    asked and nothing was added."""
    from .. import PlanStore, SpecialistPool
    from ..facts import demonstration_hold
    from ..stewardship import StewardshipPolicy, StewardshipService
    from ..workforce import MEMBER_STATES, TaskforceRoster

    os.makedirs(workdir, exist_ok=True)
    target = os.path.join(workdir, "intelligence.replay.db")
    if os.path.exists(target):
        os.remove(target)
    copy_database(intelligence_db, target)
    plan = PlanStore(target)
    asked = []

    class _Refusing(StewardshipPolicy):
        policy_id = "replay/refuses-to-reason"

        def evaluate(self, planner_input_payload):
            asked.append("planner")
            raise ReplayAsked("the planner was asked again")

    def _refuse_apply(proposal, now):
        asked.append("workforce")
        raise ReplayAsked("a workforce decision was applied again")

    try:
        roster = TaskforceRoster(plan, SpecialistPool())
        roster.hold_reader = lambda demo: demonstration_hold(plan, ro, store,
                                                             demo)
        service = StewardshipService(plan, ro, roster, _Refusing(),
                                     apply_decision=_refuse_apply)
        before = _counts(plan.conn)
        trigger = service.trigger(trigger_id)
        if trigger is None:
            return {"trigger_id": trigger_id, "result": "FAIL",
                    "reason": "no such trigger in the copy"}
        now = trigger.get("consumed_utc") or trigger["created_utc"]
        steps = []
        try:
            reasoning = service.evaluate(trigger_id, now)
            steps.append({"step": "evaluate", "returned":
                          (reasoning or {}).get("reasoning_id")})
            if reasoning is not None:
                application = service.apply(reasoning["reasoning_id"], now)
                steps.append({"step": "apply",
                              "returned_results": len(application)})
            # Only a trigger minted by observing its demonstration is
            # observed again (a backfilled DEC-22 pass never was).
            for source in trigger.get("source_event_ids") or []:
                if trigger.get("origin") != "demonstration" or \
                        not str(source).startswith("demonstration:"):
                    continue
                demonstration_id = str(source).split(":", 1)[1]
                with plan.transaction() as cur:
                    again = service.builder.observe_demonstration(
                        cur, demonstration_id, source, now)
                steps.append({"step": "observe_again",
                              "demonstration_id": demonstration_id,
                              "trigger_id": again})
            for entry in (reasoning or {}).get("application") or []:
                if entry.get("class") != "RETAIN_SPECIALIST" or \
                        entry.get("status") != "APPLIED":
                    continue
                decision = plan.conn.execute(
                    "SELECT demonstration_ids FROM retention_decisions WHERE"
                    " decision_id = ?", (entry.get("decision_id"),)).fetchone()
                demos = json.loads(decision[0]) if decision else []
                seat = roster.seat_for(entry["specialist_id"],
                                       entry["capability"], entry["role"])
                result = roster.retain(entry["specialist_id"],
                                       entry["capability"], entry["role"],
                                       demos, "replay", now)
                steps.append({"step": "retain_again",
                              "pair": [entry["specialist_id"],
                                       entry["capability"], entry["role"]],
                              "seat_status": (seat or {}).get("status"),
                              "status": result.get("status")})
        except ReplayAsked as exc:
            steps.append({"step": "refused", "reason": str(exc)})
        after = _counts(plan.conn)
    finally:
        plan.close()
    delta = {t: (after[t] or 0) - (before[t] or 0) for t in before}
    converged = all(s.get("status") in ("CONVERGED",) for s in steps
                    if s["step"] == "retain_again"
                    and s.get("seat_status") in MEMBER_STATES)
    clean = not asked and not any(delta.values()) and converged
    return {"trigger_id": trigger_id, "planner_asked": "planner" in asked,
            "workforce_applied": "workforce" in asked, "steps": steps,
            "counts_before": before, "counts_after": after, "delta": delta,
            "result": "PASS" if clean else "FAIL"}
