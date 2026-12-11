"""The publication authority (work order 6; D-TF-110 to D-TF-113).

Reasoning may *request* a publication. Only an authority object that
already exists may *authorize* one. The objects, all in autobot.db, all
written under the Sequencer's instance lease in one journaled transaction
each (schema v11, D-70):

- **PublicationRequest**: what the organization asks to publish, bound to
  exact work (sequence, attempt, candidate commit and tree, repository,
  target ref, expected old value, delegation, and the review it rests on).
  The Taskforce records readiness and asks; the binding is checked here
  against admitted facts and Git, never taken from the asker. A request
  carries no capability.
- **StandingPublicationAllowance**: bounded authority the frozen
  configuration establishes at a driver start (``[deployment] self_update
  = true`` with a repository to publish to; DEC-35, DEC-40): three uses
  for that launch, for the standing objective's work, inside the
  delegation the work's contract binds, after an independent review
  accepted the exact candidate (review-before-publication/v1).
- **OperatorPublicationAuthorization**: your word, recorded against exact
  sequences, one entry (one use) each. A batch is several entries.
- **PublicationPermit** (obj-22, the per-sequence grant Chapter 2 deferred):
  derived here, deterministically, from one request and one authority
  source. The Sequencer's permit counters (obj-23) are written in the same
  transaction; ``Sequencer.begin_commit`` (t-s15a) consumes the use when it
  mints the EffectIntent, and the git executor performs the CAS.

Identities are digests of their bindings, so a restart or a replay from the
same durable facts derives the same request, permit and evaluation, and a
repeated sweep converges on the rows already written.

The policy implemented here (which work a source covers, the review
requirement, the scope rule, the uses, the repository and target and
expected-old checks, the order sources are tried in) is itself a
delegation-excluded authority surface: ordinary self-repair never reaches
this file (``DELEGATION_EXCLUDED_AUTHORITY_SURFACES``).
"""

import hashlib
import json
import subprocess

from contract_library import canonicalize

from . import journal
from .git_adapter import (capture_tree, candidate_parent, changed_paths,
                          is_object_name)
from .models import ConflictError, instant

# ------------------------------------------------------------- vocabulary

ALLOWANCE_KIND = "StandingPublicationAllowance"
AUTHORIZATION_KIND = "OperatorPublicationAuthorization"
REQUEST_KIND = "PublicationRequest"
PERMIT_KIND = "PublicationPermit"
EVALUATION_KIND = "PublicationRequestEvaluation"

STANDING_ALLOWANCE = "STANDING_ALLOWANCE"
OPERATOR_AUTHORIZATION = "OPERATOR_AUTHORIZATION"
# The order sources are tried in: the operator's word names exact work, so
# it is read first; the standing allowance covers a class of work.
SOURCE_ORDER = (OPERATOR_AUTHORIZATION, STANDING_ALLOWANCE)

PUBLICATION_EFFECT = "eff-local-canonical-cas"
DERIVATION_RULE = "publication-permit-derivation/v1"
SCOPE_RULE = "delegation-publication-scope/v1"
REVIEW_BEFORE_PUBLICATION = "review-before-publication/v1"
# DEC-35, DEC-40: three publications per driver start.
STANDING_USES = 3
NO_MATCH = "NO_MATCHING_AUTHORITY"

STANDING_OBJECTIVE_META = "standing_engineering_objective"
STANDING_SCOPE_META = "standing_engineering_scope"

# The frozen authority surfaces of I-33 (problems.FROZEN_AUTHORITY_PATHS
# names the same list for diagnosis) and the publication-policy
# implementation itself: what decides which work a source covers, the
# review requirement, the scope rule, permit derivation, uses, repository,
# target and expected-old matching, the changed-path derivation and the
# CAS. A delegation reaches one of these only by naming it (or a path
# inside it) explicitly; a broader prefix such as ``src/autobot`` does not.
FROZEN_AUTHORITY_SURFACES = (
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
PUBLICATION_POLICY_SURFACES = (
    "src/autobot/publication_authority.py",
    "src/autobot/review_evidence.py",
    "src/autobot/git_adapter.py",
    "src/autobot/git_executor.py",
    "src/autobot/schemas",
    "src/intelligence/review_policy.py",
)
DELEGATION_EXCLUDED_AUTHORITY_SURFACES = (
    FROZEN_AUTHORITY_SURFACES + PUBLICATION_POLICY_SURFACES)


class PublicationAuthorityError(ConflictError):
    """A request, authorization or allowance whose binding does not hold."""


# ---------------------------------------------------------------- helpers

def _clean(value):
    """``value`` without None members (D-37: absent, never null)."""
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items() if v is not None}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value if v is not None]
    return value


def digest(value):
    """SHA-256 hex of a value's canonical bytes (RFC 8785, D-24)."""
    return hashlib.sha256(canonicalize(_clean(value))).hexdigest()


def _identity(prefix, value):
    return "%s_%s" % (prefix, digest(value)[:32])


def _loads(text, default):
    if not text:
        return default
    try:
        return json.loads(text)
    except ValueError:
        return default


def _dumps(value):
    return json.dumps(_clean(value), sort_keys=True)


def _git(repo_path, args):
    proc = subprocess.run(["git", "-C", str(repo_path)] + list(args),
                          capture_output=True, text=True)
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


def ref_value(repo_path, ref):
    """The commit ``ref`` names now, or None."""
    code, out, _err = _git(repo_path, ["rev-parse", "--verify", "-q",
                                       ref + "^{commit}"])
    return out if code == 0 and is_object_name(out) else None


def root_commits(repo_path, ref="refs/heads/main"):
    """A repository's identity apart from any checkout's path: the root
    commits of ``ref``'s history. Every clone and worktree shares them."""
    code, out, _err = _git(repo_path, ["rev-list", "--max-parents=0", ref])
    return sorted(out.split()) if code == 0 and out else []


def _within(path, surface):
    return path == surface or path.startswith(surface + "/")


def _norm(path):
    path = str(path).replace("\\", "/").strip().strip("/")
    return path[2:] if path.startswith("./") else path


def delegation_scope(paths, delegation, excluded=None):
    """``delegation-publication-scope/v1``: whether a candidate's changed
    paths lie inside a delegation's reach.

    A path is covered by an ``allowed_scope.paths`` entry it equals or lies
    under. A path in a delegation-excluded authority surface is covered
    only by an entry that is that surface or lies inside it: naming the
    surface is how a delegation reaches it. Returns the evaluation, every
    path accounted for."""
    excluded = DELEGATION_EXCLUDED_AUTHORITY_SURFACES if excluded is None \
        else tuple(excluded)
    allowed = [_norm(p) for p in ((delegation or {}).get("allowed_scope")
                                  or {}).get("paths") or []]
    outside, reached, inside = [], [], []
    for raw in paths or []:
        path = _norm(raw)
        if not path:
            continue
        surfaces = [s for s in excluded
                    if _within(path, s) or s.startswith(path + "/")]
        if surfaces:
            named = [a for a in allowed
                     if any(_within(a, s) for s in surfaces)
                     and _within(path, a)]
            if not named:
                reached.append({"path": path, "surfaces": surfaces})
                continue
            inside.append(path)
            continue
        if any(_within(path, a) for a in allowed if a != "."):
            inside.append(path)
        elif "." in allowed:
            inside.append(path)
        else:
            outside.append(path)
    return {"rule": SCOPE_RULE,
            "delegation_id": (delegation or {}).get("delegation_id"),
            "allowed_paths": sorted(allowed),
            "changed_paths": sorted(_norm(p) for p in paths or []),
            "inside": sorted(inside),
            "outside_delegation": sorted(outside),
            "excluded_surfaces_touched": reached,
            "holds": not outside and not reached}


# ------------------------------------------------------------- authority

class PublicationAuthority(object):
    """The authority plane's publication component. ``sequencer`` gives the
    database, the content store, the clock and the instance lease;
    ``repo_path`` is the repository publications go to; ``plan_conn`` is a
    read connection to the plan store (intelligence.db), read here for the
    facts the standing allowance's rule names (the standing objective, its
    receipts, the reviews of a candidate) and never written."""

    def __init__(self, sequencer, repo_path=None, plan_conn=None,
                 launch_id=None):
        self.sequencer = sequencer
        self.db = sequencer.db
        self.store = sequencer.store
        self.clock = sequencer.clock
        self.repo_path = repo_path
        self.plan_conn = plan_conn
        # The launch whose standing allowance is in force: an allowance is
        # valid for the launch that established it (DEC-40), never another.
        self.current_launch = launch_id

    # ------------------------------------------------------------ reads

    def _rows(self, sql, args=()):
        return [dict(r) for r in self.db.conn.execute(sql, args).fetchall()]

    def _one(self, sql, args=()):
        row = self.db.conn.execute(sql, args).fetchone()
        return dict(row) if row is not None else None

    def allowances(self):
        return [self._allowance(r) for r in self._rows(
            "SELECT * FROM publication_allowances ORDER BY established_utc,"
            " allowance_id")]

    def allowance(self, allowance_id):
        row = self._one("SELECT * FROM publication_allowances WHERE"
                        " allowance_id = ?", (allowance_id,))
        return self._allowance(row) if row else None

    def _allowance(self, row):
        for key in ("root_commits", "validity", "configuration",
                    "established_by"):
            row[key] = _loads(row.get(key), None)
        row["uses_derived"] = self._one(
            "SELECT COUNT(*) AS n FROM publication_permits WHERE source_kind"
            " = ? AND source_id = ?", (STANDING_ALLOWANCE,
                                       row["allowance_id"]))["n"]
        row["remaining_uses"] = max(0, row["permitted_uses"]
                                    - row["uses_derived"])
        return row

    def authorization(self, authorization_id):
        row = self._one("SELECT * FROM operator_authorizations WHERE"
                        " authorization_id = ?", (authorization_id,))
        if row is None:
            return None
        row["operator_word"] = _loads(row["operator_word"], {})
        row["entries"] = [self._entry(e) for e in self._rows(
            "SELECT * FROM operator_authorization_entries WHERE"
            " authorization_id = ? ORDER BY sequence_id",
            (authorization_id,))]
        return row

    def authorizations(self):
        return [self.authorization(r["authorization_id"]) for r in self._rows(
            "SELECT authorization_id FROM operator_authorizations ORDER BY"
            " recorded_utc, authorization_id")]

    def _entry(self, row):
        row["root_commits"] = _loads(row.get("root_commits"), [])
        row["used_by"] = (self._one(
            "SELECT permit_id FROM publication_permits WHERE source_kind = ?"
            " AND source_id = ?", (OPERATOR_AUTHORIZATION, row["entry_id"]))
            or {}).get("permit_id")
        return row

    def request(self, request_id):
        row = self._one("SELECT * FROM publication_requests WHERE"
                        " request_id = ?", (request_id,))
        return self._request(row) if row else None

    def requests(self, sequence_id=None):
        if sequence_id is None:
            rows = self._rows("SELECT * FROM publication_requests ORDER BY"
                              " recorded_utc, request_id")
        else:
            rows = self._rows("SELECT * FROM publication_requests WHERE"
                              " sequence_id = ? ORDER BY recorded_utc,"
                              " request_id", (sequence_id,))
        return [self._request(r) for r in rows]

    def _request(self, row):
        for key, default in (("root_commits", []), ("changed_paths", []),
                             ("review", None), ("requested_by", {})):
            row[key] = _loads(row.get(key), default)
        return row

    def permit_for(self, sequence_id):
        """The PublicationPermit derived for a sequence, or None (a permit
        granted before D-TF-110 has no record: its counter row stands
        alone)."""
        row = self._one("SELECT * FROM publication_permits WHERE sequence_id"
                        " = ?", (sequence_id,))
        if row is not None:
            row["derivation"] = _loads(row["derivation"], {})
        return row

    def permits(self):
        out = []
        for row in self._rows("SELECT * FROM publication_permits ORDER BY"
                              " derived_utc, permit_id"):
            row["derivation"] = _loads(row["derivation"], {})
            out.append(row)
        return out

    def evaluations(self, request_id=None):
        if request_id is None:
            rows = self._rows("SELECT * FROM publication_evaluations ORDER BY"
                              " evaluated_utc, evaluation_id")
        else:
            rows = self._rows("SELECT * FROM publication_evaluations WHERE"
                              " request_id = ? ORDER BY evaluated_utc,"
                              " evaluation_id", (request_id,))
        for row in rows:
            row["reasons"] = _loads(row["reasons"], [])
        return rows

    # ------------------------------------------- the binding of exact work

    def _record_payload(self, record_hash):
        row = self._one("SELECT content_address FROM records WHERE"
                        " record_hash = ?", (record_hash,))
        if row is None:
            raise PublicationAuthorityError("no frozen record %s" % record_hash)
        return json.loads(self.store.get(row["content_address"]).decode(
            "utf-8"))

    def _delegation(self, delegation_hash):
        row = self._one("SELECT content_address FROM objects WHERE"
                        " object_hash = ?", (delegation_hash,))
        if row is None:
            raise PublicationAuthorityError(
                "the bound delegation %s is not in the ledger"
                % delegation_hash)
        return json.loads(self.store.get(row["content_address"]).decode(
            "utf-8"))

    def _verified_attempt(self, sequence_id):
        row = self._one("SELECT attempt_id FROM attempts WHERE sequence_id ="
                        " ? AND state = 'VERIFIED' ORDER BY rowid DESC LIMIT"
                        " 1", (sequence_id,))
        return row["attempt_id"] if row else None

    def _candidate(self, attempt_id):
        """The attempt's admitted CandidateReceipt (obj-16) payload."""
        row = self._one("SELECT content_sha256, candidate_tree FROM"
                        " attempt_candidates WHERE attempt_id = ?",
                        (attempt_id,))
        if row is None:
            return None
        payload = json.loads(self.store.get(row["content_sha256"]).decode(
            "utf-8"))
        payload["_admitted_tree"] = row["candidate_tree"]
        return payload

    def bind_work(self, sequence_id, commit, expected_old, target_ref=None,
                  attempt_id=None):
        """The exact work a sequence's verified attempt proposes to publish,
        checked against admitted facts and Git: the sequence is VERIFIED and
        SOURCE_MODIFYING; the attempt is its newest verified one; the commit
        is a full object name whose tree is the admitted candidate tree and
        whose parent is ``expected_old``; the target is the record's; the
        repository is identified by its root commits. Returns the binding;
        refuses anything else."""
        if self.repo_path is None:
            raise PublicationAuthorityError("no repository to publish to")
        seq = self._one("SELECT * FROM sequences WHERE sequence_id = ?",
                        (sequence_id,))
        if seq is None:
            raise PublicationAuthorityError("unknown sequence %s"
                                            % sequence_id)
        if seq["state"] != "VERIFIED":
            raise PublicationAuthorityError(
                "%s is %s, not VERIFIED" % (sequence_id, seq["state"]))
        verified = self._verified_attempt(sequence_id)
        if verified is None or (attempt_id and attempt_id != verified):
            raise PublicationAuthorityError(
                "attempt %s is not %s's newest verified attempt (%s)"
                % (attempt_id, sequence_id, verified))
        if seq["current_attempt_id"] != verified:
            raise PublicationAuthorityError(
                "%s's current attempt is %s, not its verified attempt %s"
                % (sequence_id, seq["current_attempt_id"], verified))
        record = self._record_payload(seq["record_hash"])
        if record.get("finalization_class") != "SOURCE_MODIFYING":
            raise PublicationAuthorityError(
                "%s is %s work: nothing to publish" % (
                    sequence_id, record.get("finalization_class")))
        target = ((record.get("source_domain") or {}).get("target_ref"))
        if target_ref is not None and target_ref != target:
            raise PublicationAuthorityError(
                "target %s is not the record's %s" % (target_ref, target))
        if not (is_object_name(commit) and is_object_name(expected_old)):
            raise PublicationAuthorityError(
                "the candidate and its expected old value must be full"
                " object names")
        candidate = self._candidate(verified)
        if candidate is None:
            raise PublicationAuthorityError(
                "attempt %s has no admitted candidate" % verified)
        admitted_tree = candidate.get("_admitted_tree") or (
            (candidate.get("candidate_tree") or {}).get("git_tree_sha"))
        try:
            tree = capture_tree(self.repo_path, commit)
            parent = candidate_parent(self.repo_path, commit)
        except ConflictError as exc:
            raise PublicationAuthorityError(str(exc))
        if tree != admitted_tree:
            raise PublicationAuthorityError(
                "commit %s has tree %s, not the verified candidate tree %s"
                % (commit[:12], tree[:12], str(admitted_tree)[:12]))
        if parent != expected_old:
            raise PublicationAuthorityError(
                "commit %s is made from %s, not the expected old value %s"
                % (commit[:12], parent[:12], expected_old[:12]))
        roots = root_commits(self.repo_path, target)
        if not roots:
            raise PublicationAuthorityError(
                "the repository %s has no history at %s" % (self.repo_path,
                                                            target))
        paths = candidate.get("changed_paths")
        if paths is None:
            # A receipt minted without its source revision names no paths:
            # Git, the authority on what a commit changes, says them.
            try:
                paths = changed_paths(self.repo_path, expected_old, commit)
            except ConflictError as exc:
                raise PublicationAuthorityError(str(exc))
        bindings = record.get("resolved_bindings") or {}
        return {"sequence_id": sequence_id, "attempt_id": verified,
                "record_hash": seq["record_hash"],
                "candidate_commit": commit, "candidate_tree": tree,
                "repository_id": (record.get("source_domain") or {}).get(
                    "repository_id"),
                "root_commits": roots, "target_ref": target,
                "expected_old": expected_old,
                "delegation_id": record.get("delegation_id"),
                "delegation_hash": bindings.get("delegation_contract"),
                "changed_paths": sorted(paths)}

    # ----------------------------------------------- the authority objects

    def _store_payload(self, payload):
        return self.store.put(canonicalize(_clean(payload)))

    def establish_standing_allowance(self, launch, delegation_hash,
                                     established_by=None):
        """The StandingPublicationAllowance a driver start establishes from
        its frozen configuration, or None when the configuration grants
        none. ``launch`` is the launch identity (launch_identity.record):
        its configuration's canonical bytes are read back from the content
        store by address and must hash to the recorded identity; they, not
        the caller, say whether ``[deployment] self_update`` is on and which
        repository publications go to. Idempotent: the same launch, the same
        configuration and the same delegation are one allowance."""
        if not launch or not launch.get("configuration_address"):
            return None
        data = self.store.get(launch["configuration_address"])
        if "sha256:" + hashlib.sha256(data).hexdigest() != (
                launch.get("configuration") or {}).get("effective_sha256"):
            raise PublicationAuthorityError(
                "the launch's configuration bytes do not hash to its"
                " recorded identity")
        config = json.loads(data.decode("utf-8"))
        if not (config.get("deployment") or {}).get("self_update"):
            return None
        authority = config.get("authority") or {}
        if self.repo_path is None or not authority.get("repo_path"):
            return None
        if str(authority["repo_path"]).replace("/", "\\").rstrip("\\").lower(
                ) != str(self.repo_path).replace("/", "\\").rstrip("\\"
                                                              ).lower():
            raise PublicationAuthorityError(
                "the configuration publishes to %s, this authority to %s"
                % (authority["repo_path"], self.repo_path))
        delegation = self._delegation(delegation_hash)
        target = "refs/heads/main"
        roots = root_commits(self.repo_path, target)
        if not roots:
            raise PublicationAuthorityError(
                "the repository %s has no history at %s" % (self.repo_path,
                                                            target))
        payload = {
            "kind": ALLOWANCE_KIND,
            "repository_id": authority.get("repository_id") or "autobot",
            "root_commits": roots,
            "target_ref": target,
            "effect_kind": PUBLICATION_EFFECT,
            "delegation_id": delegation.get("delegation_id"),
            "delegation_hash": delegation_hash,
            "review_requirement": REVIEW_BEFORE_PUBLICATION,
            "permitted_uses": STANDING_USES,
            "validity": {"kind": "launch", "launch_id": launch["launch_id"]},
            "configuration": {
                "effective_sha256": launch["configuration"][
                    "effective_sha256"],
                "address": launch["configuration_address"],
                "section": {"deployment": {"self_update": True},
                            "authority": {"repo_path": authority[
                                "repo_path"]}}},
            "established_by": established_by or {
                "rule": "DEC-35/DEC-40: the frozen configuration's"
                        " [deployment] self_update, at a driver start"},
        }
        allowance_id = _identity("pa", {k: payload[k] for k in payload
                                        if k != "established_by"})
        address = self._store_payload(dict(payload,
                                           allowance_id=allowance_id))
        now = instant(self.clock.now())
        with self.db.transaction() as cur:
            self.sequencer._assert_lease(cur)
            cur.execute(
                "INSERT OR IGNORE INTO publication_allowances (allowance_id,"
                " kind, repository_id, root_commits, target_ref,"
                " effect_kind, delegation_id, delegation_hash,"
                " review_requirement, permitted_uses, validity,"
                " configuration, established_by, payload_sha256,"
                " established_utc) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
                " ?, ?, ?, ?)",
                (allowance_id, ALLOWANCE_KIND, payload["repository_id"],
                 _dumps(roots), target, PUBLICATION_EFFECT,
                 payload["delegation_id"], delegation_hash,
                 REVIEW_BEFORE_PUBLICATION, STANDING_USES,
                 _dumps(payload["validity"]),
                 _dumps(payload["configuration"]),
                 _dumps(payload["established_by"]), address, now))
            if cur.rowcount == 1:
                journal.append(cur, journal.transition_record(
                    machine="publication_allowance", subject_id=allowance_id,
                    rule="ch2:establish-allowance", to_state="ESTABLISHED",
                    recorded_utc=now,
                    facts=_clean({"kind": ALLOWANCE_KIND,
                                  "launch_id": launch["launch_id"],
                                  "configuration_sha256": payload[
                                      "configuration"]["effective_sha256"],
                                  "delegation_id": payload["delegation_id"],
                                  "target_ref": target,
                                  "permitted_uses": STANDING_USES,
                                  "payload_sha256": address})))
        return self.allowance(allowance_id)

    def record_operator_authorization(self, entries, operator_word):
        """Your word, against exact work: one OperatorPublicationAuthorization
        with one entry (one use) per sequence. ``entries`` are each
        ``{"sequence_id", "commit", "expected_old", "target_ref"?,
        "objective_id"?}`` as the operator's command resolved them; each is
        bound again here (``bind_work``), and a sequence that already has a
        permit, or is named twice, is refused. ``operator_word`` records who
        said what, where and when. Idempotent."""
        if not entries:
            raise PublicationAuthorityError(
                "an authorization names at least one sequence")
        if not isinstance(operator_word, dict) or not operator_word.get(
                "words"):
            raise PublicationAuthorityError(
                "an authorization records the operator's words")
        bound, seen = [], set()
        for entry in entries:
            sequence_id = entry.get("sequence_id")
            if sequence_id in seen:
                raise PublicationAuthorityError(
                    "%s is named twice" % sequence_id)
            seen.add(sequence_id)
            if self._one("SELECT 1 AS x FROM permit_state WHERE sequence_id"
                         " = ?", (sequence_id,)) is not None:
                raise PublicationAuthorityError(
                    "%s has a permit already" % sequence_id)
            binding = self.bind_work(sequence_id, entry.get("commit"),
                                     entry.get("expected_old"),
                                     entry.get("target_ref"))
            binding["objective_id"] = entry.get("objective_id")
            bound.append(binding)
        bound.sort(key=lambda b: b["sequence_id"])
        keys = ("sequence_id", "attempt_id", "candidate_commit",
                "candidate_tree", "repository_id", "root_commits",
                "target_ref", "expected_old")
        authorization_id = _identity("oa", {
            "word": operator_word,
            "entries": [{k: b[k] for k in keys} for b in bound]})
        payload = {"kind": AUTHORIZATION_KIND,
                   "authorization_id": authorization_id,
                   "operator_word": operator_word,
                   "entries": [dict({k: b[k] for k in keys},
                                    objective_id=b.get("objective_id"),
                                    permitted_uses=1) for b in bound]}
        address = self._store_payload(payload)
        now = instant(self.clock.now())
        with self.db.transaction() as cur:
            self.sequencer._assert_lease(cur)
            cur.execute(
                "INSERT OR IGNORE INTO operator_authorizations"
                " (authorization_id, operator_word, entry_count,"
                " payload_sha256, recorded_utc) VALUES (?, ?, ?, ?, ?)",
                (authorization_id, _dumps(operator_word), len(bound),
                 address, now))
            if cur.rowcount == 1:
                for b in bound:
                    entry_id = _identity("oe", {"authorization":
                                                authorization_id,
                                                "sequence": b["sequence_id"]})
                    cur.execute(
                        "INSERT INTO operator_authorization_entries"
                        " (entry_id, authorization_id, sequence_id,"
                        " objective_id, attempt_id, candidate_commit,"
                        " candidate_tree, repository_id, root_commits,"
                        " target_ref, expected_old, permitted_uses)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)",
                        (entry_id, authorization_id, b["sequence_id"],
                         b.get("objective_id"), b["attempt_id"],
                         b["candidate_commit"], b["candidate_tree"],
                         b["repository_id"], _dumps(b["root_commits"]),
                         b["target_ref"], b["expected_old"]))
                journal.append(cur, journal.transition_record(
                    machine="operator_authorization",
                    subject_id=authorization_id,
                    rule="ch2:record-operator-authorization",
                    to_state="RECORDED", recorded_utc=now,
                    facts={"kind": AUTHORIZATION_KIND,
                           "sequences": [b["sequence_id"] for b in bound],
                           "payload_sha256": address}))
        return self.authorization(authorization_id)

    def record_request(self, sequence_id, commit, expected_old,
                       objective_id=None, review=None, requested_by=None,
                       attempt_id=None, target_ref=None):
        """A PublicationRequest for one verified candidate: the binding is
        made here (``bind_work``); ``review`` (the accepting review the
        asker found, or None) and ``requested_by`` (who asked, why now) are
        recorded as the asker said them and read again before any permit.
        Idempotent: the same binding is the same request."""
        binding = self.bind_work(sequence_id, commit, expected_old,
                                 target_ref, attempt_id)
        material = {k: binding[k] for k in (
            "sequence_id", "attempt_id", "candidate_commit",
            "candidate_tree", "repository_id", "root_commits", "target_ref",
            "expected_old", "delegation_id", "delegation_hash")}
        material["review"] = review
        request_id = _identity("pq", material)
        existing = self.request(request_id)
        if existing is not None:
            return existing  # the same binding is the same request
        payload = dict(material, kind=REQUEST_KIND, request_id=request_id,
                       objective_id=objective_id,
                       record_hash=binding["record_hash"],
                       changed_paths=binding["changed_paths"],
                       requested_by=requested_by or {})
        address = self._store_payload(payload)
        now = instant(self.clock.now())
        with self.db.transaction() as cur:
            self.sequencer._assert_lease(cur)
            cur.execute(
                "INSERT OR IGNORE INTO publication_requests (request_id,"
                " sequence_id, attempt_id, objective_id, record_hash,"
                " candidate_commit, candidate_tree, repository_id,"
                " root_commits, target_ref, expected_old, delegation_id,"
                " delegation_hash, changed_paths, review, requested_by,"
                " payload_sha256, recorded_utc) VALUES (?, ?, ?, ?, ?, ?, ?,"
                " ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (request_id, sequence_id, binding["attempt_id"],
                 objective_id, binding["record_hash"],
                 binding["candidate_commit"], binding["candidate_tree"],
                 binding["repository_id"], _dumps(binding["root_commits"]),
                 binding["target_ref"], binding["expected_old"],
                 binding["delegation_id"], binding["delegation_hash"],
                 _dumps(binding["changed_paths"]),
                 _dumps(review) if review is not None else None,
                 _dumps(requested_by or {}), address, now))
            if cur.rowcount == 1:
                journal.append(cur, journal.transition_record(
                    machine="publication_request", subject_id=request_id,
                    rule="ch2:record-publication-request", to_state="RECORDED",
                    recorded_utc=now,
                    facts=_clean({"kind": REQUEST_KIND,
                                  "sequence_id": sequence_id,
                                  "attempt_id": binding["attempt_id"],
                                  "candidate_commit": commit,
                                  "target_ref": binding["target_ref"],
                                  "expected_old": expected_old,
                                  "payload_sha256": address})))
        return self.request(request_id)

    # ------------------------------------------------------- derivation

    def _standing_basis(self, objective_id):
        """"standing" for the standing objective's own work, a receipt id
        for an objective it received (standing-admission/v1), else None."""
        if self.plan_conn is None or not objective_id:
            return None
        row = self.plan_conn.execute("SELECT value FROM meta WHERE key = ?",
                                     (STANDING_OBJECTIVE_META,)).fetchone()
        standing = row[0] if row else None
        if standing:
            status = self.plan_conn.execute(
                "SELECT status FROM objectives WHERE objective_id = ?",
                (standing,)).fetchone()
            if status is None or status[0] != "ACTIVE":
                standing = None
        if not standing:
            return None
        if objective_id == standing:
            return "standing"
        try:
            receipt = self.plan_conn.execute(
                "SELECT receipt_id FROM standing_receipts WHERE objective_id"
                " = ? ORDER BY created_utc, receipt_id LIMIT 1",
                (objective_id,)).fetchone()
        except Exception:
            return None
        return receipt[0] if receipt else None

    def _recorded_scope(self):
        """The standing objective's scope as the operator recorded it
        (``objectives --standing``), or None."""
        if self.plan_conn is None:
            return None
        row = self.plan_conn.execute("SELECT value FROM meta WHERE key = ?",
                                     (STANDING_SCOPE_META,)).fetchone()
        return _loads(row[0], None) if row else None

    def _proposal_body(self, sequence_id):
        row = self.plan_conn.execute(
            "SELECT class, body, objective_id FROM proposals WHERE"
            " sequence_id = ? AND status = 'ADMITTED' ORDER BY created_utc,"
            " rowid LIMIT 1", (sequence_id,)).fetchone()
        if row is None:
            return None, {}, None
        return row[0], _loads(row[1], {}) or {}, row[2]

    def objective_of(self, sequence_id):
        """The objective whose admitted contract proposal froze a sequence
        (plan store), or None."""
        if self.plan_conn is None:
            return None
        return self._proposal_body(sequence_id)[2]

    def accepting_review(self, sequence_id, attempt_id, commit):
        """The independent review that accepted exactly this candidate
        before publication (review-before-publication/v1), read from the
        records, or None: every review before publication of the sequence's
        record, newest staffed first; the newest that finished, examined
        exactly this attempt's commit and stated a judgment governs; it
        must accept (ACCEPT or ACCEPT_WITH_NOTES), by a specialist who did
        not make the candidate. Under a policy of more than one review
        (D-TF-116) the governing review of each obligation counts, and the
        policy's result must be SATISFIED."""
        from .review_evidence import (ACCEPTING_JUDGMENTS, POLICIES,
                                      REVIEW_EXAMINED, SATISFIED,
                                      grounding_governs, policy_result)
        if self.plan_conn is None:
            return None
        seq = self._one("SELECT record_hash FROM sequences WHERE sequence_id"
                        " = ?", (sequence_id,))
        if seq is None:
            return None
        objective_id = self.objective_of(sequence_id)
        policy_row = self.plan_conn.execute(
            "SELECT value FROM meta WHERE key = ?",
            ("review_policy:%s" % objective_id,)).fetchone() \
            if objective_id else None
        policy_id = policy_row[0] if policy_row and \
            policy_row[0] in POLICIES else None
        if policy_id is not None and \
                POLICIES[policy_id]["required_reviews"] > 1:
            return self._policy_review(sequence_id, attempt_id, commit,
                                       seq["record_hash"], policy_id,
                                       policy_result, SATISFIED,
                                       REVIEW_EXAMINED, grounding_governs)
        authors = {r[0] for r in self.plan_conn.execute(
            "SELECT specialist_id FROM project_assignments WHERE sequence_id"
            " = ? AND status != 'ABANDONED'", (sequence_id,)).fetchall()}
        for row in self.plan_conn.execute(
                "SELECT a.sequence_id, a.attempt_id, a.specialist_id,"
                " a.execution FROM project_assignments a JOIN proposals p ON"
                " p.sequence_id = a.sequence_id WHERE p.class ="
                " 'REQUEST_REVIEW' AND p.status = 'ADMITTED' ORDER BY a.rowid"
                " DESC").fetchall():
            review_sequence, review_attempt, reviewer, execution = row
            _cls, body, _objective = self._proposal_body(review_sequence)
            review_of = body.get("review_of") or {}
            if not review_of.get("before_publication") or \
                    review_of.get("record_hash") != seq["record_hash"]:
                continue
            execution = _loads(execution, {}) or {}
            examined = execution.get("candidate_review") or {}
            said = execution.get("review") or {}
            state = self._one("SELECT state FROM sequences WHERE sequence_id"
                              " = ?", (review_sequence,))
            if state is None or state["state"] != "COMPLETED" or \
                    said.get("verdict") != REVIEW_EXAMINED or \
                    said.get("judgment") is None or \
                    examined.get("attempt_id") != attempt_id or \
                    examined.get("commit") != commit:
                continue
            # D-TF-114: a review bound to an obligation governs only once
            # its factual evidence was grounded.
            if not grounding_governs(execution):
                continue
            if said["judgment"] not in ACCEPTING_JUDGMENTS or \
                    reviewer in authors:
                return None
            return {"sequence_id": review_sequence,
                    "attempt_id": review_attempt,
                    "specialist_id": reviewer,
                    "judgment": said["judgment"], "commit": commit,
                    "record_hash": seq["record_hash"],
                    "grounding": (execution.get("review_grounding") or {}
                                  ).get("result")}
        return None

    def _policy_review(self, sequence_id, attempt_id, commit, record_hash,
                       policy_id, policy_result, satisfied, examined_word,
                       grounding_governs):
        """Under a policy of more than one review: each obligation's newest
        finished review before publication that examined exactly this
        candidate, stated a judgment and grounded its facts, judged by the
        policy. Returns the binding with the policy's result when it is
        SATISFIED, else None."""
        authors = [r[0] for r in self.plan_conn.execute(
            "SELECT specialist_id FROM project_assignments WHERE sequence_id"
            " = ? AND status != 'ABANDONED'", (sequence_id,)).fetchall()]
        slots = {}
        for row in self.plan_conn.execute(
                "SELECT a.sequence_id, a.attempt_id, a.specialist_id,"
                " a.execution FROM project_assignments a JOIN proposals p ON"
                " p.sequence_id = a.sequence_id WHERE p.class ="
                " 'REQUEST_REVIEW' AND p.status = 'ADMITTED' ORDER BY"
                " a.rowid").fetchall():
            review_sequence, review_attempt, reviewer, execution = row
            _cls, body, _objective = self._proposal_body(review_sequence)
            review_of = body.get("review_of") or {}
            if not review_of.get("before_publication") or \
                    review_of.get("record_hash") != record_hash:
                continue
            execution = _loads(execution, {}) or {}
            examined = execution.get("candidate_review") or {}
            said = execution.get("review") or {}
            state = self._one("SELECT state FROM sequences WHERE sequence_id"
                              " = ?", (review_sequence,))
            if state is None or state["state"] != "COMPLETED" or \
                    said.get("verdict") != examined_word or \
                    said.get("judgment") is None or \
                    examined.get("attempt_id") != attempt_id or \
                    examined.get("commit") != commit or \
                    not grounding_governs(execution):
                continue
            obligation = execution.get("review_obligation") or \
                review_of.get("obligation") or {}
            slot = obligation.get("independence_slot") or 1
            slots[slot] = {
                "slot": slot, "obligation_id": obligation.get(
                    "obligation_id"),
                "review": {"sequence_id": review_sequence,
                           "attempt_id": review_attempt,
                           "specialist_id": reviewer,
                           "judgment": said["judgment"],
                           "grounding": (execution.get("review_grounding")
                                         or {}).get("result")}}
        result = policy_result(policy_id, [slots[s] for s in sorted(slots)],
                               authors)
        if result["result"] != satisfied:
            return None
        newest = slots[sorted(slots)[-1]]["review"]
        return dict(newest, commit=commit, record_hash=record_hash,
                    policy_result=result)

    def _standing_reasons(self, allowance, request, now_value):
        """Why the standing allowance does not cover a request, [] when it
        does, with the facts read: (reasons, facts)."""
        reasons, facts = [], {}
        validity = allowance.get("validity") or {}
        if validity.get("kind") != "launch" or validity.get(
                "launch_id") != self.current_launch:
            reasons.append("the allowance belongs to launch %s, not this"
                           " launch" % validity.get("launch_id"))
        if allowance["remaining_uses"] <= 0:
            reasons.append("the allowance's %d uses are spent"
                           % allowance["permitted_uses"])
        objective_id = request.get("objective_id") or self.objective_of(
            request["sequence_id"])
        basis = self._standing_basis(objective_id)
        facts["standing_basis"] = basis
        if basis is None:
            reasons.append("%s is not the standing objective's work"
                           % objective_id)
        if request["root_commits"] != allowance["root_commits"]:
            reasons.append("the repository is not the allowance's")
        if request["target_ref"] != allowance["target_ref"]:
            reasons.append("target %s is not the allowance's %s"
                           % (request["target_ref"], allowance["target_ref"]))
        if request["expected_old"] != now_value:
            reasons.append("the target is at %s, not the expected old value"
                           " %s" % (str(now_value)[:12],
                                    request["expected_old"][:12]))
        recorded = self._recorded_scope()
        repository = (recorded or {}).get("repository") or {}
        if repository and repository.get("root_commits") != \
                request["root_commits"]:
            reasons.append("the repository is not the one the standing"
                           " objective's recorded scope names")
        if repository and repository.get("canonical_ref") not in (
                None, request["target_ref"]):
            reasons.append("target %s is not the recorded scope's %s" % (
                request["target_ref"], repository.get("canonical_ref")))
        if request["delegation_hash"] != allowance["delegation_hash"]:
            reasons.append("the work's delegation %s is not the allowance's"
                           " %s" % (request["delegation_id"],
                                    allowance["delegation_id"]))
            scope = None
        else:
            # The operator's recorded scope may name more surfaces the
            # allowance never publishes; it can only narrow the reach.
            named = [p for p in (((recorded or {}).get("admission") or {})
                                 .get("candidates") or {}).get(
                                     "excluded_paths") or []
                     if isinstance(p, str)]
            excluded = list(DELEGATION_EXCLUDED_AUTHORITY_SURFACES) + [
                p for p in named
                if p not in DELEGATION_EXCLUDED_AUTHORITY_SURFACES]
            scope = delegation_scope(request["changed_paths"],
                                     self._delegation(
                                         allowance["delegation_hash"]),
                                     excluded)
            facts["scope"] = scope
            if scope["outside_delegation"]:
                reasons.append("it changes paths outside the delegation: %s"
                               % ", ".join(scope["outside_delegation"]))
            if scope["excluded_surfaces_touched"]:
                reasons.append(
                    "it changes delegation-excluded authority surfaces: %s"
                    % ", ".join(sorted({s for hit in scope[
                        "excluded_surfaces_touched"]
                        for s in hit["surfaces"]})))
        if allowance["review_requirement"] == REVIEW_BEFORE_PUBLICATION:
            review = self.accepting_review(request["sequence_id"],
                                           request["attempt_id"],
                                           request["candidate_commit"])
            facts["review"] = review
            if review is None:
                reasons.append("no independent review accepted this"
                               " candidate before publication")
        return reasons, facts

    def _operator_reasons(self, entry, request, now_value):
        reasons = []
        for key in ("sequence_id", "attempt_id", "candidate_commit",
                    "candidate_tree", "repository_id", "target_ref",
                    "expected_old"):
            if entry[key] != request[key]:
                reasons.append("%s %s is not the authorized %s" % (
                    key, str(request[key])[:16], str(entry[key])[:16]))
        if entry["root_commits"] != request["root_commits"]:
            reasons.append("the repository is not the authorized one")
        if entry.get("used_by"):
            reasons.append("the entry's one use is spent (%s)"
                           % entry["used_by"])
        if request["expected_old"] != now_value:
            reasons.append("the target is at %s, not the expected old value"
                           " %s" % (str(now_value)[:12],
                                    request["expected_old"][:12]))
        return reasons

    def derive_permits(self, sequence_ids=None):
        """Derive the PublicationPermit of every request that has none and
        whose sequence is still VERIFIED with no permit: the first source in
        ``SOURCE_ORDER`` that covers it grants one use, recorded with the
        request, the source and every check it passed, in one transaction
        with the Sequencer's permit counters. A request no source covers
        is evaluated once per distinct set of sources (``NO_MATCH`` with
        each source's reasons). Returns the permits derived."""
        derived = []
        for request in self.requests():
            if sequence_ids is not None and \
                    request["sequence_id"] not in sequence_ids:
                continue
            if self._one("SELECT 1 AS x FROM publication_permits WHERE"
                         " request_id = ? OR sequence_id = ?",
                         (request["request_id"],
                          request["sequence_id"])) is not None:
                continue
            seq = self._one("SELECT state, current_attempt_id FROM sequences"
                            " WHERE sequence_id = ?",
                            (request["sequence_id"],))
            if seq is None or seq["state"] != "VERIFIED" or \
                    seq["current_attempt_id"] != request["attempt_id"]:
                continue
            if self._one("SELECT 1 AS x FROM permit_state WHERE sequence_id"
                         " = ?", (request["sequence_id"],)) is not None:
                continue
            permit = self._derive_one(request)
            if permit is not None:
                derived.append(permit)
        return derived

    def _derive_one(self, request):
        now_value = ref_value(self.repo_path, request["target_ref"]) \
            if self.repo_path is not None else None
        sources, reasons = [], []
        for entry in self._rows(
                "SELECT * FROM operator_authorization_entries WHERE"
                " sequence_id = ? ORDER BY entry_id",
                (request["sequence_id"],)):
            entry = self._entry(entry)
            sources.append([OPERATOR_AUTHORIZATION, entry["entry_id"]])
            why = self._operator_reasons(entry, request, now_value)
            if not why:
                return self._grant(request, OPERATOR_AUTHORIZATION,
                                   entry["entry_id"], {
                                       "authorization_id":
                                           entry["authorization_id"],
                                       "target_value": now_value})
            reasons.append({"source": [OPERATOR_AUTHORIZATION,
                                       entry["entry_id"]], "reasons": why})
        for allowance in self.allowances():
            sources.append([STANDING_ALLOWANCE, allowance["allowance_id"]])
            why, facts = self._standing_reasons(allowance, request,
                                                now_value)
            if not why:
                return self._grant(request, STANDING_ALLOWANCE,
                                   allowance["allowance_id"],
                                   dict(facts, target_value=now_value,
                                        uses_before=allowance[
                                            "uses_derived"]))
            if allowance.get("validity", {}).get("launch_id") == \
                    self.current_launch:
                reasons.append({"source": [STANDING_ALLOWANCE,
                                           allowance["allowance_id"]],
                                "reasons": why})
        self._evaluate(request, sources, reasons)
        return None

    def _grant(self, request, source_kind, source_id, facts):
        permit_id = _identity("pp", {"request": request["request_id"],
                                     "source": [source_kind, source_id]})
        derivation = {"rule": DERIVATION_RULE, "request_id":
                      request["request_id"], "source": [source_kind,
                                                        source_id],
                      "checks": _clean(facts)}
        payload = {"kind": PERMIT_KIND, "permit_id": permit_id,
                   "request_id": request["request_id"],
                   "source_kind": source_kind, "source_id": source_id,
                   "sequence_id": request["sequence_id"],
                   "attempt_id": request["attempt_id"],
                   "candidate_commit": request["candidate_commit"],
                   "candidate_tree": request["candidate_tree"],
                   "repository_id": request["repository_id"],
                   "target_ref": request["target_ref"],
                   "expected_old": request["expected_old"],
                   "permitted_uses": 1, "derivation": derivation}
        address = self._store_payload(payload)
        now = instant(self.clock.now())
        with self.db.transaction() as cur:
            self.sequencer._assert_lease(cur)
            if cur.execute("SELECT 1 FROM permit_state WHERE sequence_id ="
                           " ?", (request["sequence_id"],)).fetchone():
                return None
            cur.execute(
                "INSERT INTO publication_permits (permit_id, request_id,"
                " sequence_id, source_kind, source_id, attempt_id,"
                " candidate_commit, candidate_tree, repository_id,"
                " target_ref, expected_old, permitted_uses, derivation,"
                " payload_sha256, derived_utc) VALUES (?, ?, ?, ?, ?, ?, ?,"
                " ?, ?, ?, ?, 1, ?, ?, ?)",
                (permit_id, request["request_id"], request["sequence_id"],
                 source_kind, source_id, request["attempt_id"],
                 request["candidate_commit"], request["candidate_tree"],
                 request["repository_id"], request["target_ref"],
                 request["expected_old"], _dumps(derivation), address, now))
            journal.append(cur, journal.transition_record(
                machine="publication_permit", subject_id=permit_id,
                rule="ch2:derive-permit", to_state="DERIVED",
                recorded_utc=now,
                facts={"kind": PERMIT_KIND,
                       "request_id": request["request_id"],
                       "sequence_id": request["sequence_id"],
                       "source_kind": source_kind, "source_id": source_id,
                       "rule": DERIVATION_RULE,
                       "payload_sha256": address}))
            # obj-23: the Sequencer's permit counters, in this transaction.
            cur.execute(
                "INSERT INTO permit_state (sequence_id, permitted_uses,"
                " consumed_uses, reserved_uses, version) VALUES (?, 1, 0, 0,"
                " 1)", (request["sequence_id"],))
            journal.append(cur, journal.transition_record(
                machine="standing_permit_state",
                subject_id=request["sequence_id"], rule="ch2:grant-permit",
                to_state="GRANTED", recorded_utc=now,
                facts={"permitted_uses": 1, "permit_id": permit_id,
                       "source_kind": source_kind, "source_id": source_id}))
        return self.permit_for(request["sequence_id"])

    def _evaluate(self, request, sources, reasons):
        sources_digest = digest(sorted(sources))
        evaluation_id = _identity("pe", {"request": request["request_id"],
                                         "sources": sources_digest})
        if self._one("SELECT 1 AS x FROM publication_evaluations WHERE"
                     " evaluation_id = ?", (evaluation_id,)) is not None:
            return evaluation_id  # the same sources, the same evaluation
        now = instant(self.clock.now())
        with self.db.transaction() as cur:
            self.sequencer._assert_lease(cur)
            cur.execute(
                "INSERT OR IGNORE INTO publication_evaluations"
                " (evaluation_id, request_id, sources_digest, result,"
                " reasons, evaluated_utc) VALUES (?, ?, ?, ?, ?, ?)",
                (evaluation_id, request["request_id"], sources_digest,
                 NO_MATCH, _dumps(reasons), now))
            if cur.rowcount == 1:
                journal.append(cur, journal.transition_record(
                    machine="publication_request",
                    subject_id=request["request_id"],
                    rule="ch2:evaluate-publication-request",
                    to_state=NO_MATCH, recorded_utc=now,
                    facts={"evaluation_id": evaluation_id,
                           "sources": len(sources),
                           "sources_digest": sources_digest}))
        return evaluation_id

    # ---------------------------------------------------- consumption

    def permit_covers(self, sequence_id, attempt_id, effect):
        """Whether the permit a sequence holds may be used by this attempt
        for this effect: a derived PublicationPermit is used only by the
        attempt, commit, target and expected old value it binds. A permit
        granted before D-TF-110 has no record and covers its sequence, as
        it did."""
        permit = self.permit_for(sequence_id)
        if permit is None:
            return True
        return bool(effect) and permit["attempt_id"] == attempt_id and \
            permit["candidate_commit"] == effect.get("new_value") and \
            permit["target_ref"] == effect.get("target_ref") and \
            permit["expected_old"] == effect.get("expected_old")
