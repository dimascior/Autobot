"""PROP-36 (DEC-46, requirement D-TF-78): parts declared when a unit is
planned, with durable identity, carried to the session that does them and
shown to the work that consumes them.

Design: autobot-support-and-mail-design-20261130.md §8, frozen at revision
3; work order 2026-12-01, phase 1. The Delegator declares a unit's
independent items as parts; each part keeps its identity through retries
and revisions; the session's frozen contract lists exactly its parts; the
assignment names them; a consumer and a review are given what became of
each input's parts; a plan is admitted only on a recorded budget
projection.

One sentence per test; runs are driven on the fake transport, as in
test_stuck_units.
"""

import json
import unittest

from intelligence import parts
from intelligence.prompts import (
    PARTS_HEADING, compose_specialist_prompt, frozen_specialist_prompt)

from test_completed_units import _on, _rejecting_review
from test_stuck_units import (
    _Case, _Delegator, _complete_when_done, _edge, _repair, _result,
    _review, _review_of, _unit)
from test_terminal_lease import _StagingTransport

_PARTS = [{"name": "inventory", "purpose": "List the catalog's tables.",
           "acceptance": "every table is named"},
          {"name": "counts", "purpose": "Count each table's rows.",
           "depends_on": ["inventory"]}]

_PLAN = [dict(_unit("catalog", "Read the catalog."), parts=_PARTS),
         _unit("synthesis", "Combine the findings.",
               capability="architecture", role="builder"),
         _edge("catalog", "synthesis"),
         _review_of("synthesis-review", "synthesis")]


class _MarkingTransport(_StagingTransport):
    """A session that marks the parts its contract was given: the first
    DONE, the others NOT_DONE."""

    def __init__(self, case):
        _StagingTransport.__init__(self)
        self.case = case

    def collect(self, call_id):
        result = _StagingTransport.collect(self, call_id)
        if result is None:
            return None
        ids = [p["part_id"] for p in self.case.parts_of_call(call_id)]
        if not ids:
            return result
        marks = ["%s %s DONE" % (parts.PART_MARK, ids[0])] + [
            "%s %s NOT_DONE: not reached" % (parts.PART_MARK, pid)
            for pid in ids[1:]]
        result = dict(result)
        result["artifact_bytes"] = (result["artifact_bytes"] or b"") + (
            "\n".join(marks) + "\n").encode("utf-8")
        return result


class _PartsCase(_Case):

    def setUp(self):
        _Case.setUp(self)
        self.transport = _MarkingTransport(self)

    def _proposal(self, binding):
        return json.loads(self.plan.proposal(binding["proposal_id"])["body"])

    def parts_of_call(self, call_id):
        """The declared parts the contract of ``call_id`` was given."""
        assignment = self.driver.taskforce.roster.assignment_by_call(call_id)
        binding = self.plan.authority_binding_for_sequence(
            assignment["sequence_id"])
        return self._proposal(binding).get("declared_parts") or []

    def _declared(self, key, ordinal=1):
        return self._proposal(self._bindings(key)[ordinal - 1]).get(
            "declared_parts") or []

    def _prompt(self, key, ordinal=1):
        """The prompt the Engineer freezes for the unit's contract. This
        harness's Engineer has no store and leaves prompts unfrozen, so
        the proposal it admitted is frozen here, by the same method."""
        body = self._proposal(self._bindings(key)[ordinal - 1])
        engineer = self.driver.engineer
        held, engineer.store = engineer.store, self.rt.store
        try:
            bound = engineer._freeze_prompt(body)
        finally:
            engineer.store = held
        return frozen_specialist_prompt(bound["requirement"], self.rt.store)

    def _part_ids(self, key, names):
        run = self._run()["orchestration_id"]
        return [parts.part_id(run, key, name) for name in names]

    def _assignment(self, key, ordinal=1):
        sequence = self._bindings(key)[ordinal - 1]["sequence_id"]
        row = self.plan.conn.execute(
            "SELECT * FROM project_assignments WHERE sequence_id = ?",
            (sequence,)).fetchone()
        return dict(row)

    def _call(self, key, ordinal=1):
        return self._assignment(key, ordinal)["call_id"]

    def _events(self, key, names):
        return parts.events(self.plan, self._part_ids(key, names))


class ValidationTests(unittest.TestCase):
    """A declaration is checked before anything is recorded."""

    def test_a_declaration_is_returned_in_canonical_form(self):
        declared, why = parts.validate_parts(
            [{"name": " inventory ", "purpose": "List  the\ntables.",
              "depends_on": "counts"}, "counts"])
        self.assertIsNone(why)
        self.assertEqual(declared, [
            {"name": "inventory", "purpose": "List the tables.",
             "depends_on": ["counts"]},
            {"name": "counts", "depends_on": []}])

    def test_a_name_must_be_a_short_lowercase_key(self):
        for name in ("Inventory", "has space", "", "x" * 49, None):
            declared, why = parts.validate_parts([{"name": name}])
            self.assertIsNone(declared)
            self.assertIn("short lowercase key", why)

    def test_a_name_declared_twice_is_refused(self):
        self.assertIn("declared twice",
                      parts.validate_parts(["a", "a"])[1])

    def test_a_dependency_must_be_a_declared_part(self):
        self.assertIn("does not declare", parts.validate_parts(
            [{"name": "a", "depends_on": ["b"]}])[1])

    def test_dependencies_may_not_form_a_cycle(self):
        self.assertIn("cycle", parts.validate_parts(
            [{"name": "a", "depends_on": ["b"]},
             {"name": "b", "depends_on": ["a"]}])[1])

    def test_a_takeover_names_a_unit_and_one_of_its_parts(self):
        self.assertIn("replaces", parts.validate_parts(
            [{"name": "a", "replaces": "catalog"}])[1])
        declared, why = parts.validate_parts(
            [{"name": "a", "replaces": " catalog / inventory "}])
        self.assertIsNone(why)
        self.assertEqual(declared[0]["replaces"], "catalog/inventory")

    def test_too_many_parts_are_refused(self):
        self.assertIn("at most", parts.validate_parts(
            ["p%d" % i for i in range(parts.MAX_PARTS + 1)])[1])

    def test_the_identity_is_the_run_the_unit_and_the_name(self):
        self.assertEqual(parts.part_id("run", "unit", "a"),
                         parts.part_id("run", "unit", "a"))
        self.assertNotEqual(parts.part_id("run", "unit", "a"),
                            parts.part_id("run", "other", "a"))

    def test_the_last_mark_for_a_part_counts(self):
        a, b = "pt_" + "a" * 32, "pt_" + "b" * 32
        marks = parts.part_marks(
            "text\n%s %s NOT_DONE: later\n- `%s %s DONE`\n%s %s NOT_DONE:"
            " no source\n%s pt_short DONE\n"
            % (parts.PART_MARK, a, parts.PART_MARK, a, parts.PART_MARK, b,
               parts.PART_MARK))
        self.assertEqual(marks[a], {"mark": "DONE", "reason": ""})
        self.assertEqual(marks[b], {"mark": "NOT_DONE",
                                    "reason": "no source"})
        self.assertEqual(len(marks), 2)


class ContractTests(unittest.TestCase):
    """The session's frozen contract lists exactly its unit's parts."""

    declared = [{"part_id": "pt_" + "1" * 32, "name": "inventory",
                 "purpose": "List the tables.", "depends_on": []},
                {"part_id": "pt_" + "2" * 32, "name": "counts",
                 "acceptance": "a count per table",
                 "depends_on": ["inventory"]}]

    def test_the_contract_names_each_part_and_the_line_it_must_carry(self):
        prompt = compose_specialist_prompt(
            "Read the catalog.", "READ_ONLY", governed=True, research=True,
            declared_parts=self.declared)
        self.assertIn(PARTS_HEADING, prompt)
        self.assertIn('1. %s "inventory". Purpose: List the tables.'
                      % self.declared[0]["part_id"], prompt)
        self.assertIn("After: inventory", prompt)
        self.assertIn("%s <part id> DONE" % parts.PART_MARK, prompt)
        self.assertTrue(prompt.rstrip().endswith("--- END PARTS ---"))

    def test_a_contract_with_no_parts_is_unchanged(self):
        for declared in (None, []):
            self.assertEqual(
                compose_specialist_prompt("Read it.", "READ_ONLY",
                                          declared_parts=declared),
                compose_specialist_prompt("Read it.", "READ_ONLY"))

    def test_source_modifying_marks_come_before_its_final_line(self):
        prompt = compose_specialist_prompt(
            "Change it.", "SOURCE_MODIFYING", allowed_paths=["a.py"],
            declared_parts=self.declared)
        self.assertIn("In your final response BEFORE the final JSON line",
                      prompt)
        self.assertLess(prompt.index(PARTS_HEADING),
                        prompt.index("SOURCE_MODIFYING EXECUTION CONTRACT"))


class DeclarationFlowTests(_PartsCase):
    """A planned unit's parts, from the decision to the consumer."""

    def _drive_plan(self):
        self._drive(_Delegator(_PLAN, _complete_when_done), {
            "investigator": [_result(b"catalog result\n")],
            "builder": [_result(b"synthesis result\n")],
            "reviewer": [_review()]}, halt=False)

    def test_each_part_is_recorded_with_its_decision_and_reasoning(self):
        self._drive_plan()
        node = self._nodes()["catalog"]
        rows = parts.node_parts(self.plan, node["node_id"])
        ids = self._part_ids("catalog", ["inventory", "counts"])
        self.assertEqual([r["part_id"] for r in rows], ids)
        created = [r for r in self._applied("CREATE_NODE")
                   if r.get("node_key") == "catalog"][0]
        self.assertEqual(created["parts"], ids)
        reasoning = self.plan.conn.execute(
            "SELECT input_digest FROM orchestration_reasoning WHERE"
            " application_results LIKE ?",
            ("%" + created["decision_id"] + "%",)).fetchone()[0]
        for row in rows:
            self.assertEqual(row["created_by_decision"],
                             created["decision_id"])
            self.assertEqual(row["created_by_reasoning"], reasoning)
            self.assertEqual(row["node_id"], node["node_id"])
            self.assertEqual(row["status"], "ACTIVE")
        self.assertEqual(rows[1]["definition"]["depends_on"], ["inventory"])

    def test_the_parts_are_bound_and_assigned_with_their_unit(self):
        self._drive_plan()
        binding = self._bindings("catalog")[0]
        assignment = self._assignment("catalog")
        events = self._events("catalog", ["inventory", "counts"])
        bound = [e for e in events if e["event"] == "BOUND"]
        assigned = [e for e in events if e["event"] == "ASSIGNED"]
        self.assertEqual(len(bound), 2)
        self.assertEqual({e["binding_id"] for e in bound},
                         {binding["binding_id"]})
        self.assertEqual({e["sequence_id"] for e in bound},
                         {binding["sequence_id"]})
        self.assertEqual({e["assignment_id"] for e in assigned},
                         {assignment["assignment_id"]})
        execution = json.loads(assignment["execution"])
        self.assertEqual(execution["declared_parts"], self._part_ids(
            "catalog", ["inventory", "counts"]))

    def test_the_session_is_given_exactly_its_units_parts(self):
        self._drive_plan()
        ids = self._part_ids("catalog", ["inventory", "counts"])
        declared = self._declared("catalog")
        self.assertEqual([p["part_id"] for p in declared], ids)
        self.assertEqual(declared[1]["depends_on"], ["inventory"])
        self.assertEqual(self._declared("synthesis"), [])
        catalog = self._prompt("catalog")
        for pid in ids:
            self.assertIn(pid, catalog)
        self.assertIn(PARTS_HEADING, catalog)
        self.assertNotIn(PARTS_HEADING, self._prompt("synthesis"))
        self.assertNotIn(PARTS_HEADING, self._prompt("synthesis-review"))

    def test_a_consumer_is_given_what_became_of_its_inputs_parts(self):
        self._drive_plan()
        inventory, counts = self._part_ids("catalog", ["inventory", "counts"])
        execution = json.loads(self._assignment("synthesis")["execution"])
        unit = execution["parts_view"]["units"][0]
        self.assertEqual(unit["unit"], "catalog")
        self.assertEqual(unit["declared"], [inventory, counts])
        self.assertEqual(unit["produced"], [inventory])
        self.assertEqual(unit["accepted"], [inventory])
        self.assertEqual(unit["missing"], [counts])
        staged = dict(self.transport.staged[self._call("synthesis")])
        recorded = json.loads(self.rt.store.get(
            execution["parts_view"]["address"]).decode("utf-8"))
        self.assertEqual(parts.view_from_file(staged[parts.PARTS_FILE]),
                         recorded)
        self.assertIn(b"PARTS.md says what became of the declared parts",
                      staged["README"])

    def test_a_review_is_given_the_parts_of_the_work_it_covers(self):
        self._drive_plan()
        execution = json.loads(
            self._assignment("synthesis-review")["execution"])
        units = {u["unit"]: u for u in execution["parts_view"]["units"]}
        self.assertEqual(units["catalog"]["missing"],
                         self._part_ids("catalog", ["counts"]))
        view = json.loads(self.rt.store.get(
            execution["parts_view"]["address"]).decode("utf-8"))
        coverage = view["units"][0]["review_coverage"]
        self.assertEqual([c["review"] for c in coverage],
                         ["synthesis-review"])


class ProjectionTests(_PartsCase):
    """A plan is admitted only on a recorded budget projection."""

    def test_a_plan_within_the_budget_is_admitted_on_its_projection(self):
        self._drive(_Delegator(_PLAN, _complete_when_done), {
            "investigator": [_result()], "builder": [_result()],
            "reviewer": [_review()]}, halt=False)
        recorded = parts.projections(self.plan,
                                     self._run()["orchestration_id"])
        self.assertEqual(len(recorded), 1)
        projection = recorded[0]
        self.assertEqual(projection["verdict"], "ADMITTED")
        self.assertEqual(projection["need"],
                         {"attempts": 3, "contracts": 3})
        self.assertEqual(projection["headroom"],
                         {"attempts": 24, "contracts": 12})
        self.assertEqual(projection["declared_parts"], 2)
        created = [r for r in self._applied("CREATE_NODE")
                   if r.get("node_key") == "catalog"][0]
        self.assertEqual(created["projection_id"],
                         projection["projection_id"])

    def test_a_plan_over_the_budget_creates_none_of_its_units(self):
        delegator = _Delegator(_PLAN)
        self._drive(delegator, {}, halt=False, budget={"max_contracts": 2})
        self.assertEqual(self._nodes(), {})
        recorded = parts.projections(self.plan,
                                     self._run()["orchestration_id"])
        self.assertEqual([p["verdict"] for p in recorded], ["REFUSED"])
        self.assertEqual(recorded[0]["reason"],
                         "the plan needs 3 contracts and 2 remain")
        refused = [r for cls in ("CREATE_NODE", "ADD_EDGE", "REQUEST_REVIEW")
                   for r in self._applied(cls)]
        self.assertTrue(refused)
        for result in refused:
            self.assertEqual(result["status"], "REFUSED", result)
            self.assertIn("the budget projection refused this plan",
                          result["reason"])

    def test_the_delegator_sees_the_projection_once(self):
        delegator = _Delegator(_PLAN)
        self._drive(delegator, {}, halt=False, budget={"max_contracts": 2})
        shown = [v.runs[0].get("projections") for v in delegator.views]
        self.assertIsNone(shown[0])
        self.assertEqual(shown[-1][0]["verdict"], "REFUSED")
        # The same plan proposed again on the same budget is the same
        # projection: nothing new is recorded, and it is not asked again.
        self.assertEqual(len(delegator.views), 2)


class RevisionAndRetirementTests(_PartsCase):
    """A part keeps its identity, or names its successor."""

    def test_a_revision_keeps_named_parts_and_drops_the_others(self):
        def revise(outcome):
            return {"class": "REVISE_UNIT", "node_key": outcome["node_key"],
                    "description": "Read the catalog again.",
                    "parts": [{"name": "inventory",
                               "purpose": "List every table and view."},
                              {"name": "indexes"}],
                    "rationale": "its review found gaps"}
        plan = [dict(_unit("catalog", "Read the catalog."), parts=_PARTS),
                _review_of("catalog-review", "catalog")]
        self._drive(_Delegator(plan, _on("O15", revise)), {
            "investigator": [_result(b"first\n"), _result(b"second\n")],
            "reviewer": [_rejecting_review(), _review()]}, halt=False)
        inventory, counts, indexes = self._part_ids(
            "catalog", ["inventory", "counts", "indexes"])
        rows = {r["part_id"]: r for r in parts.node_parts(
            self.plan, self._nodes()["catalog"]["node_id"],
            active_only=False)}
        self.assertEqual(rows[inventory]["status"], "ACTIVE")
        self.assertEqual(rows[counts]["status"], "SUPERSEDED")
        self.assertEqual(rows[indexes]["status"], "ACTIVE")
        kinds = {(e["part_id"], e["event"]) for e in parts.events(
            self.plan, [inventory, counts, indexes])}
        self.assertIn((inventory, "REDEFINED"), kinds)
        self.assertIn((counts, "DROPPED"), kinds)
        self.assertIn((indexes, "DECLARED"), kinds)
        second = self._bindings("catalog")[1]
        rebound = [e for e in parts.events(self.plan, [inventory])
                   if e["event"] == "BOUND"]
        self.assertEqual([e["binding_id"] for e in rebound][-1],
                         second["binding_id"])
        self.assertIn(indexes, self._prompt("catalog", 2))
        self.assertNotIn(counts, self._prompt("catalog", 2))

    def test_a_retired_unit_retires_its_parts(self):
        plan = [dict(_unit("catalog", "Read the catalog."), parts=_PARTS)]
        self._drive(_Delegator(plan, _repair("RETIRE_UNIT")),
                    {"investigator": [_result(governed=False)]})
        ids = self._part_ids("catalog", ["inventory", "counts"])
        rows = parts.node_parts(self.plan,
                                self._nodes()["catalog"]["node_id"],
                                active_only=False)
        self.assertEqual({r["status"] for r in rows}, {"RETIRED"})
        self.assertEqual(
            {e["part_id"] for e in parts.events(self.plan, ids)
             if e["event"] == "RETIRED"}, set(ids))

    def test_a_replacement_names_the_part_it_takes_over(self):
        plan = [dict(_unit("catalog", "Read the catalog."), parts=_PARTS)]
        self._drive(_Delegator(plan, _repair("RETIRE_UNIT")),
                    {"investigator": [_result(governed=False)]})
        result = self._apply(dict(
            _unit("catalog-2", "Read the catalog's tables."),
            parts=[{"name": "tables", "replaces": "catalog/inventory"}]))
        old, = self._part_ids("catalog", ["inventory"])
        new, = self._part_ids("catalog-2", ["tables"])
        self.assertEqual(result["parts"], [new])
        rows = {r["part_id"]: r for r in parts.node_parts(
            self.plan, self._nodes()["catalog"]["node_id"],
            active_only=False) + parts.node_parts(
            self.plan, self._nodes()["catalog-2"]["node_id"])}
        self.assertEqual(rows[old]["superseded_by_part_id"], new)
        self.assertEqual(rows[new]["supersedes_part_id"], old)
        events = {(e["part_id"], e["event"]) for e in parts.events(
            self.plan, [old, new])}
        self.assertIn((old, "SUPERSEDED"), events)
        self.assertIn((new, "TAKES_OVER"), events)


class GuardTests(_PartsCase):
    """What a declaration may not do."""

    def _start(self):
        self._drive(_Delegator([_unit("first", "Read one table.")]),
                    {}, halt=False)

    def test_taking_over_a_live_units_part_is_refused(self):
        self._drive(_Delegator([dict(_unit("catalog", "Read it."),
                                     parts=_PARTS)]), {}, halt=False)
        result = self._apply(dict(
            _unit("other", "Read it too."),
            parts=[{"name": "a", "replaces": "catalog/inventory"}]))
        self.assertEqual(result["status"], "CREATED")
        self.assertNotIn("parts", result)
        self.assertIn("PROP-35", result["note"])

    def test_a_malformed_declaration_keeps_the_unit_without_parts(self):
        self._start()
        result = self._apply(dict(_unit("second", "Read another."),
                                  parts=[{"name": "Bad Name"}]))
        self.assertEqual(result["status"], "CREATED")
        self.assertIn("parts refused", result["note"])
        self.assertEqual(parts.node_parts(self.plan, result["node_id"]), [])

    def test_an_existing_unit_keeps_its_parts(self):
        self._drive(_Delegator([dict(_unit("catalog", "Read it."),
                                     parts=_PARTS)]), {}, halt=False)
        result = self._apply(dict(_unit("catalog", "Read it."),
                                  parts=["other"]))
        self.assertIn("only REVISE_UNIT restates its parts", result["note"])
        self.assertEqual(
            [p["name"] for p in parts.node_parts(self.plan,
                                                 result["node_id"])],
            ["inventory", "counts"])

    def test_a_mark_for_a_part_the_unit_never_declared_counts_for_nothing(
            self):
        view = {"pt_" + "f" * 32: {"mark": "DONE", "reason": ""}}
        self.assertEqual(parts.part_marks(
            "%s pt_%s DONE\n" % (parts.PART_MARK, "f" * 32)), view)
        # inputs_view reads marks only for the parts the unit declared.
        self.assertIsNone(parts.inputs_view(self.plan, []))


if __name__ == "__main__":
    unittest.main()
