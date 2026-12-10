"""Verified work at the publication boundary is an outcome (O19), and its run
waits for authority instead of ending; a unit that froze no candidate can be
retried (O18's RETRY_UNIT arm).

Work order 4 (2026-12-03), D-TF-92. The O18 resume
(.verification/o18-proof) verified a source-modifying candidate that only a
publication permit could publish. No outcome named it, so the driver's end
state retired it and completed the run COMPLETED_WITH_RETIRED_UNITS, the
verified candidate unpublished.

One sentence per test. The derivation tests read a one-sequence authority
store; the driven ones use test_stuck_units' world, with a real
SOURCE_MODIFYING unit (work profile ENGINEERING) whose session proposes
moving refs/heads/main of the test repository from commit A to commit B, and
the real Sequencer, Taskforce and local CAS once a permit is granted.
"""

import json
import sqlite3
import subprocess
import unittest
from unittest import mock

from autobot.models import instant
from intelligence import ContinuousDriver
from intelligence import outcomes as units
from intelligence import taskforce as taskforce_module
from intelligence.coordinator import DeterministicCoordinatorPolicy
from intelligence.orchestrator import OrchestratorPlanningView
from intelligence.orchestrator_policy import (
    ORCHESTRATOR_SYSTEM_PROMPT,
    _render_orchestrator_view,
)

from test_stranded_attempts import _CATALOG, _SourceModifying
from test_stuck_units import (
    OBJECTIVE,
    _Case,
    _Delegator,
    _Engineer,
    _PassRunner,
    _complete_when_done,
    _result,
    _review,
    _review_of,
)

EFFECT = {"target_ref": "refs/heads/main", "expected_old": "a" * 40,
          "new_value": "b" * 40}
TREE = "f" * 40
# The driver's record keys (driver.AUTHORITY_WAIT_KEY, AUTHORITY_SHOWN_KEY),
# written out so this module is collected on code that has neither.
AUTHORITY_WAIT_KEY = "authority_wait:"
AUTHORITY_SHOWN_KEY = "authority_shown:"

# ----------------------------------------------------------------- fakes

_DDL = (
    "CREATE TABLE sequences (sequence_id TEXT PRIMARY KEY, state TEXT,"
    " updated_utc TEXT, current_attempt_id TEXT, record_hash TEXT,"
    " contract_digest TEXT);"
    "CREATE TABLE attempts (attempt_id TEXT PRIMARY KEY, sequence_id TEXT,"
    " state TEXT, updated_utc TEXT);"
    "CREATE TABLE records (record_hash TEXT PRIMARY KEY, content_address"
    " TEXT);"
    "CREATE TABLE attempt_artifacts (attempt_id TEXT, content_sha256 TEXT);"
    "CREATE TABLE attempt_witnesses (attempt_id TEXT, witness_kind TEXT,"
    " content_sha256 TEXT);"
    "CREATE TABLE attempt_candidates (admission_id TEXT, attempt_id TEXT,"
    " content_sha256 TEXT, finalization_class TEXT, candidate_tree TEXT,"
    " admitted_utc TEXT);"
    "CREATE TABLE attempt_verifications (attempt_id TEXT, assertion_id TEXT,"
    " outcome TEXT, receipt_sha256 TEXT);"
    "CREATE TABLE permit_state (sequence_id TEXT PRIMARY KEY, permitted_uses"
    " INTEGER, consumed_uses INTEGER, reserved_uses INTEGER);"
    "CREATE TABLE effect_intents (intent_id TEXT, sequence_id TEXT);"
    "CREATE TABLE attempt_receipts (admission_id TEXT, attempt_id TEXT,"
    " content_sha256 TEXT, completeness TEXT, evidence_complete_by_utc"
    " TEXT);")


class _Store(object):
    def __init__(self, blobs):
        self.blobs = blobs

    def get(self, address):
        return self.blobs[address]


class _Ro(object):
    """One unit's sequence sq_1 in ``state``, its attempts in
    ``attempt_states`` (the last is current), the current attempt's frozen
    candidate, verifications, receipt and result, the sequence's permit and
    effect intents; and, with ``prior``, an earlier sequence sq_0 of the
    same contract with that many attempts."""

    def __init__(self, state="VERIFIED", attempt_states=("VERIFIED",),
                 finalization="SOURCE_MODIFYING", candidate=True,
                 verifications=("PASS", "PASS"), permit=None, intent=False,
                 completeness=None, max_retries=2, prior=0, artifact=None):
        c = sqlite3.connect(":memory:")
        c.row_factory = sqlite3.Row
        c.executescript(_DDL)
        ids = ["at_%d" % (n + 1) for n in range(len(attempt_states))]
        current = ids[-1]
        c.execute("INSERT INTO sequences VALUES ('sq_1', ?, 't0', ?, 'rh_1',"
                  " 'cd_1')", (state, current))
        for aid, st in zip(ids, attempt_states):
            c.execute("INSERT INTO attempts VALUES (?, 'sq_1', ?, 't1')",
                      (aid, st))
        if prior:
            c.execute("INSERT INTO sequences VALUES ('sq_0', 'EXECUTING',"
                      " 't0', NULL, 'rh_0', 'cd_1')")
            for n in range(prior):
                c.execute("INSERT INTO attempts VALUES (?, 'sq_0',"
                          " 'FINISHED', 't1')", ("at_0%d" % n,))
        record = {"finalization_class": finalization,
                  "source_domain": {"target_ref": "refs/heads/main",
                                    "repository_id": "repo-1",
                                    "authority_location": "LOCAL"}}
        if max_retries is not None:
            record["retry_policy"] = {"max_retries": max_retries}
        c.execute("INSERT INTO records VALUES ('rh_1', 'ca_record')")
        blobs = {"ca_record": json.dumps(record).encode("utf-8")}
        if candidate:
            c.execute("INSERT INTO attempt_candidates VALUES ('ad_1', ?,"
                      " 'sha256:cand', ?, ?, 't2')",
                      (current, finalization,
                       TREE if finalization == "SOURCE_MODIFYING" else None))
        for n, outcome in enumerate(verifications):
            c.execute("INSERT INTO attempt_verifications VALUES (?, ?, ?, ?)",
                      (current, "a%d" % (n + 1), outcome, "sha256:r%d" % n))
        if permit is not None:
            c.execute("INSERT INTO permit_state VALUES ('sq_1', ?, ?, ?)",
                      permit)
        if intent:
            c.execute("INSERT INTO effect_intents VALUES ('in_1', 'sq_1')")
        if completeness:
            c.execute("INSERT INTO attempt_receipts VALUES ('rc_1', ?,"
                      " 'ca_receipt', ?, 't9')", (current, completeness))
            blobs["ca_receipt"] = b"{}"
        c.execute("INSERT INTO attempt_artifacts VALUES (?, 'ca_artifact')",
                  (current,))
        blobs["ca_artifact"] = artifact if artifact is not None else \
            json.dumps(EFFECT).encode("utf-8")
        self.conn = c
        self.store = _Store(blobs)

    def execute(self, *args):
        return self.conn.execute(*args)


class _Plan(object):
    """The unit's run in ``mode``; its current binding names sq_1, and, with
    ``prior``, an earlier binding named sq_0."""

    def __init__(self, mode="ORCHESTRATOR_ELEVATED", status="ACTIVE",
                 prior=False):
        self.mode = mode
        self.status = status
        self.prior = prior
        # Work order 7: the outcomes read the research units through the
        # plan's connection (research_fabric.research_node_ids). An empty
        # store has none: a missing table reads as no research units.
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row

    def authority_binding_for_node(self, node_id, current_only=True):
        return {"binding_id": "ab_1", "sequence_id": "sq_1",
                "status": self.status, "binding_ordinal": 2}

    def authority_bindings_for_node(self, node_id):
        out = [self.authority_binding_for_node(node_id)]
        if self.prior:
            out.insert(0, {"binding_id": "ab_0", "sequence_id": "sq_0",
                           "status": "FAILED", "binding_ordinal": 1})
        return out

    def orchestration_run(self, run_id):
        return {"orchestration_id": run_id, "mode": self.mode,
                "status": "ACTIVE"}

    def open_authorization(self, sequence_id):
        return None


NODE = {"node_id": "nd_1", "node_key": "implement-fix", "title": "fix",
        "orchestration_id": "or_1", "realization_kind": "TASK_CONTRACT",
        "status": "EXECUTING"}


def _derive(ro, plan=None):
    return units.unit_outcome(plan or _Plan(), ro, NODE, ro.store)


# ------------------------------------------------- derivation (D-TF-92)

class PublicationWaitDerivationTests(unittest.TestCase):
    """O19 is derived from authority state alone, and only where a verified
    source-modifying candidate waits for a publication permit."""

    def test_a_verified_candidate_without_a_permit_is_o19(self):
        o = _derive(_Ro())
        self.assertEqual(o["outcome"], "O19")
        self.assertEqual(o["label"], "verified, awaiting publication"
                                     " authority")
        self.assertEqual(o["semantic"],
                         "VERIFIED_AWAITING_PUBLICATION_AUTHORITY")
        self.assertEqual(o["resolution_class"], "AUTHORITY")
        self.assertEqual(o["authority_requirement"], "PUBLICATION_PERMIT")
        self.assertEqual(o["permits"], [])
        self.assertEqual((o["node_id"], o["sequence_id"], o["attempt_id"]),
                         ("nd_1", "sq_1", "at_1"))
        self.assertEqual(o["candidate"], {
            "tree": TREE, "commit": "b" * 40, "admission_id": "ad_1",
            "receipt_sha256": "sha256:cand"})
        self.assertEqual(o["target"]["target_ref"], "refs/heads/main")
        self.assertEqual(o["target"]["expected_old"], "a" * 40)
        self.assertEqual(o["verification"]["assertions"], [
            ["a1", "PASS", "sha256:r0"], ["a2", "PASS", "sha256:r1"]])
        self.assertTrue(o["verification"]["sha256"].startswith("sha256:"))
        self.assertEqual(o["since"], "t0")
        self.assertIsNone(o["basis"]["permit"])
        self.assertIn("needs a publication permit (cap-36)", o["reason"])

    def test_a_candidate_whose_verification_is_incomplete_is_another_state(
            self):
        incomplete = _derive(_Ro("CANDIDATE_FROZEN", ("CANDIDATE_FROZEN",),
                                 completeness="INCOMPLETE"))
        self.assertEqual(incomplete["outcome"], "O6")
        self.assertIsNone(_derive(_Ro("EVIDENCE_COMPLETE",
                                      ("EVIDENCE_COMPLETE",))))

    def test_an_attempt_that_froze_no_candidate_is_o18(self):
        o = _derive(_Ro("EXECUTING", ("FINISHED",), candidate=False,
                        artifact=b"notes\n"))
        self.assertEqual(o["outcome"], "O18")
        self.assertNotEqual(o.get("resolution_class"), "AUTHORITY")

    def test_a_permit_use_left_or_reserved_is_no_wait(self):
        self.assertIsNone(_derive(_Ro(permit=(1, 0, 0))))
        self.assertIsNone(_derive(_Ro(permit=(1, 0, 1))))

    def test_a_spent_permit_is_no_permit(self):
        spent = _derive(_Ro(permit=(1, 1, 0)))
        self.assertEqual(spent["outcome"], "O19")
        self.assertEqual(spent["basis"]["permit"], {
            "permitted_uses": 1, "consumed_uses": 1, "reserved_uses": 0})

    def test_the_record_keys_are_the_drivers(self):
        from intelligence import driver
        self.assertEqual((driver.AUTHORITY_WAIT_KEY,
                          driver.AUTHORITY_SHOWN_KEY),
                         (AUTHORITY_WAIT_KEY, AUTHORITY_SHOWN_KEY))

    def test_a_publication_already_begun_is_no_wait(self):
        self.assertIsNone(_derive(_Ro(intent=True)))

    def test_read_only_work_or_a_failed_verification_is_no_wait(self):
        self.assertIsNone(_derive(_Ro(finalization="READ_ONLY")))
        self.assertIsNone(_derive(_Ro(candidate=False)))
        self.assertIsNone(_derive(_Ro(verifications=("PASS", "FAIL"))))

    def test_it_takes_no_decision(self):
        o = _derive(_Ro())
        for cls in (units.RETRY_UNIT, units.REVISE_UNIT, units.RETIRE_UNIT):
            why = units.refusal(cls, NODE, o, repairs_headroom=5)
            self.assertIn("does not permit %s" % cls, why)
            self.assertIn("it takes no decision: it waits for a"
                          " PUBLICATION_PERMIT", why)

    def test_it_is_not_stuck_and_holds_nothing_behind_it(self):
        self.assertNotIn("O19", units.STUCK_KINDS)
        self.assertNotIn("O19", units.RERUN_OUTCOMES)

    def test_a_direct_run_waits_without_a_delegator_outcome(self):
        ro, plan = _Ro(), _Plan(mode="DIRECT")
        self.assertIsNone(_derive(ro, plan))
        (wait,) = units.publication_waits(plan, ro, [NODE], ro.store)
        self.assertEqual((wait["mode"], wait["outcome"], wait["permits"]),
                         ("DIRECT", None, []))
        self.assertEqual(wait["sequence_id"], "sq_1")

    def test_an_engineer_run_has_no_wait_of_this_kind(self):
        ro, plan = _Ro(), _Plan(mode="ENGINEER_ELEVATED")
        self.assertIsNone(_derive(ro, plan))
        self.assertEqual(units.publication_waits(plan, ro, [NODE], ro.store),
                         [])

    def test_every_derivation_and_its_digest_are_the_same(self):
        first, again = _derive(_Ro()), _derive(_Ro())
        self.assertEqual(first, again)
        entries = units.digest_entries([first])
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries, units.digest_entries([again]))
        self.assertNotIn("t0", json.dumps(entries))

    def test_the_view_says_it_takes_no_decision(self):
        o = dict(_derive(_Ro()), yours=None)
        text = _render_orchestrator_view(OrchestratorPlanningView(
            objectives=[], projects=[], taskforce_state={},
            unit_outcomes=[o]))
        self.assertIn("implement-fix (O19): verified, awaiting publication"
                      " authority", text)
        self.assertIn("you may decide: nothing (it waits for a"
                      " PUBLICATION_PERMIT on the authority plane", text)
        prompt = " ".join(ORCHESTRATOR_SYSTEM_PROMPT.split())
        self.assertIn('A unit "verified, awaiting publication authority"'
                      " (O19) is not stuck", prompt)


# --------------------------------------------------- O18's RETRY_UNIT arm

class StrandedRetryTests(unittest.TestCase):
    """O18 permits RETRY_UNIT while the contract's frozen retry policy
    authorizes another attempt, counted over every sequence of the
    contract; the repairs budget refuses it as any repair."""

    def _o18(self, **ro):
        plan = _Plan(prior=bool(ro.get("prior")))
        return _derive(_Ro("EXECUTING", ("FINISHED",), candidate=False,
                           artifact=b"notes\n", **ro), plan)

    def test_it_permits_a_retry_while_its_frozen_policy_authorizes_one(self):
        o = self._o18(max_retries=2)
        self.assertEqual(o["permits"], [units.RETRY_UNIT, units.REVISE_UNIT,
                                        units.RETIRE_UNIT])
        self.assertEqual(o["retry"], {"max_retries": 2, "attempts": 1,
                                      "authorized": True})
        self.assertIn("its contract has had 1 of 3 attempt(s)", o["reason"])
        self.assertIsNone(units.refusal(units.RETRY_UNIT, NODE, o,
                                        repairs_headroom=1))

    def test_its_retries_spent_it_permits_revision_and_retirement(self):
        none_left = self._o18(max_retries=0)
        self.assertEqual(none_left["permits"], [units.REVISE_UNIT,
                                                units.RETIRE_UNIT])
        # Two earlier attempts of the same contract on a sequence the plan
        # replaced, and this one: three of three.
        spent = self._o18(max_retries=2, prior=2)
        self.assertEqual(spent["retry"], {"max_retries": 2, "attempts": 3,
                                          "authorized": False})
        self.assertIn("does not permit RETRY_UNIT", units.refusal(
            units.RETRY_UNIT, NODE, spent, repairs_headroom=1))

    def test_a_record_with_no_retry_policy_authorizes_no_retry(self):
        o = self._o18(max_retries=None)
        self.assertEqual(o["permits"], [units.REVISE_UNIT, units.RETIRE_UNIT])
        self.assertNotIn("attempt(s)", o["reason"])

    def test_the_repairs_budget_refuses_a_retry(self):
        o = self._o18(max_retries=2)
        self.assertIn("repairs budget is spent", units.refusal(
            units.RETRY_UNIT, NODE, o, repairs_headroom=0))

    def test_its_retry_arm_is_the_same_on_every_derivation(self):
        first, again = self._o18(max_retries=2), self._o18(max_retries=2)
        self.assertEqual(first, again)
        self.assertEqual(units.digest_entries([first]),
                         units.digest_entries([again]))
        self.assertIn((units.RETRY_UNIT, units.REVISE_UNIT,
                       units.RETIRE_UNIT),
                      [e[3] for e in units.digest_entries([first])])


def _retry_then_retire(view):
    """Retry a unit whose session froze no candidate while a retry is
    permitted, retire it otherwise, and complete the run once everything
    is done."""
    for outcome in view.unit_outcomes:
        if outcome["outcome"] != "O18":
            continue
        cls = units.RETRY_UNIT if units.RETRY_UNIT in outcome["permits"] \
            else units.RETIRE_UNIT
        return [{"class": cls, "node_key": outcome["node_key"],
                 "rationale": "its session froze no candidate"}]
    return _complete_when_done(view)


def _ask_then_retry(view):
    """What work order 6's launch A Delegator did: ask the Engineer about a
    unit whose session froze no candidate, and retry it in the same answer
    while a retry is permitted."""
    for outcome in view.unit_outcomes:
        if outcome["outcome"] != "O18":
            continue
        if units.RETRY_UNIT not in outcome["permits"]:
            return [{"class": units.RETIRE_UNIT,
                     "node_key": outcome["node_key"],
                     "rationale": "its retries are spent"}]
        return [{"class": "REQUEST_ENGINEERING_DECISION",
                 "node_id": outcome["node_key"],
                 "question": "The session could not commit: what now?"},
                {"class": units.RETRY_UNIT, "node_key": outcome["node_key"],
                 "rationale": "its session froze no candidate"}]
    return _complete_when_done(view)


class StrandedRetryRunTests(_Case):
    """Driven: the retried unit is the same contract admitted again as a
    new sequence; the stranded one stays EXECUTING, inert."""

    def test_a_question_to_the_engineer_leaves_the_retry_the_same_contract(
            self):
        """Work order 6, launch A: the question rewrote the unit's role to
        ENGINEER, so its retry was another contract that no worker could
        take. Now the retry is the same contract and runs."""
        self._drive(_Delegator(_CATALOG, _ask_then_retry),
                    {"investigator": [_result(b"first\n"),
                                      _result(b"second\n")],
                     "reviewer": [_review()]}, halt=False)
        first, second = self._bindings("catalog")
        self.assertEqual(self._sequence(first["sequence_id"])[
            "contract_digest"], self._sequence(second["sequence_id"])[
            "contract_digest"])
        self.assertEqual(self._state(second["sequence_id"]), "COMPLETED",
                         self._snapshot())
        self.assertEqual(self._run()["status"], "COMPLETED")

    def setUp(self):
        _Case.setUp(self)
        patcher = mock.patch.object(
            taskforce_module.Taskforce, "_record_payload", autospec=True,
            side_effect=_SourceModifying())
        patcher.start()
        self.addCleanup(patcher.stop)

    def _sequence(self, sequence_id):
        return dict(self.driver.ro.execute(
            "SELECT * FROM sequences WHERE sequence_id = ?",
            (sequence_id,)).fetchone())

    def test_a_retry_admits_the_same_contract_again_and_the_run_completes(
            self):
        self._drive(_Delegator(_CATALOG, _retry_then_retire),
                    {"investigator": [_result(b"first\n"),
                                      _result(b"second\n")],
                     "reviewer": [_review()]}, halt=False)
        first, second = self._bindings("catalog")
        self.assertEqual(first["status"], "FAILED")
        self.assertEqual(self._state(first["sequence_id"]), "EXECUTING")
        self.assertEqual(self._sequence(first["sequence_id"])[
            "contract_digest"], self._sequence(second["sequence_id"])[
            "contract_digest"])
        self.assertEqual(self._state(second["sequence_id"]), "COMPLETED")
        (retry,) = [d for d in self._applied(units.RETRY_UNIT)
                    if d.get("status") == "APPLIED"]
        self.assertEqual(retry["outcome"], "O18")
        self.assertEqual(retry["effect"]["mode"], "new_sequence")
        self.assertEqual(self._run()["status"], "COMPLETED", self._snapshot())
        # Replayed after the run moved on, the same decision applies
        # nothing: the unit is no longer stuck.
        replay = self._apply({"class": units.RETRY_UNIT, "node_key": "catalog",
                              "rationale": "its session froze no candidate"})
        self.assertEqual(replay["status"], "REFUSED")
        self.assertEqual(len(self._bindings("catalog")), 2)

    def test_a_retry_with_the_repairs_budget_spent_is_refused(self):
        self._drive(_Delegator(_CATALOG, _retry_then_retire),
                    {"investigator": [_result(b"first\n")],
                     "reviewer": [_review()]}, halt=False,
                    budget={"max_repairs": 0})
        refused = [d for d in self._applied(units.RETRY_UNIT)
                   if d.get("status") == "REFUSED"]
        self.assertTrue(refused)
        self.assertIn("repairs budget is spent", refused[0]["reason"])
        (binding,) = self._bindings("catalog")
        self.assertEqual(self._state(binding["sequence_id"]), "EXECUTING")


# ------------------------------------------------- driven (D-TF-92)

_IMPLEMENT = [
    {"class": "CREATE_NODE", "node_key": "implement", "title": "implement",
     "work_profile": "ENGINEERING", "realization_kind": "TASK_CONTRACT",
     "capability": "architecture", "organizational_role": "builder",
     "description": "Add the second chapter-one page."},
    _review_of("implement-review", "implement")]


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo)] + list(args),
                          capture_output=True, text=True).stdout.strip()


class PublicationWaitRunTests(_Case):
    """The production shape: a source-modifying unit verifies with no
    permit; the run waits at the authority boundary, active and stable;
    a permit publishes the same candidate and the review proceeds."""

    def setUp(self):
        _Case.setUp(self)
        self.sha_old = _git(self.repo, "rev-parse", "refs/heads/main")
        self.sha_new = _git(self.repo, "rev-parse", "HEAD")
        self.effect = json.dumps({"target_ref": "refs/heads/main",
                                  "expected_old": self.sha_old,
                                  "new_value": self.sha_new}).encode("utf-8")

    def _wait(self, answer=_complete_when_done):
        delegator = self._drive(
            _Delegator(_IMPLEMENT, answer),
            {"builder": [_result(self.effect)], "reviewer": [_review()]},
            halt=False)
        closing = self.driver.run_until_stable(max_steps=64, end_state=True)
        return delegator, closing

    def _meta(self, prefix):
        return [json.loads(r["value"]) for r in self.plan.conn.execute(
            "SELECT value FROM meta WHERE key LIKE ? ORDER BY key",
            (prefix + "%",)).fetchall()]

    def _sequence_of(self, key):
        (binding,) = self._bindings(key)
        return binding

    def _rows(self, sql, *args):
        return [dict(r) for r in self.driver.ro.execute(sql, args)]

    def test_the_verified_unit_is_o19_and_the_run_waits_active(self):
        delegator, closing = self._wait()
        binding = self._sequence_of("implement")
        self.assertEqual(self._state(binding["sequence_id"]), "VERIFIED",
                         self._snapshot())
        found = self._outcomes()
        self.assertEqual(found["implement"]["outcome"], "O19")
        self.assertNotIn("implement-review", found)
        self.assertEqual(self._nodes()["implement"]["status"], "EXECUTING")
        self.assertIn(binding["status"], ("BOUND", "ACTIVE"))
        self.assertEqual(self._run()["status"], "ACTIVE")
        self.assertEqual(self.plan.objective(OBJECTIVE)["status"], "ACTIVE")
        self.assertEqual(self.driver.taskforce.in_flight(), [])
        (wait,) = closing["authority_waits"]
        self.assertEqual((wait["node_key"], wait["sequence_id"],
                          wait["authority_requirement"]),
                         ("implement", binding["sequence_id"],
                          "PUBLICATION_PERMIT"))
        self.assertEqual(wait["target"]["target_ref"], "refs/heads/main")
        self.assertEqual(wait["candidate"]["commit"], self.sha_new)
        self.assertEqual(wait["candidate"]["tree"],
                         _git(self.repo, "rev-parse", self.sha_new + "^{tree}"))
        self.assertEqual(closing["stuck_units"], [])
        self.assertEqual(closing["unended_runs"], [])
        (record,) = self._meta(AUTHORITY_WAIT_KEY)
        self.assertEqual(record["units"][0]["outcome"], "O19")
        self.assertEqual(record["units"][0]["candidate"], wait["candidate"])
        self.assertEqual(self._applied(units.RETIRE_UNIT), [])
        self.assertEqual(_git(self.repo, "rev-parse", "refs/heads/main"),
                         self.sha_old)
        self.assertEqual(self._rows("SELECT * FROM effect_intents"), [])
        # The Delegator was shown O19 once, in a cycle it reasoned over.
        self.assertTrue(delegator.asked_about("O19"))
        (shown,) = self._meta(AUTHORITY_SHOWN_KEY)
        self.assertIsNotNone(self.plan.orchestration_for_digest(
            shown["input_digest"]))

    def test_the_closing_report_lists_the_wait(self):
        """The launch's closing report, on the console and in its record,
        names each unit waiting at the boundary (the O19 proof's first
        closing record carried none: the driver's list never reached it)."""
        from intelligence import cli
        _delegator, closing = self._wait()
        binding = self._sequence_of("implement")
        (line,) = cli._authority_wait_lines(closing["authority_waits"])[1:]
        self.assertIn("implement O19: sequence %s" % binding["sequence_id"],
                      line)
        self.assertIn("target refs/heads/main needs a PUBLICATION_PERMIT",
                      line)
        self.assertEqual(cli._authority_wait_lines([]), [])

    def test_a_second_end_state_changes_nothing(self):
        self._wait()
        before = self.plan.conn.execute(
            "SELECT COUNT(*) FROM proposals").fetchone()[0]
        self.driver.run_until_stable(max_steps=64, end_state=True)
        self.assertEqual(len(self._meta(AUTHORITY_WAIT_KEY)), 1)
        self.assertEqual(self.plan.conn.execute(
            "SELECT COUNT(*) FROM proposals").fetchone()[0], before)
        self.assertEqual(self._run()["status"], "ACTIVE")

    def test_the_delegators_retry_revision_and_retirement_are_refused(self):
        tried = []

        def answer(view):
            for o in view.unit_outcomes:
                if o["outcome"] == "O19" and not tried:
                    tried.append(o["node_key"])
                    return [{"class": cls, "node_key": o["node_key"],
                             "description": "Do it again.",
                             "rationale": "publish it"}
                            for cls in (units.RETRY_UNIT, units.REVISE_UNIT,
                                        units.RETIRE_UNIT)]
            return _complete_when_done(view)

        self._wait(answer)
        refused = {d["class"]: d for d in self._applied(units.RETRY_UNIT) +
                   self._applied(units.REVISE_UNIT) +
                   self._applied(units.RETIRE_UNIT)}
        self.assertEqual(sorted(refused), sorted(units.UNIT_DECISION_CLASSES))
        for d in refused.values():
            self.assertEqual(d["status"], "REFUSED")
            self.assertIn("it takes no decision", d["reason"])
        binding = self._sequence_of("implement")
        self.assertEqual(self._state(binding["sequence_id"]), "VERIFIED")
        self.assertEqual(self._run()["status"], "ACTIVE")

    def test_a_permit_publishes_the_same_candidate_and_the_review_proceeds(
            self):
        self._wait()
        binding = self._sequence_of("implement")
        sid = binding["sequence_id"]
        before = self._outcomes()["implement"]
        attempts = self._rows("SELECT attempt_id, state FROM attempts WHERE"
                              " sequence_id = ?", sid)
        self.rt.sequencer.grant_permit(sid, permitted_uses=1)
        closing = self.driver.run_until_stable(max_steps=64, end_state=True)
        self.assertEqual(self._state(sid), "COMPLETED", self._snapshot())
        self.assertEqual(self._rows("SELECT attempt_id, state FROM attempts"
                                    " WHERE sequence_id = ?", sid), attempts)
        (intent,) = self._rows("SELECT attempt_id, new_value, target FROM"
                               " effect_intents WHERE sequence_id = ?", sid)
        self.assertEqual((intent["attempt_id"], intent["new_value"],
                          intent["target"]),
                         (before["attempt_id"], before["candidate"]["commit"],
                          before["target"]["target_ref"]))
        self.assertEqual(units.frozen_candidate(
            self.driver.ro, before["attempt_id"])["candidate_tree"],
            before["candidate"]["tree"])
        self.assertEqual(_git(self.repo, "rev-parse", "refs/heads/main"),
                         self.sha_new)
        self.assertNotIn("implement", self._outcomes())
        self.assertEqual(closing["authority_waits"], [])
        self.assertEqual(self._nodes()["implement"]["status"], "COMPLETED")
        self.assertEqual(self._nodes()["implement-review"]["status"],
                         "COMPLETED", self._snapshot())
        self.assertEqual(self._run()["status"], "COMPLETED")
        self.assertEqual(self.plan.objective(OBJECTIVE)["status"],
                         "COMPLETE")

    def test_a_restart_during_the_wait_derives_the_same_outcome(self):
        self._wait()
        before = self._outcomes()["implement"]
        self.driver.close()
        self.driver = ContinuousDriver(
            self.plan, self.rt.registry, self.rt.sequencer, self.rt.store,
            self.env, self.clock, _Engineer(), self.transport,
            _PassRunner(self.rt.sequencer), self.pool,
            self.dir / "autobot.db", repo_path=self.repo,
            repository_context="stuck units test",
            coordinator_policy=DeterministicCoordinatorPolicy(
                mode="ORCHESTRATOR_ELEVATED"),
            orchestrator_policy=_Delegator(_IMPLEMENT, _complete_when_done))
        self.assertEqual(self._outcomes()["implement"], before)
        self.driver.run_until_stable(max_steps=64, end_state=True)
        self.assertEqual(len(self._meta(AUTHORITY_WAIT_KEY)), 1)
        self.assertEqual(self._run()["status"], "ACTIVE")
        self.assertIn(self._sequence_of("implement")["status"],
                      ("BOUND", "ACTIVE"))


if __name__ == "__main__":
    unittest.main()
