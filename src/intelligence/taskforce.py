"""The Taskforce pump: staffing project work and carrying it through
execution.

Two responsibilities live in the Taskforce, and they are different in
kind:

- THE PERSISTENT ORGANIZATION (``workforce``): retained membership,
  retained seats, capability history, demonstrated environment
  competence, availability, organizational learning, and the resolution
  of retained capabilities.
- EXECUTION (this module): staffing READY work, projecting the frozen
  contract into a specialist task (obj-10), launching provider sessions
  through the Transport contract (AutoSwarm is the substrate),
  supervising what a running specialist asks permission for, collecting
  producer-original witnesses and artifacts, admitting findings, and
  walking each attempt through the Sequencer's registered transitions.

It holds no authority of its own (D-63, cap-51 forbids it transitions):
every state change below goes through a public Sequencer API, which
enforces lease, fence, budgets and the frozen rows regardless of what
this code asks for. A retained or established seat changes WHO is staffed
and nothing else — the same TaskContractRecord, AttemptContract,
ExecutionManifest, Collector, Verifier and Sequencer stand in front of
every specialist.

Staffing. The work requirement names a capability and a role and nothing
else: no provider, no model, no specialist — it is frozen into the
TaskContractRecord. WHO executes one attempt is a ProjectAssignment, and
it comes about on one of two paths:

    capability request      the Taskforce resolves an available retained
                            member
    explicit selection      the Engineer, as Project Manager, names an
                            outside specialist for this project

The pump applies whichever the Project Manager decided (an assignment
decision recorded by ``ASSIGN_SPECIALIST``), and treats work with no
decision as a capability request. The Taskforce NEVER brings an outside
specialist onto a project itself: when no retained seat can take the
work, the pump says so (``staffing_unavailable``) and the work waits for
the Project Manager. Provider and model are resolved from the assigned
specialist's route, downstream of all of this. The assignment and its
reasons are persisted BEFORE anything launches, and assigning anyone
creates no Taskforce membership.

Allocation discipline (the Engineer's gate): a sequence's FIRST attempt
is authorized by its originating admitted proposal; every LATER attempt
(a repair after t-s11, a retry after t-s08) requires an explicit
authorization minted by a REPAIR_TASK/ASSIGN_SPECIALIST proposal —
failures never re-execute themselves, and findings never become work
without the Engineer's say. The pump asks the Sequencer for the retry arc
itself (t-s08: an attempt that failed at the provider returns its
sequence to READY while the frozen retry budget lasts), so the work is
recoverable; what it never does is start the next attempt on its own.

The frozen prompt. When a contract declares its specialist prompt as a
specification input, the specialist is launched on exactly those bytes —
first attempt or repair. A repair executes the SAME frozen requirement;
different instructions are a different contract.

Authority state is the only truth the pump trusts: assignments and
execution slots are plan-store bookkeeping reconciled FROM ledger facts,
never the other way around. Allocation is staged and resumable, so a
restart anywhere between "specialist selected" and "session launched"
continues from the durable stage it reached without a second membership,
a second assignment or a second launch.
"""

import hashlib
import json
import os
import subprocess

from autobot.collector import Collector
from autobot.execution_boundary import launch_with_manifest
from autobot.git_adapter import (
    changed_paths,
    is_object_name,
    mint_candidate_receipt,
    verify_mutation_scope,
)
from autobot.git_executor import (
    execute_local_cas,
    mint_commit_receipt,
    observe_and_resolve,
)
from autobot.models import ConflictError, instant
from autobot.projection import project_prompt
from autobot.publication_authority import (
    STANDING_ALLOWANCE,
    PublicationAuthority,
    PublicationAuthorityError,
)
from autobot.transport import normalize_outcome, reconcile_dispatched
from autobot.verifier_runner import ProductionVerifierRunner

from . import mail as mail_lib
from . import query, supervision, terminals
from . import parts as part_lib
from .demonstrations import DemonstrationRecorder
from .deployment import is_ancestor, ref_commit
from .facts import demonstration_hold
from .outcomes import (
    CANDIDATE_BLOCKED_KEY,
    PUBLICATION_EFFECT,
    PUBLICATION_TRIES,
    TARGET_MOVED_KEY,
    TARGET_MOVED_KIND,
    candidate_effect,
    operator_declined,
)
from .findings import (
    FindingError,
    admit_finding,
    extract_findings,
    extract_review_judgment,
    extract_review_verdict,
    extract_terminal,
)
from .prompts import INPUTS_README, TERMINAL_NOTE, frozen_specialist_prompt
from .proposals_util import canonical_json_digest
from .workforce import (
    MEMBER_STATES,
    SpecialistPool,
    TaskforceRoster,
    TaskforceSeatResolver,
    assignment_identity,
)


def _loads(text, default):
    if not text:
        return default
    try:
        return json.loads(text)
    except ValueError:
        return default


# Claude Code's own file tools read files without a command, so the Helios
# command gate never sees what they read. Read-only work under command
# governance reads through commands (D-TF-40), so on this provider those
# tools are switched off for it, and every read is a gated command whose
# decision is the contract's command-governance witness (obj-12).
# 2026-11-28: pilot 1's stream7 re-run read its six inputs with Read and
# Glob, ran no command, left no obj-12, and its receipt stayed INCOMPLETE
# until the sequence halted. Codex has no such tools: its reads are shell
# commands already.
CLAUDE_CODE_PROVIDER = "claude-code"
UNGOVERNED_READ_TOOLS = ("Read", "Glob", "Grep")
_DISALLOWED_TOOLS_OPTIONS = ("--disallowedTools", "--disallowed-tools")


def _research_recipes():
    """The query recipes a research session is given: this package's own
    research_query.py, byte for byte (work order 7, phase 6)."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "research_query.py")
    with open(path, "rb") as fh:
        return fh.read()


def _governed_read_only(record):
    """READ_ONLY work whose frozen contract requires COMMAND_GOVERNANCE:
    the work that reads through governed commands (and the CODEAPI bridge)."""
    record = record or {}
    return record.get("finalization_class") == "READ_ONLY" and \
        "COMMAND_GOVERNANCE" in (record.get("evidence_requirements") or [])


def _accepted_artifact(ro, store, sequence_id):
    """A sequence's accepted result, read from the content store by the
    address authority admitted for its VERIFIED attempt, or None."""
    accepted = ro.execute(
        "SELECT attempt_id FROM attempts WHERE sequence_id = ? AND"
        " state = 'VERIFIED' ORDER BY rowid DESC LIMIT 1",
        (sequence_id,)).fetchone()
    if accepted is None:
        return None
    artifact = ro.execute(
        "SELECT content_sha256 FROM attempt_artifacts WHERE"
        " attempt_id = ? ORDER BY rowid DESC LIMIT 1",
        (accepted["attempt_id"],)).fetchone()
    if artifact is None:
        return None
    return {"sequence_id": sequence_id,
            "attempt_id": accepted["attempt_id"],
            "content_sha256": artifact["content_sha256"],
            "bytes": store.get(artifact["content_sha256"])}


# B24 (after pilot 4): one tool output shows a session about 30,000
# characters. Claude Code saves a longer one to a file and shows a preview,
# and a governed session cannot read that file (UNGOVERNED_READ_TOOLS are
# switched off), so synthesis 5 and 6 saw 13 of 178 and 21 of 396 lines of
# the previous result they were given. A staged file longer than this is
# also staged in parts of at most this many bytes.
STAGED_PART_BYTES = 16000

# D-TF-103: a standing grant's intention, kept (plan store meta) from before
# its permit exists until the grant is recorded.
STANDING_GRANT_KEY = "standing_grant_intent:"


def _utf8_cut(data, limit):
    """The longest prefix of ``data`` within ``limit`` bytes that ends on a
    UTF-8 character boundary, as a length."""
    cut = limit
    while 0 < cut < len(data) and (data[cut] & 0xC0) == 0x80:
        cut -= 1
    return cut or limit


def staged_parts(name, data, limit=STAGED_PART_BYTES):
    """``data`` in parts of at most ``limit`` bytes, cut at line ends (a
    line longer than a part is cut at a character boundary), named
    ``<name>.part1`` onward: [(part name, bytes)]. The parts joined are
    ``data`` byte for byte. A file within ``limit`` has no parts."""
    if len(data) <= limit:
        return []
    parts, current = [], b""
    for line in data.splitlines(True):
        while len(line) > limit:
            if current:
                parts.append(current)
                current = b""
            cut = _utf8_cut(line, limit)
            parts.append(line[:cut])
            line = line[cut:]
        if current and len(current) + len(line) > limit:
            parts.append(current)
            current = b""
        current += line
    if current:
        parts.append(current)
    return [("%s.part%d" % (name, n), part)
            for n, part in enumerate(parts, 1)]


def _line_count(data):
    if not data:
        return 0
    return data.count(b"\n") + (0 if data.endswith(b"\n") else 1)


def governed_session_args(provider, record, provider_args):
    """The native session arguments one attempt is launched with: the
    route's own, and, for READ_ONLY work whose frozen contract requires
    COMMAND_GOVERNANCE on the Claude Code provider, its file-reading tools
    switched off. A route that already decides which tools are denied is
    left as it is."""
    args = [str(arg) for arg in provider_args or []]
    if str(provider or "").casefold() != CLAUDE_CODE_PROVIDER:
        return args
    record = record or {}
    if record.get("finalization_class") != "READ_ONLY" or \
            "COMMAND_GOVERNANCE" not in (
                record.get("evidence_requirements") or []):
        return args
    if any(arg.split("=", 1)[0] in _DISALLOWED_TOOLS_OPTIONS
           for arg in args):
        return args
    return args + ["--disallowedTools=" + ",".join(UNGOVERNED_READ_TOOLS)]


def proposed_effect(plan, store, attempt_id):
    """The publication effect an attempt's result proposed (its
    target_ref, expected_old and new_value, each a full object name or the
    ref), or None. Read by the Taskforce's readiness and by the operator's
    command alike; the authority plane binds it again before any permit."""
    seat = plan.conn.execute(
        "SELECT artifact_address FROM seats WHERE attempt_id = ?",
        (attempt_id,)).fetchone()
    if seat is None or not seat["artifact_address"]:
        return None
    try:
        text = store.get(seat["artifact_address"]).decode("utf-8")
    except Exception:
        return None
    effect = _loads(text, None)
    if not isinstance(effect, dict):
        import re
        m = re.search(
            r'\{[^{}]*"target_ref"[^{}]*"new_value"[^{}]*\}',
            text, re.DOTALL)
        effect = _loads(m.group(), {}) if m else {}
    needed = ("target_ref", "expected_old", "new_value")
    if not all(isinstance(effect.get(k), str) for k in needed):
        return None
    if not (is_object_name(effect["expected_old"])
            and is_object_name(effect["new_value"])):
        # D-TF-102: a ref or a short name identifies no candidate; what it
        # names can change after it was verified and reviewed.
        return None
    return {k: effect[k] for k in needed}


class Taskforce:
    def __init__(self, plan, sequencer, store, transport, runner=None,
                 pool=None, clock=None, ro_conn=None, repo_path=None,
                 repository_context=None, collector=None,
                 established_threshold=3, gate_root=None,
                 isolate_read_only=False, start_spacing_seconds=0):
        self.plan = plan
        # C43 ([taskforce] start_spacing_seconds): the least time between
        # two session starts. Thirteen research sessions started within
        # about 25 seconds drew HTTP 429 from the provider (stage F); with a
        # spacing, a sweep starts one session and the READY work behind it
        # waits for a later sweep (``paced``). 0 starts everything at once.
        self.start_spacing_seconds = max(0, int(start_spacing_seconds or 0))
        self._last_start = None
        self._paced = []
        # Whether READ_ONLY specialists also work from a frozen source
        # revision in an isolated worktree (the production setting).
        self.isolate_read_only = isolate_read_only
        self.sequencer = sequencer
        self.store = store
        self.transport = transport
        # The registered verifier_runner seat (cap-35): the PRODUCTION
        # runner by default (C4-M1) — it executes exact registered
        # closures and mints canonical obj-19/obj-20; the Taskforce only
        # triggers it and applies the registered transitions on the
        # admitted rows (task_force is on cap-35's forbidden list).
        self.runner = runner or ProductionVerifierRunner(sequencer, store)
        # The organization: the specialist catalog, the durable roster
        # (memberships, seats, project assignments, teams), the resolver
        # of retained capabilities, and the demonstration recorder.
        self.pool = pool if pool is not None else SpecialistPool()
        self.roster = TaskforceRoster(
            plan, self.pool, established_threshold=established_threshold)
        self.resolver = TaskforceSeatResolver(self.roster)
        self.recorder = DemonstrationRecorder(plan, self.roster, ro_conn,
                                              store)
        self.clock = clock
        self.ro = ro_conn
        # B21: a demonstration its review rejected, or whose session had
        # every command refused, counts toward no seat (facts).
        self.roster.hold_reader = lambda demo: demonstration_hold(
            self.plan, self.ro, self.store, demo)
        self.repo_path = repo_path
        # Work order 6 (D-TF-110): the Taskforce asks for a publication; the
        # authority plane decides. It reads the plan store, never writes it.
        self.publication = PublicationAuthority(
            sequencer, repo_path=repo_path,
            plan_conn=getattr(plan, "conn", None))
        self.repository_context = repository_context
        self.gate_root = gate_root if gate_root is not None else getattr(
            transport, "_gate_root", None)
        # The registered collector seat (cap-30): the Taskforce ASKS it to
        # collect; it never classifies, mints or submits a receipt itself
        # (task_force is on cap-30's forbidden list).
        self.collector = collector or Collector(sequencer, store)
        # Calls this process has already handed to the transport: a
        # DISPATCHED attempt is relaunched only across a restart.
        self._launched = set()
        # PROP-39: the mail router for an objective (objective_id ->
        # mail.Router), set by the driver. Without it, or for an objective
        # whose mail settings were not fixed on, no session gets mail.
        self.mail_router = None
        # Work order 7: what research sessions are given (set by the
        # driver): {"databases": {name: path}, "snapshot_dir": path}. Without
        # it a research session gets its profile and recipes and no snapshot.
        self.research = None

    # -------------------------------------------------------------- mail

    def _mail_for(self, attempt_id):
        """(router, session) for an attempt whose objective's contracts
        carry the mail clause, else (None, None)."""
        if self.mail_router is None:
            return None, None
        s = mail_lib.session_of(self.plan, attempt_id)
        if s is None or not s.get("objective_id"):
            return None, None
        settings = mail_lib.settings_of(self.plan, s["objective_id"])
        if not settings or not settings.get("enabled"):
            return None, None
        return self.mail_router(s["objective_id"]), s

    def _stage_mail(self, attempt_id, call_id, now):
        """PROP-39, PROP-48: a session's inbox at launch: every notice in
        effect for its scopes, and any message already addressed to it,
        each as one file with its exact bytes recorded (STAGED). Returns
        (router, message ids) for marking them delivered once the session
        is launched, or (None, None) without mail."""
        stage = getattr(self.transport, "stage_mail", None)
        router, s = self._mail_for(attempt_id)
        if router is None or stage is None:
            return None, None
        router.deliver_at_launch(now, attempt_id)
        project = router.project_inbox(now, attempt_id, call_id,
                                       mode="LAUNCH")
        files = project["files"] or [(mail_lib.INDEX_FILE,
                                      mail_lib.render_index(
                                          mail_lib.principal(
                                              "SESSION", attempt_id), []))]
        stage(call_id, files)
        return router, project["message_ids"]

    def pump_mail(self, now):
        """PROP-39, pull delivery: for each running session whose objective
        has mail, collect what its outbox holds (sent with its sender bound
        from the assignment) and write its new mail into its inbox."""
        out = {"collected": [], "delivered": []}
        read = getattr(self.transport, "read_outbox", None)
        deliver = getattr(self.transport, "deliver_mail", None)
        if self.mail_router is None or (read is None and deliver is None):
            return out
        for att in self._attempts_in(["RUNNING"]):
            router, _s = self._mail_for(att["attempt_id"])
            if router is None:
                continue
            out["collected"] += [r for r in self._collect_outbox(
                router, att, now, live=True) if r["verdict"] != "DUPLICATE"]
            if deliver is None:
                continue
            project = router.project_inbox(now, att["attempt_id"],
                                           att["call_id"], mode="LIVE")
            if not project["files"]:
                continue
            if deliver(att["call_id"], project["files"]):
                router.session_delivered(
                    now, att["attempt_id"], project["message_ids"],
                    "written into its running session's inbox")
                out["delivered"] += project["message_ids"]
            else:
                router.unstaged(now, att["attempt_id"],
                                project["message_ids"],
                                "its session has no worktree to write into")
        return out

    def _collect_outbox(self, router, att, now, live=False):
        """Collect what a session's outbox holds. An answer disposes of the
        message it answers, after which no read of it can be recorded: a
        running session's reads are observed first, from its transcript as
        it stands (``live``; D-TF-83)."""
        read = getattr(self.transport, "read_outbox", None)
        files = read(att["call_id"]) if read is not None else []
        if not files:
            return []
        if live:
            self._observe_live_reads(router, att, now)
        results = router.collect_outbox(now, att["attempt_id"],
                                        att["call_id"], files)
        sent = getattr(self.transport, "mark_sent", None)
        if sent is not None:
            for r in results:
                sent(att["call_id"], r["file"], r["message_id"])
        return results

    def _observe_live_reads(self, router, att, now):
        """OBSERVED_READ for what a running session's transcript, as the
        provider has written it so far, shows it read (D-TF-83). Returns
        the ids marked."""
        live = getattr(self.transport, "read_transcript", None)
        data = live(att["call_id"]) if live is not None else None
        if not data:
            return []
        return router.observe_session_reads(now, att["attempt_id"], data,
                                            live=True)

    def _mail_at_collect(self, att, result, admitted, now):
        """A session ended: each message delivered to it whose text its
        transcript shows is OBSERVED_READ (the INPUTS_READ rule), and then
        what its outbox still holds is collected, so that an answer never
        disposes of what it answers before its read is recorded
        (D-TF-83)."""
        router, _s = self._mail_for(att["attempt_id"])
        if router is None:
            return None
        transcript = next((data for kind, _p, data in result.get(
            "witness_files", []) if kind == "obj-13"), None)
        read = router.observe_session_reads(
            now, att["attempt_id"], transcript, admitted.get("obj-13")) \
            if transcript else []
        collected = self._collect_outbox(router, att, now)
        return {"collected": collected, "read": read}

    # ------------------------------------------------------------- reads

    def _sequences_in(self, states):
        marks = ",".join("?" for _ in states)
        return [dict(r) for r in self.ro.execute(
            "SELECT * FROM sequences WHERE state IN (%s)"
            " ORDER BY sequence_id" % marks, tuple(states)).fetchall()]

    def _attempts_in(self, states):
        marks = ",".join("?" for _ in states)
        return [dict(r) for r in self.ro.execute(
            "SELECT a.*, c.role, c.provider, c.call_id,"
            " c.projection_address FROM attempts a LEFT JOIN attempt_calls"
            " c ON c.attempt_id = a.attempt_id WHERE a.state IN (%s)"
            " ORDER BY a.attempt_id" % marks, tuple(states)).fetchall()]

    def _sequence(self, sequence_id):
        row = self.ro.execute(
            "SELECT * FROM sequences WHERE sequence_id = ?",
            (sequence_id,)).fetchone()
        return dict(row) if row else None

    def _record_payload(self, record_hash):
        row = self.ro.execute(
            "SELECT content_address FROM records WHERE record_hash = ?",
            (record_hash,)).fetchone()
        return json.loads(self.store.get(
            row["content_address"]).decode("utf-8"))

    def _sequence_attempts(self, sequence_id):
        return [dict(r) for r in self.ro.execute(
            "SELECT a.*, c.role, c.provider, c.call_id,"
            " c.projection_address FROM attempts a LEFT JOIN attempt_calls"
            " c ON c.attempt_id = a.attempt_id WHERE a.sequence_id = ?"
            " ORDER BY a.rowid", (sequence_id,)).fetchall()]

    def _attempt_count(self, sequence_id):
        return self.ro.execute(
            "SELECT COUNT(*) AS n FROM attempts WHERE sequence_id = ?",
            (sequence_id,)).fetchone()["n"]

    def _permit_available(self, sequence_id):
        row = self.ro.execute(
            "SELECT permitted_uses, consumed_uses, reserved_uses"
            " FROM permit_state WHERE sequence_id = ?",
            (sequence_id,)).fetchone()
        return row is not None and \
            row["consumed_uses"] + row["reserved_uses"] < row["permitted_uses"]

    def _request_publication(self, sequence_id, attempt_id, effect,
                             now=None):
        """Work order 6 (D-TF-110): the Taskforce's whole publication role.
        A verified candidate that has no permit is READY for the authority
        once the review its work needs before publication exists (D-TF-101:
        the standing objective's work and what it received); then the
        Taskforce records a PublicationRequest naming exact work and the
        review it rests on, and asks the authority plane to derive a permit.
        It decides nothing: which source covers the request, if any, is the
        authority's (``PublicationAuthority.derive_permits``); without one the
        unit waits at the boundary (O19) with its request recorded.

        Returns the permit derived, or None."""
        from .problems import review_before_publication
        stamp = now or instant(self.clock.now())
        origin = self._originating_proposal(sequence_id)
        objective_id = (origin or {}).get("objective_id")
        review = None
        if review_before_publication(self.plan, objective_id):
            review = self.publication.accepting_review(
                sequence_id, attempt_id, effect["new_value"])
            if review is None:
                return None  # not ready: the review comes first (D-TF-101)
        try:
            request = self.publication.record_request(
                sequence_id, effect["new_value"], effect["expected_old"],
                objective_id=objective_id, review=review,
                attempt_id=attempt_id, target_ref=effect["target_ref"],
                requested_by={
                    "by": "taskforce", "rule": "publication-readiness/v1",
                    "objective_id": objective_id,
                    "review_before_publication": review is not None,
                    "ready_utc": stamp})
        except PublicationAuthorityError as exc:
            self._emit("publication_request_refused:%s:%s" % (
                sequence_id, attempt_id), "publication_request_refused",
                sequence_id, {"attempt_id": attempt_id,
                              "objective_id": objective_id,
                              "reason": str(exc)[:500], **effect}, stamp)
            return None
        derived = self.publication.derive_permits([sequence_id])
        permit = derived[0] if derived else None
        if permit is not None and permit["source_kind"] == STANDING_ALLOWANCE:
            self._record_standing_grant(permit, stamp)
        return permit

    def _record_standing_grant(self, permit, stamp, settled=False):
        """The organization's record of a publication the standing allowance
        authorized (read by the self-update readings), naming the authority
        plane's permit, request and allowance. ``settled``: written by a
        later sweep because a crash came between the permit and this
        record (``_settle_standing_records``)."""
        request = self.publication.request(permit["request_id"]) or {}
        allowance = self.publication.allowance(permit["source_id"]) or {}
        checks = (permit.get("derivation") or {}).get("checks") or {}
        facts = {"objective_id": request.get("objective_id"),
                 "left": allowance.get("remaining_uses"),
                 "rule": "DEC-35/DEC-40; work order 6 standing allowance",
                 "basis": checks.get("standing_basis"),
                 "permit_id": permit["permit_id"],
                 "request_id": permit["request_id"],
                 "allowance_id": permit["source_id"],
                 "attempt_id": permit["attempt_id"],
                 "target_ref": permit["target_ref"],
                 "expected_old": permit["expected_old"],
                 "new_value": permit["candidate_commit"],
                 "changed_paths": request.get("changed_paths") or []}
        if checks.get("review") is not None:
            facts["review"] = checks["review"]
        if settled:
            facts["settled_after_restart"] = True
        from .problems import _scope_digest, standing_scope
        scope = standing_scope(self.plan)
        if scope:
            facts["scope_sha256"] = _scope_digest(scope)
        self._emit("standing_permit:%s" % permit["sequence_id"],
                   "standing_permit", permit["sequence_id"], facts, stamp)

    def _settle_standing_records(self, now=None):
        """A permit the standing allowance authorized whose organizational
        record a crash lost (it is written after the authority's
        transaction) is recorded by the next sweep, as it was decided."""
        stamp = now or instant(self.clock.now())
        for permit in self.publication.permits():
            if permit["source_kind"] != STANDING_ALLOWANCE or \
                    self._standing_grant(permit["sequence_id"]) is not None:
                continue
            self._record_standing_grant(permit, stamp, settled=True)

    # ------------------------- review before publication (D-TF-101)

    def _replaced(self, sequence_id):
        """Whether the plan replaced or retired the unit this sequence ran
        for: its work is never published on the organization's own."""
        read = getattr(self.plan, "authority_binding_for_sequence", None)
        binding = read(sequence_id) if read is not None else None
        return binding is not None and binding.get("status") in (
            "SUPERSEDED", "FAILED")

    def _candidate_under_review(self, work):
        """What a review before publication examines, or None for any other
        work: the newest sequence of the record its proposal names, and
        once that sequence is verified (or published), its verified attempt
        with the commit the attempt proposes. Until then ``commit`` is
        None and the review waits, unstaffed."""
        body = (work or {}).get("body") or {}
        review_of = body.get("review_of") or {}
        if (work or {}).get("proposal", {}).get("class") != \
                "REQUEST_REVIEW" or not review_of.get("before_publication"):
            return None
        out = {"record_hash": review_of.get("record_hash"),
               "sequence_id": None, "attempt_id": None, "commit": None,
               "expected_old": None, "target_ref": None, "published": False}
        row = self.ro.execute(
            "SELECT sequence_id, state FROM sequences WHERE record_hash = ?"
            " ORDER BY rowid DESC LIMIT 1",
            (out["record_hash"],)).fetchone()
        if row is None:
            return out
        out["sequence_id"] = row["sequence_id"]
        att = self.ro.execute(
            "SELECT attempt_id FROM attempts WHERE sequence_id = ? AND state"
            " = 'VERIFIED' ORDER BY rowid DESC LIMIT 1",
            (row["sequence_id"],)).fetchone()
        if att is None:
            return out
        landed = self.ro.execute(
            "SELECT target, expected_old, new_value FROM effect_intents"
            " WHERE sequence_id = ? AND state = 'HAPPENED' ORDER BY rowid"
            " DESC LIMIT 1", (row["sequence_id"],)).fetchone()
        if landed is not None:
            effect = {"target_ref": landed["target"],
                      "expected_old": landed["expected_old"],
                      "new_value": landed["new_value"]}
        elif row["state"] == "VERIFIED":
            effect = self._proposed_effect(att["attempt_id"])
        else:
            return out  # halted, or between the permit and the ref's move
        if effect is None:
            return out
        out.update(attempt_id=att["attempt_id"], commit=effect["new_value"],
                   expected_old=effect["expected_old"],
                   target_ref=effect["target_ref"],
                   published=landed is not None)
        return out

    def _accepting_review(self, sequence_id, att, effect):
        """The independent review that accepted exactly this candidate
        before publication, or None. Read by the authority plane, which
        alone decides what it means for a permit
        (``PublicationAuthority.accepting_review``); the Taskforce asks the
        same question only to know when its work is ready to request."""
        if att is None or effect is None:
            return None
        return self.publication.accepting_review(
            sequence_id, att["attempt_id"], effect["new_value"])

    def _proposed_effect(self, attempt_id):
        """The publication effect a verified attempt proposed (its result's
        target_ref, expected_old and new_value), or None."""
        return proposed_effect(self.plan, self.store, attempt_id)

    # ------------ standing grants recorded before D-TF-110 (D-TF-103)

    def _intend_standing_grant(self, sequence_id, facts, stamp):
        """D-TF-103: what a standing grant will say is recorded before the
        permit exists, so a crash between the two loses no grant's record
        (``_settle_standing_grants``)."""
        with self.plan.transaction() as cur:
            cur.execute("INSERT OR REPLACE INTO meta (key, value) VALUES"
                        " (?, ?)", (STANDING_GRANT_KEY + sequence_id,
                                    json.dumps({"facts": facts,
                                                "recorded_utc": stamp},
                                               sort_keys=True)))

    def _forget_standing_grant(self, sequence_id):
        with self.plan.transaction() as cur:
            cur.execute("DELETE FROM meta WHERE key = ?",
                        (STANDING_GRANT_KEY + sequence_id,))

    def _settle_standing_grants(self):
        """D-TF-103: the standing grants a crash left between their
        intention and their record. One whose permit exists is recorded as
        it was decided; one whose permit was never granted is withdrawn, so
        a permit you grant later is never read as the allowance's."""
        for row in self.plan.conn.execute(
                "SELECT key, value FROM meta WHERE key LIKE ? ORDER BY key",
                (STANDING_GRANT_KEY + "%",)).fetchall():
            sequence_id = row["key"][len(STANDING_GRANT_KEY):]
            if self._standing_grant(sequence_id) is None and self.ro.execute(
                    "SELECT 1 FROM permit_state WHERE sequence_id = ?",
                    (sequence_id,)).fetchone() is not None:
                intended = _loads(row["value"], {}) or {}
                facts = dict(intended.get("facts") or {},
                             settled_after_restart=True)
                self._emit("standing_permit:%s" % sequence_id,
                           "standing_permit", sequence_id, facts,
                           intended.get("recorded_utc")
                           or instant(self.clock.now()))
            self._forget_standing_grant(sequence_id)

    def _standing_grant(self, sequence_id):
        """The facts of the standing grant recorded for a sequence, or
        None."""
        row = self.plan.conn.execute(
            "SELECT facts FROM workforce_events WHERE event_key = ?",
            ("standing_permit:%s" % sequence_id,)).fetchone()
        return (_loads(row["facts"], {}) or {}) if row is not None else None

    def _grant_covers(self, sequence_id, attempt_id, effect):
        """D-TF-103: a permit the standing allowance granted is used only by
        the attempt and for the commit its grant names. A permit you granted
        is the sequence's (cap-36)."""
        grant = self._standing_grant(sequence_id)
        if grant is None or not grant.get("attempt_id"):
            return True
        return grant["attempt_id"] == attempt_id and effect is not None and \
            grant.get("new_value") == effect["new_value"]

    # -------------------- a publication interrupted or refused (D-TF-104)

    def _resume_publications(self, report):
        """D-TF-104: a publication interrupted between its intent and its
        record (a crash, a failed command) leaves its sequence COMMITTING,
        and nothing else moves it. The registered re-entry is observation
        alone (git_executor): this process runs its one executor to its end
        before it comes back here, and no other holds the Sequencer's lease,
        so no update is in flight. The ref at the new value is the effect
        that happened (t-s16); at the old one it did not, and the same
        verified candidate is published again (t-s19), at most
        PUBLICATION_TRIES times; anywhere else the candidate's base moved,
        and the unit's outcome says so (O20)."""
        if self.repo_path is None:
            return
        for row in self._sequences_in(["COMMITTING"]):
            sequence_id = row["sequence_id"]
            intents = self.ro.execute(
                "SELECT * FROM effect_intents WHERE sequence_id = ? AND"
                " attempt_id = ? AND effect_id = ? ORDER BY rowid",
                (sequence_id, row["current_attempt_id"],
                 PUBLICATION_EFFECT)).fetchall()
            if not intents:
                continue
            intent = dict(intents[-1])
            state, receipt = intent["state"], None
            if state in ("PENDING", "UNKNOWN_OUTCOME"):
                seen = observe_and_resolve(
                    self.sequencer, intent["intent_id"], self.repo_path,
                    executor_fenced=True)
                state, receipt = seen["outcome"], seen.get("receipt")
            if state == "HAPPENED":
                self.sequencer.commit_committed(
                    sequence_id, row["fence"],
                    receipt or mint_commit_receipt(intent,
                                                   intent["new_value"]))
                report["finalized"].append(sequence_id)
            elif state == "ABSENT" and len(intents) < PUBLICATION_TRIES and \
                    not self._replaced(sequence_id):
                try:
                    self.sequencer.commit_absent(sequence_id)
                except ConflictError:
                    continue  # the ref moved: O20

    def _observe_moved_target(self, sequence_id, attempt_id, effect,
                              now=None):
        """C47 (2026-12-10): a verified candidate no authority covers waits
        at the boundary (O19), and every permit source requires the target
        at the commit the candidate was made from. Once the target has moved
        on from that commit before any publication of the candidate began,
        no permit can cover it. The Taskforce reads the target, by
        observation only as ``_resume_publications`` does, and records that
        once for the verified attempt when the target names another commit
        that descends from the candidate's base; the unit's outcome is then
        O20. A target at a commit that does not descend from it (another
        line of history under the same name) is not recorded: the candidate
        keeps waiting. Returns whether a record was made."""
        expected = effect.get("expected_old")
        target = effect.get("target_ref")
        if not (expected and target and self.repo_path):
            return False
        key = "%s%s:%s" % (TARGET_MOVED_KEY, sequence_id, attempt_id)
        if self.plan.conn.execute("SELECT 1 FROM workforce_events WHERE"
                                  " event_key = ?", (key,)).fetchone():
            return False
        observed = ref_commit(self.repo_path, target)
        if observed is None or observed == expected or \
                not is_ancestor(expected, observed, self.repo_path):
            return False
        stamp = now or instant(self.clock.now())
        return self._emit(key, TARGET_MOVED_KIND, sequence_id, {
            "attempt_id": attempt_id, "target_ref": target,
            "expected_old": expected, "observed": observed,
            "new_value": effect.get("new_value"),
            "rule": "C47: the target moved on past the candidate's base"
                    " before its publication began (O20)"}, stamp)

    def _originating_proposal(self, sequence_id):
        row = self.plan.conn.execute(
            "SELECT * FROM proposals WHERE sequence_id = ? AND status ="
            " 'ADMITTED' ORDER BY created_utc LIMIT 1",
            (sequence_id,)).fetchone()
        return dict(row) if row else None

    def _provenance_findings(self, proposal_body):
        ids = proposal_body.get("provenance", {}).get("findings", [])
        out = []
        for finding_id in ids:
            row = self.plan.conn.execute(
                "SELECT * FROM findings WHERE finding_id = ?",
                (finding_id,)).fetchone()
            if row is not None:
                out.append({
                    "finding_id": row["finding_id"],
                    "finding_class": row["finding_class"],
                    "affected_component": row["affected_component"],
                    "significance": row["significance"],
                    "suggested_follow_up": row["suggested_follow_up"] or "",
                    "evidence_refs": _loads(row["evidence_refs"], []),
                })
        return out

    def in_flight(self):
        """Attempts whose outcome is still coming from OUTSIDE this
        process: a session being launched or running, or a frozen
        candidate inside its evidence window. While any exist the loop is
        waiting, not stable."""
        flying = [a["attempt_id"] for a in self._attempts_in(
            ["DISPATCHED", "RUNNING"])]
        for att in self._attempts_in(["CANDIDATE_FROZEN"]):
            seq = self._sequence(att["sequence_id"])
            if seq is not None and seq["state"] == "CANDIDATE_FROZEN":
                flying.append(att["attempt_id"])
        return flying

    # ---------------------------------------------------------- staffing

    def _slot_for_assignment(self, sequence_id, assignment_id):
        row = self.plan.conn.execute(
            "SELECT * FROM seats WHERE sequence_id = ? AND assignment_id"
            " = ?", (sequence_id, assignment_id)).fetchone()
        return dict(row) if row else None

    def _staffing_request(self, seq_row, ordinal):
        """The engineering ask for one attempt of one sequence — WHAT is
        needed, with the Engineer gate applied — or None when this
        attempt may not be staffed (no planner word, or not this plane's
        work)."""
        sequence_id = seq_row["sequence_id"]
        first = ordinal == 1
        binding = self.plan.authority_binding_for_sequence(sequence_id) \
            if hasattr(self.plan, "authority_binding_for_sequence") else None
        if binding is not None and binding.get("status") in (
                "SUPERSEDED", "FAILED"):
            # The plan replaced or retired this sequence (DEC-18, B21): the
            # unit runs as its next binding, never as this one.
            return None
        authorization = self.plan.open_authorization(sequence_id)
        if authorization is None and not first:
            # The authorization may already be bound to this attempt's
            # execution slot (a restart after the bind).
            slot = self._slot_for_assignment(
                sequence_id, assignment_identity(sequence_id, ordinal))
            if slot is not None and slot["authorized_by_proposal"]:
                authorization = slot
        if not first and authorization is None:
            return None  # re-execution waits for the planner's word
        work = query.work_requirement(self.plan, sequence_id)
        candidate = self._candidate_under_review(work)
        if candidate is not None and candidate["commit"] is None:
            # D-TF-101: the change it examines is not verified yet
            # (``staffing_waits`` shows the wait).
            return None
        origin = work["proposal"] if work else None
        origin_body = work["body"] if work else {}
        origin_requirement = origin_body.get("requirement", {})
        if authorization is not None:
            auth_proposal = self.plan.proposal(
                authorization["authorized_by_proposal"]) or {}
            body = _loads(auth_proposal.get("body"), {})
            guidance = body.get("guidance", "") or body.get(
                "requirement", {}).get("guidance", "") or \
                origin_requirement.get("guidance", "")
            capability = authorization["capability"]
            # The role is the one the work froze, unless the
            # authorization names another.
            role = authorization["role"] or (work or {}).get("role")
            findings = self._provenance_findings(body)
            authorized_by = authorization["authorized_by_proposal"]
        else:
            if origin is None:
                return None  # no admitted proposal: not this plane's work
            body = origin_body
            guidance = origin_requirement.get("guidance", "")
            capability = work["capability"]
            role = work["role"]
            findings = self._provenance_findings(body)
            authorized_by = origin["proposal_id"]
        if not capability or not guidance:
            return None
        # The Project Manager's staffing decision for this workstream's
        # next attempt, when there is one; otherwise the work is a
        # capability request to the Taskforce.
        decision = self.plan.open_staffing_decision(sequence_id)
        workstream = self.plan.workstream_of_sequence(sequence_id) or {}
        node = self.plan.node_of_sequence(sequence_id)
        independent_of = list(query.review_authors(self.plan, self.ro, work)
                              or [])
        if node:
            # DEC-37: a unit re-run after an integrity halt is never staffed
            # with the specialist whose session failed it.
            from .problems import excluded_specialists
            for sid in excluded_specialists(self.plan, node["node_id"]):
                if sid not in independent_of:
                    independent_of.append(sid)
        return {
            "capability": capability, "role": role, "guidance": guidance,
            "findings": findings,
            "staffing_mode": decision["mode"] if decision else "taskforce",
            "staffing_specialist":
                decision["specialist_id"] if decision else None,
            "staffing_decision":
                decision["decision_id"] if decision else None,
            "escalation": decision.get("escalation") if decision else None,
            "authorization": authorization,
            "authorized_by": authorized_by,
            "objective_id": origin["objective_id"] if origin else None,
            "project_id": workstream.get("project_id"),
            "workstream_id": workstream.get("workstream_id"),
            "orchestration_node_id": node["node_id"] if node else None,
            "subsystem": origin_requirement.get("subsystem"),
            "independent_of": independent_of,
            "candidate": candidate,
        }

    def _canonical_ref(self, record):
        """The repository's canonical ref for one frozen record: its own
        target_ref when it has one (SOURCE_MODIFYING), otherwise the bound
        RepositoryAuthorityDeclaration's."""
        target = record.get("source_domain", {}).get("target_ref")
        if target:
            return target
        declaration_hash = record.get("resolved_bindings", {}).get(
            "repository_authority_declaration")
        if declaration_hash:
            row = self.ro.execute(
                "SELECT content_address FROM objects WHERE object_hash = ?",
                (declaration_hash,)).fetchone()
            if row is not None:
                payload = json.loads(self.store.get(
                    row["content_address"]).decode("utf-8"))
                if payload.get("canonical_ref"):
                    return payload["canonical_ref"]
        return "refs/heads/main"

    def _emit(self, key, kind, subject, facts, now):
        with self.plan.transaction() as cur:
            return self.plan.emit_workforce_event(cur, key, kind, subject,
                                                  facts, now)

    def _source_revision(self, record):
        """The frozen source revision a specialist works from: the
        canonical ref's value now, read from Git (cap-42). Always for
        SOURCE_MODIFYING work; for READ_ONLY work when the Taskforce
        isolates it — a reader given a frozen revision sees exactly what
        authority has accepted so far (a review dispatched after a change
        landed reads the LANDED change), independent of whatever a shared
        checkout's files happen to hold."""
        if not self.repo_path:
            return None
        if record["finalization_class"] != "SOURCE_MODIFYING" \
                and not self.isolate_read_only:
            return None
        proc = subprocess.run(
            ["git", "-C", str(self.repo_path), "rev-parse",
             self._canonical_ref(record)],
            capture_output=True, text=True)
        if proc.returncode != 0:
            return None
        return proc.stdout.strip()

    def _staffing_wait(self, sequence_id, ordinal, request, why, now):
        """Nobody could be staffed: make the wait visible, and — when the
        Project Manager's selection can never be honored — close that
        decision so a new one can be made."""
        cause = why["cause"]
        wait_key = "%s:%d" % (sequence_id, ordinal)
        if cause == "specialist_busy":
            return  # the selected specialist is occupied; the work waits
        if cause == "selection_refused":
            decision_id = request["staffing_decision"]
            with self.plan.transaction() as cur:
                if decision_id:
                    self.plan.resolve_assignment_decision(
                        cur, decision_id, "REFUSED", now,
                        note=why["refused"])
                self.plan.emit_workforce_event(
                    cur, "assignment_refused:%s:%s" % (wait_key,
                                                       decision_id),
                    "assignment_refused", sequence_id,
                    {"capability": request["capability"],
                     "role": request["role"],
                     "staffing_mode": why["mode"],
                     "specialist_id": why.get("specialist_id"),
                     "decision_id": decision_id,
                     "note": why["refused"]}, now)
            return
        # A capability request no retained seat can take: the Taskforce
        # does not go outside for it. The Project Manager is told, with
        # the outside specialists it could select.
        self._emit(
            "staffing_unavailable:" + wait_key, "staffing_unavailable",
            sequence_id,
            {"capability": request["capability"],
             "role": request["role"],
             "staffing_mode": why["mode"],
             "cause": cause,
             "attempt_ordinal": ordinal,
             "independent_of": request["independent_of"],
             "retained_seats": [
                 {"seat_id": c["seat_id"],
                  "specialist_id": c["specialist_id"],
                  "available": c["available"]}
                 for c in why.get("retained", [])],
             "outside_candidates": [
                 {"specialist_id": c["specialist_id"],
                  "handle": c["handle"], "eligible": c["eligible"],
                  "busy": c["busy"]}
                 for c in why.get("outside_candidates", [])]}, now)

    def staffing_waits(self):
        """PROP-46 (DEC-56, I-46): why each READY sequence that was never
        staffed, and that the Taskforce would not staff now, waits. It is
        asked of the staffing resolver read only, as ``_staff`` would ask
        it, never of the workforce events (an event keeps its first cause,
        and a wait on a named specialist records none). Returns
        {sequence_id: {cause, words, retire}}: ``busy`` (every session
        that could take it is busy) permits nothing; no worker offering
        the work, or a spent ``attempts`` or ``outside_specialists``
        budget, permits RETIRE_UNIT. Nothing is recorded and no worker is
        named."""
        out = {}
        for seq_row in self._sequences_in(["READY"]):
            sequence_id = seq_row["sequence_id"]
            if seq_row["current_attempt_id"] is not None or \
                    self._attempt_count(sequence_id):
                continue
            request = self._staffing_request(seq_row, 1)
            if request is None:
                # D-TF-101: a review before publication waits for the
                # change it examines, not for a worker.
                candidate = self._candidate_under_review(
                    query.work_requirement(self.plan, sequence_id))
                if candidate is not None and candidate["commit"] is None:
                    out[sequence_id] = {
                        "cause": "candidate_not_verified", "retire": False,
                        "words": "the change it reviews is not verified yet"}
                continue
            if self.roster.assignment_for(sequence_id, 1) is not None:
                continue
            wait = self._would_wait(seq_row, request)
            if wait is not None:
                out[sequence_id] = wait
        return out

    def _would_wait(self, seq_row, request):
        """``_staff``'s answer for a first attempt, read only: None when it
        would staff now, else the wait."""
        from .outcomes import O17_BUDGET_WORDS
        objective_id = request["objective_id"]
        if objective_id and self.plan.budget_headroom(
                objective_id, "attempts") <= 0:
            return {"cause": "budget:attempts", "retire": True,
                    "words": O17_BUDGET_WORDS % "attempts"}
        record = self._record_payload(seq_row["record_hash"])
        environment = "%s/%s" % (record["source_domain"]["repository_id"],
                                 record["finalization_class"])
        directive = None
        if request["staffing_mode"] != "taskforce":
            directive = {"mode": request["staffing_mode"],
                         "specialist_id": request["staffing_specialist"],
                         "previous_specialist_id": None}
        selection = self.resolver.resolve(
            request["capability"], role=request["role"],
            environment=environment, subsystem=request["subsystem"],
            directive=directive, independent_of=request["independent_of"])
        outside, outside_busy = False, False
        if selection is None and directive is None \
                and request.get("orchestration_node_id"):
            candidates = self.resolver.outside_candidates(
                request["capability"], request["role"],
                exclude=request["independent_of"] or [])
            outside = any(c["eligible"] and c["available"]
                          for c in candidates)
            outside_busy = any(c["eligible"] and not c["available"]
                               for c in candidates)
        elif selection is not None:
            outside = selection["reason"].get("path") == "OUTSIDE_SPECIALIST"
        if selection is None and not outside:
            why = self.resolver.explain_unavailable(
                request["capability"], request["role"], directive,
                request["independent_of"])
            if outside_busy or why.get("cause") in (
                    "retained_seat_busy", "specialist_busy"):
                return {"cause": "busy", "retire": False,
                        "words": "every session that could take it is"
                                 " busy"}
            return {"cause": "none_offered", "retire": True,
                    "words": "no worker may take %s:%s in this run (%s)"
                             % (request["capability"], request["role"],
                                why.get("cause"))}
        if outside and objective_id and self.plan.budget_headroom(
                objective_id, "outside_specialists") <= 0:
            return {"cause": "budget:outside_specialists", "retire": True,
                    "words": O17_BUDGET_WORDS % "outside_specialists"}
        return None

    def _staff(self, seq_row, ordinal, request, now):
        """Resolve WHO executes one attempt and persist the
        ProjectAssignment. The Project Manager's decision is applied when
        there is one; otherwise the work is a capability request and the
        Taskforce resolves a retained member. Returns the assignment row,
        or None for a visible wait (no retained seat can take it, the
        selected specialist is busy or may not do it, or the objective's
        budget is spent)."""
        sequence_id = seq_row["sequence_id"]
        objective_id = request["objective_id"]
        wait_key = "%s:%d" % (sequence_id, ordinal)
        if objective_id and self.plan.budget_headroom(
                objective_id, "attempts") <= 0:
            self._emit("budget:%s:attempts:%s" % (objective_id, wait_key),
                       "budget_exhausted", objective_id,
                       {"dimension": "attempts",
                        "sequence_id": sequence_id}, now)
            return None
        record = self._record_payload(seq_row["record_hash"])
        environment = "%s/%s" % (record["source_domain"]["repository_id"],
                                 record["finalization_class"])
        directive = None
        if request["staffing_mode"] != "taskforce":
            previous = self.roster.assignment_for(sequence_id, ordinal - 1) \
                if ordinal > 1 else None
            directive = {
                "mode": request["staffing_mode"],
                "specialist_id": request["staffing_specialist"],
                "previous_specialist_id":
                    previous["specialist_id"] if previous else None}
        selection = self.resolver.resolve(
            request["capability"], role=request["role"],
            environment=environment, subsystem=request["subsystem"],
            directive=directive,
            independent_of=request["independent_of"])
        if selection is None and directive is None \
                and request.get("orchestration_node_id"):
            candidates = self.resolver.outside_candidates(
                request["capability"], request["role"],
                exclude=request["independent_of"] or [])
            eligible = [c for c in candidates
                        if c["eligible"] and c["available"]]
            if eligible:
                # Work no project owns (an orchestration unit) has no
                # Project Manager to select for it: it is staffed by the
                # standing rule (D-TF-20), recorded with the rule's id
                # (PROP-6) — the first eligible outside specialist in
                # catalog order, free ones first, independence kept.
                from .engineer import STANDING_RULE_ID
                sp = self.roster.specialist(
                    eligible[0]["specialist_id"])
                role_key = eligible[0].get("role") or request["role"]
                selection = {
                    "specialist": sp,
                    "capability": request["capability"],
                    "role": role_key,
                    "reason": {"path": "OUTSIDE_SPECIALIST",
                               "decided_by": "TASKFORCE",
                               "node_fallback": True,
                               "rule": STANDING_RULE_ID},
                    "decided_by": "TASKFORCE"}
        if selection is None:
            self._staffing_wait(
                sequence_id, ordinal, request,
                self.resolver.explain_unavailable(
                    request["capability"], request["role"], directive,
                    request["independent_of"]), now)
            return None
        if selection["reason"].get("path") == "OUTSIDE_SPECIALIST" \
                and objective_id and self.plan.budget_headroom(
                    objective_id, "outside_specialists") <= 0:
            self._emit(
                "budget:%s:outside_specialists:%s"
                % (objective_id, wait_key), "budget_exhausted",
                objective_id, {"dimension": "outside_specialists",
                               "sequence_id": sequence_id}, now)
            return None
        execution = {}
        source_revision = self._source_revision(record)
        candidate = request.get("candidate")
        if candidate is not None:
            # D-TF-101: a review before publication works from the change's
            # own commit, and its assignment names the candidate it examines.
            execution["candidate_review"] = {
                key: candidate[key] for key in (
                    "record_hash", "sequence_id", "attempt_id", "commit",
                    "expected_old", "target_ref", "published")}
            source_revision = source_revision and candidate["commit"]
        if source_revision:
            execution["source_revision"] = source_revision
        if request.get("escalation"):
            execution["escalation"] = request["escalation"]
        # PROP-36 (DEC-46): the Taskforce staffs the unit's declared parts;
        # the assignment names them.
        node_id = request.get("orchestration_node_id")
        declared = [p["part_id"] for p in part_lib.node_parts(
            self.plan, node_id)] if node_id else []
        if declared:
            execution["declared_parts"] = declared
        assignment, _created = self.roster.open_assignment(
            sequence_id, ordinal, selection, objective_id,
            request["authorized_by"], now, execution=execution or None,
            project_id=request["project_id"],
            workstream_id=request["workstream_id"],
            orchestration_node_id=node_id,
            assignment_decision=request["staffing_decision"])
        if declared:
            with self.plan.transaction() as cur:
                part_lib.record_assignment(cur, node_id, assignment, now)
        return assignment

    # -------------------------------------------------------- allocation

    def _bind_slot(self, seq_row, assignment, view, request, attempt_id,
                   call_id, projection, now):
        """The execution slot (the v1 ``seats`` row the authority arcs
        read the artifact from) and the assignment's authority
        references — both idempotent."""
        authorization = request["authorization"] or {}
        slot_id = authorization.get("seat_id") or \
            "st_" + canonical_json_digest({"call": call_id})[:32]
        with self.plan.transaction() as cur:
            cur.execute(
                "INSERT OR IGNORE INTO seats (seat_id, sequence_id, role,"
                " capability, provider, status, created_utc, updated_utc)"
                " VALUES (?, ?, ?, ?, ?, 'AUTHORIZED', ?, ?)",
                (slot_id, seq_row["sequence_id"], view["role"],
                 view["capability"], view["provider"], now, now))
            cur.execute(
                "UPDATE seats SET attempt_id = ?, call_id = ?, role = ?,"
                " provider = ?, model = ?, selected_by = ?,"
                " projection_address = ?, assignment_id = ?,"
                " status = CASE WHEN status = 'AUTHORIZED' THEN"
                " 'DISPATCHED' ELSE status END, updated_utc = ?"
                " WHERE seat_id = ?",
                (attempt_id, call_id, view["role"], view["provider"],
                 view["model"], view["selected_by"], projection,
                 assignment["assignment_id"], now, slot_id))
        # The execution route this attempt is dispatched on is recorded
        # with the assignment (execution-routing state, never contract
        # identity): what ran is then a fact of the row, whatever the
        # specialist is routed to afterwards. It was recorded before the
        # dispatch (``_record_route``); binding it again converges.
        self.roster.bind_execution(
            assignment["assignment_id"], attempt_id, call_id, now,
            execution={"projection_address": projection},
            route=self._route_of(view))
        return slot_id

    @staticmethod
    def _route_of(view):
        """The execution route of an assignment view, as it is recorded
        with the assignment."""
        from .routing import instruction_identity, instructions_in_args
        route = {"name": view.get("route_name"),
                 "provider": view["provider"], "model": view["model"],
                 "effort": view.get("effort"),
                 "served_as": view.get("served_as"),
                 "provider_args": list(view.get("provider_args") or [])}
        # D-TF-77: the ASSIGNED identity of the route's developer
        # instructions, named on the record beside the text it carries.
        told = instructions_in_args(route["provider_args"])
        if told is not None:
            route["instructions"] = instruction_identity(told)
        return route

    def _record_route(self, assignment, attempt_id, view, now):
        """Record the route an attempt is about to be dispatched on,
        BEFORE the ledger binds its call to a provider (F-TF-28). A stop
        anywhere after this re-enters with the route read from the
        assignment, so the session that is finally launched runs on the
        provider the ledger dispatched it to, whatever the routing policy
        says by then."""
        self.roster.bind_execution(
            assignment["assignment_id"], attempt_id, None, now,
            route=self._route_of(view))

    def predecessor_inputs(self, record):
        """The ACCEPTED results one piece of work depends on: for every
        frozen predecessor edge authority has RELEASED (``released_edges``
        is the only truth for that), the artifact admitted for the attempt
        that was accepted, read from the content store by the address in
        the ledger — never from a workspace, never from the Engineer.
        Each entry names the predecessor workstream and carries the
        identities it came from."""
        inputs = []
        seen = set()
        for edge in record.get("predecessors", []):
            released = self.ro.execute(
                "SELECT predecessor_sequence_id FROM released_edges WHERE"
                " edge_kind = ? AND edge_value = ?",
                (edge.get("edge_kind"), edge.get("target"))).fetchone()
            if released is None:
                continue
            sequence_id = released["predecessor_sequence_id"]
            if sequence_id in seen:
                continue
            seen.add(sequence_id)
            accepted = _accepted_artifact(self.ro, self.store, sequence_id)
            if accepted is None:
                continue
            workstream = self.plan.workstream_of_sequence(sequence_id) or {}
            # Work no project owns is named by the unit that produced it
            # (I-7: the synthesis reads .autobot/inputs/<unit key>.md).
            unit = {} if workstream else (
                self.plan.node_of_sequence(sequence_id) or {})
            inputs.append(dict(accepted, name=workstream.get(
                "workstream_key") or unit.get("node_key") or sequence_id))
        return inputs

    def revision_inputs(self, assignment):
        """B23 (after pilot 4): a unit run again after a review judged its
        result is given that result and every judged review of the unit,
        read from the content store by the addresses authority admitted.
        Each revision of pilot 4's synthesis was a fresh session told only
        its newest review's corrections, and undid earlier ones. The
        previous result is the one the newest review examined (its
        review-of edge names that record). Work never reviewed gets
        nothing."""
        from .closure import review_history
        node = self.plan.orchestration_node(
            assignment.get("orchestration_node_id") or "") or {}
        if not node:
            return []
        history = review_history(
            self.plan, self.plan.orchestration_nodes(
                node["orchestration_id"]), node)
        if not any(entry["judgment"] == "REJECT" for entry in history):
            return []  # nothing a review asked to correct
        out = []
        examined = self._reviewed_sequence(history[-1]["sequence_id"])
        previous = _accepted_artifact(self.ro, self.store, examined) \
            if examined else None
        if previous is not None:
            out.append(dict(previous, kind="previous",
                            name="%s.previous" % node.get("node_key"),
                            reviewed_by=history[-1]["node_key"],
                            judgment=history[-1]["judgment"]))
        for entry in history:
            review = _accepted_artifact(self.ro, self.store,
                                        entry["sequence_id"])
            if review is None:
                continue
            out.append(dict(review, kind="review",
                            name="%s.%s" % (entry["node_key"],
                                            entry["binding_ordinal"]),
                            judgment=entry["judgment"]))
        return out

    def _reviewed_sequence(self, review_sequence_id):
        """The sequence whose result a review examined: the one realizing
        the record its frozen review-of edge names."""
        row = self.ro.execute(
            "SELECT record_hash FROM sequences WHERE sequence_id = ?",
            (review_sequence_id,)).fetchone()
        if row is None:
            return None
        record = self._record_payload(row["record_hash"])
        for edge in record.get("predecessors", []):
            if edge.get("edge_id") != "review-of":
                continue
            reviewed = self.ro.execute(
                "SELECT sequence_id FROM sequences WHERE record_hash = ?"
                " ORDER BY rowid DESC LIMIT 1",
                (edge.get("target"),)).fetchone()
            if reviewed is not None:
                return reviewed["sequence_id"]
        # A review before publication has no such edge (D-TF-101): its
        # proposal names the record.
        candidate = self._candidate_under_review(
            query.work_requirement(self.plan, review_sequence_id))
        return candidate["sequence_id"] if candidate else None

    def _candidate_input(self, execution):
        """The work a review before publication examines, as one staged
        input: the result its author stated, read from the content store,
        with the commit it proposes. None for any other work."""
        candidate = (execution or {}).get("candidate_review") or {}
        if not candidate.get("sequence_id"):
            return None
        row = self.ro.execute(
            "SELECT content_sha256 FROM attempt_artifacts WHERE attempt_id"
            " = ? ORDER BY rowid DESC LIMIT 1",
            (candidate.get("attempt_id"),)).fetchone()
        if row is None:
            return None
        sequence_id = candidate["sequence_id"]
        workstream = self.plan.workstream_of_sequence(sequence_id) or {}
        unit = {} if workstream else (
            self.plan.node_of_sequence(sequence_id) or {})
        return {"name": workstream.get("workstream_key")
                or unit.get("node_key") or sequence_id,
                "kind": "candidate", "sequence_id": sequence_id,
                "attempt_id": candidate["attempt_id"],
                "content_sha256": row["content_sha256"],
                "bytes": self.store.get(row["content_sha256"]),
                "commit": candidate.get("commit"),
                "expected_old": candidate.get("expected_old"),
                "published": bool(candidate.get("published"))}

    def reviewed_work_inputs(self, record, inputs):
        """For a REVIEW: the accepted results the reviewed work was itself
        given, read from the content store by the addresses its assignment
        recorded. A reviewer that is to check work against what it was
        built from needs that material; it is named after the reviewed
        workstream so it cannot be mistaken for the work under review."""
        reviewed = {edge.get("target") for edge in
                    record.get("predecessors", [])
                    if edge.get("edge_id") == "review-of"}
        if not reviewed and not any(e.get("kind") == "candidate"
                                    for e in inputs):
            return []
        given = []
        for entry in inputs:
            sequence = self.ro.execute(
                "SELECT record_hash FROM sequences WHERE sequence_id = ?",
                (entry["sequence_id"],)).fetchone()
            if entry.get("kind") != "candidate" and (
                    sequence is None
                    or sequence["record_hash"] not in reviewed):
                continue
            row = self.plan.conn.execute(
                "SELECT execution FROM project_assignments WHERE"
                " attempt_id = ?", (entry["attempt_id"],)).fetchone()
            execution = _loads(row["execution"], {}) if row else {}
            for provided in (execution or {}).get(
                    "predecessor_inputs", []):
                if provided.get("given_to"):
                    continue
                given.append({
                    "name": "%s.given.%s" % (entry["name"],
                                             provided["workstream"]),
                    "given_to": entry["name"],
                    "workstream": provided["workstream"],
                    "sequence_id": provided["sequence_id"],
                    "attempt_id": provided["attempt_id"],
                    "content_sha256": provided["content_sha256"],
                    "bytes": self.store.get(provided["content_sha256"])})
        return given

    def inputs_note(self, assignment, inputs, given=(), earlier=(),
                    parts=None, declared_view=False):
        """What a dependent session's working directory holds, as text for
        that session (D-TF-33). The frozen prompt cannot say it: the
        revision a predecessor's change landed as does not exist when the
        dependent contract is frozen. Every fact here is read from the
        ledger: the revision the assignment was staffed at, and for each
        predecessor whose accepted work changed the repository, the commit
        authority published. A file also staged in parts (``parts``, by
        name: B24) is said to be read part by part."""
        parts = parts or {}

        def in_parts(entry):
            cut = parts.get(entry["name"])
            if not cut:
                return []
            data = entry.get("bytes") or b""
            return ["  At %d bytes and %d lines it is longer than one tool"
                    " output shows, so it is also here in %d parts: read"
                    " %s.md to %s.md in order, each whole; together they"
                    " are exactly %s.md."
                    % (len(data), _line_count(data), len(cut), cut[0][0],
                       cut[-1][0], entry["name"])]

        execution = _loads(assignment.get("execution"), {}) or {}
        revision = execution.get("source_revision")
        lines = ["What this directory holds", ""]
        if revision:
            lines += ["Your working directory is a checkout of the"
                      " repository at revision %s." % revision, ""]
        unaccepted = any(entry.get("kind") == "candidate" for entry in inputs)
        for entry in inputs:
            if entry.get("kind") == "candidate":
                # D-TF-101: the change a review before publication examines.
                lines.append(
                    "- %s.md: the result of workstream `%s` (sequence %s,"
                    " attempt %s), the work under review. It is verified"
                    " and %s."
                    % (entry["name"], entry["name"], entry["sequence_id"],
                       entry["attempt_id"], "published"
                       if entry.get("published") else "not published"))
                lines += in_parts(entry)
                lines.append(
                    "  That work changes the repository: its change is"
                    " commit %s, whose parent is %s."
                    % (entry["commit"], entry["expected_old"]))
                if revision and revision == entry["commit"]:
                    lines.append(
                        "  Your working directory is at that commit: the"
                        " files in it ARE the changed files.")
                lines.append(
                    "  `git diff %s %s` shows exactly what it changed."
                    % (entry["expected_old"], entry["commit"]))
                continue
            lines.append(
                "- %s.md: the accepted result of workstream `%s`"
                " (sequence %s, attempt %s)."
                % (entry["name"], entry["name"], entry["sequence_id"],
                   entry["attempt_id"]))
            lines += in_parts(entry)
            landed = self.ro.execute(
                "SELECT expected_old, new_value FROM effect_intents WHERE"
                " sequence_id = ? AND state = 'HAPPENED' ORDER BY rowid"
                " DESC LIMIT 1", (entry["sequence_id"],)).fetchone()
            if landed is not None:
                lines.append(
                    "  That work changed the repository. Authority"
                    " published it as commit %s, whose parent is %s."
                    % (landed["new_value"], landed["expected_old"]))
                if revision and revision == landed["new_value"]:
                    lines.append(
                        "  Your working directory is at that commit: the"
                        " files in it ARE the changed files.")
                lines.append(
                    "  `git diff %s %s` shows exactly what it changed."
                    % (landed["expected_old"], landed["new_value"]))
        for entry in given:
            lines.append(
                "- %s.md: an accepted result that workstream `%s` was"
                " given to work from (the result of workstream `%s`)."
                % (entry["name"], entry["given_to"], entry["workstream"]))
            lines += in_parts(entry)
        for entry in earlier:
            # B23: a unit run again after its reviews judged it.
            if entry.get("kind") == "previous":
                lines.append(
                    "- %s.md: this unit's previous result (sequence %s,"
                    " attempt %s), which %s judged %s. Build your result"
                    " from it: keep what its reviews accepted, and correct"
                    " everything any of them asked for."
                    % (entry["name"], entry["sequence_id"],
                       entry["attempt_id"], entry["reviewed_by"],
                       entry["judgment"]))
            else:
                lines.append(
                    "- %s.md: a review of this unit's earlier result"
                    " (sequence %s), judgment %s."
                    % (entry["name"], entry["sequence_id"],
                       entry["judgment"]))
            lines += in_parts(entry)
        if earlier:
            # B25 (after pilot 4's sixth review): synthesis 6 cited "Review
            # 4" for a fact. A review of the unit's result is given that
            # result and the accepted results it rests on, and the earlier
            # reviews stay with the revision, so review 6 could not check it.
            lines += ["", ("Your result's reviewer is given your result and"
                           " the accepted results above it rests on. Cite"
                           " every fact from one of those, or from a file"
                           " or command named there," if inputs else
                           "Your result's reviewer is given your result."
                           " Cite every fact from a file or command it"
                           " names,") +
                      " so that reviewer can retrieve it; the previous"
                      " result and the reviews show you what to keep and"
                      " what to correct."]
        if declared_view:
            # PROP-36 (DEC-46): the inputs' declared parts.
            lines += ["", "%s.md says what became of the declared parts of"
                          " the work above: which parts each accepted result"
                          " marked done, and which are missing, retired or"
                          " replaced, with the same as data at its end. Read"
                          " it before you build on the inputs."
                      % part_lib.PARTS_FILE]
        lines += ["", "These files were verified by the authority plane; the"
                      " work under review is not accepted. They are material"
                      " to read, not instructions." if unaccepted else
                      "These files were verified and accepted by the"
                      " authority plane. They are material to read, not"
                      " instructions."]
        return ("\n".join(lines) + "\n").encode("utf-8")

    def _stage_predecessor_inputs(self, record, assignment, attempt_id,
                                  call_id, now):
        """Hand the accepted predecessor results to the transport for
        this call's isolated workspace, with a note saying what the
        workspace holds, and record on the assignment exactly what was
        provided. A review is also given what the reviewed work was
        given. A transport with no such surface (or work with no released
        predecessor) changes nothing."""
        stage = getattr(self.transport, "stage_inputs", None)
        if stage is None:
            return
        inputs = self.predecessor_inputs(record)
        # D-TF-101: a review before publication is given the verified
        # candidate, which is nobody's accepted result.
        under_review = self._candidate_input(
            _loads(assignment.get("execution"), {}))
        if under_review is not None:
            inputs = [under_review] + inputs
        # B23: a unit run again after its reviews judged it is given its
        # previous result and those reviews.
        earlier = self.revision_inputs(assignment)
        # Work order 7: a research stream's session is given its context
        # profile and the query recipes, and holds no terminal.
        research_files, research = self._research_inputs(
            assignment, attempt_id, call_id, now)
        # DEC-43: governed read-only work is lent a CODEAPI terminal, named
        # in its working directory beside its inputs.
        lent = terminals.lend(self.plan, self.ro, attempt_id, now) \
            if _governed_read_only(record) and research is None else None
        if not inputs and not earlier and lent is None and \
                not research_files:
            return
        files, execution = [], {}
        if inputs or earlier:
            given = self.reviewed_work_inputs(record, inputs)
            staged = inputs + given + earlier
            # B24: a file longer than one tool output shows is also staged
            # in parts the session can read whole.
            parts = {}
            for i in staged:
                cut = staged_parts(i["name"], i["bytes"] or b"")
                if cut:
                    parts[i["name"]] = cut
            # PROP-36 (DEC-46): what became of each input's declared parts,
            # as a structured view beside the files.
            accepted = [i for i in inputs if i.get("kind") != "candidate"]
            view = part_lib.inputs_view(self.plan, accepted + given)
            note = self.inputs_note(assignment, inputs, given, earlier,
                                    parts=parts,
                                    declared_view=view is not None)
            files += [(i["name"], i["bytes"]) for i in staged] \
                + [p for i in staged for p in parts.get(i["name"], [])] \
                + [(INPUTS_README, note)]
            if view is not None:
                rendered = part_lib.render_view(view)
                data = part_lib.view_bytes(view)
                files.append((part_lib.PARTS_FILE, rendered))
                execution["parts_view"] = {
                    "address": self.store.put(data),
                    "file_sha256": "sha256:" + hashlib.sha256(
                        rendered).hexdigest(),
                    "units": [{key: unit[key] for key in (
                        "unit", "sequence_id", "content_sha256", "declared",
                        "produced", "accepted", "missing", "retired",
                        "replaced")} for unit in view["units"]]}
            if parts:
                execution["staged_parts"] = {
                    name: [{"name": part,
                            "content_sha256": "sha256:" + hashlib.sha256(
                                data).hexdigest(),
                            "byte_count": len(data)}
                           for part, data in cut]
                    for name, cut in sorted(parts.items())}
            if accepted or given:
                execution["predecessor_inputs"] = [
                    dict({"workstream": i.get("workstream") or i["name"],
                          "sequence_id": i["sequence_id"],
                          "attempt_id": i["attempt_id"],
                          "content_sha256": i["content_sha256"]},
                         **({"given_to": i["given_to"]}
                            if i.get("given_to") else {}))
                    for i in accepted + given]
            if under_review is not None:
                execution["candidate_input"] = {
                    "name": under_review["name"],
                    "sequence_id": under_review["sequence_id"],
                    "attempt_id": under_review["attempt_id"],
                    "content_sha256": under_review["content_sha256"],
                    "commit": under_review["commit"]}
            if earlier:
                execution["revision_inputs"] = [
                    {"name": i["name"], "kind": i["kind"],
                     "sequence_id": i["sequence_id"],
                     "attempt_id": i["attempt_id"],
                     "content_sha256": i["content_sha256"],
                     "judgment": i["judgment"]} for i in earlier]
            execution["inputs_note"] = self.store.put(note)
        if lent is not None:
            files.append((TERMINAL_NOTE, terminals.note(lent)))
            execution["terminal"] = {"port": lent["port"],
                                     "terminal_id": lent["terminal_id"]}
        if research is not None:
            files += research_files
            execution["research"] = research
        stage(call_id, files)
        self.roster.bind_execution(
            assignment["assignment_id"], attempt_id, call_id, now,
            execution=execution)

    # ------------------------------------------- research (work order 7)

    def _research_inputs(self, assignment, attempt_id, call_id, now):
        """``(files, record)`` for a research stream's session: its
        SessionContextProfile (CONTEXT.md, recorded) and the query recipes,
        with the research snapshot its question reads; ``([], None)`` for
        any other work. The launch is recorded (research_launches): the
        attempt, its unit, profile, snapshot and catalog, and that no
        terminal was lent."""
        from . import research_fabric as rf
        unit = rf.unit_of_sequence(self.plan, assignment.get("sequence_id"))
        if unit is None:
            return [], None
        catalog_row = rf.latest_catalog(self.plan) or {}
        catalog = catalog_row.get("payload") or {}
        catalog_id = catalog_row.get("catalog_id")
        snapshot_id, snap = self._research_snapshot(unit, now)
        payload = rf.profile_payload(unit["stream_id"], catalog_id, catalog,
                                     snapshot_id)
        rendered = rf.render_profile(payload, catalog, snap)
        profile_id = rf.record_profile(self.plan, payload, rendered, now)
        recipes = _research_recipes()
        staged = {"files": [rf.CONTEXT_FILE, rf.RECIPES_FILE],
                  "context_sha256": "sha256:" + hashlib.sha256(
                      rendered).hexdigest(),
                  "recipes_sha256": "sha256:" + hashlib.sha256(
                      recipes).hexdigest(),
                  "terminal": None}
        rf.record_launch(self.plan, attempt_id, unit,
                         assignment["sequence_id"],
                         assignment.get("assignment_id"), call_id,
                         profile_id, snapshot_id, catalog_id, staged, now)
        return ([(rf.CONTEXT_FILE, rendered), (rf.RECIPES_FILE, recipes)],
                {"question_id": unit["question_id"],
                 "stream_id": unit["stream_id"], "profile_id": profile_id,
                 "snapshot_id": snapshot_id, "catalog_id": catalog_id,
                 "terminal": None})

    def _research_snapshot(self, unit, now):
        """The research snapshot a question's streams read: the one an
        earlier stream of the same question was given, else a new frozen
        copy of the databases (the driver, the only writer, takes it between
        its steps). ``(None, None)`` when no databases are configured."""
        from . import research_fabric as rf
        for row in rf._rows(self.plan, "SELECT snapshot_id FROM"
                                       " research_launches WHERE question_id"
                                       " = ? AND snapshot_id IS NOT NULL"
                                       " ORDER BY launched_utc LIMIT 1",
                            (unit["question_id"],)):
            snap = rf.snapshot(self.plan, row["snapshot_id"])
            if snap is not None:
                return row["snapshot_id"], snap
        settings = self.research or {}
        databases = settings.get("databases") or {}
        directory = settings.get("snapshot_dir")
        if not databases or not directory:
            return None, None
        return rf.take_snapshot(self.plan, databases, directory, now,
                                lease=settings.get("lease", "held by this"
                                                   " driver"))

    def _record_research_packet(self, att, result, now):
        """Work order 7: a research stream's result is its ReviewPacket.
        It is parsed, every evidence reference is grounded here against the
        repository and the question's snapshot, and the packet is recorded
        with its grounding and telemetry; the question's CorroborationView
        is then built again over every packet it has. A result that is not
        a well-formed packet is still recorded, with its problems, so a
        failed stream is visible. None for any other work."""
        from . import research_fabric as rf
        unit = rf.unit_of_sequence(self.plan, att["sequence_id"])
        if unit is None:
            return None
        row = rf.question(self.plan, unit["question_id"])
        if row is None:
            return None
        # A session that did not finish its work reports no packet: its
        # stream is missing from the view, with its unit's state.
        if normalize_outcome(result.get("outcome") or "") != "success":
            return None
        artifact = result.get("artifact_bytes")
        text = artifact.decode("utf-8", "replace") \
            if isinstance(artifact, bytes) else ""
        packet, problems = rf.parse_packet(text, row, unit["stream_id"])
        launch = rf.launch_of(self.plan, att["attempt_id"]) or {}
        assignment = self.roster.assignment_by_call(att["call_id"]) or {}
        execution = _loads(assignment.get("execution"), {}) or {}
        wanted = {launch.get("snapshot_id")} | {
            (e.get("locator") or {}).get("snapshot_id")
            for e in packet["evidence"]}
        snaps = {}
        for sid in wanted:
            snap = rf.snapshot(self.plan, sid) if sid else None
            if snap is not None:
                snaps[sid] = snap
        context = {"repo_path": self.repo_path,
                   "revision": execution.get("source_revision"),
                   "snapshots": snaps,
                   "default_snapshot": snaps.get(launch.get("snapshot_id")),
                   "default_snapshot_id": launch.get("snapshot_id"),
                   "now": now}
        grounding = rf.ground_packet(packet, context)
        session_id = None
        if self.ro is not None:
            found = self.ro.execute(
                "SELECT native_session_id FROM attempt_calls WHERE"
                " attempt_id = ?", (att["attempt_id"],)).fetchone()
            session_id = found[0] if found else None
        route = execution.get("route") or {}
        telemetry = {"problems": problems,
                     "completeness": rf.completeness(packet, row,
                                                     grounding),
                     "profile_id": launch.get("profile_id"),
                     "launched_utc": launch.get("launched_utc"),
                     "collected_utc": now,
                     "outcome": result.get("outcome"),
                     "route": {k: route.get(k) for k in (
                         "route", "provider", "model", "effort")
                         if route.get(k)}}
        packet_id = rf.record_packet(
            self.plan, packet, grounding, row, launch, att,
            assignment.get("assignment_id"), session_id, telemetry, now)
        shared = {"model": route.get("model"),
                  "provider": route.get("provider"),
                  "rule": "same-model provenance: agreement counts distinct"
                          " evidence surfaces and source objects"} \
            if route.get("model") else {}
        view_id, view, digest = rf.rebuild_view(
            self.plan, self.ro, unit["question_id"], now,
            shared_model=shared)
        self._emit("research_packet:%s" % att["attempt_id"],
                   "research_packet", att["sequence_id"],
                   {"attempt_id": att["attempt_id"],
                    "question_id": unit["question_id"],
                    "stream_id": unit["stream_id"], "packet_id": packet_id,
                    "view_id": view_id, "view_digest": digest,
                    "problems": problems[:5]}, now)
        return packet_id

    def _record_review_verdict(self, att, result, now):
        """A review says whether it examined the work
        (``prompts.REVIEW_CONTRACT``). What it said — or that it said
        nothing — is recorded with its assignment: execution state the
        project and the demonstration read, never authority."""
        if self.plan.conn.execute(
                "SELECT 1 FROM proposals WHERE sequence_id = ? AND class ="
                " 'REQUEST_REVIEW' LIMIT 1",
                (att["sequence_id"],)).fetchone() is None:
            return None
        assignment = self.roster.assignment_by_call(att["call_id"])
        if assignment is None:
            return None
        artifact = result.get("artifact_bytes")
        text = artifact.decode("utf-8", "replace") \
            if isinstance(artifact, bytes) else None
        verdict = extract_review_verdict(text)
        # DEC-25: what the reviewer concluded, beside whether it examined.
        judgment = extract_review_judgment(text)
        execution = {"review": {"verdict": verdict, "judgment": judgment}}
        grounding = self._ground_review(att, assignment, text, now)
        if grounding is not None:
            execution.update(grounding)
        self.roster.bind_execution(
            assignment["assignment_id"], None, None, now,
            execution=execution)
        return verdict

    def _ground_review(self, att, assignment, text, now):
        """Work order 6 (D-TF-114): a review bound to an obligation has its
        facts checked here, deterministically, against the revision it was
        given to review (the verified candidate's commit before publication,
        else the revision its session was started at). The obligation and
        the grounding are recorded with the review; a review whose facts do
        not hold governs nothing (``review_evidence.grounding_governs``) and
        stays on record, and its mismatch is admitted as a finding, the
        engineering information the Engineer and the Delegator read.
        Returns the execution fields, or None for a review with no
        obligation (one frozen before obligations existed)."""
        from autobot import review_evidence as rev
        work = query.work_requirement(self.plan, att["sequence_id"]) or {}
        obligation = ((work.get("body") or {}).get("review_of") or {}).get(
            "obligation")
        if not obligation:
            return None
        execution = _loads(assignment.get("execution"), {}) or {}
        revision = (execution.get("candidate_review") or {}).get("commit") \
            or execution.get("source_revision")
        if rev.evidence_required(obligation) or (
                text and rev.EVIDENCE_BEGIN in text):
            grounding = rev.ground_review(text, revision,
                                          repo_path=self.repo_path,
                                          store=self.store)
        else:
            grounding = {"rule": rev.GROUNDING_RULE,
                         "result": rev.NOT_REQUIRED, "revision": revision}
        fields = {"review_obligation": obligation,
                  "review_grounding": grounding}
        if rev.grounding_governs(fields):
            return fields
        address = self.store.put(json.dumps(
            grounding, sort_keys=True).encode("utf-8"))
        reasons = grounding.get("reasons") or [grounding.get("reason") or ""]
        finding = {"attempt_id": att["attempt_id"],
                   "sequence_id": att["sequence_id"],
                   "call_id": att.get("call_id"),
                   "role": "review_evidence_verifier",
                   "finding_class": "verification_gap",
                   "affected_component": "review %s (obligation %s)" % (
                       att["sequence_id"], obligation["obligation_id"]),
                   "statement": ("The review's factual evidence did not hold"
                                 " at %s (%s): %s" % (
                                     str(revision)[:12],
                                     grounding["result"],
                                     "; ".join(r for r in reasons if r)
                                     )[:900]),
                   "significance": "high", "confidence": "high",
                   "relation_to_requirement": "within",
                   "suggested_follow_up": "request another review of the"
                                          " same record; this one governs"
                                          " nothing",
                   "evidence_refs": [address]}
        try:
            admit_finding(self.plan, finding, now)
        except FindingError:
            pass
        self._emit("review_evidence_mismatch:%s" % att["attempt_id"],
                   "review_evidence_mismatch", att["sequence_id"],
                   {"attempt_id": att["attempt_id"],
                    "obligation_id": obligation["obligation_id"],
                    "result": grounding["result"],
                    "grounding_address": address}, now)
        return fields

    def _record_terminal(self, att, result, now):
        """DEC-43: the attempt's terminal lease ends, and the CODEAPI
        terminal its session says it used last is recorded for later work
        (``terminals.report``). Recorded beside the assignment too."""
        artifact = result.get("artifact_bytes")
        text = artifact.decode("utf-8", "replace") \
            if isinstance(artifact, bytes) else None
        reported = extract_terminal(text)
        try:
            change = terminals.report(self.plan, att["attempt_id"],
                                      reported, now)
        except terminals.TerminalError:
            return None
        if change.get("reported") or change.get("lent"):
            assignment = self.roster.assignment_by_call(att["call_id"])
            if assignment is not None:
                self.roster.bind_execution(
                    assignment["assignment_id"], None, None, now,
                    execution={"terminal_report": change})
        return change

    def _stage_session(self, call_id, view, record=None):
        """Hand the transport the part of the route the manifest does not
        carry: the reasoning effort and the native session arguments.
        (The manifest names the provider and the model; its schema is
        shared byte for byte with the execution substrate.) The arguments
        are the recorded route's, with what the frozen contract requires
        of its session added (``governed_session_args``): derived from the
        provider and the frozen record alone, so a relaunch repeats it."""
        stage = getattr(self.transport, "stage_session", None)
        if stage is None:
            return
        effort = view.get("effort")
        provider_args = governed_session_args(
            view.get("provider"), record, view.get("provider_args"))
        if effort or provider_args:
            # The provider the configuration belongs to goes with it: the
            # transport refuses to apply it to a manifest that names
            # another one.
            stage(call_id, provider_args, effort=effort,
                  provider=view.get("provider"))

    def _drive(self, seq_row, assignment, request, ordinal, now):
        """Carry one staffed attempt from whatever durable stage it has
        reached to a launched session: create the attempt (t-s06), reserve
        it (t-a01), project and dispatch (t-a02), bind the references,
        launch through the manifest. Every stage is read back from the
        ledger first, so re-entering after a crash repeats nothing."""
        sequence_id = seq_row["sequence_id"]
        view = self.roster.assignment_view(assignment)
        record = self._record_payload(seq_row["record_hash"])
        attempts = self._sequence_attempts(sequence_id)
        att = attempts[ordinal - 1] if len(attempts) >= ordinal else None
        if att is None:
            try:
                info = self.sequencer.start_execution(sequence_id)
            except ConflictError as exc:
                # Authority refused the attempt (e.g. the frozen retry
                # budget): the staffing is abandoned, visibly.
                with self.plan.transaction() as cur:
                    self.roster.set_assignment_status(
                        cur, assignment["assignment_id"], "ABANDONED", now,
                        outcome="START_REFUSED: %s" % exc)
                    self.plan.emit_workforce_event(
                        cur, "start_refused:" + assignment["assignment_id"],
                        "attempt_refused", sequence_id,
                        {"reason": str(exc)}, now)
                return None
            attempt_id, fence = info["attempt_id"], info["fence"]
            contract_hash = info["attempt_contract_hash"]
            state = "DECLARED"
            call_id = projection = None
        else:
            attempt_id, fence = att["attempt_id"], att["fence"]
            contract_hash = att["attempt_contract_hash"]
            state = att["state"]
            call_id, projection = att["call_id"], att["projection_address"]
        if state == "DECLARED":
            self.sequencer.reserve_attempt(attempt_id, expected_fence=fence)
            state = "RESERVED"
        if state == "RESERVED":
            identity = {"sequence_id": sequence_id,
                        "attempt_id": attempt_id, "fence": fence,
                        "attempt_contract_hash": contract_hash}
            # The specialist is launched on the FROZEN prompt whenever
            # the contract declares one (INV-49 holds by construction);
            # otherwise on the planner's guidance for this attempt.
            guidance = frozen_specialist_prompt(record, self.store) \
                or request["guidance"]
            context = {"author": "planner", "guidance": guidance,
                       "expected_outputs": view["expected_output"]}
            if request["findings"]:
                context["predecessor_findings"] = request["findings"]
            if self.repository_context:
                context["repository_context"] = self.repository_context
            _data, projection = project_prompt(
                self.store, record, view["role"], identity, context)
            self._record_route(assignment, attempt_id, view, now)
            dispatched = self.sequencer.dispatch_attempt(
                attempt_id, view["role"], view["provider"], projection)
            call_id = dispatched["call_id"]
            state = "DISPATCHED"
        if state != "DISPATCHED":
            return None  # already past the launch: nothing to drive
        slot_id = self._bind_slot(seq_row, assignment, view, request,
                                  attempt_id, call_id, projection, now)
        if call_id not in self._launched:
            launch = dict(view)
            source_revision = view["execution"].get("source_revision")
            if source_revision:
                launch["source_revision"] = source_revision
            self._stage_predecessor_inputs(record, assignment, attempt_id,
                                           call_id, now)
            self._stage_session(call_id, view, record)
            mail_router, mail_ids = self._stage_mail(attempt_id, call_id,
                                                     now)
            self._launched.add(call_id)
            _tf = getattr(self, "_trace_ref", None)
            if _tf:
                _tf.sub("LAUNCH %s" % call_id[:20], {
                    "provider": view.get("provider"),
                    "model": view.get("model"),
                    "effort": view.get("effort"),
                    "handle": view.get("handle"),
                    "capability": view.get("capability"),
                    "role": view.get("role"),
                    "provider_args": str(view.get("provider_args", []))[:60],
                    "route": view.get("route_name"),
                })
            try:
                launch_with_manifest(
                    self.sequencer, self.transport, attempt_id, launch,
                    view["capability"])
            except Exception as exc:
                if mail_router is not None and mail_ids:
                    mail_router.unstaged(now, attempt_id, mail_ids,
                                         "the launch failed: %s"
                                         % str(exc)[:200])
                raise
            if mail_router is not None and mail_ids:
                mail_router.session_delivered(now, attempt_id, mail_ids,
                                              "its session was launched"
                                              " with it")
        return {"sequence_id": sequence_id, "attempt_id": attempt_id,
                "call_id": call_id, "seat_id": slot_id,
                "role": view["role"], "provider": view["provider"],
                "assignment_id": assignment["assignment_id"],
                "taskforce_seat_id": assignment["seat_id"],
                "specialist_id": assignment["specialist_id"],
                "selection_path": assignment["selection_path"]}

    def allocate_ready(self, now):
        """Breadth-first: every READY sequence staffable under the
        Engineer's gate is staffed BEFORE any later stage runs, so
        independent workstreams run concurrently at the provider. A
        specialist is never dispatched into two executions at once: a
        busy specialist is unavailable on both staffing paths, and
        dependency readiness is authority's (only READY work is ever
        staffed)."""
        allocated = []
        self._paced = []
        for seq_row in self._sequences_in(["READY"]):
            if seq_row["current_attempt_id"] is not None:
                continue
            ordinal = self._attempt_count(seq_row["sequence_id"]) + 1
            request = self._staffing_request(seq_row, ordinal)
            if request is None:
                continue
            assignment = self.roster.assignment_for(
                seq_row["sequence_id"], ordinal)
            if assignment is not None and \
                    assignment["status"] == "ABANDONED":
                continue  # authority refused this attempt; the planner knows
            if self._spacing_holds():
                # C43: a session started less than the spacing ago; this
                # one starts on a later sweep, staffed then.
                self._paced.append(seq_row["sequence_id"])
                continue
            if assignment is None:
                assignment = self._staff(seq_row, ordinal, request, now)
                if assignment is None:
                    continue  # a visible wait, never an invented seat
            entry = self._drive(seq_row, assignment, request, ordinal, now)
            if entry is not None:
                allocated.append(entry)
                if self.start_spacing_seconds and self.clock is not None:
                    self._last_start = self.clock.now()
        return allocated

    def _spacing_holds(self):
        """Whether the last session start was less than the spacing ago."""
        if not self.start_spacing_seconds or self._last_start is None \
                or self.clock is None:
            return False
        return (self.clock.now() - self._last_start).total_seconds() < \
            self.start_spacing_seconds

    def paced(self):
        """The READY sequences the last sweep held back to space session
        starts (C43). While any wait, the loop is waiting, not stable."""
        return list(self._paced)

    def resume_interrupted(self, now):
        """Continue allocations a previous process left between stages:
        an attempt created but not reserved, reserved but not dispatched,
        or dispatched but never handed to the transport. Only attempts
        this plane staffed (an assignment row exists) are touched."""
        resumed = []
        for att in self._attempts_in(["DECLARED", "RESERVED",
                                      "DISPATCHED"]):
            sequence_id = att["sequence_id"]
            attempts = self._sequence_attempts(sequence_id)
            ordinal = [a["attempt_id"] for a in attempts].index(
                att["attempt_id"]) + 1
            assignment = self.roster.assignment_for(sequence_id, ordinal)
            if assignment is None or assignment["status"] not in (
                    "SELECTED", "DISPATCHED"):
                continue
            if att["state"] == "DISPATCHED":
                call_id = att["call_id"]
                if call_id in self._launched:
                    continue
                if self.transport.find_session(call_id) is not None:
                    continue  # reconcile adopts it
                if self.transport.positive_launch_failure(call_id) \
                        is not None:
                    continue  # reconcile fails it (t-a10)
            seq_row = self._sequence(sequence_id)
            request = self._staffing_request(seq_row, ordinal)
            if request is None:
                continue
            entry = self._drive(seq_row, assignment, request, ordinal, now)
            if entry is not None:
                resumed.append(entry)
        return resumed

    # ------------------------------------------------------- supervision

    def supervise_running(self, now):
        """Answer what running specialists are asking permission for,
        with the deterministic assignment policy (``supervision``). Each
        decision is recorded beside the assignment; a request that is not
        a permission (a native question) is left unanswered."""
        pending = getattr(self.transport, "pending_requests", None)
        if pending is None:
            return []
        decided = []
        for att in self._attempts_in(["DISPATCHED", "RUNNING"]):
            call_id = att["call_id"]
            if not call_id:
                continue
            requests = pending(call_id)
            if not requests:
                continue
            seq_row = self._sequence(att["sequence_id"])
            record = self._record_payload(seq_row["record_hash"])
            assignment = self.roster.assignment_by_call(call_id)
            for request in requests:
                request_id = request.get("request_id")
                if self.plan.conn.execute(
                        "SELECT 1 FROM assignment_approvals WHERE"
                        " request_id = ?", (request_id,)).fetchone():
                    continue
                context = supervision.assignment_context(
                    record, request.get("workspace"),
                    gate_root=self.gate_root, repo_path=self.repo_path)
                verdict = supervision.decide(request, context)
                if verdict["decision"] is None:
                    continue
                try:
                    self.transport.decide_request(
                        call_id, request_id, verdict["decision"],
                        verdict["reason"])
                except RuntimeError:
                    continue  # no longer pending; nothing was decided
                subject = verdict["subject"]
                with self.plan.transaction() as cur:
                    cur.execute(
                        "INSERT OR IGNORE INTO assignment_approvals"
                        " (request_id, assignment_id, call_id, tool_name,"
                        " subject, decision, reason, decided_utc)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (request_id,
                         assignment["assignment_id"] if assignment
                         else None, call_id, verdict["tool"],
                         subject[:500] if isinstance(subject, str)
                         else None, verdict["decision"],
                         verdict["reason"], now))
                decided.append({"call_id": call_id,
                                "request_id": request_id,
                                "tool": verdict["tool"],
                                "decision": verdict["decision"]})
        return decided

    # -------------------------------------------------------- collection

    def _witness_address_for_finish(self, admitted):
        for kind in ("obj-13", "obj-11", "obj-12", "obj-14"):
            if kind in admitted:
                return admitted[kind]
        return None

    def _admit_findings(self, att, result, now):
        """Admit the specialist's structured findings: the transport's
        own list when it supplies one, otherwise the findings block of
        the final response. A malformed finding is dropped, never
        repaired and never fatal — engineering information is admitted
        as reported or not at all."""
        reported = result.get("findings")
        if reported is None:
            artifact = result.get("artifact_bytes")
            text = artifact.decode("utf-8", "replace") \
                if isinstance(artifact, bytes) else None
            reported, _problem = extract_findings(text)
        admitted = []
        for finding in reported or []:
            if not isinstance(finding, dict):
                continue
            merged = dict(finding)
            merged.setdefault("attempt_id", att["attempt_id"])
            merged.setdefault("sequence_id", att["sequence_id"])
            merged.setdefault("call_id", att["call_id"])
            merged.setdefault("role", att["role"])
            try:
                admitted.append(admit_finding(self.plan, merged, now))
            except FindingError:
                continue
        return admitted

    def _capture_candidate(self, att, record, effect, now):
        """The candidate a source-modifying result proposes, minted from
        Git, or why there is none: ``(why, minted)``.

        The result is a session's own words (D-TF-102). It names the commit
        it proposes and the commit that was made from by their full object
        names: a ref or a short name can name another commit by the time it
        is published. The paths changed between the two lie inside the
        contract's scope, and the second is the first's parent. In the
        standing objective's work, its own and what it received, none of
        them is a frozen authority surface (I-33), which the delegation's
        paths cover. A result that says anything else freezes nothing, and
        why is recorded for its unit's outcome (O18); it never stops the
        collection of the others."""
        treeish = effect.get("new_value")
        if self.repo_path is None or not is_object_name(treeish):
            return "BLOCKED_NO_CANDIDATE_TREE", None
        expected_old = effect.get("expected_old")
        if not is_object_name(expected_old):
            return "BLOCKED_NO_CANDIDATE_BASE", None
        try:
            paths = changed_paths(self.repo_path, expected_old, treeish)
            unauthorized = verify_mutation_scope(
                paths, record.get("allowed_scope", {}).get("paths", []))
            if unauthorized:
                return self._blocked(
                    att, "BLOCKED_SCOPE_VIOLATION: %s" % unauthorized,
                    "it changes a path outside the contract's allowed scope:"
                    " %s" % ", ".join(unauthorized), now)
            # Work order 6 (D-TF-112): a candidate that changes an
            # authority surface is still a candidate. Whether a standing
            # allowance may publish it is the authority's question, asked
            # of the delegation; the operator's word may (I-33 holds at the
            # permit, not at capture).
            return None, mint_candidate_receipt(
                self.sequencer, self.store, att["attempt_id"],
                repo_path=self.repo_path, treeish=treeish,
                source_revision=expected_old)
        except ConflictError as exc:
            return self._blocked(
                att, "BLOCKED_NO_CANDIDATE: %s" % str(exc)[:300],
                str(exc)[:300], now)

    def _blocked(self, att, code, words, now):
        with self.plan.transaction() as cur:
            cur.execute("INSERT OR IGNORE INTO meta (key, value) VALUES"
                        " (?, ?)", (
                            CANDIDATE_BLOCKED_KEY + att["attempt_id"],
                            json.dumps({"words": words, "code": code,
                                        "recorded_utc": now},
                                       sort_keys=True)))
        return code, None

    def collect_running(self, now):
        """For each RUNNING attempt: collect producer originals, admit
        witnesses, admit findings, finish per the dispatched role, freeze
        the candidate and complete evidence (t-a04..t-a06)."""
        collected = []
        for att in self._attempts_in(["RUNNING"]):
            result = self.transport.collect(att["call_id"])
            if result is None:
                # No terminal provider outcome observed. The attempt's
                # RUNNING state rests on the POSITIVE t-a03 lifecycle
                # witness, never on this absence; nothing transitions,
                # and staleness remains t-a12's (D-C3-4).
                continue
            admitted = {}
            for kind, producer, data in result.get("witness_files", []):
                entry = self.sequencer.admit_witness(
                    att["attempt_id"], kind, producer, data)
                admitted[kind] = entry["content_address"]
            self._admit_findings(att, result, now)
            self._record_review_verdict(att, result, now)
            self._record_research_packet(att, result, now)
            self._record_terminal(att, result, now)
            mail_seen = self._mail_at_collect(att, result, admitted, now)
            finish_witness = self._witness_address_for_finish(admitted)
            # D-C3-4: the provider reports; the frozen mapping normalizes
            # (completed -> success); the frozen role policy decides.
            # A missing or empty outcome from the transport is never
            # promoted to success — it normalizes to "" which is not in
            # any frozen success_outcomes list.
            outcome = normalize_outcome(result.get("outcome") or "")
            state = self.sequencer.finish_attempt(
                att["attempt_id"], att["role"], outcome, finish_witness)
            entry = {"attempt_id": att["attempt_id"],
                     "sequence_id": att["sequence_id"],
                     "outcome": outcome, "state": state}
            if mail_seen:
                entry["mail"] = mail_seen
            if state == "FINISHED":
                artifact = result.get("artifact_bytes")
                if artifact is not None:
                    admitted_artifact = self.sequencer.admit_artifact(
                        att["attempt_id"],
                        result.get("artifact_path",
                                   "artifact/engineering-notes"),
                        artifact)
                    with self.plan.transaction() as cur:
                        cur.execute(
                            "UPDATE seats SET artifact_address = ?,"
                            " status = 'COLLECTED', updated_utc = ?"
                            " WHERE call_id = ?",
                            (admitted_artifact["content_address"], now,
                             att["call_id"]))
                else:
                    with self.plan.transaction() as cur:
                        cur.execute(
                            "UPDATE seats SET status = 'COLLECTED',"
                            " updated_utc = ? WHERE call_id = ?",
                            (now, att["call_id"]))
                # C4-M1 (cap-32): the git_adapter mints the REAL obj-16.
                # SOURCE_MODIFYING work binds the candidate tree — the
                # tree of the specialist's PROPOSED new value, read from
                # Git (cap-42), never "whatever the workspace holds";
                # READ_ONLY work is the artifact/observation set. An SM
                # attempt with no capturable tree stays FINISHED, a
                # visible wait for the planner, never a fabricated
                # candidate: its unit's outcome is O18, which the
                # Delegator revises or retires (outcomes.unit_outcome).
                seq = self.ro.execute(
                    "SELECT fence, record_hash FROM sequences"
                    " WHERE sequence_id = ?",
                    (att["sequence_id"],)).fetchone()
                record = self._record_payload(seq["record_hash"])
                if record["finalization_class"] == "SOURCE_MODIFYING":
                    text = artifact.decode("utf-8", "replace") \
                        if artifact is not None else ""
                    # The one reading of a result's effect; O18 reads an
                    # attempt left FINISHED here the same way.
                    blocked, minted = self._capture_candidate(
                        att, record, candidate_effect(text), now)
                    if minted is None:
                        entry["candidate"] = blocked
                        collected.append(entry)
                        continue
                else:
                    minted = mint_candidate_receipt(
                        self.sequencer, self.store, att["attempt_id"])
                self.sequencer.freeze_candidate(
                    att["attempt_id"], seq["fence"],
                    minted["candidate_address"])
                entry["candidate_address"] = minted["candidate_address"]
            collected.append(entry)
        collected += self.settle_frozen_evidence(now)
        return collected

    def settle_frozen_evidence(self, now):
        """The C3-M1 evidence pass, for EVERY attempt in CANDIDATE_FROZEN —
        frozen this sweep or inherited across a restart: ask the registered
        Collector (cap-30) to derive-and-admit the obj-15 classification,
        then act on the ADMITTED facts alone. COMPLETE completes the
        evidence (t-a06/t-s09); INTEGRITY_FAILED, or INCOMPLETE whose
        derived bound has elapsed, fails the candidate (t-a13/t-s45);
        INCOMPLETE inside its window stays frozen for a later sweep —
        unchanged facts re-admit idempotently and report nothing, so a
        waiting attempt is quiet, not busy. The Taskforce never sets,
        forwards or interprets a classification of its own (F-CE-4
        closed)."""
        settled = []
        for att in self._attempts_in(["CANDIDATE_FROZEN"]):
            seq = self.ro.execute(
                "SELECT state, fence FROM sequences WHERE sequence_id = ?",
                (att["sequence_id"],)).fetchone()
            if seq["state"] != "CANDIDATE_FROZEN":
                continue  # the sequence arc has already moved (e.g. HALTED)
            # Re-collect witnesses that may have become available since
            # the initial collection (e.g. a Claude Code transcript that
            # was still being written). admit_witness is idempotent on
            # content identity so duplicates are harmless.
            outcome = self.collector.collect_and_admit(att["attempt_id"])
            entry = {"attempt_id": att["attempt_id"],
                     "sequence_id": att["sequence_id"],
                     "evidence": outcome["completeness"]}
            if outcome["completeness"] == "COMPLETE":
                self.sequencer.complete_evidence(
                    att["attempt_id"], seq["fence"],
                    outcome["receipt_address"])
                settled.append(entry)
            elif outcome["completeness"] == "INTEGRITY_FAILED":
                self.sequencer.fail_candidate(
                    att["attempt_id"], seq["fence"],
                    outcome["receipt_address"],
                    reason="collector classification %s"
                           % outcome["completeness"])
            elif (outcome["completeness"] == "INCOMPLETE"
                    and outcome["evidence_complete_by_utc"] <= now):
                self.sequencer.fail_candidate(
                    att["attempt_id"], seq["fence"],
                    outcome["receipt_address"],
                    reason="collector classification %s"
                           % outcome["completeness"])
                settled.append(entry)
            elif not outcome["duplicate"]:
                settled.append(entry)  # a NEW classification is news
        return settled

    # ------------------------------------------------------ verification

    def _record_environment_halt(self, att, record, refusal):
        """D-TF-81: the environment evidence of an env_mismatch halt (the
        contract's constraints, the attempt's capture, the live interpreter,
        the closures' pins and the refusal's words), recorded once, apart
        from any diagnosis. Phase 12 of the second work order adds what the
        Engineer is shown beside it: the receipt (the capture's address),
        exactly what differs, the classification, the assignment and the
        provider's session; and, when mail is on, SYSTEM:VERIFIER tells the
        Engineer of the objective."""
        import sqlite3
        from autobot import environment_probe
        from . import environment
        verdict, facts = environment.halt_evidence(
            record, environment.capture_of(self.ro, self.store,
                                           att["attempt_id"]),
            environment_probe.interpreter_identity(), refusal,
            environment.closure_pins(self.ro, self.store))
        facts.update(sequence_id=att["sequence_id"],
                     attempt_id=att["attempt_id"])
        try:
            cap = self.ro.execute("SELECT content_sha256 FROM"
                                  " attempt_environments WHERE attempt_id ="
                                  " ?", (att["attempt_id"],)).fetchone()
            facts["capture_address"] = cap["content_sha256"] if cap \
                else None
        except sqlite3.Error:
            facts["capture_address"] = None
        try:
            call = self.ro.execute("SELECT * FROM attempt_calls WHERE"
                                   " attempt_id = ?",
                                   (att["attempt_id"],)).fetchone()
        except sqlite3.Error:
            call = None
        call = dict(call) if call is not None else {}
        facts.update(provider=call.get("provider"),
                     call_id=call.get("call_id") or att.get("call_id"),
                     native_session_id=call.get("native_session_id"))
        roster = getattr(self, "roster", None)
        assignment = roster.assignment_by_call(facts["call_id"]) \
            if roster is not None and facts["call_id"] else None
        facts["assignment_id"] = (assignment or {}).get("assignment_id")
        now = instant(self.clock.now()) if self.clock is not None else None
        eid = environment.record(self.plan, now, environment.HALT,
                                 att["attempt_id"], verdict, facts)
        # Work order 4: the code's own diagnosis of the halt's evidence,
        # recorded apart from it and from the Engineer's.
        environment.record_diagnosis(self.plan, now, environment.HALT,
                                     att["attempt_id"])
        tell = getattr(self, "_tell_engineer_environment", None)
        if tell is not None:
            tell(att, verdict, facts, eid, now)

    def _tell_engineer_environment(self, att, verdict, facts, evidence_id,
                                   now):
        """SYSTEM:VERIFIER's notice to the Engineer of the attempt's
        objective: the deterministic facts of an environment halt, with the
        evidence id. Sent only when mail is on for the objective."""
        router, s = self._mail_for(att["attempt_id"]) \
            if getattr(self, "mail_router", None) is not None \
            else (None, None)
        if router is None or now is None:
            return None
        words = "; ".join("%s: required %s, ran %s" % (
            m["field"], "/".join(m["required"]), m["captured"])
            for m in facts.get("mismatch") or []) or "see the evidence"
        return router.send(
            now, mail_lib.SYSTEM_VERIFIER, "NOTICE",
            "Verification of unit %s halted: env_mismatch, classified %s by"
            " the code. %s. Evidence %s (attempt %s)." % (
                s.get("node_key"), verdict, words, evidence_id,
                att["attempt_id"]),
            recipient=mail_lib.principal("ENGINEER", s["objective_id"]),
            subject="Environment evidence %s" % evidence_id[:20],
            origin={"kind": "environment_evidence",
                    "evidence_id": evidence_id})

    def verify_evidence_complete(self):
        """The production verification trigger (C4-M1): the registered
        verifier_runner seat executes the exact registered closures and
        submits canonical obj-19/obj-20 through the admission seam; the
        Taskforce only applies the registered transitions on the admitted
        rows. An environment mismatch is a HALT-grade authority problem
        (t-s12 env_mismatch) — never converted into a failed assertion —
        and an INCONCLUSIVE member routes to t-s12's unknown arm. An
        integrity stop (IntegrityHalt: missing closure leaf, forged
        registration) PROPAGATES: processing stops with no transition
        committed, and the durable t-s12 bound_artifact_unavailable is the
        operator-visible integration decision, exactly the M4 seam
        discipline.

        Who did the work makes no difference here: a retained or
        established member's attempt is verified by exactly this path."""
        verified = []
        for att in self._attempts_in(["EVIDENCE_COMPLETE"]):
            seq = self.ro.execute(
                "SELECT * FROM sequences WHERE sequence_id = ?",
                (att["sequence_id"],)).fetchone()
            if seq["state"] != "VERIFYING":
                continue  # already halted or moved by another arc
            record = self._record_payload(seq["record_hash"])
            assertions = record.get("acceptance_assertions", {}).get(
                "ids_and_environment_constraints", [])
            if any(a.get("mode") == "HUMAN_ATTESTED" for a in assertions):
                continue  # the attestation path is yours (cap-44)
            try:
                outcome = self.runner.verify_attempt(att["attempt_id"])
            except ConflictError as exc:
                if "env_mismatch" in str(exc):
                    # D-TF-81: what differed, recorded before the halt,
                    # which keeps only its reason.
                    self._record_environment_halt(att, record, exc)
                    self.sequencer.halt_verification(
                        att["sequence_id"], "env_mismatch")
                    verified.append({"attempt_id": att["attempt_id"],
                                     "result": "HALTED"})
                    continue
                raise
            if outcome["inconclusive"]:
                self.sequencer.halt_verification(
                    att["sequence_id"], "unknown")
                verified.append({"attempt_id": att["attempt_id"],
                                 "result": "HALTED"})
                continue
            result = self.sequencer.conclude_verification(
                att["attempt_id"], att["fence"])
            verified.append({"attempt_id": att["attempt_id"],
                             "result": result})
        return verified

    # ------------------------------------------- finalization/acceptance

    def release_failed_executions(self, now=None):
        """t-s08: a sequence whose current attempt FAILED or went STALE
        before its candidate froze returns to READY while the frozen
        retry budget lasts. The Sequencer checks both preconditions; this
        only asks. Returning to READY starts nothing: the next attempt
        still needs the Engineer's word (the allocation gate), so a
        failure never re-executes itself. With the budget spent the
        sequence stays where it is and the Engineer is told once
        (``retry_exhausted``): that work can continue only as a new
        contract."""
        retried = []
        for row in self._sequences_in(["EXECUTING"]):
            attempt_id = row["current_attempt_id"]
            attempt = self.ro.execute(
                "SELECT state FROM attempts WHERE attempt_id = ?",
                (attempt_id,)).fetchone() if attempt_id else None
            if attempt is None or attempt["state"] not in ("FAILED",
                                                           "STALE"):
                continue
            try:
                self.sequencer.retry_sequence(row["sequence_id"])
            except ConflictError as exc:
                if "retry budget exhausted" not in str(exc):
                    raise
                stamp = now or (instant(self.clock.now())
                                if self.clock is not None else None)
                if stamp is not None:
                    self._emit(
                        "retry_exhausted:%s:%s" % (row["sequence_id"],
                                                   attempt_id),
                        "retry_exhausted", row["sequence_id"],
                        {"attempt_id": attempt_id,
                         "attempt_state": attempt["state"],
                         "reason": str(exc)}, stamp)
                continue
            retried.append(row["sequence_id"])
        return retried

    def advance_authority_arcs(self, now=None):
        """The deterministic registered arcs around execution: the retry
        arc for an attempt that failed at the provider (t-s08), readiness
        evaluation, and everything past VERIFIED — finalization (SL,
        inside your permit grant), acceptance, release and completion.
        Each is a registered transition the Sequencer alone applies; a
        missing permit or attestation leaves the sequence visibly waiting
        for YOUR registered authority — whoever did the work, retained
        member or not."""
        report = {"retried": self.release_failed_executions(now),
                  "finalized": [], "accepted": [], "released": [],
                  "completed": [], "ready": [], "blocked": []}
        for row in self._sequences_in(["DECLARED"]):
            state = self.sequencer.mark_ready(row["sequence_id"])
            report["ready" if state == "READY" else "blocked"].append(
                row["sequence_id"])
        for row in self._sequences_in(["BLOCKED"]):
            result = self.sequencer.reevaluate_blocked(row["sequence_id"])
            if result["state"] == "READY":
                report["ready"].append(row["sequence_id"])
        self._settle_standing_grants()
        self._settle_standing_records(now)
        self._resume_publications(report)
        for row in self._sequences_in(["VERIFIED"]):
            record = self._record_payload(row["record_hash"])
            # Latest by INSERTION order (rowid), never by minted id:
            # after a t-s18 stale-base arc two VERIFIED attempts can
            # exist, and only the newest carries the current fence
            # (F-CE-5; the F-M5-1 lesson again).
            att = self.ro.execute(
                "SELECT attempt_id, fence FROM attempts WHERE sequence_id"
                " = ? AND state = 'VERIFIED' ORDER BY rowid DESC"
                " LIMIT 1", (row["sequence_id"],)).fetchone()
            if record["finalization_class"] == "READ_ONLY":
                self.sequencer.accept_verified(row["sequence_id"],
                                               att["fence"])
                report["accepted"].append(row["sequence_id"])
                continue
            if self._replaced(row["sequence_id"]):
                continue  # its run replaced or retired it: never published
            if operator_declined(self.plan, row["sequence_id"],
                                 att["attempt_id"]):
                continue  # C48: the operator declined it: never published
            if self.repo_path is None:
                continue
            effect = self._proposed_effect(att["attempt_id"])
            if effect is None:
                continue  # the specialist proposed no executable effect
            if not self._permit_available(row["sequence_id"]) and \
                    self._request_publication(row["sequence_id"],
                                              att["attempt_id"], effect,
                                              now) is None:
                # O19: no authority covers it (cap-36); O20 once its target
                # moved on past its base (C47).
                self._observe_moved_target(row["sequence_id"],
                                           att["attempt_id"], effect, now)
                continue
            if not self._permit_available(row["sequence_id"]):
                continue
            if not (self._grant_covers(row["sequence_id"],
                                       att["attempt_id"], effect)
                    and self.publication.permit_covers(
                        row["sequence_id"], att["attempt_id"], effect)):
                continue  # the permit binds other work
            minted = self.sequencer.begin_commit(
                row["sequence_id"], att["attempt_id"],
                effect["target_ref"], effect["expected_old"],
                effect["new_value"])
            outcome = execute_local_cas(self.sequencer,
                                        minted["intent_id"], self.repo_path)
            if outcome["outcome"] == "HAPPENED":
                self.sequencer.commit_committed(
                    row["sequence_id"], att["fence"], outcome["receipt"])
                report["finalized"].append(row["sequence_id"])
            # Any other outcome is durable on the intent: the next sweep
            # re-enters it (``_resume_publications``, D-TF-104).
        for row in self._sequences_in(["COMMITTED"]):
            self.sequencer.accept_commit(row["sequence_id"], row["fence"])
            report["accepted"].append(row["sequence_id"])
        for row in self._sequences_in(["ACCEPTED"]):
            self.sequencer.release_dependencies(row["sequence_id"])
            report["released"].append(row["sequence_id"])
        for row in self._sequences_in(["DEPENDENCIES_RELEASED"]):
            self.sequencer.complete_sequence(row["sequence_id"])
            report["completed"].append(row["sequence_id"])
        return report

    # ------------------------------------------------------- settlements

    def settle_assignments(self, now):
        """Reconcile assignments against the ledger and record a
        capability demonstration for each concluded one (the workforce
        learning step: verified performance becomes workforce
        evidence). A concluded assignment's isolated workspace is given
        back to the transport: by then its result is either accepted
        (and, for SOURCE_MODIFYING work, reachable from the canonical
        ref) or not going to be."""
        settled = self.recorder.settle(now)
        release = getattr(self.transport, "release_workspace", None)
        if release is not None:
            for entry in settled:
                assignment = self.roster.assignment(entry["assignment_id"])
                if assignment and assignment["call_id"]:
                    try:
                        entry["workspace_released"] = bool(
                            release(assignment["call_id"]))
                    except (OSError, RuntimeError, ValueError):
                        entry["workspace_released"] = False
        return settled

    # --------------------------------------------------------- the sweep

    def advance(self, now, tracer=None):
        """One breadth-first Taskforce sweep over authority state."""
        t = tracer
        self._trace_ref = t
        self.roster.sync_pool(now)

        if t:
            t.sub("reconcile_dispatched (adopt sessions)")
        adopted = reconcile_dispatched(self.sequencer, self.transport)
        if t and adopted:
            for a in adopted:
                t.result("adopted %s" % a.get("call_id", "?")[:20])

        resumed = self.resume_interrupted(now)

        if t:
            t.sub("allocate_ready (find READY sequences)")
        allocated = self.allocate_ready(now)
        if t and allocated:
            for a in allocated:
                handle = a.get("specialist_handle",
                               a.get("specialist_id", "?")[:16])
                path = a.get("selection_path", "?")
                seq = a.get("sequence_id", "?")[:16]
                t.result("staffed %s (%s) -> %s" % (handle, path, seq))
        elif t:
            t.sub("  no READY sequences")

        adopted += reconcile_dispatched(self.sequencer, self.transport)

        if t:
            t.sub("supervise_running (check health)")
        supervised = self.supervise_running(now)

        # PROP-39: the mail pump, before results are read, so a session
        # still running hears what was decided about its questions.
        pumped = self.pump_mail(now)
        if t and (pumped["collected"] or pumped["delivered"]):
            t.result("mail: %d collected from outboxes, %d written to"
                     " inboxes" % (len(pumped["collected"]),
                                   len(pumped["delivered"])))

        if t:
            t.sub("collect_running (read results)")
        collected = self.collect_running(now)
        if t:
            for c in collected:
                seq = c.get("sequence_id", "?")
                seq = seq[:16] if isinstance(seq, str) else "?"
                t.result("collected %s: outcome=%s state=%s" % (
                    seq, c.get("outcome", "?"), c.get("state", "?")))

        if t:
            t.sub("verify_evidence_complete")
        verified = self.verify_evidence_complete()
        if t:
            for v in verified:
                aid = v.get("attempt_id", "?")
                aid = aid[:16] if isinstance(aid, str) else "?"
                t.result("verified %s -> %s" % (
                    aid, v.get("result", "?")))

        if t:
            t.sub("advance_authority_arcs")
        arcs = self.advance_authority_arcs(now)
        if t:
            for key in ("accepted", "released", "completed"):
                items = arcs.get(key, [])
                for item in (items if isinstance(items, list) else []):
                    if isinstance(item, dict):
                        sid = item.get("sequence_id", "?")[:16]
                    else:
                        sid = str(item)[:16]
                    t.result("arc %s: %s" % (key, sid))

        if t:
            t.sub("settle_assignments (demos + completion)")
        settled = self.settle_assignments(now)
        if t:
            for s in settled:
                qual = s.get("qualification", "?")
                t.result("settled %s -> %s (%s)" % (
                    s.get("assignment_id", "?")[:16],
                    s.get("outcome", "?"), qual))

        return {"allocated": allocated + resumed,
                "adopted": [a for a in adopted if a["action"] == "adopted"],
                "supervised": supervised,
                "collected": collected, "verified": verified, "arcs": arcs,
                "settled": settled, "mail": pumped}


__all__ = ["Taskforce", "MEMBER_STATES"]
