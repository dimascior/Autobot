"""Publication requests, the authority sources that can satisfy them, and the
permits derived from both (work order 6; D-TF-110 to D-TF-113).

Reasoning may request a publication; only an authority object that already
exists may authorize one. The Taskforce records readiness and asks
(``PublicationRequest``); the authority plane decides
(``PublicationAuthority.derive_permits``) from a
``StandingPublicationAllowance`` the frozen configuration established at a
driver start, or an ``OperatorPublicationAuthorization`` naming exact work.

One sentence per test. The driven ones run the real Sequencer, Taskforce and
local CAS over a real repository (test_reviewed_publication's world).
"""

import json
import unittest
from types import SimpleNamespace
from unittest import mock

import support
from autobot import publication_authority as pa
from autobot.models import instant

from intelligence import problems
from intelligence.cli import _operator_authorization
from intelligence.runtime import ConfigError

import test_publication_authority as authority_world
from test_stuck_units import _result, _review

MAIN = "refs/heads/main"
SCOPE = "docs/architecture/chapter1"
SECOND_LAUNCH = "ln_" + "0" * 31 + "2"
WORD = {"words": "Yes, publish it"}

_TWO_UNITS = [
    {"class": "CREATE_NODE", "node_key": "implement-a", "title": "a",
     "work_profile": "ENGINEERING", "realization_kind": "TASK_CONTRACT",
     "capability": "architecture", "organizational_role": "builder",
     "description": "Add the second chapter-one page."},
    {"class": "CREATE_NODE", "node_key": "implement-b", "title": "b",
     "work_profile": "ENGINEERING", "realization_kind": "TASK_CONTRACT",
     "capability": "architecture", "organizational_role": "builder",
     "description": "Add the third chapter-one page."}]


class _World(authority_world._World):

    @property
    def publication(self):
        return self.driver.taskforce.publication

    def _fix(self):
        return self._binding("implement")["sequence_id"]

    def _verified_waiting(self, **start):
        """A verified source change of an objective nobody received, waiting
        at the authority boundary with its request recorded."""
        self._start({"builder": [_result(self._effect())], "reviewer": []},
                    left=None, **start)
        fix = self._fix()
        self.assertEqual(self._state(fix), "VERIFIED", self._snapshot())
        return fix

    def _two_waiting(self):
        third = self._another_change()
        effects = {self.sha_new: self._effect(),
                   third: self._effect(third)}
        self._start({"builder": [_result(effects[self.sha_new]),
                                 _result(effects[third])],
                     "reviewer": []}, left=None, decisions=_TWO_UNITS)
        by_commit = {}
        for key in ("implement-a", "implement-b"):
            sequence_id = self._binding(key)["sequence_id"]
            self.assertEqual(self._state(sequence_id), "VERIFIED",
                             self._snapshot())
            att = self.driver.ro.execute(
                "SELECT attempt_id FROM attempts WHERE sequence_id = ? AND"
                " state = 'VERIFIED'", (sequence_id,)).fetchone()
            effect = self.driver.taskforce._proposed_effect(
                att["attempt_id"])
            by_commit[effect["new_value"]] = sequence_id
        return by_commit[self.sha_new], by_commit[third], third

    def _authorize(self, *sequences, commits=None):
        commits = commits or {}
        return self.publication.record_operator_authorization(
            [{"sequence_id": s, "commit": commits.get(s, self.sha_new),
              "expected_old": self.sha_old} for s in sequences], WORD)

    def _no_match_reasons(self, sequence_id):
        return [r for q in self.publication.requests(sequence_id)
                for e in self.publication.evaluations(q["request_id"])
                for source in e["reasons"] for r in source["reasons"]]


class RequestTests(_World):
    """The Taskforce's whole publication role: a verified candidate becomes
    a request naming exact work; the request grants nothing."""

    def test_a_verified_candidate_is_requested_and_waits_without_authority(
            self):
        fix = self._verified_waiting()
        (request,) = self.publication.requests(fix)
        att = self.driver.ro.execute(
            "SELECT attempt_id FROM attempts WHERE sequence_id = ? AND state"
            " = 'VERIFIED'", (fix,)).fetchone()["attempt_id"]
        self.assertEqual(
            (request["attempt_id"], request["candidate_commit"],
             request["expected_old"], request["target_ref"],
             request["changed_paths"], request["review"]),
            (att, self.sha_new, self.sha_old, MAIN, [SCOPE + "/two.txt"],
             None))
        self.assertEqual(request["candidate_tree"], authority_world._git(
            self.repo, "rev-parse", self.sha_new + "^{tree}"))
        self.assertIsNone(self.publication.permit_for(fix))
        self.assertEqual(self._rows("SELECT * FROM permit_state"), [])
        self.assertEqual(self._outcomes()["implement"]["outcome"], "O19")

    def test_the_same_binding_is_the_same_request_after_a_restart(self):
        fix = self._verified_waiting()
        (first,) = self.publication.requests(fix)
        again = pa.PublicationAuthority(self.rt.sequencer, self.repo,
                                        self.plan.conn)
        replayed = again.record_request(
            fix, self.sha_new, self.sha_old,
            objective_id=first["objective_id"],
            requested_by={"by": "replay"})
        self.assertEqual(replayed["request_id"], first["request_id"])
        self.assertEqual(len(again.requests(fix)), 1)
        self._run_on()
        self.assertEqual(len(self.publication.requests(fix)), 1)

    def test_a_waiting_request_is_evaluated_once_per_set_of_sources(self):
        fix = self._verified_waiting()
        (request,) = self.publication.requests(fix)
        before = self.publication.evaluations(request["request_id"])
        for _ in range(3):
            self._sweep()
        self.assertEqual(self.publication.evaluations(request["request_id"]),
                         before)
        self.assertEqual([e["result"] for e in before],
                         [pa.NO_MATCH])

    def test_a_request_binds_only_what_admitted_facts_and_git_agree_on(self):
        fix = self._verified_waiting()
        other = self._another_change()
        cases = {"another commit": (other, self.sha_old),
                 "a base the commit was not made from": (
                     self.sha_new, self.sha_new),
                 "a ref, not a commit": (MAIN, self.sha_old),
                 "no commit at all": ("c" * 40, self.sha_old)}
        for why, (commit, old) in sorted(cases.items()):
            with self.subTest(why):
                with self.assertRaises(pa.PublicationAuthorityError):
                    self.publication.record_request(fix, commit, old)
        with self.assertRaises(pa.PublicationAuthorityError):
            self.publication.record_request(fix, self.sha_new, self.sha_old,
                                            target_ref="refs/heads/other")
        with self.assertRaises(pa.PublicationAuthorityError):
            self.publication.record_request(fix, self.sha_new, self.sha_old,
                                            attempt_id="at_another")

    def test_no_reasoning_role_or_request_carries_a_permit(self):
        fix = self._verified_waiting()
        (request,) = self.publication.requests(fix)
        self.assertNotIn("permit", json.dumps(request["requested_by"]))
        self.assertEqual(self.publication.derive_permits(), [])


class StandingAllowanceTests(_World):
    """D-TF-111: the allowance a driver start establishes from its frozen
    configuration, and the work its rule covers."""

    def test_a_received_fix_is_derived_one_use_inside_its_scope(self):
        self._standing()
        self._start({"builder": [_result(self._effect())],
                     "reviewer": [_review()]})
        fix = self._fix()
        self.assertEqual(self._main(), self.sha_new, self._snapshot())
        permit = self.publication.permit_for(fix)
        (allowance,) = self.publication.allowances()
        (request,) = self.publication.requests(fix)
        self.assertEqual(
            (permit["source_kind"], permit["source_id"],
             permit["request_id"], permit["candidate_commit"],
             permit["expected_old"], allowance["remaining_uses"]),
            ("STANDING_ALLOWANCE", allowance["allowance_id"],
             request["request_id"], self.sha_new, self.sha_old, 2))
        checks = permit["derivation"]["checks"]
        self.assertEqual((checks["standing_basis"], checks["review"][
            "judgment"], checks["scope"]["holds"]), ("sr_1", "ACCEPT", True))
        self.assertEqual(request["review"]["judgment"], "ACCEPT")
        self.assertEqual(permit["derivation"]["rule"], pa.DERIVATION_RULE)

    def test_without_an_accepting_review_nothing_is_requested(self):
        self._standing()
        self._start({"builder": [_result(self._effect())],
                     "reviewer": [_review(judgment="REJECT")]})
        self.assertEqual(self.publication.requests(self._fix()), [])
        self.assertEqual(self._main(), self.sha_old)

    def test_the_standing_objectives_own_work_needs_one_too(self):
        self._standing(received=False)
        standing = problems.standing_objective(self.plan)
        with mock.patch.object(pa.PublicationAuthority, "_standing_basis",
                               lambda _self, oid: "standing"), \
                mock.patch.object(problems, "is_standing",
                                  return_value=True):
            self._start({"builder": [_result(self._effect())],
                         "reviewer": [_review()]})
        permit = self.publication.permit_for(self._fix())
        self.assertIsNotNone(standing)
        self.assertEqual((permit["source_kind"], permit["derivation"][
            "checks"]["standing_basis"]), ("STANDING_ALLOWANCE", "standing"))
        self.assertEqual(self._main(), self.sha_new)

    def test_work_the_standing_objective_did_not_receive_waits(self):
        self._standing(received=False)
        self._start({"builder": [_result(self._effect())], "reviewer": []})
        fix = self._fix()
        self.assertEqual((self._state(fix), self._main()),
                         ("VERIFIED", self.sha_old))
        self.assertIn("%s is not the standing objective's work"
                      % authority_world.reviewed.OBJECTIVE,
                      self._no_match_reasons(fix))

    def test_a_stale_expected_old_value_is_not_covered(self):
        self._standing()
        self._start({"builder": [_result(self._effect())],
                     "reviewer": [_review()]}, left=None)
        fix = self._fix()
        other = self._another_change()
        authority_world._git(self.repo, "update-ref", MAIN, other)
        support.standing_allowance(self.driver, self.repo)
        self._sweep()
        self.assertIsNone(self.publication.permit_for(fix))
        self.assertTrue(any("not the expected old value" in r
                            for r in self._no_match_reasons(fix)))

    def test_another_repository_than_the_recorded_scope_is_not_covered(self):
        scope = problems.standing_scope_record(self.repo)
        scope["repository"]["root_commits"] = ["f" * 40]
        self._standing(scope=scope)
        self._start({"builder": [_result(self._effect())],
                     "reviewer": [_review()]})
        self.assertEqual(self._main(), self.sha_old)
        self.assertIn("the repository is not the one the standing"
                      " objective's recorded scope names",
                      self._no_match_reasons(self._fix()))

    def test_a_spent_allowance_derives_nothing(self):
        self._standing()
        self._start({"builder": [_result(self._effect())],
                     "reviewer": [_review()]}, left=0)
        self.assertEqual(self._main(), self.sha_old)
        self.assertIn("the allowance's 0 uses are spent",
                      self._no_match_reasons(self._fix()))

    def test_an_allowance_of_another_launch_derives_nothing(self):
        self._standing()
        self._start({"builder": [_result(self._effect())],
                     "reviewer": [_review()]}, left=None)
        support.standing_allowance(self.driver, self.repo)
        self.publication.current_launch = SECOND_LAUNCH
        self._sweep()
        self.assertEqual(self._main(), self.sha_old)
        self.assertIsNone(self.publication.permit_for(self._fix()))

    def test_three_uses_per_launch_and_a_new_launch_renews_them(self):
        self._standing()
        self._start({"builder": [_result(self._effect())],
                     "reviewer": [_review()]})
        first = support.standing_allowance(self.driver, self.repo)
        renewed = support.standing_allowance(self.driver, self.repo,
                                             launch_id=SECOND_LAUNCH)
        self.assertNotEqual(first["allowance_id"], renewed["allowance_id"])
        self.assertEqual((first["remaining_uses"], renewed["remaining_uses"],
                          renewed["permitted_uses"]), (2, 3, 3))

    def test_a_sequence_with_a_permit_gets_no_second_one(self):
        fix = self._verified_waiting()
        self.rt.sequencer.grant_permit(fix, permitted_uses=1)
        self.assertEqual(self.publication.derive_permits(), [])
        self.assertEqual(self._rows("SELECT * FROM publication_permits"), [])


class AllowanceEstablishmentTests(_World):
    """D-TF-111: the configuration, not the caller, says whether there is an
    allowance, for which repository, and the record says where it came
    from."""

    def _launch(self, config, launch_id=support.TEST_LAUNCH, tamper=False):
        import hashlib
        data = json.dumps(config, sort_keys=True).encode("utf-8")
        address = self.rt.store.put(data)
        digest = hashlib.sha256(data + (b"x" if tamper else b"")).hexdigest()
        return {"launch_id": launch_id, "configuration_address": address,
                "configuration": {"effective_sha256": "sha256:" + digest}}

    def _establish(self, launch):
        self._verified_waiting()
        return self.publication.establish_standing_allowance(
            launch, self.driver.engineer.environment.delegation_hash)

    def test_self_update_off_establishes_none(self):
        self.assertIsNone(self._establish(self._launch(
            {"authority": {"repo_path": str(self.repo)},
             "deployment": {"self_update": False}})))
        self.assertEqual(self.publication.allowances(), [])

    def test_bytes_that_do_not_hash_to_the_launch_establish_none(self):
        with self.assertRaises(pa.PublicationAuthorityError):
            self._establish(self._launch(
                {"authority": {"repo_path": str(self.repo)},
                 "deployment": {"self_update": True}}, tamper=True))

    def test_a_configuration_for_another_repository_establishes_none(self):
        with self.assertRaises(pa.PublicationAuthorityError):
            self._establish(self._launch(
                {"authority": {"repo_path": str(self.dir / "elsewhere")},
                 "deployment": {"self_update": True}}))

    def test_the_allowance_names_its_configuration_and_delegation(self):
        launch = self._launch({"authority": {"repo_path": str(self.repo)},
                               "deployment": {"self_update": True}})
        allowance = self._establish(launch)
        again = self.publication.establish_standing_allowance(
            launch, self.driver.engineer.environment.delegation_hash)
        self.assertEqual(again["allowance_id"], allowance["allowance_id"])
        self.assertEqual(
            (allowance["target_ref"], allowance["permitted_uses"],
             allowance["review_requirement"], allowance["validity"],
             allowance["configuration"]["effective_sha256"],
             allowance["delegation_hash"]),
            (MAIN, 3, pa.REVIEW_BEFORE_PUBLICATION,
             {"kind": "launch", "launch_id": support.TEST_LAUNCH},
             launch["configuration"]["effective_sha256"],
             self.driver.engineer.environment.delegation_hash))
        journal = [json.loads(r["payload"]) for r in self._rows(
            "SELECT payload FROM transition_journal ORDER BY seq")]
        self.assertEqual([e["subject_id"] for e in journal
                          if e["rule"] == "ch2:establish-allowance"],
                         [allowance["allowance_id"]])


class OperatorAuthorizationTests(_World):
    """D-TF-113: your word binds exact work; another verified sequence keeps
    the authority it had."""

    def test_one_verified_sequence_is_published_on_your_word(self):
        fix = self._verified_waiting()
        authorization = self._authorize(fix)
        self._run_on()
        self.assertEqual(self._main(), self.sha_new)
        permit = self.publication.permit_for(fix)
        (entry,) = authorization["entries"]
        self.assertEqual((permit["source_kind"], permit["source_id"]),
                         (pa.OPERATOR_AUTHORIZATION, entry["entry_id"]))
        (intent,) = self._rows("SELECT * FROM effect_intents WHERE"
                               " sequence_id = ?", fix)
        self.assertEqual((intent["attempt_id"], intent["new_value"],
                          intent["expected_old"], intent["target"],
                          intent["state"]),
                         (permit["attempt_id"], self.sha_new, self.sha_old,
                          MAIN, "HAPPENED"))
        self.assertEqual(self._permit(fix), (1, 1, 0))

    def test_the_selected_sequence_among_several_alone_is_published(self):
        first, second, third = self._two_waiting()
        self._authorize(second, commits={second: third})
        self._run_on()
        self.assertEqual(self._main(), third)
        self.assertIsNotNone(self.publication.permit_for(second))
        self.assertIsNone(self.publication.permit_for(first))
        self.assertEqual([r["sequence_id"] for r in self._rows(
            "SELECT sequence_id FROM permit_state")], [second])
        self.assertEqual(self._state(first), "VERIFIED")

    def test_a_batch_is_one_authorization_and_one_permit_per_sequence(self):
        first, second, third = self._two_waiting()
        authorization = self._authorize(first, second,
                                        commits={second: third})
        self.assertEqual(sorted(e["sequence_id"] for e in
                                authorization["entries"]),
                         sorted([first, second]))
        self._run_on()
        permits = {p["sequence_id"]: p for p in self.publication.permits()}
        # The first to publish moves the branch; the other's expected old
        # value no longer holds, so its entry stays unused.
        published = [s for s in (first, second) if s in permits]
        self.assertEqual(len(published), 1)
        self.assertTrue(all(p["source_kind"] == pa.OPERATOR_AUTHORIZATION
                            for p in permits.values()))

    def test_a_sequence_with_a_permit_already_is_refused(self):
        fix = self._verified_waiting()
        self.rt.sequencer.grant_permit(fix, permitted_uses=1)
        with self.assertRaises(pa.PublicationAuthorityError):
            self._authorize(fix)

    def test_a_sequence_named_twice_is_refused(self):
        fix = self._verified_waiting()
        with self.assertRaises(pa.PublicationAuthorityError):
            self._authorize(fix, fix)

    def test_an_authorization_without_words_is_refused(self):
        fix = self._verified_waiting()
        with self.assertRaises(pa.PublicationAuthorityError):
            self.publication.record_operator_authorization(
                [{"sequence_id": fix, "commit": self.sha_new,
                  "expected_old": self.sha_old}], {})

    def test_the_wrong_candidate_is_refused_at_authorization(self):
        fix = self._verified_waiting()
        with self.assertRaises(pa.PublicationAuthorityError):
            self._authorize(fix, commits={fix: self._another_change()})

    def test_an_entry_for_other_work_covers_nothing(self):
        """An entry whose binding no longer matches the request (the branch
        moved) is evaluated and refused with its reasons."""
        fix = self._verified_waiting()
        self._authorize(fix)
        other = self._another_change()
        authority_world._git(self.repo, "update-ref", MAIN, other)
        self._sweep()
        self.assertIsNone(self.publication.permit_for(fix))
        self.assertTrue(any("not the expected old value" in r
                            for r in self._no_match_reasons(fix)))

    def test_restart_after_authorization_converges(self):
        fix = self._verified_waiting()
        first = self._authorize(fix)
        again = pa.PublicationAuthority(self.rt.sequencer, self.repo,
                                        self.plan.conn)
        replayed = again.record_operator_authorization(
            [{"sequence_id": fix, "commit": self.sha_new,
              "expected_old": self.sha_old}], WORD)
        self.assertEqual(replayed["authorization_id"],
                         first["authorization_id"])
        self.assertEqual(len(self._rows("SELECT * FROM"
                                        " operator_authorizations")), 1)

    def test_restart_after_the_permit_and_after_the_intent_converges(self):
        fix = self._verified_waiting()
        self._authorize(fix)
        self._sweep()
        permit = self.publication.permit_for(fix)
        again = pa.PublicationAuthority(self.rt.sequencer, self.repo,
                                        self.plan.conn)
        self.assertEqual(again.derive_permits(), [])
        self.assertEqual(again.permit_for(fix)["permit_id"],
                         permit["permit_id"])
        self._run_on()
        self.assertEqual(len(self._rows("SELECT * FROM effect_intents WHERE"
                                        " sequence_id = ?", fix)), 1)
        self.assertEqual(len(self.publication.permits()), 1)

    def test_one_permit_use_is_one_effect(self):
        fix = self._verified_waiting()
        self._authorize(fix)
        self._run_on()
        self._run_on()
        self.assertEqual(self._permit(fix), (1, 1, 0))
        self.assertEqual(len(self._rows("SELECT * FROM effect_intents WHERE"
                                        " sequence_id = ?", fix)), 1)


class OperatorCommandTests(_World):
    """D-TF-113: what the operator's command resolves and refuses."""

    def _rt(self):
        return SimpleNamespace(plan=self.plan, db=self.rt.db,
                               store=self.rt.store,
                               sequencer=self.rt.sequencer,
                               _repo_path=self.repo)

    def test_the_command_resolves_exact_work_from_the_sequence(self):
        fix = self._verified_waiting()
        authorization = _operator_authorization(self._rt(), [fix],
                                                "Yes, publish it")
        (entry,) = authorization["entries"]
        self.assertEqual(
            (entry["sequence_id"], entry["candidate_commit"],
             entry["expected_old"], entry["target_ref"],
             entry["objective_id"]),
            (fix, self.sha_new, self.sha_old, MAIN,
             authority_world.reviewed.OBJECTIVE))
        self.assertEqual(authorization["operator_word"]["words"],
                         "Yes, publish it")

    def test_the_bare_flag_reaches_nothing(self):
        self._verified_waiting()
        with self.assertRaises(ConfigError):
            _operator_authorization(self._rt(), [], "Yes, publish it")

    def test_the_command_records_your_words(self):
        fix = self._verified_waiting()
        with self.assertRaises(ConfigError):
            _operator_authorization(self._rt(), [fix], "  ")

    def test_a_sequence_its_run_replaced_or_retired_is_refused(self):
        fix = self._verified_waiting()
        binding = self._binding("implement")
        with self.plan.transaction() as cur:
            self.plan.update_authority_binding(
                cur, binding["binding_id"], status="FAILED",
                superseded_utc=instant(self.clock.now()))
        with self.assertRaises(ConfigError):
            _operator_authorization(self._rt(), [fix], "Yes, publish it")

    def test_a_restart_never_repeats_your_word(self):
        from intelligence import deployment
        argv = deployment.resume_argv(
            ["--root", "R", "engineer", "--authorize-publication", "sq_a",
             "sq_b", "--operator-word", "Yes, publish it", "--trace"])
        self.assertEqual(argv[3:], ["--root", "R", "engineer", "--trace"])


if __name__ == "__main__":
    unittest.main()
