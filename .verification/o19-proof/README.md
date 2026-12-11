# O19 in production: verified work waits at the publication boundary

The O18 resume (`.verification/o18-proof`, 4f504b9) verified a
source-modifying candidate that only a publication permit could publish
(cap-36). No outcome named it, so the driver's end state retired the unit and
completed the run COMPLETED_WITH_RETIRED_UNITS, the verified candidate
unpublished (correction C6). Work order 4 (2026-12-03) asked for an outcome
for that state and for closure that keeps it.

What this package is evidence of, by commit (all on `autobot/b27-series`):
- **4dfc36c (D-TF-92):** O19, "verified, awaiting publication authority"
  (VERIFIED_AWAITING_PUBLICATION_AUTHORITY), derived from authority state
  alone. Its end state records the wait and retires nothing; O18 may also
  retry under its contract's frozen retry policy.
- **06e9ac4 (D-TF-93):** the runtime's own diagnosis of each piece of
  environment evidence, recorded apart from it (D-TF-81's diagnosis
  completed).
- **513d2c9:** scan v8, which reads both. It also holds D-TF-90's
  deterministic post-era observation.
- **2d9d821:** the rows D-TF-92 and D-TF-93, and corrections C6 to C9.
- **4ad7b0d:** the CLI's closing report lists the units waiting at the
  boundary (correction C10).

The JSON documents here were written by `verification/scan/package.py` at
4ad7b0d, and validated and sealed by `validate.py` at the same commit. None
was written by hand. The `.txt` files are byte copies of the records they are
named for, except the console (see below). They are `.txt` so that no tool
takes them for package documents.

## The launch

The launcher is `launcher-run_o19_proof.py.txt` (sha256 `256c0444…5b7a`):
- **Objective:** one new ORCHESTRATOR_ELEVATED objective,
  `objective-o19.md.txt`. It asks for one source-modifying unit that adds
  `docs/notes/publication-boundary.md` and nothing else, and for one review
  of that change.
- **Code:** the worktree `C:\Users\dimas\autobot-o19-run` at 2d9d821 (tree
  7feb9563), accepted only with no tracked file changed.
- **Configuration:** `effective-config-6754d4a2fe801632.json`, the same
  effective configuration as the realization proof's: the live root's files
  with the Luna route text. Mail is off and `[deployment] self_update` is
  off, so no standing permit exists.
- **Guard:** it refuses while any objective is active. `permit_state` had no
  row before the launch.

Its `--check` passed first (`launcher-check.txt`, gate
20261127-roimpl-641). It was typed into the user's CODEAPI terminal `Driver`
at 04:32:08Z (gate -643). The record is `launch-o19-experiment-record.txt`.

What the run did, in the records' times (2026-12-03):
- **04:32:10Z:** the Coordinator admitted `obj-o19-20261203043208` as
  ORCHESTRATOR_ELEVATED (`declared-realization/v1`). Launch
  `ln_6f4d7f4d…`, environment CONSISTENT. The runtime diagnosed that evidence
  ("nothing differs").
- **04:32:34Z:** the Delegator planned CREATE_NODE `write_pub_boundary`
  (admitted as CREATE_TASK, finalization SOURCE_MODIFYING) and REQUEST_REVIEW
  `review_pub_boundary` (READ_ONLY, waiting on the unit's acceptance).
- **04:33:13Z:** Engineer.Assessment judged both READY, and both were
  admitted: `sq_d6fd9660…` and `sq_f7614331…` (BLOCKED).
- **04:33:25Z:** the Taskforce staffed the unit: the Opus builder on route
  `opus-4-6-1m`, as an outside specialist.
- **04:40:42Z:** the session finished, and its candidate froze
  (`cnd_dba0255b…`, tree `f84eb90c9c556725de392501d62e0063561189c9`).
  - Its result (`write_pub_boundary-result.txt`) proposes moving
    `refs/heads/main` from 202d25f to commit
    `3257db58c966419a7d2fe0ed62544102e3a02557`.
  - That commit adds only `docs/notes/publication-boundary.md`, 22 lines
    (`git-main-and-candidate.txt`, gate -657).
- **04:40:43Z: VERIFIED.** a1, a2 and role-transform/builder all PASS.
  - No publication permit existed, so the unit is O19.
  - The Delegator was shown it: the record `authority_shown:run_bec990b6…`
    names the input digest `5e58f7ec…`.
  - That digest's reasoning record is orchestration cycle 156
    (`opus-orchestrator/v1`, recorded 04:40:52.563Z), and it decided
    nothing. The shown record carries its step's start time, as every
    decision of a step does (C4).
- **04:40:52Z: the end state recorded the wait** (`authority_wait:run_bec990b6…`)
  and retired nothing. The console reads "run run_bec990b6d0674774b645 waits
  at the authority boundary: write_pub_boundary (sequence sq_d6fd9660…,
  candidate f84eb90c9c55) needs a PUBLICATION_PERMIT". The launch was stable
  after 34 steps (29 waits). The objective and its run stayed ACTIVE, and
  the review stayed BLOCKED behind the unit.
- **Its end scan,** `drv-20261203T044052Z-end` (`gen:sha256:04a9f667…`):
  0 integrity failures, 90 of 90 planted faults caught. D-TF-92 and D-TF-93
  read mechanism, fix and proof PASS (`scan-summary-drv-20261203T044052Z-end.txt`).
- **That launch's closing record named no wait (C10).** The driver's list
  never reached the CLI's report. The record is
  `E:\Users\dimas\autobot-proof-snapshots\o19-proof\closing-20261203T043208Z.json`
  (sha256 `f75d9965…2de9`), and it is not copied here.

## The resume

4ad7b0d lists the waits in the closing report. The objective was resumed on
it to show the fix, and to show what a restart during O19 does. The launcher
is `launcher-resume_o19_proof.py.txt` (sha256 `3e3a1a1d…2935`):
- it admits nothing and grants nothing;
- it refuses unless the O19 objective is the ledger's only active objective;
- its configuration is the same file, its hash checked.

Its `--check` passed (`launcher-resume-check.txt`, gate -652). It was typed
into `Driver` at 04:53:01Z (gate -653). The record is
`launch-o19-resume-record.txt`.
- Launch `ln_ce18db6b…` on 4ad7b0d (tree ba33f786), environment CONSISTENT,
  diagnosed by the runtime.
- **The same outcome, the same binding.** The unit is still O19, with the
  same sequence, attempt, candidate tree and commit, and verification
  identity. Its binding is still BOUND. No new wait was recorded (the same
  waiting state), and the Delegator was not asked again (its digest
  replayed). Nothing was retired.
- The launch was stable after 2 steps (0 waits).
- Its closing record, `closing-o19-resume.txt` (sha256 `a07dc0f1…bf08`),
  carries `run.authority_waits`:
  - the unit, its sequence and attempt;
  - its binding, BOUND;
  - the candidate: tree f84eb90c…, commit 3257db58…, receipt;
  - the target: `refs/heads/main`, expected old 202d25f;
  - the verification identity `sha256:e7392aa9…`;
  - PUBLICATION_PERMIT, resolution AUTHORITY, no permits;
  - since 04:40:43.388Z.

  The console prints the same ("units waiting at the authority boundary:
  obj-o19-20261203043208 · write_pub_boundary O19: …").
- The authority journal moved by one entry, 10441 to 10442. Every launch's
  `acquire_lease` appends one `ch2:instance-lease` entry, and the waiting
  sequence and attempt are unchanged in the generation's
  `facts/publication.json`.
- **Local main:** `refs/heads/main` of the swarm-coordinator repository is
  still 202d25f (`git-main-and-candidate.txt`).

## What the documents show

- **D-TF-92: mechanism, fix and proof PASS.** PUBLICATION_WAIT_OUTCOME,
  BINDING, AUTHORITY and CLOSURE read "before FAIL, after PASS (1/1), defect
  shown":
  - **Before:** the O18 resume's revised implement-fix (`sq_36d3f632…`,
    VERIFIED 02:37:26Z). No wait was recorded; the end state retired it
    (binding FAILED, node CANCELLED); its run completed and its objective is
    COMPLETE.
  - **After:** `write_pub_boundary`. Both runtime records agree with the
    authority's facts. Binding BOUND, no new attempt, no unit decision
    applied, the run and objective ACTIVE.
  - `publication_wait.json` lists the unit as still waiting.
  - **PUBLICATION_WAIT_RESUME** is NOT_APPLICABLE, because no permit was
    granted. The row keeps it out of production for that reason. The resume
    is proven by
    `test_publication_wait.py::PublicationWaitRunTests::test_a_permit_publishes_the_same_candidate_and_the_review_proceeds`,
    on the real Sequencer, `grant_permit`, the Taskforce's finalization arcs
    and a git repository.
- **D-TF-93: mechanism, fix and proof PASS.** ENVIRONMENT_DIAGNOSIS reads
  before FAIL, after PASS (9/2). Before are the B26 run's three halts (FAIL)
  and the six launches recorded before 06e9ac4, which have no diagnosis and
  read OPEN. After are both launches here, each diagnosed by the runtime
  (PASS).
- **D-TF-81:** its fix reads PASS (it read OPEN at the start of the work
  order).
- **D-TF-90:** its fix is still OPEN in production. No relation has been
  created on code that holds f0c3c6e (C8). Its deterministic observation is
  `verification/scan/test_scan.py::RelationObservationTests`: a REQUIRED_BY
  relation made after the era by the runtime reads after PASS.
- **Fulfillment** (`fulfillment_status.json`): NOT_TERMINATED. The objective
  and its run are ACTIVE: not complete, not fulfilled, and waiting.
- **The generation** is the resume's end scan, `drv-20261203T045303Z-end`
  (`gen:sha256:00ebef06…`), made by 4ad7b0d:
  - lease-absent freeze, pair guard STABLE, journal head 10442;
  - CONTINUITY, JOURNAL_CHAIN, ORPHAN_SEQUENCE and SNAPSHOT_FREEZE PASS;
  - 0 integrity failures;
  - 90 of 90 planted faults caught, over 52 check kinds (76 earlier, 2 for
    the runtime's environment diagnosis, 5 publication facts, 7
    publication-boundary semantics);
  - every requirement row's mechanism PASS.

  Its summary is `scan-summary-drv-20261203T045303Z-end.txt`. The state at
  the start of the work order is `scan-summary-wo4-start.txt`.
- **The package's validation** (validate.py at 4ad7b0d):
  - PASS on all thirteen checks, with 0 failures: ENVELOPE, LOCATORS, CAS,
    D-TF-71, D-TF-72, D-TF-73, C8, CLOSURE, REGRESSION, D-TF-82, REALIZATION,
    REALIZATION_RECORDS and D-TF-92;
  - 18 of 18 planted package faults caught (`adversarial_matrix.json`),
    among them the four publication-document faults. Twelve more had nothing
    of their kind in this package to plant in.

## Regression

The regression of 4ad7b0d (tree ba33f786), CPython 3.8.10, gate
20261127-roimpl-656: 34 failed and 1,787 passed, in 912.63 s. The log is
`regression-series-4ad7b0d.log`.
- The 34 failures are `known-failures-34.txt` by name.
- 2d9d821's regression (gate -639): 34 failed, the same names, and 1,786
  passed, in 874.48 s.

## The console

`driver-console-o19.txt` is the `Driver` terminal's whole buffer (gate
-659), saved as UTF-8 with its colour codes. It is not a byte copy of a
record.
- The earlier segments come first.
- Line 822: the O19 launch ("experiment recorded").
- Line 844: the Delegator's plan.
- Line 914: the end state's wait.
- Lines 929-930: the end scan.
- Line 1082: the resume.
- Line 1097: the closing lines that name the wait.
- Lines 1111-1112: the resume's end scan.

## How it was produced

```
python verification/scan/package.py --scan <scans>/drv-20261203T045303Z-end \
    --objective obj-o19-20261203043208 --repo C:/Users/dimas/swarm-coordinator \
    --out .verification/o19-proof \
    --regression-log regression-series-4ad7b0d.log=<log> \
    --regression-gate <gate 20261127-roimpl-656> \
    --known-failures .verification/o18-proof/known-failures-34.txt
python verification/scan/validate.py --package .verification/o19-proof \
    --scan <scans>/drv-20261203T045303Z-end --repo C:/Users/dimas/swarm-coordinator
```

The gates:
- the worktree and check: -641;
- the launch: -643;
- the resume's check: -652;
- the resume: -653;
- the git facts: -657;
- the package: -658;
- the console: -659;
- the copies and hashes: -660.

The validation and seal ran again after this README was written, so the
manifest covers it.

Checked from Git:

```
git archive <commit> .verification | tar -x -C <tmp>
python verification/scan/validate.py --check-sealed <tmp>/.verification/o19-proof
```
