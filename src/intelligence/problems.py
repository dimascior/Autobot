"""Engineering problems: what a stuck unit needs when planning cannot fix it.

Design addendum ``autobot-stuck-units-and-retention-design-20261127.md``
§22, at your words B17 ("im looking for this system to not wait for my
input") and B18 ("the prompts should be generated based on if the problems
exist that require engineering"), approved as DEC-29 to DEC-40 (B19).

**Problems (DEC-29).** A stuck unit whose cause needs engineering is an
engineering problem: every attempt failed at the provider (O5), its result
could not be certified (O7), integrity failed (O8) or verification halted
(O9). Its facts are read from records that already exist (the receipt, the
session-transcript witness, the halt entry, the Taskforce's retry record):
nothing is written to the authority plane and no receipt schema changes.

**The prompt (DEC-30).** Each problem without a recorded diagnosis files
one engineering request, on the seam the Engineer block already answers
for assessments; the answer is recorded before use and an unchanged
request is never asked again. A run with no engineering problem never
prompts the Engineer (I-29).

**The verdicts (DEC-31).** FIX, TRANSIENT, INSTRUCTION or EXTERNAL. A FIX
is recorded as a finding of the Engineer's own (role ``engineer``) that
its planning cycle sees under the standing engineering objective (DEC-32,
I-31); the Engineer's proposal, with provenance to that finding, is the
work: a finding never becomes work by itself (I-30).

**What the Delegator may do (DEC-33)** follows the problem's state. While
the Engineer diagnoses it or its fix is under way, the unit waits for
engineering and may only be retired. A fix in effect, or a TRANSIENT
answer, permits RETRY_UNIT. INSTRUCTION and EXTERNAL permit REVISE_UNIT.
An integrity-halted unit re-runs at most once, never with the specialist
whose session failed it (DEC-37). Nothing is the operator's (DEC-35).

**A fix counts once it is in effect (DEC-34, I-33).** Accepted and
published; for this repository's own code, also run by the driver
(``deployment``, DEC-38). A fix never changes a frozen authority surface.
"""

import json

from .proposals_util import canonical_json_digest
from .outcomes import (
    RETIRE_UNIT,
    RETRY_UNIT,
    REVISE_UNIT,
    WITNESS_WORDS,
    _attempts,
    _halt_entry,
    _integrity_words,
    _one,
    _receipt,
    _sequence,
    derive_outcomes,
    unit_decisions,
)

DIAGNOSIS_SHAPE = "problem-diagnosis/v1"
DIAGNOSIS_VERDICTS = ("FIX", "TRANSIENT", "INSTRUCTION", "EXTERNAL")
DIAGNOSIS_CONFIDENCE = ("low", "medium", "high")
STANDING_DIAGNOSIS_RULE_ID = "standing-diagnosis-rule/v1"
# An outcome whose cause needs engineering, and its kind of problem.
ENGINEERING_KINDS = {"O5": "execution", "O7": "evidence",
                     "O8": "integrity", "O9": "verification",
                     # DEC-41: the session's every command was refused.
                     "O16": "governance"}
# A FIX's finding is the Engineer's own diagnosis, not a specialist's.
PROBLEM_FINDING_ROLE = "engineer"
FINDING_CLASS_OF = {"execution": "implementation_defect",
                    "evidence": "verification_gap",
                    "integrity": "implementation_defect",
                    "verification": "implementation_defect",
                    "governance": "implementation_defect"}

# The standing engineering objective (DEC-32): authored once by you; its
# limits renew at each driver start (DEC-40).
STANDING_OBJECTIVE_META = "standing_engineering_objective"
STANDING_OBJECTIVE_ID = "obj-standing-engineering"
STANDING_OBJECTIVE_TEXT = (
    "Fix the engineering problems the organization's runs hit, inside the"
    " delegation. Each problem arrives as a finding of the Engineer's own"
    " diagnosis; its fix is this objective's work.")
STANDING_RENEWAL = {"max_contracts": 6, "max_repairs": 4,
                    # Not named by DEC-40: renewed at the default budget's
                    # ratio, so the six contracts can be staffed.
                    "max_attempts": 12, "max_outside_specialists": 6}
STANDING_PUBLICATIONS = 3

# The frozen authority surfaces (I-33): the Sequencer's transitions, the
# authority and receipt schemas, TaskContractRecord identity, and the
# Chapter 0 registries. Problem-driven work never changes them.
FROZEN_AUTHORITY_PATHS = (
    "src/autobot/sequencer.py",
    "src/autobot/db.py",
    "src/autobot/models.py",
    "src/autobot/journal.py",
    "src/autobot/registry.py",
    "src/autobot/principals.py",
    "src/autobot/receipts.py",
    "src/autobot/verification_receipts.py",
    "src/autobot/witnesses.py",
    "src/autobot/witness_semantics.py",
    "src/autobot/schemas_chapter3",
    "src/contract_library",
    "docs/architecture/chapter0",
)

# Session tools that are governed commands, and file tools (what the
# transcript of a session that ran no command shows instead).
GOVERNED_COMMAND_TOOLS = ("Bash", "PowerShell", "shell", "exec_command",
                          "shell_command", "local_shell")
_ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"

# A problem's states.
ASKED = "asked"
FIX_PLANNED = "fix_planned"
FIX_IN_PROGRESS = "fix_in_progress"
FIX_PUBLISHED = "fix_published"
FIX_IN_EFFECT = "fix_in_effect"
TRANSIENT = "transient"
INSTRUCTION = "instruction"
EXTERNAL = "external"
# The states in which the unit waits for engineering.
WAITING_STATES = (ASKED, FIX_PLANNED, FIX_IN_PROGRESS, FIX_PUBLISHED)
# The states in which the problem is settled for the unit.
SETTLED_STATES = (FIX_IN_EFFECT, TRANSIENT)
STATE_WORDS = {
    ASKED: "the Engineer is diagnosing it",
    FIX_PLANNED: "the Engineer is planning its fix",
    FIX_IN_PROGRESS: "its fix is under way",
    FIX_PUBLISHED: "its fix is published but not yet in effect",
    FIX_IN_EFFECT: "its fix is in effect",
    TRANSIENT: "the Engineer found nothing to fix",
    INSTRUCTION: "the Engineer found the unit's instruction caused it",
    EXTERNAL: "the Engineer found it outside what the organization may"
              " change",
}
_FIX_DONE_STATES = ("ACCEPTED", "DEPENDENCIES_RELEASED", "COMPLETED")


class ProblemContext(object):
    """What a problem's state needs beyond the stores.

    ``code_root`` and ``code_revision`` are the checkout the running
    driver's code was loaded from and the commit it is at; ``repo_path`` is
    the repository the organization publishes to. When both are one
    repository a published fix is in effect only once the running code
    contains it (DEC-38). ``publication`` says whether verified fix work
    may be published without you: a repository to publish to is
    configured and ``[deployment] self_update`` is on (DEC-35). With
    neither configured the context is the deterministic suites': a fix
    published to another repository is in effect at once."""

    def __init__(self, store=None, code_root=None, code_revision=None,
                 repo_path=None, self_update=False, staffing=None):
        self.store = store
        self.code_root = code_root
        self.code_revision = code_revision
        self.repo_path = repo_path
        self.self_update = bool(self_update)
        # PROP-46: the Taskforce's read-only staffing answer (O17), a
        # callable returning {sequence_id: wait}; None in the suites that
        # run no Taskforce.
        self.staffing = staffing
        self._self_repo = None

    def waits(self):
        return self.staffing() if self.staffing is not None else None

    @property
    def repo_is_code(self):
        """Whether the repository fixes are published to is the one the
        running driver's code comes from."""
        if self._self_repo is None:
            from . import deployment
            self._self_repo = bool(
                self.repo_path and self.code_root
                and deployment.same_repository(self.repo_path,
                                               self.code_root))
        return self._self_repo

    @property
    def publication(self):
        return bool(self.repo_path) and self.self_update

    def in_effect(self, commit):
        """Whether a published commit is in the code that runs."""
        if not commit or not self.repo_is_code:
            return True
        from . import deployment
        return deployment.is_ancestor(commit, self.code_revision,
                                      self.code_root)


# ------------------------------------------------------- the session's tools

def tool_counts(data):
    """The tools a session transcript shows it used, by name: Claude Code
    ``tool_use`` items, Codex ``function_call`` items and command items.
    None when the bytes are not a readable record (a compressed record is
    decompressed in memory when zstandard is installed)."""
    if not data:
        return None
    raw = bytes(data)
    if raw[:4] == _ZSTD_MAGIC:
        try:
            import zstandard
            raw = zstandard.ZstdDecompressor().decompress(raw)
        except Exception:
            return None
    try:
        text = raw.decode("utf-8-sig")
    except (UnicodeDecodeError, ValueError):
        return None
    counts = {}

    def count(name):
        counts[name] = counts.get(name, 0) + 1

    def walk(node, depth):
        if depth > 16:
            return
        if isinstance(node, dict):
            kind = node.get("type")
            name = node.get("name")
            if kind == "tool_use" and isinstance(name, str):
                count(name)
            elif kind in ("function_call", "custom_tool_call") and \
                    isinstance(name, str):
                count(name)
            elif kind in ("local_shell_call", "CommandExecution",
                          "commandExecution"):
                count("shell")
            for value in node.values():
                walk(value, depth + 1)
        elif isinstance(node, list):
            for value in node:
                walk(value, depth + 1)

    parsed = 0
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        parsed += 1
        walk(entry, 0)
    if not parsed:
        try:
            walk(json.loads(text), 0)
        except ValueError:
            return None
    return counts


def _session_tools(ro, store, attempt_id):
    if store is None or not attempt_id:
        return None
    row = _one(ro, "SELECT content_sha256 FROM attempt_witnesses"
                   " WHERE attempt_id = ? AND witness_kind = 'obj-13'"
                   " ORDER BY rowid DESC LIMIT 1", (attempt_id,))
    if row is None:
        return None
    try:
        return tool_counts(store.get(row["content_sha256"]))
    except Exception:
        return None


def _governed_commands(tools):
    return sum(n for name, n in (tools or {}).items()
               if name in GOVERNED_COMMAND_TOOLS)


def _tool_summary(tools, limit=6):
    items = sorted((tools or {}).items(), key=lambda kv: (-kv[1], kv[0]))
    return ", ".join("%s x%d" % (name, n) for name, n in items[:limit])


# -------------------------------------------------------------- derivation

def _retry_reason(plan, sequence_id, attempt_id):
    row = plan.conn.execute(
        "SELECT facts FROM workforce_events WHERE event_key = ?",
        ("retry_exhausted:%s:%s" % (sequence_id, attempt_id),)).fetchone()
    if row is None or not row["facts"]:
        return None
    try:
        return (json.loads(row["facts"]) or {}).get("reason")
    except ValueError:
        return None


def _integrity_details(payload, limit=8):
    out = []
    for item in list((payload or {}).get("integrity_failures") or []) + \
            list((payload or {}).get("contradictions") or []):
        if not isinstance(item, dict):
            continue
        entry = {k: item[k] for k in (
            "rule", "kind", "command_sha256", "item_id", "item_type",
            "observed_reach", "witness_kind", "tool_use_id")
            if item.get(k)}
        if entry and entry not in out:
            out.append(entry)
        if len(out) >= limit:
            break
    return out


def cause_words(kind, facts, reason=None):
    """The problem's cause in words, from its facts."""
    if kind == "evidence":
        missing = facts.get("missing_kinds") or []
        words = [WITNESS_WORDS.get(k, k) for k in missing]
        text = ("its result was produced but could not be certified:"
                " missing %s" % ", ".join(words)) if words \
            else "its evidence stayed incomplete"
        tools = facts.get("session_tools")
        if "obj-12" in missing and tools is not None:
            commands = facts.get("governed_commands") or 0
            if commands == 0:
                text += "; the session ran no governed command"
                if tools:
                    text += " (its transcript shows %s)" % _tool_summary(
                        tools)
            else:
                text += ("; the session ran %d governed command(s), but no"
                         " gate decision was matched to them" % commands)
        if "obj-13" in missing:
            text += "; no session transcript was collected"
        return text
    if kind == "integrity":
        rules = facts.get("rules") or []
        return "integrity failed: %s" % (", ".join(rules) or "unknown rule")
    if kind == "verification":
        text = "verification halted: %s" % facts.get("halt_reason")
        if facts.get("failed_assertions"):
            text += " (%s)" % ", ".join(facts["failed_assertions"])
        if (facts.get("environment") or {}).get("words"):
            # D-TF-81: the recorded environment evidence, in words.
            text += ": %s" % facts["environment"]["words"]
        return text
    if kind == "execution":
        text = "every attempt failed at the provider"
        if facts.get("last_failure"):
            text += ": %s" % str(facts["last_failure"])[:300]
        return text
    if kind == "governance":
        from .facts import commands_words
        text = ("its result was accepted, but every command its session"
                " tried was refused at the gate: %s"
                % commands_words(facts.get("commands")))
        shells = (facts.get("commands") or {}).get("shells") or []
        if shells:
            text += "; the gate named its shell %s" % ", ".join(shells)
        if facts.get("session_tools"):
            text += "; its transcript shows %s" % _tool_summary(
                facts["session_tools"])
        return text
    return reason or kind


def problem_of(plan, ro, outcome, store=None):
    """The engineering problem behind one unit outcome, or None when the
    outcome's cause is planning's (DEC-29)."""
    kind = ENGINEERING_KINDS.get((outcome or {}).get("outcome"))
    if kind is None:
        return None
    sequence_id = outcome.get("sequence_id")
    seq = _sequence(ro, sequence_id) or {}
    attempts = _attempts(ro, sequence_id) if sequence_id else []
    attempt_id = seq.get("current_attempt_id") or (
        attempts[-1]["attempt_id"] if attempts else None)
    if kind == "governance":
        # The accepted attempt: the one whose session's commands were read.
        attempt_id = outcome.get("attempt_id") or attempt_id
    call = _one(ro, "SELECT * FROM attempt_calls WHERE attempt_id = ?",
                (attempt_id,)) if attempt_id else None
    facts = {"provider": (call or {}).get("provider"),
             "call_id": (call or {}).get("call_id")}
    key = {}
    if kind in ("evidence", "integrity"):
        row, payload = _receipt(ro, store, attempt_id)
        if row is not None:
            facts["receipt"] = row.get("content_sha256")
        if kind == "evidence":
            missing = sorted(set(
                k for entry in ((payload or {}).get(
                    "completeness_by_role") or {}).values()
                for k in (entry or {}).get("missing_kinds") or []))
            facts["missing_kinds"] = missing
            tools = _session_tools(ro, store, attempt_id)
            if tools is not None:
                facts["session_tools"] = tools
                facts["governed_commands"] = _governed_commands(tools)
            key = {"missing": missing}
        else:
            facts["rules"] = _integrity_words(payload)
            facts["details"] = _integrity_details(payload)
            key = {"rules": facts["rules"]}
    elif kind == "governance":
        from .facts import commands_of
        facts["commands"] = commands_of(ro, store, attempt_id)
        tools = _session_tools(ro, store, attempt_id)
        if tools is not None:
            facts["session_tools"] = tools
        key = {"attempt": attempt_id}
    elif kind == "verification":
        entry = _halt_entry(ro, sequence_id) or {}
        entry_facts = entry.get("facts") or {}
        facts["halt_reason"] = entry_facts.get("reason") or "unknown"
        failed = entry_facts.get("failed_assertion_ids")
        if failed:
            facts["failed_assertions"] = sorted(failed)
        if facts["halt_reason"] == "env_mismatch" and attempt_id:
            # D-TF-81: what the environment evidence says differed, beside
            # the halt's bare reason; the evidence is not the diagnosis.
            from . import environment
            evidence = environment.evidence_of(plan, environment.HALT,
                                               attempt_id)
            if evidence is not None:
                facts["environment"] = {
                    "evidence_id": evidence["evidence_id"],
                    "verdict": evidence["verdict"],
                    "words": environment.halt_words(evidence),
                    # Phase 12: the deterministic facts, structured, with
                    # the code's classification apart from any diagnosis.
                    "facts": environment.engineer_facts(evidence)}
        key = {"halt": facts["halt_reason"]}
    else:
        facts["attempts"] = [{"attempt_id": a["attempt_id"],
                              "state": a["state"]} for a in attempts[-4:]]
        why = _retry_reason(plan, sequence_id, attempt_id)
        if why:
            facts["last_failure"] = str(why)[:600]
        key = {"attempt": attempt_id}
    identity = {"kind": kind, "node": outcome["node_id"],
                "sequence": sequence_id, "attempt": attempt_id}
    identity.update(key)
    node = plan.orchestration_node(outcome["node_id"]) or {}
    return {"problem_id": "ep_" + canonical_json_digest(identity)[:32],
            "kind": kind,
            "node_id": outcome["node_id"],
            "node_key": outcome.get("node_key"),
            "orchestration_id": node.get("orchestration_id"),
            "outcome": outcome["outcome"],
            "reason": outcome.get("reason"),
            "sequence_id": sequence_id,
            "attempt_id": attempt_id,
            "facts": facts,
            "cause": cause_words(kind, facts, outcome.get("reason"))}


# --------------------------------------------------- the Engineer's request

def problem_request(problem):
    """The engineering request for one problem (DEC-30): the same problem
    always names the same request, so filing it again files nothing."""
    identity = {"problem": problem["problem_id"], "shape": DIAGNOSIS_SHAPE}
    context = {k: problem.get(k) for k in (
        "problem_id", "kind", "node_key", "outcome", "reason",
        "sequence_id", "attempt_id", "facts", "cause")}
    return {"request_id": "er_" + canonical_json_digest(identity)[:32],
            "node_id": problem["node_id"],
            "orchestration_id": problem.get("orchestration_id"),
            "question": problem["cause"],
            "resource_context": json.dumps(context, sort_keys=True,
                                           default=str),
            "required_decision_shape": DIAGNOSIS_SHAPE}


def file_problem_request(plan, cur, request, now):
    plan.create_engineering_binding(
        cur, request["request_id"], request["node_id"],
        request["orchestration_id"], request["question"], now,
        resource_context=request["resource_context"],
        required_decision_shape=DIAGNOSIS_SHAPE)


def diagnosis_view(objective_text, orchestration_id, items, repository=None,
                   standing_objective=None):
    """What the Engineer is shown for one batch of problems: each problem
    with its unit's instruction, the run's objective as context, the
    repository, the standing objective a FIX goes to, and the frozen
    authority surfaces. ``items`` is ``[(problem, node)]``."""
    if repository is not None and not isinstance(
            repository, (str, dict, list)):
        repository = str(repository)
    return {
        "shape": DIAGNOSIS_SHAPE,
        "objective": objective_text,
        "orchestration_id": orchestration_id,
        "repository": repository,
        "standing_objective": standing_objective,
        "frozen_authority_paths": list(FROZEN_AUTHORITY_PATHS),
        "problems": [{
            "problem_id": problem["problem_id"],
            "kind": problem["kind"],
            "unit": problem.get("node_key"),
            "unit_title": node.get("title"),
            "unit_instruction": (node.get("description") or "")[:4000],
            "work_profile": node.get("work_profile"),
            "outcome": problem["outcome"],
            "cause": problem["cause"],
            "facts": problem["facts"],
        } for problem, node in items],
    }


def touches_frozen_surface(paths, surfaces=FROZEN_AUTHORITY_PATHS):
    """The frozen authority surfaces a set of repository paths touches: a
    path that is one, lies inside one, or contains one."""
    hits = []
    for raw in paths or []:
        path = str(raw).replace("\\", "/").strip().strip("/")
        if path.startswith("./"):
            path = path[2:]
        if not path:
            continue
        for frozen in surfaces:
            if path == frozen or path.startswith(frozen + "/") or \
                    frozen.startswith(path + "/"):
                if frozen not in hits:
                    hits.append(frozen)
    return hits


_FORBIDDEN_KEYS = ("provider", "model", "route", "specialist",
                   "specialist_id", "specialist_handle", "handle")


def validate_diagnosis(raw, problem_ids):
    """One ``problem-diagnosis/v1`` answer, normalized: ``(diagnosis,
    None)``, or ``(None, problem)`` saying what makes it unusable. A FIX
    that would change a frozen authority surface is EXTERNAL (I-33)."""
    if not isinstance(raw, dict):
        return None, "a diagnosis is not an object"
    problem_id = raw.get("problem_id")
    if problem_id not in problem_ids:
        return None, "a diagnosis names unknown problem %r" % (problem_id,)
    verdict = raw.get("verdict")
    if verdict not in DIAGNOSIS_VERDICTS:
        return None, ("problem %s: verdict must be one of %s"
                      % (problem_id, ", ".join(DIAGNOSIS_VERDICTS)))
    diagnosis = raw.get("diagnosis")
    if not (isinstance(diagnosis, str) and diagnosis.strip()):
        return None, ("problem %s: a diagnosis says what caused it"
                      % problem_id)
    named = [key for key in _FORBIDDEN_KEYS if raw.get(key)]
    if named:
        return None, ("problem %s names %s: a diagnosis names no provider,"
                      " model, specialist or route"
                      % (problem_id, ", ".join(named)))
    out = {"problem_id": problem_id, "verdict": verdict,
           "diagnosis": diagnosis.strip()[:4000]}
    confidence = raw.get("confidence")
    if confidence in DIAGNOSIS_CONFIDENCE:
        out["confidence"] = confidence
    if verdict == "FIX":
        fix = raw.get("fix")
        if not isinstance(fix, dict) or not (
                isinstance(fix.get("summary"), str)
                and fix["summary"].strip()):
            return None, ("problem %s: a FIX says what to change in"
                          " fix.summary" % problem_id)
        paths = fix.get("affected_paths") or []
        if not (isinstance(paths, list)
                and all(isinstance(p, str) and p for p in paths)):
            return None, ("problem %s: fix.affected_paths is a list of"
                          " repository paths" % problem_id)
        acceptance = fix.get("acceptance") or []
        if isinstance(acceptance, str):
            acceptance = [acceptance]
        out["fix"] = {"summary": fix["summary"].strip()[:4000],
                      "affected_paths": list(paths),
                      "acceptance": [str(a)[:1000] for a in acceptance
                                     if a][:12]}
        frozen = touches_frozen_surface(paths)
        if frozen:
            out["verdict"] = "EXTERNAL"
            out["converted_from"] = "FIX"
            out["external"] = ("the fix would change a frozen authority"
                               " surface (%s)" % ", ".join(frozen))
    elif verdict == "INSTRUCTION":
        issue = raw.get("instruction_issue")
        if isinstance(issue, str) and issue.strip():
            out["instruction_issue"] = issue.strip()[:2000]
    elif verdict == "EXTERNAL":
        external = raw.get("external")
        if not (isinstance(external, str) and external.strip()):
            return None, ("problem %s: an EXTERNAL diagnosis says what is"
                          " outside in external" % problem_id)
        out["external"] = external.strip()[:2000]
    return out, None


def standing_diagnosis_rule(view):
    """The standing diagnosis rule: a policy that does not reason about
    problems (the deterministic policies of the test suites) lets each
    unit run again, within the run's limits. A reasoning policy diagnoses
    for itself."""
    return [{"problem_id": p["problem_id"], "verdict": "TRANSIENT",
             "diagnosis": "no reasoning Engineer diagnosed it: the standing"
                          " rule lets the unit run again within the run's"
                          " limits",
             "rule": STANDING_DIAGNOSIS_RULE_ID}
            for p in view.get("problems", [])]


def diagnosis_note(item):
    """What the Delegator is told of a diagnosis, in a few words."""
    note = item.get("diagnosis") or ""
    if item.get("external"):
        note = "%s: %s" % (item["external"], note)
    elif item.get("instruction_issue"):
        note = "%s: %s" % (item["instruction_issue"], note)
    elif item.get("fix"):
        note = "%s; fix: %s" % (note, item["fix"]["summary"])
    return note[:600]


def fix_finding(problem, item, standing_objective_id, objective_id=None):
    """The finding a FIX is recorded as (DEC-31): the Engineer's own
    diagnosis, bound to the stuck attempt, for the standing objective's
    planning to act on (I-30)."""
    fix = item.get("fix") or {}
    paths = fix.get("affected_paths") or []
    statement = (
        "Engineering problem %s, for the standing engineering objective"
        " %s: unit %s of run %s%s is stuck: %s. The Engineer's diagnosis:"
        " %s. The fix: %s." % (
            problem["problem_id"], standing_objective_id,
            problem.get("node_key"), problem.get("orchestration_id"),
            " (objective %s)" % objective_id if objective_id else "",
            problem["cause"], item.get("diagnosis"), fix.get("summary")))
    follow_up = fix.get("summary") or ""
    if paths:
        follow_up += "\nAffected paths: %s" % ", ".join(paths)
    if fix.get("acceptance"):
        follow_up += "\nAcceptance: %s" % "; ".join(fix["acceptance"])
    refs = [problem["facts"]["receipt"]] \
        if (problem.get("facts") or {}).get("receipt") else []
    return {"attempt_id": problem.get("attempt_id") or problem["sequence_id"],
            "sequence_id": problem["sequence_id"],
            "call_id": (problem.get("facts") or {}).get("call_id"),
            "role": PROBLEM_FINDING_ROLE,
            "finding_class": FINDING_CLASS_OF.get(problem["kind"],
                                                  "implementation_defect"),
            "affected_component": ", ".join(paths)[:500] or problem["kind"],
            "significance": "high",
            "confidence": item.get("confidence") or "medium",
            "relation_to_requirement": "within",
            "statement": statement[:4000],
            "suggested_follow_up": follow_up[:4000],
            "evidence_refs": refs}


# ---------------------------------------------------------- a problem's state

def diagnosis_of(plan, problem):
    """The adopted diagnosis's route metadata for one problem, or None
    while the Engineer has not answered."""
    from .engineer import adopted_verdict
    return adopted_verdict(plan.engineering_request(
        problem_request(problem)["request_id"]))


def _fix_work(plan, finding_id):
    """The proposals the Engineer made for one FIX finding (provenance to
    it), oldest first."""
    out = []
    for row in plan.conn.execute(
            "SELECT * FROM proposals WHERE body LIKE ?"
            " ORDER BY created_utc, rowid",
            ("%" + finding_id + "%",)).fetchall():
        entry = dict(row)
        try:
            body = json.loads(entry.get("body") or "{}")
        except ValueError:
            continue
        if finding_id in ((body.get("provenance") or {}).get("findings")
                          or []) and entry.get("class") != "OPEN_PROJECT":
            out.append(entry)
    return out


def _published_commit(ro, sequence_id):
    row = _one(ro, "SELECT new_value FROM effect_intents WHERE sequence_id"
                   " = ? AND new_value IS NOT NULL ORDER BY created_utc"
                   " DESC, rowid DESC LIMIT 1", (sequence_id,))
    return (row or {}).get("new_value")


def _self_update_failure(plan, commit):
    row = plan.conn.execute(
        "SELECT facts FROM workforce_events WHERE event_kind ="
        " 'self_update_failed' AND subject_id = ? ORDER BY event_id DESC"
        " LIMIT 1", (commit,)).fetchone()
    if row is None:
        return None
    try:
        return (json.loads(row["facts"] or "{}") or {}).get("reason") or \
            "the start-up self-check failed"
    except ValueError:
        return "the start-up self-check failed"


def _state(name, verdict=None, note=None, **extra):
    out = {"state": name, "words": STATE_WORDS[name]}
    if verdict:
        out["verdict"] = verdict
    if note:
        out["note"] = str(note)[:600]
    out.update(extra)
    return out


def fix_state(plan, ro, finding_id, context=None):
    """Where one FIX's work stands (DEC-34)."""
    context = context or ProblemContext()
    work = _fix_work(plan, finding_id)
    if not work:
        return _state(FIX_PLANNED, "FIX")
    admitted = [w for w in work if w.get("sequence_id")
                and w.get("status") in ("ADMITTED", "DUPLICATE")]
    if not admitted:
        queued = [w for w in work if w.get("status") == "QUEUED_FOR_YOU"]
        if queued:
            return _state(EXTERNAL, "FIX",
                          "the fix lies outside the delegation, so it was"
                          " queued, not run")
        refused = [w for w in work if w.get("status") in (
            "REJECTED", "REFUSED", "CLOSED")]
        if refused:
            return _state(EXTERNAL, "FIX",
                          "the fix could not be admitted: %s"
                          % (refused[-1].get("note") or "refused"))
        return _state(FIX_PLANNED, "FIX")
    sequences = []
    for w in admitted:
        seq = _sequence(ro, w["sequence_id"]) or {}
        sequences.append((w["sequence_id"], seq.get("state")))
    unfinished = [(s, st) for s, st in sequences
                  if st not in _FIX_DONE_STATES]
    if unfinished:
        waiting = [s for s, st in unfinished if st == "VERIFIED"]
        if waiting and not context.publication:
            return _state(
                EXTERNAL, "FIX",
                "the fix is verified, but publishing it is not set up"
                " (a repository to publish to and [deployment]"
                " self_update): sequence %s waits for your permit"
                % waiting[0], fix_sequences=[s for s, _st in sequences])
        return _state(FIX_IN_PROGRESS, "FIX",
                      ", ".join("%s %s" % (s[:16], st)
                                for s, st in unfinished),
                      fix_sequences=[s for s, _st in sequences])
    commits = [c for c in (_published_commit(ro, s) for s, _st in sequences)
               if c]
    pending = [c for c in commits if not context.in_effect(c)]
    if pending:
        failure = _self_update_failure(plan, pending[-1])
        if failure:
            return _state(EXTERNAL, "FIX",
                          "the published fix %s failed the driver's"
                          " start-up check: %s" % (pending[-1][:12],
                                                   failure),
                          commits=commits)
        return _state(FIX_PUBLISHED, "FIX",
                      "published as %s; it takes effect when the driver"
                      " runs that revision" % ", ".join(
                          c[:12] for c in pending), commits=commits,
                      pending_commits=pending)
    return _state(FIX_IN_EFFECT, "FIX", commits=commits)


def problem_state(plan, ro, problem, context=None):
    """Where one problem stands: asked, its fix's progress, or the
    Engineer's settled answer."""
    meta = diagnosis_of(plan, problem)
    if not meta:
        return _state(ASKED)
    verdict = meta.get("verdict")
    note = meta.get("note")
    if verdict == "TRANSIENT":
        return _state(TRANSIENT, verdict, note)
    if verdict == "INSTRUCTION":
        return _state(INSTRUCTION, verdict, note)
    if verdict == "EXTERNAL":
        return _state(EXTERNAL, verdict, note)
    if verdict == "FIX":
        finding_id = meta.get("finding_id")
        if not finding_id:
            return _state(EXTERNAL, verdict,
                          "no standing engineering objective is set, so the"
                          " fix cannot be planned (objectives --standing"
                          " sets it)")
        state = fix_state(plan, ro, finding_id, context)
        if note and "note" not in state:
            state["note"] = str(note)[:600]
        state["finding_id"] = finding_id
        return state
    return _state(ASKED)


# ------------------------------------------------------ what it permits

def integrity_retries(plan, node_id):
    """The Delegator's applied re-runs of a unit halted for integrity."""
    return [d for d in unit_decisions(plan, node_id, classes=(RETRY_UNIT,))
            if d["body"].get("outcome") == "O8"]


def excluded_specialists(plan, node_id):
    """The specialists a unit's re-runs may not be staffed with: those whose
    session failed integrity (DEC-37)."""
    out = []
    for decision in integrity_retries(plan, node_id):
        for sid in (decision["body"].get("effect") or {}).get(
                "exclude_specialists") or []:
            if sid not in out:
                out.append(sid)
    return out


def specialists_of(plan, sequence_id):
    """The specialists whose sessions worked on one sequence."""
    return sorted(set(r["specialist_id"] for r in plan.conn.execute(
        "SELECT specialist_id FROM project_assignments WHERE sequence_id"
        " = ? AND specialist_id IS NOT NULL", (sequence_id,)).fetchall()))


def permits_for(outcome_kind, state, integrity_retried=False):
    """DEC-33, DEC-37: the decisions a stuck unit permits, from its
    problem's state."""
    if state in WAITING_STATES:
        return (RETIRE_UNIT,)
    if state in SETTLED_STATES:
        if outcome_kind == "O8" and integrity_retried:
            return (REVISE_UNIT, RETIRE_UNIT)
        return (RETRY_UNIT, RETIRE_UNIT)
    return (REVISE_UNIT, RETIRE_UNIT)


def summary(problem, state):
    """A problem as the Delegator's view and the closing report show it."""
    out = {"problem_id": problem["problem_id"], "kind": problem["kind"],
           "cause": problem["cause"], "state": state["state"],
           "words": state["words"],
           "provider": (problem.get("facts") or {}).get("provider")}
    for key in ("verdict", "note", "finding_id", "pending_commits"):
        if state.get(key):
            out[key] = state[key]
    return out


def with_problems(plan, ro, outcomes, context=None):
    """Each outcome with its engineering problem and the decisions the
    problem's state permits. Nothing in an outcome is the operator's
    (DEC-35)."""
    context = context or ProblemContext()
    out = []
    for outcome in outcomes:
        outcome = dict(outcome)
        outcome["yours"] = None
        problem = problem_of(plan, ro, outcome, context.store)
        if problem is not None:
            state = problem_state(plan, ro, problem, context)
            outcome["problem"] = summary(problem, state)
            outcome["permits"] = list(permits_for(
                outcome["outcome"], state["state"],
                bool(integrity_retries(plan, outcome["node_id"]))))
        out.append(outcome)
    return out


def stuck_outcomes(plan, ro, nodes, context=None):
    """Every stuck unit of one run, with its problem (DEC-15, DEC-33)."""
    context = context or ProblemContext()
    return with_problems(plan, ro, derive_outcomes(
        plan, ro, nodes, context.store, waits=context.waits()), context)


def run_problems(plan, ro, orchestration_id, context=None):
    """Every engineering problem filed for one run, rebuilt from its
    request, with its state, oldest first."""
    out = []
    for row in plan.conn.execute(
            "SELECT * FROM orchestration_engineering_bindings"
            " WHERE orchestration_id = ? AND required_decision_shape = ?"
            " ORDER BY created_utc, rowid",
            (orchestration_id, DIAGNOSIS_SHAPE)).fetchall():
        try:
            problem = json.loads(row["resource_context"] or "{}")
        except ValueError:
            continue
        if not problem.get("problem_id"):
            continue
        problem["node_id"] = row["node_id"]
        problem["orchestration_id"] = orchestration_id
        state = problem_state(plan, ro, problem, context)
        entry = summary(problem, state)
        entry["node_key"] = problem.get("node_key")
        out.append(entry)
    return out


def open_problems(plan, ro, orchestration_id, context=None):
    """The run's problems a new unit could still hit: not settled for
    good (PROP-29's list, so a substitute is an informed choice)."""
    return [p for p in run_problems(plan, ro, orchestration_id, context)
            if p["state"] not in SETTLED_STATES]


# -------------------------------------------- the standing engineering objective

def standing_objective(plan):
    """The standing engineering objective's id, while it is ACTIVE."""
    row = plan.conn.execute(
        "SELECT value FROM meta WHERE key = ?",
        (STANDING_OBJECTIVE_META,)).fetchone()
    if row is None:
        return None
    objective = plan.objective(row["value"])
    if objective is None or objective.get("status") != "ACTIVE":
        return None
    return objective["objective_id"]


def is_standing(plan, objective_id):
    return bool(objective_id) and objective_id == standing_objective(plan)


def ensure_standing_objective(plan, now, authored_by="operator",
                              objective_id=STANDING_OBJECTIVE_ID,
                              text=STANDING_OBJECTIVE_TEXT):
    """Author the standing engineering objective (DEC-32; cap-01 stays
    yours: you run this). It is consumed at once, so it never wakes the
    Engineer by itself: only a problem does (I-29). Returns (id, created)."""
    existing = standing_objective(plan)
    if existing is not None:
        return existing, False
    plan.add_objective(objective_id, text, authored_by, now)
    with plan.transaction() as cur:
        cur.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                    (STANDING_OBJECTIVE_META, objective_id))
        sentinel = plan.orchestration_sentinel_cycle()
        if sentinel is not None:
            plan.consume_objectives(cur, [objective_id], sentinel)
    renew_standing_limits(plan, now)
    return objective_id, True


def renew_standing_limits(plan, now):
    """DEC-40: the standing objective's limits, renewed at each driver
    start: what it has used plus the standing allowance. Returns the
    limits now in force, or None without a standing objective."""
    objective_id = standing_objective(plan)
    if objective_id is None:
        return None
    limits = dict(plan.budget_limits(objective_id))
    used = plan.budget_usage(objective_id)
    for key, allowance in STANDING_RENEWAL.items():
        limits[key] = used[key[len("max_"):]] + allowance
    return plan.set_budget(objective_id, now, set_by="standing-rule/DEC-40",
                           **limits)


# ------------------------------------ the standing scope (work order 5, §9)
#
# Work order 5 (2026-12-03), sections 9, 10, 11 and 23. The standing
# engineering objective is bound to Autobot's own repository by a recorded
# scope, and receives, besides the engineering problems its runs hit
# (DEC-29 to DEC-34), the implementation defects in Autobot itself that the
# Engineer proposes as objectives of their own:
# - A self-repair goal still enters through an ObjectiveCandidate and the
#   deterministic admission (candidates.admit_candidates): it is minted (or
#   linked) as an objective of its own, with its own declared realization,
#   budget and review, and its findings keep their owner.
# - The standing objective then RECEIVES it: one receipt per candidate,
#   under the rule below, recorded append-only (``standing_receipts``).
# - Received work is eligible for the standing publication allowance
#   (taskforce._standing_permit), bounded by the scope's repository and
#   target ref, the allowance's count and the frozen configuration; nobody
#   who reasons (Engineer, Delegator) can grant or widen it.
# - A received fix is put in effect (DEC-38) only once its objective is
#   FULFILLED: its independent review accepted it.
# - D-TF-101 (work order 5, sections 8, 11 and 22): the standing allowance
#   publishes only a candidate an independent review accepted. A review of a
#   source change of this work therefore examines the verified candidate,
#   before it is published (``review_before_publication``); elsewhere a
#   review follows its work's acceptance, which for a source change is its
#   publication.
# - D-TF-102 (work order 5, sections 10, 23 and 29): a received objective's
#   unit may change whatever the delegation covers, and the delegation covers
#   the frozen authority surfaces. The allowance therefore reads the paths
#   the candidate itself changes and publishes none that is one
#   (``standing_excluded_paths``): that publication is your own word's.

STANDING_SCOPE_META = "standing_engineering_scope"
STANDING_ADMISSION_RULE_ID = "standing-admission/v1"
REVIEW_BEFORE_PUBLICATION = "review-before-publication/v1"
# The finding classes of a defect in Autobot itself (findings.py).
STANDING_FINDING_CLASSES = ("implementation_defect", "verification_gap")
# A fix plans its change and its independent review: never DIRECT, which is
# read-only work with no planner.
STANDING_FIX_REALIZATIONS = ("ORCHESTRATOR_ELEVATED", "ENGINEER_ELEVATED")
STANDING_RECEIPTS_DDL = (
    """CREATE TABLE IF NOT EXISTS standing_receipts (
        receipt_id TEXT PRIMARY KEY,
        standing_objective_id TEXT NOT NULL,
        candidate_id TEXT NOT NULL UNIQUE,
        objective_id TEXT NOT NULL,
        finding_ids TEXT NOT NULL,
        component TEXT NOT NULL,
        rule TEXT NOT NULL,
        scope_sha256 TEXT NOT NULL,
        created_utc TEXT NOT NULL)""",
)


def repository_identity(repo, ref="refs/heads/main"):
    """Autobot's repository identity, apart from any checkout's path: the
    root commits of ``ref``'s history (every clone and worktree of the one
    repository shares them), and the checkout's shared git directory."""
    from . import deployment
    code, out, _err = deployment._git(repo, ["rev-list", "--max-parents=0",
                                             ref])
    roots = sorted(out.split()) if code == 0 and out else []
    common = deployment.common_dir(repo)
    return {"root_commits": roots, "common_dir": str(common) if common
            else None}


def standing_scope_record(repo_path, canonical_ref="refs/heads/main",
                          repository_id="autobot"):
    """The standing objective's scope (work order 5, section 9): what it
    is, what it receives, and what its work may publish and deploy."""
    from .closure import CHANGE_REVIEW_POLICY, ENGINEERING_REVIEW_POLICY
    identity = repository_identity(repo_path, canonical_ref)
    return {
        "objective_id": STANDING_OBJECTIVE_ID,
        "purpose": "receive Engineer-owned implementation defects and"
                   " engineering problems involving Autobot itself; plan"
                   " bounded corrective work under registered budgets and"
                   " completion policies",
        "repository": {"repository_id": repository_id,
                       "root_commits": identity["root_commits"],
                       "path": str(repo_path),
                       "common_dir": identity["common_dir"],
                       "canonical_ref": canonical_ref},
        "admission": {"rule": STANDING_ADMISSION_RULE_ID,
                      "engineering_problems": "DEC-29 to DEC-34: the"
                                              " Engineer's FIX diagnosis,"
                                              " its own finding",
                      "candidates": {
                          "proposers": ["ENGINEER"],
                          "finding_classes": list(STANDING_FINDING_CLASSES),
                          "realizations": list(STANDING_FIX_REALIZATIONS),
                          "component": "a relative path in the repository,"
                                       " outside every frozen authority"
                                       " surface (I-33)",
                          "excluded_paths": list(FROZEN_AUTHORITY_PATHS)}},
        "budget": {"renewal": dict(STANDING_RENEWAL), "rule": "DEC-40"},
        "review": {"engineering": ENGINEERING_REVIEW_POLICY,
                   "orchestrated": CHANGE_REVIEW_POLICY,
                   "publication": REVIEW_BEFORE_PUBLICATION,
                   "received": "a received fix is published only once an"
                               " independent review of its verified"
                               " candidate accepted it, and put in effect"
                               " only once its objective is FULFILLED"},
        "fulfillment": "each received objective's own"
                       " (closure.fulfillment_of, engineering-review/v1 or"
                       " change-review/v1);"
                       " the standing objective itself stays ACTIVE",
        "deployment": {"publications_per_driver_start":
                       STANDING_PUBLICATIONS,
                       "requires": "[deployment] self_update and a"
                                   " repository to publish to (DEC-35),"
                                   " the scope's repository and target ref",
                       "restart": "DEC-38: a checked restart of a clean"
                                  " checkout of the canonical ref"}}


def _scope_digest(scope):
    return "sha256:" + canonical_json_digest(scope)


def standing_scope(plan):
    """The recorded scope of the standing objective, or None."""
    row = plan.conn.execute("SELECT value FROM meta WHERE key = ?",
                            (STANDING_SCOPE_META,)).fetchone()
    if row is None:
        return None
    try:
        return json.loads(row["value"])
    except ValueError:
        return None


def record_standing_scope(plan, scope, now):
    """Record the standing objective's scope (the operator's word, cap-01).
    Each scope recorded is also a workforce event, so the scopes the
    objective has had stay readable. Returns the scope's digest."""
    digest = _scope_digest(scope)
    with plan.transaction() as cur:
        cur.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                    (STANDING_SCOPE_META,
                     json.dumps(scope, sort_keys=True)))
        plan.emit_workforce_event(
            cur, "standing_scope:%s" % digest, "standing_scope",
            scope.get("objective_id") or STANDING_OBJECTIVE_ID,
            {"scope_sha256": digest, "scope": scope}, now)
    return digest


def _repository_path(component):
    """Whether a candidate's component is a path inside the repository."""
    if not component or ":" in component or component.startswith("/"):
        return False
    return ".." not in component.split("/")


def _frozen_surface(component):
    return any(component == p or component.startswith(p + "/")
               for p in FROZEN_AUTHORITY_PATHS)


def standing_receives(plan, row):
    """Whether the standing objective receives one admitted candidate
    (``standing-admission/v1``). Returns (scope, None) when it does, else
    (None, why not)."""
    standing = standing_objective(plan)
    scope = standing_scope(plan)
    if standing is None or not scope:
        return None, "no standing objective with a recorded scope"
    if row.get("status") not in ("MINTED", "LINKED") or \
            not row.get("objective_id"):
        return None, "the candidate was not admitted"
    if row["objective_id"] == standing:
        return None, "the candidate is the standing objective itself"
    rule = ((scope.get("admission") or {}).get("candidates") or {})
    if row.get("created_by_role") not in rule.get("proposers", ()):
        return None, "proposed by %s" % row.get("created_by_role")
    if row.get("proposed_realization") not in rule.get("realizations", ()):
        return None, "declared %s, which plans no change and review" % (
            row.get("proposed_realization"))
    try:
        target = json.loads(row.get("target") or "{}") or {}
        finding_ids = json.loads(row.get("finding_ids") or "[]") or []
    except ValueError:
        return None, "the candidate's target or findings do not read"
    component = target.get("component") or ""
    if not _repository_path(component):
        return None, "its component %r is not a path in the repository" % (
            component)
    if _frozen_surface(component):
        return None, "its component %s is a frozen authority surface" % (
            component)
    classes = set()
    for finding_id in finding_ids:
        found = plan.conn.execute("SELECT finding_class FROM findings WHERE"
                                  " finding_id = ?", (finding_id,)).fetchone()
        if found is not None:
            classes.add(found["finding_class"])
    if not classes & set(rule.get("finding_classes", ())):
        return None, "no finding of a class it receives (%s)" % ", ".join(
            sorted(c or "none" for c in classes))
    return scope, None


def receive_candidate(plan, row, now, cur=None):
    """Record the standing objective's receipt of one admitted candidate,
    once. Returns the receipt, or None when the rule does not receive it.
    Given ``cur``, the receipt is part of that transaction (D-TF-107: the
    one that decides the candidate); else it is one of its own."""
    if cur is None:
        with plan.transaction() as own:
            return receive_candidate(plan, row, now, own)
    scope, _why = standing_receives(plan, row)
    if scope is None:
        return None
    standing = standing_objective(plan)
    target = json.loads(row.get("target") or "{}") or {}
    receipt = {
        "receipt_id": "sr_" + canonical_json_digest(
            {"candidate": row["candidate_id"],
             "objective": row["objective_id"]})[:32],
        "standing_objective_id": standing,
        "candidate_id": row["candidate_id"],
        "objective_id": row["objective_id"],
        "finding_ids": sorted(json.loads(row.get("finding_ids") or "[]")),
        "component": target.get("component") or "",
        "rule": STANDING_ADMISSION_RULE_ID,
        "scope_sha256": _scope_digest(scope),
        "created_utc": now}
    for ddl in STANDING_RECEIPTS_DDL:
        cur.execute(ddl)
    cur.execute(
        "INSERT OR IGNORE INTO standing_receipts (receipt_id,"
        " standing_objective_id, candidate_id, objective_id,"
        " finding_ids, component, rule, scope_sha256, created_utc)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (receipt["receipt_id"], standing, receipt["candidate_id"],
         receipt["objective_id"], json.dumps(receipt["finding_ids"]),
         receipt["component"], receipt["rule"], receipt["scope_sha256"],
         now))
    plan.emit_workforce_event(
        cur, "standing_receipt:%s" % receipt["receipt_id"],
        "standing_receipt", receipt["objective_id"],
        dict(receipt), now)
    return receipt


def standing_receipts(plan, objective_id=None):
    try:
        if objective_id is None:
            rows = plan.conn.execute("SELECT * FROM standing_receipts ORDER"
                                     " BY created_utc, receipt_id")
        else:
            rows = plan.conn.execute("SELECT * FROM standing_receipts WHERE"
                                     " objective_id = ? ORDER BY created_utc,"
                                     " receipt_id", (objective_id,))
        return [dict(r) for r in rows.fetchall()]
    except Exception:
        return []


def standing_eligible(plan, objective_id):
    """Why an objective's verified work may use the standing publication
    allowance: "standing" for the standing objective's own work, the
    receipt id for an objective it received, else None."""
    if is_standing(plan, objective_id):
        return "standing"
    if standing_objective(plan) is None:
        return None
    receipts = standing_receipts(plan, objective_id)
    return receipts[0]["receipt_id"] if receipts else None


def review_before_publication(plan, objective_id):
    """D-TF-101: whether a review of a source change of this objective
    examines the verified candidate before it is published. It does in the
    standing objective's work and the work it received, under a recorded
    scope that states the rule. Read from durable state alone, so a restart
    and a replay answer the same."""
    scope = standing_scope(plan) or {}
    if (scope.get("review") or {}).get("publication") != \
            REVIEW_BEFORE_PUBLICATION:
        return False
    return standing_eligible(plan, objective_id) is not None


def standing_excluded_paths(scope):
    """The paths the standing allowance never publishes (I-33): the frozen
    authority surfaces as this code names them, and as the recorded scope
    does, so neither list loses a surface the other names."""
    named = ((((scope or {}).get("admission") or {}).get("candidates") or {})
             .get("excluded_paths") or [])
    out = list(FROZEN_AUTHORITY_PATHS)
    out += [p for p in named if isinstance(p, str) and p not in out]
    return out


def scope_holds(scope, repo_path, target_ref):
    """Whether a publication stays inside the standing scope: the
    repository it goes to is the scope's (by its root commits) and its
    target is the scope's canonical ref. Returns (ok, why)."""
    repository = (scope or {}).get("repository") or {}
    if not repository:
        return False, "no recorded scope"
    if target_ref != repository.get("canonical_ref"):
        return False, "target %s is not the scope's %s" % (
            target_ref, repository.get("canonical_ref"))
    roots = repository_identity(repo_path, target_ref)["root_commits"]
    if not roots or roots != repository.get("root_commits"):
        return False, "the repository %s is not the scope's" % repo_path
    return True, None


def received_publications(plan, ro, context=None):
    """Each commit the standing objective's received objectives published
    that the running code does not hold yet, with whether its objective is
    FULFILLED (its review accepted it): the fixes DEC-38 may put in effect.
    """
    from .candidates import objective_fulfillment
    from .closure import FULFILLED
    context = context or ProblemContext()
    out = []
    for receipt in standing_receipts(plan):
        fulfilled = objective_fulfillment(
            plan, receipt["objective_id"]).get("fulfillment") == FULFILLED
        for row in plan.conn.execute(
                "SELECT DISTINCT sequence_id FROM proposals WHERE"
                " objective_id = ? AND sequence_id IS NOT NULL",
                (receipt["objective_id"],)).fetchall():
            commit = _published_commit(ro, row["sequence_id"])
            if commit and not context.in_effect(commit):
                out.append({"receipt_id": receipt["receipt_id"],
                            "objective_id": receipt["objective_id"],
                            "sequence_id": row["sequence_id"],
                            "commit": commit, "fulfilled": fulfilled})
    return out
