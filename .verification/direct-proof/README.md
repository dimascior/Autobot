# The DIRECT path in production

Work order 4 (2026-12-03), section 20, states when the series is complete.
The first of its three paths is:

```
DIRECT
-> Engineer.Assessment
-> Taskforce
```

No production run had used it. PR #48's description said "The DIRECT route
is covered by tests only". This package is the production proof of that path.
It is also the work order's final generation and package: lease absent, every
guard PASS, 0 integrity failures, 90 of 90 planted faults caught.
`RECONCILIATION.md` classifies every requirement row and records the final
adversarial review.

`verification/scan/package.py` at d78b00c wrote the JSON documents, and
`validate.py` at the same commit validated and sealed them. None was written
by hand. d78b00c's `src`, `tests` and `verification` trees are 4ad7b0d's.
The `.txt` files are byte copies of the records they are named for. The
console is the exception: it is the terminal's buffer, saved as UTF-8.

## The launch

The launcher is `launcher-run_direct_proof.py.txt` (sha256 `a1515a86…91af`).
- **Objective:** one new objective, declared DIRECT, with no design
  constraints (`objective-direct.md.txt`). It asks one read-only question of
  the repository: README.md's first heading, its number of lines, and the
  top-level directories.
- **Code:** the worktree `C:\Users\dimas\autobot-o19-run`, moved to the
  series head d78b00c (tree a0c0c16e; `run-worktree-checkout.txt`). It is
  accepted only with no tracked file changed.
- **Configuration:** `effective-config-6754d4a2fe801632.json`, the same file
  as the O19 and realization proofs. Mail is off, and `[deployment]
  self_update` is off.
- **Guard:** it refuses unless the ledger's only active objective is the O19
  proof's, `obj-o19-20261203043208`, which waits at the authority boundary.
  Before the launch there was no `permit_state` row and one `authority_wait`
  record.

Its `--check` passed first (`launcher-check.txt`, gate 20261127-roimpl-668).
It was typed into the user's CODEAPI terminal `Driver` at 05:39:05Z (gate
-669). The record is `launch-direct-experiment-record.txt`.

## What the run did

Times are the records' (2026-12-03). The console is `driver-console-direct.txt`.
- **05:39:06Z: the Coordinator routed it from its declaration.**
  - Decision `cd_2acf81644ab5ca08477f79f4f5b4e3f1`, policy
    `declared-realization/v1`, mode DIRECT, made over the objective's frozen
    fields.
  - Launch `ln_cbd55c4e…` recorded the code, configuration and requirements
    identities. The environment was CONSISTENT, and the runtime diagnosed
    that evidence (D-TF-93).
  - The run is `run_34779b984cae4e8856af228494677f2f`. Its one unit is the
    Coordinator's TASK_CONTRACT `direct-work`.
- **No Delegator and no Engineer.Planning planned it.** The Engineer's cycle
  that step made no proposal, and no orchestration cycle ran for this run.
  ORCHESTRATION_ROUTE reads PASS for the run.
- **05:39:27Z: Engineer.Assessment judged `direct-work` READY**
  (`er_86a55e0f…`, console line 1293). The record carries its step's start
  time, 05:39:06.825Z, as every decision of a step does (C4).
  - Admission followed: INVESTIGATE `prop:sha256:06f190f5…`, READ_ONLY,
    sequence `sq_43f7483dc1e25109116dcf8fc4240577`.
  - The unit had no work profile, so it was admitted READ_ONLY.
- **05:39:31Z: the Taskforce staffed it** (console line 1322). The seat was a
  retained one, `ts_6a26de82…` (research/investigator, ESTABLISHED), held by
  the specialist `sp_9a8d2ec4…` (luna-investigator), on route `luna-6-max`
  (gpt-6-luna). The contract names nobody.
- **The session** `at_7cc5bda5bb888e974453d8b1b11903fe` passes every session
  check that applies to it:
  - the route text configured, assigned and delivered is the same
    (`sha256:b736b161…`, 16,142 characters);
  - all 19 of its governed commands were admitted, with 0 refusals before
    the first;
  - it read its lent terminal at the exact path and reported it (TERMINAL_CLAIM
    and TERMINAL_EXACT_PATH PASS);
  - ARTIFACT_IN_STORE and SESSION_IDENTITY PASS.
- **It asked the Engineer one question by mail** (`mm_f691453e…`, its outbox
  file `terminal_creation_question.json`). The Engineer answered it from its
  reasoning record `mr_588f9a65…` (`mm_62cd8269…`), and both closed at the
  run's end. Every mail check passes.
- **Its answer** (`direct-work-result.txt`): "# Autobot", 253 lines, and the
  directories docs, src and tests, with no findings. It matches the
  repository at `refs/heads/main` (`git-main-and-readme.txt`, gate -675).
  The candidate receipt (`direct-work-candidate-receipt.txt`) is READ_ONLY.
- **05:57:29Z: VERIFIED.** a1, a2 and role-transform/investigator all PASS.
  It was accepted, released and completed, and the assignment settled
  VERIFIED_ACCEPTED (QUALIFYING).
- **05:57:34Z: the run ended by itself.** The driver's `_close_realized_runs`
  completed it with "DIRECT: every unit of the run is done" ("closed DIRECT
  run run_34779b984cae4e8856af: APPLIED", console line 1405). The objective is
  COMPLETE, and its fulfillment is FULFILLED (`fulfillment_status.json`, which
  agrees with the runtime's record `outcome:run_34779b98…`).
- The launch was stable after 77 steps (70 waits).

## The O19 objective beside it

The O19 proof's objective stayed ACTIVE through this launch, its second
restart during the wait:
- every orchestration step showed its unit `write_pub_boundary` as O19, and
  the Delegator decided nothing;
- the generation holds the same single `authority_wait` and `authority_shown`
  records (key digest `5de7c8d4…`), and the sequence has no permit;
- the closing lines list the wait (console line 1411): sequence
  `sq_d6fd9660…`, candidate tree `f84eb90c…`, commit `3257db58…`, target
  `refs/heads/main`, PUBLICATION_PERMIT, since 04:40:43.388Z;
- `refs/heads/main` of the swarm-coordinator repository is still
  202d25f9001335cfff369758cc86879fa18d9c80.

## The generation

The launch's end scan, `drv-20261203T055735Z-end`
(`gen:sha256:5237550543f35a80a5e36df2751c7703b2dd119261bfae4a3503e8121e1c0305`),
was made by d78b00c (`scan-summary-drv-20261203T055735Z-end.txt`):
- lease-absent freeze, journal head 10489, pair guard STABLE;
- CONTINUITY, JOURNAL_CHAIN, ORPHAN_SEQUENCE and SNAPSHOT_FREEZE PASS;
- 0 integrity failures;
- 90 of 90 planted faults caught, over 52 check kinds;
- every requirement row's mechanism PASS;
- the ledger: 12 objectives, 100 sequences, 91 sessions.

What this run adds to the requirement readings, all after their eras and
all PASS:
- OBJECTIVE_REALIZATION (D-TF-84), 8 before / 4 after: the DIRECT
  objective's decision.
- ORCHESTRATION_ROUTE (D-TF-87), 8 / 3: the DIRECT run.
- END_STATE_CONVERGED (D-TF-79, D-TF-91): the DIRECT run's end.
- LAUNCH_IDENTITY (D-TF-80) and ENVIRONMENT_DIAGNOSIS (D-TF-93, 9 / 3): this
  launch.
- ROUTE_INSTRUCTIONS and ROUTE_IDENTITY (D-TF-77): the Luna session, PASS.
  D-TF-77's fix still reads FAIL, for one session of the second mail proof
  (`RECONCILIATION.md`).
- The mail checks (D-TF-82, D-TF-83): the question and its answer.

The package's own documents for this objective:
- `realization.json`: OBJECTIVE_REALIZATION and ORCHESTRATION_ROUTE PASS.
- `engineering_assessments.json`: the READY assessment of the routed unit.
- `fulfillment_status.json`: FULFILLED.
- `publication_wait.json`: NOT_APPLICABLE, since the unit is READ_ONLY.

## Regression

The regression of record is 4ad7b0d's (tree ba33f786, CPython 3.8.10, gate
20261127-roimpl-656): 34 failed and 1,787 passed, in 912.63 s. The 34 are
`known-failures-34.txt` by name. d78b00c adds only `.verification`, so this
is the regression of the code that ran.

## How it was produced

```
python verification/scan/package.py --scan <scans>/drv-20261203T055735Z-end \
    --objective obj-direct-20261203053905 --repo C:/Users/dimas/swarm-coordinator \
    --out .verification/direct-proof \
    --regression-log regression-series-4ad7b0d.log=<log> \
    --regression-gate <gate 20261127-roimpl-656> \
    --known-failures .verification/o18-proof/known-failures-34.txt
python verification/scan/validate.py --package .verification/direct-proof \
    --scan <scans>/drv-20261203T055735Z-end --repo C:/Users/dimas/swarm-coordinator
```

The gates:
- the worktree and check: -668;
- the launch: -669;
- the waits: -671 and -673;
- the console: -674;
- the git facts: -675;
- the package: -676;
- the copies: -677.

The validation and seal ran after this README and `RECONCILIATION.md` were
written, so the manifest covers both.

Checked from Git:

```
git archive <commit> .verification | tar -x -C <tmp>
python verification/scan/validate.py --check-sealed <tmp>/.verification/direct-proof
```
