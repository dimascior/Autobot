"""DIRECT's publication scope, an architectural fact (work order 5,
2026-12-03, section 18).

One sentence per test. The Coordinator realizes a DIRECT objective as one
TASK_CONTRACT node with no work profile and no planner; the bridge compiles
a node with no work profile READ_ONLY. So DIRECT work cannot create
source-modifying work under the registered profiles: nothing in a DIRECT
run plans a SOURCE_MODIFYING unit, and its unit never reaches the
publication boundary in production. The publication states a DIRECT run
would have, were its unit source-modifying, are proven by derivation here
and in test_publication_wait.py (a DIRECT run waits with no Delegator
outcome and no permits, PublicationWaitTests).
"""

import os
import tempfile
import unittest

import support  # noqa: F401  (puts src on the path)
from autobot.models import instant
from autobot.work_profile import WORK_PROFILES

from intelligence.coordinator import (
    CoordinatorService,
    DeclaredRealizationCoordinatorPolicy,
)
from intelligence.planstore import PlanStore
from intelligence.workstream_bridge import node_to_proposal


class _Clock:
    def now(self):
        import datetime
        return datetime.datetime(2026, 12, 3, 9, 0, 0)


class DirectScopeTests(unittest.TestCase):

    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.plan = PlanStore(self.path)
        self.now = instant(_Clock().now())

    def tearDown(self):
        self.plan.close()
        os.unlink(self.path)

    def _direct_node(self):
        self.plan.add_objective("obj-d", "Report what the module does.",
                                "operator", self.now, realization="DIRECT")
        service = CoordinatorService(
            self.plan, DeclaredRealizationCoordinatorPolicy(), _Clock())
        result = service.admit_objective("obj-d", self.now)
        self.assertEqual(result["run"]["mode"], "DIRECT")
        # As the driver does after the admission (driver.coordinator_admit).
        service.create_initial_node(result["run"],
                                    self.plan.objective("obj-d"), self.now)
        (node,) = self.plan.orchestration_nodes(
            result["run"]["orchestration_id"])
        return dict(node)

    def test_the_coordinators_direct_unit_has_no_work_profile(self):
        node = self._direct_node()
        self.assertEqual((node["node_key"], node["realization_kind"]),
                         ("direct-work", "TASK_CONTRACT"))
        self.assertIsNone(node.get("work_profile"))

    def test_a_unit_with_no_work_profile_compiles_read_only(self):
        proposal = node_to_proposal(dict(self._direct_node(),
                                         objective_id="obj-d"),
                                    "Report what the module does.")
        self.assertEqual(proposal["class"], "INVESTIGATE")
        self.assertNotIn("finalization_class", proposal["requirement"])

    def test_only_a_planned_profile_makes_work_source_modifying(self):
        """Source-modifying work comes from a profile a planner sets on a
        unit (ENGINEERING, GENERAL_OPERATION); DIRECT has no planner."""
        modifying = sorted(name for name, p in WORK_PROFILES.items()
                           if p["default_finalization_class"]
                           == "SOURCE_MODIFYING")
        self.assertEqual(modifying, ["ENGINEERING", "GENERAL_OPERATION"])
        node = dict(self._direct_node(), objective_id="obj-d",
                    work_profile="ENGINEERING")
        proposal = node_to_proposal(node, "Change the module.")
        self.assertEqual(proposal["class"], "CREATE_TASK")
        self.assertEqual(proposal["requirement"]["finalization_class"],
                         "SOURCE_MODIFYING")


if __name__ == "__main__":
    unittest.main()
