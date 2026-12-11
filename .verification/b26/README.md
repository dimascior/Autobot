# B26 evidence: Pilot 4's terminal state, C8, fulfillment and `--verify`

Collected for the B26 commits at the operator's work order of 2026-11-29:
"Finish the remaining Autobot verification, revision, evidence-generation,
and Driver verification work end to end". Every JSON document here was
written by the committed tools from one generation. None was written by
hand.

## The generation

- **Scan and identity.** The scan is
  `E:\Users\dimas\autobot-proof-snapshots\scans\b26-gen-2`, generation
  `gen:sha256:e7c29250e26a75cd691620a3e0d1e05f7b37b42a5cfe7aa231415fc6ace8f11f`
  (`generation.json`).
- **Extraction** (`scan-extractor/v2` at d800115, gate 20261127-roimpl-325).
  The live databases were read through read-only connections and copied as
  one bounded pair. Pair guard STABLE, driver lease absent, journal head
  5194.
- **Previous generation.** It follows `b26-gen-1`
  (`gen:sha256:a0e60b3d6d0c3ad59a1c685eb4f177d44437183978dcdcf56e7f54a8248a64c7`).
  That is the freeze of Pilot 4's terminal state, taken before any B26
  runtime change. Continuity against it is PASS: nothing moved between the
  two.
- **Verification** (`scan-verifier/v2`, gate roimpl-326):
  - 0 integrity failures;
  - 28 of 28 planted faults caught, over 24 check kinds;
  - CONTINUITY, JOURNAL_CHAIN, ORPHAN_SEQUENCE and SNAPSHOT_FREEZE all
    PASS.

  Its summary is `scan-summary-b26-gen-2.txt`.

## How it was produced

```
python verification/scan/extract.py --repo C:/Users/dimas/swarm-coordinator \
    --scan <scans>/b26-gen-2 --requirements .verification/requirements
python verification/scan/verify.py --scan <scans>/b26-gen-2 \
    --repo C:/Users/dimas/swarm-coordinator --previous <scans>/b26-gen-1 \
    --matrix --run-tests
python verification/scan/package.py --scan <scans>/b26-gen-2 \
    --objective obj-eng-20261128195156 --repo C:/Users/dimas/swarm-coordinator \
    --out .verification/b26 --regression-log regression-roimpl-322.log=<log> \
    --regression-gate <its gate> \
    --known-failures .verification/stewardship-trigger/known-failures-31.txt
python verification/scan/validate.py --package .verification/b26 \
    --scan <scans>/b26-gen-2 --repo C:/Users/dimas/swarm-coordinator
```

## The documents

| Kind | Documents |
|---|---|
| Identity | `generation.json`, `snapshot_identity.json`, `requirement.json`, `source_identity.json` |
| Records | `objective.json`, `orchestration_run.json`, `orchestration_nodes.json`, `authority_bindings.json`, `assignments.json`, `attempts.json`, `verification_receipts.json`, `acceptance_receipts.json`, `transition_journal.json` |
| Analysis | `sessions.json`, `terminal_usage.json` (D-TF-71), `revision_inputs.json` (D-TF-72), `review_history.json`, `instruction_carry.json` (C8), `review_delta.json`, `citation_visibility.json` (D-TF-73), `budget_and_closure.json`, `fulfillment_status.json` (D-TF-75) |
| Verdicts | `requirement_results.json` (the verifier's rows D-TF-69 to D-TF-76), `continuity.json`, `fault_matrix.json`, `regression_summary.json`, `content_objects.json`, `claim_reconciliation.json` |
| Validation | `independent_validation.json`, `adversarial_matrix.json`, `manifest.json`, `manifest.sha256` |
| Beside them | `regression-roimpl-322.log` with `known-failures-31.txt`, `compat-b23-roimpl-317.log`, `scan-summary-b26-gen-2.txt` |

Every value names where it came from: a row (database, table, key and row
hash), a store object (address and size), a source blob, a gate, or a fact
or verdict of the generation.

## What the documents show

- **D-TF-71: PASS.** Synthesis 7 and review 7 read the lent terminal at
  `.autobot/inputs/TERMINAL.md`, and their read-back names it.
- **D-TF-72: PASS for the previous result.** The three facts are kept apart:
  - SELECTED: synthesis 6's result;
  - STAGED: five parts, re-cut from its store object, rebuild it byte for
    byte;
  - OBSERVED_READ: revision 7 read all of it, 370 of 370 distinct lines by
    the reads naming it, 100.00%.

  By the same measure, syntheses 5 and 6 read 9 of 178 lines (5.06%) and
  9 of 396 (2.27%). The verifier's INPUTS_READ row still fails: revision 7
  read reviews 1 to 5 only in part (30/137, 21/95, 27/175, 28/163 and
  29/150 lines), and review 6 in full (143/143).
- **D-TF-73: FAIL.** Synthesis 7's result makes 401 citations. 36 of them,
  on 26 lines, cite what its reviewer is not given: earlier reviews and its
  previous result.
- **Review 7 against reviews 1 to 6:** 1 NEW, 2 REFINEMENT, 1 RECURRENCE,
  0 INSTRUCTION_CARRY.
- **C8: demonstrated.** Revisions 2 to 4 were told less than their rejecting
  reviews had asked for: 1, 3 and 7 findings absent. Revisions 5 to 8 carried
  the rest only in paraphrase.
  - The correction is D-TF-74 (d04b9b8): mechanism PASS, its tests failing
    on the parent.
  - In production, the 7 applied revisions in the ledger all predate it,
    and none records a ledger: the defect is shown. No revision has run on
    it yet, so that row is OPEN.
- **Budget and closure.** Contracts 18 of 18 and repairs 7 of 8 were used.
  The contracts budget refused the contract revision 8 needed, and the
  driver's end state retired the synthesis and its review. The objective
  reads COMPLETE.
- **D-TF-75: fulfillment LIMIT_EXHAUSTED, lifecycle COMPLETE.** The verifier
  derives LIMIT_EXHAUSTED independently.
  - The mechanism (da29249) is PASS.
  - The ledger's 4 completed runs all predate it and none records its
    fulfillment: the defect is shown, and that row is OPEN.
- **D-TF-76 (`--verify`, 77534d8): mechanism PASS.** No driver has run with
  `--verify` since, so no supervisor scan exists yet: OPEN.
- **Regression of 76fa65b** (tree 6e1e57d, Python 3.8.10, gate roimpl-322):
  31 failed (exactly the known list), 1504 passed, in 720.93 s. Commits
  after it change only `verification/scan` and `.verification`.
- **Compatibility:**
  - B23's verifier with its matrix on `.verification/b23` (roimpl-317):
    0 integrity failures, 20 of 20 faults caught;
  - `verification/test_b24_b25_checks.py` and `verification/scan/test_scan.py`
    (roimpl-316): 35 passed;
  - the focused suites (B26's tests and the closure, orchestration and
    Taskforce suites, roimpl-316): 295 passed, plus the 2 known
    CliReportingTests.

## Not shown here

- D-TF-74, D-TF-75 and D-TF-76 in production: each needs a run on the B26
  tree. No pilot was run for this package, because the objective is
  COMPLETE.
- D-TF-73 stays FAIL for revision 7: B25's rule did not hold in
  production.
