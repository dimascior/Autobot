"""The verification scan supervisor: ``--verify`` (scan design phase 2,
2026-11-29, §3.3, with the operator's rulings in §8).

The driver produces organizational and runtime state; this supervisor
observes snapshots of it. It attaches at the driver's lifecycle edge and
never inside ``step()``:

- **start**: before normal stepping, a guarded copy of both databases and
  the scan launched. It is mandatory, so a driver restarted into new code
  (DEC-38) is observed exactly at its first state.
- **boundary**: between steps, when durable facts changed and at least
  ``every_seconds`` (600) passed since the last scan. A boundary that
  finds the previous scan still running is skipped, never queued.
- **end**: after the driver released its lease (``Driver.close()``), the
  final guarded copy. The authority instance lease is never a condition:
  no path releases it.

Report only (OPEN-1 a). A scan never prompts the Engineer, creates work,
blocks authority, or changes an acceptance, an objective, or the driver's
stable or timeout result. Its outcome is a separate verification status
for the CLI and the trace. This module copies and launches; the scan tools
(``verification/scan/run.py``, ``extract.py``, ``verify.py``) run in their
own processes. It imports none of them and reads nothing they write to
decide anything: ``summary.txt`` is read only to print it.

A copy is guarded the way the scan tools check it (§3.7):
- ``PRAGMA data_version`` of each database is unchanged across its copy
  (no other connection committed in between);
- the holder is the requesting driver (start and boundary scans), or no
  driver lease is held (the end scan);
- the authority journal head the copy holds is the one read just before.
The request records the guard's raw facts; the extractor and the verifier
classify the freeze from them independently.
"""

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import pathname2url

from autobot.models import instant

from . import deployment

DATABASES = ("intelligence.db", "autobot.db")
RUNNER = "verification/scan/run.py"
LOCK = ".running"
EVERY_SECONDS = 600.0
# The end scan's runner may wait this long for a scan still running.
END_WAIT_SECONDS = 7200
REQUEST_SCHEMA = "scan-request/v1"

# The intelligence plane's insert fingerprint, beside the authority journal
# head: what "durable facts changed" means between steps. The driver's own
# lease row is rewritten by every step, so it is not a durable fact here.
WATCHED_TABLES = ("proposals", "findings", "workforce_events",
                  "orchestration_reasoning", "project_assignments")

# A copied pair's bounds (B26), the same the scan tools read: MAX(rowid)
# and COUNT(*) of these tables, the authority journal head, and each
# reading connection's data_version, before the first copy and after the
# second. verification/scan/test_scan.py holds the three lists equal.
BOUND_TABLES = {
    "autobot.db": ("transition_journal", "records", "sequences", "attempts",
                   "attempt_receipts", "attempt_verifications",
                   "attempt_artifacts", "instance_lease"),
    "intelligence.db": ("objectives", "proposals", "findings",
                        "workforce_events", "planning_events", "cycles",
                        "orchestration_runs", "orchestration_nodes",
                        "orchestration_authority_bindings",
                        "orchestration_reasoning", "project_assignments",
                        "driver_lease"),
}


def _uri(path, *flags):
    return "file:" + pathname2url(os.path.abspath(str(path))) + (
        "?" + "&".join(flags) if flags else "")


def _utc():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def lock_held(path):
    """Whether another process holds the scans folder's lock: a runner of
    ``verification/scan/run.py``. Probed by taking the lock and letting it
    go at once; the system releases a dead runner's lock with its
    process, so a stale lock never blocks."""
    path = Path(path)
    try:
        fh = open(str(path), "a+b")
    except OSError:
        return False
    try:
        fh.seek(0)
        if os.name == "nt":
            import msvcrt
            try:
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                return True
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            return False
        import fcntl
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return True
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        return False
    finally:
        fh.close()


def spawn_detached(argv, log_path, cwd):
    """Start ``argv`` as a separate, low-priority, detached process with
    its output in ``log_path``. Returns the process; nothing waits on it
    here."""
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    log = open(str(log_path), "ab")
    kwargs = {"cwd": str(cwd), "stdout": log, "stderr": subprocess.STDOUT,
              "stdin": subprocess.DEVNULL, "env": env}
    if os.name == "nt":
        # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP |
        # BELOW_NORMAL_PRIORITY_CLASS
        kwargs["creationflags"] = 0x00000008 | 0x00000200 | 0x00004000
    else:
        kwargs["start_new_session"] = True
        kwargs["preexec_fn"] = lambda: os.nice(10)
    try:
        return subprocess.Popen(argv, **kwargs)
    finally:
        log.close()


def pair_bounds(conn, name):
    """One database's bounds through ``conn``."""
    out = {}
    for table in BOUND_TABLES[name]:
        try:
            row = conn.execute("SELECT MAX(rowid), COUNT(*) FROM %s"
                               % table).fetchone()
            out[table] = [row[0], row[1]]
        except sqlite3.Error:
            out[table] = None
    if name == "autobot.db":
        try:
            row = conn.execute("SELECT seq, entry_hash FROM transition_journal"
                               " ORDER BY seq DESC LIMIT 1").fetchone()
            out["journal_head"] = [row[0], row[1]] if row else None
        except sqlite3.Error:
            out["journal_head"] = None
    out["data_version"] = conn.execute("PRAGMA data_version").fetchone()[0]
    return out


def copy_pair(databases, snapshots):
    """Both databases copied through read-only connections and bounded
    before the first copy and after the second on the same connections:
    the guard's facts, STABLE when no bound moved."""
    srcs = {name: sqlite3.connect(_uri(databases[name], "mode=ro"),
                                  uri=True) for name in DATABASES}
    try:
        pre = {n: pair_bounds(c, n) for n, c in srcs.items()}
        started = _utc()
        for name in DATABASES:
            copy_database(None, snapshots / name, conn=srcs[name])
        ended = _utc()
        post = {n: pair_bounds(c, n) for n, c in srcs.items()}
    finally:
        for c in srcs.values():
            c.close()
    moved = sorted(n for n in DATABASES if pre[n] != post[n])
    return {"data_version": {n: [pre[n]["data_version"],
                                 post[n]["data_version"]] for n in DATABASES},
            "journal_head_seen": pre["autobot.db"].get("journal_head"),
            "pair": {"result": "MOVED" if moved else "STABLE",
                     "moved": moved, "pre": pre, "post": post,
                     "copied_utc": [started, ended]}}


def copy_database(live, dest, journal_head=False, conn=None):
    """A consistent copy of ``live`` through a read-only connection, made
    a standalone file (journal_mode=DELETE), with the guard's facts: the
    connection's ``data_version`` before and after, and (for the
    authority database) the journal head read just before the copy. With
    ``conn`` (``copy_pair``), the copy is read through that connection,
    which stays open for the pair's last bounds."""
    src = conn or sqlite3.connect(_uri(live, "mode=ro"), uri=True)
    try:
        before = src.execute("PRAGMA data_version").fetchone()[0]
        head = None
        if journal_head:
            row = src.execute(
                "SELECT seq, entry_hash FROM transition_journal"
                " ORDER BY seq DESC LIMIT 1").fetchone()
            head = [row[0], row[1]] if row else None
        dst = sqlite3.connect(str(dest))
        try:
            src.backup(dst)
            dst.execute("PRAGMA journal_mode=DELETE")
            dst.commit()
        finally:
            dst.close()
        after = src.execute("PRAGMA data_version").fetchone()[0]
    finally:
        if conn is None:
            src.close()
    return {"data_version": [before, after], "journal_head": head}


def _git(root, args):
    try:
        proc = subprocess.run(
            ["git", "-c", "safe.directory=*", "-C", str(root)] + list(args),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return proc.stdout if proc.returncode == 0 else None


def code_identity(root):
    """The code the driver runs: HEAD and its tree, the tracked files
    changed against it, and a hash of that diff."""
    status = _git(root, ["status", "--porcelain", "--untracked-files=no"])
    diff = _git(root, ["diff", "HEAD"])
    tree = _git(root, ["rev-parse", "HEAD^{tree}"])
    return {"root": str(root), "revision": deployment.revision(root),
            "tree": tree.decode("utf-8", "replace").strip() if tree else None,
            "dirty": sorted(line for line in (
                status or b"").decode("utf-8", "replace").splitlines()
                if line),
            "diff_sha256": "sha256:" + hashlib.sha256(
                diff).hexdigest() if diff is not None else None}


def previous_in_index(scans_dir):
    """The newest scan in the scans folder's index and its generation id:
    the generation a new scan follows (DEC-38 shows the code change from
    it)."""
    index = Path(scans_dir) / "index.jsonl"
    if not index.is_file():
        return {"scan_id": None, "generation_id": None}
    entries = []
    for line in index.read_text(encoding="utf-8",
                                errors="replace").splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            # A blank line, or one a verifier that stopped mid-write left:
            # never a reason to take no scan.
            continue
        if isinstance(entry, dict):
            entries.append(entry)
    last = entries[-1] if entries else {}
    return {"scan_id": last.get("scan_id"),
            "generation_id": last.get("generation_id")}


class ScanSupervisor:
    """Observes one driver process's runs (``run_observed``) and takes the
    end scan after the driver closed (``finish``)."""

    def __init__(self, repo, scans_dir, databases, code_root=None,
                 every_seconds=EVERY_SECONDS, python=None, spawn=None,
                 tracer=None, clock=None, gate_root=None, requirements=None):
        """``repo`` is the data root: its store, its ledgers' checkout (the
        extractor's ``--repo``); ``databases`` names the live
        ``intelligence.db`` and ``autobot.db``; ``code_root`` is the
        checkout holding ``verification/scan`` (default: the one this
        package runs from); ``requirements`` names the requirement folder
        the scan judges by (default: the scan tools' own checkout's,
        D-TF-80); ``spawn`` is injectable so the suites never start a real
        scan."""
        self.repo = Path(repo)
        self.requirements = Path(requirements) if requirements else None
        self.scans_dir = Path(scans_dir)
        self.databases = {name: Path(databases[name]) for name in DATABASES}
        self.code_root = Path(code_root) if code_root else \
            deployment.code_root()
        self.every_seconds = float(every_seconds)
        self.python = python or sys.executable
        self._spawn = spawn or spawn_detached
        self.tracer = tracer
        self.clock = clock
        self.gate_root = gate_root
        self.holder = None
        self.scans = []
        self.skipped = []
        self.errors = []
        self._started = False
        self._last = None
        self._process = None
        self._watch = {}
        self._code = None
        self._ending = None

    # ------------------------------------------------------ lifecycle edge

    def start(self, driver):
        """The start scan, before the driver's first step: mandatory, so
        it is taken even while an earlier scan still runs (its runner then
        waits for the lock; the driver does not). A later ``start`` in the
        same process is a boundary."""
        if self._started:
            return self.boundary(driver)
        self._started = True
        self.holder = driver.holder
        self.clock = self.clock or driver.clock
        return self._guarded("start", driver, wait_lock=END_WAIT_SECONDS)

    def boundary(self, driver):
        """Between steps: a boundary scan when durable facts changed and
        ``every_seconds`` passed; skipped (never queued) while the
        previous scan still runs. Returns the scan entry, or None."""
        if self.every_seconds <= 0 or not self._started:
            return None
        try:
            now = self.clock.now()
            if self._last is not None and (
                    now - self._last["at"]).total_seconds() \
                    < self.every_seconds:
                return None
            facts = self._facts()
            if self._last is not None and facts == self._last["facts"]:
                return None
            if self.running():
                # The window is spent; the facts stay owed to the next one.
                self._last = {"at": now, "facts": (self._last or {}).get(
                    "facts")}
                entry = {"reason": "boundary", "at": instant(now),
                         "why": "the previous scan is still running"}
                self.skipped.append(entry)
                self._say("boundary scan skipped: %s" % entry["why"])
                return None
        except Exception as exc:  # report only: never into the loop
            self._error("boundary", exc)
            return None
        return self._guarded("boundary", driver)

    def finish(self, wait=True, ending=None):
        """The end scan, after ``Driver.close()`` released the driver
        lease: the final guarded copy, the scan with the fault matrix and
        any mechanism tests not yet cached. ``ending`` is how the run
        ended (stable, timeout, restart, or the error that ended it); the
        request records it. The CLI waits for the scan here, after the
        run, and nowhere else. Returns the end scan's entry, or None when
        it could not be taken (the reason is in ``errors``)."""
        if not self._started:
            return None
        self._ending = ending
        try:
            lease = self._lease_row()
            if lease is not None and lease[0] == self.holder:
                raise RuntimeError(
                    "the driver still holds its lease: the end scan is"
                    " taken only after Driver.close()")
        except Exception as exc:
            self._error("end", exc)
            return None
        entry = self._guarded("end", None, wait_lock=END_WAIT_SECONDS,
                              matrix=True, run_tests=True)
        if entry is None or not wait:
            return entry
        process = entry.pop("process", None)
        if process is not None:
            try:
                process.wait()
            except Exception as exc:
                self._error("end", exc)
        self._settle(entry, process)
        return entry

    def close(self):
        for conn in self._watch.values():
            try:
                conn.close()
            except sqlite3.Error:
                pass
        self._watch = {}

    # ------------------------------------------------------------- status

    def running(self):
        """Whether a scan is still running: this process's last runner,
        or any runner holding the scans folder's lock."""
        if self._process is not None and self._process.poll() is None:
            return True
        return lock_held(self.scans_dir / LOCK)

    def report(self):
        """The verification status: separate from the run's result."""
        for entry in self.scans:
            if entry.get("exit") is None and entry.get("process"):
                code = entry["process"].poll()
                if code is not None:
                    entry["exit"] = code
        return {"scans_dir": str(self.scans_dir),
                "scans": [{k: v for k, v in e.items() if k != "process"}
                          for e in self.scans],
                "skipped": list(self.skipped),
                "errors": list(self.errors)}

    def summary_lines(self):
        """The lines the CLI prints after the end scan: its outcome and
        the verifier's ``summary.txt``."""
        status = self.report()
        reasons = [e["reason"] for e in status["scans"]]
        lines = ["verification: %d scan(s) (%s), %d skipped, %d error(s);"
                 " scans in %s" % (
                     len(reasons), ", ".join(reasons) or "none",
                     len(status["skipped"]), len(status["errors"]),
                     status["scans_dir"])]
        for err in status["errors"]:
            lines.append("  verification error (%s): %s" % (
                err["reason"], err["error"]))
        end = next((e for e in reversed(status["scans"])
                    if e["reason"] == "end"), None)
        if end is not None:
            lines.append("  end scan %s: runner exit %s" % (
                end["scan_id"], end.get("exit")))
            summary = Path(end["folder"]) / "summary.txt"
            if summary.is_file():
                lines += ["  " + line for line in summary.read_text(
                    encoding="utf-8").splitlines()]
            else:
                lines.append("  no summary.txt: see %s" % (
                    Path(end["folder"]) / "runner.log"))
        return lines

    # ----------------------------------------------------------- internals

    def _guarded(self, reason, driver, wait_lock=0, matrix=False,
                 run_tests=False):
        """Copy, request, launch; every failure is recorded, never
        raised into the driver."""
        try:
            entry = self._take(reason, driver, wait_lock, matrix, run_tests)
        except Exception as exc:
            self._error(reason, exc)
            # A failed attempt spends its window too, so a broken copy is
            # tried once per window, not at every step.
            clock = self.clock or (driver.clock if driver else None)
            if clock is not None:
                self._last = {"at": clock.now(),
                              "facts": (self._last or {}).get("facts")}
            return None
        self.scans.append(entry)
        self._say("%s scan %s launched (%s)" % (
            reason, entry["scan_id"],
            "guard holds" if entry["guard_holds"] else
            "guard failed: " + entry["guard_note"]))
        return entry

    def _take(self, reason, driver, wait_lock, matrix, run_tests):
        clock = self.clock or (driver.clock if driver else None)
        now = clock.now() if clock else datetime.now(timezone.utc)
        if self._code is None:
            self._code = code_identity(self.code_root)
        self.scans_dir.mkdir(parents=True, exist_ok=True)
        scan_id = self._scan_id(reason, now)
        folder = self.scans_dir / scan_id
        snapshots = folder / "snapshots"
        snapshots.mkdir(parents=True)
        copied_from = _utc()
        guard = copy_pair(self.databases, snapshots)
        copied_to = _utc()
        lease = self._lease_row_of(snapshots / "intelligence.db")
        expect_held = reason != "end"
        guard["holder"] = self.holder if expect_held else None
        notes = []
        for name, pair in sorted(guard["data_version"].items()):
            if pair[0] != pair[1]:
                notes.append("%s changed during its copy" % name)
        if guard["pair"]["result"] != "STABLE":
            notes.append("the pair's bounds moved: %s" % ", ".join(
                guard["pair"]["moved"]))
        if expect_held and (lease is None or lease[0] != self.holder):
            notes.append("the copy's driver lease is %r, not this"
                         " driver's" % (lease[0] if lease else None,))
        if not expect_held and lease is not None:
            notes.append("a driver lease (%r) is held in the copy" % (
                lease[0],))
        request = {
            "schema": REQUEST_SCHEMA, "scan_id": scan_id, "reason": reason,
            "requested_utc": instant(now),
            "copied_utc": [copied_from, copied_to],
            "requested_by": "intelligence.scan_supervisor",
            "holder": self.holder,
            "lease": "held" if expect_held else "absent",
            "step": getattr(driver, "_step_count", None),
            "guard": guard,
            "code": self._code,
            # DEC-38: the generation this one follows, so a restart into
            # new code shows the step from the old code's last scan.
            "previous": previous_in_index(self.scans_dir),
            # The end scan's: how the run ended (stable, timeout, restart,
            # error); None for start and boundary scans.
            "ending": self._ending if reason == "end" else None,
            "settings": {"every_seconds": self.every_seconds,
                         "matrix": matrix, "run_tests": run_tests,
                         "wait_lock_seconds": wait_lock},
            "databases": {n: str(p) for n, p in self.databases.items()},
        }
        with open(str(folder / "request.json"), "w", encoding="utf-8",
                  newline="\n") as fh:
            json.dump(request, fh, sort_keys=True, indent=1)
            fh.write("\n")
        argv = [self.python, str(self.code_root / RUNNER),
                "--scan", str(folder), "--repo", str(self.repo),
                "--wait-lock", str(int(wait_lock))]
        if matrix:
            argv.append("--matrix")
        if run_tests:
            argv.append("--run-tests")
        if self.gate_root:
            argv += ["--gate-root", str(self.gate_root)]
        if self.requirements is not None:
            argv += ["--requirements", str(self.requirements)]
        process = self._spawn(argv, folder / "runner.log", self.code_root)
        self._process = process
        self._last = {"at": now, "facts": self._facts()}
        return {"scan_id": scan_id, "reason": reason,
                "requested_utc": instant(now), "folder": str(folder),
                "guard_holds": not notes, "guard_note": "; ".join(notes),
                "journal_head": guard.get("journal_head_seen"),
                "exit": None, "process": process}

    def _settle(self, entry, process):
        code = getattr(process, "returncode", None)
        runner = Path(entry["folder"]) / "runner.json"
        if runner.is_file():
            try:
                done = json.loads(runner.read_text(encoding="utf-8"))
                code = done.get("exit", code)
            except ValueError:
                pass
        entry["exit"] = code
        self._say("end scan %s finished: runner exit %s" % (
            entry["scan_id"], code))

    def _scan_id(self, reason, now):
        stamp = now.strftime("%Y%m%dT%H%M%SZ")
        base = "drv-%s-%s" % (stamp, reason)
        scan_id, n = base, 1
        while (self.scans_dir / scan_id).exists():
            n += 1
            scan_id = "%s-%d" % (base, n)
        return scan_id

    def _conn(self, name):
        conn = self._watch.get(name)
        if conn is None:
            conn = sqlite3.connect(_uri(self.databases[name], "mode=ro"),
                                   uri=True)
            self._watch[name] = conn
        return conn

    def _facts(self):
        """The authority journal head and the intelligence plane's insert
        fingerprint: what a boundary compares."""
        head = self._conn("autobot.db").execute(
            "SELECT MAX(seq) FROM transition_journal").fetchone()[0]
        intel = self._conn("intelligence.db")
        marks = []
        for table in WATCHED_TABLES:
            try:
                row = intel.execute("SELECT MAX(rowid), COUNT(*) FROM %s"
                                    % table).fetchone()
            except sqlite3.Error:
                row = (None, None)
            marks.append((table, row[0], row[1]))
        return (head, tuple(marks))

    def _lease_row(self):
        row = self._conn("intelligence.db").execute(
            "SELECT holder, expires_utc FROM driver_lease"
            " WHERE lease_key = 'driver'").fetchone()
        return tuple(row) if row else None

    @staticmethod
    def _lease_row_of(path):
        conn = sqlite3.connect(_uri(path, "mode=ro"), uri=True)
        try:
            row = conn.execute("SELECT holder, expires_utc FROM driver_lease"
                               " WHERE lease_key = 'driver'").fetchone()
        finally:
            conn.close()
        return tuple(row) if row else None

    def _error(self, reason, exc):
        entry = {"reason": reason, "at": _utc(),
                 "error": "%s: %s" % (type(exc).__name__, exc)}
        self.errors.append(entry)
        self._say("%s scan not taken: %s" % (reason, entry["error"]))

    def _say(self, text):
        t = self.tracer
        if t is not None and hasattr(t, "verification"):
            try:
                t.verification(text)
            except Exception:
                pass


def run_observed(driver, supervisor, on_step=None, **kwargs):
    """``driver.run`` with the supervisor at its lifecycle edge: the start
    scan before the first step, a boundary look after each step report
    (between steps, never inside ``step()``). The run's result is the
    driver's own; the verification status rides beside it under
    ``verification`` and changes nothing else."""
    supervisor.start(driver)

    def observe(report):
        if on_step is not None:
            on_step(report)
        supervisor.boundary(driver)

    result = driver.run(on_step=observe, **kwargs)
    result["verification"] = supervisor.report()
    return result
