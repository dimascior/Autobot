"""The dedicated authoritative database (D-62, D-67, D-68, D-70).

Stdlib ``sqlite3`` only, in a dedicated ``autobot.db``: WAL journal mode,
``foreign_keys=ON``, ``synchronous=FULL``, a bounded busy timeout and
explicit ``BEGIN IMMEDIATE`` transactions. No ORM. Migrations are explicit,
monotonic and non-destructive, and a database newer than the running code is
refused (D-70). The old coordinator ledger is a different file and is never
touched by this module (D-64).
"""

import sqlite3
from contextlib import contextmanager

from .models import SchemaTooNew

SCHEMA_VERSION = 11

# Schema v1 (D-67): explicit state tables for Sequence, Attempt,
# InstanceLease, permit state/reservations and EffectIntent, plus the
# object/content index and the TransitionRecord journal. Terminal-state sets
# in partial indexes mirror models.py (which a test pins to states.json).
_DDL_V1 = (
    """CREATE TABLE IF NOT EXISTS objects (
        object_hash TEXT PRIMARY KEY,
        kind TEXT NOT NULL,
        content_address TEXT NOT NULL,
        minted_utc TEXT NOT NULL
    )""",
    # SEM-19 / D-23: the Registry enforces repository_id uniqueness — one
    # logical repository per id; a newer declaration for the same repository
    # is a revision of that binding.
    """CREATE TABLE IF NOT EXISTS declarations (
        repository_id TEXT PRIMARY KEY,
        object_hash TEXT NOT NULL REFERENCES objects(object_hash)
    )""",
    # Frozen TaskContractRecords: digests stored beside the record, never
    # inside the hashed bytes (D-33, INV-72).
    """CREATE TABLE IF NOT EXISTS records (
        record_hash TEXT PRIMARY KEY,
        task_contract_id TEXT NOT NULL,
        requirement_digest TEXT NOT NULL,
        contract_digest TEXT NOT NULL,
        content_address TEXT NOT NULL,
        eligibility TEXT NOT NULL,
        frozen_utc TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS admissions (
        admission_id INTEGER PRIMARY KEY AUTOINCREMENT,
        state TEXT NOT NULL CHECK (state IN
            ('RECEIVED','DRAFT','QUEUED_FOR_YOU','FROZEN','DUPLICATE','REJECTED')),
        payload_content_address TEXT NOT NULL,
        submitted_by TEXT NOT NULL,
        contract_digest TEXT,
        record_hash TEXT,
        issues TEXT,
        received_utc TEXT NOT NULL,
        decided_utc TEXT
    )""",
    # obj-08: ledger state row, by_id_and_version. fence is the sequence's
    # current fence (INV-13); INV-54 allows a second live Sequence for the
    # same contract_digest only under force_new_sequence, so liveness per
    # digest is checked in the admission transaction, not by a unique index.
    """CREATE TABLE IF NOT EXISTS sequences (
        sequence_id TEXT PRIMARY KEY,
        record_hash TEXT NOT NULL REFERENCES records(record_hash),
        requirement_digest TEXT NOT NULL,
        contract_digest TEXT NOT NULL,
        state TEXT NOT NULL,
        version INTEGER NOT NULL CHECK (version >= 1 AND version <= 9007199254740991),
        fence INTEGER NOT NULL CHECK (fence >= 0 AND fence <= 9007199254740991),
        current_attempt_id TEXT,
        created_utc TEXT NOT NULL,
        updated_utc TEXT NOT NULL
    )""",
    """CREATE INDEX IF NOT EXISTS idx_sequences_contract
        ON sequences(contract_digest)""",
    # obj-09-backed attempt rows. INV-12: one current (non-terminal) attempt
    # per Sequence, enforced durably by a partial unique index.
    """CREATE TABLE IF NOT EXISTS attempts (
        attempt_id TEXT PRIMARY KEY,
        sequence_id TEXT NOT NULL REFERENCES sequences(sequence_id),
        state TEXT NOT NULL,
        version INTEGER NOT NULL CHECK (version >= 1 AND version <= 9007199254740991),
        fence INTEGER NOT NULL CHECK (fence >= 1 AND fence <= 9007199254740991),
        attempt_contract_hash TEXT NOT NULL REFERENCES objects(object_hash),
        created_utc TEXT NOT NULL,
        updated_utc TEXT NOT NULL
    )""",
    """CREATE UNIQUE INDEX IF NOT EXISTS idx_attempts_one_current
        ON attempts(sequence_id)
        WHERE state NOT IN ('VERIFIED','REJECTED','FAILED','STALE','FENCED','RECONCILED')""",
    # obj-39 / INV-25a: one InstanceLease holder at a time. A single row;
    # epoch increases on every (re)acquisition and fences out stale holders.
    """CREATE TABLE IF NOT EXISTS instance_lease (
        lease_key TEXT PRIMARY KEY CHECK (lease_key = 'sequencer'),
        holder TEXT NOT NULL,
        epoch INTEGER NOT NULL CHECK (epoch >= 1 AND epoch <= 9007199254740991),
        acquired_utc TEXT NOT NULL,
        expires_utc TEXT NOT NULL
    )""",
    # obj-23: per-Sequence standing permit counters. INV-48's arithmetic is a
    # table CHECK as well as runtime logic.
    """CREATE TABLE IF NOT EXISTS permit_state (
        sequence_id TEXT PRIMARY KEY REFERENCES sequences(sequence_id),
        permitted_uses INTEGER NOT NULL CHECK (permitted_uses >= 0 AND permitted_uses <= 9007199254740991),
        consumed_uses INTEGER NOT NULL DEFAULT 0 CHECK (consumed_uses >= 0),
        reserved_uses INTEGER NOT NULL DEFAULT 0 CHECK (reserved_uses >= 0),
        version INTEGER NOT NULL CHECK (version >= 1 AND version <= 9007199254740991),
        CHECK (consumed_uses + reserved_uses <= permitted_uses)
    )""",
    # obj-24 / INV-42: permit uses are reservation rows; INV-60: each has its
    # own renewable lease window.
    """CREATE TABLE IF NOT EXISTS reservations (
        reservation_id TEXT PRIMARY KEY,
        sequence_id TEXT NOT NULL REFERENCES permit_state(sequence_id),
        attempt_id TEXT NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('RESERVED','CONSUMED','RELEASED')),
        lease_expires_utc TEXT NOT NULL,
        created_utc TEXT NOT NULL,
        updated_utc TEXT NOT NULL
    )""",
    # obj-25: EffectIntent rows (schema now per D-67; lifecycle lands after
    # the D-71 milestone passes).
    """CREATE TABLE IF NOT EXISTS effect_intents (
        intent_id TEXT PRIMARY KEY,
        effect_id TEXT NOT NULL,
        intent_class TEXT NOT NULL,
        state TEXT NOT NULL,
        sequence_id TEXT,
        attempt_id TEXT,
        fence INTEGER,
        reservation_id TEXT,
        superseded_intent_id TEXT,
        created_utc TEXT NOT NULL,
        expires_utc TEXT,
        hard_timeout_utc TEXT,
        version INTEGER NOT NULL CHECK (version >= 1 AND version <= 9007199254740991)
    )""",
    # obj-32: append-only admission journal facts (payload preserved in the
    # CAS by content address).
    """CREATE TABLE IF NOT EXISTS duplicate_admissions (
        duplicate_admission_id TEXT PRIMARY KEY,
        payload_contract_digest TEXT NOT NULL,
        existing_record_hash TEXT NOT NULL,
        payload_content_address TEXT NOT NULL,
        submitted_by TEXT NOT NULL,
        received_utc TEXT NOT NULL
    )""",
    # obj-36: the hash-chained TransitionRecord journal (JH-1). payload holds
    # the canonical bytes' UTF-8 text, so every entry re-hashes exactly.
    """CREATE TABLE IF NOT EXISTS transition_journal (
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        entry_hash TEXT NOT NULL UNIQUE,
        previous_hash TEXT,
        payload TEXT NOT NULL,
        appended_utc TEXT NOT NULL
    )""",
)

# Schema v2 (D-70: explicit, monotonic, non-destructive): the obj-25 retry
# identity columns (t-i06's retry_same_effect/target/expected_old are checked
# against durable facts, CORR-56/INV-73).
_DDL_V2 = (
    "ALTER TABLE effect_intents ADD COLUMN target TEXT",
    "ALTER TABLE effect_intents ADD COLUMN expected_old TEXT",
    "ALTER TABLE effect_intents ADD COLUMN new_value TEXT",
)

# Schema v3 (D-70, additive): the attempt execution reference (t-a02's bound
# call identity, the dispatched role, provider, projection and native session
# handle) — one execution per attempt, keyed by the attempt itself.
_DDL_V3 = (
    """CREATE TABLE IF NOT EXISTS attempt_calls (
        attempt_id TEXT PRIMARY KEY REFERENCES attempts(attempt_id),
        role TEXT NOT NULL,
        provider TEXT NOT NULL,
        call_id TEXT NOT NULL,
        projection_address TEXT NOT NULL,
        native_session_id TEXT,
        created_utc TEXT NOT NULL,
        updated_utc TEXT NOT NULL
    )""",
)

# Schema v4 (D-70, additive): the witness-admission seam (M3). Each row is
# one Chapter 1 D-21 structured admission entry — the witness_kind
# discriminator (a registered WitnessRecord object id, obj-11..obj-14), the
# producer (that kind's registered minter, a principals.json id), the D-31
# content address of the exact producer bytes, the D-27 admission instant,
# and the execution correlation (call_id; native session id once known) read
# from the ledger at admission. The identity index makes re-admission of
# identical evidence idempotent. Witness payload SEMANTICS stay Chapter 3's.
_DDL_V4 = (
    """CREATE TABLE IF NOT EXISTS attempt_witnesses (
        admission_id TEXT PRIMARY KEY,
        attempt_id TEXT NOT NULL REFERENCES attempts(attempt_id),
        witness_kind TEXT NOT NULL,
        producer TEXT NOT NULL,
        content_sha256 TEXT NOT NULL,
        call_id TEXT NOT NULL,
        native_session_id TEXT,
        admitted_utc TEXT NOT NULL
    )""",
    """CREATE UNIQUE INDEX IF NOT EXISTS idx_witness_identity
        ON attempt_witnesses(attempt_id, witness_kind, producer, content_sha256)""",
)

# Schema v5 (D-70, additive): the M4 verification surface.
# - attempt_verifications: one authoritative verification result per
#   (attempt, assertion) — the registered mode, the outcome (PASS/FAIL/
#   INCONCLUSIVE from the verifier_runner, or ATTESTED by you under D-52),
#   the producing principal, the D-31 address of the exact receipt bytes
#   (obj-19/obj-20/obj-37) and, when the assertion declares an environment
#   constraint, the obj-18 capture's address. The unique index makes a
#   second admission for the same assertion either idempotent (identical)
#   or a refused conflict — never a silent overwrite.
# - sequences.repairs_used: the t-s11 repair-budget counter, checked
#   against the frozen record's repair_policy.max_repairs.
# - attempt_calls.member_lease_expires_utc: the required-member liveness
#   window t-a12 (lease_expired_required_member_without_result) reads;
#   set when t-a03 binds the native session.
_DDL_V5 = (
    """CREATE TABLE IF NOT EXISTS attempt_verifications (
        verification_id TEXT PRIMARY KEY,
        attempt_id TEXT NOT NULL REFERENCES attempts(attempt_id),
        assertion_id TEXT NOT NULL,
        mode TEXT NOT NULL CHECK (mode IN ('DETERMINISTIC','HUMAN_ATTESTED')),
        verifier_id TEXT NOT NULL,
        outcome TEXT NOT NULL CHECK (outcome IN
            ('PASS','FAIL','INCONCLUSIVE','ATTESTED')),
        by_principal TEXT NOT NULL,
        receipt_sha256 TEXT NOT NULL,
        environment_sha256 TEXT,
        recorded_utc TEXT NOT NULL
    )""",
    """CREATE UNIQUE INDEX IF NOT EXISTS idx_verification_one_per_assertion
        ON attempt_verifications(attempt_id, assertion_id)""",
    "ALTER TABLE sequences ADD COLUMN repairs_used INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE attempt_calls ADD COLUMN member_lease_expires_utc TEXT",
)

# Schema v6 (D-70, additive): the M6 dependency-release surface. One row
# per tier a released predecessor's acceptance can satisfy (its
# record_hash / contract_digest / requirement_digest, the frozen obj-07
# edge_kind vocabulary): t-s41 writes all three in its transaction with
# the obj-30 acceptance reference and the obj-35 release receipt
# reference, and t-s02/t-s03 readiness consumes them as durable ledger
# facts — never inferred graph state. The unique index makes a second
# release of the same tier impossible (duplicate releases are refused at
# the state gate; conflicting rows cannot exist).
_DDL_V6 = (
    """CREATE TABLE IF NOT EXISTS released_edges (
        release_id TEXT PRIMARY KEY,
        predecessor_sequence_id TEXT NOT NULL REFERENCES sequences(sequence_id),
        edge_kind TEXT NOT NULL CHECK (edge_kind IN
            ('RECORD','CONTRACT','REQUIREMENT')),
        edge_value TEXT NOT NULL,
        acceptance_sha256 TEXT NOT NULL,
        release_sha256 TEXT NOT NULL,
        released_utc TEXT NOT NULL
    )""",
    """CREATE UNIQUE INDEX IF NOT EXISTS idx_released_edges_identity
        ON released_edges(predecessor_sequence_id, edge_kind)""",
)

# Schema v7 (D-70, additive): the C3-M1 receipt-admission seam. One row
# per ADMITTED ExecutionReceipt version (obj-15 is append-only:
# re-collection over changed facts makes a new version; the latest is by
# rowid, never by minted id). completeness and evidence_complete_by_utc
# are the DERIVED facts the admission seam re-computed from the ledger
# before admitting the byte-identical payload (D-C3-2); t-a06/t-s09 and
# t-a13/t-s45 consume these columns and never the payload's declared
# fields. The unique identity index makes re-admission of identical bytes
# idempotent.
_DDL_V7 = (
    """CREATE TABLE IF NOT EXISTS attempt_receipts (
        admission_id TEXT PRIMARY KEY,
        attempt_id TEXT NOT NULL REFERENCES attempts(attempt_id),
        content_sha256 TEXT NOT NULL,
        completeness TEXT NOT NULL CHECK (completeness IN
            ('COMPLETE','INCOMPLETE','INTEGRITY_FAILED')),
        evidence_complete_by_utc TEXT NOT NULL,
        minter TEXT NOT NULL,
        call_id TEXT NOT NULL,
        admitted_utc TEXT NOT NULL
    )""",
    """CREATE UNIQUE INDEX IF NOT EXISTS idx_receipt_identity
        ON attempt_receipts(attempt_id, content_sha256)""",
)

# Schema v8 (D-70, additive): the C3-M2 artifact-provenance index. One row
# per PROVENANCE EVENT — an admitted engineering artifact bound to exactly
# one attempt by causal admission (INV-03), with its ledger-derived
# execution correlation and the producer-declared logical identity.
# Byte-identical artifacts from two attempts are two rows; ownership never
# derives from the filesystem (INV-04/INV-22: no mtime anywhere). The
# unique identity index makes re-admission of the same (attempt, logical
# path, bytes) idempotent; a new version of the same logical path is a new
# row, latest by rowid.
_DDL_V8 = (
    """CREATE TABLE IF NOT EXISTS attempt_artifacts (
        admission_id TEXT PRIMARY KEY,
        attempt_id TEXT NOT NULL REFERENCES attempts(attempt_id),
        sequence_id TEXT NOT NULL REFERENCES sequences(sequence_id),
        call_id TEXT NOT NULL,
        role TEXT NOT NULL,
        logical_path TEXT NOT NULL,
        content_sha256 TEXT NOT NULL,
        admitted_utc TEXT NOT NULL
    )""",
    """CREATE UNIQUE INDEX IF NOT EXISTS idx_artifact_identity
        ON attempt_artifacts(attempt_id, logical_path, content_sha256)""",
)

# Schema v9 (D-70, additive): the C4-M1 verification proof objects.
# - attempt_candidates: ONE admitted obj-16 CandidateReceipt per attempt
#   (the unique index is candidate immutability's durable half: a second,
#   different candidate for the same attempt cannot exist). The row carries
#   the D-31 address of the exact canonical bytes the freeze admission
#   validated, the finalization class, and — for SOURCE_MODIFYING work —
#   the bound candidate Git tree identity; t-a05/t-s07 commit it in their
#   transaction and the verifier runner binds it into every obj-19/obj-20.
# - attempt_environments: ONE admitted obj-18 ActualVerificationEnvironment
#   per attempt (environment_probe's capture, D-56). Captured once, bound
#   by every verification receipt; restart never recaptures to obtain a
#   more favorable environment.
_DDL_V9 = (
    """CREATE TABLE IF NOT EXISTS attempt_candidates (
        admission_id TEXT PRIMARY KEY,
        attempt_id TEXT NOT NULL REFERENCES attempts(attempt_id),
        content_sha256 TEXT NOT NULL,
        finalization_class TEXT NOT NULL CHECK (finalization_class IN
            ('READ_ONLY','SOURCE_MODIFYING')),
        candidate_tree TEXT,
        admitted_utc TEXT NOT NULL
    )""",
    """CREATE UNIQUE INDEX IF NOT EXISTS idx_candidate_one_per_attempt
        ON attempt_candidates(attempt_id)""",
    """CREATE TABLE IF NOT EXISTS attempt_environments (
        admission_id TEXT PRIMARY KEY,
        attempt_id TEXT NOT NULL REFERENCES attempts(attempt_id),
        content_sha256 TEXT NOT NULL,
        admitted_utc TEXT NOT NULL
    )""",
    """CREATE UNIQUE INDEX IF NOT EXISTS idx_environment_one_per_attempt
        ON attempt_environments(attempt_id)""",
)

# Schema v10 (D-70, additive): the C4-M2 attestation admission. One
# admitted obj-37 ManualAttestation.ASSERTION per (attempt, assertion) —
# your durable, fully bound authorization (D-52/D-53) with the D-31
# address of the exact attestation bytes. The verification ROW for the
# assertion is written separately, when the verifier runner incorporates
# the admitted attestation into a canonical obj-19 BY_ATTESTATION result
# (``register_attested_result``); the unique index makes a second,
# different attestation for the same assertion a refused conflict, never
# a silent replacement.
_DDL_V10 = (
    """CREATE TABLE IF NOT EXISTS attempt_attestations (
        admission_id TEXT PRIMARY KEY,
        attempt_id TEXT NOT NULL REFERENCES attempts(attempt_id),
        assertion_id TEXT NOT NULL,
        content_sha256 TEXT NOT NULL,
        admitted_utc TEXT NOT NULL
    )""",
    """CREATE UNIQUE INDEX IF NOT EXISTS idx_attestation_one_per_assertion
        ON attempt_attestations(attempt_id, assertion_id)""",
)

# Schema v11 (D-70, additive; work order 6, D-TF-110 to D-TF-113): the
# publication authority's objects (publication_authority.py). A request is
# what the organization asks to publish; an allowance (from the frozen
# configuration) or an operator authorization (your word, per sequence) is
# what may authorize it; a permit (obj-22, the per-sequence grant Chapter 2
# deferred) is derived from one request and one source, in the transaction
# that writes its permit_state counters (obj-23); an evaluation records a
# request no source covered, once per distinct set of sources.
_DDL_V11 = (
    """CREATE TABLE IF NOT EXISTS publication_allowances (
        allowance_id TEXT PRIMARY KEY,
        kind TEXT NOT NULL CHECK (kind = 'StandingPublicationAllowance'),
        repository_id TEXT NOT NULL,
        root_commits TEXT NOT NULL,
        target_ref TEXT NOT NULL,
        effect_kind TEXT NOT NULL,
        delegation_id TEXT NOT NULL,
        delegation_hash TEXT NOT NULL,
        review_requirement TEXT NOT NULL,
        permitted_uses INTEGER NOT NULL CHECK (permitted_uses >= 0
            AND permitted_uses <= 9007199254740991),
        validity TEXT NOT NULL,
        configuration TEXT NOT NULL,
        established_by TEXT NOT NULL,
        payload_sha256 TEXT NOT NULL,
        established_utc TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS operator_authorizations (
        authorization_id TEXT PRIMARY KEY,
        operator_word TEXT NOT NULL,
        entry_count INTEGER NOT NULL CHECK (entry_count >= 1),
        payload_sha256 TEXT NOT NULL,
        recorded_utc TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS operator_authorization_entries (
        entry_id TEXT PRIMARY KEY,
        authorization_id TEXT NOT NULL
            REFERENCES operator_authorizations(authorization_id),
        sequence_id TEXT NOT NULL REFERENCES sequences(sequence_id),
        objective_id TEXT,
        attempt_id TEXT NOT NULL,
        candidate_commit TEXT NOT NULL,
        candidate_tree TEXT NOT NULL,
        repository_id TEXT NOT NULL,
        root_commits TEXT NOT NULL,
        target_ref TEXT NOT NULL,
        expected_old TEXT NOT NULL,
        permitted_uses INTEGER NOT NULL CHECK (permitted_uses = 1)
    )""",
    """CREATE UNIQUE INDEX IF NOT EXISTS idx_operator_entry_once
        ON operator_authorization_entries(authorization_id, sequence_id)""",
    """CREATE TABLE IF NOT EXISTS publication_requests (
        request_id TEXT PRIMARY KEY,
        sequence_id TEXT NOT NULL REFERENCES sequences(sequence_id),
        attempt_id TEXT NOT NULL,
        objective_id TEXT,
        record_hash TEXT NOT NULL,
        candidate_commit TEXT NOT NULL,
        candidate_tree TEXT NOT NULL,
        repository_id TEXT NOT NULL,
        root_commits TEXT NOT NULL,
        target_ref TEXT NOT NULL,
        expected_old TEXT NOT NULL,
        delegation_id TEXT NOT NULL,
        delegation_hash TEXT NOT NULL,
        changed_paths TEXT NOT NULL,
        review TEXT,
        requested_by TEXT NOT NULL,
        payload_sha256 TEXT NOT NULL,
        recorded_utc TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS publication_permits (
        permit_id TEXT PRIMARY KEY,
        request_id TEXT NOT NULL UNIQUE
            REFERENCES publication_requests(request_id),
        sequence_id TEXT NOT NULL UNIQUE REFERENCES sequences(sequence_id),
        source_kind TEXT NOT NULL CHECK (source_kind IN
            ('STANDING_ALLOWANCE', 'OPERATOR_AUTHORIZATION')),
        source_id TEXT NOT NULL,
        attempt_id TEXT NOT NULL,
        candidate_commit TEXT NOT NULL,
        candidate_tree TEXT NOT NULL,
        repository_id TEXT NOT NULL,
        target_ref TEXT NOT NULL,
        expected_old TEXT NOT NULL,
        permitted_uses INTEGER NOT NULL CHECK (permitted_uses = 1),
        derivation TEXT NOT NULL,
        payload_sha256 TEXT NOT NULL,
        derived_utc TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS publication_evaluations (
        evaluation_id TEXT PRIMARY KEY,
        request_id TEXT NOT NULL REFERENCES publication_requests(request_id),
        sources_digest TEXT NOT NULL,
        result TEXT NOT NULL,
        reasons TEXT NOT NULL,
        evaluated_utc TEXT NOT NULL
    )""",
)

_MIGRATIONS = {1: _DDL_V1, 2: _DDL_V2, 3: _DDL_V3, 4: _DDL_V4, 5: _DDL_V5,
               6: _DDL_V6, 7: _DDL_V7, 8: _DDL_V8, 9: _DDL_V9, 10: _DDL_V10,
               11: _DDL_V11}


class Database:
    """One connection, one writer, explicit transactions (D-62, D-63)."""

    def __init__(self, path, busy_timeout_ms=5000):
        self.path = str(path)
        self.conn = sqlite3.connect(self.path, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        cur = self.conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA synchronous=FULL")
        cur.execute("PRAGMA busy_timeout=%d" % int(busy_timeout_ms))
        try:
            self._migrate()
        except BaseException:
            # A refused open (e.g. SchemaTooNew, D-70) must not leak the
            # connection handle it opened.
            self.conn.close()
            raise

    def close(self):
        self.conn.close()

    @contextmanager
    def transaction(self):
        """D-68: the one atomic unit. BEGIN IMMEDIATE takes the write lock up
        front, so verify-mutate-mint-journal commits or none of it exists."""
        cur = self.conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        try:
            yield cur
        except BaseException:
            self.conn.rollback()
            raise
        else:
            self.conn.commit()

    def _migrate(self):
        with self.transaction() as cur:
            cur.execute(
                "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
            )
            row = cur.execute(
                "SELECT value FROM meta WHERE key='schema_version'"
            ).fetchone()
            current = int(row["value"]) if row else 0
            if current > SCHEMA_VERSION:
                raise SchemaTooNew(
                    "autobot.db is schema v%d but this runtime knows v%d; "
                    "refusing to open (D-70)" % (current, SCHEMA_VERSION)
                )
            for version in range(current + 1, SCHEMA_VERSION + 1):
                for statement in _MIGRATIONS[version]:
                    cur.execute(statement)
            if current != SCHEMA_VERSION:
                cur.execute(
                    "INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)",
                    (str(SCHEMA_VERSION),),
                )
