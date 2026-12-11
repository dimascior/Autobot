"""The Research Fabric (work order 7): parallel evidence collection for the
Engineer and the Orchestrator.

Research observes and reports. Corroboration organizes what it reported.
The Engineer and the Orchestrator reason over it and propose. The Verifier,
the authority objects and the Sequencer stay the only authority: nothing in
this module admits, authorizes, publishes or completes anything.

A research stream is not a parallel system. Each stream of a question is one
ordinary TASK_CONTRACT unit with work profile RESEARCH: one admitted
contract, one sequence, one attempt, one assignment and one session, on the
existing authority path, verified by the existing research verifier (its
claims block). What this module adds is the grouping and the reading:

- **ResearchBudget** (``rb_``): an objective's research envelope, apart from
  its engineering budget (contracts, attempts, outside specialists, repairs,
  retention decisions never count research units).
- **ResearchQuestion** (``rq_``): one question, its subquestions and the
  streams it fans out to. Its identity is a digest of the objective, the run,
  the normalized question, the subquestions and the streams, so the same
  intent re-derived after a restart converges on the same question.
- **Research unit**: the stream's unit of one question (node, stream).
- **ResearchCatalog** (``rc_``), **ResearchSnapshot** (``snap_``) and
  **SessionContextProfile** (``cp_``): what a stream session is told exists,
  where, and how to query it, so it starts working at once.
- **ReviewPacket** (``rp_``): one session's structured report: responses per
  subquestion (position, claim, claim kind, confidence, evidence), evidence
  references, contradictions, unknowns and follow-up queries. Its evidence is
  grounded here, deterministically.
- **CorroborationView** (``cv_``): a deterministic reading of a question's
  packets: per subquestion, which streams support, contradict or cannot
  tell, over how many distinct evidence surfaces and source objects, of what
  quality, and how fresh. Agreement strengthens context; it never creates
  authority.
- **ResearchConsumption** (``ru_``): the record that a reasoning call of the
  Engineer or the Orchestrator was shown a view.

All rows are append-only (INSERT OR IGNORE by identity): a replay derives the
same identities and writes nothing new.
"""

import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys

RULE = "research-fabric/v1"
PACKET_CONTRACT_ID = "research-packet/v1"
VIEW_RULE = "corroboration-view/v1"
PROFILE_VERSION = 1

CAPABILITY = "research"
INTERNAL = "INTERNAL"
BROWSER = "BROWSER"
FULL = "FULL"
REDUCED = "REDUCED"

# Evidence surfaces a packet's references name.
SOURCE = "SOURCE"
GIT = "GIT"
DATABASE = "DATABASE"
VERIFICATION = "VERIFICATION"
RUNTIME = "RUNTIME"
DOCUMENT = "DOCUMENT"
TEST = "TEST"
WEB = "WEB"
SURFACES = (SOURCE, GIT, DATABASE, VERIFICATION, RUNTIME, DOCUMENT, TEST,
            WEB)

SUPPORTS = "SUPPORTS"
CONTRADICTS = "CONTRADICTS"
INCONCLUSIVE = "INCONCLUSIVE"
NOT_APPLICABLE = "NOT_APPLICABLE"
POSITIONS = (SUPPORTS, CONTRADICTS, INCONCLUSIVE, NOT_APPLICABLE)
CLAIM_KINDS = ("OBSERVED", "DERIVED", "INFERRED", "EXTERNAL")
CONFIDENCE = ("LOW", "MEDIUM", "HIGH")

# Grounding results for one evidence reference.
VALID = "VALID"
MISMATCH = "MISMATCH"
MISSING = "MISSING"
MALFORMED = "MALFORMED"
EXTERNAL = "EXTERNAL"
GROUNDED = (VALID, EXTERNAL)

# Corroboration states.
SINGLE_STREAM = "SINGLE_STREAM"
CORROBORATED = "CORROBORATED"
MULTI_SURFACE_CORROBORATED = "MULTI_SURFACE_CORROBORATED"
CONTESTED = "CONTESTED"
INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
STATES = (MULTI_SURFACE_CORROBORATED, CORROBORATED, SINGLE_STREAM,
          CONTESTED, INSUFFICIENT_EVIDENCE)

# Question types decide the evidence-quality order (work order 7, phase 11).
CURRENT_BEHAVIOR = "CURRENT_BEHAVIOR"
INTENDED_REQUIREMENT = "INTENDED_REQUIREMENT"
PRODUCTION_HISTORY = "PRODUCTION_HISTORY"
EXTERNAL_PROMISE = "EXTERNAL_PROMISE"
QUESTION_TYPES = (CURRENT_BEHAVIOR, INTENDED_REQUIREMENT, PRODUCTION_HISTORY,
                  EXTERNAL_PROMISE)

# Quality classes, best first in the default order.
Q_TEST = "REPRODUCIBLE_TEST"
Q_DATABASE = "DURABLE_STATE"
Q_SOURCE = "CURRENT_SOURCE"
Q_PRODUCTION = "SEALED_PRODUCTION"
Q_GIT = "GIT_HISTORY"
Q_REQUIREMENT = "REQUIREMENT_SPECIFICATION"
Q_DOCUMENT = "SECONDARY_DOCUMENTATION"
Q_WEB_PRIMARY = "EXTERNAL_PRIMARY"
Q_WEB_SECONDARY = "EXTERNAL_SECONDARY"
Q_WEB_FIELD = "COMMUNITY_FIELD"
QUALITY_ORDER = {
    CURRENT_BEHAVIOR: (Q_TEST, Q_DATABASE, Q_SOURCE, Q_PRODUCTION, Q_GIT,
                       Q_REQUIREMENT, Q_DOCUMENT, Q_WEB_PRIMARY,
                       Q_WEB_SECONDARY, Q_WEB_FIELD),
    INTENDED_REQUIREMENT: (Q_REQUIREMENT, Q_DOCUMENT, Q_PRODUCTION, Q_GIT,
                           Q_SOURCE, Q_TEST, Q_DATABASE, Q_WEB_PRIMARY,
                           Q_WEB_SECONDARY, Q_WEB_FIELD),
    PRODUCTION_HISTORY: (Q_DATABASE, Q_PRODUCTION, Q_TEST, Q_GIT, Q_SOURCE,
                         Q_REQUIREMENT, Q_DOCUMENT, Q_WEB_PRIMARY,
                         Q_WEB_SECONDARY, Q_WEB_FIELD),
    EXTERNAL_PROMISE: (Q_WEB_PRIMARY, Q_TEST, Q_SOURCE, Q_WEB_SECONDARY,
                       Q_DOCUMENT, Q_WEB_FIELD, Q_DATABASE, Q_PRODUCTION,
                       Q_GIT, Q_REQUIREMENT),
}
WEB_CATEGORIES = {"primary": Q_WEB_PRIMARY, "secondary": Q_WEB_SECONDARY,
                  "field": Q_WEB_FIELD}
# Mutable external sources are refreshed after this many days.
WEB_FRESH_DAYS = 30

# The default research envelope: one full fan-out (10 internal and 3 browser
# streams) with a retry each, for three questions.
DEFAULT_BUDGET = {"max_questions": 3, "max_internal_streams": 10,
                  "max_browser_streams": 3, "max_packets": 39,
                  "max_refreshes": 1, "max_research_attempts": 2}

PACKET_BEGIN = "AUTOBOT_RESEARCH_PACKET_BEGIN"
PACKET_END = "AUTOBOT_RESEARCH_PACKET_END"
CLAIMS_BEGIN = "AUTOBOT_CLAIMS_BEGIN"
CLAIMS_END = "AUTOBOT_CLAIMS_END"

CONTEXT_FILE = "CONTEXT.md"
RECIPES_FILE = "research_query.py"


def _stream(name, role, kind, theme, surfaces, method, emphasis,
            priority, framing=FULL, category=None):
    return {"stream_id": "rs-" + name, "name": name, "kind": kind,
            "capability": CAPABILITY, "role": role, "theme": theme,
            "surfaces": list(surfaces), "method": list(method),
            "emphasis": emphasis, "evidence_priority": list(priority),
            "framing": framing, "web_category": category}


# The thirteen streams (work order 7, phases 3 and 4). Each is staffed by
# its own specialist, the only one offering research:<role>.
STREAMS = (
    _stream("documentation", "librarian", INTERNAL,
            "Documentation retrieval (the librarian)",
            (DOCUMENT, VERIFICATION),
            ["locate the written material relevant to the question",
             "rank it by relevance", "return exact paths and sections",
             "name the related requirement rows and corrections",
             "name conflicts between documents"],
            "artifact pointers: exact paths, sections and line ranges",
            [Q_REQUIREMENT, Q_DOCUMENT, Q_PRODUCTION]),
    _stream("history", "historian", INTERNAL,
            "Git and history retrieval (the historian)", (GIT, SOURCE),
            ["identify where the behavior came from",
             "find the commit that introduced it and its parent",
             "find what came before it and later corrections",
             "return the chronology with exact commits"],
            "commit, parent, paths, hunks, PR relationship, chronology",
            [Q_GIT, Q_SOURCE]),
    _stream("source", "source_tracer", INTERNAL,
            "Current source tracing", (SOURCE, TEST),
            ["locate the implementation", "follow the call and data path",
             "identify state transitions and object identities",
             "say who creates, consumes and changes each object"],
            "source references at the running code's commit",
            [Q_SOURCE, Q_TEST]),
    _stream("state", "state_reviewer", INTERNAL,
            "Durable state review", (DATABASE, RUNTIME),
            ["run the read-only query recipes on the research snapshot",
             "identify the rows", "reconstruct their relationships",
             "report exact ids, timestamps and states"],
            "rows of the frozen snapshot: table, key, field and value",
            [Q_DATABASE]),
    _stream("evidence", "evidence_reviewer", INTERNAL,
            "Evidence-package review", (VERIFICATION, DOCUMENT),
            ["locate the existing proof of the claim",
             "identify the package, its manifest and the exact documents",
             "classify the proof: implementation, test or production",
             "say what remains unproven in production"],
            "packages, manifests and the documents inside them",
            [Q_PRODUCTION, Q_TEST]),
    _stream("runtime", "runtime_reconstructor", INTERNAL,
            "Runtime and session reconstruction", (RUNTIME, DATABASE),
            ["reconstruct the chronology of the event or failure",
             "identify the assignment, the session and its commands",
             "identify mail, findings and the transitions in order"],
            "what actually happened during the run, in order",
            [Q_DATABASE, Q_PRODUCTION]),
    _stream("resources", "resource_mapper", INTERNAL,
            "Cross-repository and local resources", (SOURCE, DOCUMENT),
            ["identify the relevant repositories and resources",
             "inspect their documented interfaces",
             "identify existing capabilities and ownership boundaries",
             "identify reusable mechanisms"],
            "a current map of resources and their interfaces",
            [Q_SOURCE, Q_DOCUMENT]),
    _stream("requirements", "requirements_reconciler", INTERNAL,
            "Requirement and correction reconciliation",
            (DOCUMENT, VERIFICATION),
            ["identify the requirement rows the question touches",
             "identify related corrections",
             "compare the wording with the implementation and with the"
             " production evidence",
             "name the observations still required"],
            "requirement ids, correction ids, status, supporting and"
            " remaining evidence",
            [Q_REQUIREMENT, Q_PRODUCTION]),
    _stream("tester", "tester", INTERNAL,
            "Tester and regression", (TEST, SOURCE),
            ["locate the existing tests of the claim",
             "say which test proves it and which would expose its defect",
             "classify failures against the known-failure set",
             "name missing checks and the planted faults that exercise it"],
            "test files, test names, regression logs and known failures",
            [Q_TEST, Q_SOURCE]),
    _stream("challenge", "challenger", INTERNAL,
            "Independent challenge", (SOURCE, DATABASE, DOCUMENT, TEST),
            ["identify the leading interpretation",
             "search for evidence that would falsify it",
             "inspect alternative explanations and counterexamples",
             "name assumptions other streams share"],
            "contradictions and unresolved alternatives",
            [Q_TEST, Q_SOURCE, Q_DATABASE], framing=REDUCED),
    _stream("web_primary", "browser_primary", BROWSER,
            "Browser A: primary and upstream sources", (WEB,),
            ["search official documentation, repositories, standards,"
             " specifications, release notes and original papers",
             "quote the exact relevant statement with its source, date and"
             " version", "say how it applies here"],
            "source, date, exact statement, authority, applicability,"
            " version", [Q_WEB_PRIMARY], category="primary"),
    _stream("web_technical", "browser_technical", BROWSER,
            "Browser B: broad technical research", (WEB,),
            ["search engineering papers, technical articles, implementation"
             " reports and comparable systems",
             "compare approaches and their tradeoffs"],
            "approaches, tradeoffs, comparisons and citations",
            [Q_WEB_SECONDARY], category="secondary"),
    _stream("web_field", "browser_field", BROWSER,
            "Browser C: field and adversarial research", (WEB,),
            ["search issue trackers, bug reports, operator reports and"
             " failure investigations",
             "name real failure patterns and where behavior differs from"
             " documentation"],
            "failure patterns, integration hazards, reproduction clues",
            [Q_WEB_FIELD], category="field"),
)
STREAMS_BY_ID = {s["stream_id"]: s for s in STREAMS}
STREAMS_BY_NAME = {s["name"]: s for s in STREAMS}
STREAMS_BY_ROLE = {s["role"]: s for s in STREAMS}


class ResearchError(ValueError):
    """A research request, packet or reference the fabric cannot hold."""


# ------------------------------------------------------------- identities

def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"))


def digest(value):
    data = value if isinstance(value, bytes) else canonical(value).encode(
        "utf-8")
    return hashlib.sha256(data).hexdigest()


def _norm_text(text):
    return " ".join(str(text or "").split())


def _identity_text(text):
    return _norm_text(text).casefold()


def stream_of(ref):
    """A stream by id, name or role, or None."""
    ref = str(ref or "").strip()
    return STREAMS_BY_ID.get(ref) or STREAMS_BY_NAME.get(ref) \
        or STREAMS_BY_ROLE.get(ref)


def resolve_streams(requested):
    """The stream ids a request names (``all``, ``internal`` and
    ``browser`` included), in catalog order. Raises on an unknown name."""
    if isinstance(requested, str):
        requested = [requested]
    if not isinstance(requested, list) or not requested:
        raise ResearchError("streams must name at least one stream")
    wanted = set()
    for ref in requested:
        ref = str(ref).strip()
        if ref == "all":
            wanted |= {s["stream_id"] for s in STREAMS}
        elif ref == "internal":
            wanted |= {s["stream_id"] for s in STREAMS
                       if s["kind"] == INTERNAL}
        elif ref == "browser":
            wanted |= {s["stream_id"] for s in STREAMS
                       if s["kind"] == BROWSER}
        else:
            stream = stream_of(ref)
            if stream is None:
                raise ResearchError("unknown research stream %r" % ref)
            wanted.add(stream["stream_id"])
    return [s["stream_id"] for s in STREAMS if s["stream_id"] in wanted]


def budget_payload(objective_id, limits=None):
    values = dict(DEFAULT_BUDGET)
    for key, value in (limits or {}).items():
        if key not in DEFAULT_BUDGET:
            raise ResearchError("unknown research budget dimension %r" % key)
        if not (isinstance(value, int) and value >= 0):
            raise ResearchError("research budget %s must be a non-negative"
                                " integer" % key)
        values[key] = value
    return {"kind": "ResearchBudget", "rule": RULE,
            "objective_id": objective_id, "limits": values}


def budget_id_of(payload):
    return "rb_" + digest(payload)[:32]


def validate_request(decision):
    """The canonical form of a REQUEST_RESEARCH decision, or raise."""
    if not isinstance(decision, dict):
        raise ResearchError("a research request is an object")
    key = str(decision.get("question_key") or "").strip()
    if not re.match(r"^[a-z0-9][a-z0-9_-]{0,39}$", key):
        raise ResearchError("question_key is a short lowercase key")
    question = _norm_text(decision.get("question"))
    if not question:
        raise ResearchError("REQUEST_RESEARCH requires the question")
    raw = decision.get("subquestions")
    if not isinstance(raw, list) or not raw:
        raise ResearchError("REQUEST_RESEARCH requires subquestions")
    subs, seen = [], set()
    for n, item in enumerate(raw, 1):
        if isinstance(item, str):
            item = {"key": "q%d" % n, "text": item}
        if not isinstance(item, dict):
            raise ResearchError("a subquestion is text or {key, text}")
        sub_key = str(item.get("key") or "q%d" % n).strip()
        text = _norm_text(item.get("text"))
        if not re.match(r"^[a-z0-9][a-z0-9_-]{0,19}$", sub_key) or not text:
            raise ResearchError("a subquestion needs a short key and text")
        if sub_key in seen:
            raise ResearchError("subquestion %s is named twice" % sub_key)
        seen.add(sub_key)
        subs.append({"key": sub_key, "text": text})
    if len(subs) > 8:
        raise ResearchError("at most 8 subquestions per question")
    streams = resolve_streams(decision.get("streams") or ["all"])
    qtype = str(decision.get("question_type") or CURRENT_BEHAVIOR).strip()
    if qtype not in QUESTION_TYPES:
        raise ResearchError("question_type is one of %s"
                            % ", ".join(QUESTION_TYPES))
    priorities = decision.get("evidence_priorities") or []
    if not isinstance(priorities, list):
        raise ResearchError("evidence_priorities is a list")
    return {"question_key": key, "question": question, "subquestions": subs,
            "streams": streams, "question_type": qtype,
            "evidence_priorities": [_norm_text(p) for p in priorities
                                    if _norm_text(p)]}


def question_payload(objective_id, orchestration_id, request, budget_id):
    return {"kind": "ResearchQuestion", "rule": RULE,
            "objective_id": objective_id,
            "orchestration_id": orchestration_id,
            "question": _identity_text(request["question"]),
            "subquestions": [{"key": s["key"],
                              "text": _identity_text(s["text"])}
                             for s in request["subquestions"]],
            "streams": sorted(request["streams"]),
            "question_type": request["question_type"],
            "budget_id": budget_id}


def question_id_of(payload):
    return "rq_" + digest(payload)[:32]


def subquestion_id(question_id, key):
    return "%s:%s" % (question_id, key)


def unit_key(question_key, stream_id):
    return "%s-%s" % (question_key, STREAMS_BY_ID[stream_id]["name"]
                      .replace("_", "-"))


# ------------------------------------------------------------- storage

DDL = (
    """CREATE TABLE IF NOT EXISTS research_budgets (
        budget_id TEXT PRIMARY KEY,
        objective_id TEXT NOT NULL,
        payload TEXT NOT NULL,
        created_utc TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS research_questions (
        question_id TEXT PRIMARY KEY,
        objective_id TEXT NOT NULL,
        orchestration_id TEXT,
        question_key TEXT NOT NULL,
        budget_id TEXT NOT NULL,
        payload TEXT NOT NULL,
        request TEXT NOT NULL,
        created_by TEXT NOT NULL,
        created_from TEXT,
        created_utc TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS research_units (
        node_id TEXT PRIMARY KEY,
        question_id TEXT NOT NULL,
        stream_id TEXT NOT NULL,
        node_key TEXT NOT NULL,
        created_utc TEXT NOT NULL,
        UNIQUE (question_id, stream_id))""",
    """CREATE TABLE IF NOT EXISTS research_catalogs (
        catalog_id TEXT PRIMARY KEY,
        payload TEXT NOT NULL,
        created_utc TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS research_snapshots (
        snapshot_id TEXT PRIMARY KEY,
        payload TEXT NOT NULL,
        created_utc TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS research_profiles (
        profile_id TEXT PRIMARY KEY,
        stream_id TEXT NOT NULL,
        profile_version INTEGER NOT NULL,
        payload TEXT NOT NULL,
        profile_digest TEXT NOT NULL,
        created_utc TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS research_launches (
        attempt_id TEXT PRIMARY KEY,
        node_id TEXT NOT NULL,
        question_id TEXT NOT NULL,
        stream_id TEXT NOT NULL,
        sequence_id TEXT NOT NULL,
        assignment_id TEXT,
        call_id TEXT,
        profile_id TEXT NOT NULL,
        snapshot_id TEXT,
        catalog_id TEXT,
        staged TEXT NOT NULL,
        launched_utc TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS review_packets (
        packet_id TEXT PRIMARY KEY,
        question_id TEXT NOT NULL,
        stream_id TEXT NOT NULL,
        sequence_id TEXT NOT NULL,
        attempt_id TEXT NOT NULL UNIQUE,
        assignment_id TEXT,
        session_id TEXT,
        profile_id TEXT,
        payload TEXT NOT NULL,
        grounding TEXT NOT NULL,
        telemetry TEXT,
        collected_utc TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS corroboration_views (
        view_id TEXT PRIMARY KEY,
        question_id TEXT NOT NULL,
        packet_ids TEXT NOT NULL,
        payload TEXT NOT NULL,
        view_digest TEXT NOT NULL,
        built_utc TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS research_consumption (
        consumption_id TEXT PRIMARY KEY,
        question_id TEXT NOT NULL,
        view_id TEXT NOT NULL,
        view_digest TEXT NOT NULL,
        packet_ids TEXT NOT NULL,
        consumer TEXT NOT NULL,
        reasoning_record TEXT NOT NULL,
        observed_utc TEXT NOT NULL)""",
    """CREATE INDEX IF NOT EXISTS idx_research_questions_objective
        ON research_questions(objective_id)""",
    """CREATE INDEX IF NOT EXISTS idx_review_packets_question
        ON review_packets(question_id)""",
    """CREATE INDEX IF NOT EXISTS idx_corroboration_views_question
        ON corroboration_views(question_id)""",
)
TABLES = ("research_budgets", "research_questions", "research_units",
          "research_catalogs", "research_snapshots", "research_profiles",
          "research_launches", "review_packets", "corroboration_views",
          "research_consumption")


def ensure(cur):
    for statement in DDL:
        cur.execute(statement)


def _loads(text, default=None):
    if not text:
        return default
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return default


def _rows(plan, query, params=()):
    try:
        return [dict(r) for r in plan.conn.execute(query, params).fetchall()]
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc):
            return []
        raise


def research_sequences(plan):
    """The sequence ids of every research unit: what the engineering budget
    leaves out (work order 7, phase 7). Every binding a research unit has
    had counts, the ones a retry replaced and the one its retirement ended
    included (C39): each of those sequences was a research attempt, and
    reading only the current binding gave them back to the engineering
    budget."""
    out = set()
    for row in _rows(plan, "SELECT node_id FROM research_units"):
        if hasattr(plan, "authority_bindings_for_node"):
            bindings = plan.authority_bindings_for_node(row["node_id"])
        else:
            binding = plan.authority_binding_for_node(row["node_id"]) \
                if hasattr(plan, "authority_binding_for_node") else None
            bindings = [binding] if binding else []
        for binding in bindings:
            if binding and binding.get("sequence_id"):
                out.add(binding["sequence_id"])
    return out


def unit_of_node(plan, node_id):
    rows = _rows(plan, "SELECT * FROM research_units WHERE node_id = ?",
                 (node_id,))
    return rows[0] if rows else None


def unit_of_sequence(plan, sequence_id):
    """The research unit an admitted sequence realizes, or None."""
    if not sequence_id or not hasattr(plan, "authority_binding_for_sequence"):
        return None
    binding = plan.authority_binding_for_sequence(sequence_id)
    if not binding or not binding.get("node_id"):
        return None
    return unit_of_node(plan, binding["node_id"])


def research_node_ids(plan):
    return {r["node_id"] for r in _rows(plan,
                                        "SELECT node_id FROM research_units")}


def question(plan, question_id):
    rows = _rows(plan, "SELECT * FROM research_questions WHERE"
                       " question_id = ?", (question_id,))
    if not rows:
        return None
    row = rows[0]
    row["payload"] = _loads(row["payload"], {})
    row["request"] = _loads(row["request"], {})
    return row


def questions(plan, objective_id=None, orchestration_id=None):
    query = "SELECT * FROM research_questions"
    params = []
    if objective_id:
        query += " WHERE objective_id = ?"
        params.append(objective_id)
    elif orchestration_id:
        query += " WHERE orchestration_id = ?"
        params.append(orchestration_id)
    out = []
    for row in _rows(plan, query + " ORDER BY created_utc, question_id",
                     tuple(params)):
        row["payload"] = _loads(row["payload"], {})
        row["request"] = _loads(row["request"], {})
        out.append(row)
    return out


def units(plan, question_id):
    return _rows(plan, "SELECT * FROM research_units WHERE question_id = ?"
                       " ORDER BY stream_id", (question_id,))


def budget(plan, objective_id):
    """The objective's newest research budget row (its payload), or the
    default envelope unrecorded."""
    rows = _rows(plan, "SELECT * FROM research_budgets WHERE objective_id ="
                       " ? ORDER BY rowid DESC LIMIT 1", (objective_id,))
    if rows:
        payload = _loads(rows[0]["payload"], {})
        return rows[0]["budget_id"], payload
    payload = budget_payload(objective_id)
    return budget_id_of(payload), payload


def set_budget(plan, objective_id, now, **limits):
    payload = budget_payload(objective_id, limits)
    budget_id = budget_id_of(payload)
    with plan.transaction() as cur:
        ensure(cur)
        cur.execute("INSERT OR IGNORE INTO research_budgets (budget_id,"
                    " objective_id, payload, created_utc) VALUES"
                    " (?, ?, ?, ?)",
                    (budget_id, objective_id, canonical(payload), now))
    return budget_id, payload


def budget_usage(plan, objective_id):
    """What the objective's research has spent, derived from durable rows:
    questions, streams fanned out by kind, packets, and research attempts
    (its research units' assignments)."""
    qs = questions(plan, objective_id=objective_id)
    internal = browser = 0
    for q in qs:
        for sid in q["payload"].get("streams") or []:
            if STREAMS_BY_ID.get(sid, {}).get("kind") == BROWSER:
                browser += 1
            else:
                internal += 1
    packets = 0
    attempts = 0
    for q in qs:
        packets += len(_rows(plan, "SELECT packet_id FROM review_packets"
                                   " WHERE question_id = ?",
                             (q["question_id"],)))
        attempts += len(_rows(plan, "SELECT attempt_id FROM"
                                    " research_launches WHERE question_id ="
                                    " ?", (q["question_id"],)))
    return {"questions": len(qs), "internal_streams": internal,
            "browser_streams": browser, "packets": packets,
            "research_attempts": attempts}


def budget_refusal(plan, objective_id, request):
    """None when the request fits the objective's research budget, else
    why not (the engineering budget is never read here)."""
    _bid, payload = budget(plan, objective_id)
    limits = payload["limits"]
    used = budget_usage(plan, objective_id)
    asked_internal = sum(1 for s in request["streams"]
                         if STREAMS_BY_ID[s]["kind"] == INTERNAL)
    asked_browser = len(request["streams"]) - asked_internal
    problems = []
    if used["questions"] + 1 > limits["max_questions"]:
        problems.append("the objective has asked %d of %d research"
                        " questions" % (used["questions"],
                                        limits["max_questions"]))
    if asked_internal > limits["max_internal_streams"]:
        problems.append("%d internal streams asked, %d allowed per question"
                        % (asked_internal, limits["max_internal_streams"]))
    if asked_browser > limits["max_browser_streams"]:
        problems.append("%d browser streams asked, %d allowed per question"
                        % (asked_browser, limits["max_browser_streams"]))
    if used["packets"] + len(request["streams"]) > limits["max_packets"]:
        problems.append("%d packets would exceed the %d allowed"
                        % (used["packets"] + len(request["streams"]),
                           limits["max_packets"]))
    return "; ".join(problems) or None


def research_attempts_left(plan, objective_id, question_id, stream_id):
    """How many more attempts the stream of this question may take."""
    _bid, payload = budget(plan, objective_id)
    used = len(_rows(plan, "SELECT attempt_id FROM research_launches WHERE"
                           " question_id = ? AND stream_id = ?",
                     (question_id, stream_id)))
    return payload["limits"]["max_research_attempts"] - used


def record_question(plan, cur, objective_id, orchestration_id, request,
                    created_by, created_from, now):
    """Record one ResearchQuestion (and the budget it is counted under).
    Returns (question_id, created)."""
    ensure(cur)
    budget_id, payload = budget(plan, objective_id)
    cur.execute("INSERT OR IGNORE INTO research_budgets (budget_id,"
                " objective_id, payload, created_utc) VALUES (?, ?, ?, ?)",
                (budget_id, objective_id, canonical(payload), now))
    qpayload = question_payload(objective_id, orchestration_id, request,
                                budget_id)
    question_id = question_id_of(qpayload)
    cur.execute(
        "INSERT OR IGNORE INTO research_questions (question_id,"
        " objective_id, orchestration_id, question_key, budget_id, payload,"
        " request, created_by, created_from, created_utc) VALUES"
        " (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (question_id, objective_id, orchestration_id,
         request["question_key"], budget_id, canonical(qpayload),
         canonical(request), created_by, created_from, now))
    return question_id, cur.rowcount == 1


def record_unit(cur, node_id, question_id, stream_id, node_key, now):
    ensure(cur)
    cur.execute("INSERT OR IGNORE INTO research_units (node_id, question_id,"
                " stream_id, node_key, created_utc) VALUES (?, ?, ?, ?, ?)",
                (node_id, question_id, stream_id, node_key, now))


def unit_description(question_row, stream_id):
    """The instruction of one stream's unit: the question, its subquestions
    with their ids, and the stream's own method. Deterministic."""
    request = question_row["request"]
    stream = STREAMS_BY_ID[stream_id]
    lines = ["Research question %s (stream %s: %s)." % (
        question_row["question_id"], stream["stream_id"], stream["theme"]),
        "", "Question: %s" % request["question"], "", "Subquestions:"]
    for sub in request["subquestions"]:
        lines.append("- %s: %s" % (subquestion_id(
            question_row["question_id"], sub["key"]), sub["text"]))
    if stream["framing"] == FULL:
        lines += ["", "Your method:"]
        lines += ["- %s" % step for step in stream["method"]]
        lines += ["", "Emphasize %s." % stream["emphasis"]]
    if request.get("evidence_priorities"):
        lines += ["", "Evidence the requester values most: %s." % "; ".join(
            request["evidence_priorities"])]
    lines += ["", "Answer each subquestion your sources speak to in your"
                  " research packet, with a position (SUPPORTS, CONTRADICTS,"
                  " INCONCLUSIVE or NOT_APPLICABLE) and the sources you read"
                  " for it. A subquestion none of your sources speaks to gets"
                  " no answer: name it under unknowns. You observe and"
                  " report: you change nothing."]
    return "\n".join(lines)


EVIDENCE_SHAPES = (
    "- SOURCE, DOCUMENT, TEST: locator {\"commit\": \"<full commit>\","
    " \"path\": \"<repository path>\", \"lines\": \"L<first>-L<last>\"};"
    " quote = the exact text of those lines at that commit.",
    "- GIT: locator {\"commit\": \"<full commit>\", \"parent\": \"<its"
    " parent, optional>\", \"path\": \"<a path it changes, optional>\"};"
    " quote = words of its message (optional).",
    "- DATABASE: locator {\"snapshot_id\": \"<your snapshot>\","
    " \"database\": \"intelligence.db or autobot.db\", \"table\":"
    " \"<table>\", \"key\": {\"<column>\": \"<value>\"}, \"field\":"
    " \"<column>\"}; quote = that field's value.",
    "- RUNTIME: locator {\"snapshot_id\": \"<your snapshot>\", \"kind\":"
    " \"objective|run|node|assignment|finding|sequence|attempt\", \"id\":"
    " \"<its id>\"}.",
    "- VERIFICATION: locator {\"commit\": \"<full commit>\", \"package\":"
    " \".verification/<name>\", \"document\": \"<file in it>\"}; quote = a"
    " line of that document.",
    "- WEB: locator {\"url\", \"title\", \"publisher\", \"published\","
    " \"retrieved_utc\", \"category\": \"primary|secondary|field\","
    " \"version\"}; quote = the exact excerpt you rely on.",
)


def packet_contract(question_row, stream_id):
    """The research packet contract a stream's session is given in its
    frozen prompt: deterministic over the question and the stream, so the
    same question and stream are the same contract."""
    stream = STREAMS_BY_ID[stream_id]
    qid = question_row["question_id"]
    lines = [
        "", "", "--- RESEARCH PACKET CONTRACT (%s) ---" % PACKET_CONTRACT_ID,
        "You are stream %s (%s) of research question %s. You observe and"
        " report; you change nothing, and nothing you report is authority:"
        " the Engineer and the Delegator read it beside other streams'."
        % (stream_id, stream["theme"], qid),
        "Read your context profile first, with one gated command:"
        " .autobot/inputs/%s. It names your database snapshot, your query"
        " recipes (.autobot/inputs/%s) and the running code's commit."
        % (CONTEXT_FILE, RECIPES_FILE),
        "Subquestions (answer each one your sources speak to):"]
    lines += ["- %s: %s" % (subquestion_id(qid, s["key"]), s["text"])
              for s in question_row["request"]["subquestions"]]
    lines += [
        "Put your answers in this claims block in your final response, one"
        " object per answer:",
        CLAIMS_BEGIN,
        '[{"claim_id": "c1", "subquestion_id": "<an id above>",'
        ' "position": "SUPPORTS | CONTRADICTS | INCONCLUSIVE |'
        ' NOT_APPLICABLE", "statement": "<your answer, one or two'
        ' sentences>", "claim_kind": "OBSERVED | DERIVED | INFERRED |'
        ' EXTERNAL", "confidence": "LOW | MEDIUM | HIGH",'
        ' "evidence_refs": ["e1"], "sources": ["<the same references, as'
        ' short text>"]}]',
        CLAIMS_END,
        "Then the evidence your answers rest on, in this block:",
        PACKET_BEGIN,
        '{"evidence": [{"evidence_id": "e1", "surface": "<SOURCE | GIT |'
        ' DATABASE | VERIFICATION | RUNTIME | DOCUMENT | TEST | WEB>",'
        ' "locator": {...}, "quote": "<exact text>", "note": "<optional>"}],'
        ' "contradictions": ["<where sources disagree>"], "unknowns":'
        ' ["<what you could not determine>"], "follow_up_queries":'
        ' ["<what to ask next>"]}',
        PACKET_END,
        "Evidence shapes:"]
    lines += list(EVIDENCE_SHAPES)
    lines += [
        "Every claim lists in \"sources\" at least one source you read for"
        " it (for INCONCLUSIVE, what you checked): the research checker"
        " fails the whole result when any claim cites no source. A"
        " subquestion none of your sources speaks to gets no claim: name it,"
        " and why, under unknowns.",
        "Every reference is checked against its locator: a quote that is not"
        " there counts for nothing. Say SUPPORTS or CONTRADICTS only with"
        " evidence; otherwise INCONCLUSIVE. OBSERVED is what you read,"
        " DERIVED what follows from it, INFERRED your judgment, EXTERNAL what"
        " a web source says.",
        "Quote exactly. Copy the text character for character, Markdown"
        " marks and punctuation included; never retype, shorten or join it."
        " One reference holds one unbroken piece of text: cite each other"
        " place as a reference of its own. Line numbers are the file's own"
        " lines, not the numbers of items in a list. The excerpt recipe"
        " gives both for a file at a commit: <interpreter>"
        " .autobot/inputs/%s excerpt PATH START END [REV] prints the"
        " locator and the quote to copy." % RECIPES_FILE]
    if stream["kind"] == BROWSER:
        lines += [
            "You collect external evidence with web search. Your search"
            " queries carry only general technical terms: never a local"
            " path, a user name, an email address, a repository or"
            " objective name, or anything else from this machine. Prefer"
            " %s sources. Every web reference records its URL, title,"
            " publisher, publication or update date, the date you"
            " retrieved it and its category." % stream["web_category"],
            "A subquestion only this machine's own code, records or"
            " databases can answer is not a web question: give it no claim"
            " and name it under unknowns. The internal streams answer it."]
    lines.append("--- END CONTRACT ---")
    return "\n".join(lines)


# ----------------------------------------------------- catalog and profile

def catalog_payload(entries):
    """A ResearchCatalog: what exists on this machine for research, from
    stable local sources (``entries`` gathered by the driver or a test)."""
    keys = ("repositories", "documentation_roots", "databases",
            "database_snapshots", "verification_roots", "scan_indexes",
            "runtime_logs", "available_clis", "query_recipes",
            "known_interfaces", "resource_versions", "browser",
            "running_code")
    payload = {"kind": "ResearchCatalog", "rule": RULE}
    for key in keys:
        payload[key] = entries.get(key) if entries.get(key) is not None \
            else []
    return payload


def catalog_id_of(payload):
    return "rc_" + digest(payload)[:32]


def _head(path):
    code, out = _git(path, "rev-parse", "HEAD")
    return out.decode("utf-8", "replace").strip() if code == 0 else None


def gather_catalog(repo_path=None, code_root=None, databases=None,
                   settings=None):
    """The ResearchCatalog's entries from stable local sources: the
    repository and the running code (with their heads), the configured
    sister repositories and documentation roots, the databases, the sealed
    verification packages at the running code, the scan index, runtime
    records, the command-line tools, the query recipes and the browser
    route. ``settings`` is the configuration's [research] table:
    repositories ({name: path}), interfaces ({name: words}), scan_index,
    runtime_logs ({name: path}), interpreter, browser_route."""
    settings = settings or {}
    from . import research_query
    repos = []
    for name, path in [("autobot", repo_path), ("running-code", code_root)] \
            + sorted((settings.get("repositories") or {}).items()):
        if path and os.path.isdir(str(path)):
            repos.append({"name": name, "path": str(path),
                          "head": _head(path)})
    docs = []
    for repo in repos[:2]:
        for sub in ("docs", ".verification"):
            path = os.path.join(repo["path"], sub)
            if os.path.isdir(path):
                docs.append({"path": path, "repository": repo["name"]})
    dbs = [{"name": name, "path": str(path),
            "bytes": os.path.getsize(path) if os.path.isfile(str(path))
            else None} for name, path in sorted((databases or {}).items())]
    packages = []
    if code_root and os.path.isdir(os.path.join(str(code_root),
                                                ".verification")):
        root = os.path.join(str(code_root), ".verification")
        for name in sorted(os.listdir(root)):
            if os.path.isfile(os.path.join(root, name, "manifest.sha256")):
                packages.append({"package": ".verification/" + name,
                                 "path": os.path.join(root, name)})
    scans = []
    if settings.get("scan_index") and os.path.isfile(
            str(settings["scan_index"])):
        scans.append({"path": str(settings["scan_index"])})
    logs = [{"name": name, "path": str(path)} for name, path in sorted(
        (settings.get("runtime_logs") or {}).items())
        if path and os.path.exists(str(path))]
    clis = [{"name": "python", "path": settings.get("interpreter")
             or os.path.abspath(sys.executable)},
            {"name": "git", "how": "git -C <repository> ... (read-only)"},
            {"name": "query recipes", "how": "<python> .autobot\\inputs\\%s"
             " <recipe> --snapshot <dir>" % RECIPES_FILE}]
    interfaces = [{"name": name, "description": words} for name, words in
                  sorted((settings.get("interfaces") or {}).items())]
    browser = []
    if settings.get("browser_route"):
        browser.append({"route": settings["browser_route"],
                        "capability": "provider-hosted web search"})
    running = {}
    if code_root:
        code, tree = _git(code_root, "rev-parse", "HEAD^{tree}")
        running = {"checkout": str(code_root), "commit": _head(code_root),
                   "tree": tree.decode("utf-8", "replace").strip()
                   if code == 0 else None}
    return {"repositories": repos, "documentation_roots": docs,
            "databases": dbs, "database_snapshots": [],
            "verification_roots": packages, "scan_indexes": scans,
            "runtime_logs": logs, "available_clis": clis,
            "query_recipes": research_query.catalog_entries(),
            "known_interfaces": interfaces,
            "resource_versions": [{"name": r["name"], "head": r["head"]}
                                  for r in repos],
            "browser": browser, "running_code": running}


def record_catalog(plan, payload, now):
    catalog_id = catalog_id_of(payload)
    with plan.transaction() as cur:
        ensure(cur)
        cur.execute("INSERT OR IGNORE INTO research_catalogs (catalog_id,"
                    " payload, created_utc) VALUES (?, ?, ?)",
                    (catalog_id, canonical(payload), now))
    return catalog_id


def latest_catalog(plan):
    rows = _rows(plan, "SELECT * FROM research_catalogs ORDER BY rowid"
                       " DESC LIMIT 1")
    if not rows:
        return None
    row = rows[0]
    row["payload"] = _loads(row["payload"], {})
    return row


def snapshot_id_of(payload):
    return "snap_" + digest({"sources": payload.get("sources"),
                             "copies": payload.get("copies")})[:32]


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return "sha256:" + h.hexdigest()


def take_snapshot(plan, databases, directory, now, lease=None):
    """A consistent read-only copy of each database (``{name: path}``) made
    with SQLite's backup API in one step, so a research session reads a
    frozen copy and never competes with the live writers. The caller is the
    only writer at this point (the driver between steps, or nobody).

    The live databases run in WAL mode, so each copy is made a standalone
    file (journal_mode=DELETE), as the scan's copies are: a WAL copy cannot
    be read without its -wal and -shm files. Each source records the
    reading connection's ``data_version`` before and after the copy (it
    changes when another connection commits, also in WAL mode, where the
    main file's bytes may not) and the main file's sha256 before and after;
    it is stable when neither moved. Returns (snapshot_id, payload). The
    copies' directory is named by the snapshot id."""
    sources, staged = [], []
    started = now
    os.makedirs(directory, exist_ok=True)
    work = os.path.join(directory, "_taking")
    os.makedirs(work, exist_ok=True)
    for name, path in sorted(databases.items()):
        # A database that is not there is named as missing: the streams
        # that would read it find nothing, and the others go on.
        if not os.path.isfile(str(path)):
            sources.append({"database": name, "path": str(path),
                            "missing": True})
            continue
        before = file_sha256(path)
        target = os.path.join(work, name)
        if os.path.exists(target):
            os.remove(target)
        src = sqlite3.connect("file:%s?mode=ro" % str(path).replace(
            "\\", "/"), uri=True)
        try:
            version_before = src.execute("PRAGMA data_version").fetchone()[0]
            dst = sqlite3.connect(target)
            try:
                src.backup(dst)
                dst.execute("PRAGMA journal_mode=DELETE")
                dst.commit()
            finally:
                dst.close()
            version_after = src.execute("PRAGMA data_version").fetchone()[0]
        finally:
            src.close()
        after = file_sha256(path)
        sources.append({"database": name, "path": str(path),
                        "sha256_before": before, "sha256_after": after,
                        "data_version": [version_before, version_after],
                        "stable": before == after
                        and version_before == version_after})
        staged.append((name, target))
    copies = [{"database": name, "sha256": file_sha256(target),
               "bytes": os.path.getsize(target)} for name, target in staged]
    payload = {"kind": "ResearchSnapshot", "rule": RULE,
               "sources": sources, "copies": copies,
               "taken_from_utc": started, "taken_until_utc": now,
               "lease": lease or "unknown",
               "generation": "gen:sha256:" + digest(
                   [[s["database"], s.get("sha256_before")]
                    for s in sources])}
    snapshot_id = snapshot_id_of(payload)
    final = os.path.join(directory, snapshot_id)
    if not os.path.isdir(final):
        os.replace(work, final)
    else:
        for _name, target in staged:
            os.remove(target)
        os.rmdir(work)
    for copy in copies:
        copy["path"] = os.path.join(final, copy["database"])
    payload_out = dict(payload, directory=final)
    with plan.transaction() as cur:
        ensure(cur)
        cur.execute("INSERT OR IGNORE INTO research_snapshots (snapshot_id,"
                    " payload, created_utc) VALUES (?, ?, ?)",
                    (snapshot_id, canonical(payload_out), now))
    return snapshot_id, payload_out


def snapshot(plan, snapshot_id):
    rows = _rows(plan, "SELECT * FROM research_snapshots WHERE"
                       " snapshot_id = ?", (snapshot_id,))
    if not rows:
        return None
    return _loads(rows[0]["payload"], {})


def latest_snapshot(plan):
    rows = _rows(plan, "SELECT * FROM research_snapshots ORDER BY rowid"
                       " DESC LIMIT 1")
    if not rows:
        return None, None
    return rows[0]["snapshot_id"], _loads(rows[0]["payload"], {})


KNOWN_TOOL_BEHAVIOR = [
    "Every shell command passes the Helios gate; write its gate first (your"
    " route's instructions say how).",
    "Run the recipes with the interpreter the catalog names, never a bare"
    " `python` (a shim may start a second interpreter).",
    "Read the database snapshot named below, never the live databases: the"
    " driver writes those while you work.",
    "git reads work in your working directory, which holds the canonical"
    " branch and can be older than the code that runs; `git show"
    " <commit>:<path>` reads any revision without a checkout: read and cite"
    " the running code at the running-code commit.",
]
KNOWN_ENVIRONMENT = [
    "Windows 10; PowerShell is the shell your commands run in.",
    "Your working directory is a checkout of the repository; the running"
    " organization's own code is at the running-code commit below.",
]
LIMITATIONS = [
    "You hold no CODEAPI terminal: use direct gated commands.",
    "You change nothing: no file outside your packet, no commit, no mail"
    " beyond your contract.",
    "Never read a credential, a key, a token or anything under a directory"
    " named secrets, and never quote one: they are no research material.",
]
REDUCED_KEYS = ("question", "resources", "recipes", "evidence_rules",
                "output_contract")


def profile_payload(stream_id, catalog_id, catalog, snapshot_ref):
    """The SessionContextProfile of one stream: what exists, where, and how
    to query it. The challenge stream gets the reduced framing (question,
    resources, recipes, evidence rules, output contract) and less
    interpretive guidance."""
    stream = STREAMS_BY_ID[stream_id]
    catalog = catalog or {}
    payload = {
        "kind": "SessionContextProfile", "rule": RULE,
        "profile_version": PROFILE_VERSION,
        "stream_id": stream_id, "stream_theme": stream["theme"],
        "framing": stream["framing"], "catalog_id": catalog_id,
        "available_sources": list(stream["surfaces"]),
        "available_tools": (["web search (provider-hosted)",
                             "gated shell commands"]
                            if stream["kind"] == BROWSER
                            else ["gated shell commands", "git",
                                  "the query recipes"]),
        "stable_resource_roots": catalog.get("repositories") or [],
        "database_snapshot_refs": [snapshot_ref] if snapshot_ref else [],
        "repository_refs": catalog.get("repositories") or [],
        "documentation_refs": catalog.get("documentation_roots") or [],
        "verification_refs": catalog.get("verification_roots") or [],
        "query_recipes": [{"recipe_id": r.get("recipe_id"),
                           "version": r.get("version")}
                          for r in catalog.get("query_recipes") or []],
        "running_code": catalog.get("running_code") or {},
        "available_clis": catalog.get("available_clis") or [],
        "known_tool_behavior": list(KNOWN_TOOL_BEHAVIOR),
        "known_environment_behavior": list(KNOWN_ENVIRONMENT),
        "known_limitations": list(LIMITATIONS),
        "evidence_priority": list(stream["evidence_priority"]),
        "output_contract": PACKET_CONTRACT_ID,
    }
    if stream["framing"] == REDUCED:
        for key in ("known_environment_behavior", "stable_resource_roots",
                    "documentation_refs"):
            payload[key] = []
    if stream["kind"] == BROWSER:
        # A browser stream collects external evidence: it is given no local
        # path, database, repository or command to work from, so nothing of
        # this machine can reach a search query from its context.
        for key in ("stable_resource_roots", "database_snapshot_refs",
                    "repository_refs", "documentation_refs",
                    "verification_refs", "query_recipes", "available_clis"):
            payload[key] = []
        payload["running_code"] = {}
        payload["known_environment_behavior"] = []
    return payload


def profile_id_of(payload):
    return "cp_" + digest(payload)[:32]


def render_profile(payload, catalog=None, snapshot_payload=None):
    """CONTEXT.md: the profile in words, ending with the profile as data."""
    catalog = catalog or {}
    stream = STREAMS_BY_ID[payload["stream_id"]]
    lines = ["# Your research context (%s)" % payload["stream_theme"], "",
             "Profile %s, version %d, catalog %s." % (
                 profile_id_of(payload), payload["profile_version"],
                 payload["catalog_id"]), ""]
    code = payload.get("running_code") or {}
    if code:
        lines += ["Running organization's code: commit %s (tree %s)." % (
            code.get("commit"), code.get("tree")), ""]
    if snapshot_payload and payload.get("database_snapshot_refs"):
        lines += ["## Database snapshot (read this, never the live files)",
                  "Snapshot %s, taken %s to %s (lease: %s)." % (
                      payload["database_snapshot_refs"][0],
                      snapshot_payload.get("taken_from_utc"),
                      snapshot_payload.get("taken_until_utc"),
                      snapshot_payload.get("lease"))]
        for copy in snapshot_payload.get("copies") or []:
            lines.append("- %s: %s (%s)" % (copy["database"], copy.get(
                "path"), copy["sha256"]))
        for src in snapshot_payload.get("sources") or []:
            if src.get("missing"):
                lines.append("- %s: not available (no file at %s when the"
                             " snapshot was taken)" % (src["database"],
                                                       src.get("path")))
        lines.append("")
    clis = payload.get("available_clis") or []
    if clis:
        lines += ["## Commands you can use"]
        lines += ["- %s: %s" % (c.get("name"), c.get("path") or c.get(
            "how")) for c in clis]
        lines.append("")
    recipes = catalog.get("query_recipes") or [] \
        if payload.get("query_recipes") else []
    if recipes:
        lines += ["## Query recipes (.autobot\\inputs\\%s)" % RECIPES_FILE,
                  "Run: <interpreter> .autobot\\inputs\\%s <recipe> [args]"
                  " --snapshot <snapshot directory>" % RECIPES_FILE]
        lines += ["- %s v%s: %s" % (r["recipe_id"], r["version"],
                                     r["purpose"]) for r in recipes]
        lines.append("")
    if payload["framing"] == FULL:
        for title, key in (("Repositories", "repository_refs"),
                           ("Documentation roots", "documentation_refs"),
                           ("Verification packages",
                            "verification_refs")):
            refs = payload.get(key) or []
            if refs:
                lines += ["## %s" % title]
                lines += ["- %s" % (r.get("path") if isinstance(r, dict)
                                    else r) for r in refs[:40]]
                lines.append("")
        lines += ["## How this place behaves"]
        lines += ["- %s" % t for t in payload["known_tool_behavior"]
                  + payload["known_environment_behavior"]]
        lines.append("")
    lines += ["## Limits"]
    lines += ["- %s" % t for t in payload["known_limitations"]]
    lines += ["", "## Evidence you are asked for",
              "Your surfaces: %s. Prefer, in order: %s." % (
                  ", ".join(payload["available_sources"]),
                  ", ".join(payload["evidence_priority"])),
              "Output: the %s packet your contract describes." % (
                  payload["output_contract"]),
              "", "The profile as data:", "```json",
              json.dumps(payload, sort_keys=True, indent=1), "```"]
    if stream["kind"] == BROWSER:
        lines.insert(4, "You collect EXTERNAL evidence: every web source you"
                        " cite carries its URL, title, publisher, dates and"
                        " the exact excerpt you rely on.")
    return ("\n".join(lines) + "\n").encode("utf-8")


def record_profile(plan, payload, rendered, now):
    profile_id = profile_id_of(payload)
    with plan.transaction() as cur:
        ensure(cur)
        cur.execute("INSERT OR IGNORE INTO research_profiles (profile_id,"
                    " stream_id, profile_version, payload, profile_digest,"
                    " created_utc) VALUES (?, ?, ?, ?, ?, ?)",
                    (profile_id, payload["stream_id"],
                     payload["profile_version"], canonical(payload),
                     "sha256:" + hashlib.sha256(rendered).hexdigest(), now))
    return profile_id


def record_launch(plan, attempt_id, unit, sequence_id, assignment_id,
                  call_id, profile_id, snapshot_id, catalog_id, staged, now):
    with plan.transaction() as cur:
        ensure(cur)
        cur.execute(
            "INSERT OR IGNORE INTO research_launches (attempt_id, node_id,"
            " question_id, stream_id, sequence_id, assignment_id, call_id,"
            " profile_id, snapshot_id, catalog_id, staged, launched_utc)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (attempt_id, unit["node_id"], unit["question_id"],
             unit["stream_id"], sequence_id, assignment_id, call_id,
             profile_id, snapshot_id, catalog_id, canonical(staged), now))


def launch_of(plan, attempt_id):
    rows = _rows(plan, "SELECT * FROM research_launches WHERE attempt_id ="
                       " ?", (attempt_id,))
    if not rows:
        return None
    row = rows[0]
    row["staged"] = _loads(row["staged"], {})
    return row


# ------------------------------------------------------------- packets

def _block(text, begin, end):
    """The JSON between the last ``begin`` and the ``end`` after it."""
    if not text:
        return None, "the result is empty"
    start = text.rfind(begin)
    if start < 0:
        return None, "the result carries no %s block" % begin
    stop = text.find(end, start)
    if stop < 0:
        return None, "the %s block is not closed" % begin
    body = text[start + len(begin):stop].strip()
    if body.startswith("```"):
        body = body.strip("`").strip()
        if body.startswith("json"):
            body = body[4:].strip()
    try:
        return json.loads(body), None
    except ValueError as exc:
        return None, "the %s block is not JSON (%s)" % (begin, exc)


def parse_packet(text, question_row, stream_id):
    """(packet, problems): the packet a research session's result states.
    Responses come from its claims block (the research verifier reads the
    same block), evidence and the rest from its packet block."""
    problems = []
    claims, why = _block(text, CLAIMS_BEGIN, CLAIMS_END)
    if why:
        problems.append(why)
        claims = []
    body, why = _block(text, PACKET_BEGIN, PACKET_END)
    if why:
        problems.append(why)
        body = {}
    if not isinstance(claims, list):
        problems.append("the claims block is not a list")
        claims = []
    if not isinstance(body, dict):
        problems.append("the packet block is not an object")
        body = {}
    qid = question_row["question_id"]
    known = {subquestion_id(qid, s["key"]): s["key"]
             for s in question_row["request"]["subquestions"]}
    by_key = {s["key"]: subquestion_id(qid, s["key"])
              for s in question_row["request"]["subquestions"]}
    responses = []
    for n, claim in enumerate(claims, 1):
        if not isinstance(claim, dict):
            problems.append("claim %d is not an object" % n)
            continue
        sub = str(claim.get("subquestion_id") or "").strip()
        sub = by_key.get(sub, sub)
        if sub not in known:
            problems.append("claim %s names no subquestion of %s" % (
                claim.get("claim_id") or n, qid))
            continue
        position = str(claim.get("position") or "").strip().upper()
        if position not in POSITIONS:
            problems.append("claim %s has position %r" % (
                claim.get("claim_id") or n, claim.get("position")))
            position = INCONCLUSIVE
        kind = str(claim.get("claim_kind") or "").strip().upper()
        if kind not in CLAIM_KINDS:
            kind = "INFERRED"
        confidence = str(claim.get("confidence") or "").strip().upper()
        if confidence not in CONFIDENCE:
            confidence = "LOW"
        refs = claim.get("evidence_refs")
        if not isinstance(refs, list):
            refs = []
        responses.append({
            "response_id": str(claim.get("claim_id") or "c%d" % n),
            "subquestion_id": sub, "position": position,
            "claim": _norm_text(claim.get("statement") or claim.get(
                "claim")),
            "claim_kind": kind, "confidence": confidence,
            "evidence_refs": [str(r) for r in refs if str(r).strip()]})
    evidence = []
    for n, item in enumerate(body.get("evidence") or [], 1):
        if not isinstance(item, dict):
            problems.append("evidence %d is not an object" % n)
            continue
        surface = str(item.get("surface") or "").strip().upper()
        evidence.append({
            "evidence_id": str(item.get("evidence_id") or "e%d" % n),
            "surface": surface if surface in SURFACES else surface or "?",
            "locator": item.get("locator") if isinstance(
                item.get("locator"), dict) else {},
            "quote": item.get("quote") if isinstance(
                item.get("quote"), str) else "",
            "note": _norm_text(item.get("note"))})
    def texts(key):
        out = []
        for item in body.get(key) or []:
            out.append(item if isinstance(item, (str, dict)) else str(item))
        return out
    packet = {"kind": "ReviewPacket", "contract": PACKET_CONTRACT_ID,
              "question_id": qid, "stream_id": stream_id,
              "responses": responses, "evidence": evidence,
              "contradictions": texts("contradictions"),
              "unknowns": texts("unknowns"),
              "follow_up_queries": texts("follow_up_queries"),
              "source_surfaces": sorted({e["surface"] for e in evidence}),
              "source_identities": sorted({object_identity(e)
                                           for e in evidence})}
    return packet, problems


def packet_id_of(question_id, stream_id, attempt_id, packet):
    return "rp_" + digest({"question": question_id, "stream": stream_id,
                           "attempt": attempt_id,
                           "content": digest({k: packet.get(k) for k in (
                               "responses", "evidence", "contradictions",
                               "unknowns", "follow_up_queries")})})[:32]


def completeness(packet, question_row, grounding):
    """How complete one packet is: subquestions answered, and answered with
    at least one grounded reference."""
    subs = [subquestion_id(question_row["question_id"], s["key"])
            for s in question_row["request"]["subquestions"]]
    answered = {r["subquestion_id"] for r in packet["responses"]}
    results = {g["evidence_id"]: g["result"] for g in grounding}
    grounded = {r["subquestion_id"] for r in packet["responses"]
                if any(results.get(ref) in GROUNDED
                       for ref in r["evidence_refs"])}
    total = len(subs) or 1
    return {"subquestions": len(subs),
            "answered": len([s for s in subs if s in answered]),
            "answered_with_grounded_evidence": len(
                [s for s in subs if s in grounded]),
            "evidence": len(packet["evidence"]),
            "evidence_grounded": len([g for g in grounding
                                      if g["result"] in GROUNDED]),
            "score": round(len([s for s in subs if s in grounded]) / total,
                           3)}


def record_packet(plan, packet, grounding, question_row, launch, att,
                  assignment_id, session_id, telemetry, now):
    """Record one ReviewPacket with its grounding. Returns its id (the same
    id for the same attempt and content: a replay records nothing new)."""
    packet_id = packet_id_of(question_row["question_id"],
                             packet["stream_id"], att["attempt_id"], packet)
    full = dict(packet, sequence_id=att["sequence_id"],
                attempt_id=att["attempt_id"], assignment_id=assignment_id,
                session_id=session_id,
                context_profile_id=(launch or {}).get("profile_id"),
                started_utc=(launch or {}).get("launched_utc"),
                completed_utc=now)
    with plan.transaction() as cur:
        ensure(cur)
        cur.execute(
            "INSERT OR IGNORE INTO review_packets (packet_id, question_id,"
            " stream_id, sequence_id, attempt_id, assignment_id, session_id,"
            " profile_id, payload, grounding, telemetry, collected_utc)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (packet_id, question_row["question_id"], packet["stream_id"],
             att["sequence_id"], att["attempt_id"], assignment_id,
             session_id, (launch or {}).get("profile_id"), canonical(full),
             canonical(grounding), canonical(telemetry or {}), now))
    return packet_id


def packets(plan, question_id):
    out = []
    for row in _rows(plan, "SELECT * FROM review_packets WHERE question_id"
                           " = ? ORDER BY stream_id, collected_utc,"
                           " packet_id", (question_id,)):
        row["payload"] = _loads(row["payload"], {})
        row["grounding"] = _loads(row["grounding"], [])
        row["telemetry"] = _loads(row["telemetry"], {})
        out.append(row)
    return out


# ------------------------------------------------------ evidence grounding

_LINES = re.compile(r"^L?(\d+)(?:\s*-\s*L?(\d+))?$")


def object_identity(evidence):
    """The source object one reference names, for diversity counts: a file
    (not its line range), a commit, a table row, a package document, a
    runtime record, a URL."""
    loc = evidence.get("locator") or {}
    surface = evidence.get("surface")
    if surface in (SOURCE, DOCUMENT, TEST):
        return "%s:%s" % (surface.lower(), str(loc.get("path") or "")
                          .replace("\\", "/").strip("/"))
    if surface == GIT:
        return "git:%s" % str(loc.get("commit") or "")[:12]
    if surface == DATABASE:
        key = loc.get("key") if isinstance(loc.get("key"), dict) else {}
        return "db:%s:%s:%s" % (loc.get("database"), loc.get("table"),
                                canonical(key))
    if surface == VERIFICATION:
        return "pkg:%s/%s" % (str(loc.get("package") or "").strip("/"),
                              str(loc.get("document") or "").strip("/"))
    if surface == RUNTIME:
        return "rt:%s:%s" % (loc.get("kind"), loc.get("id"))
    if surface == WEB:
        return "web:%s" % str(loc.get("url") or "").split("#")[0]
    return "%s:%s" % (surface, canonical(loc))


def _git(repo, *args):
    proc = subprocess.run(["git", "-c", "safe.directory=*", "-C", str(repo)]
                          + list(args), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE)
    return proc.returncode, proc.stdout


def _lines_of(data, location):
    location = str(location or "").strip()
    if not location:
        return data
    m = _LINES.match(location)
    if m is None:
        raise ResearchError("lines %r is not a line range" % location)
    first, last = int(m.group(1)), int(m.group(2) or m.group(1))
    lines = data.split(b"\n")
    if lines and lines[-1] == b"":
        lines = lines[:-1]
    if first < 1 or last < first or last > len(lines):
        raise LookupError("lines %d-%d are not there (%d lines)"
                          % (first, last, len(lines)))
    return b"".join(line + b"\n" for line in lines[first - 1:last])


def _quote_holds(quote, data):
    if not (isinstance(quote, str) and quote.strip()):
        return None
    return _norm_text(quote) in _norm_text(data.decode("utf-8", "replace"))


def _ground_file(evidence, context):
    loc = evidence["locator"]
    repo = context.get("repo_path")
    commit = str(loc.get("commit") or context.get("revision") or "").strip()
    path = str(loc.get("path") or "").replace("\\", "/").strip("/")
    if not (repo and commit and path):
        return MALFORMED, "the locator needs a commit and a path"
    code, data = _git(repo, "show", "%s:%s" % (commit, path))
    if code != 0:
        return MISSING, "%s is not at %s" % (path, commit[:12])
    try:
        data = _lines_of(data, loc.get("lines"))
    except ResearchError as exc:
        return MALFORMED, str(exc)
    except LookupError as exc:
        return MISSING, str(exc)
    holds = _quote_holds(evidence.get("quote"), data)
    if holds is None:
        return MALFORMED, "it quotes nothing"
    return (VALID, None) if holds else (MISMATCH, "the quoted text is not"
                                        " there")


def _ground_git(evidence, context):
    loc = evidence["locator"]
    repo = context.get("repo_path")
    commit = str(loc.get("commit") or "").strip()
    if not (repo and commit):
        return MALFORMED, "the locator needs a commit"
    code, out = _git(repo, "show", "-s", "--format=%H%n%P%n%s", commit)
    if code != 0:
        return MISSING, "commit %s is not in the repository" % commit[:12]
    lines = out.decode("utf-8", "replace").splitlines()
    parent = str(loc.get("parent") or "").strip()
    if parent and not any(p.startswith(parent) for p in
                          (lines[1].split() if len(lines) > 1 else [])):
        return MISMATCH, "%s is not a parent of %s" % (parent[:12],
                                                       commit[:12])
    path = str(loc.get("path") or "").replace("\\", "/").strip("/")
    if path:
        code, changed = _git(repo, "diff-tree", "--no-commit-id",
                             "--name-only", "-r", "--root", commit)
        if code != 0 or path not in changed.decode(
                "utf-8", "replace").splitlines():
            return MISMATCH, "%s does not change %s" % (commit[:12], path)
    quote = evidence.get("quote")
    if isinstance(quote, str) and quote.strip():
        code, full = _git(repo, "show", "-s", "--format=%B", commit)
        if not _quote_holds(quote, full):
            return MISMATCH, "the quoted text is not the commit's message"
    return VALID, None


def _ground_database(evidence, context):
    loc = evidence["locator"]
    snapshots = context.get("snapshots") or {}
    snap = snapshots.get(loc.get("snapshot_id")) or (
        context.get("default_snapshot") or {})
    copies = {c["database"]: c for c in snap.get("copies") or []}
    copy = copies.get(str(loc.get("database") or ""))
    table = str(loc.get("table") or "")
    key = loc.get("key")
    field = str(loc.get("field") or "")
    if not (copy and table and isinstance(key, dict) and key and field):
        return MALFORMED, ("the locator needs a snapshot database, a table,"
                           " a key and a field")
    if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", table) or not all(
            re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", c) for c in
            list(key) + [field]):
        return MALFORMED, "a table or column name is not a plain name"
    path = copy.get("path")
    if not path or not os.path.isfile(path):
        return MISSING, "the snapshot copy %s is gone" % path
    if file_sha256(path) != copy.get("sha256"):
        return MISMATCH, "the snapshot copy no longer has its recorded bytes"
    db = sqlite3.connect("file:%s?mode=ro" % path.replace("\\", "/"),
                         uri=True)
    try:
        where = " AND ".join("%s = ?" % c for c in sorted(key))
        try:
            row = db.execute("SELECT %s FROM %s WHERE %s" % (
                field, table, where), [key[c] for c in sorted(key)]
            ).fetchone()
        except sqlite3.Error as exc:
            return MISSING, "query failed: %s" % exc
    finally:
        db.close()
    if row is None:
        return MISSING, "no row %s in %s" % (canonical(key), table)
    value = "" if row[0] is None else str(row[0])
    quote = evidence.get("quote")
    if not (isinstance(quote, str) and quote.strip()):
        return MALFORMED, "it quotes no value"
    return (VALID, None) if _norm_text(quote) in _norm_text(value) else (
        MISMATCH, "the field holds another value")


def _ground_verification(evidence, context):
    loc = evidence["locator"]
    repo = context.get("repo_path")
    commit = str(loc.get("commit") or context.get("revision") or "").strip()
    package = str(loc.get("package") or "").replace("\\", "/").strip("/")
    document = str(loc.get("document") or "").replace("\\", "/").strip("/")
    if not (repo and commit and package and document):
        return MALFORMED, "the locator needs a commit, a package and a" \
                          " document"
    if not package.startswith(".verification/"):
        package = ".verification/" + package
    code, data = _git(repo, "show", "%s:%s/%s" % (commit, package, document))
    if code != 0:
        return MISSING, "%s/%s is not at %s" % (package, document,
                                                commit[:12])
    holds = _quote_holds(evidence.get("quote"), data)
    if holds is None:
        return MALFORMED, "it quotes nothing"
    return (VALID, None) if holds else (MISMATCH, "the quoted text is not"
                                        " in the document")


RUNTIME_TABLES = {
    "objective": ("intelligence.db", "objectives", "objective_id"),
    "run": ("intelligence.db", "orchestration_runs", "orchestration_id"),
    "node": ("intelligence.db", "orchestration_nodes", "node_id"),
    "assignment": ("intelligence.db", "project_assignments",
                   "assignment_id"),
    "finding": ("intelligence.db", "findings", "finding_id"),
    "sequence": ("autobot.db", "sequences", "sequence_id"),
    "attempt": ("autobot.db", "attempts", "attempt_id"),
}


def _ground_runtime(evidence, context):
    loc = evidence["locator"]
    kind = str(loc.get("kind") or "")
    ident = str(loc.get("id") or "")
    if kind not in RUNTIME_TABLES or not ident:
        return MALFORMED, "runtime kind is one of %s, with an id" % (
            ", ".join(sorted(RUNTIME_TABLES)))
    database, table, column = RUNTIME_TABLES[kind]
    probe = {"surface": DATABASE, "evidence_id": evidence["evidence_id"],
             "locator": {"snapshot_id": loc.get("snapshot_id"),
                         "database": database, "table": table,
                         "key": {column: ident}, "field": column},
             "quote": ident}
    return _ground_database(probe, context)


def _ground_web(evidence, context):
    loc = evidence["locator"]
    url = str(loc.get("url") or "")
    if not re.match(r"^https?://", url):
        return MALFORMED, "a web reference needs its URL"
    if not (isinstance(evidence.get("quote"), str)
            and evidence["quote"].strip()):
        return MALFORMED, "a web reference quotes the excerpt it relies on"
    if not loc.get("retrieved_utc"):
        return MALFORMED, "a web reference records when it was retrieved"
    return EXTERNAL, None


GROUNDERS = {SOURCE: _ground_file, DOCUMENT: _ground_file,
             TEST: _ground_file, GIT: _ground_git,
             DATABASE: _ground_database, VERIFICATION: _ground_verification,
             RUNTIME: _ground_runtime, WEB: _ground_web}


def ground_packet(packet, context):
    """Ground every evidence reference of one packet, deterministically,
    against the repository and the research snapshots. Returns one entry per
    reference: evidence_id, surface, object, result, reason, quality, and
    for a web reference its provenance and the excerpt's digest."""
    out = []
    for evidence in packet["evidence"]:
        grounder = GROUNDERS.get(evidence["surface"])
        if grounder is None:
            result, reason = MALFORMED, "unknown surface %r" % (
                evidence["surface"])
        else:
            try:
                result, reason = grounder(evidence, context)
            except (OSError, ValueError) as exc:
                result, reason = MALFORMED, str(exc)
        entry = {"evidence_id": evidence["evidence_id"],
                 "surface": evidence["surface"],
                 "object": object_identity(evidence), "result": result,
                 "reason": reason, "quality": quality_class(evidence),
                 "freshness": freshness(evidence, context)}
        if evidence["surface"] == WEB:
            loc = evidence["locator"]
            entry["provenance"] = {
                k: loc.get(k) for k in ("url", "title", "publisher",
                                        "published", "updated",
                                        "retrieved_utc", "category",
                                        "version") if loc.get(k)}
            entry["excerpt_sha256"] = "sha256:" + hashlib.sha256(
                _norm_text(evidence.get("quote")).encode("utf-8")
            ).hexdigest()
        out.append(entry)
    return out


def quality_class(evidence):
    surface = evidence.get("surface")
    path = str((evidence.get("locator") or {}).get("path") or "")
    if surface == TEST:
        return Q_TEST
    if surface in (DATABASE, RUNTIME):
        return Q_DATABASE
    if surface == SOURCE:
        return Q_SOURCE
    if surface == VERIFICATION:
        return Q_PRODUCTION
    if surface == GIT:
        return Q_GIT
    if surface == DOCUMENT:
        if path.startswith(".verification/requirements") or \
                path.startswith(".verification/corrections") or \
                "/architecture/" in path:
            return Q_REQUIREMENT
        return Q_DOCUMENT
    if surface == WEB:
        category = str((evidence.get("locator") or {}).get(
            "category") or "").lower()
        return WEB_CATEGORIES.get(category, Q_WEB_SECONDARY)
    return Q_DOCUMENT


FILE_SURFACES = (SOURCE, DOCUMENT, TEST)
CHANGED_STATES = ("CHANGED_SINCE", "REMOVED_SINCE")


def _blob(repo, commit, path):
    """The blob id of ``path`` at ``commit``, or None when it is not there."""
    code, out = _git(repo, "rev-parse", "--verify", "-q",
                     "%s:%s" % (commit, path))
    text = out.decode("utf-8", "replace").strip() if code == 0 else ""
    return text or None


def _is_ancestor(repo, older, newer):
    code, _out = _git(repo, "merge-base", "--is-ancestor", older, newer)
    return code == 0


def freshness(evidence, context):
    """For a file cited at a commit (source, document, test), when the
    revision the session was given descends from that commit: CURRENT when
    the file is the same there, CHANGED_SINCE or REMOVED_SINCE when it is
    not (the cited text may no longer hold). IMMUTABLE when there is
    nothing to compare along one line of history. The cited file's blob id
    is kept, so a view can see two packets citing two versions of one
    file. IMMUTABLE for a commit or a sealed package document. SNAPSHOT
    for a database or runtime row (bound to its snapshot). For a web source
    FRESH or STALE by its retrieval date against ``context['now']``."""
    surface = evidence.get("surface")
    loc = evidence.get("locator") or {}
    if surface in FILE_SURFACES:
        commit = str(loc.get("commit") or context.get("revision")
                     or "").strip()
        out = {"state": "IMMUTABLE", "commit": commit or None}
        repo = context.get("repo_path")
        revision = str(context.get("revision") or "").strip()
        path = str(loc.get("path") or "").replace("\\", "/").strip("/")
        if repo and commit and revision and path:
            cited = _blob(repo, commit, path)
            if cited is not None:
                out["blob"] = cited
                if _is_ancestor(repo, commit, revision):
                    current = _blob(repo, revision, path)
                    out.update(revision=revision, state=(
                        "CURRENT" if current == cited else
                        "REMOVED_SINCE" if current is None else
                        "CHANGED_SINCE"))
        return out
    if surface in (GIT, VERIFICATION):
        return {"state": "IMMUTABLE",
                "commit": loc.get("commit") or context.get("revision")}
    if surface in (DATABASE, RUNTIME):
        return {"state": "SNAPSHOT",
                "snapshot_id": loc.get("snapshot_id") or context.get(
                    "default_snapshot_id")}
    if surface == WEB:
        retrieved = str(loc.get("retrieved_utc") or "")
        now = str(context.get("now") or "")
        state = "FRESH"
        if retrieved[:10] and now[:10]:
            try:
                import datetime
                age = (datetime.date.fromisoformat(now[:10])
                       - datetime.date.fromisoformat(retrieved[:10])).days
                state = "STALE" if age > WEB_FRESH_DAYS else "FRESH"
            except ValueError:
                state = "UNKNOWN"
        return {"state": state, "retrieved_utc": retrieved or None}
    return {"state": "UNKNOWN"}


# ------------------------------------------------------ corroboration view

def view_id_of(question_id, packet_ids):
    return "cv_" + digest({"question": question_id,
                           "packets": sorted(packet_ids),
                           "rule": VIEW_RULE})[:32]


def _weight(quality, question_type):
    order = QUALITY_ORDER.get(question_type, QUALITY_ORDER[CURRENT_BEHAVIOR])
    return len(order) - order.index(quality) if quality in order else 0


def build_view(question_row, packet_rows, missing=None, shared_model=None):
    """The deterministic CorroborationView of one question over the packets
    it has (``packet_rows`` from :func:`packets`). ``missing`` names the
    streams with no packet and why. Agreement counts only grounded
    references; diversity is counted in distinct evidence surfaces and
    source objects, never in raw votes, because every stream runs on the
    same model (``shared_model``)."""
    qid = question_row["question_id"]
    qtype = question_row["request"].get("question_type", CURRENT_BEHAVIOR)
    subs = question_row["request"]["subquestions"]
    # The order packets arrived in is no part of the view.
    packet_rows = sorted(packet_rows, key=lambda r: (r["stream_id"],
                                                     r["packet_id"]))
    entries = []
    for sub in subs:
        sid = subquestion_id(qid, sub["key"])
        positions = {p: [] for p in POSITIONS}
        ungrounded = []
        evidence_by_position = {p: [] for p in POSITIONS}
        for row in packet_rows:
            packet = row["payload"]
            results = {g["evidence_id"]: g for g in row["grounding"]}
            ev = {e["evidence_id"]: e for e in packet["evidence"]}
            for resp in packet["responses"]:
                if resp["subquestion_id"] != sid:
                    continue
                good = [results[r] for r in resp["evidence_refs"]
                        if r in results and results[r]["result"]
                        in GROUNDED]
                item = {"stream_id": row["stream_id"],
                        "packet_id": row["packet_id"],
                        "claim": resp["claim"],
                        "claim_kind": resp["claim_kind"],
                        "confidence": resp["confidence"],
                        "evidence": [dict(g, quote=_norm_text(
                            ev.get(g["evidence_id"], {}).get("quote"))[:300],
                            locator=ev.get(g["evidence_id"], {}).get(
                                "locator"))
                            for g in good]}
                if resp["position"] in (SUPPORTS, CONTRADICTS) and not good:
                    ungrounded.append(dict(item, position=resp["position"]))
                    continue
                positions[resp["position"]].append(item)
                evidence_by_position[resp["position"]].extend(good)
        support = evidence_by_position[SUPPORTS]
        surfaces = sorted({g["surface"] for g in support})
        objects = sorted({g["object"] for g in support})
        streams_for = sorted({i["stream_id"] for i in positions[SUPPORTS]})
        streams_against = sorted({i["stream_id"]
                                  for i in positions[CONTRADICTS]})
        counts = {}
        for g in support:
            counts[g["quality"]] = counts.get(g["quality"], 0) + 1
        def score(items):
            best = {}
            for g in items:
                w = _weight(g["quality"], qtype)
                best[g["object"]] = max(best.get(g["object"], 0), w)
            return sum(best.values())
        support_score = score(support)
        against_score = score(evidence_by_position[CONTRADICTS])
        order = QUALITY_ORDER.get(qtype, QUALITY_ORDER[CURRENT_BEHAVIOR])

        def best(items):
            ranked = sorted({g["quality"] for g in items},
                            key=lambda q: order.index(q) if q in order
                            else len(order))
            return ranked[0] if ranked else None
        external_only = bool(support) and all(
            g["surface"] == WEB for g in support)
        if streams_for and streams_against:
            state = CONTESTED
        elif not streams_for and not streams_against:
            state = INSUFFICIENT_EVIDENCE
        elif not streams_for:
            state = CONTESTED if len(streams_against) > 1 else SINGLE_STREAM
        elif len(streams_for) >= 2 and len(surfaces) >= 2 and \
                len(objects) >= 2:
            state = MULTI_SURFACE_CORROBORATED
        elif len(streams_for) >= 2:
            state = CORROBORATED
        else:
            state = SINGLE_STREAM
        if streams_for and (support_score >= against_score
                            or not streams_against):
            dominant, other = SUPPORTS, CONTRADICTS
        else:
            dominant, other = CONTRADICTS, SUPPORTS
        entries.append({
            "subquestion_id": sid, "text": sub["text"], "state": state,
            "supporting_streams": streams_for,
            "contradicting_streams": streams_against,
            "inconclusive_streams": sorted({i["stream_id"] for i in
                                            positions[INCONCLUSIVE]}),
            "not_applicable_streams": sorted({i["stream_id"] for i in
                                              positions[NOT_APPLICABLE]}),
            "ungrounded": [{"stream_id": u["stream_id"],
                            "position": u["position"],
                            "claim": u["claim"]} for u in ungrounded],
            "distinct_evidence_surfaces": surfaces,
            "distinct_source_objects": objects,
            "quality_counts": {
                "primary_source_count": sum(1 for g in support if g[
                    "quality"] in (Q_SOURCE, Q_TEST, Q_DATABASE,
                                   Q_WEB_PRIMARY)),
                "current_source_count": counts.get(Q_SOURCE, 0),
                "durable_database_count": counts.get(Q_DATABASE, 0),
                "reproducible_test_count": counts.get(Q_TEST, 0),
                "production_evidence_count": counts.get(Q_PRODUCTION, 0),
                "documentation_count": counts.get(Q_DOCUMENT, 0)
                + counts.get(Q_REQUIREMENT, 0),
                "git_history_count": counts.get(Q_GIT, 0),
                "external_source_count": sum(counts.get(q, 0) for q in (
                    Q_WEB_PRIMARY, Q_WEB_SECONDARY, Q_WEB_FIELD))},
            "support_quality_score": support_score,
            "contradiction_quality_score": against_score,
            "support_best_quality": best(support),
            "contradiction_best_quality": best(
                evidence_by_position[CONTRADICTS]),
            "external_only": external_only,
            "dominant": {"position": dominant,
                         "claims": [i["claim"] for i in positions[dominant]
                                    ][:4],
                         "streams": sorted({i["stream_id"] for i in
                                            positions[dominant]})},
            "contradicting": {"position": other,
                              "claims": [i["claim"] for i in
                                         positions[other]][:4],
                              "streams": sorted({i["stream_id"] for i in
                                                 positions[other]})},
            "responses": {p: positions[p] for p in POSITIONS},
        })
    unknowns, follow_ups, contradictions = [], [], []
    for row in packet_rows:
        packet = row["payload"]
        unknowns += [{"stream_id": row["stream_id"], "unknown": u}
                     for u in packet.get("unknowns") or []]
        follow_ups += [{"stream_id": row["stream_id"], "query": q}
                       for q in packet.get("follow_up_queries") or []]
        contradictions += [{"stream_id": row["stream_id"],
                            "contradiction": c}
                           for c in packet.get("contradictions") or []]
    stale = sorted({g["object"] for row in packet_rows
                    for g in row["grounding"]
                    if (g.get("freshness") or {}).get("state") == "STALE"})
    # A file cited at a commit where it differs from the revision the
    # stream was given, and a file two packets cite at two versions: the
    # older citation may no longer hold.
    changed = sorted({g["object"] for row in packet_rows
                      for g in row["grounding"]
                      if (g.get("freshness") or {}).get("state")
                      in CHANGED_STATES})
    blobs = {}
    for row in packet_rows:
        for g in row["grounding"]:
            blob = (g.get("freshness") or {}).get("blob")
            if blob and g["result"] in GROUNDED:
                blobs.setdefault(g["object"], set()).add(blob)
    differ = sorted(o for o, b in blobs.items() if len(b) > 1)
    packet_ids = sorted(row["packet_id"] for row in packet_rows)
    view = {"kind": "CorroborationView", "rule": VIEW_RULE,
            "question_id": qid, "question": question_row["request"][
                "question"], "question_type": qtype,
            "packet_ids": packet_ids,
            "streams_reporting": sorted({r["stream_id"]
                                         for r in packet_rows}),
            "streams_missing": missing or [],
            "shared_model": shared_model or {},
            "subquestions": entries,
            "unknowns": unknowns, "follow_up_queries": follow_ups,
            "contradictions": contradictions, "stale_sources": stale,
            "changed_sources": changed, "versions_differ": differ,
            "states": {s: sum(1 for e in entries if e["state"] == s)
                       for s in STATES}}
    return view_id_of(qid, packet_ids), view


def record_view(plan, view_id, view, now):
    view_digest = "sha256:" + digest(view)
    with plan.transaction() as cur:
        ensure(cur)
        cur.execute("INSERT OR IGNORE INTO corroboration_views (view_id,"
                    " question_id, packet_ids, payload, view_digest,"
                    " built_utc) VALUES (?, ?, ?, ?, ?, ?)",
                    (view_id, view["question_id"],
                     canonical(view["packet_ids"]), canonical(view),
                     view_digest, now))
    return view_digest


def latest_view(plan, question_id):
    """The question's newest view: the last one recorded. Two views can
    carry the same clock reading; the order they were written in decides."""
    rows = _rows(plan, "SELECT * FROM corroboration_views WHERE"
                       " question_id = ? ORDER BY rowid DESC LIMIT 1",
                 (question_id,))
    if not rows:
        return None
    row = rows[0]
    row["payload"] = _loads(row["payload"], {})
    row["packet_ids"] = _loads(row["packet_ids"], [])
    return row


def views(plan, question_id):
    out = []
    for row in _rows(plan, "SELECT * FROM corroboration_views WHERE"
                           " question_id = ? ORDER BY built_utc, view_id",
                     (question_id,)):
        row["payload"] = _loads(row["payload"], {})
        row["packet_ids"] = _loads(row["packet_ids"], [])
        out.append(row)
    return out


# ------------------------------------------------------ rendering and use

SECTIONS = (
    ("CURRENT SOURCE EVIDENCE", (Q_SOURCE,)),
    ("DURABLE STATE EVIDENCE", (Q_DATABASE,)),
    ("PRODUCTION EVIDENCE", (Q_PRODUCTION,)),
    ("REPRODUCIBLE TEST EVIDENCE", (Q_TEST,)),
    ("RELEVANT DOCUMENTS", (Q_DOCUMENT, Q_REQUIREMENT)),
    ("RELEVANT COMMITS", (Q_GIT,)),
    ("EXTERNAL PRIMARY EVIDENCE", (Q_WEB_PRIMARY,)),
    ("EXTERNAL FIELD EVIDENCE", (Q_WEB_SECONDARY, Q_WEB_FIELD)),
)


def render_view(view_id, view, limit=6):
    """The compact view a reasoning role is shown (work order 7, phase 16):
    states first, then the evidence by kind, then what is unknown. Full
    packets stay out of the prompt; their ids are given for drill-down."""
    lines = ["QUESTION %s: %s" % (view["question_id"], view["question"]),
             "View %s over %d packet(s); streams reporting: %s; missing: %s."
             % (view_id, len(view["packet_ids"]),
                ", ".join(view["streams_reporting"]) or "none",
                ", ".join("%s (%s)" % (m.get("stream_id"), m.get("state"))
                          for m in view["streams_missing"]) or "none")]
    model = view.get("shared_model") or {}
    if model:
        lines.append("All streams ran on %s: agreement counts distinct"
                     " surfaces and sources, not votes." % model.get(
                         "model"))
    for state in (MULTI_SURFACE_CORROBORATED, CORROBORATED, CONTESTED,
                  SINGLE_STREAM, INSUFFICIENT_EVIDENCE):
        items = [e for e in view["subquestions"] if e["state"] == state]
        if not items:
            continue
        label = {INSUFFICIENT_EVIDENCE: "UNKNOWN",
                 MULTI_SURFACE_CORROBORATED: "MULTI-SURFACE CORROBORATED",
                 SINGLE_STREAM: "SINGLE STREAM"}.get(state, state)
        lines.append(label + ":")
        for e in items:
            claim = (e["dominant"]["claims"] or ["(no claim)"])[0]
            line = "- %s %s -> %s [for: %s; against: %s; surfaces: %s;" \
                   " sources: %d; quality %d vs %d]" % (
                       e["subquestion_id"].split(":")[-1], e["text"][:90],
                       claim[:200], ", ".join(e["supporting_streams"])
                       or "-", ", ".join(e["contradicting_streams"]) or "-",
                       ", ".join(e["distinct_evidence_surfaces"]) or "-",
                       len(e["distinct_source_objects"]),
                       e["support_quality_score"],
                       e["contradiction_quality_score"])
            if e["external_only"]:
                line += " EXTERNAL ONLY: needs local corroboration before"
                line += " it changes code"
            lines.append(line)
            if state == CONTESTED and e["contradicting"]["claims"]:
                lines.append("  against: %s" % e["contradicting"][
                    "claims"][0][:200])
    by_kind = {}
    for e in view["subquestions"]:
        for pos in (SUPPORTS, CONTRADICTS):
            for item in e["responses"][pos]:
                for g in item["evidence"]:
                    by_kind.setdefault(g["quality"], [])
                    ref = g["object"]
                    loc = g.get("locator") or {}
                    if loc.get("lines"):
                        ref += ":%s" % loc["lines"]
                    if loc.get("commit"):
                        ref += "@%s" % str(loc["commit"])[:10]
                    if g["surface"] == WEB:
                        ref += " (retrieved %s)" % (g.get("provenance") or {}
                                                    ).get("retrieved_utc")
                    if ref not in by_kind[g["quality"]]:
                        by_kind[g["quality"]].append(ref)
    for title, kinds in SECTIONS:
        refs = [r for k in kinds for r in by_kind.get(k, [])]
        if refs:
            lines.append("%s: %s" % (title, "; ".join(refs[:limit])))
    if view["unknowns"]:
        lines.append("UNKNOWN: %s" % "; ".join(
            str(u["unknown"])[:120] for u in view["unknowns"][:limit]))
    if view["follow_up_queries"]:
        lines.append("FOLLOW-UP QUESTIONS: %s" % "; ".join(
            str(q["query"])[:120] for q in view["follow_up_queries"][
                :limit]))
    if view.get("stale_sources"):
        lines.append("STALE EXTERNAL SOURCES (refresh before relying on"
                     " them): %s" % "; ".join(view["stale_sources"][:limit]))
    if view.get("changed_sources"):
        lines.append("CHANGED SINCE CITED (the file differs at the revision"
                     " the stream was given; read it again): %s"
                     % "; ".join(view["changed_sources"][:limit]))
    if view.get("versions_differ"):
        lines.append("CITED AT DIFFERENT VERSIONS (packets quote different"
                     " contents of one file): %s"
                     % "; ".join(view["versions_differ"][:limit]))
    lines.append("Packets (drill-down): %s" % ", ".join(view["packet_ids"]))
    return "\n".join(lines)


def consumption_id_of(view_id, consumer, reasoning_record):
    return "ru_" + digest({"view": view_id, "consumer": consumer,
                           "reasoning": reasoning_record})[:32]


def record_consumption(plan, view_row, consumer, reasoning_record, now):
    """Record that one reasoning call of ``consumer`` (ENGINEER or
    ORCHESTRATOR) was shown this view. Returns the consumption id."""
    consumption_id = consumption_id_of(view_row["view_id"], consumer,
                                       reasoning_record)
    with plan.transaction() as cur:
        ensure(cur)
        cur.execute(
            "INSERT OR IGNORE INTO research_consumption (consumption_id,"
            " question_id, view_id, view_digest, packet_ids, consumer,"
            " reasoning_record, observed_utc) VALUES (?, ?, ?, ?, ?, ?, ?,"
            " ?)",
            (consumption_id, view_row["question_id"], view_row["view_id"],
             view_row["view_digest"], canonical(view_row["packet_ids"]),
             consumer, reasoning_record, now))
    return consumption_id


def consumptions(plan, question_id=None):
    query = "SELECT * FROM research_consumption"
    params = ()
    if question_id:
        query += " WHERE question_id = ?"
        params = (question_id,)
    return _rows(plan, query + " ORDER BY observed_utc, consumption_id",
                 params)


def views_for_reasoning(plan, objective_id=None, orchestration_id=None):
    """The newest view of each question of a run (or an objective), for a
    reasoning role's input: [(view_row, rendered)]."""
    out = []
    for q in questions(plan, objective_id=objective_id,
                       orchestration_id=orchestration_id):
        row = latest_view(plan, q["question_id"])
        if row is not None:
            out.append((row, render_view(row["view_id"], row["payload"])))
    return out


def missing_streams(plan, ro, question_row):
    """The streams of a question with no packet yet, each with the state of
    its unit (and its sequence's)."""
    have = {r["stream_id"] for r in packets(plan,
                                             question_row["question_id"])}
    out = []
    for unit in units(plan, question_row["question_id"]):
        if unit["stream_id"] in have:
            continue
        node = plan.orchestration_node(unit["node_id"]) \
            if hasattr(plan, "orchestration_node") else None
        out.append({"stream_id": unit["stream_id"],
                    "node_key": unit["node_key"],
                    "state": (node or {}).get("status") or "UNKNOWN"})
    return out


def rebuild_view(plan, ro, question_id, now, shared_model=None):
    """Build and record the question's view over every packet it has.
    Returns (view_id, view, digest)."""
    row = question(plan, question_id)
    if row is None:
        return None, None, None
    rows = packets(plan, question_id)
    view_id, view = build_view(row, rows,
                               missing=missing_streams(plan, ro, row),
                               shared_model=shared_model)
    return view_id, view, record_view(plan, view_id, view, now)


def capacity(workforce):
    """Research capacity by kind (internal, browser): total sessions, busy
    and free, over the research stream specialists."""
    out = {INTERNAL: {"capacity": 0, "busy": 0, "free": 0},
           BROWSER: {"capacity": 0, "busy": 0, "free": 0}}
    for sp in workforce.specialists():
        offers = _loads(sp["offers"], []) or []
        kinds = {STREAMS_BY_ROLE[r]["kind"] for c, r in offers
                 if c == CAPABILITY and r in STREAMS_BY_ROLE}
        if not kinds:
            continue
        total = int(_loads(sp["route"], {}).get("max_concurrent") or 1)
        busy = workforce.specialist_busy_count(sp["specialist_id"])
        for kind in kinds:
            out[kind]["capacity"] += total
            out[kind]["busy"] += min(busy, total)
            out[kind]["free"] += max(0, total - busy)
    return out


def report(plan, workforce=None, objective_ids=None):
    """The operational view of research (work order 7, phase 25): for each
    objective with research, its research budget beside its engineering
    budget; for each question, the streams requested, running and complete,
    its packets, the positions and evidence surfaces they state, the
    quality of the evidence, the view's states and who read it; research
    capacity by kind; and each stream's grounded completeness."""
    objectives = sorted(set(objective_ids or []) | {
        q["objective_id"] for q in questions(plan)}) \
        if objective_ids is None else sorted(objective_ids)
    out = {"objectives": {}, "streams": {}}
    if workforce is not None:
        out["capacity"] = capacity(workforce)
    for oid in objectives:
        qs = questions(plan, objective_id=oid)
        if not qs:
            continue
        rbid, rbudget = budget(plan, oid)
        entry = {"research_budget": {"budget_id": rbid,
                                     "limits": rbudget["limits"],
                                     "used": budget_usage(plan, oid)},
                 "engineering_budget": {
                     "limits": plan.budget_limits(oid),
                     "used": plan.budget_usage(oid)}
                 if hasattr(plan, "budget_limits") else {},
                 "questions": []}
        for q in qs:
            qid = q["question_id"]
            unit_rows = units(plan, qid)
            states = {}
            for u in unit_rows:
                node = plan.orchestration_node(u["node_id"]) \
                    if hasattr(plan, "orchestration_node") else None
                state = (node or {}).get("status") or "UNKNOWN"
                states[state] = states.get(state, 0) + 1
            rows = packets(plan, qid)
            positions, surfaces, quality = {}, {}, {}
            for row in rows:
                for resp in row["payload"].get("responses") or []:
                    positions[resp["position"]] = positions.get(
                        resp["position"], 0) + 1
                for g in row["grounding"]:
                    if g["result"] in GROUNDED:
                        surfaces[g["surface"]] = surfaces.get(
                            g["surface"], 0) + 1
                        quality[g["quality"]] = quality.get(
                            g["quality"], 0) + 1
            view = latest_view(plan, qid) or {}
            used = consumptions(plan, qid)
            entry["questions"].append({
                "question_id": qid, "question_key": q["question_key"],
                "question": q["request"].get("question"),
                "streams_requested": len(q["payload"].get("streams") or []),
                "units_by_state": states, "packets": len(rows),
                "positions": positions, "evidence_surfaces": surfaces,
                "evidence_quality": quality,
                "view_id": view.get("view_id"),
                "view_states": (view.get("payload") or {}).get("states"),
                "consumed_by": {c: sum(1 for x in used
                                       if x["consumer"] == c)
                                for c in ("ENGINEER", "ORCHESTRATOR")}})
        out["objectives"][oid] = entry
    for row in _rows(plan, "SELECT stream_id, telemetry FROM review_packets"
                           " ORDER BY rowid"):
        tele = _loads(row["telemetry"], {}) or {}
        score = (tele.get("completeness") or {}).get("score")
        s = out["streams"].setdefault(row["stream_id"],
                                      {"packets": 0, "scores": []})
        s["packets"] += 1
        if isinstance(score, (int, float)):
            s["scores"].append(score)
    for s in out["streams"].values():
        scores = s.pop("scores")
        s["mean_grounded_completeness"] = round(
            sum(scores) / len(scores), 3) if scores else None
    return out


def report_lines(rep):
    """The report in a few lines for the driver's closing summary."""
    lines = []
    cap = rep.get("capacity") or {}
    if cap.get(INTERNAL, {}).get("capacity") or \
            cap.get(BROWSER, {}).get("capacity"):
        lines.append("Research capacity: internal %d of %d free, browser %d"
                     " of %d free" % (
                         cap[INTERNAL]["free"], cap[INTERNAL]["capacity"],
                         cap[BROWSER]["free"], cap[BROWSER]["capacity"]))
    for oid, entry in sorted((rep.get("objectives") or {}).items()):
        used = entry["research_budget"]["used"]
        limits = entry["research_budget"]["limits"]
        eng = entry.get("engineering_budget") or {}
        lines.append(
            "Research of %s: %d of %d questions, %d of %d packets (its"
            " engineering budget: %s of %s contracts used)" % (
                oid, used["questions"], limits["max_questions"],
                used["packets"], limits["max_packets"],
                (eng.get("used") or {}).get("contracts", "-"),
                (eng.get("limits") or {}).get("max_contracts", "-")))
        for q in entry["questions"]:
            lines.append(
                "  %s %s: %d stream(s) asked, units %s, %d packet(s);"
                " view %s; read by Engineer %d, Delegator %d" % (
                    q["question_key"], q["question_id"],
                    q["streams_requested"], ", ".join(
                        "%s %d" % kv for kv in sorted(
                            q["units_by_state"].items())) or "none",
                    q["packets"], ", ".join(
                        "%s %d" % kv for kv in sorted(
                            (q["view_states"] or {}).items()) if kv[1])
                    or "none yet", q["consumed_by"]["ENGINEER"],
                    q["consumed_by"]["ORCHESTRATOR"]))
    return lines


def history(plan, objective_id=None):
    """What was researched before: each question with its newest view's
    states, the streams that agreed, contested subquestions and sources to
    refresh (work order 7, phase 19)."""
    out = []
    for q in questions(plan, objective_id=objective_id):
        row = latest_view(plan, q["question_id"])
        view = (row or {}).get("payload") or {}
        out.append({
            "question_id": q["question_id"], "objective_id": q[
                "objective_id"], "question": q["request"].get("question"),
            "asked_utc": q["created_utc"], "view_id": (row or {}).get(
                "view_id"), "states": view.get("states") or {},
            "agreement": [{"subquestion_id": e["subquestion_id"],
                           "state": e["state"],
                           "supporting_streams": e["supporting_streams"],
                           "sources": e["distinct_source_objects"]}
                          for e in view.get("subquestions") or []],
            "contested": [e["subquestion_id"] for e in view.get(
                "subquestions") or [] if e["state"] == CONTESTED],
            "refresh": sorted(set(view.get("stale_sources") or [])
                              | set(view.get("changed_sources") or [])
                              | set(view.get("versions_differ") or [])),
            "consumed_by": sorted({c["consumer"] for c in consumptions(
                plan, q["question_id"])})})
    return out
