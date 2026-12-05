"""--verify: the verification scan supervisor (scan design 2026-11-29,
phase 2, with the operator's rulings in §8).

One sentence per test. The driver runs on the fake transport with nothing
to do; the scan command is a stub that records its command line and runs
no scan. The tests show where the supervisor attaches and what it never
does:
- the start scan is taken before the first step, and is mandatory;
- copies are taken between steps, never inside ``step()``;
- the driver never waits on a scan mid-run;
- a boundary scan needs new durable facts and ten minutes, and is skipped
  (never queued) while the previous scan runs;
- the end scan comes after the driver released its lease;
- a failing scan changes nothing in the run's result;
- the driver's decision path imports none of it.
"""

import ast
import json
import sqlite3
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path

import support
from autobot.models import instant
from fake_transport import FakeTransport
from fake_verifier import FakeVerifierRunner

from intelligence import ChiefEngineerPolicy, ContinuousDriver, PlanStore
from intelligence import SpecialistPool
from intelligence import cli, deployment
from intelligence import scan_supervisor
from intelligence.runtime import ConfigError
from intelligence.scan_supervisor import ScanSupervisor, run_observed

SRC = Path(scan_supervisor.__file__).resolve().parent
ROOT = SRC.parents[1]


class _Quiet(ChiefEngineerPolicy):
    """Plans nothing: the run is stable after its quiet steps."""

    def plan(self, view):
        return []


class _Process:
    """A stub scan process: running until waited on, or finished with
    ``code``."""

    def __init__(self, code=0, running=True):
        self.code = code
        self.running = running
        self.returncode = None if running else code
        self.waited = False

    def poll(self):
        return None if self.running else self.code

    def wait(self):
        self.waited = True
        self.running = False
        self.returncode = self.code
        return self.code


class _Case(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.clock = support.manual_clock()
        self.rt = support.make_runtime(self.dir, self.clock)
        support.seed_bound_objects(self.rt)
        graph = support.load_fixture("graph.json")
        self.rt.registry.admit_object(graph["declaration_local"],
                                      submitted_by="you")
        self.rt.sequencer.acquire_lease(ttl_seconds=360000)
        self.env = support.intelligence_environment()
        self.repo = self.dir / "repo"
        support.init_git_repo(self.repo)
        self.plan = PlanStore(self.dir / "intelligence.db")
        self.scans = self.dir / "scans"
        self.spawned = []
        self.exit_code = 0
        self.order = []
        self.driver = None
        self.supervisor = None

    def tearDown(self):
        if self.supervisor is not None:
            self.supervisor.close()
        if self.driver is not None:
            self.driver.close()
        self.plan.close()
        self.rt.db.close()
        self.tmp.cleanup()

    def _spawn(self, argv, log_path, cwd):
        process = _Process(code=self.exit_code)
        folder = Path(argv[argv.index("--scan") + 1])
        reason = json.loads((folder / "request.json").read_text(
            encoding="utf-8"))["reason"]
        self.spawned.append({"argv": argv, "folder": folder,
                             "reason": reason, "process": process})
        self.order.append("scan:" + reason)
        return process

    def _driver(self):
        self.driver = ContinuousDriver(
            self.plan, self.rt.registry, self.rt.sequencer, self.rt.store,
            self.env, self.clock, _Quiet(), FakeTransport(),
            FakeVerifierRunner(sequencer=self.rt.sequencer),
            SpecialistPool(), self.dir / "autobot.db", repo_path=self.repo,
            repository_context="scan supervisor test")
        return self.driver

    def _supervisor(self, every=600):
        self.supervisor = ScanSupervisor(
            repo=self.dir, scans_dir=self.scans,
            databases={"intelligence.db": self.dir / "intelligence.db",
                       "autobot.db": self.dir / "autobot.db"},
            code_root=self.repo, every_seconds=every, spawn=self._spawn,
            clock=self.clock)
        return self.supervisor

    def _run(self, driver, supervisor, on_step=None):
        return run_observed(driver, supervisor, on_step=on_step,
                            max_wall_seconds=120, poll_seconds=1,
                            sleep=lambda s: self.clock.advance(s))

    def _request(self, entry):
        return json.loads((Path(entry["folder"]) / "request.json")
                          .read_text(encoding="utf-8"))

    def _copy_row(self, entry, name, sql):
        conn = sqlite3.connect(str(Path(entry["folder"]) / "snapshots" / name))
        try:
            return conn.execute(sql).fetchone()
        finally:
            conn.close()

    def _new_fact(self):
        now = instant(self.clock.now())
        with self.plan.transaction() as cur:
            self.plan.emit_workforce_event(
                cur, "scan-test:%s" % now, "scan_test", "obj-none", {}, now)


class StartTests(_Case):

    def test_the_start_scan_is_taken_before_the_first_step(self):
        driver, supervisor = self._driver(), self._supervisor()
        step = driver.step

        def stepped():
            self.order.append("step")
            return step()

        driver.step = stepped
        self._run(driver, supervisor)
        self.assertEqual(self.order[0], "scan:start")
        self.assertIn("step", self.order)

    def test_the_start_copy_is_this_drivers_guarded_copy(self):
        driver, supervisor = self._driver(), self._supervisor()
        entry = supervisor.start(driver)
        request = self._request(entry)
        self.assertTrue(entry["guard_holds"], entry["guard_note"])
        self.assertEqual(request["lease"], "held")
        self.assertEqual(request["guard"]["holder"], driver.holder)
        for name, (before, after) in request["guard"][
                "data_version"].items():
            self.assertEqual(before, after, name)
        holder = self._copy_row(entry, "intelligence.db",
                                "SELECT holder FROM driver_lease")[0]
        self.assertEqual(holder, driver.holder)
        head = self._copy_row(entry, "autobot.db",
                              "SELECT seq, entry_hash FROM transition_journal"
                              " ORDER BY seq DESC LIMIT 1")
        self.assertEqual(request["guard"]["journal_head_seen"], list(head))

    def test_a_restarted_driver_takes_its_start_scan_while_a_scan_runs(self):
        # DEC-38: the restarted driver's first state is observed even while
        # the previous process's end scan still holds the lock; its runner
        # waits for the lock, the driver does not.
        driver, supervisor = self._driver(), self._supervisor()
        self.scans.mkdir(parents=True)
        held = _HeldLock(self.scans / scan_supervisor.LOCK)
        try:
            self.assertTrue(supervisor.running())
            entry = supervisor.start(driver)
        finally:
            held.release()
        self.assertIsNotNone(entry)
        argv = self.spawned[0]["argv"]
        self.assertEqual(argv[argv.index("--wait-lock") + 1],
                         str(scan_supervisor.END_WAIT_SECONDS))
        self.assertEqual(supervisor.skipped, [])

    def test_the_restart_keeps_the_flag(self):
        argv = deployment.resume_argv(
            ["engineer", "--objective", "x", "--verify", "--verify-dir",
             "E:/scans", "--max-repairs", "8"])
        self.assertIn("--verify", argv)
        self.assertEqual(argv[argv.index("--verify-dir") + 1], "E:/scans")
        self.assertNotIn("--objective", argv)


class BoundaryTests(_Case):

    def test_copies_are_taken_between_steps_never_inside_one(self):
        driver, supervisor = self._driver(), self._supervisor()
        inside = {"step": False}
        step = driver.step

        def stepped():
            inside["step"] = True
            try:
                return step()
            finally:
                inside["step"] = False

        driver.step = stepped
        copy = scan_supervisor.copy_database
        copies = []

        def guarded(*args, **kwargs):
            copies.append(inside["step"])
            return copy(*args, **kwargs)

        scan_supervisor.copy_database = guarded
        try:
            ticks = iter(range(10 ** 6))
            supervisor._facts = lambda: next(ticks)

            def on_step(report):
                for entry in self.spawned:
                    entry["process"].running = False
                self.clock.advance(601)

            self._run(driver, supervisor, on_step=on_step)
        finally:
            scan_supervisor.copy_database = copy
        reasons = [e["reason"] for e in self.spawned]
        self.assertEqual(reasons[0], "start")
        self.assertIn("boundary", reasons)
        self.assertTrue(copies)
        self.assertEqual(set(copies), {False})

    def test_a_boundary_needs_new_facts_and_ten_minutes(self):
        driver, supervisor = self._driver(), self._supervisor()
        supervisor.start(driver)
        self.spawned[0]["process"].running = False
        self.assertIsNone(supervisor.boundary(driver))
        self.clock.advance(601)
        # The driver's own lease is rewritten by every step: not a fact.
        driver._acquire()
        self.assertIsNone(supervisor.boundary(driver))
        self._new_fact()
        entry = supervisor.boundary(driver)
        self.assertIsNotNone(entry)
        self.assertEqual(entry["reason"], "boundary")
        self.spawned[-1]["process"].running = False
        self._new_fact()
        self.clock.advance(300)
        self.assertIsNone(supervisor.boundary(driver))

    def test_an_overlapping_boundary_is_skipped_not_queued(self):
        driver, supervisor = self._driver(), self._supervisor()
        supervisor.start(driver)
        self.clock.advance(601)
        self._new_fact()
        self.assertIsNone(supervisor.boundary(driver))
        self.assertEqual(len(self.spawned), 1)
        self.assertEqual(supervisor.skipped[0]["why"],
                         "the previous scan is still running")
        # The skip spent the window: nothing is queued behind the scan.
        self.spawned[0]["process"].running = False
        self.assertIsNone(supervisor.boundary(driver))
        self.clock.advance(601)
        self.assertIsNotNone(supervisor.boundary(driver))

    def test_a_scan_another_process_runs_skips_the_boundary(self):
        driver, supervisor = self._driver(), self._supervisor()
        supervisor.start(driver)
        self.spawned[0]["process"].running = False
        self.clock.advance(601)
        self._new_fact()
        held = _HeldLock(self.scans / scan_supervisor.LOCK)
        try:
            self.assertIsNone(supervisor.boundary(driver))
        finally:
            held.release()
        self.assertEqual(len(supervisor.skipped), 1)

    def test_the_driver_never_waits_on_a_scan(self):
        driver, supervisor = self._driver(), self._supervisor()
        once = []

        def on_step(report):
            if not once:
                once.append(True)
                self.clock.advance(601)
                self._new_fact()

        result = self._run(driver, supervisor, on_step=on_step)
        self.assertTrue(result["stable"])
        # The start scan is still running when the run ends: the boundary
        # it owed was skipped, and nothing waited on either.
        self.assertEqual(len(self.spawned), 1)
        self.assertTrue(self.spawned[0]["process"].running)
        self.assertFalse(self.spawned[0]["process"].waited)
        self.assertEqual(len(supervisor.skipped), 1)


class EndTests(_Case):

    def test_the_end_scan_comes_after_the_lease_is_released(self):
        driver, supervisor = self._driver(), self._supervisor()
        self._run(driver, supervisor)
        self.assertIsNone(supervisor.finish())
        self.assertIn("still holds its lease", supervisor.errors[0]["error"])
        driver.close()
        self.driver = None
        entry = supervisor.finish()
        self.assertIsNotNone(entry)
        self.assertEqual(entry["reason"], "end")
        self.assertTrue(entry["guard_holds"], entry["guard_note"])
        self.assertEqual(self._request(entry)["lease"], "absent")
        self.assertIsNone(self._copy_row(
            entry, "intelligence.db", "SELECT holder FROM driver_lease"))
        end = self.spawned[-1]
        self.assertIn("--matrix", end["argv"])
        self.assertIn("--run-tests", end["argv"])
        # The CLI waits here, after the run, and nowhere else.
        self.assertTrue(end["process"].waited)
        # D-TF-80: without a folder of its own the scan judges by the scan
        # tools' requirements, and the runner is told nothing.
        self.assertNotIn("--requirements", end["argv"])

    def test_a_named_requirement_folder_reaches_the_runner(self):
        driver, supervisor = self._driver(), self._supervisor()
        supervisor.requirements = self.dir / "reqs"
        supervisor.start(driver)
        argv = self.spawned[0]["argv"]
        self.assertEqual(argv[argv.index("--requirements") + 1],
                         str(self.dir / "reqs"))

    def test_the_instance_lease_is_never_a_condition(self):
        driver, supervisor = self._driver(), self._supervisor()
        self._run(driver, supervisor)
        driver.close()
        self.driver = None
        row = self.rt.db.conn.execute(
            "SELECT COUNT(*) FROM instance_lease").fetchone()[0]
        self.assertEqual(row, 1)
        self.assertIsNotNone(supervisor.finish())


class ReportOnlyTests(_Case):

    def test_a_failing_scan_changes_nothing_in_the_run(self):
        plain = self._driver().run(max_wall_seconds=120, poll_seconds=1,
                                   sleep=lambda s: self.clock.advance(s))
        self.driver.close()
        self.exit_code = 1
        copy = scan_supervisor.copy_database

        def broken(*args, **kwargs):
            raise OSError("the disk is full")

        driver, supervisor = self._driver(), self._supervisor()
        scan_supervisor.copy_database = broken
        try:
            observed = self._run(driver, supervisor)
        finally:
            scan_supervisor.copy_database = copy
        for key in ("stable", "timed_out", "active_objectives", "waiting",
                    "in_flight"):
            self.assertEqual(observed[key], plain[key], key)
        self.assertEqual(set(observed) - {"verification"}, set(plain))
        status = observed["verification"]
        self.assertEqual(status["scans"], [])
        self.assertIn("the disk is full", status["errors"][0]["error"])

    def test_the_decision_path_imports_none_of_it(self):
        tree = ast.parse((SRC / "scan_supervisor.py").read_text(
            encoding="utf-8"))
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.update(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom):
                names.add(node.module or "")
        self.assertFalse([n for n in names if n.startswith("verification")
                          or n in ("extract", "verify", "run")])
        for module in ("driver.py", "engineer.py", "orchestrator.py",
                       "taskforce.py", "problems.py"):
            self.assertNotIn("scan_supervisor", (SRC / module).read_text(
                encoding="utf-8"), module)


class EndToEndTests(_Case):
    """The real runner, extractor and verifier over this driver's copies:
    the start copy reads as a holder-boundary freeze, the end copy as
    lease-absent, and the end scan's continuity is checked against the
    start scan."""

    def test_a_real_scan_reads_the_drivers_copies(self):
        driver = self._driver()
        # The scan judges by an empty requirement folder: this test reads
        # the driver's copies, and the checkout's own requirements (the
        # default, D-TF-80) would run every requirement's tests on its
        # commits under --run-tests.
        no_requirements = self.dir / "no-requirements"
        no_requirements.mkdir()
        self.supervisor = supervisor = ScanSupervisor(
            repo=self.dir, scans_dir=self.scans,
            databases={"intelligence.db": self.dir / "intelligence.db",
                       "autobot.db": self.dir / "autobot.db"},
            code_root=ROOT, clock=self.clock,
            requirements=no_requirements)
        start = supervisor.start(driver)
        self.assertIsNotNone(start, supervisor.errors)
        start.pop("process").wait()
        driver.close()
        self.driver = None
        end = supervisor.finish()
        self.assertIsNotNone(end, supervisor.errors)
        for entry, freeze in ((start, "holder-boundary"),
                              (end, "lease-absent")):
            folder = Path(entry["folder"])
            log = (folder / "runner.log").read_text(errors="replace")
            done = json.loads((folder / "runner.json").read_text(
                encoding="utf-8"))
            self.assertEqual(done["exit"], 0, log[-3000:])
            scan = json.loads((folder / "facts" / "scan.json").read_text(
                encoding="utf-8"))
            self.assertEqual(scan["freeze"]["class"], freeze)
            self.assertEqual(scan["request"]["reason"], entry["reason"])
            summary = (folder / "summary.txt").read_text(encoding="utf-8")
            self.assertIn("integrity failures: 0", summary)
            self.assertIn("snapshot freeze: %s" % freeze, summary)
            self.assertIn("SNAPSHOT_FREEZE        PASS", summary)
        done = json.loads((Path(end["folder"]) / "runner.json").read_text(
            encoding="utf-8"))
        self.assertEqual(Path(done["previous"]).name,
                         Path(start["folder"]).name)
        index = (self.scans / "index.jsonl").read_text(
            encoding="utf-8").splitlines()
        self.assertEqual(len(index), 2)


class LifecycleTests(_Case):
    """B26: the ending, the code and the generation a scan follows are
    recorded; failures stay beside the run."""

    def test_the_end_scan_records_how_the_run_ended(self):
        for ending in ("stable", "timeout", "restart",
                       "error: RuntimeError: boom"):
            with self.subTest(ending):
                driver, supervisor = self._driver(), self._supervisor()
                supervisor.start(driver)
                driver.close()
                self.driver = None
                entry = supervisor.finish(ending=ending)
                self.assertEqual(self._request(entry)["ending"], ending)
                start = self._request(self.spawned[-2])
                self.assertIsNone(start["ending"])
                supervisor.close()
                self.supervisor = None

    def test_an_error_in_the_run_still_takes_the_end_scan(self):
        driver, supervisor = self._driver(), self._supervisor()
        supervisor.start(driver)
        real = cli._engineer_run

        def failing(args, box):
            box["verify"] = supervisor
            driver.close()
            raise RuntimeError("no stable state")

        cli._engineer_run = failing
        try:
            with self.assertRaises(RuntimeError):
                cli.cmd_engineer(Namespace())
        finally:
            cli._engineer_run = real
        self.driver = None
        self.supervisor = None  # cmd_engineer closed it
        end = self.spawned[-1]
        self.assertEqual(end["reason"], "end")
        self.assertEqual(self._request(end)["ending"],
                         "error: RuntimeError: no stable state")

    def test_an_error_after_a_stable_round_is_the_ending(self):
        # --authorize-publication runs another round after a stable one;
        # an error in it ends the run, whatever the first round said.
        driver, supervisor = self._driver(), self._supervisor()
        supervisor.start(driver)
        real = cli._engineer_run

        def stable_then_failing(args, box):
            box["verify"] = supervisor
            box["ending"] = "stable"
            driver.close()
            raise RuntimeError("the second round failed")

        cli._engineer_run = stable_then_failing
        try:
            with self.assertRaises(RuntimeError):
                cli.cmd_engineer(Namespace())
        finally:
            cli._engineer_run = real
        self.driver = None
        self.supervisor = None  # cmd_engineer closed it
        self.assertEqual(self._request(self.spawned[-1])["ending"],
                         "error: RuntimeError: the second round failed")

    def test_a_half_written_index_line_is_passed_over(self):
        self.scans.mkdir(parents=True)
        (self.scans / "index.jsonl").write_text(json.dumps(
            {"scan_id": "s1", "generation_id": "gen:1"}) + "\n" +
            '{"scan_id": "s2", "gener', encoding="utf-8")
        driver, supervisor = self._driver(), self._supervisor()
        request = self._request(supervisor.start(driver))
        self.assertEqual(request["previous"],
                         {"scan_id": "s1", "generation_id": "gen:1"})

    def test_a_scan_that_cannot_be_started_is_recorded_and_the_run_goes_on(
            self):
        driver, supervisor = self._driver(), self._supervisor()

        def broken(argv, log_path, cwd):
            raise OSError("no such interpreter")

        supervisor._spawn = broken
        result = self._run(driver, supervisor)
        self.assertTrue(result["stable"])
        self.assertIn("no such interpreter",
                      result["verification"]["errors"][0]["error"])

    def test_a_failed_verification_is_its_own_status(self):
        self.exit_code = 1
        driver, supervisor = self._driver(), self._supervisor()
        self._run(driver, supervisor)
        driver.close()
        self.driver = None
        entry = supervisor.finish(ending="stable")
        self.assertEqual(entry["exit"], 1)
        self.assertEqual(supervisor.report()["scans"][-1]["exit"], 1)

    def test_the_supervisor_only_ever_reads_the_live_databases(self):
        # Authority decisions cannot change with a scan: the supervisor's
        # every connection to the live databases is read-only.
        opened = []

        class _Watched:
            """The sqlite3 module as the supervisor sees it, with every
            connection it opens written down."""

            def __getattr__(self, name):
                return getattr(sqlite3, name)

            def connect(self, target, *args, **kwargs):
                opened.append(str(target))
                return sqlite3.connect(target, *args, **kwargs)

        driver, supervisor = self._driver(), self._supervisor()
        scan_supervisor.sqlite3 = _Watched()
        try:
            once = []

            def on_step(report):
                if not once:
                    once.append(True)
                    self.clock.advance(601)
                    self._new_fact()
                    for entry in self.spawned:
                        entry["process"].running = False

            self._run(driver, supervisor, on_step=on_step)
        finally:
            scan_supervisor.sqlite3 = sqlite3
        live = [t for t in opened if "snapshots" not in t]
        self.assertTrue(live)
        self.assertTrue(all("mode=ro" in t for t in live), live)

    def test_a_restart_names_the_generation_it_follows(self):
        self.scans.mkdir(parents=True)
        (self.scans / "index.jsonl").write_text(json.dumps(
            {"scan_id": "drv-before-end",
             "generation_id": "gen:sha256:" + "a" * 64}) + "\n",
            encoding="utf-8")
        driver, supervisor = self._driver(), self._supervisor()
        request = self._request(supervisor.start(driver))
        self.assertEqual(request["previous"], {
            "scan_id": "drv-before-end",
            "generation_id": "gen:sha256:" + "a" * 64})
        self.assertRegex(request["code"]["tree"] or "", r"^[0-9a-f]{40}$")

    def test_the_pair_is_bounded_before_and_after_its_copies(self):
        driver, supervisor = self._driver(), self._supervisor()
        pair = self._request(supervisor.start(driver))["guard"]["pair"]
        self.assertEqual(pair["result"], "STABLE")
        self.assertEqual(pair["pre"], pair["post"])
        self.assertEqual(set(pair["pre"]), set(scan_supervisor.DATABASES))


class FlagTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "repo"
        self.root.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def _args(self, **kw):
        values = {"verify": True, "verify_dir": None, "root": self.root}
        values.update(kw)
        return Namespace(**values)

    def test_verify_needs_a_scans_folder(self):
        with self.assertRaises(ConfigError):
            cli._verification(self._args(), Namespace(clock=None))

    def test_the_scans_folder_stays_outside_the_repository(self):
        with self.assertRaises(ConfigError):
            cli._verification(self._args(verify_dir=self.root / "scans"),
                              Namespace(clock=None))

    def test_the_scans_folder_may_come_from_config(self):
        scans = Path(self.tmp.name) / "scans"
        (self.root / "config.local.toml").write_text(
            "[verification]\nscans_dir = '%s'\n" % scans.as_posix(),
            encoding="utf-8")
        supervisor = cli._verification(self._args(), Namespace(clock=None))
        try:
            self.assertEqual(supervisor.scans_dir, scans)
        finally:
            supervisor.close()

    def test_without_the_flag_there_is_no_supervisor(self):
        self.assertIsNone(cli._verification(self._args(verify=False),
                                            Namespace(clock=None)))


class _HeldLock:
    """The scans folder's lock held the way a scan runner holds it."""

    def __init__(self, path):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "scan_run", str(ROOT / "verification" / "scan" / "run.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.lock = module.Lock(str(path))
        if not self.lock.take(0):
            raise AssertionError("the lock is already held")

    def release(self):
        self.lock.release()


if __name__ == "__main__":
    unittest.main()
