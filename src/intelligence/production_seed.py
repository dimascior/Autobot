"""Production authority seed profile: pilot-read-only-v2.

Owns the deterministic construction of every production authority object
the first READ_ONLY pilot requires. The same seed version under the same
closure bytes and interpreter identity always produces the same canonical
objects and object hashes — a second seed adds zero new authority objects.

Seed evolution is explicit: when a closure, interpreter, delegation scope,
or registration version intentionally changes, that becomes a new seed
version with new object hashes.

v1 -> v2 (governed read-only orchestration, DEC-6): one new
VerifierRegistration, ``research-checker``, the research verifier every
research contract binds as assertion ``r1``. Every v1 object is unchanged
(same bytes, same object hash); seeding v2 over a v1 ledger admits the one
new registration.
"""

import sys
from pathlib import Path

from autobot.environment_probe import interpreter_identity
from contract_library import artifact_root, content_address

SEED_VERSION = "pilot-read-only-v2"

# The research verifier (PROP-10): the registered closure that judges a
# research result by the claims its session stated, and the assertion id
# a research contract binds it under.
RESEARCH_VERIFIER_ID = "research-checker"
RESEARCH_ASSERTION_ID = "r1"

EVIDENCE_PROFILES = {
    "READ_ONLY_REPORT": ["EXECUTION_LIFECYCLE"],
    "READ_ONLY_GOVERNED": ["COMMAND_GOVERNANCE", "EXECUTION_LIFECYCLE"],
    # Research is READ_ONLY work that reads through governed commands; its
    # provider session transcript is admitted so its execution reach is
    # always judged against its research ExecutionProfile and the sources
    # it read are on record (governed read-only orchestration, DEC-5).
    "RESEARCH_GOVERNED": [
        "COMMAND_GOVERNANCE", "EXECUTION_LIFECYCLE",
        "SESSION_TRANSCRIPT"],
    "SOURCE_MODIFYING_GOVERNED": [
        "COMMAND_GOVERNANCE", "EXECUTION_LIFECYCLE",
        "SESSION_TRANSCRIPT"],
}

# The engineering-organization profile: an objective whose workstreams
# mix finalization classes takes each contract's evidence requirements
# from its own class. READ_ONLY work reads through the session's shell,
# and every command passes the Helios gate, so it is governed: there is no
# ungoverned READ_ONLY path and no zero-command case (DEC-2).
# SOURCE_MODIFYING work is always governed and its provider session
# transcript is admitted for execution-reach authority.
BY_CLASS_PROFILE = "BY_CLASS"
EVIDENCE_BY_CLASS = {
    "READ_ONLY": EVIDENCE_PROFILES["READ_ONLY_GOVERNED"],
    "SOURCE_MODIFYING": EVIDENCE_PROFILES["SOURCE_MODIFYING_GOVERNED"],
}
# Under the same profile a READ_ONLY contract whose WorkProfile has its
# own evidence takes it instead of its class's: RESEARCH work is witnessed
# by its transcript as well (DEC-5).
EVIDENCE_BY_WORK_PROFILE = {
    "RESEARCH": EVIDENCE_PROFILES["RESEARCH_GOVERNED"],
}

SEED_EPOCH = "2026-11-16T00:00:00.000Z"

LIVE_LOCK = b"# autobot live verifier dependency lock: stdlib only\\n"

LIVE_PASS_SCRIPT = b'''import hashlib
import json
import sys


def main():
    with open(sys.argv[1], "r", encoding="utf-8") as fh:
        context = json.load(fh)
    for artifact in context["subject"]["artifacts"]:
        with open(artifact["file"], "rb") as fh:
            digest = "sha256:" + hashlib.sha256(fh.read()).hexdigest()
        if digest != artifact["content_sha256"]:
            print(json.dumps({"autobot_verifier_result": {
                "conclusion": "FAIL",
                "detail": "subject artifact drifted: %s"
                          % artifact["logical_path"]}}))
            return 0
    print(json.dumps({"autobot_verifier_result": {
        "conclusion": "PASS",
        "detail": "subject bytes verified against their content"
                  " addresses"}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
'''

# The research verifier's closure: stdlib only, judging the result's own
# bytes. It applies the research rules the result alone can show:
# a claims block exists (a result that states nothing it read did not do
# the work, I-11) and citation_coverage (every claim cites at least one
# source). claim_to_source_linkage and source_capture need the session's
# captured sources, which a verifier is not given today (OPEN-9).
RESEARCH_CHECK_SCRIPT = b'''import json
import sys

BEGIN = "AUTOBOT_CLAIMS_BEGIN"
END = "AUTOBOT_CLAIMS_END"


def texts_of(data):
    text = data.decode("utf-8", "replace")
    out = [text]
    try:
        parsed = json.loads(text)
    except ValueError:
        return out
    stack = [parsed]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            out.append(item)
        elif isinstance(item, dict):
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
    return out


def claims_block(texts):
    problem = None
    for text in texts:
        start = text.rfind(BEGIN)
        if start < 0:
            continue
        end = text.find(END, start)
        if end < 0:
            problem = "the claims block is not closed"
            continue
        body = text[start + len(BEGIN):end].strip()
        if body.startswith("`"):
            body = body.strip("`").strip()
            if body.startswith("json"):
                body = body[4:]
        try:
            return json.loads(body), None
        except ValueError:
            problem = "the claims block is not a JSON array"
    return None, problem or "the result carries no claims block"


def problems_of(claims):
    if not isinstance(claims, list):
        return ["the claims block is not a JSON array"]
    if not claims:
        return ["the result states no claim bound to what it read"]
    problems = []
    seen = set()
    for index, claim in enumerate(claims):
        label = "claim %d" % (index + 1)
        if not isinstance(claim, dict):
            problems.append(label + " is not an object")
            continue
        claim_id = claim.get("claim_id")
        if not isinstance(claim_id, str) or not claim_id.strip():
            problems.append(label + " has no claim_id")
        elif claim_id in seen:
            problems.append("claim " + claim_id + " is stated twice")
        else:
            seen.add(claim_id)
            label = "claim " + claim_id
        statement = claim.get("statement")
        if not isinstance(statement, str) or not statement.strip():
            problems.append(label + " has no statement")
        sources = claim.get("sources")
        cited = [s for s in sources if isinstance(s, str) and s.strip()] \\
            if isinstance(sources, list) else []
        if not cited:
            problems.append(label + " cites no source (citation_coverage)")
    return problems


def main():
    with open(sys.argv[1], "r", encoding="utf-8") as fh:
        context = json.load(fh)
    texts = []
    for artifact in context["subject"]["artifacts"]:
        with open(artifact["file"], "rb") as fh:
            texts.extend(texts_of(fh.read()))
    claims, problem = claims_block(texts)
    problems = [problem] if problem else problems_of(claims)
    if problems:
        conclusion = "FAIL"
        detail = "; ".join(problems[:10])
    else:
        conclusion = "PASS"
        detail = ("%d claim(s), each citing at least one source"
                  " (citation_coverage); claim-to-source linkage is not"
                  " judged here (OPEN-9)" % len(claims))
    print(json.dumps({"autobot_verifier_result": {
        "conclusion": conclusion, "detail": detail}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
'''

LIVE_IDENTITY_SCRIPT = b'''import sys

with open(sys.argv[1], "rb") as fh:
    data = fh.read()
with open(sys.argv[2], "wb") as fh:
    fh.write(data)
sys.exit(0)
'''


def production_declaration():
    return {
        "authored_by": "you",
        "authority_location": "LOCAL",
        "canonical_ref": "refs/heads/main",
        "declared_utc": SEED_EPOCH,
        "kind": "RepositoryAuthorityDeclaration",
        "publication_mode": "DIRECT_REF_CAS",
        "repository_id": "autobot",
        "schema_version": "v1",
    }


PILOT_DELEGATION_ID = "dg_00000000000000000000000000f10001"


def pilot_delegation():
    return {
        "allowed_scope": {
            "artifact_paths": [],
            "paths": [
                "docs",
                "src/autobot",
                "src/intelligence",
            ],
        },
        "authored_by": "you",
        "created_utc": SEED_EPOCH,
        "delegated_to": "planner",
        "delegation_id": PILOT_DELEGATION_ID,
        "expires_utc": "2027-06-01T00:00:00.000Z",
        "kind": "DelegationContract",
        "mandatory_floors": {
            "autobot": {
                "READ_ONLY": [],
                "SOURCE_MODIFYING": ["a1"],
            }
        },
        "policy_bounds": {
            "effect_hard_timeout_seconds": 240,
            "effect_intent_ttl_seconds": 300,
        },
        "repository_ids": ["autobot"],
        "schema_version": "v1",
    }


def _make_closure(script):
    return {
        "kind": "python",
        "script_sha256": content_address(script),
        "interpreter_id": interpreter_identity(),
        "dependency_lock_sha256": content_address(LIVE_LOCK),
    }


def verifier_registration(verifier_id, suffix, script=LIVE_PASS_SCRIPT):
    closure = _make_closure(script)
    return {
        "schema_version": "v1",
        "kind": "VerifierRegistration",
        "registration_id": "rg_" + suffix.rjust(32, "0"),
        "verifier_id": verifier_id,
        "version": "1.0.0",
        "closure": closure,
        "artifact_root": artifact_root(closure),
        "entrypoint": "verify.py",
        "execution_requirements": [],
        "registered_by": "you",
        "registered_utc": SEED_EPOCH,
    }


def transform_registration():
    closure = _make_closure(LIVE_IDENTITY_SCRIPT)
    return {
        "schema_version": "v1",
        "kind": "TransformRegistration",
        "registration_id": "rg_" + "d1".rjust(32, "0"),
        "transform_id": "identity-projection",
        "version": "1.0.0",
        "closure": closure,
        "artifact_root": artifact_root(closure),
        "entrypoint": "transform.py",
        "execution_requirements": [],
        "registered_by": "you",
        "registered_utc": SEED_EPOCH,
    }


def all_seed_objects():
    """Return the ordered list of (logical_name, payload) for every
    production authority object in this seed profile."""
    return [
        ("declaration/autobot-local", production_declaration()),
        ("delegation/pilot-read-only", pilot_delegation()),
        ("verifier/registry-checker", verifier_registration(
            "registry-checker", "c1")),
        ("verifier/vector-checker", verifier_registration(
            "vector-checker", "c2")),
        ("transform/identity-projection", transform_registration()),
        # v2: the research verifier (PROP-10).
        ("verifier/research-checker", verifier_registration(
            RESEARCH_VERIFIER_ID, "c3", RESEARCH_CHECK_SCRIPT)),
    ]


def store_closure_bytes(store):
    """Ensure the CAS holds the closure scripts and dependency lock."""
    store.put(LIVE_LOCK)
    store.put(LIVE_PASS_SCRIPT)
    store.put(LIVE_IDENTITY_SCRIPT)
    store.put(RESEARCH_CHECK_SCRIPT)


def production_defaults(project_root=None, evidence_profile="READ_ONLY_REPORT"):
    """The compiler defaults for the pilot-read-only-v1 profile.

    ``evidence_profile`` selects the evidence requirements:
    READ_ONLY_REPORT requires only EXECUTION_LIFECYCLE;
    READ_ONLY_GOVERNED also requires COMMAND_GOVERNANCE;
    RESEARCH_GOVERNED also requires SESSION_TRANSCRIPT;
    BY_CLASS takes them per finalization class, and for READ_ONLY work per
    WorkProfile where the profile names its own.

    Reads the V-A engineering profile from the frozen fixtures and
    patches the environment constraint to match the running interpreter,
    exactly as the test suite's intelligence_environment() does."""
    import json as _json
    from pathlib import Path as _Path

    if project_root is None:
        project_root = _Path(__file__).resolve().parents[2]
    fixtures = (project_root / "docs" / "architecture" / "chapter1"
                / "vectors" / "fixtures")
    with open(str(fixtures / "va_record.json"), "r",
              encoding="utf-8") as fh:
        record = _json.load(fh)

    interp = interpreter_identity()
    parts = interp.split("-")
    impl = parts[0]
    version = parts[1]

    assertions = _json.loads(_json.dumps(record["acceptance_assertions"]))
    assertions["ids_and_environment_constraints"][0][
        "environment_constraint"] = {
        "interpreter": {
            "implementations": [impl],
            "versions": [version],
        }
    }
    delegation = pilot_delegation()
    by_class = evidence_profile == BY_CLASS_PROFILE
    defaults = {
        "acceptance_assertions": assertions,
        "allowed_scope": delegation["allowed_scope"],
        "capability_requirements": record["capability_requirements"],
        "evidence_requirements": (
            EVIDENCE_BY_CLASS["READ_ONLY"] if by_class
            else EVIDENCE_PROFILES[evidence_profile]),
        "retry_policy": {"max_retries": 2},
        "repair_policy": {"max_repairs": 1},
        "reuse_policy": {"mode": "NEVER"},
        "effect_policy": {"effect_intent_ttl_seconds": 300,
                          "effect_hard_timeout_seconds": 240},
        "role_transform_id": "identity-projection",
        "specification_inputs": record.get("specification_inputs", {}),
    }
    if by_class:
        defaults["evidence_requirements_by_class"] = {
            key: list(value) for key, value in EVIDENCE_BY_CLASS.items()}
        defaults["evidence_requirements_by_work_profile"] = {
            key: list(value)
            for key, value in EVIDENCE_BY_WORK_PROFILE.items()}
    return defaults
