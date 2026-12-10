"""autobot-authority: the production entrypoint.

    autobot-authority seed          # admit the canonical authority objects
    autobot-authority bootstrap     # validate assembly, print readiness
    autobot-authority reset         # full reset: wipe all state, re-seed,
                                    # validate (Option 3)
    autobot-authority status        # objectives, sequences, projects,
                                    # Taskforce
    autobot-authority engineer      # give the Engineer an objective and
                                    # run its project until the loop is
                                    # stably quiet
    autobot-authority run           # one operator-directed task (no
                                    # reasoning: you name the task)
    autobot-authority objectives    # list objectives, or close one
    autobot-authority taskforce     # the persistent organization: members,
                                    # seats, outside specialists, history
    autobot-authority coordinator   # admission decisions and elevation
    autobot-authority orchestrator  # runs, nodes (DAG), edges, reasoning
    autobot-authority engineer-report  # cycles, proposals, budgets
    autobot-authority query         # the engineering query layer
                                    # (projects, teams, tasks, seats, ...)

Assembly only — this module wires configuration to the existing
components and never introduces new protocol semantics.
"""

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

from . import query
from .planstore import PlanStore, readonly_view
from .prompts import SOURCE_MODIFYING_CONTRACT
from .runtime import AuthorityRuntime, ConfigError

EVIDENCE_PROFILE_CHOICES = ["READ_ONLY_REPORT", "READ_ONLY_GOVERNED",
                            "RESEARCH_GOVERNED",
                            "SOURCE_MODIFYING_GOVERNED", "BY_CLASS"]

BUDGET_KEYS = ("max_contracts", "max_attempts", "max_outside_specialists",
               "max_repairs", "max_retention_decisions")


def _project_root():
    here = Path(__file__).resolve()
    cand = here.parents[2]
    if (cand / "config.toml").exists() or (cand / "src" / "autobot").is_dir():
        return cand
    return Path.cwd()


def cmd_seed(args):
    """Admit the canonical production objects through the Registry.

    Deterministic: the same seed version under the same closure bytes
    and interpreter identity always produces the same canonical objects
    and object hashes.  A second seed adds zero new authority objects.

    Admits (pilot-read-only-v2):
      - RepositoryAuthorityDeclaration (LOCAL, autobot)
      - DelegationContract (pilot-read-only)
      - VerifierRegistration (registry-checker, vector-checker,
        research-checker — new in v2; every v1 object is unchanged)
      - TransformRegistration (identity-projection)
      - Live closure bytes and dependency lock in CAS"""
    from autobot import Database, Registry, Sequencer, Store, SystemClock
    from contract_library import object_hash

    from .production_seed import (
        SEED_VERSION,
        all_seed_objects,
        store_closure_bytes,
    )

    project_root = args.root or _project_root()
    config = _load_seed_config(project_root)
    authority_section = config.get("authority", {})
    data_dir = Path(authority_section.get("data_dir", str(project_root)))
    authority_db_path = data_dir / authority_section.get(
        "authority_db", "autobot.db")
    store_root = data_dir / authority_section.get("store_root", "store")
    holder = authority_section.get("holder", "autobot-authority")

    clock = SystemClock()
    db = Database(authority_db_path)
    store = Store(store_root)
    registry = Registry(db, store, clock)
    sequencer = Sequencer(db, store, clock, holder=holder)
    sequencer.acquire_lease(ttl_seconds=300)

    store_closure_bytes(store)

    print("seed profile: %s" % SEED_VERSION)
    admitted = []
    skipped = []
    seed_objects = all_seed_objects()

    for logical_name, payload in seed_objects:
        obj_hash = object_hash(payload["kind"], payload)
        try:
            registry.admit_object(payload, submitted_by="you")
            admitted.append((logical_name, payload["kind"], obj_hash))
            print("  OK   %-40s %s" % (logical_name, obj_hash[:24]))
        except Exception as exc:
            msg = str(exc).lower()
            if "already" in msg or "duplicate" in msg:
                admitted.append((logical_name, payload["kind"], obj_hash))
                print("  DUP  %-40s %s" % (logical_name, obj_hash[:24]))
            else:
                skipped.append((logical_name, payload["kind"], str(exc)))
                print("  FAIL %-40s %s" % (logical_name, exc))

    db.close()
    print("seed complete: %d admitted, %d skipped"
          % (len(admitted), len(skipped)))
    if skipped:
        print("SEED FAILED: required objects not admitted:",
              file=sys.stderr)
        for name, kind, reason in skipped:
            print("  %s (%s): %s" % (name, kind, reason),
                  file=sys.stderr)
        return 1
    return 0


def cmd_reset(args):
    """Full organizational reset: delete all databases and the content
    store, then re-seed the authority trust chain from scratch.

    Phase 1 (tear down):
      - Cancel in-flight AutoSwarm sessions
      - Delete intelligence.db (planning: objectives, proposals,
        projects, orchestration, Taskforce membership, findings)
      - Delete autobot.db (authority: sequences, admissions,
        transitions, witnesses, permits, registered objects)
      - Delete coordinator.db (outer coordinator ledger)
      - Delete the content store (CAS)

    Phase 2 (rebuild):
      - Re-seed: admit declaration, delegation, verifiers, transforms,
        closure bytes (production_seed.all_seed_objects)
      - Validate: bootstrap the full runtime and check readiness

    The result is a system ready for ``run --coordinator --orchestrator
    --objective "..."`` with zero historical context."""
    import shutil

    if not args.confirm:
        print("reset requires --confirm (this deletes all databases"
              " and the content store)", file=sys.stderr)
        return 1

    project_root = args.root or _project_root()
    config = _load_seed_config(project_root)
    authority_section = config.get("authority", {})
    paths_section = config.get("paths", {})
    data_dir = Path(authority_section.get("data_dir", str(project_root)))

    authority_db = data_dir / authority_section.get(
        "authority_db", "autobot.db")
    intelligence_db = data_dir / authority_section.get(
        "intelligence_db", "intelligence.db")
    store_root = data_dir / authority_section.get("store_root", "store")
    coordinator_db = data_dir / paths_section.get(
        "ledger_db", "coordinator.db")

    # --- Phase 1: cancel in-flight sessions ---
    print("phase 1: tear down")
    cancelled = 0
    if authority_db.is_file():
        try:
            from autobot import Database
            db = Database(authority_db)
            rows = db.conn.execute(
                "SELECT ac.call_id FROM attempt_calls ac"
                " JOIN attempts a ON a.attempt_id = ac.attempt_id"
                " WHERE a.state IN ('DISPATCHED', 'RUNNING')"
            ).fetchall()
            db.close()
            if rows:
                autoswarm_home = paths_section.get("autoswarm_home", "")
                if not autoswarm_home:
                    autoswarm_home = os.environ.get("AUTOSWARM_HOME", "")
                if autoswarm_home:
                    import subprocess
                    for row in rows:
                        call_id = row["call_id"]
                        try:
                            subprocess.run(
                                [sys.executable, "-m", "autoswarm",
                                 "cancel", call_id],
                                capture_output=True, text=True,
                                env={**os.environ,
                                     "AUTOSWARM_HOME": autoswarm_home},
                                timeout=30)
                            print("  cancelled session %s" % call_id)
                            cancelled += 1
                        except Exception as exc:
                            print("  cancel %s failed: %s" % (
                                call_id, exc))
                else:
                    print("  %d in-flight sessions (no AUTOSWARM_HOME"
                          " to cancel them)" % len(rows))
        except Exception as exc:
            print("  could not read in-flight sessions: %s" % exc)
    print("  cancelled %d sessions" % cancelled)

    # --- Phase 1: delete databases and store ---
    deleted = []
    failed = []
    for db_path in (intelligence_db, authority_db, coordinator_db):
        for suffix in ("", "-wal", "-shm"):
            p = Path(str(db_path) + suffix)
            if p.is_file():
                try:
                    p.unlink()
                    deleted.append(p.name)
                except PermissionError:
                    failed.append(p.name)
    if store_root.is_dir():
        shutil.rmtree(str(store_root))
        deleted.append("store/")
    if deleted:
        print("  deleted: %s" % ", ".join(deleted))
    if failed:
        print("  LOCKED (close the dashboard or driver first): %s"
              % ", ".join(failed), file=sys.stderr)
        return 1
    if not deleted and not failed:
        print("  nothing to delete")

    # --- Phase 2: re-seed ---
    print("\nphase 2: rebuild")
    print("  seeding authority objects...")
    rc = cmd_seed(args)
    if rc != 0:
        print("RESET FAILED: seed did not complete", file=sys.stderr)
        return rc

    # --- Phase 2: bootstrap validation ---
    print("  validating assembly...")
    rc = cmd_bootstrap(args)
    if rc != 0:
        print("RESET WARNING: bootstrap validation failed"
              " (seed succeeded; check config)", file=sys.stderr)
        return rc

    print("\nreset complete: all state cleared, trust chain rebuilt")
    print("next: autobot-authority run --coordinator --orchestrator"
          " --objective \"...\"")
    return 0


def _load_seed_config(project_root):
    """The configuration this launch runs on (D-TF-80): the frozen
    effective file ``--config`` names, else the root's config.toml with
    config.local.toml merged one level deep."""
    from . import launch_identity
    return launch_identity.load(project_root)


def _data_paths(args):
    project_root = args.root or _project_root()
    config = _load_seed_config(project_root)
    authority_section = config.get("authority", {})
    data_dir = Path(authority_section.get("data_dir", str(project_root)))
    return (data_dir / authority_section.get("authority_db", "autobot.db"),
            data_dir / authority_section.get("intelligence_db",
                                             "intelligence.db"))


def _open_read_only(args):
    """The plan store and a READ-ONLY authority connection, for the
    reporting commands: they take no lease and start no driver, so they
    are safe beside a running organization."""
    authority_db, intelligence_db = _data_paths(args)
    if not authority_db.is_file():
        raise ConfigError("no authority database at %s" % authority_db)
    return PlanStore(intelligence_db), readonly_view(authority_db)


def _evidence_store(args):
    """The content store as a read source for the reporting commands (a
    failed attempt then shows what the provider itself reported), or None
    when there is none yet."""
    from autobot import Store
    project_root = args.root or _project_root()
    config = _load_seed_config(project_root)
    authority_section = config.get("authority", {})
    data_dir = Path(authority_section.get("data_dir", str(project_root)))
    store_root = data_dir / authority_section.get("store_root", "store")
    if not (store_root / "objects").is_dir():
        return None
    return Store(store_root)


def _stuck_unit_lines(stuck):
    """DEC-15, DEC-33: each orchestrated unit that cannot move on its own —
    what happened, why, since when, its engineering problem and what the
    Delegator may decide — for the closing report. Nothing is yours
    (DEC-35)."""
    if not stuck:
        return []
    lines = ["units that cannot move on their own:"]
    for unit in stuck:
        line = "  %s · %s %s (%s)" % (
            unit.get("objective_id"), unit.get("node_key"),
            unit.get("label"), unit.get("reason"))
        if unit.get("since"):
            line += " since %s" % unit["since"]
        problem = unit.get("problem")
        if problem:
            line += " · engineering problem %s: %s" % (
                problem.get("kind"), problem.get("words"))
        line += " · open to the Delegator: %s" % (
            ", ".join(unit.get("permits") or [])
            or "nothing of its own (it follows the unit it waits on)")
        lines.append(line)
    return lines


def _left_over(active_objectives, plan):
    """The objectives a launch left active, apart from the standing
    engineering objective (DEC-32): it stays ACTIVE by design, receiving
    defects and problems, so it is never work left over (work order 5:
    otherwise every launch with one would end as incomplete). Returns
    (remaining, the standing objective's id or None)."""
    from .problems import standing_objective
    standing = standing_objective(plan)
    return ([o["objective_id"] for o in active_objectives
             if o["objective_id"] != standing], standing)


def _launch_ending(result):
    """How a launch ended, for --verify's end scan: restart, timeout,
    stable, or unended when its end state could not end a run (DEC-36: the
    launch ends and names the run, and the end scan says so rather than
    "stable")."""
    if result.get("restart"):
        return "restart"
    if not result.get("stable"):
        return "timeout"
    return "unended" if result.get("unended_runs") else "stable"


def _unended_run_lines(unended):
    """DEC-36: each run the driver's end state could not end, with the
    reason its completion was refused, for the closing report. The launch
    ended instead of trying again; the run stays ACTIVE."""
    if not unended:
        return []
    lines = ["runs the driver could not end:"]
    for run in unended:
        lines.append("  %s · %s: %s" % (
            run.get("objective_id"), run.get("orchestration_id"),
            run.get("reason")))
    return lines


def _authority_wait_lines(waits):
    """D-TF-92 (work order 4): each unit whose verified candidate waits at
    the publication boundary, for the closing report: its objective, unit,
    sequence, candidate, target and the authority it needs. Waiting is
    neither stuck, complete nor fulfilled; the run stays ACTIVE."""
    if not waits:
        return []
    lines = ["units waiting at the authority boundary:"]
    for wait in waits:
        candidate = wait.get("candidate") or {}
        target = wait.get("target") or {}
        line = "  %s · %s %s: sequence %s, candidate tree %s (commit %s)," \
               " target %s needs a %s" % (
                   wait.get("objective_id"), wait.get("node_key"),
                   wait.get("outcome") or wait.get("mode") or "",
                   wait.get("sequence_id"),
                   (candidate.get("tree") or "?")[:12],
                   (candidate.get("commit") or "?")[:12],
                   target.get("target_ref") or "?",
                   wait.get("authority_requirement"))
        if wait.get("since"):
            line += " since %s" % wait["since"]
        lines.append(line)
    return lines


def _stewardship_lines(results):
    """DEC-22: the Engineer's retention decisions for orchestrated work,
    made at the driver's end state, for the closing report."""
    if not results:
        return []
    lines = ["taskforce stewardship:"]
    for result in results:
        if result.get("error"):
            lines.append("  not decided (asked again at the next end"
                         " state): %s" % result["error"])
            continue
        line = "  %s %s %s:%s -> %s" % (
            result.get("class"), result.get("specialist_id"),
            result.get("capability"), result.get("role"),
            result.get("status"))
        if result.get("charged_to"):
            line += " (charged to %s)" % result["charged_to"]
        if result.get("status") not in ("APPLIED",) and (
                result.get("reason") or result.get("note")):
            line += ": %s" % (result.get("reason") or result.get("note"))
        lines.append(line)
    return lines


def _problem_lines(problems):
    """DEC-29: every engineering problem of an active run, with its cause
    and where it stands, for the closing report."""
    if not problems:
        return []
    lines = ["engineering problems:"]
    for problem in problems:
        line = "  %s · %s %s on %s: %s · %s" % (
            problem.get("problem_id"), problem.get("kind"),
            problem.get("verdict") or "awaiting diagnosis",
            problem.get("node_key"), problem.get("cause"),
            problem.get("words"))
        if problem.get("note"):
            line += " (%s)" % str(problem["note"])[:300]
        lines.append(line)
    return lines


def _taskforce_lines(report):
    """The persistent organization, in a few lines."""
    members = [m for m in report["members"] if m["status"] == "ACTIVE"]
    lines = []
    lines.append("Taskforce: %d member(s) holding %d retained seat(s)"
                 " (%d established), %d inactive or released seat(s);"
                 " %d outside specialist(s), %d with verified work"
                 " awaiting a retention decision"
                 % (len(members), len(report["retained_members"]),
                    len(report["established_seats"]),
                    len(report["inactive_seats"]),
                    len(report["outside_specialists"]),
                    len(report["retention_candidates"])))
    for seat in report["retained_members"]:
        lines.append(
            "  %-11s %s  %s/%s  specialist %s (%s)  %d qualifying"
            % (seat["status"], seat["seat_id"],
               seat["capability"], seat["role"], seat["specialist_id"],
               seat["handle"], seat["performance"]["qualifying"]))
    for seat in report["inactive_seats"]:
        lines.append(
            "  %-11s %s  %s/%s  specialist %s (%s)"
            % (seat["status"], seat["seat_id"],
               seat["capability"], seat["role"], seat["specialist_id"],
               seat["handle"]))
    for candidate in report["retention_candidates"]:
        lines.append(
            "  OUTSIDE     %s (%s)  %s/%s  %d qualifying demonstration(s),"
            " no retention decision yet"
            % (candidate["specialist_id"], candidate["handle"],
               candidate["capability"], candidate["role"],
               len(candidate["qualifying_demonstrations"])))
    counts = (report.get("assignment_occupancy") or {}).get("counts")
    if counts:
        # D-TF-119: what each assignment is now.
        lines.append(
            "Assignments: %d occupying a specialist now, %d done and"
            " waiting at the authority boundary, %d kept as stranded"
            " history, %d settled"
            % (counts["current_occupancy"], counts["waiting_authority"],
               counts["stranded_historical"], counts["settled_history"]))
    return lines


def _project_lines(projects):
    """The temporary side: each project, its workstreams and its team."""
    lines = []
    for project in projects:
        if project is None:
            continue
        lines.append("Project %s [%s] for %s: %s"
                     % (project["project_id"], project["status"],
                        project["objective_id"], project["title"][:100]))
        for workstream in project["workstreams"]:
            staffed = ", ".join(
                "%s as %s by %s" % (a["specialist_id"][:12],
                                    a["selection_path"], a["decided_by"])
                for a in workstream["assignments"]) or "unstaffed"
            lines.append("  workstream %-22s %-22s %s/%s  %s"
                         % (workstream["workstream"],
                            workstream["state"], workstream["capability"],
                            workstream["role"], staffed))
            for failed in workstream.get("failed_attempts", []):
                reported = failed.get("provider_report") or {}
                lines.append("    attempt %s %s%s"
                             % (failed["attempt_id"], failed["state"],
                                ": the provider reported %r"
                                % reported["error"][:160]
                                if reported.get("error") else ""))
        for member in project["team"]:
            lines.append(
                "  team %s (%s): joined as %s, participation %s%s;"
                " Taskforce member now: %s"
                % (member["specialist_id"], member["handle"],
                   member["joined_as"], member["participation"],
                   " (%s)" % member["end_reason"]
                   if member["end_reason"] else "",
                   "yes" if member["taskforce_member"] else "no"))
    return lines


def cmd_bootstrap(args):
    """Construct the full runtime, validate readiness, print summary."""
    try:
        rt = AuthorityRuntime.bootstrap(project_root=args.root)
    except ConfigError as exc:
        print("bootstrap FAILED: %s" % exc, file=sys.stderr)
        return 1
    try:
        decl = rt.environment.declaration
        deleg = rt.environment.delegation
        print("authority runtime assembled")
        print("  holder:      %s" % rt.sequencer.holder)
        print("  epoch:       %s" % rt.sequencer.epoch)
        print("  repository:  %s" % rt.environment.repository_id)
        print("  location:    %s" % decl.get("authority_location"))
        print("  canonical:   %s" % decl.get("canonical_ref"))
        print("  delegation:  %s" % deleg.get("delegation_id"))
        print("  delegated:   %s" % deleg.get("delegated_to"))
        print("  scope:       %s"
              % deleg.get("allowed_scope", {}).get("paths", []))
        print("  created:     %s" % deleg.get("created_utc"))
        print("  expires:     %s" % deleg.get("expires_utc"))
        print("  transport:   %s -> %s"
              % (rt.transport.__class__.__name__,
                 rt.transport._home))
        print("  workspace:   %s" % rt.transport._workspace)
        print("  gate_root:   %s" % rt.transport._gate_root)
        print("  verifiers:   %s" % rt.environment.verifier_hashes)
        print("  transforms:  %s" % rt.environment.transform_hashes)
        print("  engineer:    model %s" % rt.engineer_model)
        print("  specialists: %d in the catalog"
              % len(rt.pool.profiles()))
        routing = rt.pool.routing
        if routing is not None:
            print("  routing:     default %s, escalation %s, fallback %s,"
                  " utility %s"
                  % (routing.default, routing.escalation,
                     routing.fallback or "none", routing.utility))
        for profile in rt.pool.profiles():
            print("    %-16s %s/%s%s%s  offers %s"
                  % (profile["handle"], profile["provider"],
                     profile["model"],
                     " effort %s" % profile["effort"]
                     if profile["effort"] else "",
                     " (route %s)" % profile["route_name"]
                     if profile.get("route_name") else "",
                     ", ".join("%s:%s" % tuple(o)
                               for o in profile["offers"])))
        st = rt.status()
        print("  objectives:  %d active" % len(st["objectives"]))
        print("  sequences:   %d active, %d recently completed"
              % (len(st["active_sequences"]),
                 len(st["recent_completed"])))
        print("bootstrap OK")
    finally:
        rt.close()
    return 0


def _route_text(route):
    if not route:
        return "none"
    return "%s  provider=%s model=%s effort=%s" % (
        route.get("name") or "-", route.get("provider"),
        route.get("model"), route.get("effort"))


def cmd_preflight(args):
    """Resolve every execution route production will use and, with
    --probe, exercise each with one small real session. Creates no
    objective, no contract and no attempt."""
    try:
        rt = AuthorityRuntime.bootstrap(project_root=args.root)
    except ConfigError as exc:
        print("preflight FAILED: %s" % exc, file=sys.stderr)
        return 1
    try:
        def progress(text):
            print("  " + text)
            sys.stdout.flush()
        if args.probe:
            print("probing the routes with real sessions...")
        report = rt.preflight(probe=args.probe,
                              timeout_seconds=args.timeout,
                              on_event=progress)
        print("engineer:      provider=claude-code model=%s (Engineer and"
              " Project Manager)" % report["engineer"]["model"])
        policy = report["policy"]
        if policy is None:
            print("routing:       no [routing] policy; every specialist"
                  " carries its own route")
        else:
            for route_class in ("default", "escalation", "utility"):
                print("%-14s %s" % (
                    route_class + ":",
                    _route_text(report["resolved"].get(route_class))))
            print("fallback:      %s" % (", ".join(policy["fallback"])
                                         or "none"))
            print("escalate:      %s" % (", ".join(policy["escalate"])
                                         or "nothing"))
            for route in policy["routes"]:
                print("  route %-14s provider=%s model=%s effort=%s"
                      " enabled=%s serves %s"
                      % (route["name"], route["provider"], route["model"],
                         route["effort"], route["enabled"],
                         ", ".join(route["classes"]) or "nothing"))
                if route.get("developer_instructions"):
                    from .routing import instruction_identity
                    told = instruction_identity(
                        route["developer_instructions"])
                    print("    developer instructions %s (%d characters)"
                          % (told["sha256"], told["characters"]))
        print("specialists:")
        for specialist in report["specialists"]:
            print("  %-16s %s  route=%s provider=%s model=%s effort=%s"
                  % (specialist["handle"], specialist["specialist_id"],
                     specialist["route"] or "(its own)",
                     specialist["provider"], specialist["model"],
                     specialist["effort"]))
        if report["providers"] is not None:
            print("providers:     %s" % ", ".join(
                "%s=%s" % (name, "available" if up else "UNAVAILABLE")
                for name, up in sorted(report["providers"].items())
                if up or name in {s["provider"]
                                  for s in report["specialists"]}))
        for record in report.get("probes", []):
            print("probe %-22s %s  %ss  call=%s session=%s launched_with=%s"
                  % (record["label"], "OK" if record["ok"] else "FAILED",
                     record.get("seconds"), record.get("call_id"),
                     record.get("native_session_id"),
                     record.get("launched_with")
                     or record.get("served_by")))
        if "independent_sessions" in report:
            print("independent sessions: %s"
                  % report["independent_sessions"])
        for problem in report["problems"]:
            print("PROBLEM: %s" % problem)
        if args.report:
            with open(str(args.report), "w", encoding="utf-8") as fh:
                json.dump(report, fh, indent=1, sort_keys=True, default=str)
            print("report: %s" % args.report)
        print("preflight %s" % ("OK" if report["ok"] else "FAILED"))
        return 0 if report["ok"] else 1
    finally:
        rt.close()


def cmd_status(args):
    """Print current state without taking the lease."""
    try:
        plan, ro = _open_read_only(args)
    except ConfigError as exc:
        print("cannot read state: %s" % exc, file=sys.stderr)
        return 1
    try:
        objectives = plan.active_objectives()
        if objectives:
            print("active objectives:")
            for obj in objectives:
                print("  %s: %s" % (obj["objective_id"], obj["text"]))
        else:
            print("no active objectives")
        active = [dict(r) for r in ro.execute(
            "SELECT sequence_id, state, contract_digest FROM sequences"
            " WHERE state NOT IN ('COMPLETED','ABANDONED','REJECTED')"
            " ORDER BY created_utc").fetchall()]
        if active:
            print("active sequences:")
            for seq in active:
                print("  %s  %s  (%s)"
                      % (seq["sequence_id"], seq["state"],
                         seq["contract_digest"][:16]))
        completed = ro.execute(
            "SELECT COUNT(*) AS n FROM sequences WHERE state ="
            " 'COMPLETED'").fetchone()["n"]
        print("completed sequences: %d" % completed)
        active_projects = [
            p for p in query.projects_report(plan, ro,
                                             _evidence_store(args))
            if p["status"] == "ACTIVE"]
        for line in _project_lines(active_projects):
            print(line)
        for line in _taskforce_lines(query.taskforce_report(plan)):
            print(line)
    finally:
        ro.close()
        plan.close()
    return 0


def _progress(report):
    """One line per step that did something."""
    if report["quiet"]:
        return
    parts = []
    planning = report["planning"]
    if planning["cycle_id"] is not None:
        parts.append("cycle %d: %s" % (
            planning["cycle_id"],
            ", ".join("%s=%s" % (p["class"], p["status"])
                      for p in planning["proposals"]) or "no proposals"))
    sweep = report["sweep"]
    for entry in sweep["allocated"]:
        parts.append("assigned %s -> %s (%s, %s)" % (
            entry["sequence_id"][:12], entry["specialist_id"][:12],
            entry["selection_path"], entry["role"]))
    if sweep["supervised"]:
        allowed = len([d for d in sweep["supervised"]
                       if d["decision"] == "allow"])
        parts.append("requests: %d allowed, %d denied"
                     % (allowed, len(sweep["supervised"]) - allowed))
    for entry in sweep["collected"]:
        parts.append("collected %s: %s" % (
            entry["sequence_id"][:12],
            entry.get("state") or entry.get("evidence")))
    for entry in sweep["verified"]:
        parts.append("verification %s: %s"
                     % (entry["attempt_id"][:12], entry["result"]))
    arcs = sweep["arcs"]
    if arcs.get("retried"):
        parts.append("ready again after a failed attempt %d"
                     % len(arcs["retried"]))
    for key in ("finalized", "accepted", "completed"):
        if arcs[key]:
            parts.append("%s %d" % (key, len(arcs[key])))
    for entry in sweep["settled"]:
        parts.append("settled %s: %s%s" % (
            entry["assignment_id"][:12], entry["outcome"],
            " (QUALIFYING)" if entry.get("qualifying") else ""))
    if parts:
        print("  " + "; ".join(parts))
        sys.stdout.flush()


def _operator_authorization(rt, sequence_ids, words):
    """Your publication word for exact work (work order 6, D-TF-113):
    ``--authorize-publication SEQUENCE [SEQUENCE ...]`` with
    ``--operator-word``. Each named sequence is resolved to its objective,
    verified attempt, candidate commit, tree, repository, target and
    expected old value, and one OperatorPublicationAuthorization records
    them, one use each, before the run's first step. Nothing else is
    reached: another verified sequence keeps whatever authority it had.
    The authority plane derives each permit from it when the Taskforce
    asks (``PublicationAuthority.derive_permits``). Returns the
    authorization, or raises ConfigError with why it was refused."""
    from autobot.publication_authority import (
        PublicationAuthority, PublicationAuthorityError)
    from .taskforce import proposed_effect
    if not sequence_ids:
        raise ConfigError(
            "--authorize-publication names the verified sequences your word"
            " is for (sequence ids); it reaches no other work")
    if not (words or "").strip():
        raise ConfigError(
            "--authorize-publication records your words: give them with"
            " --operator-word")
    read = getattr(rt.plan, "authority_binding_for_sequence", None)
    entries = []
    for sequence_id in sequence_ids:
        binding = read(sequence_id) if read is not None else None
        if binding is not None and binding.get("status") in (
                "SUPERSEDED", "FAILED"):
            raise ConfigError("%s was replaced or retired by its run"
                              % sequence_id)
        att = rt.db.conn.execute(
            "SELECT attempt_id FROM attempts WHERE sequence_id = ? AND state"
            " = 'VERIFIED' ORDER BY rowid DESC LIMIT 1",
            (sequence_id,)).fetchone()
        if att is None:
            raise ConfigError("%s has no verified attempt" % sequence_id)
        from .outcomes import operator_declined
        if operator_declined(rt.plan, sequence_id, att["attempt_id"]):
            # C48: a declined candidate is never published.
            raise ConfigError("you declined %s's verified candidate; it is"
                              " never published" % sequence_id)
        effect = proposed_effect(rt.plan, rt.store, att["attempt_id"])
        if effect is None:
            raise ConfigError("%s's verified attempt proposed no commit to"
                              " publish" % sequence_id)
        objective = rt.plan.conn.execute(
            "SELECT objective_id FROM proposals WHERE sequence_id = ? AND"
            " status = 'ADMITTED' ORDER BY created_utc LIMIT 1",
            (sequence_id,)).fetchone()
        entries.append({"sequence_id": sequence_id,
                        "commit": effect["new_value"],
                        "expected_old": effect["expected_old"],
                        "target_ref": effect["target_ref"],
                        "objective_id": objective["objective_id"]
                        if objective else None})
    authority = PublicationAuthority(rt.sequencer,
                                     repo_path=rt._repo_path,
                                     plan_conn=rt.plan.conn)
    try:
        return authority.record_operator_authorization(entries, {
            "words": words.strip(),
            "given_through": "engineer --authorize-publication",
            "sequences": sorted(sequence_ids)})
    except PublicationAuthorityError as exc:
        raise ConfigError(str(exc))


def _operator_decline(rt, sequence_ids, words, reason=None):
    """Your refusal to publish exact verified work (C48, 2026-12-10):
    ``--decline-publication SEQUENCE [SEQUENCE ...]`` with
    ``--operator-word`` (and ``--decline-reason``). Each named sequence is
    resolved to its verified attempt and the candidate it proposes, and the
    refusal is recorded in the plan before the run's first step, once for
    that attempt. The Taskforce asks no permit for a declined candidate, so
    it is never published; its unit is O21, which the Delegator revises
    (the revision's instruction carries your words) or retires. Refused for
    a sequence that is not VERIFIED, was replaced or retired, has a permit
    or a publication begun, or was declined already. Returns the records."""
    from autobot.models import instant
    from .outcomes import operator_declined, record_operator_decline
    from .taskforce import proposed_effect
    if not sequence_ids:
        raise ConfigError(
            "--decline-publication names the verified sequences you decline"
            " (sequence ids)")
    if not (words or "").strip():
        raise ConfigError(
            "--decline-publication records your words: give them with"
            " --operator-word")
    read = getattr(rt.plan, "authority_binding_for_sequence", None)
    entries = []
    for sequence_id in sequence_ids:
        binding = read(sequence_id) if read is not None else None
        if binding is not None and binding.get("status") in (
                "SUPERSEDED", "FAILED"):
            raise ConfigError("%s was replaced or retired by its run"
                              % sequence_id)
        seq = rt.db.conn.execute(
            "SELECT state FROM sequences WHERE sequence_id = ?",
            (sequence_id,)).fetchone()
        if seq is None or seq["state"] != "VERIFIED":
            raise ConfigError("%s is %s, not VERIFIED" % (
                sequence_id, seq["state"] if seq else "unknown"))
        att = rt.db.conn.execute(
            "SELECT attempt_id FROM attempts WHERE sequence_id = ? AND state"
            " = 'VERIFIED' ORDER BY rowid DESC LIMIT 1",
            (sequence_id,)).fetchone()
        if att is None:
            raise ConfigError("%s has no verified attempt" % sequence_id)
        for table in ("permit_state", "publication_permits",
                      "effect_intents"):
            if rt.db.conn.execute(
                    "SELECT 1 FROM %s WHERE sequence_id = ?" % table,
                    (sequence_id,)).fetchone() is not None:
                raise ConfigError("%s has a permit or a publication begun"
                                  % sequence_id)
        if operator_declined(rt.plan, sequence_id, att["attempt_id"]):
            raise ConfigError("%s's candidate was declined already"
                              % sequence_id)
        effect = proposed_effect(rt.plan, rt.store, att["attempt_id"])
        if effect is None:
            raise ConfigError("%s's verified attempt proposed no commit"
                              % sequence_id)
        cand = rt.db.conn.execute(
            "SELECT candidate_tree FROM attempt_candidates WHERE attempt_id"
            " = ?", (att["attempt_id"],)).fetchone()
        objective = rt.plan.conn.execute(
            "SELECT objective_id FROM proposals WHERE sequence_id = ? AND"
            " status = 'ADMITTED' ORDER BY created_utc LIMIT 1",
            (sequence_id,)).fetchone()
        entries.append({
            "sequence_id": sequence_id, "attempt_id": att["attempt_id"],
            "candidate_commit": effect["new_value"],
            "candidate_tree": cand["candidate_tree"] if cand else None,
            "expected_old": effect["expected_old"],
            "target_ref": effect["target_ref"],
            "objective_id": objective["objective_id"] if objective else None,
            "words": words.strip(),
            "reason": (reason or "").strip() or None,
            "given_through": "engineer --decline-publication"})
    now = instant(rt.clock.now())
    try:
        return [record_operator_decline(rt.plan, e, now) for e in entries]
    except ValueError as exc:
        raise ConfigError(str(exc))


def _declines(args, rt):
    """C48: record ``--decline-publication`` before the run's first step.
    Returns 0, or 1 after saying why it was refused."""
    if getattr(args, "decline_publication", None) is None:
        if getattr(args, "decline_reason", None):
            print("refused: --decline-reason goes with --decline-publication",
                  file=sys.stderr)
            return 1
        return 0
    if getattr(args, "authorize_publication", None) is not None:
        print("refused: one word either authorizes or declines; give"
              " --authorize-publication and --decline-publication in"
              " separate runs", file=sys.stderr)
        return 1
    try:
        declined = _operator_decline(rt, args.decline_publication,
                                     getattr(args, "operator_word", None),
                                     getattr(args, "decline_reason", None))
    except ConfigError as exc:
        print("refused: %s" % exc, file=sys.stderr)
        return 1
    print("operator declined: %s" % ", ".join(
        "%s (commit %s)" % (d["sequence_id"],
                            (d["candidate_commit"] or "?")[:12])
        for d in declined))
    return 0


def cmd_run(args):
    """Add an objective and run ONE operator-directed task to stability.
    With ``--verify`` its end scan follows the run, once the driver has
    released its lease."""
    box = {}
    try:
        return _run_task(args, box)
    except BaseException as exc:
        # An exception ends the run, whatever an earlier round said.
        box["ending"] = "error: %s: %s" % (type(exc).__name__, exc)
        raise
    finally:
        _finish_verification(box)


def _run_task(args, box):
    from .engineer import EngineerPolicy

    class OperatorPolicy(EngineerPolicy):
        """A single-objective policy: emits one proposal for the
        operator's objective, then stops proposing. It does not reason:
        you named the task. The task is staffed by the Taskforce when a
        retained member holds its capability and role, otherwise by the
        standing project-manager rule (``EngineerPolicy.staff``).

        For READ_ONLY: emits INVESTIGATE (read-only by default).
        For SOURCE_MODIFYING: emits CREATE_TASK (compiler derives SM)."""

        def __init__(self, guidance, spec_inputs, finalization_class,
                     allow_paths=None, capability="research",
                     role="builder"):
            self.guidance = guidance
            self.spec_inputs = spec_inputs
            self.fin_class = finalization_class
            self.allow_paths = allow_paths
            self.capability = capability
            self.role = role
            self.proposed = False

        def plan(self, view):
            if self.proposed or not view.objectives:
                return []
            self.proposed = True
            obj = view.objectives[0]
            roles = {self.role: {"required": True,
                                 "success_outcomes": ["success"]}}
            if self.fin_class == "SOURCE_MODIFYING":
                cls = "CREATE_TASK"
                requirement = {
                    "objective": obj["text"],
                    "capability": self.capability,
                    "finalization_class": "SOURCE_MODIFYING",
                    "roles": roles,
                    "guidance": self.guidance,
                    "specification_inputs": self.spec_inputs,
                }
                if self.allow_paths:
                    requirement["allowed_scope"] = {
                        "paths": sorted(self.allow_paths),
                        "artifact_paths": [],
                    }
            else:
                cls = "INVESTIGATE"
                requirement = {
                    "objective": obj["text"],
                    "capability": self.capability,
                    "roles": roles,
                    "finalization_class": "READ_ONLY",
                    "guidance": self.guidance,
                    "specification_inputs": self.spec_inputs,
                }
            return [{
                "objective_id": obj["objective_id"],
                "class": cls,
                "rationale": "operator-directed %s" % cls.lower().replace("_", " "),
                "requirement": requirement,
                "snapshot": {"entries": view.snapshot["entries"],
                             "head_hash": view.snapshot["head_hash"]},
                "provenance": {"findings": [], "events": []},
            }]

    if not args.objective:
        print("--objective is required", file=sys.stderr)
        return 1

    evidence_profile = getattr(args, "evidence_profile", "READ_ONLY_REPORT")
    try:
        rt = AuthorityRuntime.bootstrap(
            project_root=args.root, evidence_profile=evidence_profile)
    except ConfigError as exc:
        print("bootstrap FAILED: %s" % exc, file=sys.stderr)
        return 1

    try:
        objective_id = args.objective_id or (
            "obj-op-%s" % rt.clock.now().strftime("%Y%m%d%H%M%S"))
        rt.add_objective(objective_id, args.objective)
        print("objective added: %s" % objective_id)

        guidance = args.guidance or args.objective
        fin_class = getattr(args, "finalization_class", "READ_ONLY")
        allow_paths = getattr(args, "allow_paths", None)
        if fin_class == "SOURCE_MODIFYING" and allow_paths:
            guidance = guidance + (SOURCE_MODIFYING_CONTRACT % allow_paths)
        prompt_bytes = guidance.encode("utf-8")
        prompt_address = rt.store.put(prompt_bytes)
        spec_inputs = {
            "name_to_exact_byte_sha256": {
                "specialist_prompt": prompt_address,
            }
        }
        print("prompt stored: %s" % prompt_address)
        policy = OperatorPolicy(guidance, spec_inputs, fin_class,
                                allow_paths=allow_paths,
                                capability=args.capability,
                                role=args.role)

        if args.dry_run:
            print("dry-run: runtime assembled, objective added,"
                  " not executing")
            st = rt.status()
            print(json.dumps(st, indent=2, default=str))
            return 0

        # C48: your refusal of exact verified work, recorded before the run.
        if _declines(args, rt) != 0:
            return 1
        # Work order 6 (D-TF-113): your word names exact, verified work, so
        # it is recorded before the run; a task this run creates is
        # authorized by a later resume that names its sequence.
        if getattr(args, "authorize_publication", None) is not None:
            try:
                authorization = _operator_authorization(
                    rt, args.authorize_publication,
                    getattr(args, "operator_word", None))
            except ConfigError as exc:
                print("refused: %s" % exc, file=sys.stderr)
                return 1
            print("operator authorization %s" %
                  authorization["authorization_id"])

        try:
            verify = _verification(args, rt)
        except ConfigError as exc:
            print("cannot start --verify: %s" % exc, file=sys.stderr)
            return 1
        box["verify"] = verify
        print("running to a stable quiet state...")
        result = rt.run(policy, max_wall_seconds=args.max_wall_seconds,
                        poll_seconds=args.poll_seconds, on_step=_progress,
                        verify=verify)
        box["ending"] = _launch_ending(result)
        print("%s after %d steps"
              % ("stable" if result["stable"] else "TIMED OUT",
                 result["steps"]))

        st = rt.status()
        if st["recent_completed"]:
            for seq in st["recent_completed"]:
                print("  %s: %s" % (seq["sequence_id"], seq["state"]))

        if result.get("waiting"):
            print("proposals waiting:")
            for p in result["waiting"]:
                print("  %s: %s" % (p["proposal_id"], p["status"]))
    finally:
        rt.close()
    return 0


def _record_launch(args, rt, routes):
    """D-TF-80: record this launch's code, data root, configuration and
    requirement identities; returns the record."""
    from autobot import instant
    from . import deployment, launch_identity
    from .scan_supervisor import code_identity
    project_root = Path(args.root or _project_root())
    authority_db, intelligence_db = _data_paths(args)
    identity, data = launch_identity.configuration(
        project_root, launch_identity.load(project_root), routes)
    code_root = deployment.code_root()
    return launch_identity.record(
        rt.plan, rt.store, instant(rt.clock.now()), code_identity(code_root),
        launch_identity.data_root(project_root, authority_db,
                                  intelligence_db,
                                  getattr(rt.store, "root", "")),
        identity, data, launch_identity.requirement_set(code_root),
        command=getattr(args, "command", None))


def _environment_check(rt, objective_ids, launch_id):
    """D-TF-81: (verdict, facts) of the live interpreter against the
    registered closures' pins and the given objectives' unfinished
    contracts, recorded as the launch's environment evidence."""
    from autobot import environment_probe, instant
    from . import environment
    ro = readonly_view(rt._authority_db_path)
    try:
        sequences = [row["sequence_id"] for oid in objective_ids
                     for row in query.contract_proposals(
                         rt.plan, objective_id=oid) if row["sequence_id"]]
        verdict, facts = environment.launch_check(
            environment_probe.interpreter_identity(),
            environment.closure_pins(ro, rt.store),
            environment.unfinished_contracts(ro, rt.store, sequences))
    finally:
        ro.close()
    now = instant(rt.clock.now())
    environment.record(rt.plan, now, environment.LAUNCH, launch_id, verdict,
                       facts)
    # Work order 4: the code's own diagnosis of the launch's evidence,
    # recorded apart from it.
    environment.record_diagnosis(rt.plan, now, environment.LAUNCH, launch_id)
    return verdict, facts


def _route_instructions(rt):
    """The developer instructions the routing policy's routes carry:
    {route name: {provider, sha256, characters}}; empty without a policy."""
    routing = getattr(getattr(rt, "pool", None), "routing", None)
    return routing.instructions() if routing is not None else {}


def cmd_engineer(args):
    """Give the Engineer an objective and run the organization until the
    loop is stably quiet: the Engineer solves the problem and, as Project
    Manager, opens the project and composes its team (a retained member
    the Taskforce resolves for a capability request, or an outside
    specialist it selects for the project), specialists execute through
    AutoSwarm, authority verifies and accepts, demonstrations and
    findings feed the next reasoning cycle.

    Without --objective the command RESUMES: it runs the loop over the
    objectives already active (after a timeout, a restart, or attempts
    the provider failed). A resume may change one active objective's
    budget: name it with --objective-id and give the budget flags.

    DEC-38: when the driver moved its own checkout to a published fix,
    this command restarts itself into it, as a resume of the same run
    controls, and returns the restarted run's exit code."""
    box = {}
    try:
        code = _engineer_run(args, box)
    except BaseException as exc:
        # An exception ends the run, whatever an earlier round said: with
        # --authorize-publication a stable round is followed by another.
        box["ending"] = "error: %s: %s" % (type(exc).__name__, exc)
        raise
    finally:
        # --verify: the end scan comes after the driver released its
        # lease, and before a DEC-38 restart takes its own start scan.
        _finish_verification(box)
    restart = box.get("restart")
    if restart:
        import subprocess
        from . import deployment
        # Work order 5, section 11: the restarted run keeps its closing
        # record (beside this one) and imports the deployed checkout's
        # code, never another copy on the interpreter's path.
        argv = deployment.resume_argv(
            sys.argv[1:], report_suffix=str(restart.get("to"))[:12])
        print("restarting the driver into %s (it holds the published"
              " fix %s)" % (str(restart.get("to"))[:12], ", ".join(
                  str(c)[:12] for c in restart.get("commits") or [])))
        return subprocess.call(argv, env=deployment.code_env(
            deployment.code_root()))
    return code


def realization_problem(args):
    """Why ``engineer``'s arguments cannot declare an objective's
    realization, or None (work order 2026-12-02, phase 4). A realization is
    frozen with a new objective, and the Coordinator routes a new objective
    only from its declaration."""
    realization = getattr(args, "realization", None)
    objective = getattr(args, "objective", None)
    if realization and not objective:
        return ("--realization is declared with a new objective"
                " (--objective): an objective's realization is frozen with"
                " it")
    if objective and getattr(args, "coordinator", False) and \
            not realization:
        return ("the Coordinator routes an objective from its declared"
                " realization: give --realization DIRECT, ENGINEER_ELEVATED"
                " or ORCHESTRATOR_ELEVATED")
    return None


def _engineer_run(args, box):
    problem = realization_problem(args)
    if problem:
        print(problem, file=sys.stderr)
        return 1
    try:
        rt = AuthorityRuntime.bootstrap(
            project_root=args.root, evidence_profile=args.evidence_profile)
    except ConfigError as exc:
        print("bootstrap FAILED: %s" % exc, file=sys.stderr)
        return 1
    try:
        objective_id = args.objective_id
        realization = getattr(args, "realization", None)
        if args.objective:
            objective_id = objective_id or (
                "obj-eng-%s" % rt.clock.now().strftime("%Y%m%d%H%M%S"))
            budget = {}
            for key in BUDGET_KEYS:
                value = getattr(args, key)
                if value is not None:
                    budget[key] = value
            try:
                rt.add_objective(objective_id, args.objective,
                                 constraints=args.constraints, budget=budget,
                                 realization=realization)
            except ValueError as exc:
                print("cannot add the objective: %s" % exc, file=sys.stderr)
                return 1
            if getattr(args, "review_policy", None):
                # Work order 6 (D-TF-116): declared with the objective.
                from autobot.models import instant as _instant
                from . import review_policy
                review_policy.set_policy(rt.plan, objective_id,
                                         args.review_policy,
                                         _instant(rt.clock.now()))
                print("review policy: %s" % args.review_policy)
            print("objective added: %s%s" % (
                objective_id, " (realization %s)" % realization
                if realization else ""))
        else:
            # The limits are yours (cap-47): a resumed objective's budget
            # may be changed — work lost to a provider failure spends
            # attempts through no fault of the plan.
            budget = {}
            for key in BUDGET_KEYS:
                value = getattr(args, key)
                if value is not None:
                    budget[key] = value
            if budget:
                if not objective_id:
                    active_objs = rt.plan.active_objectives()
                    if active_objs:
                        objective_id = active_objs[0]["objective_id"]
                        print("auto-selected objective: %s" % objective_id)
                    else:
                        print("--objective-id names the objective whose"
                              " budget changes (no active objectives found)",
                              file=sys.stderr)
                        return 1
                try:
                    limits = rt.set_objective_budget(objective_id, budget)
                except ConfigError as exc:
                    print("cannot change the budget: %s" % exc,
                          file=sys.stderr)
                    return 1
                print("budget set for %s: %s" % (
                    objective_id, ", ".join(
                        "%s=%d" % (key, limits[key])
                        for key in sorted(limits))))
            # A resume is news to the Engineer: it reasons again over the
            # current state rather than staying quiet.
            resumed = rt.signal_resume()
            if resumed:
                print("resuming: %s" % ", ".join(resumed))
        active = [o["objective_id"] for o in rt.plan.active_objectives()]
        if not active:
            print("no active objective: give one with --objective",
                  file=sys.stderr)
            return 1
        try:
            policy = rt.engineer_policy()
        except ConfigError as exc:
            print("cannot start the Engineer: %s" % exc, file=sys.stderr)
            return 1
        coordinator_policy = None
        orchestrator_policy = None
        if getattr(args, "coordinator", False):
            coordinator_policy = rt.production_coordinator_policy()
            print("coordinator: %s"
                  % coordinator_policy.policy_id)
        elif realization:
            from .coordinator import DeclaredRealizationCoordinatorPolicy
            print("coordinator: %s (the objective declares its"
                  " realization)"
                  % DeclaredRealizationCoordinatorPolicy.policy_id)
        if getattr(args, "orchestrator", False):
            try:
                orchestrator_policy = rt.production_orchestrator_policy()
                print("orchestrator: %s"
                      % orchestrator_policy.policy_id)
            except ConfigError as exc:
                print("cannot start the Orchestrator: %s" % exc,
                      file=sys.stderr)
                return 1
        print("engineer: %s over model %s"
              % (policy.policy_id, rt.engineer_model))
        # What each route tells its own sessions before their task, named
        # by the hash of its text and recorded before the first step, so a
        # run's refusal counts can be read against the exact instructions
        # its sessions started with.
        route_instructions = _route_instructions(rt)
        for name in sorted(route_instructions):
            told = route_instructions[name]
            print("route %s: developer instructions %s (%d characters)"
                  % (name, told["sha256"], told["characters"]))
        # D-TF-80: the launch's identities (code, data root, effective
        # configuration, requirements), recorded before the first step.
        launch = _record_launch(args, rt, route_instructions)
        rt.launch = launch
        print("launch %s: code %s (tree %s%s); configuration %s; requirements"
              " %s" % (launch["launch_id"], launch["code"].get("revision"),
                       launch["code"].get("tree"),
                       ", %d tracked files changed" % len(
                           launch["code"]["dirty"])
                       if launch["code"].get("dirty") else "",
                       launch["configuration"]["effective_sha256"],
                       launch["requirements"]["set_sha256"]))
        # D-TF-81: the live interpreter against the registered closures
        # and the active objectives' unfinished contracts, recorded before
        # the first step. A launch no closure accepts verifies nothing.
        env_verdict, env_facts = _environment_check(
            rt, active, launch["launch_id"])
        print("environment: %s; live %s; closures pin %s%s" % (
            env_verdict, env_facts["live"],
            ", ".join(sorted({p["interpreter_id"] for p in env_facts[
                "closure_pins"]})) or "none",
            "; %d unfinished contract(s) require another interpreter and"
            " will halt at verification" % len(env_facts[
                "contracts_requiring_another_interpreter"])
            if env_facts["contracts_requiring_another_interpreter"]
            else ""))
        from . import environment
        if env_verdict == environment.CLOSURE_MISMATCH:
            print("refused: this driver runs %s, and the registered closures"
                  " pin %s: no verification could run. Start it on the"
                  " pinned interpreter." % (env_facts["live"], ", ".join(
                      env_facts["closures_refusing_live"])),
                  file=sys.stderr)
            return 1
        # C48: your refusal of exact verified work, recorded before the first
        # step; one word is an authorization or a refusal, never both.
        if _declines(args, rt) != 0:
            return 1
        # Work order 6 (D-TF-113): your word for exact work, recorded before
        # the first step; the authority plane derives each permit from it.
        if getattr(args, "authorize_publication", None) is not None:
            try:
                authorization = _operator_authorization(
                    rt, args.authorize_publication,
                    getattr(args, "operator_word", None))
            except ConfigError as exc:
                print("refused: %s" % exc, file=sys.stderr)
                return 1
            print("operator authorization %s: %s" % (
                authorization["authorization_id"], ", ".join(
                    "%s (commit %s on %s, %s)" % (
                        e["sequence_id"], e["candidate_commit"][:12],
                        e["expected_old"][:12], e["target_ref"])
                    for e in authorization["entries"])))
        tracer = None
        if getattr(args, "trace", False):
            from .trace import StepTracer
            tracer = StepTracer()
        try:
            verify = _verification(args, rt, tracer)
        except ConfigError as exc:
            print("cannot start --verify: %s" % exc, file=sys.stderr)
            return 1
        box["verify"] = verify
        print("running to a stable quiet state...")
        rounds = 0
        while True:
            result = rt.run(policy,
                            coordinator_policy=coordinator_policy,
                            orchestrator_policy=orchestrator_policy,
                            tracer=tracer, verify=verify,
                            max_wall_seconds=args.max_wall_seconds,
                            poll_seconds=args.poll_seconds,
                            on_step=_progress)
            print("%s after %d steps (%d waits)"
                  % ("stable" if result["stable"] else "TIMED OUT",
                     result["steps"], result["waits"]))
            rounds += 1
            # How the run ended, for --verify's end scan.
            box["ending"] = _launch_ending(result)
            if result.get("restart"):
                box["restart"] = result["restart"]
            # The permit your word authorizes is derived inside the sweep
            # (D-TF-113): no second round grants anything.
            break

        remaining, standing = _left_over(result["active_objectives"],
                                         rt.plan)
        print("objectives still active: %s" % (remaining or "none"))
        if standing:
            print("standing engineering objective: %s (ACTIVE by design)"
                  % standing)
        if result["waiting"]:
            print("waiting on your authority:")
            for p in result["waiting"]:
                print("  %s  %s  %s" % (p["class"], p["status"],
                                        p["proposal_id"]))
        if result["in_flight"]:
            print("attempts still in flight: %s" % result["in_flight"])
        for line in _stuck_unit_lines(result.get("stuck_units") or []):
            print(line)
        for line in _authority_wait_lines(result.get("authority_waits")
                                          or []):
            print(line)
        for line in _unended_run_lines(result.get("unended_runs") or []):
            print(line)
        for line in _problem_lines(result.get("engineering_problems") or []):
            print(line)
        for line in _stewardship_lines(result.get("stewardship") or []):
            print(line)
        # PROP-44 (DEC-54): the open mail at the launch's end. Mailboxes
        # are durable, so a resume carries it on.
        from . import mail as mail_lib
        for run in rt.plan.active_orchestration_runs():
            pending = mail_lib.Router(rt.plan).open_mail(
                run["orchestration_id"])
            if pending:
                kinds = {}
                for m in pending:
                    kinds[m["kind"]] = kinds.get(m["kind"], 0) + 1
                print("open mail in run %s: %s" % (
                    run["orchestration_id"], ", ".join(
                        "%s x%d" % (k, n) for k, n in sorted(kinds.items()))))
        for oid in active:
            box = mail_lib.Router(rt.plan).mailbox(
                mail_lib.principal("ENGINEER", oid))
            if box:
                print("open mail for the Engineer of %s: %d" % (oid,
                                                               len(box)))
        ro = readonly_view(rt._authority_db_path)
        try:
            projects = [query.project_state(rt.plan, ro, p["project_id"],
                                            store=rt.store)
                        for oid in active for p in rt.plan.projects(oid)]
        finally:
            ro.close()
        for line in _project_lines(projects):
            print(line)
        for line in _taskforce_lines(rt.taskforce_report()):
            print(line)
        # Work order 7 (phase 25): research beside the rest.
        from . import research_fabric as rf
        research = rf.report(rt.plan, rt._driver.taskforce.roster
                             if rt._driver is not None else None,
                             objective_ids=sorted(set(active)))
        for line in rf.report_lines(research):
            print(line)
        if args.report:
            ro = readonly_view(rt._authority_db_path)
            try:
                payload = {
                    "research": research,
                    "objectives": {
                        oid: query.objective_state(rt.plan, ro, oid)
                        for oid in active},
                    "projects": projects,
                    "taskforce": rt.taskforce_report(),
                    "run": {"stable": result["stable"],
                            "timed_out": result["timed_out"],
                            "steps": result["steps"],
                            "waits": result["waits"],
                            "active_objectives": remaining,
                            # DEC-32: ACTIVE by design, never work left
                            # over.
                            "standing_objective": standing,
                            "in_flight": result["in_flight"],
                            # The runs the end state could not end, each
                            # with the reason its completion was refused.
                            "unended_runs":
                                result.get("unended_runs") or [],
                            # D-TF-92: the units whose verified candidate
                            # waits at the publication boundary.
                            "authority_waits":
                                result.get("authority_waits") or []},
                    # --verify's status during the run, beside it; the end
                    # scan follows once the driver has released its lease.
                    "verification": result.get("verification"),
                    # The developer instructions each route carried.
                    "route_instructions": route_instructions,
                    # D-TF-80: the launch's identities.
                    "launch": {
                        "launch_id": launch["launch_id"],
                        "code": launch["code"],
                        "configuration": launch["configuration"],
                        "requirements_sha256":
                            launch["requirements"]["set_sha256"]},
                    # PROP-44 (DEC-54): each objective's mail, mailbox by
                    # mailbox, every message with its final disposition and
                    # the outstanding ones named.
                    "mail": _mail_report(rt.plan, active),
                }
            finally:
                ro.close()
            with open(str(args.report), "w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=1, sort_keys=True,
                          default=str)
            print("report written: %s" % args.report)
        return 0 if (result["stable"] and not remaining) else 2
    finally:
        rt.close()


def _mail_report(plan, objective_ids):
    """Each objective's mail for the closing report: its Engineer mailbox
    and each of its runs' mailboxes, every message with its final
    disposition, and the outstanding ones."""
    from . import mail as mail_lib
    router = mail_lib.Router(plan)
    out = {}
    for oid in objective_ids:
        runs = [r["orchestration_id"] for r in plan.conn.execute(
            "SELECT orchestration_id FROM orchestration_runs WHERE"
            " objective_id = ? ORDER BY created_utc, orchestration_id",
            (oid,)).fetchall()]
        out[oid] = {"engineer": router.closing_report(objective_id=oid),
                    "runs": {rid: router.closing_report(orchestration_id=rid)
                             for rid in runs}}
    return out


def cmd_objectives(args):
    """List objectives, or close one of yours (cap-01: the objective is
    yours). Closing is refused while any of the objective's work is not
    COMPLETED, and while a driver holds the reasoning lease."""
    from autobot import SystemClock, instant
    try:
        plan, ro = _open_read_only(args)
    except ConfigError as exc:
        print("cannot read state: %s" % exc, file=sys.stderr)
        return 1
    try:
        now = instant(SystemClock().now())
        if getattr(args, "supersede_sequence", None):
            seq_id = getattr(args, "supersede_sequence", None)
            from autobot import Database
            authority_db_path, _ = _data_paths(args)
            db = Database(str(authority_db_path))
            cur = db.conn.cursor()
            row = cur.execute(
                "SELECT state FROM sequences WHERE sequence_id = ?",
                (seq_id,)).fetchone()
            if row is None:
                print("no sequence %r" % seq_id, file=sys.stderr)
                return 1
            state = row[0] if isinstance(row, tuple) else row["state"]
            if state == "SUPERSEDED":
                print("already SUPERSEDED: %s" % seq_id)
            elif state != "HALTED":
                print("sequence %s is %s, not HALTED — only HALTED"
                      " sequences can be superseded" % (seq_id, state),
                      file=sys.stderr)
                return 1
            else:
                cur.execute(
                    "UPDATE sequences SET state = 'SUPERSEDED',"
                    " updated_utc = ? WHERE sequence_id = ?"
                    " AND state = 'HALTED'",
                    (now, seq_id))
                if cur.rowcount == 1:
                    db.conn.commit()
                    print("superseded: %s (was HALTED, work completed"
                          " by replacement)" % seq_id)
                else:
                    print("no change (race?)", file=sys.stderr)
                    return 1
            # Also resolve any WAITING proposal for this sequence
            plan.conn.execute(
                "UPDATE proposals SET status = 'CLOSED'"
                " WHERE class = 'WAIT_FOR_AUTHORITY'"
                " AND status = 'WAITING'"
                " AND body LIKE ?",
                ("%%%s%%" % seq_id,))
            plan.conn.commit()
            resolved = plan.conn.total_changes
            if resolved:
                print("resolved WAIT_FOR_AUTHORITY proposal(s)")
            db.close()
        if getattr(args, "standing", False):
            # DEC-32: you author the standing engineering objective once;
            # problems the organization's runs hit that need engineering
            # are fixed under it, within limits renewed at each driver
            # start (DEC-40).
            from .problems import (
                ensure_standing_objective,
                record_standing_scope,
                standing_scope_record,
            )
            objective_id, created = ensure_standing_objective(plan, now)
            print("%s: %s" % ("standing engineering objective authored"
                              if created else
                              "standing engineering objective already set",
                              objective_id))
            limits = plan.budget_limits(objective_id)
            print("  limits now: %s (renewed at each driver start)" % ", ".join(
                "%s=%d" % (key, limits[key]) for key in sorted(limits)))
            # Work order 5, section 9: the objective is bound to Autobot's
            # own repository by a recorded scope: the repository its fixes
            # publish to (by its root commits), the canonical ref, what it
            # receives, its budget, review, fulfillment and deployment.
            authority = _load_seed_config(
                args.root or _project_root()).get("authority", {})
            repo = getattr(args, "standing_repo", None) or \
                authority.get("repo_path")
            if repo:
                scope = standing_scope_record(
                    repo, repository_id=authority.get("repository_id",
                                                      "autobot"))
                if not scope["repository"]["root_commits"]:
                    print("  no scope recorded: %s has no history at %s"
                          % (repo, scope["repository"]["canonical_ref"]),
                          file=sys.stderr)
                    return 1
                digest = record_standing_scope(plan, scope, now)
                print("  scope: repository %s (root %s), canonical ref %s,"
                      " rule %s" % (
                          repo, ", ".join(
                              c[:12] for c in
                              scope["repository"]["root_commits"]),
                          scope["repository"]["canonical_ref"],
                          scope["admission"]["rule"]))
                print("  scope sha256: %s" % digest)
            else:
                print("  no scope recorded: no repository to bind (give"
                      " --standing-repo, or [authority] repo_path)")
        if getattr(args, "close", None):
            row = plan.objective(getattr(args, "close", None))
            if row is None:
                print("no objective %r" % getattr(args, "close", None), file=sys.stderr)
                return 1
            lease = plan.conn.execute(
                "SELECT holder, expires_utc FROM driver_lease").fetchone()
            if lease is not None and lease["expires_utc"] > now:
                print("a driver (%s) holds the reasoning lease until %s;"
                      " close the objective when it is not running"
                      % (lease["holder"], lease["expires_utc"]),
                      file=sys.stderr)
                return 1
            from .closure import can_complete_objective
            eligible, reason = can_complete_objective(plan, ro, getattr(args, "close", None))
            if not eligible and not getattr(args, "force", False):
                print("refused: %s (use --force to override)"
                      % reason, file=sys.stderr)
                return 1
            if not eligible and getattr(args, "force", False):
                print("warning: closing with unmet obligations"
                      " (operator override: %s)" % reason,
                      file=sys.stderr)
            if row["status"] == "ACTIVE":
                plan.complete_objective(getattr(args, "close", None), now)
                print("closed: %s" % getattr(args, "close", None))
                # DEC-28: the completion names the sequences its units
                # replaced that the ledger still holds (OPEN-12 closes
                # them), and DEC-27 the units its runs gave up.
                from .outcomes import left_in_ledger, retired_units
                for run in plan.conn.execute(
                        "SELECT orchestration_id FROM orchestration_runs"
                        " WHERE objective_id = ? ORDER BY created_utc",
                        (getattr(args, "close", None),)).fetchall():
                    run_id = run["orchestration_id"]
                    for unit in retired_units(plan, run_id):
                        print("  retired: %s (%s)" % (unit["node_key"],
                                                      unit["reason"]))
                    for left in left_in_ledger(
                            plan, ro, plan.orchestration_nodes(run_id)):
                        print("  left in the ledger: %s %s (%s, binding %s)"
                              % (left["node_key"], left["sequence_id"],
                                 left["state"], left["binding"]))
            else:
                print("already %s: %s" % (row["status"], getattr(args, "close", None)))
        for row in plan.conn.execute(
                "SELECT objective_id, status, authored_by, created_utc,"
                " completed_utc, text FROM objectives ORDER BY"
                " created_utc, rowid").fetchall():
            print("%-8s %s  (by %s, %s%s)" % (
                row["status"], row["objective_id"], row["authored_by"],
                row["created_utc"],
                ", completed %s" % row["completed_utc"]
                if row["completed_utc"] else ""))
            print("         %s" % row["text"][:160])
    finally:
        ro.close()
        plan.close()
    return 0


def _steward_once(args):
    """DEC-22, on your word outside a run: the stewardship pass a driver
    runs at each end state. The Engineer decides retention for the
    undecided qualifying work of orchestrated units; nothing is decided by
    rule. Run it when no driver is running (it takes the driver lease)."""
    try:
        rt = AuthorityRuntime.bootstrap(project_root=getattr(args, "root",
                                                             None))
    except ConfigError as exc:
        print("bootstrap FAILED: %s" % exc, file=sys.stderr)
        return 1
    try:
        try:
            policy = rt.engineer_policy()
        except ConfigError as exc:
            print("cannot start the Engineer: %s" % exc, file=sys.stderr)
            return 1
        results = rt._ensure_driver(policy).steward()
        if not results:
            print("taskforce stewardship: no undecided candidates from"
                  " orchestrated work")
        for line in _stewardship_lines(results):
            print(line)
    finally:
        rt.close()
    return 0


def _terminal_lines(rows, ro=None):
    """The CODEAPI terminal ledger (DEC-43), one line per terminal."""
    from . import terminals
    if not rows:
        return ["CODEAPI terminals: none recorded yet. Sessions report the"
                " terminal they used; taskforce --adopt-terminal PORT:ID adds"
                " one you name."]
    lines = ["CODEAPI terminals (%d):" % len(rows)]
    for row in rows:
        if row["retired_utc"]:
            state = "retired %s: %s" % (row["retired_utc"],
                                        row["retired_reason"] or "-")
        elif row["holder_attempt"] and terminals._live(
                ro, row["holder_attempt"]):
            state = "lent to attempt %s" % row["holder_attempt"]
        else:
            state = "free"
        lines.append("  %s on port %d: %s; last reported %s by %s" % (
            row["terminal_id"], row["port"], state,
            row["last_reported_utc"], row["last_reported_by"] or "-"))
    return lines


def _terminals_cmd(args, adopt):
    """DEC-43: list the terminals the Taskforce lends, after adopting any
    you name as PORT:ID. Adopting writes only the plan store's ledger; it
    sends nothing to CODEAPI."""
    from autobot import SystemClock, instant
    from . import terminals
    try:
        plan, ro = _open_read_only(args)
    except ConfigError as exc:
        print("cannot read state: %s" % exc, file=sys.stderr)
        return 1
    try:
        now = instant(SystemClock().now())
        for item in adopt:
            port, _, terminal_id = str(item).partition(":")
            try:
                terminals.adopt(plan, port, terminal_id.strip(), now)
            except terminals.TerminalError as exc:
                print("adopt %s: %s" % (item, exc), file=sys.stderr)
                return 2
            print("adopted %s on port %s" % (terminal_id.strip(), port))
        for line in _terminal_lines(terminals.ledger(plan), ro):
            print(line)
    finally:
        plan.close()
        ro.close()
    return 0


def _regression_record(log_path, baseline_path=None, command=None):
    """What a pytest log says: its summary counts and failed test ids, and
    which failures the baseline does not name."""
    import re
    if not log_path:
        return {"status": "not provided"}
    with open(log_path, "rb") as handle:
        raw = handle.read()
    text = raw.decode("utf-8", "replace")
    failed = sorted(set(re.findall(r"^FAILED (\S+)", text, re.M)))
    summary = re.findall(r"=*\s*((?:\d+ \w+(?:, )?)+) in [\d.]+s", text)
    counts = {}
    for part in (summary[-1] if summary else "").split(", "):
        bits = part.split()
        if len(bits) == 2 and bits[0].isdigit():
            counts[bits[1]] = int(bits[0])
    out = {"command": command, "log": os.path.basename(log_path),
           "log_sha256": hashlib.sha256(raw).hexdigest(),
           "counts": counts, "failed": failed}
    if baseline_path:
        with open(baseline_path, "r", encoding="utf-8") as handle:
            known = {line.strip() for line in handle if line.strip()}
        out["baseline"] = sorted(known)
        out["new_failures"] = [f for f in failed if f not in known]
        out["exit_status"] = "known" if not out["new_failures"] else 1
    else:
        out["exit_status"] = 0 if not failed and counts else 1
    return out


def _source_state(root):
    from . import deployment
    try:
        commit = deployment.revision(root)
        code, tree, _err = deployment._git(root, ["rev-parse", "HEAD^{tree}"])
        return {"commit": commit, "tree": tree if code == 0 else None,
                "clean": bool(deployment.clean(root))}
    except Exception as exc:
        return {"error": str(exc)[:200]}


def cmd_verify(args):
    """B22: one stewardship trigger's proof package. Live state is read
    through read-only connections; the replay runs on a copy in a scratch
    directory; the independent oracle (verification/stewardship_oracle.py)
    checks the facts and the adversarial matrix; the manifest is last."""
    import importlib.util
    import sqlite3
    import tempfile
    from .proof import replay as proof_replay
    from .proof import stewardship as proof
    authority_db, intelligence_db = _data_paths(args)
    plan_ro = sqlite3.connect("file:%s?mode=ro" % str(intelligence_db)
                              .replace("\\", "/"), uri=True)
    plan_ro.row_factory = sqlite3.Row
    ro = readonly_view(authority_db)
    try:
        if args.list or not args.trigger_id:
            rows = plan_ro.execute(
                "SELECT trigger_id, trigger_kind, status, origin,"
                " created_utc, affected_pairs FROM stewardship_triggers"
                " ORDER BY created_utc, rowid").fetchall()
            print("stewardship triggers (%d):" % len(rows))
            for row in rows:
                print("  %s %s %s (%s) %s %s" % tuple(row))
            return 0
        store = _evidence_store(args)
        root = args.root or _project_root()
        docs = proof.collect(plan_ro, ro, store, args.trigger_id,
                             source=_source_state(root))
        with tempfile.TemporaryDirectory() as scratch:
            docs["replay_proof.json"] = proof_replay.replay(
                str(intelligence_db), ro, store, args.trigger_id, scratch)
        spec = importlib.util.spec_from_file_location(
            "stewardship_oracle", os.path.join(
                str(root), "verification", "stewardship_oracle.py"))
        oracle = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(oracle)
        regression = _regression_record(args.regression_log,
                                        args.regression_baseline,
                                        args.regression_command)
        docs["regression.json"] = regression
        verdict = oracle.verify(docs)
        matrix = oracle.run_matrix(docs)
        output = args.output or os.path.join(
            str(root), ".verification", "stewardship-trigger",
            args.trigger_id.split(":", 1)[-1][:16])
        manifest = proof.write_package(
            docs, output, extras={"adversarial_matrix.json": matrix},
            oracle=verdict)
        on_disk = oracle.verify_manifest(output)
        with open(os.path.join(output, "manifest.sha256"), "r",
                  encoding="utf-8") as handle:
            sealed = handle.read().split()[0]
        print("package: %s" % output)
        print("trigger: %s" % manifest["trigger_id"])
        print("oracle: %s%s" % (verdict["result"], "" if not verdict[
            "failures"] else " (%s)" % ", ".join(sorted(
                {f["code"] for f in verdict["failures"]}))))
        print("adversarial matrix: %s (%d faults)" % (matrix["result"],
                                                      len(matrix["rows"])))
        print("replay: %s" % docs["replay_proof.json"].get("result"))
        print("manifest: %s, %s" % (sealed, "verified" if not on_disk
                                    else "MISMATCH"))
        recon = json.loads(open(os.path.join(output, "reconciliation.json"),
                                encoding="utf-8").read())
        for claim in recon["claims"]:
            print("  %s %s" % (claim["id"], claim["status"]))
        return 0 if verdict["result"] == "PASS" and not on_disk and \
            matrix["result"] == "PASS" else 1
    finally:
        plan_ro.close()
        ro.close()


def cmd_research(args):
    """Work order 7: what was researched before, read only (phase 19):
    each question with its newest view's states, the streams that agreed,
    what was contested and which external sources to refresh. With
    --packet, one ReviewPacket whole (phase 16's drill-down)."""
    from . import research_fabric as rf
    try:
        plan, ro = _open_read_only(args)
    except ConfigError as exc:
        print("cannot read state: %s" % exc, file=sys.stderr)
        return 1
    try:
        if args.packet:
            rows = rf._rows(plan, "SELECT * FROM review_packets WHERE"
                                  " packet_id = ?", (args.packet,))
            if not rows:
                print("no packet %s" % args.packet, file=sys.stderr)
                return 1
            out = {k: (rf._loads(v, v) if k in ("payload", "grounding",
                                                "telemetry") else v)
                   for k, v in rows[0].items()}
            print(json.dumps(out, indent=1, sort_keys=True, default=str))
            return 0
        past = rf.history(plan, objective_id=args.objective)
        if args.json:
            print(json.dumps(past, indent=1, sort_keys=True, default=str))
            return 0
        for entry in past:
            print("%s  %s  %s" % (entry["question_id"], entry["asked_utc"],
                                  entry["objective_id"]))
            print("  %s" % entry["question"])
            print("  view %s; %s; contested: %s; refresh: %s; read by: %s"
                  % (entry["view_id"] or "none", ", ".join(
                      "%s %d" % kv for kv in sorted(entry["states"].items())
                      if kv[1]) or "no states", ", ".join(
                      entry["contested"]) or "none", ", ".join(
                      entry["refresh"]) or "none", ", ".join(
                      entry["consumed_by"]) or "nobody"))
        if not past:
            print("no research questions")
        return 0
    finally:
        ro.close()
        plan.close()


def cmd_taskforce(args):
    """The engineering-organization state report. With --steward, the
    Engineer first decides retention for orchestrated work (DEC-22), as a
    driver does at its end state. With --terminals (or --adopt-terminal),
    the CODEAPI terminal ledger the Taskforce lends from (DEC-43)."""
    adopt = getattr(args, "adopt_terminal", None) or []
    if adopt or getattr(args, "terminals", False):
        return _terminals_cmd(args, adopt)
    if getattr(args, "steward", False):
        code = _steward_once(args)
        if code:
            return code
    try:
        plan, ro = _open_read_only(args)
    except ConfigError as exc:
        print("cannot read state: %s" % exc, file=sys.stderr)
        return 1
    try:
        if getattr(args, "seat", None):
            # PROP-47 (DEC-57): a seat's record, read only. Nothing is sent
            # to a seat, and its record never reaches a session (I-45).
            from .workforce import seat_record, seat_record_lines
            record = seat_record(plan, args.seat)
            if record is None:
                print("no seat %s" % args.seat, file=sys.stderr)
                return 1
            if args.json:
                print(json.dumps(record, indent=1, sort_keys=True,
                                 default=str))
            else:
                for line in seat_record_lines(record):
                    print(line)
            return 0
        report = query.taskforce_report(plan, ro)
        if args.json:
            print(json.dumps(report, indent=1, sort_keys=True,
                             default=str))
            return 0
        for line in _taskforce_lines(report):
            print(line)
        print("members:")
        for member in report["members"]:
            print("  %s  specialist %s (%s)  %s  joined %s by %s"
                  % (member["membership_id"], member["specialist_id"],
                     member["handle"], member["status"], member["joined"],
                     member["joined_by_decision"]))
        print("outside specialists (no retained seat for what they"
              " offer):")
        for specialist in report["outside_specialists"]:
            print("  %s (%s)%s: %s" % (
                specialist["specialist_id"], specialist["handle"],
                " [member through another seat]"
                if specialist["is_member"] else "",
                ", ".join("%s:%s [%d qualifying]"
                          % (o["capability"], o["role"], o["qualifying"])
                          for o in specialist["offers"])))
        print("why each retained member holds its seat:")
        for entry in report["why_retained"]:
            print("  seat %s (%s/%s, specialist %s): %s"
                  % (entry["seat_id"], entry["capability"], entry["role"],
                     entry["specialist_id"], entry["status"]))
            for decision in entry["decisions"]:
                print("    %s by %s at %s: %s"
                      % (decision["kind"], decision["decided_by"],
                         decision["decided_utc"], decision["rationale"]))
                for demo in decision["demonstrations"]:
                    print("      demonstration %s: %s on %s, sequence %s,"
                          " %d verification receipts"
                          % (demo["demonstration_id"][:20],
                             demo["outcome"], demo["environment"],
                             demo["sequence_id"],
                             len(demo["verification_refs"])))
        print("assignment history:")
        for entry in report["assignment_history"]:
            print("  %s  seq %s  attempt %s  %s (decided by %s)"
                  "  specialist %s  standing %s  -> %s"
                  % (entry["assignment_id"], entry["sequence_id"],
                     entry["attempt_ordinal"], entry["selection_path"],
                     entry["decided_by"], entry["specialist_id"],
                     entry["standing_at_assignment"],
                     entry["outcome"] or entry["status"]))
        print("projects and their teams:")
        for line in _project_lines(query.projects_report(
                plan, ro, _evidence_store(args))):
            print("  " + line)
    finally:
        ro.close()
        plan.close()
    return 0


def cmd_coordinator_report(args):
    """The Coordinator: every admission decision and its elevation mode."""
    try:
        plan, ro = _open_read_only(args)
    except ConfigError as exc:
        print("cannot read state: %s" % exc, file=sys.stderr)
        return 1
    try:
        rows = plan.conn.execute(
            "SELECT d.decision_id, d.objective_id, d.policy_id,"
            " d.elevation_mode, d.features, d.route, d.created_utc,"
            " o.text AS objective_text, o.status AS objective_status"
            " FROM coordinator_decisions d"
            " LEFT JOIN objectives o ON o.objective_id = d.objective_id"
            " ORDER BY d.created_utc").fetchall()
        # OBJECTIVE_REALIZATION_BOUND: each decision's declared realization
        # and admission findings, and every objective the Coordinator holds.
        from . import realization as realization_lib
        findings = {}
        for f in realization_lib.admission_findings(plan):
            findings.setdefault(f["objective_id"], []).append(
                {"kind": f["kind"], "consequence": f["consequence"],
                 "decision_id": f["decision_id"],
                 "statement": f["statement"]})
        declared = {}
        try:
            for o in plan.conn.execute(
                    "SELECT objective_id, realization FROM objectives"):
                declared[o["objective_id"]] = o["realization"]
        except Exception:
            pass
        held = sorted(realization_lib.held_objectives(plan))
        if args.json:
            out = []
            for r in rows:
                entry = dict(r)
                entry["realization"] = declared.get(r["objective_id"])
                entry["admission_findings"] = findings.get(
                    r["objective_id"], [])
                out.append(entry)
            for objective_id in held:
                out.append({"decision_id": None, "objective_id": objective_id,
                            "held": True,
                            "realization": declared.get(objective_id),
                            "admission_findings": findings.get(
                                objective_id, [])})
            print(json.dumps(out, indent=1, sort_keys=True, default=str))
            return 0
        for objective_id in held:
            print("held: %s (%s)" % (objective_id, "; ".join(
                f["kind"] for f in findings.get(objective_id, []))))
        if not rows:
            print("no coordinator decisions recorded")
            return 0

        # Summary
        modes = {}
        policies = {}
        routes = {}
        for r in rows:
            modes[r["elevation_mode"]] = modes.get(
                r["elevation_mode"], 0) + 1
            policies[r["policy_id"]] = policies.get(
                r["policy_id"], 0) + 1
            if r["route"]:
                routes[r["route"]] = routes.get(r["route"], 0) + 1
        print("Coordinator: %d admission decision(s)" % len(rows))
        print("  by elevation:  %s" % "  ".join(
            "%s=%d" % (k, v) for k, v in sorted(modes.items())))
        print("  by policy:     %s" % "  ".join(
            "%s=%d" % (k, v) for k, v in sorted(policies.items())))
        if routes:
            print("  by route:      %s" % "  ".join(
                "%s=%d" % (k, v) for k, v in sorted(routes.items())))
        print()

        # Each decision
        print("decisions:")
        for r in rows:
            features = json.loads(r["features"]) if r["features"] else {}
            feature_parts = []
            for k, v in sorted(features.items()):
                feature_parts.append("%s=%s" % (k, v))
            feature_str = ("  [%s]" % ", ".join(feature_parts)
                           if feature_parts else "")
            obj_status = (" [%s]" % r["objective_status"]
                          if r["objective_status"] else "")
            print("  %s" % r["decision_id"])
            print("    elevation:  %s" % r["elevation_mode"])
            print("    objective:  %s%s" % (r["objective_id"],
                                            obj_status))
            print("    policy:     %s" % r["policy_id"])
            if declared.get(r["objective_id"]):
                print("    declared:   %s" % declared[r["objective_id"]])
            for f in findings.get(r["objective_id"], []):
                print("    finding:    %s (%s)" % (f["kind"],
                                                  f["consequence"]))
            print("    created:    %s" % r["created_utc"])
            if r["route"]:
                print("    route:      %s" % r["route"])
            if feature_str:
                print("    features:   %s" % feature_str.strip())
            if r["objective_text"]:
                print("    text:       %s" % r["objective_text"])
            print()
    finally:
        ro.close()
        plan.close()
    return 0


def cmd_orchestrator_report(args):
    """The Orchestrator: runs, nodes (the DAG), edges, and reasoning."""
    try:
        plan, ro = _open_read_only(args)
    except ConfigError as exc:
        print("cannot read state: %s" % exc, file=sys.stderr)
        return 1
    try:
        runs = plan.conn.execute(
            "SELECT r.orchestration_id, r.objective_id, r.mode,"
            " r.status, r.created_utc, r.completed_utc,"
            " r.completion_policy, r.created_by,"
            " o.text AS objective_text, o.status AS objective_status"
            " FROM orchestration_runs r"
            " LEFT JOIN objectives o ON o.objective_id = r.objective_id"
            " ORDER BY r.created_utc").fetchall()
        if args.json:
            result = []
            for run in runs:
                run_id = run["orchestration_id"]
                nodes = [dict(n) for n in plan.conn.execute(
                    "SELECT * FROM orchestration_nodes"
                    " WHERE orchestration_id = ?"
                    " ORDER BY created_utc", (run_id,)).fetchall()]
                edges = [dict(e) for e in plan.conn.execute(
                    "SELECT * FROM orchestration_edges"
                    " WHERE orchestration_id = ?"
                    " ORDER BY rowid", (run_id,)).fetchall()]
                auth_bindings = [dict(b) for b in plan.conn.execute(
                    "SELECT * FROM orchestration_authority_bindings b"
                    " JOIN orchestration_nodes n ON n.node_id = b.node_id"
                    " WHERE n.orchestration_id = ?"
                    " ORDER BY b.bound_utc", (run_id,)).fetchall()]
                eng_bindings = [dict(b) for b in plan.conn.execute(
                    "SELECT * FROM orchestration_engineering_bindings"
                    " WHERE orchestration_id = ?"
                    " ORDER BY created_utc", (run_id,)).fetchall()]
                proj_bindings = [dict(b) for b in plan.conn.execute(
                    "SELECT pb.*, n.node_key"
                    " FROM orchestration_project_bindings pb"
                    " JOIN orchestration_nodes n"
                    "   ON n.node_id = pb.node_id"
                    " WHERE n.orchestration_id = ?",
                    (run_id,)).fetchall()]
                outputs = [dict(o) for o in plan.conn.execute(
                    "SELECT o.*, n.node_key"
                    " FROM orchestration_node_outputs o"
                    " JOIN orchestration_nodes n"
                    "   ON n.node_id = o.node_id"
                    " WHERE n.orchestration_id = ?",
                    (run_id,)).fetchall()]
                result.append({
                    **dict(run), "nodes": nodes, "edges": edges,
                    "authority_bindings": auth_bindings,
                    "engineering_bindings": eng_bindings,
                    "project_bindings": proj_bindings,
                    "outputs": outputs})
            reasoning = [dict(rr) for rr in plan.conn.execute(
                "SELECT * FROM orchestration_reasoning"
                " ORDER BY orchestration_cycle_id").fetchall()]
            result = {"runs": result,
                      "reasoning": reasoning}
            print(json.dumps(result, indent=1, sort_keys=True,
                             default=str))
            return 0

        if not runs:
            print("no orchestration runs recorded")
            return 0

        # Global summary
        reasoning_rows = plan.conn.execute(
            "SELECT orchestration_cycle_id, policy_id, recorded_utc"
            " FROM orchestration_reasoning"
            " ORDER BY orchestration_cycle_id").fetchall()
        run_states = {}
        total_nodes = 0
        for run in runs:
            run_states[run["status"]] = run_states.get(
                run["status"], 0) + 1
        print("Orchestrator: %d run(s) (%s), %d reasoning cycle(s)"
              % (len(runs),
                 "  ".join("%s=%d" % (k, v)
                           for k, v in sorted(run_states.items())),
                 len(reasoning_rows)))
        print()

        for run in runs:
            run_id = run["orchestration_id"]
            nodes = plan.conn.execute(
                "SELECT node_id, node_key, title, description, status,"
                " realization_kind, capability, work_profile,"
                " organizational_role, resource_scope,"
                " execution_profile, completion_policy,"
                " created_by_decision, created_utc, completed_utc"
                " FROM orchestration_nodes"
                " WHERE orchestration_id = ?"
                " ORDER BY created_utc", (run_id,)).fetchall()
            edges = plan.conn.execute(
                "SELECT e.source_node_id, e.target_node_id,"
                " e.dependency_kind, e.status, e.released_utc,"
                " e.authority_edge_kind, e.required_acceptance,"
                " s.node_key AS source_key, t.node_key AS target_key"
                " FROM orchestration_edges e"
                " JOIN orchestration_nodes s"
                "   ON s.node_id = e.source_node_id"
                " JOIN orchestration_nodes t"
                "   ON t.node_id = e.target_node_id"
                " WHERE e.orchestration_id = ?", (run_id,)).fetchall()
            auth_bindings = plan.conn.execute(
                "SELECT b.binding_id, b.node_id, b.sequence_id,"
                " b.status, b.proposal_id, b.contract_digest,"
                " b.record_hash, b.bound_utc, b.binding_ordinal,"
                " n.node_key"
                " FROM orchestration_authority_bindings b"
                " JOIN orchestration_nodes n ON n.node_id = b.node_id"
                " WHERE n.orchestration_id = ?"
                " ORDER BY b.bound_utc", (run_id,)).fetchall()
            eng_bindings = plan.conn.execute(
                "SELECT eb.engineering_request_id, eb.node_id,"
                " eb.question, eb.created_utc, eb.adopted_utc,"
                " eb.engineering_decision_id, n.node_key"
                " FROM orchestration_engineering_bindings eb"
                " JOIN orchestration_nodes n ON n.node_id = eb.node_id"
                " WHERE eb.orchestration_id = ?"
                " ORDER BY eb.created_utc", (run_id,)).fetchall()
            proj_bindings = plan.conn.execute(
                "SELECT pb.node_id, pb.project_id,"
                " pb.project_workstream_id, pb.bound_utc,"
                " pb.binding_reason, n.node_key"
                " FROM orchestration_project_bindings pb"
                " JOIN orchestration_nodes n ON n.node_id = pb.node_id"
                " WHERE n.orchestration_id = ?", (run_id,)).fetchall()
            outputs = plan.conn.execute(
                "SELECT o.output_id, o.node_id, o.output_kind,"
                " o.content_sha256, o.accepted_utc,"
                " o.sequence_id AS out_seq, n.node_key"
                " FROM orchestration_node_outputs o"
                " JOIN orchestration_nodes n ON n.node_id = o.node_id"
                " WHERE n.orchestration_id = ?"
                " ORDER BY o.accepted_utc", (run_id,)).fetchall()

            node_states = {}
            for n in nodes:
                node_states[n["status"]] = node_states.get(
                    n["status"], 0) + 1
            state_str = "  ".join(
                "%s=%d" % (k, v)
                for k, v in sorted(node_states.items()))
            total_nodes += len(nodes)

            obj_status = (" [%s]" % run["objective_status"]
                          if run["objective_status"] else "")
            print("=" * 72)
            print("Orchestration run: %s" % run_id)
            print("  status:            %s" % run["status"])
            print("  mode:              %s" % run["mode"])
            print("  objective:         %s%s"
                  % (run["objective_id"], obj_status))
            if run["objective_text"]:
                print("  objective text:    %s" % run["objective_text"])
            print("  created:           %s  by %s"
                  % (run["created_utc"], run["created_by"]))
            if run["completed_utc"]:
                print("  completed:         %s" % run["completed_utc"])
            if run["completion_policy"]:
                print("  completion policy: %s" % run["completion_policy"])
            print("  nodes:             %d (%s)" % (len(nodes), state_str))
            print("  edges:             %d" % len(edges))
            print("  authority bindings: %d" % len(auth_bindings))
            print("  engineering bindings: %d" % len(eng_bindings))
            print("  project bindings:  %d" % len(proj_bindings))
            print("  outputs:           %d" % len(outputs))
            print()

            # Nodes
            print("  nodes:")
            for n in nodes:
                node_bindings = [b for b in auth_bindings
                                 if b["node_id"] == n["node_id"]]
                print("    %s" % n["node_key"])
                print("      status:       %s" % n["status"])
                print("      kind:         %s"
                      % (n["realization_kind"] or "-"))
                print("      capability:   %s" % (n["capability"] or "-"))
                print("      work_profile: %s"
                      % (n["work_profile"] or "-"))
                if n["organizational_role"]:
                    print("      org_role:     %s"
                          % n["organizational_role"])
                if n["resource_scope"]:
                    print("      scope:        %s" % n["resource_scope"])
                if n["execution_profile"]:
                    print("      exec_profile: %s"
                          % n["execution_profile"])
                print("      created:      %s" % n["created_utc"])
                if n["completed_utc"]:
                    print("      completed:    %s" % n["completed_utc"])
                if n["created_by_decision"]:
                    print("      decision:     %s"
                          % n["created_by_decision"])
                if n["title"]:
                    print("      title:        %s" % n["title"])
                if n["description"]:
                    print("      description:  %s"
                          % n["description"][:200])
                for b in node_bindings:
                    print("      authority:    seq=%s  [%s]  ordinal=%d"
                          % (b["sequence_id"] or "-", b["status"],
                             b["binding_ordinal"]))
                    if b["contract_digest"]:
                        print("                    contract=%s"
                              % b["contract_digest"])
                print()

            # Edges
            if edges:
                print("  edges (DAG):")
                for e in edges:
                    released = ""
                    if e["released_utc"]:
                        released = "  released=%s" % e["released_utc"][:19]
                    auth_kind = ""
                    if e["authority_edge_kind"]:
                        auth_kind = ("  auth=%s"
                                     % e["authority_edge_kind"])
                    print("    %s -> %s" % (e["source_key"],
                                            e["target_key"]))
                    print("      %s [%s]  required_acceptance=%s%s%s"
                          % (e["dependency_kind"], e["status"],
                             e["required_acceptance"],
                             released, auth_kind))
                print()

            # Engineering bindings
            if eng_bindings:
                print("  engineering bindings:")
                for eb in eng_bindings:
                    print("    %s -> node %s"
                          % (eb["engineering_request_id"],
                             eb["node_key"]))
                    print("      question: %s"
                          % (eb["question"] or "-")[:200])
                    print("      created:  %s" % eb["created_utc"])
                    if eb["adopted_utc"]:
                        print("      adopted:  %s" % eb["adopted_utc"])
                    if eb["engineering_decision_id"]:
                        print("      decision: %s"
                              % eb["engineering_decision_id"])
                print()

            # Project bindings
            if proj_bindings:
                print("  project bindings:")
                for pb in proj_bindings:
                    print("    node %s -> project %s"
                          % (pb["node_key"], pb["project_id"]))
                    if pb["project_workstream_id"]:
                        print("      workstream: %s"
                              % pb["project_workstream_id"])
                    if pb["binding_reason"]:
                        print("      reason:     %s"
                              % pb["binding_reason"])
                print()

            # Outputs
            if outputs:
                print("  outputs:")
                for o in outputs:
                    print("    %s  node=%s  kind=%s  %s"
                          % (o["output_id"], o["node_key"],
                             o["output_kind"],
                             o["accepted_utc"] or "-"))
                    if o["content_sha256"]:
                        print("      sha256=%s" % o["content_sha256"])
                    if o["out_seq"]:
                        print("      sequence=%s" % o["out_seq"])
                print()

        # Reasoning cycles
        print("=" * 72)
        print("reasoning cycles: %d" % len(reasoning_rows))
        if reasoning_rows:
            for rr in reasoning_rows:
                print("  cycle %d  policy=%s  %s"
                      % (rr["orchestration_cycle_id"],
                         rr["policy_id"],
                         rr["recorded_utc"]))
    finally:
        ro.close()
        plan.close()
    return 0


def cmd_engineer_report(args):
    """The Engineer: cycles, reasoning records, proposals, and budgets."""
    try:
        plan, ro = _open_read_only(args)
    except ConfigError as exc:
        print("cannot read state: %s" % exc, file=sys.stderr)
        return 1
    try:
        cycles = plan.conn.execute(
            "SELECT c.cycle_id, c.started_utc, c.status,"
            " c.snapshot_entries, c.closed_utc, c.note"
            " FROM cycles c ORDER BY c.cycle_id").fetchall()
        proposals = plan.conn.execute(
            "SELECT p.proposal_id, p.cycle_id, p.class, p.status,"
            " p.objective_id, p.sequence_id, p.body, p.rationale,"
            " p.contract_digest, p.task_contract_id,"
            " p.created_utc, p.decided_utc, p.note"
            " FROM proposals p ORDER BY p.created_utc").fetchall()
        reasoning = plan.conn.execute(
            "SELECT r.cycle_id, r.policy_id, r.recorded_utc,"
            " r.proposals"
            " FROM cycle_reasoning r"
            " ORDER BY r.cycle_id").fetchall()
        objectives = plan.conn.execute(
            "SELECT objective_id, status, text, authored_by,"
            " created_utc, completed_utc FROM objectives"
            " ORDER BY created_utc").fetchall()
        budgets = plan.conn.execute(
            "SELECT * FROM objective_budgets"
            " ORDER BY set_utc").fetchall()
        findings_rows = plan.conn.execute(
            "SELECT finding_id, sequence_id, role, finding_class,"
            " affected_component, significance, confidence,"
            " admitted_utc, consumed_in_cycle"
            " FROM findings ORDER BY admitted_utc").fetchall()
        events = plan.conn.execute(
            "SELECT journal_seq, event_kind, subject_id, rule,"
            " recorded_utc, consumed_in_cycle"
            " FROM planning_events"
            " ORDER BY journal_seq DESC LIMIT 20").fetchall()
        projects = plan.conn.execute(
            "SELECT project_id, objective_id, title, status,"
            " opened_by, opened_utc, closed_utc"
            " FROM projects ORDER BY opened_utc").fetchall()
        lease = plan.conn.execute(
            "SELECT * FROM driver_lease").fetchone()

        if args.json:
            result = {
                "cycles": [dict(c) for c in cycles],
                "proposals": [dict(p) for p in proposals],
                "reasoning_records": [dict(r) for r in reasoning],
                "objectives": [dict(o) for o in objectives],
                "budgets": [dict(b) for b in budgets],
                "findings": [dict(f) for f in findings_rows],
                "projects": [dict(p) for p in projects],
                "recent_events": [dict(e) for e in events],
                "lease": dict(lease) if lease else None,
            }
            print(json.dumps(result, indent=1, sort_keys=True,
                             default=str))
            return 0

        # Header
        cycle_states = {}
        for c in cycles:
            cycle_states[c["status"]] = cycle_states.get(
                c["status"], 0) + 1
        print("Engineer: %d cycle(s) (%s), %d reasoning record(s),"
              " %d proposal(s), %d finding(s)"
              % (len(cycles),
                 "  ".join("%s=%d" % (k, v)
                           for k, v in sorted(cycle_states.items()))
                 if cycle_states else "none",
                 len(reasoning), len(proposals),
                 len(findings_rows)))
        print()

        # Driver lease
        if lease:
            print("driver lease:")
            print("  holder:   %s" % lease["holder"])
            print("  acquired: %s" % lease["acquired_utc"])
            print("  expires:  %s" % lease["expires_utc"])
            print()

        # Objectives
        print("objectives: %d" % len(objectives))
        for o in objectives:
            print("  %s  [%s]  by %s  %s"
                  % (o["objective_id"], o["status"],
                     o["authored_by"], o["created_utc"]))
            if o["completed_utc"]:
                print("    completed: %s" % o["completed_utc"])
            print("    %s" % o["text"])
        print()

        # Projects
        if projects:
            print("projects: %d" % len(projects))
            for p in projects:
                print("  %s  [%s]  obj=%s  opened=%s  by=%s"
                      % (p["project_id"], p["status"],
                         p["objective_id"], p["opened_utc"],
                         p["opened_by"]))
                if p["closed_utc"]:
                    print("    closed: %s" % p["closed_utc"])
                print("    %s" % p["title"])
            print()

        # Proposal breakdown by class and status
        by_class = {}
        by_status = {}
        for p in proposals:
            by_class[p["class"]] = by_class.get(p["class"], 0) + 1
            by_status[p["status"]] = by_status.get(p["status"], 0) + 1
        if by_class:
            print("proposals by class:")
            for cls, count in sorted(by_class.items()):
                print("  %-30s %d" % (cls, count))
            print()
            print("proposals by status:")
            for st, count in sorted(by_status.items()):
                print("  %-30s %d" % (st, count))
            print()

        # Budgets with usage
        if budgets:
            print("budgets:")
            for b in budgets:
                usage = plan.budget_usage(b["objective_id"])
                print("  %s" % b["objective_id"])
                print("    contracts:  %d / %d used"
                      % (usage.get("contracts", 0), b["max_contracts"]))
                print("    attempts:   %d / %d used"
                      % (usage.get("attempts", 0), b["max_attempts"]))
                print("    outside:    %d / %d used"
                      % (usage.get("outside_specialists", 0),
                         b["max_outside_specialists"]))
                print("    repairs:    %d / %d used"
                      % (usage.get("repairs", 0), b["max_repairs"]))
                print("    retention:  %d / %d used"
                      % (usage.get("retention_decisions", 0),
                         b["max_retention_decisions"]))
                print("    set %s by %s"
                      % (b["set_utc"], b["set_by"]))
            print()

        # Active/waiting proposals (expanded)
        active_proposals = [p for p in proposals
                            if p["status"] in ("EVALUATED", "WAITING",
                                               "QUEUED_FOR_YOU")]
        if active_proposals:
            print("active proposals: %d" % len(active_proposals))
            for p in active_proposals:
                body = json.loads(p["body"]) if p["body"] else {}
                print("  %s" % p["proposal_id"])
                print("    class:     %s" % p["class"])
                print("    status:    %s" % p["status"])
                print("    objective: %s" % (p["objective_id"] or "-"))
                if p["sequence_id"]:
                    print("    sequence:  %s" % p["sequence_id"])
                cap = body.get("capability")
                if cap:
                    print("    capability: %s" % cap)
                role = body.get("role")
                if role:
                    print("    role:      %s" % role)
                print("    rationale: %s" % (p["rationale"] or "-"))
                print("    created:   %s" % p["created_utc"])
                if p["note"]:
                    print("    note:      %s" % p["note"])
                print()
            print()

        # Findings
        if findings_rows:
            unconsumed = [f for f in findings_rows
                          if f["consumed_in_cycle"] is None]
            print("findings: %d total, %d unconsumed"
                  % (len(findings_rows), len(unconsumed)))
            by_class_f = {}
            by_significance = {}
            for f in findings_rows:
                by_class_f[f["finding_class"]] = by_class_f.get(
                    f["finding_class"], 0) + 1
                by_significance[f["significance"]] = by_significance.get(
                    f["significance"], 0) + 1
            print("  by class:        %s" % "  ".join(
                "%s=%d" % (k, v)
                for k, v in sorted(by_class_f.items())))
            print("  by significance: %s" % "  ".join(
                "%s=%d" % (k, v)
                for k, v in sorted(by_significance.items())))
            if unconsumed:
                print("  unconsumed:")
                for f in unconsumed:
                    print("    %s  %s  %s  %s  %s  %s"
                          % (f["finding_id"], f["finding_class"],
                             f["significance"], f["affected_component"],
                             f["confidence"], f["admitted_utc"]))
            print()

        # Recent cycles (last 20)
        recent = cycles[-20:] if len(cycles) > 20 else cycles
        if recent:
            print("recent cycles (last %d of %d):"
                  % (len(recent), len(cycles)))
            for c in recent:
                proposal_count = sum(
                    1 for p in proposals if p["cycle_id"] == c["cycle_id"])
                reasoning_row = None
                for r in reasoning:
                    if r["cycle_id"] == c["cycle_id"]:
                        reasoning_row = r
                        break
                note = ""
                if c["note"]:
                    note = "  (%s)" % c["note"][:80]
                policy = ""
                if reasoning_row:
                    policy = "  policy=%s" % reasoning_row["policy_id"]
                closed = ""
                if c["closed_utc"]:
                    closed = "  closed=%s" % c["closed_utc"][:19]
                print("  cycle %4d  %-6s  %s  snapshot=%d  "
                      "proposals=%d%s%s%s"
                      % (c["cycle_id"], c["status"],
                         c["started_utc"][:19], c["snapshot_entries"],
                         proposal_count, policy, closed, note))
            print()

        # Recent events
        if events:
            print("recent planning events (last %d):" % len(events))
            for e in events:
                consumed = ("  -> cycle %d" % e["consumed_in_cycle"]
                            if e["consumed_in_cycle"] else "  (pending)")
                print("  seq=%d  %s  %s  rule=%s  %s%s"
                      % (e["journal_seq"], e["event_kind"],
                         e["subject_id"], e["rule"],
                         e["recorded_utc"], consumed))
    finally:
        ro.close()
        plan.close()
    return 0


def cmd_query(args):
    """The engineering query layer, as JSON."""
    try:
        plan, ro = _open_read_only(args)
    except ConfigError as exc:
        print("cannot read state: %s" % exc, file=sys.stderr)
        return 1
    try:
        kind, value = args.kind, args.value
        if kind == "objective":
            result = query.objective_state(plan, ro, value)
        elif kind == "project":
            result = query.project_state(plan, ro, value,
                                         store=_evidence_store(args))
        elif kind == "projects":
            result = query.projects_report(plan, ro, _evidence_store(args))
        elif kind == "sequence":
            result = query.by_sequence(plan, ro, value)
        elif kind == "attempt":
            result = query.by_attempt(plan, ro, value)
        elif kind == "specialist":
            result = query.by_specialist(plan, value)
        elif kind == "capability":
            result = query.by_capability(plan, value)
        elif kind == "seat":
            result = query.by_seat(plan, value)
        elif kind == "subsystem":
            result = query.by_subsystem(plan, ro, value)
        elif kind == "finding":
            found = query.findings(plan, finding_id=value)
            result = {"finding": found[0] if found else None,
                      "consequences": query.finding_consequences(
                          plan, value)}
        elif kind == "dependencies":
            result = query.dependencies(plan, ro, value)
        elif kind == "verification-outcome":
            result = query.by_verification_outcome(plan, ro, value)
        elif kind == "accepted":
            result = query.accepted_results(plan, ro, value)
        elif kind == "graph":
            result = query.artifact_graph(plan, ro, value)
        elif kind == "why-selected":
            result = query.why_selected(plan, value)
        elif kind == "why-retained":
            result = query.why_retained(plan, value)
        elif kind == "why-created":
            result = query.why_created(plan, value)
        elif kind == "sessions":
            result = query.session_bridge(plan, ro, value)
        else:
            result = query.taskforce_report(plan)
        print(json.dumps(result, indent=1, sort_keys=True, default=str))
        return 0 if result is not None else 1
    finally:
        ro.close()
        plan.close()


def _add_run_controls(parser):
    parser.add_argument("--trace", action="store_true",
                        help="show real-time driver pipeline trace")
    parser.add_argument("--max-wall-seconds", type=float, default=3600.0,
                        help="stop waiting for specialists after this"
                             " long (default: 3600); a later run resumes")
    parser.add_argument("--poll-seconds", type=float, default=15.0,
                        help="how often to look again while specialists"
                             " are executing (default: 2)")
    parser.add_argument("--authorize-publication", nargs="*",
                        default=None, metavar="SEQUENCE",
                        help="your publication word (cap-36) for exactly"
                             " these verified sequences: one use each,"
                             " recorded as an OperatorPublicationAuthorization"
                             " before the first step (give your words with"
                             " --operator-word); no other work is reached")
    parser.add_argument("--operator-word", default=None, metavar="TEXT",
                        help="the words you gave for --authorize-publication"
                             " or --decline-publication, recorded with the"
                             " authorization or the refusal")
    parser.add_argument("--decline-publication", nargs="*", default=None,
                        metavar="SEQUENCE",
                        help="your refusal (C48) to publish exactly these"
                             " verified sequences' candidates, recorded"
                             " before the first step with --operator-word:"
                             " each is never published, and its unit waits"
                             " for a revision or retirement (O21)")
    parser.add_argument("--decline-reason", default=None, metavar="TEXT",
                        help="what a declined candidate must change,"
                             " recorded with your words")
    parser.add_argument("--verify", action="store_true", default=False,
                        help="verification scans, report only: a guarded"
                             " copy and a scan at the driver's start,"
                             " between steps when facts changed (at most"
                             " one per 10 minutes) and after it releases"
                             " its lease; the run's result is unchanged")
    parser.add_argument("--verify-dir", type=Path, default=None,
                        help="the scans folder, outside the repository"
                             " (default: [verification] scans_dir)")


def _verification(args, rt, tracer=None):
    """``--verify`` (scan design 2026-11-29, §8): the report-only scan
    supervisor, or None without the flag. Its folder is ``--verify-dir``,
    else ``[verification] scans_dir``; scans stay outside the repository,
    and promoting one into ``.verification`` is a later, explicit act."""
    if not getattr(args, "verify", False):
        return None
    from .scan_supervisor import ScanSupervisor
    project_root = Path(args.root or _project_root())
    config = _load_seed_config(project_root)
    scans_dir = getattr(args, "verify_dir", None) or \
        (config.get("verification") or {}).get("scans_dir")
    if not scans_dir:
        raise ConfigError(
            "--verify needs a scans folder outside the repository: give"
            " --verify-dir PATH or set [verification] scans_dir in"
            " config.local.toml")
    scans_dir = Path(scans_dir)
    try:
        scans_dir.resolve().relative_to(project_root.resolve())
    except ValueError:
        pass
    else:
        raise ConfigError("the scans folder %s is inside the repository;"
                          " scans stay outside it" % scans_dir)
    authority_db, intelligence_db = _data_paths(args)
    return ScanSupervisor(
        repo=project_root, scans_dir=scans_dir,
        databases={"intelligence.db": intelligence_db,
                   "autobot.db": authority_db},
        tracer=tracer, clock=rt.clock,
        gate_root=(config.get("paths") or {}).get("gate_root"))


def _finish_verification(box):
    """The end scan of ``--verify``, once the runtime is closed and the
    driver has released its lease; printed as its own status. The exit
    code stays the run's."""
    supervisor = box.get("verify")
    if supervisor is None:
        return
    try:
        supervisor.finish(ending=box.get("ending"))
        for line in supervisor.summary_lines():
            print(line)
    finally:
        supervisor.close()


def main():
    parser = argparse.ArgumentParser(
        prog="autobot-authority",
        description="Autobot production runtime")
    parser.add_argument("--root", type=Path, default=None,
                        help="project root (default: auto-detect)")
    parser.add_argument("--config", type=Path, default=None,
                        help="a frozen effective configuration (one JSON or"
                             " TOML file) to run on instead of the root's"
                             " config.toml and config.local.toml (D-TF-80)")
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("seed",
                   help="admit canonical production objects")
    sub.add_parser("bootstrap",
                   help="validate assembly and print readiness")
    reset_p = sub.add_parser(
        "reset",
        help="full reset: delete all databases + store, re-seed"
             " the trust chain, validate assembly")
    reset_p.add_argument("--confirm", action="store_true",
                         help="required: confirms intent to destroy"
                              " all state and rebuild")
    sub.add_parser("status",
                   help="show objectives, sequences and the Taskforce")
    pre_p = sub.add_parser(
        "preflight", help="resolve the execution routes; with --probe,"
                          " exercise each with one small real session")
    pre_p.add_argument("--probe", action="store_true",
                       help="spend one small session per route role and"
                            " one Engineer call")
    pre_p.add_argument("--timeout", type=float, default=900.0,
                       help="seconds to wait for the probe sessions"
                            " (default: 900)")
    pre_p.add_argument("--report", type=Path, default=None,
                       help="write the preflight report as JSON to this"
                            " file")

    eng_p = sub.add_parser(
        "engineer", help="give the Engineer an objective and run"
                         " the organization to a stable quiet state")
    eng_p.add_argument("--objective", default=None,
                       help="objective text (omit to resume the active"
                            " objectives)")
    eng_p.add_argument("--objective-id", default=None,
                       help="objective id (default: auto-generated); on a"
                            " resume, the active objective the budget"
                            " flags apply to")
    eng_p.add_argument("--constraint", action="append", default=None,
                       dest="constraints",
                       help="a design constraint stated with the"
                            " objective (repeat for several)")
    eng_p.add_argument("--review-policy", default=None,
                       choices=["one-independent-review/v1",
                                "two-independent-reviews/v1"],
                       help="the new objective's review policy (work order"
                            " 6): how many independent reviews each of its"
                            " changes needs, each by a different reviewer"
                            " (default: one)")
    eng_p.add_argument("--realization", default=None,
                       choices=["DIRECT", "ENGINEER_ELEVATED",
                                "ORCHESTRATOR_ELEVATED"],
                       help="the objective's declared realization, frozen"
                            " with it: the deterministic Coordinator routes"
                            " it from this alone (DIRECT: one unit;"
                            " ENGINEER_ELEVATED: the Engineer plans it;"
                            " ORCHESTRATOR_ELEVATED: the Delegator"
                            " decomposes it)")
    eng_p.add_argument("--evidence-profile", default="BY_CLASS",
                       choices=EVIDENCE_PROFILE_CHOICES,
                       help="evidence profile (default: BY_CLASS)")
    for key, text in (
            ("max_contracts", "contracts the objective may create"),
            ("max_attempts", "attempts the objective may launch"),
            ("max_outside_specialists",
             "outside specialists the objective may source"),
            ("max_repairs", "repairs the objective may authorize"),
            ("max_retention_decisions",
             "retention decisions the objective may take")):
        eng_p.add_argument("--" + key.replace("_", "-"), type=int,
                           default=None, dest=key,
                           help="budget: " + text)
    eng_p.add_argument("--report", type=Path, default=None,
                       help="write the closing state as JSON to this file")
    eng_p.add_argument("--coordinator", action="store_true",
                       help="admit every active objective through the"
                            " deterministic Coordinator"
                            " (DeclaredRealizationCoordinatorPolicy): each"
                            " is routed from its declared realization, and"
                            " one that declares none is held with an"
                            " admission finding. An objective that declares"
                            " its realization is admitted that way with or"
                            " without this flag")
    eng_p.add_argument("--orchestrator", action="store_true",
                       help="activate the production Opus Orchestrator"
                            " (OpusOrchestratorPolicy)")
    _add_run_controls(eng_p)

    run_p = sub.add_parser("run", help="one operator-directed task")
    run_p.add_argument("--objective", required=True,
                       help="objective text")
    run_p.add_argument("--objective-id", default=None,
                       help="objective id (default: auto-generated)")
    run_p.add_argument("--guidance", default=None,
                       help="specialist guidance (default: objective text)")
    run_p.add_argument("--capability", default="research",
                       help="capability the task needs (default: research)")
    run_p.add_argument("--role", default="builder",
                       help="role the task needs (default: builder)")
    # Read-only work reads through governed commands (DEC-2), so the
    # single-task command is governed by default too.
    run_p.add_argument("--evidence-profile", default="READ_ONLY_GOVERNED",
                       choices=EVIDENCE_PROFILE_CHOICES,
                       help="evidence profile (default: READ_ONLY_GOVERNED)")
    run_p.add_argument("--finalization-class", default="READ_ONLY",
                       choices=["READ_ONLY", "SOURCE_MODIFYING"],
                       help="finalization class (default: READ_ONLY)")
    run_p.add_argument("--allow-path", action="append", default=None,
                       dest="allow_paths",
                       help="exact task mutation path (repeat for multiple)")
    run_p.add_argument("--dry-run", action="store_true",
                       help="assemble and add objective without executing")
    _add_run_controls(run_p)

    obj_p = sub.add_parser("objectives",
                           help="list objectives, or close one of yours")
    obj_p.add_argument("--close", default=None, metavar="OBJECTIVE_ID",
                       help="close an objective whose work is all"
                            " COMPLETED")
    obj_p.add_argument("--standing", action="store_true",
                       help="author the standing engineering objective"
                            " (DEC-32): the engineering problems the"
                            " organization's runs hit are fixed under it")
    obj_p.add_argument("--standing-repo", default=None, metavar="PATH",
                       help="with --standing: the repository the standing"
                            " objective is bound to (work order 5); its"
                            " root commits are its identity. Default:"
                            " [authority] repo_path")
    obj_p.add_argument("--force", action="store_true",
                       help="operator override: close even when"
                            " organizational obligations remain")
    obj_p.add_argument("--supersede-sequence", default=None,
                       metavar="SEQUENCE_ID",
                       help="mark a HALTED sequence as SUPERSEDED"
                            " (work completed by a replacement)")

    tf_p = sub.add_parser("taskforce",
                          help="the engineering-organization report")
    tf_p.add_argument("--json", action="store_true",
                      help="print the full report as JSON")
    tf_p.add_argument("--steward", action="store_true",
                      help="first let the Engineer decide retention for"
                           " orchestrated work (DEC-22), as a driver does"
                           " at its end state; run it with no driver"
                           " running")
    tf_p.add_argument("--seat", default=None, metavar="SEAT_ID",
                      help="a retained seat's record, read only: its"
                           " transitions, demonstrations and the steward's"
                           " answers (PROP-47)")
    tf_p.add_argument("--terminals", action="store_true",
                      help="list the CODEAPI terminals the Taskforce lends"
                           " to governed read-only sessions (DEC-43)")
    tf_p.add_argument("--adopt-terminal", action="append", default=[],
                      metavar="PORT:ID",
                      help="add a CODEAPI terminal to the ledger, for"
                           " example 47338:tmx0ddv1o9 (repeatable); it is"
                           " lent from then on, and never closed")

    research_p = sub.add_parser(
        "research",
        help="what was researched before: each research question, its"
             " corroboration view's states, what was contested and what"
             " to refresh (work order 7); read only")
    research_p.add_argument("--objective", default=None, metavar="ID",
                            help="only this objective's questions")
    research_p.add_argument("--packet", default=None, metavar="PACKET_ID",
                            help="print one research packet whole")
    research_p.add_argument("--json", action="store_true",
                            help="print the history as JSON")

    coord_p = sub.add_parser(
        "coordinator",
        help="the Coordinator report: admission decisions and"
             " elevation modes")
    coord_p.add_argument("--json", action="store_true",
                         help="print the full report as JSON")

    orch_p = sub.add_parser(
        "orchestrator",
        help="the Orchestrator report: runs, nodes (DAG), edges,"
             " reasoning cycles")
    orch_p.add_argument("--json", action="store_true",
                        help="print the full report as JSON")

    eng_report_p = sub.add_parser(
        "engineer-report",
        help="the Engineer report: cycles, reasoning, proposals,"
             " budgets")
    eng_report_p.add_argument("--json", action="store_true",
                              help="print the full report as JSON")

    q_p = sub.add_parser("query", help="the engineering query layer")
    q_p.add_argument("kind", choices=list(query.QUERIES))
    q_p.add_argument("value", nargs="?", default=None,
                     help="the identity to query (objective id, sequence"
                          " id, seat id, capability, ...)")

    v_p = sub.add_parser(
        "verify", help="export and check a proof package (B22); read-only"
                       " against live state, replayed on a copy")
    v_p.add_argument("kind", choices=["stewardship"])
    v_p.add_argument("trigger_id", nargs="?", default=None,
                     help="the stewardship trigger (see --list)")
    v_p.add_argument("--output", default=None,
                     help="the package directory, for example"
                          " .verification/stewardship-trigger/<name>")
    v_p.add_argument("--list", action="store_true",
                     help="list the stewardship triggers")
    v_p.add_argument("--regression-log", default=None,
                     help="a pytest output file the package cites")
    v_p.add_argument("--regression-baseline", default=None,
                     help="the known failures, one test id per line")
    v_p.add_argument("--regression-command", default=None,
                     help="the command that produced --regression-log")

    args = parser.parse_args()
    if args.command is None:
        parser.print_help()
        return 1
    # D-TF-80: a frozen effective configuration replaces the root's files
    # for every reader of the configuration in this process.
    from . import launch_identity
    launch_identity.use_effective(getattr(args, "config", None))
    if getattr(args, "config", None) is not None and \
            not Path(args.config).is_file():
        print("--config %s: no such file" % args.config, file=sys.stderr)
        return 1

    commands = {
        "verify": cmd_verify,
        "seed": cmd_seed,
        "bootstrap": cmd_bootstrap,
        "reset": cmd_reset,
        "preflight": cmd_preflight,
        "status": cmd_status,
        "engineer": cmd_engineer,
        "run": cmd_run,
        "objectives": cmd_objectives,
        "taskforce": cmd_taskforce,
        "research": cmd_research,
        "coordinator": cmd_coordinator_report,
        "orchestrator": cmd_orchestrator_report,
        "engineer-report": cmd_engineer_report,
        "query": cmd_query,
    }
    return commands[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
