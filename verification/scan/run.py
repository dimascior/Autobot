"""Run one scan a driver requested (scan design phase 2, 2026-11-29, §3.3).

The driver's ``--verify`` supervisor copies both databases into
``<scan>/snapshots``, writes ``<scan>/request.json`` and starts this script
detached; it never waits on it mid-run. This script runs the extractor over
those copies, then the verifier, each in its own process, and writes
``<scan>/runner.json``. Stdlib only: it imports nothing of Autobot or of the
two scan tools.

One scan runs at a time: the lock ``<scans>/.running`` is held while this
script works, and the system releases it with the process. A boundary scan
starts with ``--wait-lock 0`` and is skipped when the lock is taken (exit 3);
a start or end scan waits for it here, so the driver never does.

The previous scan, for continuity, is the newest scan in ``index.jsonl``
whose folder still exists.

    python verification/scan/run.py --scan <scans>/<id> --repo <repo>
        [--wait-lock SECONDS] [--matrix] [--run-tests] [--gate-root PATH]
        [--requirements FOLDER]

--requirements is handed to the extractor; without it the extractor reads
the requirement files of the scan tools' own checkout (D-TF-80).
"""

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
LOCK = ".running"
SKIPPED = 3


def utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Lock:
    """The scans folder's lock: byte 0 of ``.running``, held by an open
    handle (msvcrt on Windows, flock elsewhere)."""

    def __init__(self, path):
        self.path = path
        self.fh = None

    def take(self, wait_seconds):
        deadline = time.time() + max(0, wait_seconds)
        while True:
            fh = open(self.path, "a+b")
            fh.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.fh = fh
                return True
            except OSError:
                fh.close()
            if time.time() >= deadline:
                return False
            time.sleep(1.0)

    def release(self):
        if self.fh is None:
            return
        try:
            self.fh.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.fh.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        self.fh.close()
        self.fh = None


def previous_scan(root, scan_id):
    """The newest scan in the index, other than this one, whose folder is
    still there."""
    index = os.path.join(root, "index.jsonl")
    if not os.path.isfile(index):
        return None
    entries = []
    with open(index, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                entry = json.loads(line)
            except ValueError:
                continue    # blank, or left half-written by a verifier
            if isinstance(entry, dict):
                entries.append(entry)
    for entry in reversed(entries):
        sid = entry.get("scan_id")
        if sid and sid != scan_id and os.path.isdir(
                os.path.join(root, sid, "facts")):
            return os.path.join(root, sid)
    return None


def run_step(argv):
    """One tool, its output on this script's own (the driver points it at
    ``<scan>/runner.log``)."""
    print("\n$ %s" % " ".join(argv), flush=True)
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    # Given explicitly: a detached runner has no console for a child to
    # inherit its standard handles from.
    return subprocess.call(argv, env=env, stdin=subprocess.DEVNULL,
                           stdout=sys.stdout.fileno(),
                           stderr=subprocess.STDOUT)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--scan", required=True)
    p.add_argument("--repo", required=True)
    p.add_argument("--wait-lock", type=int, default=0,
                   help="seconds to wait for a scan still running (0: skip)")
    p.add_argument("--matrix", action="store_true")
    p.add_argument("--run-tests", action="store_true")
    p.add_argument("--gate-root", default=None)
    p.add_argument("--requirements", default=None)
    args = p.parse_args(argv)
    scan = os.path.abspath(args.scan)
    root = os.path.dirname(scan)
    scan_id = os.path.basename(scan)
    started = utc_now()
    t0 = time.time()
    record = {"scan_id": scan_id, "started_utc": started,
              "runner_pid": os.getpid()}

    def finish(code, **extra):
        record.update(extra, finished_utc=utc_now(), exit=code,
                      seconds=round(time.time() - t0, 1))
        with open(os.path.join(scan, "runner.json"), "w", encoding="utf-8",
                  newline="\n") as fh:
            json.dump(record, fh, sort_keys=True, indent=1)
            fh.write("\n")
        return code

    lock = Lock(os.path.join(root, LOCK))
    if not lock.take(args.wait_lock):
        return finish(SKIPPED, skipped="a scan was still running")
    try:
        record["lock_waited_seconds"] = round(time.time() - t0, 1)
        previous = previous_scan(root, scan_id)
        record["previous"] = previous
        python = sys.executable
        extract = [python, os.path.join(HERE, "extract.py"),
                   "--repo", args.repo, "--scan", scan,
                   "--from-snapshot", os.path.join(scan, "snapshots")]
        if args.gate_root:
            extract += ["--gate-root", args.gate_root]
        if args.requirements:
            extract += ["--requirements", args.requirements]
        extracted = run_step(extract)
        if extracted != 0:
            return finish(extracted, extract_exit=extracted)
        verify = [python, os.path.join(HERE, "verify.py"),
                  "--scan", scan, "--repo", args.repo]
        if previous:
            verify += ["--previous", previous]
        if args.matrix:
            verify.append("--matrix")
        if args.run_tests:
            verify.append("--run-tests")
        verified = run_step(verify)
        return finish(verified, extract_exit=extracted, verify_exit=verified)
    finally:
        lock.release()


if __name__ == "__main__":
    sys.exit(main())
