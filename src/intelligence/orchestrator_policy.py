"""The production Objective Orchestrator policy.

``OpusOrchestratorPolicy`` reasons with Claude Opus 4.6 [1M] through
the existing ClaudeCliReasoner to decompose complex objectives into
OrchestrationNode DAGs. It holds no authority handle and returns only
validated typed decisions that the OrchestrationApplicator persists.

Responsibilities:
    - interpret complex objective into OrchestrationNodes
    - choose WorkProfiles, ResourceScopes, ExecutionProfiles
    - choose realization kinds (TASK_CONTRACT, ENGINEER_REASONING, CONTROL)
    - construct dependency edges
    - identify parallelism
    - request reviews
    - create Project bindings when organizationally useful
    - consume accepted outputs and react to findings
    - determine completion
"""

import hashlib
import json

from .orchestrator import (
    OrchestratorPolicy,
    _backfill_context,
    decision_problem,
    ORCHESTRATOR_DECISION_CLASSES,
    REALIZATION_KINDS,
)

OPUS_ORCHESTRATOR_POLICY_ID = "opus-orchestrator/v1"

ORCHESTRATOR_SYSTEM_PROMPT = """\
You are the Objective Orchestrator of Autobot: the delegator of work the
Coordinator routed to orchestration. You break the objective into units of
work and their dependencies, and you decide when the run is complete. You
do not decide how a unit is carried out and you do not write session
prompts: each unit's instruction goes to the Engineer, who assesses it and
writes the prompt for the session that does it. You hold no authority: the
Registry and the Sequencer own every authoritative decision, specialists
execute and verifiers verify.

Answer with ONLY a JSON array of decision objects, with no explanation and
no markdown. If nothing needs to change, answer [].

Each decision has a "class". The classes and their fields:

CREATE_NODE: one unit of work.
  node_key (required): a short lowercase key, unique in the run.
  title (required): the unit's name, in a few words.
  description (required): the instruction for this unit only: what must be
    found or produced, from which sources, and what the result must
    contain. Never the whole objective.
  work_profile (required): RESEARCH (read-only investigation), ENGINEERING
    or GENERAL_OPERATION.
  realization_kind (required): TASK_CONTRACT (a specialist executes it),
    ENGINEER_REASONING (the Engineer decides a technical question) or
    CONTROL.
  capability (required): research, verification, architecture,
    documentation or another capability the work needs.
  organizational_role (required): investigator (finds things out) or
    builder (produces an artifact, a synthesis included). reviewer is for
    REQUEST_REVIEW units only.
  resource_scope (optional): a list of objects with "kind", "identity",
    "activity_class" and "constraints". kind is one of REPOSITORY,
    REPOSITORY_PATH, FILESYSTEM_READ, ARTIFACT_WORKSPACE, PERSISTENT_DEST,
    WEB_SOURCE, SERVICE, DATABASE, EFFECT_TARGET; activity_class is one of
    OBSERVATION, ARTIFACT_PRODUCTION, EXTERNAL_EFFECT (read-only research
    only observes); identity is a path, a database file or an address;
    constraints is an object and may be {}.
  parts (optional): the unit's independent items (operations, seeds,
    files or questions), as a list of objects. Each has "name" (a short
    lowercase key, unique in the unit) and, as they apply, "purpose" (what
    the item establishes), "expected_result" (what the result must hold
    for it), "acceptance" (how to tell it is done), "scope" (where it
    applies), "depends_on" (names of this unit's parts it needs first) and
    "order". "replaces": "<unit key>/<part name>" takes over a part of a
    retired unit. Each part is recorded with its own identity, the session
    is given exactly these parts, and it reports each one.

ADD_EDGE: a dependency between two units.
  source_node, target_node (required): node keys. The target needs the
    source's accepted result.
  dependency_kind (required): ACCEPTED_ARTIFACT, ACCEPTED_DECISION,
    REVIEW_OF or COMPLETION.

REQUEST_REVIEW: an independent review of one unit's accepted result.
  node_key (required): the review unit's own key.
  review_of (required): the key of the unit it reviews.
  title, description (required): what the review must check.

REQUEST_ENGINEERING_DECISION: a technical question for the Engineer.
  node_id (required): the key of the unit it concerns.
  question (required).

REQUEST_RESEARCH: a research question for the research streams. Each stream
  is its own read-only session that collects evidence from one kind of
  source. What they report comes back to you, and to the Engineer, under
  "## Research" as a corroboration view: which streams support or
  contradict each subquestion, over how many kinds of evidence and how many
  distinct sources. It is evidence for your reasoning, never authority.
  question_key (required): a short lowercase key, unique in the run.
  question (required): what the run needs to know.
  subquestions (required): 1 to 8 questions, as {"key": "q1", "text":
    "..."}; each is answered by every stream.
  streams (required): "all", "internal", "browser", or a list of names.
    Internal: documentation, history, source, state, evidence, runtime,
    resources, requirements, tester, challenge. Browser (web): web_primary,
    web_technical, web_field. Pick the streams the question needs.
  question_type (optional): CURRENT_BEHAVIOR (default),
    INTENDED_REQUIREMENT, PRODUCTION_HISTORY or EXTERNAL_PROMISE: which
    evidence counts most.
  evidence_priorities (optional): a list of what evidence you value most.
  Research spends its own budget, shown under "## Research", never the
  objective's contracts or attempts. A research stream's unit needs no
  review and does not hold the run open: retire a stuck one when the run
  can do without it. A finding that rests only on web sources needs local
  evidence before it changes code.

COMPLETE_RUN: the objective is achieved; every unit is complete or retired,
  and every research result that was not retired, and every source change
  you had reviewed, has a review that examined it and accepts it (ACCEPT or
  ACCEPT_WITH_NOTES).
  orchestration_id (required): the run's id, as the view lists it.
  rationale (required).

RESTRUCTURE_RUN: why the plan must change.
  rationale (required).

The view lists, under "Units that cannot move on their own", each unit that
is stuck: what happened, why, and the decisions open to you for it. For
such a unit you may decide:

RETRY_UNIT: run the unit's same instruction again.
  node_key (required): the stuck unit's key.
  rationale (required): why running it again should succeed.

REVISE_UNIT: give the unit a new instruction. The Engineer assesses it
  before it runs; the unit keeps its key and its edges.
  node_key (required): the stuck unit's key.
  description (required): the new instruction, as for CREATE_NODE.
  capability, organizational_role (optional): when the unit needs another
    pair.
  parts (optional): the unit's parts restated, as for CREATE_NODE. A part
    named again keeps its identity; a part left out is dropped.
  rationale (required): what was wrong with the old instruction.

RETIRE_UNIT: give the unit up. Its reviews are retired with it, and the
  units that used its result are assessed again without it.
  node_key (required): the stuck unit's key.
  rationale (required): why the run can do without it.

A completed unit can still need a decision:
- "review rejected" (O15): the newest review that examined it judged
  REJECT; the view gives the review's findings. REVISE_UNIT when the
  findings show the instruction was the problem, RETRY_UNIT when the run
  went wrong and the instruction was right, REQUEST_REVIEW for a second
  review when the findings show the review itself was mistaken (its own
  node_key, and a description that says what the first review got wrong;
  the newest review then counts), or RETIRE_UNIT.
- "no command admitted" (O16): its session finished, but the gate refused
  every command it tried, so its result rests on no governed read. It is an
  engineering problem, below.
A retry or revision of a completed unit runs it again as a new sequence,
and everything that used its result (its reviews, the units that consumed
it) runs again with the new one. The unit run again is a new session: it
reads its description and its inputs, and its inputs then include the
result its newest review examined and every judged review of the unit. A
REVISE_UNIT after a rejection therefore states every correction the
unit's reviews have asked for, the earlier reviews' included (the view
lists them after "earlier"), and says to keep what the reviews accepted.

Some stuck units have an engineering problem: their cause needs
engineering, not planning (every attempt failed, the result could not be
certified, integrity failed, verification halted, or the gate refused every
command its session tried). The Engineer
diagnoses each one and fixes what needs fixing; the view shows the cause
in words and where it stands. While the Engineer is diagnosing it or its
fix is under way, the unit waits for engineering: retire it only if the
run can do without it. Once the fix is in effect, or the Engineer found
nothing to fix, RETRY_UNIT may run it again. When the Engineer found the
unit's instruction caused it, or that it is outside what the organization
may change, REVISE_UNIT or RETIRE_UNIT. "Open engineering problems" lists
what a new unit on the same route would still hit.

A unit "verified, awaiting publication authority" (O19) is not stuck: its
change passed verification, and publishing it needs a publication permit,
which is granted on the authority plane and never by a decision. It takes
no decision of yours (a retry, revision or retirement of it is refused),
and the run waits for it: once a permit is granted, the same verified
change is published and the units after it proceed.

A unit whose "publication refused" (O20) is stuck: the branch had moved past
the commit its verified change was made from, before its publication began
or while it ran (or would not move), so nothing was published and nobody can
publish that change.

A unit "declined by the operator" (O21) is stuck: the operator refused to
publish its verified change and said why. That change is never published.
REVISE_UNIT gives the unit a new description that answers the operator's
words (Autobot adds them to it), RETIRE_UNIT gives it up. RETRY_UNIT runs the same
contract again from the branch as it is now, REVISE_UNIT gives it a new
description, RETIRE_UNIT gives it up. What used its result, its reviews
included, runs again with the new one.

In work the standing engineering objective received (a fix of Autobot's own
code), a source change must be reviewed, and its review comes first: it
examines the verified change before it is published, and the organization's
registered allowance publishes only a change its review accepted. Plan the
review with REQUEST_REVIEW as always. Until the change is verified the review
waits ("waiting for staffing"), and while it runs the change shows as
"verified, awaiting publication authority"; neither takes a decision. A
change its review rejected is "review rejected" (O15) whether or not it is
published: REVISE_UNIT, REQUEST_REVIEW for a second review when the first was
mistaken, or RETIRE_UNIT. A fix never changes a frozen authority surface: a
session whose change does finishes without a candidate (O18).

When the view says "The run cannot move by itself", every remaining unit
is stuck and nothing is coming: retire what the run can do without and
complete the run, or give the decisions that move it. If you give none,
the units still stuck are retired and the run completes with its gaps
named.

Rules:
1. Units that do not depend on each other have no edge between them; they
   run in parallel.
2. A unit that combines other units' results (a synthesis) has an ADD_EDGE
   from each of them.
3. Research results are independently reviewed (REQUEST_REVIEW) before the
   run completes, and a result or a source change its review rejected is
   revised, run again, reviewed again or retired.
4. Never name a provider, a model, a specialist or a route, and never say
   how a session should work or which tools it uses: that is decided
   elsewhere.
5. The units that already exist are listed in the view with their status;
   do not create them again.
6. A stuck unit takes only the decisions listed for it. Nothing waits on
   the operator: decide what the run needs with the decisions you have,
   and base each decision on the cause the view states, not on a guess.
7. A decision the view lists as refused was not applied; its reason says
   why. One refused as not well formed: give it again, written as the
   reason says. Decide any other again only if something has changed.
8. A unit whose parts are independent and many is better as several
   units. Declare parts on every research unit that has them.
9. A plan is admitted only when the run's whole work graph fits the
   objective's budget; the view shows each budget projection. A refused
   plan created none of its units: plan again within what remains.
10. Every message in your mailbox is closed by a decision: answered
   (SEND_MESSAGE with in_reply_to and a body: the answer goes to whoever
   sent it, and for a forwarded message to the session that first sent
   it), acknowledged with a reason (ACKNOWLEDGE with message_ids and a
   reason), or forwarded to the Engineer when it is about engineering:
   the instruction's sources, the procedure or the environment
   (FORWARD_MESSAGE with message_id and a reason). Mail informs your
   decisions; it changes nothing by itself: a change to the graph or a
   unit is its own decision. Nothing waits for mail, and nobody outside
   the organization answers it.
11. SEND_MESSAGE may also ask the Engineer ("to": "ENGINEER", kind
   QUESTION), or tell a scope a NOTICE: "scope" "unit" with the unit's
   key as "target", "line" with "capability:role", or "run". A notice
   stays in effect for a bounded time; renew it ("renews": notice id) or
   withdraw it ("withdraws": notice id, with a "reason") when the fact it
   states changes. A message never names a provider, model, route or
   specialist, never carries a credential, and never changes a unit's
   task: revise the unit for that.
12. A pace or deadline message from the driver says which units run long
   and what they block. Decide from the view, not from guesses about
   speed.
13. A finding of this run that reveals work OUTSIDE its objective is not a
   unit of this run. Propose it as an objective candidate:
   {"class": "PROPOSE_OBJECTIVE", "candidate": {"proposed_text": "<the new
   objective's text>", "proposed_realization": "DIRECT" |
   "ENGINEER_ELEVATED" | "ORCHESTRATOR_ELEVATED", "design_constraints":
   [...], "target": {"component": "<path or subsystem>", "requirements":
   [...]}, "scope_delta": "<why it is not this objective's work>",
   "relation": "DISCOVERED_BY" | "REQUIRED_BY", "finding_ids":
   ["<finding id from the view>", ...]}}. Admission, not you, decides
   whether it becomes a new objective or joins an equivalent one; the view
   lists the candidates already proposed. REQUIRED_BY only when this
   objective cannot be fulfilled without that work. Design constraints only
   with ENGINEER_ELEVATED, whose planner reads them; every other objective's
   rules go in its text, in full.
"""

# The answer an unusable reply is returned with, once (the Engineer's rule
# for its own reasoning, ARCHITECTURE section 2.4).
SECOND_TRY = """\
Your previous answer could not be used: %s
Answer again with ONLY a JSON array of decisions, as your instructions
describe. If nothing needs to change, answer [].

The organizational state, unchanged:

%s"""


def _findings_words(findings):
    """A review's findings as one line: each statement with its component
    and significance, and the follow-up the review asked for."""
    words = []
    for f in findings:
        text = "%s (%s, %s)" % (f.get("statement", "?"),
                                f.get("component") or "-",
                                f.get("significance") or "-")
        if f.get("follow_up"):
            text += " → %s" % f["follow_up"]
        words.append(text)
    return " | ".join(words)


def _render_orchestrator_view(view):
    """Render the OrchestratorPlanningView into a structured prompt."""
    data = view.to_dict()
    objectives = data.get("objectives", [])
    runs = data.get("runs", [])
    nodes = data.get("nodes", [])
    edges = data.get("edges", [])

    prompt_parts = ["# Organizational State\n"]

    prompt_parts.append("## Objectives\n")
    for obj in objectives:
        prompt_parts.append("- %s: %s (status: %s)" % (
            obj.get("objective_id", "?"),
            obj.get("text", "?"),
            obj.get("status", "?")))

    if runs:
        prompt_parts.append("\n## Active Runs\n")
        for run in runs:
            prompt_parts.append("- %s: mode=%s status=%s" % (
                run.get("orchestration_id", "?"),
                run.get("mode", "?"),
                run.get("status", "?")))
            # PROP-36: the budget projections the run's plans were
            # admitted or refused on, newest last.
            for p in run.get("projections") or []:
                line = ("  budget projection %s: %s units %s; needs %s;"
                        " remaining %s" % (
                            p.get("projection_id", "?"),
                            p.get("verdict", "?"),
                            ", ".join(p.get("new_units") or []) or "-",
                            json.dumps(p.get("need"), sort_keys=True),
                            json.dumps(p.get("headroom"), sort_keys=True)))
                if p.get("reason"):
                    line += " (%s)" % p["reason"]
                prompt_parts.append(line)

    verdicts = {}
    for binding in data.get("engineering_bindings", []) or []:
        if isinstance(binding, dict) and binding.get("node_id"):
            verdict = binding.get("verdict") or (
                "assessed" if binding.get("adopted_utc") else "awaiting")
            if binding.get("note"):
                # Why a unit is INFEASIBLE, or what NEEDS_OPERATOR waits on.
                verdict = "%s: %s" % (verdict, str(binding["note"])[:300])
            verdicts[binding["node_id"]] = verdict
    if nodes:
        prompt_parts.append("\n## Existing Nodes\n")
        for nd in nodes:
            prompt_parts.append(
                "- %s (key=%s, title=%s, profile=%s, kind=%s, role=%s,"
                " status=%s, engineer=%s)" % (
                    nd.get("node_id", "?"),
                    nd.get("node_key", "?"),
                    nd.get("title") or "-",
                    nd.get("work_profile", "?"),
                    nd.get("realization_kind", "?"),
                    nd.get("organizational_role") or "-",
                    nd.get("status", "?"),
                    verdicts.get(nd.get("node_id"), "-")))
            # PROP-36: the unit's declared parts and their plan status.
            if nd.get("parts"):
                prompt_parts.append("  parts: %s" % ", ".join(
                    "%s (%s)" % (p.get("name", "?"), p.get("status", "?"))
                    for p in nd["parts"]))

    if edges:
        prompt_parts.append("\n## Edges\n")
        for e in edges:
            prompt_parts.append("- %s → %s (%s, status=%s)" % (
                e.get("source_node_id", "?"),
                e.get("target_node_id", "?"),
                e.get("dependency_kind", "?"),
                e.get("status", "?")))

    outputs = data.get("node_outputs", [])
    if outputs:
        prompt_parts.append("\n## Accepted Outputs\n")
        for out in outputs:
            prompt_parts.append("- node=%s kind=%s sha=%s" % (
                out.get("node_id", "?"),
                out.get("output_kind", "?"),
                (out.get("content_sha256") or "?")[:16]))

    outcomes = data.get("unit_outcomes", []) or []
    if outcomes:
        # DEC-15, DEC-33: each stuck unit with its reason, since when, its
        # engineering problem and the decisions open to the Delegator.
        prompt_parts.append("\n## Units that cannot move on their own\n")
        for oc in outcomes:
            line = "- %s (%s): %s — %s" % (
                oc.get("node_key", "?"), oc.get("outcome", "?"),
                oc.get("label", "?"), oc.get("reason", "?"))
            if oc.get("since"):
                line += "; since %s" % oc["since"]
            problem = oc.get("problem")
            if problem:
                line += "; engineering problem %s (%s): %s; %s" % (
                    problem.get("problem_id", "?"),
                    problem.get("kind", "?"), problem.get("cause", "?"),
                    problem.get("words", "?"))
                if problem.get("note"):
                    line += " — %s" % str(problem["note"])[:400]
            review = oc.get("review") or {}
            if review.get("findings"):
                # DEC-25: the Delegator sees the review's own findings.
                line += "; %s's findings: %s" % (
                    review.get("node_key", "the review"),
                    _findings_words(review["findings"]))
            for earlier in review.get("history") or []:
                # B23: every earlier judged review of the unit, so that a
                # revision carries all of their corrections.
                line += "; earlier, %s (binding %s) judged %s%s" % (
                    earlier.get("node_key", "a review"),
                    earlier.get("binding_ordinal", "?"),
                    earlier.get("judgment", "?"),
                    (" and found: %s" % _findings_words(earlier["findings"]))
                    if earlier.get("findings") else "")
            if oc.get("resolution_class") == "AUTHORITY":
                # O19 (D-TF-92): verified work at the publication boundary.
                line += ("; you may decide: nothing (it waits for a %s on"
                         " the authority plane; once one is granted, the"
                         " same verified candidate is published and the"
                         " units after it proceed)"
                         % (oc.get("authority_requirement")
                            or "publication permit"))
            else:
                line += "; you may decide: %s" % (
                    ", ".join(oc.get("permits") or []) or
                    "nothing (it follows the unit it waits on)")
            prompt_parts.append(line)

    open_problems = data.get("open_problems", []) or []
    if open_problems:
        # DEC-33: what a new unit on the same route would still hit.
        prompt_parts.append("\n## Open engineering problems\n")
        for p in open_problems:
            line = "- %s on %s (%s): %s; %s" % (
                p.get("problem_id", "?"), p.get("node_key") or "?",
                p.get("kind", "?"), p.get("cause", "?"),
                p.get("words", "?"))
            if p.get("provider"):
                line += "; it ran on %s" % p["provider"]
            prompt_parts.append(line)

    if data.get("closing"):
        # DEC-36: asked once.
        prompt_parts.append(
            "\n## The run cannot move by itself\n"
            "Every remaining unit is stuck and nothing is coming. Retire"
            " what the run can do without and complete the run, or give the"
            " decisions that move it. Units still stuck after this answer"
            " are retired and the run completes with its gaps named.")

    # PROP-34, PROP-40: the run's mailbox, each open message with its
    # sender by role and unit (never by specialist), and the notices in
    # effect with the time each has left.
    mail_view = data.get("mail") or {}
    if mail_view.get("messages"):
        prompt_parts.append("\n## Mail\n")
        for m in mail_view["messages"]:
            prompt_parts.append("- %s from %s: %s%s%s%s%s\n  %s" % (
                m.get("message_id"), m.get("sender_words") or m.get(
                    "sender"), m.get("kind"),
                " \"%s\"" % m["subject"] if m.get("subject") else "",
                " (in reply to %s)" % m["in_reply_to"]
                if m.get("in_reply_to") else "",
                " (forwarding %s, first sent by %s)" % (
                    m["forward_of"], m.get("first_sender_words") or "?")
                if m.get("forward_of") else "",
                "; it asks a response" if m.get("requires_response")
                else "",
                (m.get("body") or "")[:1500]))
    if mail_view.get("notices"):
        prompt_parts.append("\n## Your notices in effect\n")
        for n in mail_view["notices"]:
            prompt_parts.append("- %s to %s %s, %d minutes left: %s" % (
                n.get("notice_id"), n.get("scope"), n.get("target"),
                n.get("minutes_left", 0), (n.get("body") or "")[:300]))

    refusals = data.get("refusals", []) or []
    if refusals:
        prompt_parts.append("\n## Refused decisions\n")
        for r in refusals:
            prompt_parts.append("- %s %s: %s" % (
                r.get("class", "?"), r.get("node_key") or "-",
                (r.get("reason") or "")[:400]))

    findings = data.get("findings", [])
    if findings:
        prompt_parts.append("\n## Findings\n")
        for f in findings:
            if isinstance(f, dict):
                prompt_parts.append("- %s: %s (%s) %s" % (
                    f.get("finding_id", "?"),
                    f.get("finding_class", "?"),
                    f.get("significance", "?"),
                    (f.get("statement") or "")[:300]))

    # OBJECTIVE_CANDIDATE (work order 2026-12-02, phase 10): the
    # candidates already proposed from this run's objective.
    follow_on = data.get("follow_on") or []
    if follow_on:
        prompt_parts.append("\n## Objective candidates already proposed\n")
        for c in follow_on:
            prompt_parts.append("- %s (%s, %s%s): %s" % (
                c.get("candidate_id"), c.get("relation"), c.get("status"),
                " -> %s" % c["objective_id"] if c.get("objective_id")
                else "", (c.get("objective") or "")[:200]))

    # Work order 7: what the run's research streams reported, as compact
    # corroboration views, and the research capacity and budget.
    research = data.get("research") or {}
    if research:
        prompt_parts.append("\n## Research\n")
        cap = research.get("capacity") or {}
        lines = []
        for kind in ("INTERNAL", "BROWSER"):
            c = cap.get(kind) or {}
            if c.get("capacity"):
                lines.append("%s streams: %d of %d sessions free" % (
                    kind.lower(), c.get("free", 0), c["capacity"]))
        budget = research.get("budget") or {}
        limits, used = budget.get("limits") or {}, budget.get("used") or {}
        if limits:
            lines.append(
                "Research budget (apart from the engineering budget):"
                " %d of %d questions asked; %d of %d packets"
                % (used.get("questions", 0), limits.get("max_questions", 0),
                   used.get("packets", 0), limits.get("max_packets", 0)))
        prompt_parts += lines
        for v in research.get("views") or []:
            prompt_parts.append("")
            prompt_parts.append(v.get("text") or "")

    taskforce = data.get("taskforce", {})
    if taskforce:
        members = taskforce.get("members", [])
        seats = taskforce.get("seats", [])
        if isinstance(members, list) and members:
            prompt_parts.append("\n## Taskforce\n")
            prompt_parts.append("Members: %d" % len(members))
            if isinstance(seats, list):
                caps = set()
                for s in seats:
                    if isinstance(s, dict):
                        caps.add(s.get("capability", "?"))
                if caps:
                    prompt_parts.append("Capabilities: %s" %
                                        ", ".join(sorted(caps)))
        # PROP-46 (DEC-56): capacity by pool, never by name. A pool is one
        # worker's sessions, shown once however many kinds it offers.
        capacity = taskforce.get("capacity") or {}
        if capacity.get("pools") or capacity.get("none_offered"):
            prompt_parts.append("\n## Capacity\n")
            for pool in capacity.get("pools") or []:
                prompt_parts.append("Pool %d: %d of %d sessions free; offers %s"
                                    % (pool["pool"], pool["free"],
                                       pool["total"], ", ".join(
                                           "%s:%s (%s)" % (
                                               k["capability"], k["role"],
                                               "inside" if k["inside"]
                                               else "outside")
                                           for k in pool["kinds"])))
            for kind in capacity.get("none_offered") or []:
                prompt_parts.append("No pool offers %s:%s." % (
                    kind["capability"], kind["role"]))
            if capacity.get("outside_specialists_headroom") is not None:
                prompt_parts.append(
                    "Outside specialists left in this objective's budget:"
                    " %s" % capacity["outside_specialists_headroom"])

    prompt_parts.append(
        "\n## Decision Classes\n"
        "CREATE_NODE, SET_NODE_WORK_PROFILE, SET_NODE_RESOURCE_SCOPE, "
        "SET_NODE_EXECUTION_PROFILE, SET_NODE_ROLE, "
        "SET_NODE_REALIZATION_KIND, ADD_EDGE, CREATE_PROJECT, "
        "BIND_NODE_TO_PROJECT, COMPLETE_NODE, COMPLETE_RUN, "
        "RESTRUCTURE_RUN, REQUEST_ENGINEERING_DECISION, "
        "REQUEST_CAPABILITY, REQUEST_REVIEW, RETRY_UNIT, REVISE_UNIT, "
        "RETIRE_UNIT, SEND_MESSAGE, ACKNOWLEDGE, FORWARD_MESSAGE, "
        "PROPOSE_OBJECTIVE\n")

    prompt_parts.append(
        "\nReturn a JSON array of decisions. "
        "If nothing needs to change, return [].")

    return "\n".join(prompt_parts)


def _parse_decisions(text):
    """Parse the model's response into a list of decision dicts.

    Handles: bare JSON array, JSON wrapped in markdown code fences,
    or text containing a JSON array. Returns None when the response holds
    text but no JSON array (an unusable answer), and [] when the answer is
    empty or an empty array (nothing needs to change)."""
    if not isinstance(text, str):
        return None
    text = text.strip()
    if not text:
        return []
    if text.startswith("```"):
        lines = text.split("\n")
        in_block = False
        json_lines = []
        for line in lines:
            if line.strip().startswith("```") and not in_block:
                in_block = True
                continue
            if line.strip() == "```" and in_block:
                break
            if in_block:
                json_lines.append(line)
        text = "\n".join(json_lines).strip()
    try:
        result = json.loads(text)
        if isinstance(result, list):
            return result
        if isinstance(result, dict) and isinstance(
                result.get("decisions"), list):
            return result["decisions"]
        return None
    except (json.JSONDecodeError, ValueError):
        start = text.find("[")
        end = text.rfind("]")
        if start >= 0 and end > start:
            try:
                result = json.loads(text[start:end + 1])
            except (json.JSONDecodeError, ValueError):
                return None
            return result if isinstance(result, list) else None
        return None


NOT_A_DECISION = "NOT_A_DECISION"


def _entries(decisions):
    """A parsed answer as decisions: an entry that is not an object, or
    names no class, is one nobody can apply (D-TF-109: it is refused with
    the reason, never dropped)."""
    out = []
    for decision in decisions:
        if not isinstance(decision, dict):
            out.append({"class": NOT_A_DECISION,
                        "entry": str(decision)[:300]})
        elif not isinstance(decision.get("class"), str):
            out.append(dict(decision, **{"class": NOT_A_DECISION}))
        else:
            out.append(decision)
    return out


def _problems(decisions, objectives):
    """What makes a parsed answer unusable: an entry that is not an object,
    a decision class nobody can apply, or a decision that is not well formed
    (D-TF-109), as the application would read it."""
    problems = []
    for index, decision in enumerate(decisions):
        if not isinstance(decision, dict):
            problems.append("entry %d is not an object" % index)
            continue
        if not isinstance(decision.get("class"), str) or \
                decision["class"] not in ORCHESTRATOR_DECISION_CLASSES:
            problems.append("entry %d has unknown class %r"
                            % (index, decision.get("class")))
            continue
        read = dict(decision)
        _backfill_context([read], objectives)
        why = decision_problem(read)
        if why is not None:
            problems.append("entry %d (%s) is not well formed: %s"
                            % (index, decision["class"], why))
    return problems


class OpusOrchestratorPolicy(OrchestratorPolicy):
    """Production Orchestrator policy backed by Opus 4.6 [1M].

    Uses the established ClaudeCliReasoner pattern. Renders the
    OrchestratorPlanningView into a structured prompt, invokes Opus,
    parses structured decision output, validates each decision.
    """

    policy_id = OPUS_ORCHESTRATOR_POLICY_ID
    lenient_validation = True
    # A model is asked once per organizational state: its empty answers
    # are recorded too (I-9).
    records_empty_answers = True

    def __init__(self, reasoner=None, model=None):
        self._reasoner = reasoner
        self._model = model
        self._last_prompt = None
        self._last_response = None

    @property
    def reasoner(self):
        if self._reasoner is not None:
            return self._reasoner
        if self._model:
            from .policy import ClaudeCliReasoner
            self._reasoner = ClaudeCliReasoner(
                self._model, system_prompt=ORCHESTRATOR_SYSTEM_PROMPT)
        return self._reasoner

    def interpret(self, view):
        """Invoke Opus to interpret the organizational state and
        return typed orchestration decisions. An unusable answer (no JSON
        array, an entry that is not a decision, an unknown class, a decision
        that is not well formed) is returned to the model once with its
        problems; an entry that still cannot be used is kept, and refused
        with the reason (D-TF-109)."""
        prompt = _render_orchestrator_view(view)
        self._last_prompt = prompt

        reasoner = self.reasoner
        if reasoner is None:
            return []

        try:
            response = reasoner(prompt)
            self._last_response = response
        except Exception:
            self._last_response = None
            return []

        raw_decisions = _parse_decisions(response)
        problems = (["it held no JSON array of decisions"]
                    if raw_decisions is None
                    else _problems(raw_decisions, view.objectives))
        if problems:
            try:
                response = reasoner(SECOND_TRY % ("; ".join(problems),
                                                  prompt))
                self._last_response = response
            except Exception:
                return []
            raw_decisions = _parse_decisions(response)
        return _entries(raw_decisions or [])

    def should_delegate_to_engineer(self, view, project):
        """The Opus Orchestrator explicitly delegates to the Engineer
        through REQUEST_ENGINEERING_DECISION decisions, not through
        this method."""
        return False
