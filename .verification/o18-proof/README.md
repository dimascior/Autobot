# O18 in production: the candidate objective resumed and ended

The realization proof (`.verification/realization-proof`) left one objective
active: `obj-cand-48d747df2c7c1a21`, the candidate objective.
- Its source-modifying unit had finished with no candidate tree.
- The driver's end state retired that unit, but the stranded attempt still
  counted as in flight, so the run could not be ended (correction C5).

3c8f6ac built the correction on the user's "Yes, build it". It adds O18, an
outcome for a finished session that froze no candidate, and a rule that
such an attempt is not in flight (D-TF-91).

On the user's "Yes, resume it" the objective was resumed on 9d3b2bd, the
series head that carries the correction. This package is that run's
evidence, for the candidate objective.

The JSON documents here were written by `verification/scan/package.py` at
9d3b2bd and validated and sealed by `validate.py` (v2) at the same commit.
None was written by hand. The `.txt` files are byte copies of the records
they are named for, except the console (see below). They are `.txt` so that
no tool takes them for package documents.

## The resume

The launcher, `launcher-resume_on_o18.py.txt` (sha256 `e2a533ea…e03f`), is
resume-only:
- **Code:** the worktree `C:\Users\dimas\autobot-o18-run`, at 9d3b2bd
  (tree 34dfba60), accepted only with no tracked file changed.
- **Configuration:** the proof's `effective-config-6754d4a2fe801632.json`,
  its hash checked.
- **Guard:** it refuses unless the candidate objective is the ledger's only
  active objective.
- **Wall:** one hour.

Its `--check` passed first (gate 20261127-roimpl-610).

It was typed into the user's CODEAPI terminal `Driver` (gate -611):
- **02:14:38Z:** launch `ln_b77dca11…`, requirements `sha256:b62f095c…`,
  environment CONSISTENT. The record is `launch-o18-resume-record.txt`.
- **02:38:53Z:** stable after 90 steps (77 waits), not timed out.

The closing record, `closing-20261203T021438Z.json` (sha256
`d7c01095…8545`), is in `E:\Users\dimas\autobot-proof-snapshots\o18-resume`.
It is not copied here.

What the run did, in the records' times:
- **02:15:10Z: the Delegator planned the fix again.** It did not complete
  the run: CREATE_NODE `implement-fix-v2`, REQUEST_REVIEW `review-fix-v2`,
  ADD_EDGE. The Engineer assessed both READY, and both were admitted.
- **02:16:22Z:** implement-fix-v2 was staffed (Opus builder, retained
  seat).
- **02:25:11Z: its session finished, and no candidate froze.** The
  Delegator was shown the new outcome. The console reads: "unit
  implement-fix-v2: finished without a candidate (its session finished,
  but no candidate was frozen: its result names the tree cf1dcd51e8a8,
  which was not frozen: it changes a path outside the contract's allowed
  scope, or no repository holds it; the gate on its commands: 9 refused, 7
  admitted (GATE_REJECTED x8, GATE_REQUIRED x1))". Its review read "blocked
  behind a stuck unit" (O11).
- **02:25:57Z: REVISE_UNIT was applied** (`prop:088cb8f7…`). Its rationale
  restates the outcome's reason: "a modified path fell outside the
  contract's allowed scope". The generation's `facts/continuity.json`
  records the application with outcome O18.
  - The revision was assessed READY and admitted as binding 2
    (`sq_36d3f632…`).
- **02:37:26Z: the revision verified.** Its session finished, its candidate
  froze, its evidence was COMPLETE, and it was VERIFIED.
  - The candidate is commit `faf47972d31b00e3361e07585faaa7591c364074` for
    `refs/heads/main`, expected old `202d25f`.
  - No publication permit existed (cap-36: publishing source-modifying work
    is the operator's), so the sequence waited.
  - At 02:37:36Z the Delegator's RETRY_UNIT was refused ("not stuck").
- **02:38:53.680Z: the end state retired implement-fix-v2 and
  review-fix-v2** ("no move left within the run's limits: the unit was
  EXECUTING"). The run ended COMPLETED_WITH_RETIRED_UNITS, the objective is
  COMPLETE, and nothing is active.
- **Local main:** `refs/heads/main` of the swarm-coordinator repository
  stayed at 202d25f (gate -617).

## What the documents show

- **D-TF-91: mechanism, fix and proof PASS.** END_STATE_CONVERGED reads
  PASS for the candidate objective's run, completed after 3c8f6ac's era.
  - The run as it was before the resume is read in
    `scan-summary-o18-check-1.txt`: the proof's copies, read with the same
    code, give "before FAIL" for `run_cb486ad6…`, with nothing after the
    era.
  - O18 itself was shown live in that run: the trace above, and the applied
    revision the generation records.
- **D-TF-79: mechanism, fix and proof PASS.** It read fix FAIL for this run
  in the realization proof's final generation.
- **Fulfillment** (`fulfillment_status.json`): COMPLETED_WITH_RETIRED_UNITS,
  and complete is not fulfilled.
  - The runtime and the package agree.
  - Retired: implement-fix, review-fix, implement-fix-v2 and review-fix-v2.
  - Contracts 8 of 12, repairs 1.
- **The generation** is the run's own end scan, `drv-20261203T023854Z-end`
  (`gen:sha256:316c98f6…`), made by the run's code, 9d3b2bd, which is the
  series head:
  - 0 integrity failures;
  - 76 of 76 planted faults caught, over 47 check kinds;
  - pair guard STABLE.

  Its summary is `scan-summary-drv-20261203T023854Z-end.txt`.
- **The package's validation** (validate.py v2 at 9d3b2bd):
  - PASS on all twelve checks, with 0 failures: ENVELOPE, LOCATORS, CAS,
    D-TF-71, D-TF-72, D-TF-73, C8, CLOSURE, REGRESSION, D-TF-82,
    REALIZATION and REALIZATION_RECORDS;
  - 19 of 19 planted faults caught (`adversarial_matrix.json`).

## What this run found

None of these is fixed here:
1. **A verified source-modifying unit that waits for a publication permit
   has no outcome.**
   - The Delegator took it for "stuck in EXECUTING" (its RETRY_UNIT
     rationale), and its retry was refused.
   - The end state then retired verified work. The fix the objective asked
     for was given up unpublished.
   - The permit is the user's by design (cap-36), but nothing tells the
     organization that a unit waits for it.
2. **The verified fix exists and was not reviewed.**
   - It is commit `faf47972…` (parent 202d25f) in the swarm-coordinator
     repository. `src/intelligence/coordinator.py` decodes JSON constraint
     text before it counts. Three tests are in
     `src/intelligence/test_coordinator_policy.py`.
   - The session's result is `implement-fix-v2-result.txt`.
   - Its review was retired before it ran. Landing it is the user's call.
3. **A resume can start new work.**
   - The resume was meant to end the run. The Delegator re-planned the
     retired fix first, because the objective's work was not done.

## Regression

The regression of 3c8f6ac (tree 704a2ba7), CPython 3.8.10, gate
20261127-roimpl-604: 34 failed and 1,754 passed, in 823.11 s. The log is
`regression-series-3c8f6ac.log`.
- The 34 failures are `known-failures-34.txt` by name.
- 9d3b2bd adds only `.verification`, so this is also the regression of the
  run's code.

## The console

`driver-console-resume.txt` is the `Driver` terminal's whole buffer (gate
-619), saved as UTF-8 with its colour codes. It is not a byte copy of a
record.
- It begins with the realization proof's second segment.
- The resume starts at line 467 ("resume recorded").
- Its end state is at line 667.
- The end scan's summary follows, to the prompt.

## How it was produced

```
python verification/scan/package.py --scan <scans>/drv-20261203T023854Z-end \
    --objective obj-cand-48d747df2c7c1a21 --repo C:/Users/dimas/swarm-coordinator \
    --out .verification/o18-proof \
    --regression-log regression-series-3c8f6ac.log=<log> \
    --regression-gate <gate 20261127-roimpl-604> \
    --known-failures .verification/mail-proof-2/known-failures-34.txt
python verification/scan/validate.py --package .verification/o18-proof \
    --scan <scans>/drv-20261203T023854Z-end --repo C:/Users/dimas/swarm-coordinator
```

The gates:
- the worktree: -609;
- the launcher's check: -610;
- the launch: -611;
- the package: -618;
- the console: -619;
- the copies and hashes: -620.

The validation and seal ran after this README was written, so the manifest
covers it.

Checked from Git:

```
git archive <commit> .verification | tar -x -C <tmp>
python verification/scan/validate.py --check-sealed <tmp>/.verification/o18-proof
```
