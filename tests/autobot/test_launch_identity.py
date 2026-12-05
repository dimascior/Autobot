"""D-TF-80: a launch's identities — the code it runs, the data root it
runs against, the configuration it runs on and the requirements that judge
it — recorded before its first step (work order 2026-12-01, phase 4).

``--config FILE`` names a frozen effective configuration: the launch then
runs on that file alone and its record names it; without it the root's
config.toml and config.local.toml are read as before.
"""

import json
import os
import shutil
import sys
import tempfile
import unittest
from argparse import Namespace
from datetime import datetime, timezone
from pathlib import Path

from autobot import Store
from intelligence import cli, launch_identity, runtime
from intelligence.planstore import PlanStore
from intelligence.routing import RoutingPolicy

ROUTE_TEXT = "Read .autobot/GATE.md first.\nEvery command needs its gate."
BASE = """
[authority]
data_dir = "."

[routing]
default = "luna"

[routing.routes.luna]
agent = "codex"
model = "gpt-6-luna"
developer_instructions = '''%s'''
""" % ROUTE_TEXT
OVERLAY = """
[authority]
authority_db = "local-autobot.db"
"""


class _Clock:
    def now(self):
        return datetime(2026, 12, 1, 8, 0, 0, tzinfo=timezone.utc)


class _Runtime:
    def __init__(self, root):
        self.plan = PlanStore(os.path.join(root, "intelligence.db"))
        self.store = Store(os.path.join(root, "store"))
        self.clock = _Clock()


class _Case(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        launch_identity.use_effective(None)
        self.addCleanup(launch_identity.use_effective, None)
        with open(os.path.join(self.root, "config.toml"), "w",
                  encoding="utf-8") as fh:
            fh.write(BASE)
        with open(os.path.join(self.root, "config.local.toml"), "w",
                  encoding="utf-8") as fh:
            fh.write(OVERLAY)

    def _effective(self, name="effective.json", config=None):
        path = os.path.join(self.root, "frozen", name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        config = config if config is not None else {
            "authority": {"data_dir": "."},
            "routing": {"default": "luna", "routes": {"luna": {
                "agent": "codex", "model": "gpt-6-luna",
                "developer_instructions": ROUTE_TEXT + "\nFrozen."}}}}
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(config, fh)
        return path, config


class ConfigurationTests(_Case):

    def test_without_an_effective_file_the_roots_files_are_merged(self):
        config = launch_identity.load(self.root)
        self.assertEqual(config["authority"], {
            "data_dir": ".", "authority_db": "local-autobot.db"})
        identity, data = launch_identity.configuration(self.root, config, {})
        self.assertEqual([s["role"] for s in identity["sources"]],
                         ["base", "overlay"])
        self.assertTrue(all(s["sha256"].startswith("sha256:")
                            for s in identity["sources"]))
        self.assertEqual(identity["effective_sha256"],
                         launch_identity.sha256_of(data))
        self.assertEqual(json.loads(data.decode("utf-8")), config)

    def test_an_effective_file_replaces_the_roots_files(self):
        path, config = self._effective()
        launch_identity.use_effective(path)
        self.assertEqual(launch_identity.load(self.root), config)
        identity, _data = launch_identity.configuration(
            self.root, launch_identity.load(self.root), {})
        self.assertEqual(identity["sources"], [{
            "role": "effective", "path": str(Path(path).resolve()),
            "sha256": launch_identity.sha256_of(
                Path(path).read_bytes())}])

    def test_the_runtime_runs_on_the_effective_file(self):
        path, config = self._effective()
        launch_identity.use_effective(path)
        self.assertEqual(runtime._load_config(Path(self.root)), config)
        self.assertEqual(cli._load_seed_config(Path(self.root)), config)

    def test_a_toml_effective_file_is_read_as_toml(self):
        path = os.path.join(self.root, "frozen.toml")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(BASE)
        launch_identity.use_effective(path)
        config = launch_identity.load(self.root)
        self.assertNotIn("authority_db", config["authority"])
        self.assertEqual(config["routing"]["routes"]["luna"][
            "developer_instructions"], ROUTE_TEXT)

    def test_the_effective_hash_is_of_the_canonical_bytes(self):
        one = {"b": 1, "a": {"y": [1, 2], "x": "é"}}
        two = {"a": {"x": "é", "y": [1, 2]}, "b": 1}
        first = launch_identity.configuration(self.root, one, {})[0]
        second = launch_identity.configuration(self.root, two, {})[0]
        self.assertEqual(first["effective_sha256"],
                         second["effective_sha256"])
        third = launch_identity.configuration(self.root, dict(one, b=2),
                                              {})[0]
        self.assertNotEqual(first["effective_sha256"],
                            third["effective_sha256"])

    def test_a_missing_effective_file_stops_the_command(self):
        argv = sys.argv
        sys.argv = ["autobot-authority", "--root", self.root, "--config",
                    os.path.join(self.root, "absent.json"), "bootstrap"]
        try:
            self.assertEqual(cli.main(), 1)
        finally:
            sys.argv = argv


class RecordTests(_Case):

    def _record(self, routes=None):
        rt = _Runtime(self.root)
        self.addCleanup(rt.plan.close)
        args = Namespace(root=Path(self.root), command="engineer",
                         config=None)
        policy = RoutingPolicy.from_config(launch_identity.load(
            self.root)["routing"])
        return rt, cli._record_launch(
            args, rt, policy.instructions() if routes is None else routes)

    def test_a_launch_records_its_four_identities_before_its_first_step(self):
        rt, launch = self._record()
        rows = launch_identity.launches(rt.plan)
        self.assertEqual([r["launch_id"] for r in rows],
                         [launch["launch_id"]])
        row = rows[0]
        self.assertEqual(row["command"], "engineer")
        self.assertEqual(row["started_utc"], "2026-12-01T08:00:00.000Z")
        # CODE: the checkout this code was loaded from, commit and tree.
        self.assertRegex(row["code"]["revision"] or "", r"^[0-9a-f]{40}$")
        self.assertRegex(row["code"]["tree"] or "", r"^[0-9a-f]{40}$")
        # DATA ROOT: the root and its databases.
        self.assertEqual(row["data"]["root"],
                         str(Path(self.root).resolve()))
        self.assertTrue(row["data"]["authority_db"].endswith(
            "local-autobot.db"))
        # CONFIGURATION: the bytes are in the store under their identity,
        # with the routing section's hash and each route's instructions.
        identity = row["configuration"]
        data = rt.store.get(row["configuration_address"])
        self.assertEqual(launch_identity.sha256_of(data),
                         identity["effective_sha256"])
        config = json.loads(data.decode("utf-8"))
        self.assertEqual(identity["routing_sha256"],
                         launch_identity.sha256_of(
                             launch_identity.canonical_bytes(
                                 config["routing"])))
        self.assertEqual(identity["routes"]["luna"]["characters"],
                         len(ROUTE_TEXT))
        # REQUIREMENTS: the code checkout's own requirement files.
        req = row["requirements"]
        self.assertTrue(req["folder"].endswith(os.path.join(
            ".verification", "requirements")))
        self.assertIn("D-TF-78.json", [n for n, _s in req["files"]])
        self.assertEqual(req["set_sha256"], launch_identity.sha256_of(
            launch_identity.canonical_bytes(req["files"])))

    def test_the_same_launch_recorded_twice_is_one_row(self):
        rt, launch = self._record()
        again = launch_identity.record(
            rt.plan, rt.store, launch["started_utc"], launch["code"],
            launch["data"], launch["configuration"],
            launch_identity.canonical_bytes(launch_identity.load(self.root)),
            launch["requirements"], command="engineer")
        self.assertEqual(again["launch_id"], launch["launch_id"])
        self.assertEqual(len(launch_identity.launches(rt.plan)), 1)

    def test_an_effective_launch_names_its_file_and_runs_on_it(self):
        path, config = self._effective()
        launch_identity.use_effective(path)
        _rt, launch = self._record()
        self.assertEqual([s["role"] for s in launch["configuration"][
            "sources"]], ["effective"])
        self.assertEqual(launch["configuration"]["effective_sha256"],
                         launch_identity.sha256_of(
                             launch_identity.canonical_bytes(config)))
        self.assertEqual(launch["configuration"]["routes"]["luna"][
            "characters"], len(ROUTE_TEXT + "\nFrozen."))
        # The root's own overlay was not read.
        self.assertTrue(launch["data"]["authority_db"].endswith(
            "autobot.db"))
        self.assertFalse(launch["data"]["authority_db"].endswith(
            "local-autobot.db"))


if __name__ == "__main__":
    unittest.main()
