"""D-TF-82: role mail (work order 2026-12-01, the second, phases 4 to 9;
design 2026-11-30 revision 3, PROP-37 to PROP-43 and PROP-48).

- Mailboxes owned by role: ENGINEER@<objective> outlives its runs;
  ORCHESTRATOR@<run> and SESSION@<attempt> close with the run.
- System principals (SYSTEM:DRIVER, SYSTEM:TASKFORCE, SYSTEM:VERIFIER,
  SYSTEM:ROUTER) keep their names and their routes; their mail takes no
  reply.
- The lifecycle, CREATED to CLOSED, each transition one NEXT allows.
- A forward is a new delivery edge with the original's provenance, and a
  reply to it reaches the message's first sender.
- A session's inbox: each message's exact bytes and their sha256, an
  index of all; its outbox: every file kept, the sender bound from the
  assignment, never from the file.
- OBSERVED_READ from a session's transcript (the INPUTS_READ rule) and
  from a role's reasoning record.
- The Engineer's typed actions, each recorded with the message, the
  reasoning, what was sent, to whom and why; its mail budget. An answer
  the router refuses or expires closes its question with why (C46).
- The contract's mail clause, and the transport's inbox and outbox.

Fixture (test_mail): objective obj_1 with run run_1 (units inv, inv2,
rev), objective obj_2 with run run_2 (unit other).
"""

import json
import os
import shutil
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path

from autobot import Store
from intelligence import engineer_mail, mail, prompts
from intelligence.driver import ContinuousDriver
from intelligence.orchestrator import (OrchestrationApplicator,
                                       validate_orchestration_decision)
from test_mail import T0, _Case, _at


class _RoleCase(_Case):

    def setUp(self):
        super(_RoleCase, self).setUp()
        self.store_dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.store_dir, True)
        self.store = Store(self.store_dir)
        self.router = mail.Router(self.plan, forbidden_words=(
            "luna-6-max", "gpt-6-luna", "luna-investigator", "codex"),
            store=self.store)
        for oid in ("obj_1", "obj_2"):
            self.plan.conn.execute(
                "INSERT INTO objectives (objective_id, text, authored_by,"
                " status, created_utc) VALUES (?, 'Survey the catalog.',"
                " 'operator', 'ACTIVE', ?)", (oid, T0))

    def _row(self, mid):
        return dict(self.plan.conn.execute(
            "SELECT * FROM mail_messages WHERE message_id = ?",
            (mid,)).fetchone())

    def _events(self, mid):
        return [dict(r) for r in self.plan.conn.execute(
            "SELECT * FROM mail_events WHERE message_id = ? ORDER BY"
            " event_id", (mid,))]

    def _send(self, sender, kind, body, **kw):
        out = self.router.send(kw.pop("now", T0), sender, kind, body, **kw)
        self.assertIsNone(out["refused"], out)
        return out["messages"][0]


class SystemPrincipalTests(_RoleCase):

    def test_each_system_principal_keeps_its_name_and_its_routes(self):
        for sender, kind, to in (
                (mail.SYSTEM_DRIVER, "PACE", "ORCHESTRATOR@run_1"),
                (mail.SYSTEM_TASKFORCE, "NOTICE", "ORCHESTRATOR@run_1"),
                (mail.SYSTEM_VERIFIER, "NOTICE", "ENGINEER@obj_1")):
            with self.subTest(sender=sender):
                mid = self._send(sender, kind, "a fact", recipient=to)
                self.assertEqual(self._row(mid)["sender"], sender)
                self.assertEqual(self._events(mid)[0]["actor"], sender)
        for sender, kind, to in (
                (mail.SYSTEM_DRIVER, "PACE", "ENGINEER@obj_1"),
                (mail.SYSTEM_VERIFIER, "NOTICE", "SESSION@at_inv"),
                (mail.SYSTEM_TASKFORCE, "QUESTION", "ORCHESTRATOR@run_1"),
                ("SYSTEM:OTHER", "NOTICE", "ORCHESTRATOR@run_1")):
            with self.subTest(sender=sender, refused=True):
                self.assertTrue(self.router.send(
                    T0, sender, kind, "x", recipient=to)["refused"])

    def test_the_verifier_tells_the_engineer_of_an_environment_halt(self):
        from intelligence.taskforce import Taskforce
        mail.fix_settings(self.plan, "obj_1", {}, T0)
        fake = Namespace(plan=self.plan, mail_router=lambda o: self.router)
        fake._mail_for = lambda aid: Taskforce._mail_for(fake, aid)
        out = Taskforce._tell_engineer_environment(
            fake, {"attempt_id": "at_inv"}, "INTERPRETER_MISMATCH",
            {"mismatch": [{"field": "version", "required": ["3.12.11"],
                           "captured": "3.8.10"}]}, "ev_1", _at(1))
        m = self._row(out["messages"][0])
        self.assertEqual((m["sender"], m["mailbox"], m["kind"]),
                         (mail.SYSTEM_VERIFIER, "ENGINEER@obj_1", "NOTICE"))
        self.assertIn("version: required 3.12.11, ran 3.8.10", m["body"])
        self.assertEqual(json.loads(m["origin"])["evidence_id"], "ev_1")

    def test_a_system_message_takes_no_reply(self):
        m = self._send(mail.SYSTEM_VERIFIER, "NOTICE", "env_mismatch",
                       recipient="ENGINEER@obj_1")
        before = self.plan.conn.execute(
            "SELECT COUNT(*) FROM mail_messages").fetchone()[0]
        out = self.router.send(_at(1), "ENGINEER@obj_1", "ANSWER", "Seen.",
                               in_reply_to=m)
        self.assertIn("takes no reply", out["refused"])
        self.assertEqual(out["messages"], [])
        self.assertEqual(self.plan.conn.execute(
            "SELECT COUNT(*) FROM mail_messages").fetchone()[0], before)


class LifecycleTests(_RoleCase):

    def test_a_transition_the_lifecycle_does_not_allow_is_refused(self):
        mid = self._send("SESSION@at_inv", "QUESTION", "Which view?",
                         recipient="ENGINEER@obj_1")
        with self.assertRaises(mail.MailError):
            with self.plan.transaction() as cur:
                self.router._set(cur, T0, mid, mail.OBSERVED_READ)
        self.assertTrue(mail.lifecycle_holds(self.plan, mid))
        self.plan.conn.execute(
            "INSERT INTO mail_events (message_id, status, recorded_utc)"
            " VALUES (?, 'CLOSED', ?)", (mid, T0))
        self.assertFalse(mail.lifecycle_holds(self.plan, mid))

    def test_each_status_is_one_next_allows(self):
        for status, nexts in mail.NEXT.items():
            for n in nexts:
                self.assertIn(n, mail.STATUSES)
        self.assertEqual(mail.NEXT[mail.CREATED],
                         (mail.ADMITTED, mail.REFUSED, mail.EXPIRED))
        for final in mail.FINAL:
            self.assertEqual(mail.NEXT[final], ())


class ForwardTests(_RoleCase):

    def test_a_forward_keeps_its_provenance_and_the_reply_reaches_the_asker(
            self):
        q = self._send("SESSION@at_inv", "QUESTION",
                       "Should part 3 be a unit of its own?",
                       recipient="ENGINEER@obj_1")
        fwd = self.router.forward(_at(1), "ENGINEER@obj_1", q,
                                  "ORCHESTRATOR@run_1", "a planning question",
                                  reasoning_id="mr_x")
        row = self._row(fwd["message_id"])
        self.assertEqual((row["kind"], row["forward_of"], row["mailbox"],
                          row["body_sha256"]),
                         ("FORWARD", q, "ORCHESTRATOR@run_1",
                          self._row(q)["body_sha256"]))
        record = dict(self.plan.conn.execute(
            "SELECT * FROM mail_forwards").fetchone())
        self.assertEqual(
            {k: record[k] for k in (
                "original_message_id", "original_sender",
                "original_recipient", "forwarded_by", "destination",
                "reason", "forward_message_id", "reasoning_id")},
            {"original_message_id": q, "original_sender": "SESSION@at_inv",
             "original_recipient": "ENGINEER@obj_1",
             "forwarded_by": "ENGINEER@obj_1",
             "destination": "ORCHESTRATOR@run_1",
             "reason": "a planning question",
             "forward_message_id": fwd["message_id"],
             "reasoning_id": "mr_x"})
        self.assertEqual(self._row(q)["status"], mail.FORWARDED)
        self.assertEqual(self._row(q)["body"],
                         "Should part 3 be a unit of its own?")
        answer = self._send("ORCHESTRATOR@run_1", "ANSWER",
                            "Keep it in one unit.",
                            in_reply_to=fwd["message_id"], action="ANSWER",
                            now=_at(2))
        self.assertEqual(self._row(answer)["mailbox"], "SESSION@at_inv")
        self.assertEqual(self._row(fwd["message_id"])["status"],
                         mail.RESPONDED)

    def test_a_forward_goes_only_through_forward_to_the_other_role(self):
        q = self._send("SESSION@at_inv", "QUESTION", "Why?",
                       recipient="ENGINEER@obj_1")
        self.assertIn("provenance", self.router.send(
            T0, "ENGINEER@obj_1", "FORWARD", "Why?",
            recipient="ORCHESTRATOR@run_1")["refused"])
        for forwarder, destination in (
                ("ENGINEER@obj_1", "ORCHESTRATOR@run_2"),
                ("ORCHESTRATOR@run_1", "ENGINEER@obj_1"),
                ("ENGINEER@obj_1", "SESSION@at_rev")):
            with self.subTest(forwarder=forwarder, to=destination):
                with self.assertRaises(mail.MailError):
                    self.router.forward(T0, forwarder, q, destination, "r")
        with self.assertRaises(mail.MailError):
            self.router.forward(T0, "ENGINEER@obj_1", q,
                                "ORCHESTRATOR@run_1", "  ")


class ReplyTests(_RoleCase):

    def test_a_session_answers_what_it_received_and_nothing_else(self):
        n = self._send("ORCHESTRATOR@run_1", "QUESTION", "How far are you?",
                       recipient="SESSION@at_inv")
        self.assertEqual(self._row(n)["requires_response"], 1)
        reply = self._send("SESSION@at_inv", "ANSWER", "Two parts done.",
                           in_reply_to=n)
        self.assertEqual(self._row(reply)["mailbox"], "ORCHESTRATOR@run_1")
        self.assertEqual(self._row(n)["status"], mail.RESPONDED)
        action = dict(self.plan.conn.execute(
            "SELECT * FROM mail_actions WHERE message_id = ?",
            (n,)).fetchone())
        self.assertEqual((action["actor"], action["action"],
                          action["outgoing_message_id"]),
                         ("SESSION@at_inv", "REPLY", reply))
        self.assertIn("only a message it received", self.router.send(
            T0, "SESSION@at_inv", "ANSWER", "x",
            recipient="ENGINEER@obj_1")["refused"])
        self.assertIn("own mailbox", self.router.send(
            T0, "SESSION@at_inv2", "ANSWER", "x", in_reply_to=n)["refused"])


class InboxTests(_RoleCase):

    def test_an_inbox_holds_each_message_and_an_index_of_their_bytes(self):
        a = self._send("ENGINEER@obj_1", "NOTICE", "The catalog is back.",
                       recipient="SESSION@at_inv")
        b = self._send("ORCHESTRATOR@run_1", "QUESTION", "How far?",
                       recipient="SESSION@at_inv")
        project = self.router.project_inbox(_at(1), "at_inv", "call_1",
                                            mode="LAUNCH")
        names = [n for n, _d in project["files"]]
        self.assertEqual(names, ["0001-notice.json", "0002-question.json",
                                 "INDEX.json"])
        self.assertEqual(project["message_ids"], [a, b])
        files = dict(project["files"])
        index = json.loads(files["INDEX.json"].decode("utf-8"))
        self.assertEqual([m["sha256"] for m in index["messages"]],
                         [mail.sha_bytes(files[n]) for n in names[:2]])
        rows = [dict(r) for r in self.plan.conn.execute(
            "SELECT * FROM mail_deliveries ORDER BY file_name")]
        self.assertEqual([r["delivery_sha256"] for r in rows],
                         [mail.sha_bytes(files[n]) for n in names[:2]])
        self.assertEqual(self.store.get(rows[0]["address"]),
                         files["0001-notice.json"])
        message = json.loads(files["0002-question.json"].decode("utf-8"))
        self.assertEqual(
            {k: message[k] for k in (
                "message_id", "sender", "recipient", "objective_id",
                "orchestration_id", "unit", "assignment_id",
                "requires_response", "content_sha256")},
            {"message_id": b, "sender": "ORCHESTRATOR@run_1",
             "recipient": "SESSION@at_inv", "objective_id": "obj_1",
             "orchestration_id": "run_1", "unit": "inv",
             "assignment_id": "pa_0", "requires_response": True,
             "content_sha256": self._row(b)["body_sha256"]})
        self.assertIn("respond", message)
        self.assertEqual({self._row(m)["status"] for m in (a, b)},
                         {mail.STAGED})
        self.router.session_delivered(_at(2), "at_inv", [a, b])
        self.assertEqual({self._row(m)["status"] for m in (a, b)},
                         {mail.DELIVERED})
        c = self._send("ENGINEER@obj_1", "ANSWER", "Use seed 2.",
                       recipient="SESSION@at_inv", now=_at(3))
        later = self.router.project_inbox(_at(4), "at_inv", "call_1",
                                          mode="LIVE")
        self.assertEqual([n for n, _d in later["files"]],
                         ["0003-answer.json", "INDEX.json"])
        self.assertEqual(len(json.loads(dict(later["files"])[
            "INDEX.json"].decode("utf-8"))["messages"]), 3)
        self.assertEqual(later["message_ids"], [c])
        self.assertEqual(self.router.project_inbox(
            _at(5), "at_inv", "call_1")["files"], [])
        self.assertTrue(all(mail.lifecycle_holds(self.plan, m)
                            for m in (a, b, c)))


class OutboxTests(_RoleCase):

    def test_the_collector_binds_the_sender_and_keeps_every_file(self):
        q = self._send("ORCHESTRATOR@run_1", "QUESTION", "How far?",
                       recipient="SESSION@at_inv")
        files = [
            ("a.json", json.dumps({
                "type": "QUESTION", "to": "ENGINEER", "subject": "Seeds",
                "body": "Which seed is first?",
                "from": "ENGINEER@obj_1"}).encode("utf-8")),
            ("b.json", json.dumps({"type": "ANSWER", "in_reply_to": q,
                                   "body": "Half done."}).encode("utf-8")),
            ("c.json", b"not json"),
            ("d.json", json.dumps({"type": "NOTE", "to": "SESSION",
                                   "body": "hi"}).encode("utf-8"))]
        out = self.router.collect_outbox(_at(1), "at_inv", "call_1", files)
        self.assertEqual([(r["file"], r["verdict"]) for r in out],
                         [("a.json", "ADMITTED"), ("b.json", "ADMITTED"),
                          ("c.json", "INVALID"), ("d.json", "INVALID")])
        a = self._row(out[0]["message_id"])
        self.assertEqual((a["sender"], a["mailbox"]),
                         ("SESSION@at_inv", "ENGINEER@obj_1"))
        origin = json.loads(a["origin"])
        self.assertEqual(origin["claimed"], {"from": "ENGINEER@obj_1"})
        self.assertEqual(origin["file_sha256"], mail.sha_bytes(files[0][1]))
        self.assertEqual(self.store.get(origin["address"]), files[0][1])
        binding = json.loads(a["sender_binding"])
        self.assertEqual((binding["attempt_id"], binding["assignment_id"]),
                         ("at_inv", "pa_0"))
        self.assertEqual([e["status"] for e in self._events(a["message_id"])],
                         [mail.CREATED, mail.ADMITTED])
        b = self._row(out[1]["message_id"])
        self.assertEqual((b["mailbox"], b["in_reply_to"]),
                         ("ORCHESTRATOR@run_1", q))
        self.assertEqual(self._row(q)["status"], mail.RESPONDED)
        told = [m for m in self._box("SESSION@at_inv")
                if m["sender"] == mail.SYSTEM_TASKFORCE]
        self.assertEqual(len(told), 2)
        self.assertEqual(self.plan.conn.execute(
            "SELECT COUNT(*) FROM mail_collections").fetchone()[0], 4)
        again = self.router.collect_outbox(_at(2), "at_inv", "call_1",
                                           files[:1])
        self.assertEqual(again[0]["verdict"], "DUPLICATE")

    def test_the_envelope_is_checked_key_by_key(self):
        good = {"type": "PROGRESS", "to": "ORCHESTRATOR", "body": "x"}
        self.assertIsNone(mail.parse_envelope(json.dumps(good).encode())[1])
        for bad, why in (
                (dict(good, to="SESSION"), "to is"),
                (dict(good, extra=1), "unknown keys"),
                (dict(good, urgency="now"), "urgency"),
                (dict(good, in_reply_to="m1"), "message id"),
                (dict(good, body=""), "body"),
                ({"type": "ANSWER", "body": "x"}, "in_reply_to"),
                (dict(good, refs={"people": []}), "refs")):
            with self.subTest(bad=bad):
                self.assertIn(why, mail.parse_envelope(
                    json.dumps(bad).encode())[1])


class ReadTests(_RoleCase):

    def test_a_message_is_read_when_its_id_and_text_are_in_the_transcript(
            self):
        a = self._send("ENGINEER@obj_1", "ANSWER",
                       'The digest view is "dgst".\nUse the second seed.',
                       recipient="SESSION@at_inv")
        b = self._send("ENGINEER@obj_1", "NOTICE", "A line nobody read.",
                       recipient="SESSION@at_inv")
        project = self.router.project_inbox(_at(1), "at_inv", "call_1")
        self.router.session_delivered(_at(1), "at_inv",
                                      project["message_ids"])
        shown = dict(project["files"])["0001-answer.json"].decode("utf-8")
        transcript = "\n".join(json.dumps(r) for r in (
            {"type": "session_meta", "id": "s1"},
            {"type": "function_call_output", "output": shown}))
        marked = self.router.observe_session_reads(
            _at(2), "at_inv", transcript.encode("utf-8"), "sha256:t")
        self.assertEqual(marked, [a])
        self.assertEqual(self._row(b)["status"], mail.DELIVERED)
        evidence = json.loads(self._events(a)[-1]["evidence"])
        self.assertEqual((evidence["lines_seen"], evidence["lines_total"],
                          evidence["transcript"]), (2, 2, "sha256:t"))
        self.assertEqual(self.router.observe_session_reads(
            _at(3), "at_inv", b"\x28\xb5\x2f\xfdzstd", None), [])

    def test_a_read_names_the_bytes_it_was_read_in(self):
        a = self._send("ENGINEER@obj_1", "ANSWER", "Use the second seed.",
                       recipient="SESSION@at_inv")
        b = self._send("ENGINEER@obj_1", "NOTICE", "The catalog is back.",
                       recipient="SESSION@at_inv")
        project = self.router.project_inbox(_at(1), "at_inv", "call_1")
        self.router.session_delivered(_at(1), "at_inv",
                                      project["message_ids"])
        files = dict(project["files"])
        live = (json.dumps({"type": "function_call_output", "output": files[
            "0001-answer.json"].decode("utf-8")}) + "\n").encode("utf-8")
        self.assertEqual(self.router.observe_session_reads(
            _at(2), "at_inv", live, live=True), [a])
        evidence = json.loads(self._events(a)[-1]["evidence"])
        self.assertEqual((evidence["transcript"], evidence["observed"],
                          evidence["transcript_prefix"]),
                         (None, "LIVE", {"bytes": len(live),
                                         "sha256": mail.sha_bytes(live)}))
        final = live + (json.dumps({"type": "function_call_output",
                                    "output": files["0002-notice.json"]
                                    .decode("utf-8")}) + "\n").encode("utf-8")
        self.assertEqual(self.router.observe_session_reads(
            _at(3), "at_inv", final, "sha256:final"), [b])
        evidence = json.loads(self._events(b)[-1]["evidence"])
        self.assertEqual((evidence["transcript"], evidence["observed"],
                          evidence["transcript_prefix"]),
                         ("sha256:final", "AT_COLLECTION",
                          {"bytes": len(final),
                           "sha256": mail.sha_bytes(final)}))


class _LiveSession:
    """A transport over one running session: what its outbox holds and its
    transcript as the provider has written it so far."""

    def __init__(self, outbox, transcript):
        self.outbox, self.transcript, self.sent = outbox, transcript, []

    def read_outbox(self, call_id):
        return [f for f in self.outbox if f[0] not in self.sent]

    def read_transcript(self, call_id):
        return self.transcript

    def mark_sent(self, call_id, name, message_id=None):
        self.sent.append(name)
        return True

    def deliver_mail(self, call_id, files):
        return True


class AnswerReadTests(_RoleCase):
    """D-TF-83: a session's read of a message it answers is recorded before
    its answer disposes of the message (the mail proof's defect: the
    Taskforce collected the answer mid-run, and the read was never
    recorded)."""

    def setUp(self):
        super(AnswerReadTests, self).setUp()
        mail.fix_settings(self.plan, "obj_1", {}, T0)
        self.q = self._send("ORCHESTRATOR@run_1", "QUESTION",
                            "Is the catalog back?\nSay which view you read.",
                            recipient="SESSION@at_inv")
        project = self.router.project_inbox(_at(1), "at_inv", "call_1")
        self.router.session_delivered(_at(1), "at_inv",
                                      project["message_ids"])
        shown = next(data for name, data in project["files"]
                     if name != mail.INDEX_FILE)
        self.read = (json.dumps({"timestamp": "2026-12-01T09:02:00.000Z",
                                 "type": "function_call_output",
                                 "output": shown.decode("utf-8")})
                     + "\n").encode("utf-8")
        self.answer = [("a.json", json.dumps({
            "type": "ANSWER", "in_reply_to": self.q,
            "body": "It is back; I read the digest view."}).encode("utf-8"))]

    def _taskforce(self, transport):
        from intelligence.taskforce import Taskforce
        fake = Namespace(plan=self.plan, transport=transport,
                         mail_router=lambda objective: self.router)
        fake._attempts_in = lambda states: [{"attempt_id": "at_inv",
                                             "call_id": "call_1"}]
        for name in ("_mail_for", "_collect_outbox", "_observe_live_reads"):
            if hasattr(Taskforce, name):
                setattr(fake, name, getattr(Taskforce, name).__get__(fake))
        return fake, Taskforce

    def _lifecycle(self, mid):
        return [e["status"] for e in self._events(mid)]

    def test_a_running_sessions_answer_is_collected_after_its_read(self):
        transport = _LiveSession(self.answer, self.read)
        fake, Taskforce = self._taskforce(transport)
        out = Taskforce.pump_mail(fake, _at(3))
        self.assertEqual([r["verdict"] for r in out["collected"]],
                         ["ADMITTED"])
        self.assertEqual(self._lifecycle(self.q),
                         [mail.CREATED, mail.ADMITTED, mail.STAGED,
                          mail.DELIVERED, mail.OBSERVED_READ,
                          mail.RESPONDED])
        read = json.loads(next(e for e in self._events(self.q)
                               if e["status"] == mail.OBSERVED_READ)[
            "evidence"])
        self.assertEqual((read["observed"], read["transcript"],
                          read["transcript_prefix"]),
                         ("LIVE", None, {"bytes": len(self.read),
                                         "sha256": mail.sha_bytes(
                                             self.read)}))
        self.assertEqual(transport.sent, ["a.json"])

    def test_without_a_transcript_to_read_the_answer_still_goes(self):
        fake, Taskforce = self._taskforce(_LiveSession(self.answer, None))
        Taskforce.pump_mail(fake, _at(3))
        self.assertEqual(self._lifecycle(self.q)[-2:],
                         [mail.DELIVERED, mail.RESPONDED])

    def test_at_a_sessions_end_its_reads_come_before_its_outbox(self):
        transport = _LiveSession(self.answer, None)
        fake, Taskforce = self._taskforce(transport)
        out = Taskforce._mail_at_collect(
            fake, {"attempt_id": "at_inv", "call_id": "call_1"},
            {"witness_files": [("obj-13", "agent_clis", self.read)]},
            {"obj-13": "sha256:witness"}, _at(4))
        self.assertEqual((out["read"], [r["verdict"]
                                        for r in out["collected"]]),
                         ([self.q], ["ADMITTED"]))
        self.assertEqual(self._lifecycle(self.q)[-3:],
                         [mail.DELIVERED, mail.OBSERVED_READ,
                          mail.RESPONDED])
        read = json.loads(next(e for e in self._events(self.q)
                               if e["status"] == mail.OBSERVED_READ)[
            "evidence"])
        self.assertEqual((read["observed"], read["transcript"]),
                         ("AT_COLLECTION", "sha256:witness"))

    def test_a_roles_reasoning_record_names_what_it_read(self):
        q = self._send("SESSION@at_inv", "QUESTION", "Which view?",
                       recipient="ENGINEER@obj_1")
        other = self._send("SESSION@at_inv", "PROGRESS", "Half.",
                           recipient="ORCHESTRATOR@run_1")
        rid, address = self.router.record_reasoning(
            _at(1), "ENGINEER", "ENGINEER@obj_1", "sha256:d",
            {"messages": [{"message_id": q}]})
        self.assertEqual(self.router.record_reasoning(
            _at(2), "ENGINEER", "ENGINEER@obj_1", "sha256:d",
            {"messages": [{"message_id": q}]})[0], rid)
        marked = self.router.observed_by_role(_at(1), "ENGINEER@obj_1",
                                              [q, other], rid, address)
        self.assertEqual(marked, [q])
        self.assertEqual([e["status"] for e in self._events(q)],
                         [mail.CREATED, mail.ADMITTED, mail.DELIVERED,
                          mail.OBSERVED_READ])
        self.assertEqual(json.loads(self._events(q)[-1]["evidence"])[
            "reasoning_id"], rid)
        self.assertEqual(self._row(other)["status"], mail.ADMITTED)


class ClosureTests(_RoleCase):

    def test_the_run_closes_its_own_mailboxes_with_each_disposition(self):
        p = self._send(mail.SYSTEM_DRIVER, "PACE", "Unit inv runs long.",
                       recipient="ORCHESTRATOR@run_1")
        s = self._send("SESSION@at_inv", "SCOPE_REPORT", "Three parts.",
                       recipient="ORCHESTRATOR@run_1")
        n = self._send("ORCHESTRATOR@run_1", "NOTICE", "For your record.",
                       recipient="SESSION@at_inv")
        e = self._send("SESSION@at_inv", "QUESTION", "Which view?",
                       recipient="ENGINEER@obj_1")
        project = self.router.project_inbox(_at(1), "at_inv", "call_1")
        self.router.session_delivered(_at(1), "at_inv",
                                      project["message_ids"])
        self.router.close(_at(1), p, mail.ACKNOWLEDGED, "noted",
                          actor="ORCHESTRATOR@run_1")
        with self.assertRaises(mail.MailError):
            self.router.close(_at(1), s, mail.ACKNOWLEDGED, "not yours",
                              actor="ENGINEER@obj_1")
        expired = self.router.close_run(_at(2), "run_1")
        self.assertEqual(expired, [s])
        self.assertEqual({m: self._row(m)["status"] for m in (p, s, n, e)},
                         {p: mail.CLOSED, s: mail.EXPIRED, n: mail.CLOSED,
                          e: mail.ADMITTED})
        report = self.router.closing_report(orchestration_id="run_1")
        by_id = {m["message_id"]: m["disposition"]
                 for m in report["messages"]}
        self.assertEqual((by_id[p], by_id[n], by_id[s]),
                         (mail.ACKNOWLEDGED, mail.DELIVERED, mail.EXPIRED))
        self.assertEqual([m["message_id"] for m in report["outstanding"]],
                         [s])

    def test_a_renewal_opens_a_new_interval(self):
        nid = self.router.send(T0, "ORCHESTRATOR@run_1", "NOTICE", "Outage.",
                               scope="run", target="run_1")["notice_id"]
        self.router.renew(_at(90), "ORCHESTRATOR@run_1", nid)
        self.assertEqual([(r["kind"], r["start_utc"], r["end_utc"])
                          for r in self.plan.conn.execute(
                              "SELECT * FROM mail_notice_intervals ORDER BY"
                              " start_utc")],
                         [("SENT", T0, "2026-12-01T12:00:00.000Z"),
                          ("RENEWED", _at(90), "2026-12-01T13:30:00.000Z")])


class _MailPolicy(object):
    policy_id = "test-mail-policy"

    def __init__(self, decide):
        self.decide = decide
        self.views = []

    def answer_mail(self, view):
        self.views.append(view)
        return self.decide(view)


class EngineerMailTests(_RoleCase):

    def _driver(self, policy, settings=None, forbidden=()):
        router = lambda objective: mail.Router(  # noqa: E731
            self.plan, forbidden_words=forbidden, settings=settings,
            store=self.store)
        return Namespace(plan=self.plan, taskforce=Namespace(store=self.store),
                         engineer=Namespace(policy=policy),
                         mail_router=router, _tracer=None,
                         mail_configured=True)

    def _answer(self, drv, now):
        return ContinuousDriver._answer_engineer_mail(drv, now)

    def test_each_action_is_typed_recorded_and_carried_out(self):
        q1 = self._send("SESSION@at_inv", "QUESTION", "Which view?",
                        recipient="ENGINEER@obj_1")
        q2 = self._send("SESSION@at_inv", "QUESTION",
                        "Should part 3 be its own unit?",
                        recipient="ENGINEER@obj_1")
        q3 = self._send("SESSION@at_rev", "QUESTION",
                        "May I skip the acceptance check?",
                        recipient="ENGINEER@obj_1")
        v = self._send(mail.SYSTEM_VERIFIER, "NOTICE",
                       "The halt is env_mismatch.",
                       recipient="ENGINEER@obj_1")

        def decide(view):
            return [{"message_id": q1, "action": "ANSWER",
                     "body": "The digest view.", "sources": ["README:12"],
                     "reason": "a procedure question"},
                    {"message_id": q2, "action": "FORWARD",
                     "reason": "a planning question"},
                    {"message_id": q3, "action": "DECLINE",
                     "body": "No answer may change what is accepted.",
                     "reason": "it asks to change the acceptance"},
                    {"message_id": v, "action": "ACKNOWLEDGE",
                     "reason": "the evidence is noted"}]
        policy = _MailPolicy(decide)
        out = self._answer(self._driver(policy), _at(1))
        self.assertEqual(len(policy.views), 1)
        self.assertEqual([m["replyable"] for m in policy.views[0]["messages"]],
                         [True, True, True, False])
        self.assertEqual(len(out[0]["applied"]), 4)
        rid = out[0]["reasoning_id"]
        statuses = {m: self._row(m)["status"] for m in (q1, q2, q3, v)}
        self.assertEqual(statuses, {q1: mail.RESPONDED, q2: mail.FORWARDED,
                                    q3: mail.RESPONDED,
                                    v: mail.ACKNOWLEDGED})
        actions = {r["message_id"]: dict(r) for r in self.plan.conn.execute(
            "SELECT * FROM mail_actions WHERE mailbox = 'ENGINEER@obj_1'")}
        self.assertEqual({m: a["action"] for m, a in actions.items()},
                         {q1: "ANSWER", q2: "FORWARD", q3: "DECLINE",
                          v: "ACKNOWLEDGE"})
        self.assertTrue(all(a["reasoning_id"] == rid and
                            a["actor"] == "ENGINEER@obj_1"
                            for a in actions.values()))
        answer = self._row(actions[q1]["outgoing_message_id"])
        self.assertEqual((answer["mailbox"], answer["kind"],
                          answer["in_reply_to"]),
                         ("SESSION@at_inv", "ANSWER", q1))
        self.assertIn("Sources: README:12", answer["body"])
        self.assertEqual(actions[q1]["content_sha256"],
                         answer["body_sha256"])
        decline = self._row(actions[q3]["outgoing_message_id"])
        self.assertEqual((decline["mailbox"], decline["kind"]),
                         ("SESSION@at_rev", "DECLINE"))
        forward = self._row(actions[q2]["outgoing_message_id"])
        self.assertEqual((forward["mailbox"], forward["forward_of"]),
                         ("ORCHESTRATOR@run_1", q2))
        record = json.loads(self.store.get(self.plan.conn.execute(
            "SELECT address FROM mail_reasoning WHERE reasoning_id = ?",
            (rid,)).fetchone()["address"]).decode("utf-8"))
        self.assertEqual([m["message_id"] for m in record["messages"]],
                         [q1, q2, q3, v])
        self.assertEqual(self._answer(self._driver(policy), _at(2)), [])

    def test_a_raised_problem_becomes_the_engineers_finding(self):
        q = self.router.collect_outbox(_at(0), "at_inv", "call_1", [(
            "p.json", json.dumps({
                "type": "QUESTION", "to": "ENGINEER",
                "body": "The gate refuses every Get-Content."}).encode())])[
            0]["message_id"]
        policy = _MailPolicy(lambda view: [{
            "message_id": q, "action": "RAISE_PROBLEM",
            "reason": "a fault in the gate's configuration",
            "problem": {"summary": "The gate refuses Get-Content.",
                        "finding_class": "implementation_defect",
                        "affected_paths": ["config.toml"],
                        "acceptance": ["a Get-Content is admitted"]}}])
        out = self._answer(self._driver(policy), _at(1))
        applied = out[0]["applied"][0]
        self.assertTrue(applied["finding_id"])
        finding = self.plan.conn.execute(
            "SELECT * FROM findings WHERE finding_id = ?",
            (applied["finding_id"],)).fetchone()
        self.assertEqual(finding["sequence_id"], "sq_inv")
        self.assertIn(q, finding["statement"])
        self.assertEqual(self._row(q)["status"], mail.RESPONDED)

    def test_a_raised_problem_has_its_owner_before_a_planner_looks(self):
        """Work order 6, launch A (D-TF-122): a problem raised by mail
        becomes a finding after the step has given out owners, and the
        Delegator may consume it in that same step. The finding gets its
        owner at once, so no planner consumes a finding nobody owns."""
        from intelligence import ownership
        q = self.router.collect_outbox(_at(0), "at_inv", "call_1", [(
            "p.json", json.dumps({
                "type": "QUESTION", "to": "ENGINEER",
                "body": "The sandbox refuses git add."}).encode())])[
            0]["message_id"]
        policy = _MailPolicy(lambda view: [{
            "message_id": q, "action": "RAISE_PROBLEM",
            "reason": "the worktree's metadata is outside the sandbox",
            "problem": {"summary": "A Luna session cannot commit.",
                        "finding_class": "external_dependency",
                        "affected_paths": ["config.toml"],
                        "acceptance": ["a builder session can commit"]}}])
        out = self._answer(self._driver(policy), _at(1))
        finding_id = out[0]["applied"][0]["finding_id"]
        owner = ownership.ownership(self.plan, finding_id)
        self.assertIsNotNone(owner, "the finding has no owner")
        self.assertEqual(owner["assigned_utc"], _at(1))

    def test_a_spent_budget_asks_nobody_and_declines_questions(self):
        q = self._send("SESSION@at_inv", "QUESTION", "Which view?",
                       recipient="ENGINEER@obj_1")
        p = self._send(mail.SYSTEM_VERIFIER, "NOTICE", "A fact.",
                       recipient="ENGINEER@obj_1")
        policy = _MailPolicy(lambda view: self.fail("asked"))
        out = self._answer(self._driver(policy, {"mail_answers": 0}),
                           _at(1))
        self.assertEqual(policy.views, [])
        self.assertEqual(len(out[0]["applied"]), 2)
        self.assertEqual((self._row(q)["status"], self._row(p)["status"]),
                         (mail.RESPONDED, mail.ACKNOWLEDGED))
        self.assertEqual(engineer_mail.answers_used(self.plan, "obj_1"), 0)

    def _replies(self, mid):
        return [dict(r) for r in self.plan.conn.execute(
            "SELECT * FROM mail_messages WHERE in_reply_to = ?", (mid,))]

    def test_an_answer_to_a_session_that_has_finished_closes_it(self):
        """C46 (2026-12-09): the session asked, then finished before the
        Engineer answered. The router mints the answer EXPIRED; the
        question is closed with why, so the next step has nothing to
        replay: no second answer, no activity (stage F's resume sent 512
        answers to each of three questions in 17 minutes)."""
        q = self._send("SESSION@at_inv", "QUESTION", "Which view?",
                       recipient="ENGINEER@obj_1")
        self.plan.conn.execute("UPDATE project_assignments SET status ="
                               " 'SETTLED' WHERE attempt_id = 'at_inv'")
        policy = _MailPolicy(lambda view: [{
            "message_id": q, "action": "ANSWER", "body": "The digest view.",
            "reason": "a procedure question"}])
        out = self._answer(self._driver(policy), _at(1))
        self.assertEqual(out[0]["applied"][0]["refused"],
                         "the session has finished")
        row = self._row(q)
        self.assertEqual(row["status"], mail.ACKNOWLEDGED)
        self.assertEqual(row["status_reason"],
                         "the answer was refused: the session has finished")
        self.assertEqual([r["status"] for r in self._replies(q)],
                         [mail.EXPIRED])
        self.assertEqual(self._answer(self._driver(policy), _at(2)), [])
        self.assertEqual(len(self._replies(q)), 1)
        self.assertEqual(len(policy.views), 1)

    def test_an_answer_the_router_refuses_closes_its_question(self):
        """C46: the answer names a route, which mail never carries (I-37).
        The router mints it REFUSED; the question is closed with why
        instead of being answered again on every later step."""
        q = self._send("SESSION@at_inv", "QUESTION", "Which settings apply?",
                       recipient="ENGINEER@obj_1")
        policy = _MailPolicy(lambda view: [{
            "message_id": q, "action": "ANSWER",
            "body": "The luna-6-max route sets them.",
            "reason": "a settings question"}])
        out = self._answer(self._driver(policy, forbidden=("luna-6-max",)),
                           _at(1))
        self.assertIn("(I-37)", out[0]["applied"][0]["refused"])
        row = self._row(q)
        self.assertEqual(row["status"], mail.ACKNOWLEDGED)
        self.assertIn("(I-37)", row["status_reason"])
        self.assertEqual([r["status"] for r in self._replies(q)],
                         [mail.REFUSED])
        self.assertEqual(self._answer(
            self._driver(policy, forbidden=("luna-6-max",)), _at(2)), [])
        self.assertEqual(len(self._replies(q)), 1)

    def test_a_raised_problem_for_a_finished_session_closes_it(self):
        """C46: the problem is recorded once; its answer cannot reach the
        session that has finished, and the question is closed with what
        was recorded instead of raising it again on every later step."""
        q = self.router.collect_outbox(_at(0), "at_inv", "call_1", [(
            "p.json", json.dumps({
                "type": "QUESTION", "to": "ENGINEER",
                "body": "The gate refuses every Get-Content."}).encode())])[
            0]["message_id"]
        self.plan.conn.execute("UPDATE project_assignments SET status ="
                               " 'SETTLED' WHERE attempt_id = 'at_inv'")
        policy = _MailPolicy(lambda view: [{
            "message_id": q, "action": "RAISE_PROBLEM",
            "reason": "a fault in the gate's configuration",
            "problem": {"summary": "The gate refuses Get-Content.",
                        "finding_class": "implementation_defect",
                        "affected_paths": ["config.toml"],
                        "acceptance": ["a Get-Content is admitted"]}}])
        out = self._answer(self._driver(policy), _at(1))
        finding_id = out[0]["applied"][0]["finding_id"]
        self.assertTrue(finding_id)
        row = self._row(q)
        self.assertEqual(row["status"], mail.ACKNOWLEDGED)
        self.assertIn(finding_id, row["status_reason"])
        self.assertEqual(self._answer(self._driver(policy), _at(2)), [])
        self.assertEqual(self.plan.conn.execute(
            "SELECT COUNT(*) FROM findings").fetchone()[0], 1)

    def test_an_unusable_action_is_refused_by_its_validation(self):
        v = {"m1": {"message_id": "m1", "replyable": False,
                    "from": "the verifier"}}
        self.assertIn("takes no reply", engineer_mail.validate_action(
            {"message_id": "m1", "action": "ANSWER", "body": "x"}, v)[1])
        self.assertIn("no message", engineer_mail.validate_action(
            {"message_id": "m9", "action": "ACKNOWLEDGE", "reason": "r"},
            v)[1])
        self.assertIn("problem.summary", engineer_mail.validate_action(
            {"message_id": "m1", "action": "RAISE_PROBLEM", "reason": "r"},
            v)[1])


class DelegatorMailTests(_RoleCase):

    def _apply(self, decision, now=T0):
        applicator = OrchestrationApplicator(
            self.plan, orchestration_id="run_1", router=self.router,
            mail_reasoning_id="mr_cycle")
        return applicator._apply_one(
            validate_orchestration_decision(decision), now)

    def test_the_delegator_forwards_with_provenance_under_its_reasoning(self):
        s = self._send("SESSION@at_inv", "SUPPORT_REQUEST",
                       "The terminal will not take commands.",
                       recipient="ORCHESTRATOR@run_1")
        out = self._apply({"class": "FORWARD_MESSAGE", "message_id": s,
                           "reason": "an environment question"})
        self.assertEqual(out["status"], "APPLIED")
        fwd = self._row(out["messages"][0])
        self.assertEqual((fwd["mailbox"], fwd["forward_of"]),
                         ("ENGINEER@obj_1", s))
        self.assertEqual(self.plan.conn.execute(
            "SELECT reasoning_id FROM mail_forwards").fetchone()[0],
            "mr_cycle")
        self.assertEqual(self._apply({"class": "FORWARD_MESSAGE",
                                      "message_id": s,
                                      "reason": "again"})["status"],
                         "REJECTED")

    def test_acknowledging_records_the_action_under_its_reasoning(self):
        p = self._send(mail.SYSTEM_DRIVER, "PACE", "slow",
                       recipient="ORCHESTRATOR@run_1")
        self._apply({"class": "ACKNOWLEDGE", "message_ids": [p],
                     "reason": "the long unit"})
        action = dict(self.plan.conn.execute(
            "SELECT * FROM mail_actions WHERE message_id = ?",
            (p,)).fetchone())
        self.assertEqual((action["actor"], action["action"],
                          action["reasoning_id"]),
                         ("ORCHESTRATOR@run_1", "ACKNOWLEDGE", "mr_cycle"))


class ContractClauseTests(unittest.TestCase):

    def _prompt(self, mail_on, governed=True, fin="READ_ONLY"):
        return prompts.compose_specialist_prompt(
            "Survey the catalog.", fin, governed=governed, mail=mail_on,
            allowed_paths=["docs/"])

    def test_the_clause_is_frozen_only_while_mail_is_on(self):
        off, on = self._prompt(False), self._prompt(True)
        self.assertNotIn(prompts.MAIL_HEADING, off)
        self.assertIn(prompts.NO_QUESTIONS, off)
        self.assertIn(prompts.MAIL_HEADING, on)
        self.assertNotIn(prompts.NO_QUESTIONS, on)
        self.assertIn(prompts.MAIL_QUESTIONS, on)
        self.assertIn("except your messages in .autobot/outbox/", on)
        self.assertIn("are the only files this assignment writes", on)
        self.assertNotIn("is the one kind of file this assignment writes",
                         on)

    def test_each_kind_of_contract_says_what_its_mail_is(self):
        ungoverned = self._prompt(True, governed=False)
        self.assertIn("This assignment sends no mail", ungoverned)
        self.assertIn("create no file", ungoverned)
        source = self._prompt(True, fin="SOURCE_MODIFYING")
        self.assertIn(prompts.MAIL_SOURCE_SENTENCE.strip(), source)
        self.assertTrue(source.rstrip().endswith("--- END CONTRACT ---"))


class TransportMailTests(unittest.TestCase):

    def setUp(self):
        from autobot.autoswarm_transport import AutoSwarmTransport
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.workspace = Path(self.root) / "ws"
        self.worktree = self.workspace / "autobot-wt-1"
        self.worktree.mkdir(parents=True)
        home = Path(self.root) / "home"
        (home / "calls" / "call_1").mkdir(parents=True)
        (home / "calls" / "call_1" / "task.json").write_text(json.dumps(
            {"workspace": str(self.worktree)}), encoding="utf-8")
        self.transport = AutoSwarmTransport(Store(os.path.join(
            self.root, "store")), home, self.workspace)

    def test_the_inbox_is_written_and_the_outbox_read_and_moved(self):
        self.assertTrue(self.transport.deliver_mail(
            "call_1", [("0001-notice.json", b"{}"),
                       ("INDEX.json", b"{\"messages\": []}")]))
        inbox = self.worktree / ".autobot" / "inbox"
        self.assertEqual(sorted(p.name for p in inbox.iterdir()),
                         ["0001-notice.json", "INDEX.json"])
        outbox = self.worktree / ".autobot" / "outbox"
        (outbox / "q.json").write_bytes(b"{\"type\": \"QUESTION\"}")
        self.assertEqual(self.transport.read_outbox("call_1"),
                         [("q.json", b"{\"type\": \"QUESTION\"}")])
        self.assertTrue(self.transport.mark_sent("call_1", "q.json",
                                                 "mm_" + "a" * 32))
        self.assertEqual(self.transport.read_outbox("call_1"), [])
        self.assertEqual([p.name for p in (outbox / "sent").iterdir()],
                         ["mm_%s-q.json" % ("a" * 32)])
        self.assertFalse(self.transport.deliver_mail("call_absent", []))

    def test_a_running_sessions_transcript_is_read_as_it_stands(self):
        from autobot.autoswarm_transport import AutoSwarmTransport
        codex = Path(self.root) / "codex"
        day = codex / "2026" / "12" / "01"
        day.mkdir(parents=True)
        home = Path(self.root) / "home"
        transport = AutoSwarmTransport(
            Store(os.path.join(self.root, "store")), home, self.workspace,
            codex_sessions_root=codex)
        self.assertIsNone(transport.read_transcript("call_1"))
        (home / "calls" / "call_1" / "handle.json").write_text(json.dumps(
            {"native_session_id": "sid-1"}), encoding="utf-8")
        self.assertIsNone(transport.read_transcript("call_1"))
        rollout = day / "rollout-2026-12-01T09-00-00-sid-1.jsonl"
        rollout.write_bytes(b"{\"type\": \"session_meta\"}\n")
        self.assertEqual(transport.read_transcript("call_1"),
                         b"{\"type\": \"session_meta\"}\n")
        with open(str(rollout), "ab") as fh:
            fh.write(b"{\"type\": \"function_call_output\"}\n")
        self.assertEqual(transport.read_transcript("call_1"),
                         b"{\"type\": \"session_meta\"}\n"
                         b"{\"type\": \"function_call_output\"}\n")
        self.assertIsNone(transport.read_transcript("call_absent"))


if __name__ == "__main__":
    unittest.main()
