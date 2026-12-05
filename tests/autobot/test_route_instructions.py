"""A route's own prompt: the driver's configuration tells a Codex session
how its session works here, before its task.

A Luna (Codex) session used to start with nothing and work its way in: it
learned the command gate by being refused, probed its script runtime for a
hash library it does not have, and wrote SHA-256 itself. Production,
2026-11-30: run 1's four sessions were refused 380 times for 435 admitted
commands; the one that hashed before it ran was refused 11 times for 143.
What a session ends up knowing is the same for every session of the route,
so the route says it: ``developer_instructions`` on a Codex route in
config.toml is handed to Codex as its own setting of that name, which Codex
re-sends after every compaction. These tests pin:

- ``routing``: the key is text, on a provider that has the setting, free of
  names in braces no session can fill; it travels as one native argument
  whose value is a TOML basic string, and a route without it is what it was;
- the catalog and the escalation route: only that route's workers carry it;
- ``AutoSwarmTransport``: the text never rides the provider's command line
  (the launcher is a cmd.exe script: 8,191 characters, and <, >, | and &
  are its own; the first probe ended "The command line is too long."). It
  is written as the configuration layer Codex reads from the session's own
  working directory, its placeholders filled and escaped for the string
  they sit in, so a Windows path survives; a shared workspace or a
  checkout's own layer is never written; every other argument is filled as
  before;
- end to end: the session is staged with the instructions, the route
  recorded with the assignment holds them, and the launched prompt, the
  contract's own bytes, has none of them;
- the configured text: it loads, fits a command line, and its hash function
  and gate helper, run as a session would run them, agree with hashlib and
  with what the gate's hook checks.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from autobot.autoswarm_transport import AutoSwarmTransport
from contract_library import compute_tiers
from intelligence import ChiefEngineerPolicy, compile_proposal
from intelligence import runtime as runtime_module
from intelligence.routing import (
    DEVELOPER_INSTRUCTION_PROVIDERS,
    INSTRUCTIONS_SETTING,
    RoutingError,
    RoutingPolicy,
    instruction_arguments,
    instruction_identity,
)
from intelligence.runtime import _load_config, build_pool
from test_autonomous_pilot import result
from test_autoswarm_transport import _MockStore, _Recorder
from test_model_routing import LUNA_ARGS, RoutingTestCase, routing_config
from test_taskforce_orchestration import investigate

ROOT = Path(__file__).resolve().parents[2]

TEXT = ("You are on the Luna route.\n"
        "Write gate files in {gate_pending} and say \"bash\".\n"
        "Your directory is {workspace}; a path is C:\\a\\b.\n"
        "const out = await run({ cmd: cmd });")


def told(text=TEXT, **route):
    """The production routing table with the Luna route saying ``text``."""
    config = routing_config()
    config["routing"]["routes"]["luna-6-max"][INSTRUCTIONS_SETTING] = text
    config["routing"]["routes"]["luna-6-max"].update(route)
    return config


def toml_value(argument):
    """The string a ``key="..."`` setting holds, read as Codex reads it: by
    a TOML parser."""
    key, _sep, value = argument.partition("=")
    return runtime_module.tomllib.loads("%s = %s" % (key, value))[key]


class RouteKeyTests(unittest.TestCase):
    """What configuration may say, and how it is handed over."""

    def test_a_codex_route_hands_its_text_over_as_one_native_setting(self):
        self.assertEqual(DEVELOPER_INSTRUCTION_PROVIDERS, ("codex",))
        route = RoutingPolicy.from_config(told()["routing"]).route(
            "luna-6-max")
        self.assertEqual(route[INSTRUCTIONS_SETTING], TEXT)
        self.assertEqual(route["provider_args"][:len(LUNA_ARGS)], LUNA_ARGS)
        flag, setting = route["provider_args"][len(LUNA_ARGS):]
        self.assertEqual(flag, "-c")
        self.assertTrue(setting.startswith("developer_instructions=\""))
        self.assertEqual([flag, setting], instruction_arguments(TEXT))
        # One line on a command line, and the same text once parsed.
        self.assertNotIn("\n", setting)
        self.assertEqual(toml_value(setting), TEXT)

    def test_a_route_without_the_key_is_what_it_was(self):
        policy = RoutingPolicy.from_config(routing_config()["routing"])
        route = policy.route("luna-6-max")
        self.assertNotIn(INSTRUCTIONS_SETTING, route)
        self.assertEqual(route["provider_args"], LUNA_ARGS)
        self.assertEqual(policy.instructions(), {})

    def test_line_ends_are_one_convention_and_the_ends_are_trimmed(self):
        route = RoutingPolicy.from_config(
            told("\r\n  one\r\ntwo\rthree\tx  \n")["routing"]).route(
                "luna-6-max")
        self.assertEqual(route[INSTRUCTIONS_SETTING], "one\ntwo\nthree\tx")

    def test_only_a_provider_that_has_the_setting_can_carry_it(self):
        config = routing_config()
        config["routing"]["routes"]["opus-4-6-1m"][INSTRUCTIONS_SETTING] = \
            "Read with commands."
        with self.assertRaises(RoutingError) as raised:
            RoutingPolicy.from_config(config["routing"])
        message = str(raised.exception)
        self.assertIn("[routing.routes.opus-4-6-1m]", message)
        self.assertIn("codex", message)
        self.assertIn("claude-code", message)

    def test_the_text_must_be_text_a_command_line_can_carry(self):
        for value, message in (("", "non-empty text"),
                               ("   \n ", "non-empty text"),
                               (7, "non-empty text"),
                               (["a"], "non-empty text"),
                               ("a\x00b", "U+0000"),
                               ("a\x1bb", "U+001B"),
                               ("a\x7fb", "U+007F")):
            with self.assertRaises(RoutingError) as raised:
                RoutingPolicy.from_config(told(value)["routing"])
            self.assertIn(message, str(raised.exception))
            self.assertIn("developer_instructions", str(raised.exception))

    def test_a_name_in_braces_must_be_one_a_session_can_fill(self):
        """F-TF-28, for the text as for every argument: a name in braces
        that no session fills would reach the provider as literal text.
        JavaScript written without such forms is left alone."""
        for token in ("{cmd}", "{3}", "{Workspace}", "{gate-pending}"):
            with self.assertRaises(RoutingError) as raised:
                RoutingPolicy.from_config(
                    told("Run it: %s" % token)["routing"])
            self.assertIn(token, str(raised.exception))
            self.assertIn("{gate_pending}", str(raised.exception))
        allowed = ("{repo_git} {gate_pending} {gate_pending_real}"
                   " {workspace} {gate_ids}\nf({ cmd: cmd }); g({});\n"
                   "function h(x) { return x; }\n@{\ndata='x'\n}")
        route = RoutingPolicy.from_config(told(allowed)["routing"]).route(
            "luna-6-max")
        self.assertEqual(route[INSTRUCTIONS_SETTING], allowed)

    def test_a_route_says_it_once(self):
        args = list(LUNA_ARGS) + ["-c", "developer_instructions=\"x\""]
        with self.assertRaises(RoutingError) as raised:
            RoutingPolicy.from_config(told(provider_args=args)["routing"])
        self.assertIn("says it once", str(raised.exception))

    def test_the_policy_names_what_each_route_tells_its_sessions(self):
        policy = RoutingPolicy.from_config(told()["routing"])
        expected = "sha256:" + hashlib.sha256(
            TEXT.encode("utf-8")).hexdigest()
        self.assertEqual(policy.instructions(), {"luna-6-max": {
            "provider": "codex", "sha256": expected,
            "characters": len(TEXT)}})
        self.assertEqual(instruction_identity(TEXT),
                         {"sha256": expected, "characters": len(TEXT)})
        described = {r["name"]: r for r in policy.describe()["routes"]}
        self.assertEqual(described["luna-6-max"][INSTRUCTIONS_SETTING], TEXT)
        self.assertNotIn(INSTRUCTIONS_SETTING, described["opus-4-6-1m"])

    def test_escalated_work_runs_without_the_default_routes_text(self):
        policy = RoutingPolicy.from_config(told()["routing"])
        self.assertIn(instruction_arguments(TEXT)[1],
                      policy.resolve("default")["provider_args"])
        escalated = policy.resolve("escalation")
        self.assertEqual(escalated["provider"], "claude-code")
        self.assertFalse([a for a in escalated["provider_args"]
                          if "developer_instructions" in a])

    def test_the_catalog_gives_the_text_to_that_routes_workers_only(self):
        config = told()
        config["specialists"] = {
            "alpha": {"offers": ["research:investigator"]},
            "counsel": {"offers": ["architecture:builder"],
                        "route": "opus-4-6-1m"}}
        pool = build_pool(config)
        self.assertEqual(pool.profile("alpha")["provider_args"],
                         LUNA_ARGS + instruction_arguments(TEXT))
        self.assertEqual(pool.profile("counsel")["provider_args"], [])


class TransportTests(unittest.TestCase):
    """The text reaches the provider's command line as valid TOML, its
    placeholders filled from the session's own workspace."""

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        base = Path(self.tmpdir.name)
        self.home = base / "home"
        self.workspace = base / "ws"
        self.gate = base / "gate"
        self.home.mkdir()
        (self.workspace / ".git").mkdir(parents=True)
        (self.gate / "pending").mkdir(parents=True)
        self.store = _MockStore()
        self.projection = self.store.put(json.dumps({
            "engineering_context": {"guidance": "Read and report."}
        }).encode("utf-8"))
        self.transport = AutoSwarmTransport(
            self.store, str(self.home), str(self.workspace),
            gate_root=str(self.gate), autoswarm_argv=["autoswarm-x"])
        self.call_id = "call_" + "c" * 32
        self.pending = str(self.gate / "pending")

    def _manifest(self, provider="codex", model="gpt-6-luna"):
        return {"call_id": self.call_id, "role": "investigator",
                "projection_address": self.projection,
                "provider_assignment": {"provider": provider,
                                        "model": model,
                                        "selected_by": "agent_factory"},
                "constraints": {
                    "finalization_class": "SOURCE_MODIFYING",
                    "evidence_requirements": ["EXECUTION_LIFECYCLE"]}}

    def _native(self, staged):
        self.transport.stage_session(self.call_id, staged, effort="max",
                                     provider="codex")
        recorder = _Recorder()
        with patch("autobot.autoswarm_transport.subprocess.run", recorder):
            self.transport.launch_manifest("sha256:" + "0" * 64,
                                           self._manifest())
        run = recorder.cli()[0]
        cwd = run[run.index("--cwd") + 1]
        native = [a[len("--provider-arg="):] for a in run
                  if a.startswith("--provider-arg=")]
        return native, cwd, recorder

    def _layer(self, cwd):
        return Path(cwd) / ".codex" / "config.toml"

    def _route_args(self, text=TEXT):
        return RoutingPolicy.from_config(told(text)["routing"]).route(
            "luna-6-max")["provider_args"]

    def test_the_text_becomes_the_sessions_project_layer(self):
        """The launcher's command line cannot carry it (cmd.exe: 8,191
        characters, and <, >, | and & are its own), so nothing of it is
        passed there: it is written as the configuration layer Codex reads
        from the session's own working directory."""
        native, cwd, recorder = self._native(self._route_args())
        self.assertEqual(native, LUNA_ARGS)
        self.assertFalse([a for a in recorder.cli()[0]
                          if "developer_instructions" in a])
        layer = self._layer(cwd).read_text(encoding="utf-8")
        self.assertEqual(layer.split("\n")[0],
                         AutoSwarmTransport.PROJECT_LAYER_MARK)
        # A Windows path is full of backslashes: read as TOML, the text
        # still names the real directories.
        self.assertIn("\\", self.pending)
        self.assertEqual(runtime_module.tomllib.loads(layer), {
            "developer_instructions": TEXT.replace(
                "{gate_pending}", self.pending).replace("{workspace}", cwd)})
        self.assertNotIn("{gate_pending}", layer)
        # Git is told to leave the layer out of the worktree's status.
        exclude = self.workspace / ".git" / "info" / "exclude"
        self.assertIn(".codex/",
                      exclude.read_text(encoding="utf-8").splitlines())
        # The prompt a Codex session is launched on is the contract's own
        # bytes after the transport's hand-off context: the text is no
        # part of it.
        self.assertTrue(recorder.inputs[-1].endswith("Read and report."))
        self.assertNotIn("Luna route", recorder.inputs[-1])

    IDS = "Count up: {gate_ids}-001, {gate_ids}-002."

    def test_a_sessions_gate_ids_begin_with_its_own_worktree(self):
        """D-TF-99: each session's ids begin with the name of the worktree
        made for it, so no two sessions begin one the same way."""
        seen = []
        for call in ("a", "b"):
            self.call_id = "call_" + call * 32
            _native, cwd, _recorder = self._native(
                self._route_args(self.IDS))
            layer = runtime_module.tomllib.loads(
                self._layer(cwd).read_text(encoding="utf-8"))
            own = Path(cwd).name
            self.assertTrue(own.startswith(
                AutoSwarmTransport.WORKTREE_PREFIX), own)
            self.assertEqual(layer, {"developer_instructions":
                                     "Count up: %s-001, %s-002."
                                     % (own, own)})
            seen.append(own)
        self.assertEqual(len(set(seen)), 2)

    def test_a_shared_workspace_begins_no_sessions_ids(self):
        # Its name is every session's that runs in it: the launch stops
        # rather than hand out ids two sessions would share.
        shared = self._manifest()
        shared["constraints"]["finalization_class"] = "READ_ONLY"
        self.transport.stage_session(self.call_id, ["--note={gate_ids}"],
                                     provider="codex")
        recorder = _Recorder()
        with patch("autobot.autoswarm_transport.subprocess.run", recorder):
            with self.assertRaises(RuntimeError) as raised:
                self.transport.launch_manifest("sha256:" + "0" * 64, shared)
        self.assertIn("{gate_ids}", str(raised.exception))
        self.assertEqual(recorder.cli(), [])

    def test_every_other_argument_is_filled_as_before(self):
        staged = ["-c", "roots=['{gate_pending}', '{workspace}']",
                  "--note=\"{workspace}\"",
                  "-c", "web_search=\"disabled\""]
        native, cwd, _recorder = self._native(staged)
        self.assertEqual(native, [
            "-c", "roots=['%s', '%s']" % (self.pending, cwd),
            "--note=\"%s\"" % cwd,
            "-c", "web_search=\"disabled\""])
        self.assertFalse(self._layer(cwd).exists())

    def _held(self, name, layer=None):
        """A call AutoSwarm already holds in a worktree of its own (a
        relaunch reuses it), with a configuration layer already there."""
        given = self.workspace / name
        (given / ".codex").mkdir(parents=True)
        if layer is not None:
            self._layer(given).write_text(layer, encoding="utf-8")
        record = self.home / "calls" / self.call_id / "task.json"
        record.parent.mkdir(parents=True, exist_ok=True)
        record.write_text(json.dumps({"call_id": self.call_id,
                                      "workspace": str(given)}),
                          encoding="utf-8")
        return given

    def test_a_relaunch_writes_its_own_layer_again(self):
        given = self._held("autobot-wt-first",
                           AutoSwarmTransport.PROJECT_LAYER_MARK
                           + "\ndeveloper_instructions=\"old\"\n")
        native, cwd, _recorder = self._native(self._route_args("New text."))
        self.assertEqual(cwd, str(given))
        self.assertEqual(native, LUNA_ARGS)
        self.assertEqual(
            runtime_module.tomllib.loads(
                self._layer(given).read_text(encoding="utf-8")),
            {"developer_instructions": "New text."})

    def test_a_checkouts_own_layer_is_never_written_over(self):
        own = "model = \"something\"\n"
        given = self._held("autobot-wt-first", own)
        self.transport.stage_session(self.call_id, self._route_args(),
                                     provider="codex")
        recorder = _Recorder()
        with patch("autobot.autoswarm_transport.subprocess.run", recorder):
            with self.assertRaises(RuntimeError) as raised:
                self.transport.launch_manifest("sha256:" + "0" * 64,
                                               self._manifest())
        self.assertIn("checkout's own configuration layer",
                      str(raised.exception))
        self.assertEqual(recorder.cli(), [])
        self.assertEqual(self._layer(given).read_text(encoding="utf-8"), own)

    def test_a_shared_workspace_cannot_carry_the_text(self):
        """A shared workspace is never written, and a session started
        without its route's text is not the session configured: the launch
        stops before the provider is started."""
        shared = self._manifest()
        shared["constraints"]["finalization_class"] = "READ_ONLY"
        self.transport.stage_session(self.call_id, self._route_args(),
                                     provider="codex")
        recorder = _Recorder()
        with patch("autobot.autoswarm_transport.subprocess.run", recorder):
            with self.assertRaises(RuntimeError) as raised:
                self.transport.launch_manifest("sha256:" + "0" * 64, shared)
        self.assertIn("no isolated worktree", str(raised.exception))
        self.assertEqual(recorder.cli(), [])
        self.assertFalse((self.workspace / ".codex").exists())

    def test_a_route_probe_carries_the_text_the_same_way(self):
        route = RoutingPolicy.from_config(told()["routing"]).route(
            "luna-6-max")
        recorder = _Recorder()
        with patch("autobot.autoswarm_transport.subprocess.run", recorder):
            launched = self.transport.probe_route(route, "Read and report.")
        self.assertFalse([a for a in recorder.cli()[0]
                          if "developer_instructions" in a])
        self.assertEqual(
            runtime_module.tomllib.loads(self._layer(
                launched["workspace"]).read_text(encoding="utf-8")),
            {"developer_instructions": TEXT.replace(
                "{gate_pending}", self.pending).replace(
                    "{workspace}", launched["workspace"])})

    def test_a_text_this_session_cannot_fill_stops_the_launch(self):
        bare = AutoSwarmTransport(self.store, str(self.home),
                                  str(self.workspace),
                                  autoswarm_argv=["autoswarm-x"])
        bare.stage_session(self.call_id, instruction_arguments(TEXT),
                           provider="codex")
        recorder = _Recorder()
        with patch("autobot.autoswarm_transport.subprocess.run", recorder):
            with self.assertRaises(RuntimeError) as raised:
                bare.launch_manifest("sha256:" + "0" * 64, self._manifest())
        self.assertIn("{gate_pending}", str(raised.exception))
        self.assertEqual(recorder.cli(), [])

    def test_the_text_is_never_handed_to_another_providers_session(self):
        """F-TF-28 holds for the text as for every argument."""
        self.transport.stage_session(
            self.call_id, instruction_arguments(TEXT), provider="codex")
        recorder = _Recorder()
        with patch("autobot.autoswarm_transport.subprocess.run", recorder):
            with self.assertRaises(RuntimeError) as raised:
                self.transport.launch_manifest(
                    "sha256:" + "0" * 64,
                    self._manifest(provider="claude-code", model="sonnet"))
        self.assertIn("is for provider codex", str(raised.exception))
        self.assertEqual(recorder.cli(), [])


class OneTask(ChiefEngineerPolicy):
    def plan(self, view):
        oid = view.objectives[0]["objective_id"]
        if not view.authority["sequences"]:
            return [investigate(view, oid, "A")]
        return []


class StagedSessionTests(RoutingTestCase):
    """End to end through the real Registry, Sequencer and Taskforce: the
    session is staged with the route's text, the assignment records it,
    and the contract knows nothing of it."""

    def setUp(self):
        RoutingTestCase.setUp(self)
        self.pool = build_pool(told())

    def test_the_session_is_staged_with_the_routes_text(self):
        self.transport.scripts = {"investigator": [result()]}
        self._run(OneTask())
        assignment = self._assignments()[0]
        self.assertEqual(assignment["outcome"], "VERIFIED_ACCEPTED")
        expected = LUNA_ARGS + instruction_arguments(TEXT)
        self.assertEqual(
            self.transport.session_args[assignment["call_id"]], expected)
        self.assertEqual(
            self.transport.session_provider[assignment["call_id"]], "codex")
        # Recorded with the assignment, so a relaunch repeats it.
        self.assertEqual(
            json.loads(assignment["execution"])["route"]["provider_args"],
            expected)

    def test_the_contract_knows_nothing_of_the_text(self):
        """The record, the manifest and the launched prompt carry none of
        it, and the contract digest is the one the proposal alone compiles
        to: the same work has the same contract whatever its route says."""
        self.transport.scripts = {"investigator": [result()]}
        self._run(OneTask())
        records = self._records()
        self.assertEqual(len(records), 1)
        record = json.loads(self.rt.store.get(self.rt.db.conn.execute(
            "SELECT content_address FROM records").fetchone()[
                "content_address"]))
        manifest = self._manifest(self._assignments()[0]["call_id"])
        projection = json.loads(
            self.rt.store.get(manifest["projection_address"]))
        for held in (record, manifest, projection):
            text = json.dumps(held)
            self.assertNotIn("Luna route", text)
            self.assertNotIn("developer_instructions", text)
        body = json.loads(self._rows(
            "SELECT body FROM proposals WHERE class = 'INVESTIGATE'")[0][
                "body"])
        _rd, digest, _rh = compute_tiers(
            compile_proposal(body, self.env, self.clock))
        self.assertEqual(digest, records[0]["contract_digest"])


class StartUpRecordTests(unittest.TestCase):
    """What a run prints and reports about its routes' texts."""

    def test_the_driver_names_each_text_by_its_hash(self):
        from intelligence.cli import _route_instructions

        class _Runtime:
            pool = build_pool(told())

        self.assertEqual(_route_instructions(_Runtime()), {"luna-6-max": dict(
            instruction_identity(TEXT), provider="codex")})

        class _Unrouted:
            pool = build_pool({"specialists": {"a": {
                "agent": "codex", "offers": ["research:investigator"]}}})

        self.assertEqual(_route_instructions(_Unrouted()), {})
        self.assertEqual(_route_instructions(object()), {})


SCRIPT = re.compile(r"^---- script ----\n(.*?)\n---- end ----$",
                    re.DOTALL | re.MULTILINE)

HARNESS = r"""
const stored = Object.create(null);
globalThis.store = (key, value) => { stored[key] = String(value); };
globalThis.load = (key) => stored[key];
const calls = [];
globalThis.tools = {
  apply_patch: async (patch) => { calls.push({ patch: patch }); return {}; },
  exec_command: async (asked) => {
    calls.push({ exec: asked });
    return { output: "OUT " + asked.cmd.length };
  },
};
const shown = [];
globalThis.text = (value) => { shown.push(String(value)); };
__FIRST__
const hash = eval("(" + load("sha256_src") + ")");
const run = eval("(" + load("gate_run_src") + ")");
const samples = __SAMPLES__;
const hashes = samples.map((s) => hash(s));
const PENDING = "C:\\gate\\pending";
const HERE = "C:\\ws\\autobot-wt-x";
const first = await run(tools, hash, {
  id: "20261130-unit-001", pending: PENDING, here: HERE,
  cmd: "Get-Content -Raw README.md",
  need: "n", expected: "e", means: "m", next: "x"
});
const data = "& 'C:\\cat\\Invoke-Catalog.ps1' query search 'it' --limit 2";
const cmd = "Invoke-RestMethod -Uri 'http://127.0.0.1:47338/term/tmx1/write' -Method Post -ContentType 'application/json' -Body (ConvertTo-Json -Compress @{\ndata='" + data.replace(/'/g, "''") + "'\nenter=(1 -eq 1)\n})";
const second = await run(tools, hash, {
  id: "20261130-unit-002", prev: "20261130-unit-001",
  pending: PENDING, here: HERE,
  cmd: cmd, data: data, terminal: "tmx1",
  need: "n", expected: "e", means: "m", next: "x"
});
const piped = await run(tools, hash, {
  id: "20261130-unit-003", prev: "20261130-unit-002",
  pending: PENDING, here: HERE, tier: 2,
  cmd: "Get-Content a.md | Select-Object -First 5",
  segments: ["Get-Content a.md", "Select-Object -First 5"],
  stop: ["The file is missing."],
  need: "n", expected: "e", means: "m", next: "x"
});
const judge = eval("(" + load("settled_src") + ")");
const E = String.fromCharCode(27), B = String.fromCharCode(7);
const mark = (kind, value) =>
  E + "]633;" + kind + (value === undefined ? "" : ";" + value) + B;
// A terminal buffer as the CODEAPI read returns it (measured on the B26
// production run's reads): finish, prompt start, a property, prompt end,
// the prompt and the echoed line, then the command line with its nonce,
// output start, the output.
const prompt = mark("D", "0") + mark("A") + mark("P", "Cwd=C:\\x5cws") +
  mark("B") + "PS C:\\ws> ";
const typed = "& 'C:\\cat\\Invoke-Catalog.ps1' query text 'it; that' --limit 2";
const escaped = typed.split("\\").join("\\x5c").split(";").join("\\x3b");
const nonce = "0a1b2c3d-0000-4000-8000-00000000abcd";
const earlier = "PS C:\\ws> " + mark("E", "old\\x5ccommand;" + nonce) +
  mark("C") + "old output\r\n";
const taken = earlier + prompt + "echo of the line" +
  mark("E", escaped + ";" + nonce) + mark("C");
const settledOut = {
  finished: judge(taken + "line one\r\nline two\r\n" + prompt, typed),
  failed: judge(taken + "no such record\r\n" + mark("D", "1") + mark("A") +
                mark("B") + "PS C:\\ws> ", typed),
  bare: judge(taken + "x" + mark("D") + mark("A"), typed),
  spaced: judge(taken + "x" + prompt,
                "  " + typed.split(" ").join("   ") + " "),
  noNonce: judge(earlier + prompt + mark("E", escaped) + mark("C") + "y" +
                 prompt, typed),
  again: judge(taken + "first" + prompt + mark("E", escaped + ";" + nonce) +
               mark("C") + "second" + prompt, typed),
  running: judge(taken + "half an out", typed),
  busyOther: judge(taken + "half an out", "another command"),
  absent: judge(earlier + prompt, typed),
  idle: judge(earlier + prompt),
  busy: judge(taken + "half"),
  empty: judge(""),
  refusal: judge("GATE REJECTED: no gate matches", typed),
  pouring: judge("output and more output, no prompt in sight", typed),
  long: judge("the end of a long output\r\n" + prompt, typed),
  longFailed: judge("the end\r\n" + mark("D", "1") + mark("A") + mark("B") +
                    "PS C:\\ws> ", typed),
};
console.log(JSON.stringify({ hashes, calls, shown, first, second, piped,
                             cmd, data, settledOut }));
"""


def _node():
    return os.environ.get("AUTOBOT_TEST_NODE") or shutil.which("node")


class ConfiguredTextTests(unittest.TestCase):
    """The text config.toml hands the Luna route's sessions."""

    @classmethod
    def setUpClass(cls):
        cls.config = _load_config(ROOT)
        cls.policy = RoutingPolicy.from_config(cls.config["routing"])
        cls.route = cls.policy.route("luna-6-max")
        cls.text = cls.route.get(INSTRUCTIONS_SETTING)

    def test_the_luna_route_tells_its_sessions_and_no_other_route_does(self):
        self.assertTrue(self.text)
        # Work order 7: the browser research route extends the Luna route,
        # so it carries the same text with its external research rules
        # added; the Opus route still carries none.
        self.assertEqual(list(self.policy.instructions()),
                         ["luna-6-max", "luna-6-max-browser"])
        browser = self.policy.route("luna-6-max-browser")[
            INSTRUCTIONS_SETTING]
        self.assertTrue(browser.startswith(self.text.rstrip("\n")))
        self.assertIn("EXTERNAL RESEARCH", browser)
        self.assertNotIn("EXTERNAL RESEARCH", self.text)
        self.assertEqual(self.route["provider"], "codex")
        self.assertEqual(self.route["provider_args"][-2:],
                         instruction_arguments(self.text))
        # The two directories a session cannot know before its first
        # command are filled for it; nothing machine-bound is written in.
        self.assertIn("{gate_pending}", self.text)
        self.assertIn("{workspace}", self.text)
        self.assertNotIn("C:\\Users", self.text)
        self.assertNotIn("47338", self.text)

    def test_it_says_what_a_session_otherwise_learns_by_refusal(self):
        for phrase in ("no crypto and no TextEncoder",
                       "SHA-256 of that text's UTF-8 bytes",
                       "<correlation_id>.gate.json",
                       "shell: bash",
                       "previous_correlation_id",
                       "data_sha256",
                       "enter=(1 -eq 1)",
                       "Never use a file name a refusal builds"):
            self.assertIn(phrase, self.text)

    def test_it_gives_each_session_gate_ids_of_its_own(self):
        """D-TF-99: two reviewers of the Engineer review proof took the id
        an earlier reviewer had used, and every command of theirs was
        refused. The text says how ids begin, filled for the session."""
        self.assertIn("Count up: {gate_ids}-001, {gate_ids}-002", self.text)
        self.assertNotIn("<your unit>", self.text)

    def test_the_contract_says_it_to_every_provider(self):
        from intelligence.prompts import compose_specialist_prompt
        for finalization_class, governed in (
                ("READ_ONLY", True), ("READ_ONLY", False),
                ("SOURCE_MODIFYING", True)):
            with self.subTest(finalization_class, governed=governed):
                prompt = compose_specialist_prompt(
                    "Read it.", finalization_class,
                    allowed_paths=["docs/notes/a.md"], governed=governed)
                self.assertIn("every id of yours begins with the name of the"
                              " last folder of your working directory",
                              prompt)

    def test_it_says_how_a_session_keeps_the_terminal_lent_to_it(self):
        """Three sessions of the B26 production run used the terminal lent
        to them and then made four of their own, each judging the terminal
        by eye. The text reads a terminal by its markers, and names the
        three cases a terminal of one's own is for: gone, held, deaf."""
        for phrase in ("KEEPING YOUR TERMINAL",
                       "It does not say the command ran",
                       "One command at a time",
                       "Commands above your first write are history",
                       "It is gone:", "It is held:", "It is deaf:",
                       "A terminal that is running your own command is"
                       " none of these",
                       "Never delete or close a terminal",
                       "Never make a terminal because you no longer"
                       " remember an id",
                       "store(\"terminal_id\", id)",
                       "NO SHELL MARKER IN THIS READ",
                       "read?tail=20000", "never a longer tail"):
            self.assertIn(phrase, self.text)
        for state in ("idle", "finished", "running", "busy", "long",
                      "absent"):
            self.assertIn("\n- %s" % state, self.text)
        # Nothing in it removes a terminal: a DELETE once took down the
        # window's extension host and every terminal in it (2026-11-28).
        self.assertNotIn("Method Delete", self.text)

    def test_it_gives_code_that_derives_and_checks_never_a_table(self):
        """The first probe session (2026-11-30) was given SHA-256's 64
        constants to copy and mistyped them three times; its first gate
        carried a wrong hash. The function derives its constants and is
        checked against two known digests before it is stored."""
        self.assertIsNone(re.search(r"(?:[0-9a-f]{8}[ ,]+){4}", self.text))
        self.assertIsNone(re.search(r"(?:0x[0-9a-f]{8}[ ,]+){2}", self.text))
        for phrase in ("Math.cbrt(n)", "Math.sqrt(n)",
                       "sha256 self-check failed",
                       "\"ba7816bf8f01cfea\"", "\"248d6a61d20638b8\""):
            self.assertIn(phrase, self.text)
        probe = "".join("abcdefghijklmnopq"[k:k + 4] for k in range(14))
        self.assertEqual(hashlib.sha256(b"abc").hexdigest()[:16],
                         "ba7816bf8f01cfea")
        self.assertEqual(
            hashlib.sha256(probe.encode("ascii")).hexdigest()[:16],
            "248d6a61d20638b8")

    def test_it_is_ascii_and_reads_back_as_the_same_text(self):
        self.text.encode("ascii")
        setting = instruction_arguments(self.text)[1]
        self.assertEqual(toml_value(setting), self.text)
        # As a line of the session's configuration layer too.
        self.assertEqual(
            runtime_module.tomllib.loads(
                AutoSwarmTransport.PROJECT_LAYER_MARK + "\n" + setting
                + "\n"), {"developer_instructions": self.text})

    def test_its_scripts_hash_and_gate_as_the_hook_checks(self):
        node = _node()
        if not node:
            self.skipTest("no node on PATH (or AUTOBOT_TEST_NODE) to run"
                          " the route's scripts")
        scripts = SCRIPT.findall(self.text)
        # The first script, every command, the terminal's write and read,
        # and YOUR MAIL's inbox read and outbox write (role mail, work
        # order 2026-12-01, the second; MailScriptTests runs those two).
        self.assertEqual(len(scripts), 6)
        samples = ["", "abc", "Get-Content -Raw .autobot\\inputs\\README.md",
                   "it's \"quoted\" and back\\slashed",
                   "caf\u00e9 \u2192 \u65e5\u672c \U0001F600",
                   "a" * 55, "a" * 56, "a" * 63, "a" * 64, "a" * 65,
                   "a" * 119, "a" * 120, "b" * 1000, "line\nline\ttab"]
        program = HARNESS.replace("__FIRST__", scripts[0]).replace(
            "__SAMPLES__", json.dumps(samples))
        done = subprocess.run(
            [node, "--input-type=module", "-"], input=program,
            capture_output=True, text=True, encoding="utf-8", timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        out = json.loads(done.stdout)

        def sha(value):
            return hashlib.sha256(value.encode("utf-8")).hexdigest()

        # gate_check.ps1 Get-Sha256: UTF-8 bytes, lowercase hex.
        self.assertEqual(out["hashes"], [sha(s) for s in samples])
        self.assertEqual(
            out["shown"], ["stored: sha256_src, gate_run_src, settled_src"])

        # settled: where the typed command stands in one terminal read,
        # from the shell's own markers. The B26 production run's sessions
        # judged that by eye, and three of them made terminals of their
        # own.
        got = out["settledOut"]
        self.assertEqual(got["finished"], {
            "state": "finished", "exit": 0,
            "output": "line one\r\nline two\r\n"})
        self.assertEqual(got["failed"], {
            "state": "finished", "exit": 1, "output": "no such record\r\n"})
        # A finish marker with no flag (an empty line was entered).
        self.assertEqual(got["bare"], {
            "state": "finished", "exit": None, "output": "x"})
        # Spacing is not the command; a marker without a nonce reads too;
        # the same command typed twice is read at its newest.
        self.assertEqual(got["spaced"]["state"], "finished")
        self.assertEqual(got["noNonce"], {
            "state": "finished", "exit": 0, "output": "y"})
        self.assertEqual(got["again"]["output"], "second")
        # Taken and not finished: the screen is unchanged, not dead.
        self.assertEqual(got["running"], {"state": "running"})
        self.assertEqual(got["busyOther"], {"state": "busy"})
        self.assertEqual(got["busy"], {"state": "busy"})
        # At its prompt: free to write, or it never took the command (the
        # read holds an older command's line and not this one).
        self.assertEqual(got["idle"], {"state": "idle"})
        self.assertEqual(got["absent"], {"state": "absent"})
        self.assertEqual(got["empty"], {"state": "idle"})
        # No shell marker at all: a refusal, a failed request, or output
        # with no prompt in sight. Never a reason to type.
        self.assertEqual(got["refusal"], {"state": "busy"})
        self.assertEqual(got["pouring"], {"state": "busy"})
        # A finish with no command line in the read: the output outgrew
        # it. Of one production session's 62 reads, 28 were of this kind
        # (it had asked for tails of 2,000 to 12,000 characters).
        self.assertEqual(got["long"], {
            "state": "long", "exit": 0,
            "output": "the end of a long output\r\n"})
        self.assertEqual(got["longFailed"], {
            "state": "long", "exit": 1, "output": "the end\r\n"})

        def gate_of(patch_text, name):
            lines = patch_text.split("\n")
            self.assertEqual(lines[0], "*** Begin Patch")
            self.assertEqual(
                lines[1], "*** Add File: C:\\gate\\pending\\%s.gate.json"
                % name)
            self.assertEqual(lines[-1], "*** End Patch")
            self.assertTrue(all(l.startswith("+") for l in lines[2:-1]))
            return json.loads("\n".join(l[1:] for l in lines[2:-1]))

        calls = out["calls"]
        self.assertEqual([sorted(c)[0] for c in calls],
                         ["patch", "exec"] * 3)
        plain = gate_of(calls[0]["patch"], "20261130-unit-001")
        command = "Get-Content -Raw README.md"
        self.assertEqual(calls[1]["exec"]["cmd"], command)
        self.assertEqual(plain["command"], command)
        self.assertEqual(plain["command_sha256"], sha(command))
        self.assertEqual(plain["working_directory"], "C:\\ws\\autobot-wt-x")
        self.assertEqual(plain["shell"], "bash")
        self.assertEqual(plain["schema_version"], "command-gate.v1")
        self.assertEqual((plain["risk_tier"], plain["multi_command"],
                          plain["segments"]), (1, False, [command]))
        self.assertIs(plain["new_chain"], True)
        self.assertNotIn("previous_correlation_id", plain)
        self.assertNotIn("data_sha256", plain)
        # Every base field the hook requires is there and non-empty
        # (gate_check.ps1's expected_schema_hint).
        for field in ("schema_version", "correlation_id", "created_utc",
                      "expires_utc", "command", "command_sha256",
                      "working_directory", "shell", "risk_tier",
                      "exit_capture", "multi_command", "segments", "need",
                      "expected", "actual_means", "next_logic",
                      "approval_boundary"):
            self.assertNotIn(plain[field], ("", None, []), field)
        self.assertRegex(plain["created_utc"],
                         r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertGreater(plain["expires_utc"], plain["created_utc"])

        write = gate_of(calls[2]["patch"], "20261130-unit-002")
        self.assertEqual(calls[3]["exec"]["cmd"], out["cmd"])
        self.assertEqual(write["command_sha256"], sha(out["cmd"]))
        self.assertEqual(write["previous_correlation_id"],
                         "20261130-unit-001")
        self.assertNotIn("new_chain", write)
        self.assertEqual((write["terminal_id"], write["enter"]),
                         ("tmx1", True))
        # The hook takes data from between its single quotes, each ''
        # read as ' (gate_check.ps1:874-876), and hashes that (:905).
        quoted = re.search(r"data='(.*)'\nenter=", out["cmd"],
                           re.DOTALL).group(1)
        self.assertEqual(quoted.replace("''", "'"), out["data"])
        self.assertEqual(write["data_sha256"], sha(out["data"]))
        self.assertIn("/term/tmx1/write", out["cmd"])

        piped = gate_of(calls[4]["patch"], "20261130-unit-003")
        self.assertEqual((piped["risk_tier"], piped["multi_command"]),
                         (2, True))
        self.assertEqual(piped["segments"],
                         ["Get-Content a.md", "Select-Object -First 5"])
        self.assertEqual(piped["stop_conditions"], ["The file is missing."])
        self.assertEqual(out["first"], "OUT %d" % len(command))


MAIL_HARNESS = r"""
const stored = Object.create(null);
globalThis.store = (key, value) => { stored[key] = String(value); };
globalThis.load = (key) => stored[key];
const calls = [];
globalThis.tools = {
  apply_patch: async (patch) => { calls.push({ patch: patch }); return {}; },
  exec_command: async (asked) => {
    calls.push({ exec: asked });
    return { output: "OUT " + asked.cmd.length };
  },
};
const shown = [];
globalThis.text = (value) => { shown.push(String(value)); };
__FIRST__
globalThis.sha256 = eval("(" + load("sha256_src") + ")");
globalThis.gateRun = eval("(" + load("gate_run_src") + ")");
globalThis.PENDING = "C:\\gate\\pending";
globalThis.HERE = "C:\\ws\\autobot-wt-x";
const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
for (const body of __MAIL__) {
  await new AsyncFunction(body)();
}
console.log(JSON.stringify({ calls, shown }));
"""


class MailScriptTests(unittest.TestCase):
    """YOUR MAIL in the Luna route's text (role mail, work order 2026-12-01,
    the second, phases 5 and 6): the inbox is read with the gate helper
    like any command, and a message is sent by writing one new file in the
    outbox with apply_patch, which takes no gate. Its two scripts, run as
    a session runs them, read the inbox's INDEX.json through a gate the
    hook would admit, and write an envelope the Taskforce's collector
    takes."""

    @classmethod
    def setUpClass(cls):
        config = _load_config(ROOT)
        policy = RoutingPolicy.from_config(config["routing"])
        cls.text = policy.route("luna-6-max").get(INSTRUCTIONS_SETTING)
        cls.section = cls.text.split("\nYOUR MAIL\n", 1)[1].split(
            "\nIF A COMMAND IS REFUSED\n", 1)[0]

    def test_it_says_where_mail_is_and_how_it_moves(self):
        for phrase in ("your inbox is .autobot\\inbox and your outbox"
                       " .autobot\\outbox",
                       "read INDEX.json",
                       "each with gateRun",
                       "Writing a file is not a shell command, so it takes"
                       " no gate",
                       "Write each message file once, under a new name",
                       "Never change a file in your inbox"):
            self.assertIn(phrase, self.section)
        mail_scripts = SCRIPT.findall(self.section)
        self.assertEqual(len(mail_scripts), 2)
        self.assertEqual(SCRIPT.findall(self.text)[-2:], mail_scripts)

    def test_its_scripts_read_the_inbox_and_send_what_the_collector_takes(
            self):
        node = _node()
        if not node:
            self.skipTest("no node on PATH (or AUTOBOT_TEST_NODE) to run"
                          " the route's scripts")
        from intelligence import mail as mail_lib

        first = SCRIPT.findall(self.text)[0]
        inbox, outbox = SCRIPT.findall(self.section)
        inbox = inbox.replace(
            '"<your last admitted correlation_id>"', '"20261201-mail-000"'
        ).replace('"<correlation_id>"', '"20261201-mail-001"')
        outbox = outbox.replace("<a new name>", "q1")
        program = MAIL_HARNESS.replace("__FIRST__", first).replace(
            "__MAIL__", json.dumps([inbox, outbox]))
        done = subprocess.run(
            [node, "--input-type=module", "-"], input=program,
            capture_output=True, text=True, encoding="utf-8", timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        out = json.loads(done.stdout)
        calls = out["calls"]
        self.assertEqual([sorted(c)[0] for c in calls],
                         ["patch", "exec", "patch"])

        def added(patch_text, path):
            lines = patch_text.split("\n")
            self.assertEqual(lines[0], "*** Begin Patch")
            self.assertEqual(lines[1], "*** Add File: " + path)
            self.assertEqual(lines[-1], "*** End Patch")
            self.assertTrue(all(l.startswith("+") for l in lines[2:-1]))
            return "\n".join(l[1:] for l in lines[2:-1])

        command = "Get-Content -Raw .autobot\\inbox\\INDEX.json"
        gate = json.loads(added(
            calls[0]["patch"],
            "C:\\gate\\pending\\20261201-mail-001.gate.json"))
        self.assertEqual(calls[1]["exec"]["cmd"], command)
        self.assertEqual(gate["command"], command)
        self.assertEqual(gate["command_sha256"], hashlib.sha256(
            command.encode("utf-8")).hexdigest())
        self.assertEqual(gate["previous_correlation_id"], "20261201-mail-000")
        self.assertEqual(gate["working_directory"], "C:\\ws\\autobot-wt-x")
        self.assertEqual((gate["risk_tier"], gate["multi_command"],
                          gate["segments"]), (1, False, [command]))

        # The file the outbox script writes, under the session's own
        # working directory, is an envelope the collector accepts as is.
        data = added(calls[2]["patch"],
                     "C:\\ws\\autobot-wt-x\\.autobot\\outbox\\q1.json")
        env, why = mail_lib.parse_envelope(data.encode("utf-8"))
        self.assertIsNone(why)
        self.assertEqual((env["type"], env["to"], env["subject"],
                          env["body"]),
                         ("QUESTION", "ENGINEER", "<a few words>",
                          "<your message>"))
        self.assertEqual(env["claimed"], {})
        self.assertEqual(out["shown"][-1], "written")


if __name__ == "__main__":
    unittest.main()
