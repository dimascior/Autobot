# Corrections, append-only

Each entry corrects something an earlier record of this line got wrong.
Entries are only ever added; an entry is never edited or removed. A later
entry may correct an earlier one by naming it.

## C1. Gate clocks ran ahead of real time (recorded 2026-12-02)

A gate's `created_utc` must be an instant that has already happened when
the gate is written. Helios validates only `expires_utc`, so it refused
none of these. Gates of this line carried a `created_utc` later than the
time the hook executed them. The time of record for each command is the
hook's `executed_utc` in the gate's `.result.json`, never the gate's
`created_utc`.

`gate-clock.json` lists each such gate with both values, read from
`.command-gate/evidence/<date>-<id>.gate.json` and `.result.json`. The
lead is `created_utc` minus `executed_utc` cut to the second. Gates
20261127-roimpl-350 to -519 were compared:
- **375 to 390** (2026-12-01, 05:41Z to 06:37Z): leads of 1 h 28 min to
  2 h 58 min.
- **403 to 424** (2026-12-01, 13:14Z to 14:53Z): leads of 15 min to 4 h
  12 min.
- **432 to 450** (2026-12-01, 21:36Z to 22:31Z): leads of 3 min to 1 h 27
  min. The leads of 444 to 450 were found and disclosed on 2026-12-01 at
  22:31Z ("1-1.5 h ahead").
- **451 to 464** (2026-12-01, 22:33Z to 23:01Z): leads of 4 s to 15 min 49
  s. The leads of 457 to 464 were found and disclosed as the second clock
  correction.

From 465 on, every `created_utc` lies at or before its `executed_utc`. The
rule since then: `created_utc` is the last instant a tool output actually
recorded, such as a result's `executed_utc`, a log line, or the gate's own
`version` answer.

The 375 to 390, 403 to 424 and 432 to 443 leads were first found when
this entry was written.

## C2. A gate number cited wrongly (recorded 2026-12-02)

Commit a0089dd6bcd83cd168e6c8f4ed1bf83dd007f7a4 says the scan tests passed
at gate 20261127-roimpl-437. That run failed (the era basis list). The
passing run is -438 (132 passed), after the fix. PR #48's description
says so.

## C3. Two requirement rows read FAIL on their own metadata (recorded 2026-12-02)

- **D-TF-80** read "mechanism FAIL" in the B27 end scan. One of its tests
  needs a git checkout, and the verifier proves mechanisms in `git
  archive` trees. edefad6 moved that test to `checkout_tests`. The
  production reading did not change.
- **D-TF-82** read "mechanism FAIL" in the first mail proof's scans. The
  verifier's default frozen paths, all of `src/autobot`, counted the
  transport adapter as an authority surface. c69403c set the row's frozen
  paths to I-33's list and gave the basis.

## C4. A time in the D-TF-83 proof's description (recorded 2026-12-02)

PR #48's description first said the Delegator's first answer to the
forward came "4 s after the session finished". The records stamp each
driver step's decisions with the step's start time, and the decision
itself landed about 24 s after the session finished. The description and
`.verification/mail-proof-2/README.md` (b06acaa) now say "in its first
cycle after that session had finished" and explain the stamping.

## C5. How the realization proof's candidate run stayed open (recorded 2026-12-03)

`.verification/realization-proof/README.md` (b8f45f3) says the stranded
unit implement-fix finished with no candidate tree and that "Nothing moved
it after that". Its finding 1 says every Delegator decision on the unit was
refused and that the run cannot end.

The refusals happened (00:30:21Z and 00:32:25Z on 2026-12-03), and the run
did stay ACTIVE. But the unit did not stay as it was:
- At 00:33:36.735Z the driver's end state (D-TF-79) retired implement-fix
  and its review, review-fix. Both nodes are CANCELLED and both bindings
  FAILED (the generation's `facts/orchestration.json`, run
  `run_cb486ad6…`).
- The run could not be ended even so ("1 unfinished"). The stranded
  attempt, FINISHED beside its EXECUTING sequence, counted as in flight
  (`closure.attempts_in_flight`), so the replaced contract was never
  discharged.
- That is why D-TF-79's END_STATE_CONVERGED read the run at all: it reads
  only runs whose every unit is done or retired.

3c8f6ac (O18, D-TF-91) corrects both halves: the outcome the Delegator
lacked, and the in-flight rule that held the run open after the end
state's retirement.
