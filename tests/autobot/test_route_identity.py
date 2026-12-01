"""D-TF-77 (work order 2026-12-01, phase 3): the ASSIGNED identity of a
route's developer instructions is named on the route an assignment records,
beside the text its native arguments carry.

One sentence per test.
"""

import json
import unittest

from intelligence.routing import (
    instruction_arguments, instruction_identity, instructions_in_args)
from intelligence.taskforce import Taskforce

TEXT = "Use gateRun for every command.\nYour workspace is {workspace}."


class AssignedIdentityTests(unittest.TestCase):

    def _view(self, args):
        return {"route_name": "luna-6-max", "provider": "codex",
                "model": "gpt-6-luna", "effort": "max", "served_as": None,
                "provider_args": args}

    def test_the_text_a_route_stages_is_read_back_from_its_arguments(self):
        args = ["--sandbox", "workspace-write"] + instruction_arguments(TEXT)
        self.assertEqual(instructions_in_args(args), TEXT)

    def test_the_route_record_names_the_instructions_it_carries(self):
        route = Taskforce._route_of(self._view(
            ["--sandbox", "workspace-write"] + instruction_arguments(TEXT)))
        self.assertEqual(route["instructions"], instruction_identity(TEXT))
        self.assertTrue(route["instructions"]["sha256"].startswith(
            "sha256:"))

    def test_a_route_with_no_instructions_names_none(self):
        route = Taskforce._route_of(self._view(["--model", "x"]))
        self.assertNotIn("instructions", route)
        self.assertIsNone(instructions_in_args(None))

    def test_the_last_setting_counts_and_a_malformed_one_is_passed_over(self):
        args = (instruction_arguments("first") + ["-c",
                "developer_instructions=not json"]
                + instruction_arguments("second"))
        self.assertEqual(instructions_in_args(args), "second")
        self.assertEqual(instructions_in_args(
            ["-c", "developer_instructions=" + json.dumps(["x"])]), None)


if __name__ == "__main__":
    unittest.main()
