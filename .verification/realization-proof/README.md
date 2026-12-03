# The engineering-design route in production (work order 3, phases 13 and 14)

Work order 3 (2026-12-02) gave each objective a frozen, declared
`realization` and made the Coordinator route on it alone. Phase 13 asked
for a production run of one ENGINEER_ELEVATED objective to show the whole
design loop:
- the deterministic Coordinator decision routes the objective to the
  Engineer;
- Engineer.Planning plans from the objective and its design constraints;
- findings of the work wake Engineer.Planning, and it proposes follow-up
  work;
- the follow-up is assessed, and the Taskforce executes it;
- the objective converges.

Phase 14 asked for a finding to become an objective by the deterministic
path: an ObjectiveCandidate, its admission, a new objective, its own
Coordinator decision and its declared route.

This package is that production proof. The objective is
`obj-eng-20261202180811`, with the workload `prompts/realization_proof.md`.

The JSON documents were written by `verification/scan/package.py` at the
series head f0c3c6e, and validated and sealed by `validate.py` (v2) at the
same commit. None was written by hand. The `.txt` files are byte copies of
the records they are named for, except the two driver consoles (see
below). They are `.txt` so that no tool takes them for package documents.

## The run

The run used its own worktree, `C:\Users\dimas\autobot-realization-run`,
detached at bb37901 (tree 2fc84617), with CPython 3.8.10. Its inputs:
- **Configuration:** `effective-config-6754d4a2fe801632.json`, sha256
  `6754d4a2…14c2`, with the Luna route text `sha256:b736b161…`
  (16,142 characters). Mail was off.
- **Objective:** declared ENGINEER_ELEVATED, with three design
  constraints (`sha256:49762bed…`): no change to `src/autobot/` or
  `src/contract_library/`; a sequence is retired only by a typed decision
  recorded before it is applied; read-only research.
- **Budget:** 8 contracts, 12 attempts, 8 outside specialists, 2
  retention decisions, 2 repairs.
- **Launcher:** `launcher-run_realization_proof.py.txt`, sha256
  `e3a0d83e…55d4`, the hash the experiment record names.
- **Experiment record:** `launch-realization-proof-experiment.txt`, sha256
  `bb5a5f82…abfc`.

It ran in two segments, each with a 5-hour wall:
1. **Segment 1.** Typed into the user's CODEAPI terminal `tmwzqi8gh1` (gate
   20261127-roimpl-539) at 18:08Z, as launch `ln_aed58c93…`. It timed out
   at its wall at 23:08Z after 1,130 steps, with both objectives active and
   the third design revision in flight. Closing record
   `closing-20261202T180811Z.json`, sha256 `fd64a3b5…088f`.
2. **Segment 2.** `run_realization_proof.py --resume` was typed into the
   CODEAPI terminal `Driver`, which the user had opened in the
   swarm-coordinator window for the driver (gates -572 and -577). It
   started at 23:18Z as launch `ln_803ca65d…`, on the same code and
   configuration. It ended stable at 00:33:36Z on 2026-12-03 after 288
   steps, not timed out. Closing record `closing-20261202T231825Z.json`,
   sha256 `c354b4ec…64bb`.

The closing records are not copied here. Both are in
`E:\Users\dimas\autobot-proof-snapshots\realization-proof`.

The run's timeline, in the records' times:
- **18:08:13.209Z:**
  - Coordinator decision `cd_0c6ecf02…` (`declared-realization/v1`). Its
    input was the objective's frozen fields (`coordinator-input/v1`), with
    digest `ee353189…`, and its route ENGINEER_ELEVATED.
  - In the same step, Engineer cycle 48 adopted the design request
    `edr_a02297d9…` (node `nd_110399a1…`,
    `engineering-design-request/v1`). It proposed OPEN_PROJECT and
    DECOMPOSE_TASK, and its proposals' sha256 `761913c3…` is the request's
    content.
- **19:03:35Z:** the codebase survey (Luna investigator) was accepted. Its
  six findings were owned by `ENGINEER@obj-eng-20261202180811`.
- **19:03:55.204Z, cycle 51:**
  - The cycle took those findings as its stimulus and proposed
    PROPOSE_OBJECTIVE (`sha256:260b5a23…`).
  - The candidate `oc_99e7bdd3…` (DISCOVERED_BY, declared
    ORCHESTRATOR_ELEVATED) was MINTED by the deterministic admission as
    `obj-cand-48d747df2c7c1a21`, with relation `or_fc94c55f…`.
- **19:04:56.492Z:**
  - Coordinator decision `cd_b4e21de2…` for the new objective, with digest
    `77878d45…` and route ORCHESTRATOR_ELEVATED.
  - The Delegator planned four units: investigate-constraint-bug,
    implement-fix (SOURCE_MODIFYING), review-investigation and review-fix.
    The Engineer assessed each one READY before it was admitted.
- **19:44:51Z:** the first design (Opus builder) was accepted.
- **20:54:45Z:** its review was accepted, with judgment REJECT: one
  BLOCKING and eight MATERIAL findings.
- **20:54:48.758Z, cycle 57:** with those findings as its stimulus, the
  Engineer proposed DECOMPOSE_TASK (`sha256:f3eea44b…`): a revision and its
  review.
- **21:29:25Z:** the second design was accepted. At 21:30:13.626Z, cycle 61
  proposed ASSIGN_SPECIALIST (`sha256:168d4524…`).
- **22:35:43Z:** the second review was accepted, with judgment REJECT: no
  BLOCKING, six MEDIUM and one LOW finding.
- **22:35:47.845Z, cycle 64:** the Engineer proposed DECOMPOSE_TASK
  (`sha256:689400db…`) for a third revision and its review. That made 7 of
  the 8 contracts.
- **23:18:45Z:** in segment 2's first step, the third design was collected
  and accepted. Its session had finished while no driver ran.
- **00:29:05Z:** the third review was accepted, with judgment REJECT and
  six findings.
- **00:29:09.195Z, cycle 71:**
  - The Engineer proposed PROJECT_COMPLETE (`prop:05269fce…`,
    `sha256:6de96f30…`). Its recorded rationale: the remaining findings
    are detail-level refinements for the implementation objective that
    follows, and one contract is not enough for another revision and
    review.
  - The objective was COMPLETE, and the driver recorded "closed
    ENGINEER_ELEVATED run run_5be50d0c80d6ebb7788a: APPLIED".
- **00:30:21Z and 00:32:25Z:**
  - The child's Delegator asked for RETRY_UNIT, then RETIRE_UNIT twice,
    for its stalled unit implement-fix (and its review), and for
    COMPLETE_RUN.
  - Each was refused: "implement-fix is not stuck: no outcome of it
    permits …" and "node … is EXECUTING". See finding 1 below.
- **00:33:36Z:** the driver was stable, and the child's run
  `run_cb486ad6…` could not be ended ("1 unfinished"). The end scan
  finished at 00:39:51Z, runner exit 0.

Each driver step stamps its decisions with the step's start time.

## Phase 13: shown

The design objective's chain, every identity above read from the frozen
generation:
- **Coordinator decision:** `cd_0c6ecf02…`.
- **Engineer.Planning:** the design request `edr_a02297d9…`, adopted by
  cycle 48 with its constraints' identity.
- **Findings and their owner:**
  - 51 findings, each owned by `ENGINEER@obj-eng-20261202180811`;
  - each taken as stimulus by the cycle that consumed it: cycles 51, 54,
    57, 60, 64, 68 and 71 (`finding_ownership.json`).
- **Follow-up work:**
  - DECOMPOSE_TASK at cycles 57 and 64;
  - each unit assessed READY by the Engineer (`engineering_assessments.json`);
  - each staffed and executed by the Taskforce, verified and accepted (7 of
    7 contracts COMPLETED).
- **Convergence:** PROJECT_COMPLETE at cycle 71, and the
  ENGINEER_ELEVATED run closed with its objective.

The readings (`realization.json`):
- **OBJECTIVE_REALIZATION:** PASS for both objectives.
- **ENGINEERING_REASONING_APPLIED:** PASS.
- **ENGINEERING_ROUTE:** PASS. No Delegator planned this objective, every
  contract it planned was assessed READY, and its run closed with it.
- **DESIGN_CONSTRAINTS:** PASS for all 24 planning cycles.

**The Orchestrator did not own the planning loop.** ENGINEERING_ROUTE
holds. The design objective's findings had the Engineer as owner and as
stimulus. Neither console shows a Delegator orchestrating the design
objective. From 19:04Z on, the Delegator orchestrated only
`obj-cand-48d747df2c7c1a2` ("orchestrate … (4 nodes)").

**How it converged.** The objective converged by the Engineer's recorded
judgment, not on an accepted design: the third review's judgment was
REJECT. The runtime recorded the outcome FULFILLED (`meta`
`outcome:run_5be50d0c…`), and the package derives the same
(`fulfillment_status.json`, agreeing). Neither counts a REJECT on the
Engineer path (finding 2).

## Phase 14: shown, to the declared route

The phase 14 chain:
1. **The finding:** `fnd:9a2e07ad…`, the codebase survey's finding that
   ProductionCoordinatorPolicy counts constraint JSON characters. The
   workload asked for it as a finding outside the objective.
2. **The candidate:** `oc_99e7bdd3…`, proposer `cycle:51`, dedup key
   `ock_48d747df…`, MINTED.
3. **The objective:** `obj-cand-48d747df2c7c1a21`.
4. **Its Coordinator decision:** `cd_b4e21de2…`. Its input is authored by
   the candidate and carries the objective's own budget (12 contracts, 24
   attempts).
5. **Its declared route:** ORCHESTRATOR_ELEVATED, so the Delegator planned
   it.

OBJECTIVE_CANDIDATE, OBJECTIVE_PROMOTION, OBJECTIVE_DEDUPLICATION and
OBJECTIVE_RELATION are PASS. The DISCOVERED_BY relation leaves the
parent's fulfillment its own; the parent's outcome lists no required
objective. The REQUIRED_BY fixtures are the tests of
`tests/autobot/test_objective_candidates.py` (commits 30c9a90 and
f0c3c6e).

**The child did not converge.** Its implement-fix unit
(`sq_aa79ac96…`, attempt `at_fd62b082…`, Opus builder) finished at 19:59Z
with no candidate tree. It has no receipt, and the gate admitted 7 of its
18 commands and refused 11. Nothing moved it after that (finding 1).
`refs/heads/main` of the swarm-coordinator repository stayed at 202d25f
(gate -575): the fix the user allowed to land never landed.

## The generation

**Scan `realization-prod-1`**,
`gen:sha256:8451f592a66d9957b5087e6f78184f769e16b4c8a72c8ac8e6bdbe9cb4f149ac`.
The series head's tools at f0c3c6e read the run's end-scan copies again
(`--from-snapshot`) (`scan-summary-realization-prod-1.txt`):
- 0 integrity failures;
- 76 of 76 planted faults caught, over 47 check kinds;
- D-TF-84 to D-TF-89: mechanism, fix and proof PASS;
- D-TF-90: mechanism and proof PASS, fix OPEN. The run predates those
  corrections, and no REQUIRED_BY relation was created after their era;
- **D-TF-79: fix FAIL.** END_STATE_CONVERGED fails for the child's run
  `run_cb486ad6…`: ACTIVE, with no driver lease and nothing in flight;
- D-TF-77: fix FAIL, for one session's ROUTE_IDENTITY. It is
  `at_0b6b7ed2…` of the mail proof (`.verification/mail-proof-2`); the
  other 25 sessions since the era, this run's among them, PASS;
- D-TF-81: fix OPEN;
- D-TF-69 to D-TF-73 and C8 stay "fix FAIL", as in every package since
  B23.

The run's own end scans were made by the run's tools at bb37901:
- **Segment 1**, `drv-20261202T230815Z-end`: 0 integrity failures, 76 of
  76 faults caught.
- **Segment 2**, `drv-20261203T003337Z-end`: 0 integrity failures, 76 of
  76 faults caught. Its D-TF-79 row reads the same failing run.

Their summaries are `scan-summary-drv-20261202T230815Z-end.txt` and
`scan-summary-drv-20261203T003337Z-end.txt`. The final generation was read
from copies, so it has no live pair guard ("UNGUARDED"); the end scans'
guards held.

**The package** was made by package.py at f0c3c6e and validated by
validate.py v2 at the same commit:
- **Validation:** PASS on all twelve checks, with 0 failures. The checks
  are ENVELOPE, LOCATORS, CAS, D-TF-71, D-TF-72, D-TF-73, C8, CLOSURE,
  REGRESSION, D-TF-82, REALIZATION and REALIZATION_RECORDS.
  - REALIZATION re-derives each reading for the objective and its family
    (the candidate's objective).
  - REALIZATION_RECORDS re-derives each record document of phase 18.
- **Planted faults:** 19 of 19 caught (`adversarial_matrix.json`), the
  eight realization faults among them.
- **Nothing to plant in:** seven faults. None of these cases arises in this
  objective:
  - a store object's size;
  - a revision's coverage, since the Engineer's revisions are new
    contracts;
  - a failing citation line;
  - two O17 retirements;
  - an absent finding;
  - a review-7 finding.

## What this run found

None of these is fixed here. Finding 1 needs the user's word, since
outcome kinds are their design.

1. **A source-modifying attempt that finishes without a candidate tree
   stalls where no one can see it.**
   - `taskforce.collect_running` (`src/intelligence/taskforce.py:1652-1684`)
     leaves such an attempt FINISHED. The code calls this "a visible wait
     for the planner".
   - `collect_running` reads only RUNNING attempts (`taskforce.py:1600`),
     `release_failed_executions` moves only FAILED or STALE ones, and
     t-a12 is RUNNING→STALE only (`src/autobot/sequencer.py:3955`).
   - `outcomes.unit_outcome` (`src/intelligence/outcomes.py:427-437`) gives
     an EXECUTING sequence with a FINISHED attempt no outcome.
   - So no engineering problem is filed, and every Delegator decision on
     the unit is refused ("not stuck"). The run cannot end, and D-TF-79
     fails in production.
   - The proposed correction, an outcome that permits REVISE_UNIT and
     RETIRE_UNIT, is in the phase 20 review.
2. **The Engineer path does not count a rejected review.**
   - The design objective completed FULFILLED after its final review
     returned REJECT.
   - The runtime's closure basis lists no rejected work. The package's
     derivation finds no "revised unit": the Engineer's revisions are new
     contracts, not REVISE_UNIT revisions of one node.
3. **The authority sequence of the stalled unit stays EXECUTING.** This is
   the same leftover class this objective's design studied: work its
   objective no longer plans.

## Regression and compatibility

The regression of the series head f0c3c6e (tree 73ceae78), CPython
3.8.10, gate 20261127-roimpl-588: 34 failed and 1,735 passed, in 815.39 s.
- **The log:** `regression-series-f0c3c6e.log`.
- **The known list:** `known-failures-34.txt`. The 34 failures are that
  list by name.
- **The merged tree (phase 19):** the merge base with `main` is 01d55a1
  (`merge-base-main.txt`). origin's `main` was 01d55a1 (gate -587), so this
  tree is the merged tree.

The B23 package was re-derived by `verification/b23_verify.py` at f0c3c6e
(gate -586, `compatibility-b23-verify.txt`): 0 integrity failures, every
link holds, and 20 of 20 faults caught.

## The consoles

Neither console is a byte copy of a record:
- **`driver-console-segment-1.txt`** is the CODEAPI read of `tmwzqi8gh1`'s
  whole buffer (gate -589), saved as UTF-8 with its colour codes.
  - It holds the terminal's history since 2026-11-28.
  - This proof begins at line 6140 ("experiment recorded"), and its report
    is at line 7017. The lines after that hold the end scan's summary and
    the prompt.
- **`driver-console-segment-2.txt`** is the `Driver` terminal's whole buffer
  (gate -590). It runs from the terminal's first prompt through `--resume`
  to the prompt after the end scan.

## How it was produced

```
python verification/scan/extract.py --repo C:/Users/dimas/swarm-coordinator \
    --scan <scans>/realization-prod-1 \
    --from-snapshot <scans>/drv-20261203T003337Z-end/snapshots \
    --gate-root C:/Users/dimas/Desktop/MythosJustAFable/.command-gate
python verification/scan/verify.py --scan <scans>/realization-prod-1 \
    --repo C:/Users/dimas/swarm-coordinator \
    --previous <scans>/drv-20261203T003337Z-end --matrix --run-tests
python verification/scan/package.py --scan <scans>/realization-prod-1 \
    --objective obj-eng-20261202180811 --repo C:/Users/dimas/swarm-coordinator \
    --out .verification/realization-proof \
    --regression-log regression-series-f0c3c6e.log=<log> \
    --regression-gate <gate 20261127-roimpl-588> \
    --known-failures .verification/mail-proof-2/known-failures-34.txt
python verification/scan/validate.py --package .verification/realization-proof \
    --scan <scans>/realization-prod-1 --repo C:/Users/dimas/swarm-coordinator
```

The gates:
- the B23 check, extract and verify: 20261127-roimpl-586;
- the regression: -588;
- the package: -591;
- the copies: -592;
- the hashes: -593;
- the consoles: -589 and -590.

The validation and seal ran after this README was written, so the manifest
covers it.

Checked from Git:

```
git archive <commit> .verification | tar -x -C <tmp>
python verification/scan/validate.py --check-sealed <tmp>/.verification/realization-proof
```
