"""Review evidence: observations, grounding, obligations and policies
(work order 6; D-TF-114 to D-TF-116).

A review has three parts, kept apart:

- **ReviewObservation**: a fact the reviewer says it saw, bound to an exact
  place (an ``EvidenceLocator``: domain, version, object, location) and to
  the SHA-256 of the exact bytes there, or the quoted text. Facts are
  checked here, deterministically, against the revision under review.
- **ReviewFinding**: the reviewer's engineering interpretation (the
  findings block). A finding names the observations it rests on.
- **ReviewJudgment**: ACCEPT, ACCEPT_WITH_NOTES or REJECT, the reviewer's
  conclusion. It stays reasoning: only its form is read here.

Grounding (``ground_review``) resolves each locator against the reviewed
revision and compares the bytes: ``REVIEW_EVIDENCE_VALID`` or a structured
mismatch. A review bound to an obligation governs semantic completion and
publication only once its evidence is grounded; one whose facts do not hold
stays a historical record and its mismatch is engineering information.

A **ReviewObligation** is the organizational reason a review exists: the
record it reviews, the policy that asks for it, its independence slot, the
capability and role it needs, and its purpose. Two reviews in the same
words with different slots are different obligations, and their contracts
differ (the obligation is a specification input). A **ReviewPolicy** says
how many independent reviews a record needs and what satisfies it;
``policy_result`` derives SATISFIED, REJECTED or PENDING from the
obligations' governing reviews, binding exactly which reviews and
judgments decided it.

Locators are domain-extensible: ``git`` (a path's lines at a commit) and
``artifact`` (a JSON pointer into a stored artifact) are resolved here; a
database row, a workflow node or a PLC tag is another resolver with the
same shape (``RESOLVERS``).

Stdlib only; reads Git through its object model and the content store by
address. This file is a delegation-excluded authority surface
(publication_authority.DELEGATION_EXCLUDED_AUTHORITY_SURFACES).
"""

import hashlib
import json
import re
import subprocess

# ------------------------------------------------------------- vocabulary
# The same words the review contract (intelligence.prompts) puts in front
# of reviewers; repeated here so the authority plane reads no reasoning
# module.
REVIEW_MARK = "AUTOBOT_REVIEW"
REVIEW_EXAMINED = "EXAMINED"
REVIEW_NOT_EXAMINED = "NOT_EXAMINED"
REVIEW_VERDICTS = (REVIEW_EXAMINED, REVIEW_NOT_EXAMINED)
JUDGMENT_MARK = "AUTOBOT_REVIEW_JUDGMENT"
JUDGMENT_ACCEPT = "ACCEPT"
JUDGMENT_ACCEPT_WITH_NOTES = "ACCEPT_WITH_NOTES"
JUDGMENT_REJECT = "REJECT"
REVIEW_JUDGMENTS = (JUDGMENT_ACCEPT, JUDGMENT_ACCEPT_WITH_NOTES,
                    JUDGMENT_REJECT)
ACCEPTING_JUDGMENTS = (JUDGMENT_ACCEPT, JUDGMENT_ACCEPT_WITH_NOTES)
FINDINGS_BEGIN = "AUTOBOT_FINDINGS_BEGIN"
FINDINGS_END = "AUTOBOT_FINDINGS_END"
EVIDENCE_BEGIN = "AUTOBOT_REVIEW_EVIDENCE_BEGIN"
EVIDENCE_END = "AUTOBOT_REVIEW_EVIDENCE_END"

GROUNDING_RULE = "review-evidence-grounding/v1"
VALID = "REVIEW_EVIDENCE_VALID"
MISMATCH = "REVIEW_EVIDENCE_MISMATCH"
ABSENT = "REVIEW_EVIDENCE_ABSENT"
MALFORMED = "REVIEW_EVIDENCE_MALFORMED"
NOT_REQUIRED = "REVIEW_EVIDENCE_NOT_REQUIRED"
GROUNDING_RESULTS = (VALID, MISMATCH, ABSENT, MALFORMED, NOT_REQUIRED)

OBLIGATION_KIND = "ReviewObligation"
OBLIGATION_INPUT = "review_obligation"

ONE_REVIEW = "one-independent-review/v1"
TWO_REVIEWS = "two-independent-reviews/v1"
ALL_ACCEPT = "all-accept"
QUORUM_ACCEPT = "quorum-accept"
POLICIES = {
    ONE_REVIEW: {"policy_id": ONE_REVIEW, "required_reviews": 1,
                 "independence": "distinct-from-author",
                 "accepted_judgments": list(ACCEPTING_JUDGMENTS),
                 "completion_rule": ALL_ACCEPT},
    TWO_REVIEWS: {"policy_id": TWO_REVIEWS, "required_reviews": 2,
                  "independence": "distinct-from-author-and-each-other",
                  "accepted_judgments": list(ACCEPTING_JUDGMENTS),
                  "completion_rule": ALL_ACCEPT},
}
DEFAULT_POLICY = ONE_REVIEW
SATISFIED = "SATISFIED"
REJECTED = "REJECTED"
PENDING = "PENDING"


def _digest_hex(value):
    return hashlib.sha256(json.dumps(
        value, sort_keys=True, ensure_ascii=False,
        separators=(",", ":")).encode("utf-8")).hexdigest()


# ------------------------------------------------------- strict parsing

def _marked_value(text, mark, allowed):
    """The one value a review states on ``mark: VALUE`` lines, or None
    (no line, a word outside ``allowed``, or lines that disagree)."""
    if not isinstance(text, str):
        return None
    stated = set()
    for line in text.splitlines():
        line = line.strip().strip("*`>").strip()
        if not line.startswith(mark):
            continue
        rest = line[len(mark):].lstrip()
        if not rest.startswith(":"):
            continue
        value = rest[1:].strip().strip("*`.").strip().upper()
        if value not in allowed:
            return None
        stated.add(value)
    return stated.pop() if len(stated) == 1 else None


def review_verdict(text):
    """EXAMINED or NOT_EXAMINED from the ``AUTOBOT_REVIEW:`` line (the
    judgment line starts with the same word, but its mark is not followed
    by the colon, so it is not read here)."""
    return _marked_value(text, REVIEW_MARK, REVIEW_VERDICTS)


def review_judgment(text):
    return _marked_value(text, JUDGMENT_MARK, REVIEW_JUDGMENTS)


def _block(text, begin, end):
    """The JSON between the last ``begin`` and its ``end`` marker:
    ``(value, None)``, ``(None, None)`` when there is no block, or
    ``(None, problem)``."""
    if not isinstance(text, str):
        return None, None
    start = text.rfind(begin)
    if start < 0:
        return None, None
    stop = text.find(end, start)
    if stop < 0:
        return None, "the block has no end marker"
    body = text[start + len(begin):stop].strip()
    if body.startswith("```"):
        body = "\n".join(line for line in body.splitlines()
                         if not line.strip().startswith("```")).strip()
    try:
        return json.loads(body), None
    except ValueError as exc:
        return None, "the block is not JSON: %s" % exc


def review_findings(text):
    """The findings block as written (a list), or []."""
    value, _problem = _block(text, FINDINGS_BEGIN, FINDINGS_END)
    return [f for f in value if isinstance(f, dict)] \
        if isinstance(value, list) else []


def review_evidence(text):
    """The evidence block: ``(evidence, problem)``. ``evidence`` is
    ``{"subject": {...}, "observations": [...]}``; a bare list is read as
    the observations. None with no problem when there is no block."""
    value, problem = _block(text, EVIDENCE_BEGIN, EVIDENCE_END)
    if problem is not None:
        return None, problem
    if value is None:
        return None, None
    if isinstance(value, list):
        value = {"observations": value}
    if not isinstance(value, dict) or not isinstance(
            value.get("observations"), list):
        return None, "the block holds no list of observations"
    return value, None


# -------------------------------------------------------------- locators

class LocatorError(ValueError):
    """A locator that does not name readable bytes."""


_LINES = re.compile(r"^L?(\d+)(?:\s*-\s*L?(\d+))?$")


def _git_bytes(repo_path, revision, path):
    proc = subprocess.run(
        ["git", "-C", str(repo_path), "show", "%s:%s" % (revision, path)],
        capture_output=True)
    if proc.returncode != 0:
        raise LocatorError("%s does not exist at %s" % (path, revision[:12]))
    return proc.stdout


def _resolve_git(locator, context):
    """``git``: lines ``location`` (L3-L7, 1-based, inclusive) of
    ``object`` (a repository path) at ``version`` (a commit). The bytes are
    those lines, each ending in LF, exactly as
    ``git show REV:PATH | sed -n 'A,Bp'`` prints them."""
    repo_path = context.get("repo_path")
    if repo_path is None:
        raise LocatorError("no repository to read")
    expected = context.get("revision")
    version = str(locator.get("version") or expected or "").strip()
    if not version:
        raise LocatorError("the locator names no revision")
    if expected and not (version == expected or (
            len(version) >= 7 and expected.startswith(version))):
        raise LocatorError("it cites revision %s; the review's subject is %s"
                           % (version[:12], expected[:12]))
    path = str(locator.get("object") or "").replace("\\", "/").strip("/")
    if not path:
        raise LocatorError("the locator names no path")
    data = _git_bytes(repo_path, expected or version, path)
    location = str(locator.get("location") or "").strip()
    if not location:
        return data
    m = _LINES.match(location)
    if m is None:
        raise LocatorError("location %r is not a line range" % location)
    first = int(m.group(1))
    last = int(m.group(2) or m.group(1))
    lines = data.split(b"\n")
    if lines and lines[-1] == b"":
        lines = lines[:-1]
    if first < 1 or last < first or last > len(lines):
        raise LocatorError("lines %d-%d are not in %s (%d lines)"
                           % (first, last, path, len(lines)))
    return b"".join(line + b"\n" for line in lines[first - 1:last])


def _pointer(value, pointer):
    if pointer in ("", "/"):
        return value
    for token in pointer.lstrip("/").split("/"):
        token = token.replace("~1", "/").replace("~0", "~")
        if isinstance(value, list) and token.isdigit() and \
                int(token) < len(value):
            value = value[int(token)]
        elif isinstance(value, dict) and token in value:
            value = value[token]
        else:
            raise LocatorError("the pointer /%s does not resolve" % token)
    return value


def _resolve_artifact(locator, context):
    """``artifact``: the JSON pointer ``object`` into the stored artifact
    ``version`` (its content address). A string is its UTF-8 bytes; any
    other value its canonical JSON."""
    store = context.get("store")
    if store is None:
        raise LocatorError("no content store to read")
    address = str(locator.get("version") or "")
    try:
        data = store.get(address)
    except Exception:
        raise LocatorError("no artifact %s in the store" % address[:24])
    try:
        value = json.loads(data.decode("utf-8"))
    except ValueError:
        raise LocatorError("the artifact %s is not JSON" % address[:24])
    target = _pointer(value, str(locator.get("object") or ""))
    if isinstance(target, str):
        return target.encode("utf-8")
    return json.dumps(target, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":")).encode("utf-8")


# Each domain's resolver: (locator, context) -> exact bytes. Future SDKs
# (database row and field, workflow node property, PLC tag) register here
# with the same contract.
RESOLVERS = {"git": _resolve_git, "artifact": _resolve_artifact}


def locator_of(observation):
    """An observation's locator in the general shape (domain, version,
    object, location). ``git:PATH:L3-L7`` strings are read too."""
    loc = observation.get("locator")
    if isinstance(loc, str):
        parts = loc.split(":")
        if len(parts) >= 2 and parts[0] == "git":
            location = parts[-1] if len(parts) >= 3 else ""
            path = ":".join(parts[1:-1]) if len(parts) >= 3 else parts[1]
            return {"domain": "git", "object": path, "location": location}
        return {"domain": parts[0], "object": ":".join(parts[1:])}
    if isinstance(loc, dict):
        return {k: loc.get(k) for k in ("domain", "version", "object",
                                        "location") if loc.get(k)
                is not None}
    return {}


def _normalized(text):
    return " ".join(text.split())


def _check(observation, data):
    """(status, actual sha256, reason) for one observation's bytes."""
    actual = hashlib.sha256(data).hexdigest()
    stated = str(observation.get("sha256") or "").strip().lower()
    if stated.startswith("sha256:"):
        stated = stated[7:]
    quote = observation.get("quote")
    if not stated and not (isinstance(quote, str) and quote.strip()):
        return "UNRESOLVED", actual, "it states neither a digest nor a quote"
    if stated and stated != actual:
        return "MISMATCH", actual, "the bytes there hash to %s, not %s" % (
            actual[:16], stated[:16])
    if isinstance(quote, str) and quote.strip() and _normalized(
            quote) not in _normalized(data.decode("utf-8", "replace")):
        return "MISMATCH", actual, "the quoted text is not there"
    return "RESOLVED", actual, None


def ground_review(text, revision, repo_path=None, store=None):
    """``review-evidence-grounding/v1``: the deterministic grounding of one
    review's factual evidence against the revision it reviews.

    VALID when the evidence block is there and well formed, states at least
    one observation, names that revision as its subject (or none), every
    observation's locator resolves there and its digest or quote matches
    the bytes, and every finding names at least one observation, all of
    them resolved. MISMATCH for any fact that does not hold; ABSENT with no
    block; MALFORMED for a block that cannot be read. The result names every
    observation and finding with its status, so the mismatch is engineering
    information, never a silent drop."""
    evidence, problem = review_evidence(text)
    out = {"rule": GROUNDING_RULE, "revision": revision,
           "observations": [], "findings": []}
    if problem is not None:
        out.update(result=MALFORMED, reason=problem)
        return out
    if evidence is None:
        out.update(result=ABSENT, reason="the review states no evidence"
                                         " block")
        return out
    out["evidence_sha256"] = "sha256:" + _digest_hex(evidence)
    stated_subject = str(((evidence.get("subject") or {}).get("revision"))
                         or "").strip()
    out["stated_revision"] = stated_subject or None
    failures = []
    if stated_subject and revision and not (
            stated_subject == revision or (len(stated_subject) >= 7
                                           and revision.startswith(
                                               stated_subject))):
        failures.append("the evidence names revision %s; the review's"
                        " subject is %s" % (stated_subject[:12],
                                            revision[:12]))
    context = {"repo_path": repo_path, "store": store, "revision": revision}
    resolved = set()
    observations = [o for o in evidence["observations"]
                    if isinstance(o, dict)]
    if not observations:
        failures.append("the evidence block states no observation")
    for index, observation in enumerate(observations):
        oid = str(observation.get("observation_id") or "o%d" % (index + 1))
        locator = locator_of(observation)
        entry = {"observation_id": oid, "locator": locator}
        resolver = RESOLVERS.get(locator.get("domain"))
        if resolver is None:
            entry.update(status="UNRESOLVED",
                         reason="no resolver for domain %r"
                                % locator.get("domain"))
        else:
            try:
                data = resolver(locator, context)
            except LocatorError as exc:
                entry.update(status="UNRESOLVED", reason=str(exc))
            else:
                status, actual, reason = _check(observation, data)
                entry.update(status=status, actual_sha256=actual)
                if reason:
                    entry["reason"] = reason
        if entry["status"] == "RESOLVED":
            resolved.add(oid)
        else:
            failures.append("%s: %s" % (oid, entry.get("reason")))
        out["observations"].append(entry)
    for index, finding in enumerate(review_findings(text)):
        cited = finding.get("observations")
        cited = [str(c) for c in cited] if isinstance(cited, list) else []
        entry = {"index": index, "observations": cited}
        if not cited:
            entry.update(status="UNGROUNDED",
                         reason="it names no observation")
        elif any(c not in resolved for c in cited):
            entry.update(status="UNGROUNDED",
                         reason="it rests on %s, not resolved" % ", ".join(
                             c for c in cited if c not in resolved))
        else:
            entry["status"] = "GROUNDED"
        if entry["status"] != "GROUNDED":
            failures.append("finding %d: %s" % (index, entry["reason"]))
        out["findings"].append(entry)
    if failures:
        out.update(result=MISMATCH, reasons=failures)
    else:
        out["result"] = VALID
    return out


def grounding_governs(execution):
    """Whether a collected review may govern (semantic completion, the
    standing allowance's review requirement). A review of a source change
    bound to an obligation governs only once its evidence was grounded
    VALID; one whose evidence is optional (an artifact's review) governs
    unless the evidence it gave does not hold; a review from before
    obligations existed governs as it always did."""
    execution = execution or {}
    obligation_payload = execution.get("review_obligation")
    if not obligation_payload:
        return True
    result = (execution.get("review_grounding") or {}).get("result")
    if evidence_required(obligation_payload):
        return result == VALID
    return result in (VALID, ABSENT, NOT_REQUIRED, None)


# ------------------------------------------------ obligations and policies

GIT_SUBJECT = "git-revision"
ARTIFACT_SUBJECT = "artifact"


def obligation(reviewed_record_hash, slot, policy_id=DEFAULT_POLICY,
               capability="verification", role="reviewer",
               purpose="independent review of the reviewed record",
               subject=GIT_SUBJECT):
    """The ReviewObligation for one independence slot of one policy over
    one reviewed record: its canonical payload with its identity. A slot
    past the policy's required reviews is an additional review (a second
    look the organization decided on); it is an obligation of its own.
    ``subject`` says what the review's facts are read from: a source
    change's commit (its evidence is required and grounded) or a stored
    artifact."""
    if policy_id not in POLICIES:
        raise ValueError("unknown review policy %r" % policy_id)
    if not (isinstance(slot, int) and slot >= 1):
        raise ValueError("slot %r is not a positive integer" % (slot,))
    material = {"kind": OBLIGATION_KIND,
                "reviewed_record_hash": reviewed_record_hash,
                "review_policy": policy_id, "independence_slot": slot,
                "required_capability": capability, "required_role": role,
                "purpose": purpose, "subject": subject}
    return dict(material,
                obligation_id="ro_" + _digest_hex(material)[:32])


def evidence_required(obligation_payload):
    """Whether a review bound to this obligation must ground its facts: a
    review of a source change, whose facts are lines at a commit."""
    return bool(obligation_payload) and \
        obligation_payload.get("subject", GIT_SUBJECT) == GIT_SUBJECT


def obligation_bytes(payload):
    """The obligation's canonical bytes: what a review's contract binds as
    its ``review_obligation`` specification input."""
    return json.dumps(payload, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":")).encode("utf-8")


def policy_result(policy_id, slots, author_ids=()):
    """``policy_id``'s result over one reviewed record. ``slots`` is one
    entry per obligation, oldest first: ``{"slot", "obligation_id",
    "review"}``, where ``review`` is its governing review (newest finished,
    examined, judged and grounded) as ``{"sequence_id", "attempt_id",
    "specialist_id", "judgment", "grounding"}``, or None. ``author_ids``
    are whoever made the reviewed work.

    Under one review the newest governing review decides. Under more,
    every governing review must accept (all-accept: a rejection is the
    record's, and a revision is a new record with new obligations), from
    as many distinct reviewers, none of them an author, as the policy
    requires; a review by an author or by a reviewer already counted fills
    no requirement. SATISFIED, REJECTED or PENDING (with how many reviews
    are still missing); the result binds the exact obligations, reviews and
    judgments that decided it."""
    policy = POLICIES.get(policy_id)
    if policy is None:
        raise ValueError("unknown review policy %r" % policy_id)
    ordered = list(slots or [])
    if policy["required_reviews"] == 1:
        # One review: the newest governing review decides (a second review
        # is the organization's deliberate decision, OPEN-19).
        judged = [s for s in ordered if s.get("review")]
        ordered = judged[-1:] if judged else []
    authors = set(author_ids or ())
    distinct = policy["independence"] == "distinct-from-author-and-each-other"
    counted, entries = [], []
    rejected = False
    for slot in ordered:
        review = slot.get("review")
        entry = {"slot": slot.get("slot"),
                 "obligation_id": slot.get("obligation_id")}
        if review is None:
            entry["state"] = "OPEN"
        else:
            reviewer = review.get("specialist_id")
            entry.update(review_sequence_id=review.get("sequence_id"),
                         review_attempt_id=review.get("attempt_id"),
                         reviewer=reviewer,
                         judgment=review.get("judgment"),
                         grounding=review.get("grounding"))
            if reviewer in authors:
                entry["state"] = "NOT_INDEPENDENT"
            elif review.get("judgment") not in policy["accepted_judgments"]:
                entry["state"] = "REJECTED"
                rejected = True
            elif distinct and reviewer in counted:
                entry["state"] = "NOT_INDEPENDENT"
            else:
                entry["state"] = "ACCEPTED"
                counted.append(reviewer)
        entries.append(entry)
    missing = max(0, policy["required_reviews"] - len(counted))
    if rejected:
        result = REJECTED
    elif missing:
        result = PENDING
    else:
        result = SATISFIED
    binding = {"policy_id": policy_id, "result": result, "slots": entries}
    return dict(binding, policy=dict(policy), missing_reviews=missing,
                open_slots=[e["slot"] for e in entries
                            if e["state"] == "OPEN"],
                binding_sha256="sha256:" + _digest_hex(binding))
