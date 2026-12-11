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

## C6. The O18 resume's end was a defect, not convergence (recorded 2026-12-03)

`.verification/o18-proof/README.md` (4f504b9) and work order 3's final
report say that the revised implement-fix VERIFIED a fix (faf47972), that
the end state retired it, and that the run ended
COMPLETED_WITH_RETIRED_UNITS. The facts stand. What the record did not say:
the retired unit was verified source-modifying work waiting for a
publication permit (cap-36), and retiring it threw away a verified candidate
only the permit's holder could have published.

- D-TF-92 (4dfc36c, O19) names it. The o18-proof package stays as it is, as
  D-TF-92's BEFORE evidence.
- D-TF-91's END_STATE_CONVERGED PASS for that run still stands: it reads
  whether a run with nothing in flight ends, and that run did end. Under
  D-TF-92 the same ending is a PUBLICATION_WAIT_CLOSURE FAIL: the run should
  not have ended while a verified unit waited for authority. Both readings
  describe the same event.

## C7. O18 permits RETRY_UNIT (recorded 2026-12-03)

D-TF-91's row says O18 "permits REVISE_UNIT and RETIRE_UNIT". 4dfc36c adds
RETRY_UNIT while the contract's frozen retry policy authorizes another
attempt (work order 4, section 6). D-TF-91's row is unchanged, since it
describes its own commit, 3c8f6ac. The decision:
- the retry is the same contract admitted again as a new sequence (INV-54),
  as for O5 and O7;
- it is bounded by `retry_policy.max_retries`, counted over every sequence
  of that contract the unit has had;
- the repairs budget refuses it as it refuses any repair;
- the same-specialist rule stays DEC-37's (O8 only).

Tests: `tests/autobot/test_publication_wait.py`, StrandedRetryTests and
StrandedRetryRunTests. No production run has retried an O18 unit.

## C8. Why D-TF-90 read fix OPEN (recorded 2026-12-03)

Work order 3's final report and PR #48 say D-TF-90 is "fix OPEN". Traced:
- Production's only relation is or_fc94c55f…, DISCOVERED_BY: parent
  obj-eng-20261202180811, child obj-cand-48d747df2c7c1a21, from candidate
  oc_99e7bdd3… (MINTED).
- It was created at 19:03:55Z on 2026-12-02, 14 minutes before D-TF-90's
  commit f0c3c6e (19:18:08Z), by the realization run on bb37901. That run
  went on past the era start time on its older code.
- No run on code holding f0c3c6e has created a relation since, so
  OBJECTIVE_RELATION has no item after the era.

No defect showed in the relation mechanism, so no runtime correction was
made. The post-era observation is deterministic:
`verification/scan/test_scan.py::RelationObservationTests` (513d2c9).
- The runtime makes a REQUIRED_BY relation after the era, by candidate
  admission.
- The parent completes AWAITING_REQUIRED_OBJECTIVES, and the child then
  completes FULFILLED.
- Both scan tools read it alike, and D-TF-90's own production reading over
  it is before OPEN, after PASS.

The production reading stays OPEN until a run on fixed code creates a
relation.

## C9. D-TF-81's diagnosis is completed by D-TF-93 (recorded 2026-12-03)

D-TF-81 reads "fix OPEN": its ENVIRONMENT_DIAGNOSIS had no item after its
era. Its only diagnosis was the Engineer's, asked only at an env_mismatch
halt, and no launch has halted since.
- 06e9ac4 (D-TF-93) gives every recorded piece of environment evidence the
  runtime's own deterministic diagnosis, in a table of its own.
- The scan (513d2c9) reads each launch's diagnosis against the cause it
  derives from the launch's facts. Launches recorded before 06e9ac4 have no
  diagnosis and read OPEN.
- D-TF-81's row is unchanged.

## C10. The O19 proof's first closing record named no wait (recorded 2026-12-03)

The O19 proof's first launch (obj-o19-20261203043208, on 2d9d821) ended
stable at 04:40:52Z, with its source-modifying unit write_pub_boundary
VERIFIED and no permit. The driver recorded the wait (meta
`authority_wait:run_bec990b6…`) and printed it ("waits at the authority
boundary: write_pub_boundary … needs a PUBLICATION_PERMIT").

The launch's closing record (`closing-20261203T043208Z.json`) does not list
the wait, though work order 4 asks the closing report to show units waiting
at the authority boundary. The driver put the waits in its closing result
(`authority_waits`), but the CLI's report took only its own fields.

4ad7b0d makes the CLI print each wait and carry `authority_waits` in the
record. The objective was then resumed on 4ad7b0d, and that resume's closing
record lists the wait.

## C11. The scope of D-TF-69's and D-TF-71's terminal readings (recorded 2026-12-03)

Work order 4's reconciliation (`.verification/direct-proof/RECONCILIATION.md`,
notes 1 and 2) left two scope questions open as the owner's. Work order 5,
section 16, asks for them to be resolved in the verifier. The commit that
adds this entry resolves them:

- **CONTRACT_MARK (D-TF-69, D-TF-71).** Both entries applied to every
  governed contract. The mark is in `prompts.TERMINAL_BRIDGE_RULES`, and
  only the governed READ_ONLY contract carries it
  (`prompts.READ_ONLY_GOVERNED_CONTRACT`, chosen by
  `prompts.compose_specialist_prompt`). Source-modifying governed work gets
  `SHELL_NOTE`, which has no terminal clause, and is never lent a terminal
  (`intelligence/terminals.py`).
  - The four units read inconsistent are exactly the ledger's four
    SOURCE_MODIFYING records: at_e0ecec26… (sq_1f759054…), at_654499b0…
    (sq_36d3f632…), at_fd62b082… (sq_aa79ac96…) and at_3c8566bc…
    (sq_d6fd9660…). Source: generation 6cd7a2d9…, `facts/sequences.json` and
    `facts/sessions.json` of scan wo5-check-1.
  - Both entries now apply to `governed_read_only`.
  - The reconciliation's note spoke of narrowing to `lent`. That is
    narrower than the contracts that carry the clause: a governed read-only
    unit lent no terminal carries it too. So a governed read-only contract
    that loses the clause still fails, lent or not.
- **TERMINAL_EXACT_PATH (D-TF-71).** The check failed every lent session
  that never read `.autobot/inputs/TERMINAL.md`. That included five that
  used no terminal at all: at_c334ea19…, at_0b6b7ed2…, at_b94347d2…,
  at_cce10dbd… and at_22ffb24c…. Each read no TERMINAL.md, addressed no
  terminal, and created and reported none, so it never looked for the note
  and its record holds no place where it looked.
  - Such a session is now NOT_APPLICABLE and named beside the row
    (`verify.terminal_used`, `verify.terminal_exact_path`).
  - Any use of a terminal still makes a session judged: a wrong path, a
    terminal of its own, an addressed lent terminal, or a reported one, each
    without the note read at the exact path, fails
    (`TerminalScopeTests.test_narrowing_hides_no_defect`).
- **Unchanged.**
  - The package document `terminal_usage.json` already read those five as
    not judged (OPEN, "no terminal reported").
  - TERMINAL_CLAIM still reads them OPEN.

The rows D-TF-69.json and D-TF-71.json changed. Each narrowed entry carries
its `scope_basis`. Their commits, mechanisms, tests and eras are as they
were.

## C12. What the Engineer review proof's first run showed (recorded 2026-12-03)

The proof (obj-eng-20261203081704, launch ln_2c3f4d48, code fdd8139) ended
at 11:35:42Z with its project open: three drafts, the last one's examined
review REJECT, and the Engineer waiting for authority. Scan
drv-20261203T113543Z-end, gen e9f3e777, integrity 0, 92 of 92 faults caught.
Three things it showed, each with its correction:

- **A replaced design held the project open (D-TF-98, b80893a).** D-TF-94's
  row and the code's own docstring say a design is superseded when a later
  design "answers a review of it". The code read only reviews that examined
  the work, and the closure check read no supersession at all. The first
  draft's one review said NOT_EXAMINED, so nothing could ever discharge it.
  - D-TF-94's row is unchanged: it describes its own commit, 13c0a1a.
  - No record had been written under the narrower reading. In gen e9f3e777
    ENGINEERING_FULFILLMENT and ENGINEERING_REVIEW_CURRENT have 0 items
    after D-TF-94's era, so no recorded fulfillment changes meaning.
- **Two reviewers' gate ids collided with an earlier reviewer's (D-TF-99,
  926d37c).** Both reviews said NOT_EXAMINED. D-TF-77's ROUTE_IDENTITY reads
  FAIL for both, and for the second mail proof's at_0b6b7ed2…. Those three
  stay as they are: they are the defect, before the fix.
- **The objective asked about code its sessions could not see. That was the
  proof's own mistake, not the runtime's.** A session's checkout is the
  configured repository's main, the live 3257db58: the code of 202d25f with
  one published note. It holds no `outcomes.py`, no `publication_wait` and no
  `_standing_permit`. Checklist items (a), (d) and (f) named exactly those,
  so no draft could have met them, and the reviewers were right to reject.
  The proof runs again with sessions in a repository whose main is the
  series head.

## C13. D-TF-90 has its production relation (recorded 2026-12-03)

C8 left D-TF-90's production reading OPEN until a run on fixed code created
a relation. The Engineer review proof did, on fdd8139 (which holds f0c3c6e):

- relation or_71416892e0524c7e26b1f2704b6c2f66, DISCOVERED_BY, created at
  08:44:16.415Z on 2026-12-03, after the era (2026-12-02T19:18:08Z);
- parent obj-eng-20261203081704, child obj-cand-c237ab4d7da6e644 (DIRECT);
- from candidate oc_ff48e109a933fff164a4c81760da796b, proposed by the
  Engineer in cycle 79 from finding fnd:16ddda31… (the first draft's, "grants
  one-use permits to every VERIFIED sequence of every active objective"),
  admitted MINTED;
- a DISCOVERED_BY child is not part of its parent's fulfillment, and the
  parent's completion did not depend on it.

Scan drv-20261203T113543Z-end reads OBJECTIVE_RELATION before PASS, after
PASS (1/1), and D-TF-90 mechanism PASS, fix PASS, proof PASS.

## C14. Gate clocks ran ahead again, and a time in C12 (recorded 2026-12-03)

**The clocks.** Gates 20261127-roimpl-738 to -745 carry a `created_utc` later
than the instant the hook executed them, against C1's rule. Each value was
written without reading a clock first. The time of record is the hook's
`executed_utc`:

| Gate | created_utc | executed_utc | Lead |
|---|---|---|---|
| 738 | 11:40:00Z | 11:37:08Z | 2 min 52 s |
| 739 | 11:55:00Z | 11:47:14Z | 7 min 46 s |
| 740 | 12:15:00Z | 11:54:03Z | 20 min 57 s |
| 741 | 12:20:00Z | 11:56:46Z | 23 min 14 s |
| 742 | 12:30:00Z | 11:58:10Z | 31 min 50 s |
| 743 | 12:40:00Z | 12:00:21Z | 39 min 39 s |
| 744 | 12:46:00Z | 12:01:23Z | 44 min 37 s |
| 745 | 13:00:00Z | 12:04:44Z | 55 min 16 s |

From 746 on, every `created_utc` is an instant a tool output had already
recorded.

**The time.** C12, the row D-TF-98 and the commit messages of b80893a and
29bf6db date the Engineer's wait 11:35:42Z. That is when cycle 100 ended and
the driver found nothing in flight. The proposal's own recorded time is
11:33:17.418Z, because a cycle's proposals are stamped with the start of its
step (C4). ENGINEERING_CLOSURE dates its item by the recorded time. The row's
text now gives both.

## C15. Open engineering runs read wrongly by END_STATE_CONVERGED (recorded 2026-12-03)

END_STATE_CONVERGED (D-TF-79, D-TF-91) reads a run whose units are all done,
and dates an open one by its units' last binding change. An engineering run's
one node is the Engineer's: it is done once the design is adopted, it has no
binding, and the run's work is its project's contracts. Two scans were
affected, both listing an ACTIVE engineering run under `failing_before`,
because an item with no date sorts before every era:

- **drv-20261202T230815Z-end**: run_5be50d0c… (obj-eng-20261202180811), FAIL.
  That launch ended by timeout with the project still in progress, so the
  run was rightly open and should not have been read. It completed at
  00:29:09Z in the next launch.
- **drv-20261203T113543Z-end** (gen e9f3e777): run_cb25d263…
  (obj-eng-20261203081704), FAIL. Its contracts were all finished, so the
  failure was real, and it came after both eras (the run began at 08:17:05Z
  on 2026-12-03). The rows should have read after FAIL (1 of 10), not after
  PASS (9). D-TF-98 (b80893a) names its cause. The run completed at
  12:06:11Z on the resume, and scan drv-20261203T120653Z-end (gen 23524257)
  reads the item after, PASS.

`verify.end_state_items` now reads an open engineering run only once its
contracts are finished, and dates a run with no binding by its creation
(`EndStateTests`, three tests). The sealed realization-proof package carries
the first scan's summary as it was written
(`scan-summary-drv-20261202T230815Z-end.txt`); it stays as it is.

## C16. Where a fix's tests lie (recorded 2026-12-03)

D-TF-97 says the start-up check and the deployed version run the tests a
received fix carries. The code (79b1ae1) read only test files under `tests/`.
The organization cannot put one there: the delegation it works under
(`production_seed.pilot_delegation`, dg_…f10001) lets its work change `docs`,
`src/autobot` and `src/intelligence`. The fix it made before, faf47972,
carried its tests as `src/intelligence/test_coordinator_policy.py`. Such a
fix would have been deployed with no test and recorded as not effective.

`deployment.changed_tests` now reads every `test_*.py` a fix adds or changes,
wherever it lies
(`RestartTests.test_a_fix_carries_its_tests_beside_the_code`). The delegation
is unchanged. Found before any self-update ran, so no record is affected.

## C17. A review rejected a draft for a citation the draft does not have (recorded 2026-12-03)

The second run of the Engineer review proof (obj-eng-20261203123216) closed
FULFILLED: its second review judged REJECT, the Engineer had the draft
revised, and its third review judged ACCEPT_WITH_NOTES. The REJECT itself was
a mistake:

- **What the review said.** Review 2 (sq_c0f14515…, at_f27c7d1a…) gave one
  reason: item (d) of draft 2 "cites eight ledger claims to
  src/intelligence/sequencer.py, a path that does not exist"
  (fnd:cc8c825f…).
- **What the draft holds.** The stored bytes it was given (draft-v2.md,
  sha256 f1abd910…, 3,771 bytes) name `src/autobot/sequencer.py` in all eight
  places and `src/intelligence/sequencer.py` nowhere. The scan shows the
  session was given exactly those bytes and read every line of them.
- **Who noticed.** The next session, which revised the draft (at_2065f4be…),
  checked, reported it as a finding (fnd:caf1768b…) and kept the sections as
  they were. The Engineer consumed that finding and planned nothing for it.

What follows from it:
- The closing rule is unaffected. It reads which review governs the current
  draft; it does not judge whether a review is right. A mistaken REJECT costs
  a revision and a review (two of the eight contracts here). It cannot make
  an unaccepted draft FULFILLED.
- The proof is therefore stated for what it is: the loop REJECT, revision,
  ACCEPT, FULFILLED ran end to end on real records. The REJECT's content was
  wrong. The corrections that were real in production are review 1's here
  (draft 2 added the HAPPENED step it asked for) and those of the first run
  (C12).

## C18. An engineering objective's package derived its fulfillment without its reviews (recorded 2026-12-03)

`fulfillment_status.json` derived an objective's fulfillment from its units.
An engineering objective has one unit, the Engineer's, which no review
examines. So the first package of obj-eng-20261203081704 derived FULFILLED
beside the runtime's record of it, COMPLETED_WITH_REJECTED_WORK, and said the
two disagreed. `validate.py` derived the same wrong value, and would have
refused the package for contradicting the record. It was never validated,
sealed or committed.

`package.py` and `validate.py` now take an engineering objective's rejected,
unreviewed and given-up work from the engineering facts, each by its own
derivation, whenever the recorded outcome names `engineering-review/v1`
(`EngineeringReviewTests`, two tests; one planted fault, "an engineering
objective's rejected design dropped"). Sealed packages are unaffected: the
only earlier one of an engineering objective, realization-proof, records no
such policy, which is the defect D-TF-94 names.

## C19. What D-TF-96 and D-TF-97 left open before any self-update ran (recorded 2026-12-03)

Found while the self-repair run was prepared. No standing grant and no
self-update had been made, so no record is affected.

- **D-TF-97 says a received fix is put in effect only once its objective is
  FULFILLED, "its independent review accepted it".** The first half was
  enforced (79b1ae1). The second half did not follow from it: a fix is a
  source change of an orchestrated run, and on that path only research was
  governed by its reviews. A run whose review rejected the fix would have
  completed FULFILLED, and the fix would have been put in effect. D-TF-100
  (0ad8794) closes it: the objective is FULFILLED only when the newest
  examined review of the change accepted it.
- **D-TF-96's allowance asked for no review.** Work order 5 (sections 8, 11
  and 22) puts the review's ACCEPT before publication authority. A review of
  a source change could not come first: its contract waited for the change's
  acceptance, which follows the publication (the Sequencer's frozen edge,
  ACCEPTANCE, unchanged). D-TF-101 (0ad8794): in the standing objective's
  work the review's contract carries no such edge, names the change's record
  in its frozen prompt, and is staffed on the verified candidate; the
  allowance publishes only the candidate it accepted.

Rows D-TF-96 and D-TF-97 describe their own commit (79b1ae1) and are
unchanged. The standing scope now states the review rule, so a scope recorded
before 0ad8794 (none was) would not have it.

The operator's `--authorize-publication` also reached a VERIFIED sequence its
run had replaced or retired, in any active objective. It no longer does. It
still reaches every other VERIFIED sequence of every active objective, which
is what the candidates oc_ff48e109… and oc_e2781e7b… found; that is the
operator's own word and its scope is the operator's to change.

## C20. What the final review found in the publication path (recorded 2026-12-03)

Found by reading the code against its own rows while the self-repair proof
ran on 0a20d83. No production record shows any of them: that proof's fix may
change two files by its constraints, its publication was not interrupted, and
it is the only received fix. Each is corrected in c321d8a.

- **D-TF-96 says the allowance stays inside the standing scope.** The scope
  excludes the frozen authority surfaces (I-33) from what a candidate may
  *name* as its target. What a received fix's session may *change* is its
  contract's scope, the delegation's, which covers src/autobot/sequencer.py
  and the rest. Nothing compared the two. D-TF-102 does.
- **The contract's scope check read a renamed file by its new path only**
  (`git diff --name-only` with rename detection), so a file outside the scope
  could be moved into it. D-TF-102.
- **A result could name a ref as its candidate.** What was verified and
  reviewed was the commit the ref named then; what would be published is the
  one it names later. D-TF-102.
- **A result naming a commit no repository holds stopped the driver** (an
  error in the collection pass). It is now its own unit's O18. D-TF-102.
- **D-TF-96's authority record could be lost.** The permit was granted before
  the grant was recorded; a crash between the two left a permit nobody's
  record explains. And the permit was the sequence's, not the candidate's the
  review had accepted. D-TF-103.
- **D-TF-92 says a permit publishes the same candidate.** Nothing resumed a
  publication interrupted after it began: its unit was retired at the end
  state, though the branch may have moved. D-TF-104.
- **D-TF-97 says a received fix is put in effect only once its objective is
  FULFILLED.** A deployment moved the code to the branch's head, so a fix
  below it went into effect with it, fulfilled or not. D-TF-105.
- **An engineering run's record named the Engineer's PROJECT_COMPLETE as what
  ended it** also when the operator had closed the objective
  (`driver._close_realized_runs`). It now says so.

Rows D-TF-92, D-TF-96, D-TF-97 and D-TF-101 describe their own commits and
are unchanged.

## C21. The first self-repair run's rules reached none of its sessions (recorded 2026-12-03)

The objective of obj-sr-20261203164817 asked for the fix as a candidate
declared ORCHESTRATOR_ELEVATED whose design constraints are six rules. Only
Engineer.Planning reads design constraints. The candidate (oc_e55391da580f5…)
was minted as obj-cand-67febadee8a11794 with the six; the Coordinator recorded
DESIGN_CONSTRAINTS_WITHOUT_DESIGN_PLANNER and routed it as declared; the
Delegator's view and the sessions' contracts hold an objective's text only. So
the fix was planned, built and reviewed without one of the six. The run's
launcher wrote that objective: the mistake is the launch's, and D-TF-108
(262f475) now refuses such a candidate.

C20 says that proof's fix "may change two files by its constraints". Nothing
bound it to them. It changed those two all the same, by the Delegator's plan.

What the run showed (scans drv-20261203T193430Z-end and
drv-20261203T194934Z-end): its independent review rejected the fix three
times, once for what it does (17:29:15Z: a recurrence still took the completed
objective's id, and the tests used an id the admission never makes) and twice
for unused imports (18:10:52Z, 18:55:19Z); the Delegator revised it each time;
the review of the fourth accepted it (19:33:55Z, commit
5ba37a77e1f151465b95b5080403ae786d6c42ae). The standing allowance published
exactly that commit (19:34:11Z, one use, two left); its objective was
FULFILLED; the checked restart put it in effect; and the restarted driver
(ln_97f9f419ee44684fd3c68b25abfb41cf) ran the fix's tests from its own code as
its first act (19:49:16Z, 3 passed).

What it did not do: the published fix makes a recurrence visible as a new
objective. It keeps no record that it is one, and it also makes one for a
finding older than the completion. Three of the six rules say otherwise, and
nobody who built or reviewed it had read them. The second self-repair run
states the rules in the fix objective's own text.

## C22. Four readings misread a review made before publication, and one an objective that awaits another (recorded 2026-12-03)

The first production self-repair is the first run with either, and its end
scan (drv-20261203T193430Z-end) failed three rows on records that are right:

- **REVISION_SELECTION (D-TF-70), CORRECTIONS_LEDGER (D-TF-74),
  CORRECTIONS_CARRIED (D-TF-70) and REVIEW_JUDGMENT** found the record a review
  reviews in its contract's frozen edge. A review made before publication
  (D-TF-101) has none, since the edge would wait for what the review must come
  before. So its judgments were not read, a revision after it was expected to
  be given no previous result, and its corrections were expected to be none.
  Scan v16 reads the record such a review's admitted proposal names. The
  runtime gave each revision the right inputs (the previous candidate's result
  and every review of it) and recorded the right ledger (2, 3 and 6
  corrections).
- **FULFILLMENT_RECORDED (D-TF-75)** compared a run's own work with what it
  recorded when its objective requires another. obj-sr-20261203164817 recorded
  AWAITING_REQUIRED_OBJECTIVES with its own work FULFILLED, which is the rule
  (D-TF-90). Scan v16, the packager and the validator read both.

One failure of that scan stands: **RESULT_NAMES_NO_REVIEW (D-TF-73)**. The
third build's result says which review asked for its correction
(at_64c84dd2340bcc531cd7e899584ff000, line 12). The session was told to cite
only what its reviewer is given. It is one line of one session's summary; the
reviewer judged the commit itself.

The rows' files are unchanged.

## C23. What C21 left is done by the second self-repair run; the rows D-TF-102 to D-TF-109 begin with it (recorded 2026-12-03)

**C21's last paragraph** says the first fix kept no record of a recurrence and
made a new objective for old evidence too. The second self-repair run
(obj-sr-20261203201758, ln_3d52acfac14a7e14c612c584b60eefcd, code 074c6e1)
stated its six rules in the fix objective's own text. Its session built the
change once; its independent review checked each rule and accepted it
(21:39:27Z, ACCEPT_WITH_NOTES); the standing allowance published exactly that
commit (21:39:46Z, one use, two left); its objective was FULFILLED; and the
restarted driver (ln_ae102e9dae31aa242c0001d467f0f3f7) ran the fix's five tests
from its own code (21:57:51Z, 5 passed). The published commit is
f4636aed3278f60d3612d64e11d2a78a1f54786b. Row D-TF-95 describes it; its era
starts with that restart.

**The rows D-TF-102 to D-TF-109** took their commits' own times as their eras.
The first self-repair run was still going then, on code that holds none of
those commits (0a20d83, and its own fix 5ba37a7 after the restart), so its
events counted as made under rules that code did not have. They passed, so no
reading was wrong, but the label was. Each of the eight rows now states the
start of the first launch whose code holds its commit (2026-12-03T20:17:58.968Z)
and why. The first run's events read as before it.

**A package's self_deployment.json** named each standing grant by its sequence,
objective, basis and time only; section 23 of work order 5 asks for the
authority it was made under. The packager now states that record for each
grant, and the validator derives it again (488b0ba). Packages sealed before it
are unchanged: no standing grant existed when they were made.

## C24. What the last proofs show, a document that was empty in every package, and a reason in C21 (recorded 2026-12-04)

**assignments.json is empty in eleven sealed packages** (b26, b26-production,
mail-proof, mail-proof-2, realization-proof, o18-proof, o19-proof,
direct-proof, o19-publication, engineering-review-proof and
objective-relation-proof). Its query named a column `project_assignments` does
not have, the reader took the database's error as "no rows", and nothing
checked the document. Who was staffed in those runs is in each session's own
record there (`sessions.json`), and in the generations they were made from.
The packages are unchanged. 5854291 corrects the packager, the validator
derives the document again, and both scan tools now take only a table that is
not there as empty.

**The same habit was in the runtime** (8b9547d). Four modules' readers, the
Engineer's reader of routed work and the Delegator's of findings took any
database error as nothing there. A demonstration whose hold could not be read
counted toward a seat. A decision about a unit there is none of, or whose write
failed, was recorded APPLIED. No production record shows any of the three. No
requirement row was added for them: a run whose read fails now stops, so no
record of a run can show the rule. The tests stand for it
(`tests/autobot/test_strict_reads.py`: eight of ten fail on 28e4d12, two are
guards).

**C21** says the first self-repair's third review rejected the fix for unused
imports (18:55:19Z). It had two reasons: its test of a completed objective had
no earlier promoted candidate, so it did not cover the changed filter
(fnd:ef64895b…), and the file had an unused import and a helper nothing calls
(fnd:c2402ad7…). That reviewer could not run the tests and said so
(fnd:fbc269f5…). The second review's reason (18:10:52Z) was the two unused
imports alone, as C21 says.

**D-TF-95 in production.** The recurrence proof ran on the revision Autobot
deployed (f4636ae). The problem ock_8ab197953290f8b7d1efb221d9db05fd was
reported and became obj-cand-8ab197953290f8b7, COMPLETE at 23:54:38.150Z on
2026-12-03. It was reported again: fnd:4020d6be…, admitted after that; the
candidate oc_f63f14a3f6409e26673ac78b8c92b63b, decided at 00:33:57.578Z on
2026-12-04, is MINTED as obj-cand-8ab197953290f8b7-r2, with one row of
objective_recurrences (rc_962aa0b4164903ea9365fe43c869bb5e).
OBJECTIVE_RECURRENCE reads FAIL (1) before the rule's era and PASS (1) after
it (`.verification/recurrence-proof`).

**C7** says no production run has retried an O18 unit. One has now:
obj-o18r-20261204013615. Its `write_doc` ended with no candidate at
01:42:51.919Z on 2026-12-04, the Delegator's RETRY_UNIT was applied, the same
contract was admitted as a new sequence (sq_290bd26f7111f6d933b4b9a8ddbd70c7),
and that one's candidate verified and waits at the authority boundary
(`.verification/o18-retry-proof`). The run's code is 8392b3b.

**D-TF-106 and D-TF-108** read OPEN at the end of the work order. Production
has had no occasion of either since its era: no decision has given a seat, and
no candidate has stated design constraints. Their post-era observation is
deterministic, made by the runtime's own code and read alike by both tools
(28e4d12: `SeatObservationTests`, `ConstraintObservationTests`), as D-TF-90's
was (C8).

## C25. A count in the final review, and the O18 retry candidate published (recorded 2026-12-04)

**The final review** (`.verification/final-proof/ADVERSARIAL-REVIEW.md`) says
the taskforce report still lists two old COLLECTED assignments as active,
asg_18572fc5… and asg_65bcb839…. The count is wrong. The report in the O18
retry proof's closing record (`.verification/o18-retry-proof/closing.txt`)
lists eleven, all COLLECTED:
- nine from earlier runs, whose objectives are all closed. The two named are
  the oldest;
- the proof's first attempt (asg_9b5dc16b…), whose sequence stays EXECUTING
  by design;
- the waiting unit's (asg_529f68a8…).

The rest of the note stands: it is a line of a report, and no rule reads it.

**C24 says the O18 retry candidate waits** at the authority boundary. On the
owner's word it was published on 2026-12-04: one permit use, for that unit
alone, moved swarm-coordinator's `main` from 3257db58 to 2be7bbd at 04:03:29Z.
The waiting unit's assignment then settled, so the report lists ten.
`.verification/o18-retry-publication` holds the record.

## C26. A permit was a counter, not a permit object (recorded 2026-12-04)

**The Sequencer's own note** (`Sequencer.grant_permit`) said "the obj-22
PublicationPermit object lands with the effect milestones", and Chapter 0
registers obj-22 with the Sequencer as its maker. The records of work orders
4 and 5 speak of "the permit" each publication used.

Until work order 6 no PublicationPermit object existed. Each grant was one row
of `permit_state`: a counter of uses that names no request and no authority
source. The four grants made before this work order are such counters:
sq_290bd26f… (the O18 retry, on the owner's word), sq_c61ae119…,
sq_d4f1590b… and sq_d6fd9660…. The scan reads each as a grant with no permit
(PUBLICATION_PERMIT_DERIVATION: 0 PASS, 4 FAIL in wo6-dry-1 and in
drv-20261204T085603Z-end). All four come before D-TF-110's era.

What depends on it: D-TF-92, D-TF-96 and the publication records of work
orders 4 and 5 call the counter "the permit", and they stay true of the
counter. Since D-TF-110 and D-TF-111 a permit is a PublicationPermit derived
from a recorded request and a named authority source, written together with
its counter.

## C27. What launch A showed (recorded 2026-12-04)

Launch A of work order 6 (obj-auth-20261204083628, launch
ln_ebe731988a78bb010d2702315cef7f66, code dacc2f1) was to build one
documentation file and wait at the authority boundary.

**A Luna session could not commit its change.** The objective asked for a
research:builder, which is a Luna session. Luna runs in Codex's
workspace-write sandbox, where the session may write only its own worktree
and the gate's pending folder. Committing in a Git worktree also writes the
main repository's .git folder (the worktree's metadata and the shared
objects), which is outside that sandbox. So `git add` was refused, and the
session reported it (findings fnd:d6482fb9… and fnd:ea5fe709…). Every
source change Autobot has published so far (3257db58, 5ba37a77, f4636ae,
2be7bbd) was built by an Opus session, which does not run in Codex's
sandbox. No earlier record says so, and nothing stops the organization from
staffing a Luna session for a source change today. Launch A2 asked for
documentation:builder, the seat opus-counsel holds.

**A question to the Engineer rewrote the unit's role** (D-TF-120, fixed in
e2610d6). When the build ended with no candidate (O18), the Delegator asked
the Engineer about it three times (REQUEST_ENGINEERING_DECISION) and retried
it (RETRY_UNIT). Each question set the unit's role to ENGINEER, so the retry
was compiled as a different contract (sha256:ae71a5d1… instead of
sha256:fe8eeb11…) that asked for research:engineer, which no worker offers.
The Delegator retired it, the objective's contracts budget was then spent,
and the run completed with the unit retired. C7 and D-TF-91 say a retry
admits the same contract again; that held only when nobody had asked the
Engineer about the unit first.

**The architecture seat stood on rejected work.** Work order 5's final review
left it to the owner that ts_b6f1c94d stood ESTABLISHED on one accepted and
two rejected designs. Both rejections came before the seat was established
(2026-11-28T17:05:16.757Z), so its ESTABLISHED status was never supported by
the current rule. At launch A's start the roster moved it back to RETAINED
(below the threshold of 3) and one StewardshipTrigger asked the planner; at
its end the planner released it (RELEASE_SPECIALIST, applied). The seat's
history keeps its establishment.

## C28. Two tests of the ledger's schema were not run before commit A (recorded 2026-12-04)

**Commit A's message (baefcd5)** says its touched modules ran with 673
passed and only the two known CliReportingTests failing (gate -920). That
run covered the 23 modules the change touched. It did not cover two tests
that pin the authority ledger's schema, and the full regression of e2610d6
(gate -949: 2038 passed, 36 failed) found both failing beside the known 34:

- `test_intents.py::SchemaEvolutionTests::test_v2_columns_and_newer_db_refusal`
  still expected schema version 10; work order 6's tables made it 11.
- `test_independent_state.py::AuditorIsolationTests::test_every_ledger_column_has_a_role_or_holds_no_digest`
  found eight columns of the new tables that can hold a digest and had no
  role in the independent auditor's table.

Neither found a fault in the product: the first pinned an old number, the
second a table that did not yet name the new columns. Both tests now cover
schema 11. The auditor's table classifies the new columns (each
payload_sha256 is the store address of the object's bytes, so the auditor
now also reads it back), and both files pass (gate -950: 43 passed). The
regression of record is run again at the final head.

## C29. Launch A2's end scan failed on the scan tools' own code (recorded 2026-12-04)

**Commit B's message (dacc2f1)** says the new scan tools were checked by a dry
run on the live ledger and by their own tests (283 passed). Neither read a
real publication request: the live ledger had none until launch A2, and the
tests built their facts by hand. Launch A2's end scan
(drv-20261204T092358Z-end) then failed after 35 seconds ("runner exit 1"):
to read each request's delegation, the extractor called `store.get`, and the
extractor's store has only `read(address, role)`. No scan of launch A2's end
state exists; the launches after it, and the final scan, cover its records.

Fixed in 0d75b3a: the extractor reads the delegation with `read`, and a new
test (AuthorityFactsReadTests) runs both tools over a real runtime's request,
operator authorization, permit and publication, and requires the same facts
and no failing reading (gate -954: 286 passed). Launch B runs on 0d75b3a.

## C30. Launch B's two-review policy could never be satisfied (recorded 2026-12-04)

Launch B (obj-auth-20261204091410, run_4fe038b9b0699f69d764de96dce7fa1a, code
0d75b3a) published candidate 1a2688a8 on the operator's word at 10:38:41Z.
Its objective declared two-independent-reviews/v1, with two reviews in the same
words. Review 1 (luna-reviewer) judged ACCEPT and its evidence held
(REVIEW_EVIDENCE_VALID). Review 2 (luna-investigator) judged ACCEPT, but three
of its four observations were command output (`wc -l`, `git cat-file -s`,
`git diff-tree`), which no resolver reads, so it counted for nothing
(REVIEW_EVIDENCE_MISMATCH). The policy needed one more accepting review by a
reviewer not yet counted. It never got one, for two reasons in the code:

**The Delegator was told something false.** The O12 message read each
review's verdict and never its judgment, so it said "review-pub-auth-1
examined but stated no judgment" although that review had judged ACCEPT and
counted. The Delegator then argued both ways: at 11:03:02Z it retired a third
review because "the policy is satisfied", and at 11:10:10Z it retired the
build because review 1 "stated no judgment".

**Staffing barred the reviewer the policy needed** (D-TF-121). Under a policy
whose reviews must be independent of each other, `query.review_authors`
barred everyone who had reviewed the record before, including
luna-investigator, whose review counted for nothing. Reviews 4 and 5 were
refused (retained_seats_prohibited) and retired; reviews 6 to 8 were refused
when the contracts budget (6) ran out.

The build unit was retired at 11:10:10Z and the run completed as
COMPLETED_WITH_RETIRED_UNITS, not FULFILLED. The published change stays on
main (1a2688a8) with one grounded accepting review where its policy asked for
two. What depends on it: the two-review production proof (work order 6
section 29) shows the structure (one record, identical words, two
obligations, two contracts, two assignments, two sessions, two reviewers, the
policy reading both), not a satisfied policy. A satisfied policy is shown by
the tests (TwoReviewDrivenTests), including the case launch B needed.

Both defects are fixed in 4c0d838: the message names what each review said,
judged and whether its evidence held, and a reviewer whose finished review
counts for nothing may review again. Both new tests fail on a clean copy of
0d75b3a and pass on 4c0d838 (gate -970).

## C31. A review was asked for a fact its evidence cannot carry (recorded 2026-12-04)

The review task of launches A2 and B (objective-2.md, written for this work
order) asked each reviewer to check "that the commit changes no other file".
The review evidence contract (review-evidence-grounding/v1) grounds only lines
of a file at the reviewed commit (`git`) and JSON pointers into a stored
artifact (`artifact`), as work order 6 section 16 set for a first version. A
fact about the whole commit, such as the list of paths it changes, has no
locator. Both reviewers ran commands to check it (`wc -l` and `git
diff-tree`, among others). Review 1 put their output in an extra field
("supporting_command_outputs") inside its one observation, whose locator is
lines 1 to 8 of the file. The grounding checks a locator and its quote, so it
found that observation VALID and never read the extra field. Review 2 made
each command its own observation (domain "command"). No resolver reads that
domain, so its evidence was REVIEW_EVIDENCE_MISMATCH. The contract text shows
only the line form and does not say that other evidence cannot be checked.

Current interpretation: the grounding did what its rule says, and a VALID
result covers only what its locators name. Review 1's "the only path
changed" rests on output nobody checked. The gap is in what the evidence
vocabulary can carry. A commit-level locator (the commit's changed paths, its
tree entries) is the natural next resolver. Until then a review task should
ask only for facts that lines of files can show, the contract should say so,
and the grounding could refuse fields it does not check. Recorded as an open
finding; nothing is built for it in this work order.

## C32. A finding raised by mail was consumed before anyone owned it (recorded 2026-12-04)

**Work order 5's final audit** reads D-TF-88 and D-TF-90 as PASS: after their
era, every finding had an owner before a planner consumed it (110 and 104
findings). The final scan of work order 6 (wo6-final-3) reads both as FAIL
after their era, because of one finding: fnd:d6482fb9…, from launch A.

The Luna builder mailed the Engineer that its sandbox refused `git add`. The
Engineer raised it as a problem, which made a finding at 08:45:54Z, and the
Delegator consumed it in the same driver step. A step gives owners once, near
its start. Two later parts of the step admit findings before the planners
run: the Engineer's mail (a raised problem) and the Engineer's diagnosis (a
FIX for the standing objective). A finding from either could be consumed in
that step before anyone owned it. Launch A was the first production run to
raise a problem by mail.

What depends on it: D-TF-88 and D-TF-90 read FAIL from now on. The finding's
record stays as it is. It was consumed and it reached the Delegator, so the
organization acted on it, but no owner was recorded.

Fixed in ab83c06 (D-TF-122): both places give a new finding its owner as soon
as they admit it. Two tests fail on 9090eec and pass on ab83c06 (gate -991).

## C33. The operator runbook still described the old publication flag (recorded 2026-12-04)

**Work order 7, Phase 1.2's preparation** read
`docs/architecture/orchestration/RUNBOOK.md` against `src/intelligence/cli.py`
at b628647. Several parts of the runbook still describe `--authorize-publication`
as it was before work order 6: a switch that grants one publication permit to
every VERIFIED sequence of every active objective after each stable round.
They are step 4 of section 2.1, the engineer flags table's row, the section
"Warnings about --authorize-publication", the line on verified work without a
permit, the `--max-wall-seconds` bullet on continuation rounds, and the resume
table's row for verified sequences.

Since work order 6 (baefcd5, D-TF-113) the flag names exact sequences and needs
`--operator-word`. It records one OperatorPublicationAuthorization with one
entry per named sequence before the first step, grants no permit itself, and
runs no grant loop. An operator reading the runbook would believe the flag
reaches every verified sequence, the opposite of what the code enforces.

Launch S gave this defect to Autobot itself. A read-only review found it (nine
findings), the Engineer proposed the fix, and the fix was built and verified
(candidate 8eda94e7, tree 87a97ec7, in the proof repository). It was not
published, for the reason C35 gives. The runbook defect stays open until an
authority object covers that fix; an operator authorization naming its
sequence (sq_003d972f29fc9e35106445d64541c47f) is the user's word. The
historical documents stay as they were.

## C34. Autobot's own recurrence tests were outside the full regression (recorded 2026-12-04)

D-TF-95's tests are in `src/intelligence/test_candidate_recurrence.py`, written
by Autobot's own fix (f4636ae, work order 5), because the standing delegation
reaches only docs, src/autobot and src/intelligence (C16). The full regression
of every work order so far ran `tests/autobot` only. So the regression of
record (2,044 passed at 66173a9) never ran those tests; only the deployed
driver's start-up check ran them, once (SELF_UPDATE_EFFECTIVE, work order 5).
Work order 7's second self-repair adds another such module,
`src/intelligence/test_cli_objectives_args.py`.

From work order 7 on, the full regression runs the `test_*.py` modules under
`src/intelligence` beside `tests/autobot` and reports them on their own line.
The delegation is the operator's to widen; nothing in it changes here.

## C35. Launch S's fix went to an objective the standing allowance does not cover (recorded 2026-12-04)

Launch S (obj-sr7-20261204175613) told its read-only review to report the
runbook's errors as findings of class `documentation_mismatch`. The review
found nine. The Engineer proposed the fix as an objective candidate, minted as
obj-cand-b42c954667add949. Its build verified candidate 8eda94e7, and no
permit was derived: the candidate waits at O19 (evaluation pe_1f1d88ac,
19:16:37.352Z).

The standing objective takes in ("receives") a fix objective only when its
findings are `implementation_defect` or `verification_gap`
(standing-admission/v1, `problems.standing_receives`). It did not receive this
one, so there is no standing receipt. The standing allowance covers only the
standing objective's own work and the objectives it received. The evaluation
says so: "obj-cand-b42c954667add949 is not the standing objective's work", and
no independent review had accepted the candidate before publication, which
only received work gets. The authority plane did exactly what it says. The
error was in launch S's objective, which picked a finding class the standing
objective does not take.

Launch S2 (obj-sr7b-20261204193714) ran Phase 1.2 again on a real
implementation defect in Autobot's code: `cmd_objectives` read three optional
arguments without a default. Its findings were `implementation_defect`; the
standing objective received the fix (sr_bbb26877…); an independent review
accepted the verified candidate before publication; the standing allowance's
permit published it (b628647 → 0a09af6b); and the driver restarted into it.
Launch S's records stay as they are, and its fix stays verified and
unpublished (C33).

## C36. The scan reads Git only from the live repository (recorded 2026-12-04)

The scan reads every Git fact from one repository, the one `--repo` names
(the live repository). The standing self-repair works in the dedicated proof
repository, so its commits are not in the live repository until someone puts
them there. Launch S2's two end scans (drv-20261204T203918Z-end and
drv-20261204T205501Z-end) read three checks as FAIL for that reason alone:
PUBLICATION_REQUEST for the requests of 8eda94e7 and 0a09af6b ("has tree
None", "is not made from the expected old value"), and
REVIEW_EVIDENCE_GROUNDING for the review of 0a09af6b (the review's quoted
lines could not be found at a commit the scan could not read).

Work order 5 never met this: its two published fixes were merged into the
series, which shares the live repository's object store, before its scans
read them. Here both commits were fetched into that store by id (gates -1064
and -1066). A commit id is the hash of its content, so the facts read are the
same wherever the object is kept. The next scan, wo7-phase1, reads all three
as PASS. The FAIL readings of the two end scans stay as they are.

The scan should read the repository a request names (the standing scope
records its path). That change to the scan tools is left open here.

## C37. Research packets quoted their evidence loosely (recorded 2026-12-04)

Research stage A (obj-rfa-20261204220810) had two research sessions, the
librarian and the historian, cite 40 evidence references. The grounding read
26 of them VALID and 14 MISMATCH. Every MISMATCH was a quoting mistake, not a
wrong fact: a line range one line off, two places joined into one quote with
";", Markdown marks dropped, or paragraphs run together. The packet contract
said a quote must hold at its locator, but not how to copy one.

Since 2985114 the contract says to copy the text character for character, to
cite each place as a reference of its own, and to use the file's own line
numbers. A new query recipe, `excerpt PATH START END [REV]`, prints the
locator and the exact quote for a file at a commit (recipe set
research-recipes/v2; test
`test_the_excerpt_recipe_gives_a_quote_the_grounding_accepts`). The 14
MISMATCH readings stay as recorded. They counted for nothing in the view, as
designed. Stage D ran on the fix.

## C38. The scan read the browser research route as having no instructions (recorded 2026-12-05)

The browser research route, `luna-6-max-browser`, is declared with
`extends = "luna-6-max"` and its own `developer_instructions_extra`. The
routing policy builds its instructions from the Luna route's text with that
extra text added after a blank line (`routing._extended`), and every launch
records both routes. Both scan tools read a route's instructions only from its
own `developer_instructions`, so they skipped the browser route. Every research
launch then read LAUNCH_IDENTITY FAIL ("the route instructions recorded are not
the configuration's"): ln_c0fc5a34… (stage A), ln_38c4e596… (stage B) and
ln_2a19707a… (stage B's resume), in the end scans drv-20261204T232720Z-end,
drv-20261205T014756Z-end and drv-20261205T021627Z-end.

Since fc79e35 both tools build a route that extends another the way the policy
does (`extract.route_instructions_of`, `verify.configured_instructions`). Test:
`LaunchIdentityTests.test_a_route_that_extends_another_is_read_as_the_policy_reads_it`
(scan suite: 300 passed). Scans from that commit on read those launches as
PASS: drv-20261205T072450Z-end reads LAUNCH_IDENTITY 35 of 35. The FAIL
readings of the three end scans stay as they are.

## C39. Research retries spent the engineering budget (recorded 2026-12-05)

Work order 7 keeps research on its own budget: research questions, streams,
packets and research retries spend the ResearchBudget, never the objective's
engineering budget (Phase 7). Research stage D (obj-rfd-20261205024604) broke
that. Its first launch ended with the engineering budget untouched (0
contracts, 0 attempts, 0 repairs). After its resume, the Orchestrator retried
two research units (RETRY_UNIT on the state and runtime streams, 05:39:38Z)
and retired the state unit, and the engineering budget read 2 contracts, 1
attempt and 2 repairs (`closing-resume.txt` of
`.verification/research-stage-d`; the driver's summary line: "its engineering
budget: 2 of 4 contracts used").

Two places count research as engineering. `research_fabric.research_sequences`
reads only a research unit's current authority binding (BOUND, ACTIVE or
COMPLETED). The state unit's first binding was replaced by the retry and its
second ended with the unit's retirement, so neither of its two sequences
counts as research any more: their two admitted contracts and the first one's
assignment count in `planstore.budget_usage`. And the two applied RETRY_UNIT
decisions count as engineering repairs: `orchestrator._apply_unit_decision`
limits RETRY_UNIT and REVISE_UNIT by the objective's repairs headroom, and
`budget_usage` counts every applied one, research units included. The scan's
RESEARCH_BUDGET check reads PASS (6 of 6) and does not catch it.

The fix is to count every binding a research unit has had, to keep decisions
on research units out of the repairs count, and to limit research retries by
the research budget's attempts. Left open on the user's word (2026-12-05: "we
dont need to do fixes in this moment"). The records stay as they are.

## C40. A research session ran one command without a gate decision (recorded 2026-12-05)

Research stage D's state-stream session (at_6f7ecdf7e0c53a3bb6f58ddc7698d822,
research-state-reviewer, route luna-6-max) ran 126 governed commands, and 125
had a gate decision. The one that had none was `Get-ChildItem -Force .autobot`,
a listing of the session's own folder: Codex item
exec-4762b1c6-a776-48eb-b870-c1701012e1f7, source `unified_exec_startup`, run
from 02:52:56Z to 02:53:06Z while ten research sessions were starting at once
(`ungated-command-at_6f7ecdf7.txt` of `.verification/research-stage-d` is that
line of the session's transcript). The integrity check failed the attempt
("integrity failed: provider_command_missing_governance"), the Engineer
diagnosed the problem TRANSIENT, and the Orchestrator retried the unit and
then retired it. The end scan drv-20261205T072450Z-end reads GATE_COVERAGE
FAIL for that one session, the first GATE_COVERAGE FAIL in this work order's
scans.

The command changed nothing, and the controls caught it as designed. Why the
gate recorded no decision for it is not yet known: the command started through
Codex's `unified_exec_startup` path, which the gate hook may not see, or the
hook may have timed out under the load of ten starting sessions. Left open on
the user's word (no fixes now). Stage F starts thirteen sessions at once, so
this should be settled before it runs.

## C41. The fulfillment check fails when research seats spend the retention budget (recorded 2026-12-05)

Each research stream is staffed by its own specialist. After a specialist's
verified work, the planner proposes retaining it (RETAIN_SPECIALIST), and a
retention decision spends the objective's engineering budget: the work order
keeps workforce decisions there ("Implementation, review, repair, and
workforce decisions continue consuming their existing objective budgets").
Each research stage's objective has two retention decisions. Stages B and D
each spent both on research seats, and four more RETAIN_SPECIALIST proposals
in each were refused for budget ("budget: objective … has used 2 of 2
retention_decisions").

FULFILLMENT_RECORDED (D-TF-75) now reads FAIL for both runs, naming "the
budget's refusals": stage B's run_23c24898c83e3a7b59e57aa5e999d256 (recorded
FULFILLED) and stage D's run_1a8cb22b85dae1e9b4a54c74dee70512 (recorded
LIMIT_EXHAUSTED). Every other run since the era reads PASS. Whether research
seats' retention should keep spending the engineering budget, and how a run's
fulfillment should treat refused retention proposals, is the owner's design
question. Left open on the user's word (no fixes now).

## C42. The package validator reads research freshness without the refresh (recorded 2026-12-05)

The scan decides RESEARCH_PACKET_FRESHNESS from two readings of every
evidence reference: its grounding (`rs_reground`) and its refresh
(`rs_refresh`: whether a file cited at one commit is still the same at the
revision its stream was given, under the ancestor rule of 4b9c348).
`verify.py` gives its research checks both (`truth["research_reground"]` and
`truth["research_refresh"]`). The package validator's `check_research_plane`
(`validate.py`) gives them the grounding only, so its RESEARCH_PACKET_FRESHNESS
differs from the scan's.

The three research-stage packages were validated with it, from the end scan
drv-20261205T072450Z-end: `research-stage-a` FAIL with 6 failures,
`research-stage-b` and `research-stage-d` FAIL with 18 each. Every failure is
a DERIVATION_MISMATCH of RESEARCH_PACKET_FRESHNESS (the scan's PASS against
the validator's FAIL) for 2, 8 and 8 packets, and the research verdict that
follows from it. Every other validation passed in all three packages, and
each caught 32 of 32 planted faults. Validating the three took over an hour.

The packages were committed with these readings on the user's word
(2026-12-05: "Commit now"; no fixes now). The fix is to give
`check_research_plane` the refresh readings as `verify.py` does, with a test;
then the three packages can be validated again. Left open.

## C43. Thirteen research sessions started at once and drew HTTP 429 (recorded 2026-12-10)

Stage F's first launch (obj-rff-20261206033121, 2026-12-06) admitted all
thirteen research contracts in its first cycle, and the Taskforce started
thirteen sessions within about 25 seconds: `allocate_ready` staffed and
launched every READY sequence in one sweep. The first five ran. At
03:37:02Z each of the next eight (documentation, history, evidence,
resources, requirements, tester, challenge, web-technical) ended within 5
seconds, with no command, on the provider's rate limit: "exceeded retry
limit, last status: 429 Too Many Requests". Autobot read each as an
ordinary failed attempt; the Orchestrator's retries spent the objective's
two repairs (C39) and six streams were retired (`stage-record.md` of
wo7-research-fabric, stage F). Found 2026-12-06.

Commit 523de6ffc9b442692b8177d330f2c16fc0aa71bc adds `[taskforce]
start_spacing_seconds` (`config.toml`: 30), the least time between two
session starts. A sweep starts one session; the READY work behind it is
held (`Taskforce.paced()`) and started on a later sweep, and the driver
waits for held work as for work in flight, so a run never ends with it
unstarted (`src/intelligence/taskforce.py`, `driver.py`, `runtime.py`,
`config.toml`). 0 keeps the old behaviour. A 429 is still read as an
ordinary failed attempt: the correction spaces the starts; it does not
classify the rate limit.

- Tests: `tests/autobot/test_research_fabric.py` StartSpacingTests (2), in
  the focused run of gate 20261209-autobot-next-008 (167 passed, 1 the known
  stale CliReportingTests assertion) and in gate -045's run of 40d8ca5 (110
  passed).
- Production: the rerun obj-rff-20261209162339 (launch
  ln_463102d8155872ed3096f2c3c0b57a96, 2026-12-09) staffed its first twelve
  sessions from 16:31:01Z to 16:41:11Z, 42 to 69 seconds apart (30 s of
  spacing, the 15 s poll and the step), and claimed the thirteenth at
  16:42:12Z. None drew a 429: all thirteen were collected with outcome
  success at 19:30:52Z.
- Scan: no check reads start spacing. ROUTE_INSTRUCTIONS read 104 PASS and
  13 OPEN at drv-20261209T164233Z-end, with the sessions in flight, and 117
  PASS and 0 OPEN at drv-20261210T042921Z-end.

## C44. Browser research streams were asked questions only local records answer (recorded 2026-12-10)

In stage F's first launch both browser attempts that ran (web-field,
web-primary) recorded packets and then failed verification: the research
checker (assertion r1) reported "claim c1 cites no source
(citation_coverage); claim c3 cites no source (citation_coverage); claim c4
cites no source (citation_coverage)" for both (verifier output
sha256:870582f2…). Claims c1, c3 and c4 were their answers to subquestions
q1, q3 and q4, which ask about Autobot's own code and records. Every stream
was told to answer every subquestion, so a web-only stream gave positions
it had no source for. Both were retired (03:54:23Z, 03:58:34Z); their
packets scored 0.4. Found 2026-12-06, from the end scan
drv-20261206T051700Z-end and the verifier output.

Commit 523de6f changes what each stream is told, in
`src/intelligence/research_fabric.py` (the unit description and the packet
contract): every claim lists in "sources" at least one source the stream
read for it (for INCONCLUSIVE, what it checked), and the checker fails the
whole result when any claim cites none; a subquestion none of the stream's
sources speaks to gets no claim and is named, with why, under unknowns; a
browser stream gives no claim on a subquestion only this machine's code,
records or databases can answer. A subquestion left outside a stream's
sources is not a claim; a claim the stream does make still needs its
source. The research checker is unchanged.

- Tests: `tests/autobot/test_research_fabric.py` UngroundedSubquestionTests
  (2), in gates -008 and -045.
- Production: in the rerun all thirteen research attempts passed
  verification at 19:31:02Z, the three browser streams among them; their
  thirteen packets fed the view CONTESTED 3, CORROBORATED 1,
  MULTI_SURFACE_CORROBORATED 1 (`closing-F-resume-20261210T042557Z.json`).
- Scan: drv-20261210T042921Z-end reads EXTERNAL_EVIDENCE 8 PASS (5 at
  drv-20261209T164233Z-end), EVIDENCE_REFERENCE, REVIEW_PACKET and
  CORROBORATION 46 PASS each (33 there), and no research check FAIL.

## C45. A late startup record ended the driver though the session started (recorded 2026-12-10)

The rerun's first launch (ln_463102d8155872ed3096f2c3c0b57a96) ended at
16:42:33Z on 2026-12-09, nineteen minutes in, with no closing record:
"RuntimeError: AutoSwarm call call_c92ccb1c9080242be191a540ef605bed did not
return a native session/thread id (waited 15s for startup record)".
`autoswarm_transport._require_native_session_id` waits
LAUNCH_WAIT_SECONDS (15) for the session's startup record and raises;
`taskforce._drive` unstages the session's mail and re-raises, and the
exception leaves `driver.run` and the CLI, which ran its end scan
(drv-20261209T164233Z-end) and exited. The session had started: the call's
`handle.json` names native session 01a25baf-5e98-7413-bc5f-7519df3745e6 in
phase execution. The machine was loaded: a full regression of 523de6f ran
beside the driver. The other twelve sessions ran on without a driver.

The resume adopted it: its first step logged "adopted call_c92ccb1c9080242"
at 19:29:39Z (`transport.reconcile_dispatched`, which reads the native id
from `handle.json`), and the attempt at_f1808028d8bb72f62be0fbada7a92f0a
was verified at 19:31:02Z with the other twelve.

Implementation status: DEFERRED. Neither 523de6f nor 40d8ca5 changes
`src/autobot/autoswarm_transport.py` or the launch path. The follow-up: a
launch whose startup record is late must not end the driver; the attempt
stays DISPATCHED, launched and unconfirmed, and a later sweep's
`reconcile_dispatched` adopts it when its native id appears, or fails it on
the transport's positive launch failure, the path that recovered this
session.

- Evidence: the codeapi:Driver terminal (the traceback and the launch
  diagnostic); `E:\Users\dimas\autoswarm-home\calls\call_c92ccb1c9080242be191a540ef605bed\handle.json`;
  `experiment-obj-rff-20261209162339-resume-20261209T192755Z.json` (the
  previous launch: no closing record, ended on an error).

## C46. An answer that could not be sent was sent again on every step (recorded 2026-12-10)

The rerun's first resume (2026-12-09T19:27:55Z, on 523de6f) ended at
19:49:29Z on the driver's runaway guard, with no closing record:
"RuntimeError: no stable state within 512 active steps (runaway loop
guard)". Its first step collected three QUESTIONs to the Engineer of
obj-rff-20261209162339 from the outboxes of research sessions that had
finished while no driver ran (C45): mm_8a57bbb787041dfea6d308f907d6f1ad
(from SESSION@at_195a2f55f8c8e5a99ece1c9f87849c40),
mm_fe2b14ef2a54d6e498c2480d759cfe41 (SESSION@at_76689f26f05c7314099282c4328a22fb)
and mm_e9fb4bf97c4ce773d334f618eaa8e951
(SESSION@at_776282f8886b93d1a608ce0c9e219dbe), created 19:29:39.004Z. The
Engineer answered the three in one reasoning record. The router minted the
answer to mm_8a57… REFUSED ("a message never names a provider, model,
route or specialist (I-37)") and the other two EXPIRED ("the session has
finished"). Neither disposes of the question it answers, and
`engineer_mail.apply_action` closed a question only when a refused send
minted nothing, so the three stayed OBSERVED_READ. The EXPIRED path came
from C45's gap; the REFUSED path does not depend on it.

From then on every step found the same open mail, replayed the recorded
answer (the same view digest, no model call), sent it again and reported
it applied. An applied mail action counts as activity, so `run` never
slept: steps ran about every 1.5 s from 19:35:26Z to the guard at step
513. Each question received 512 replies, 1,024 EXPIRED and 512 REFUSED,
1,536 in all (read-only probe of the ledger, gate
20261209-autobot-next-030). The documentation unit's builder finished at
19:48:00Z and was verified in one of those steps.

The end scan drv-20261209T194929Z-end read MAIL_BINDING, MAIL_CHAIN and
MAIL_LIFECYCLE 1651 PASS (99 at drv-20261209T164233Z-end): the 1,552
messages created since 19:00Z, the three questions, the 1,536 replies and
13 other refused messages, are each a lawful record. MAIL_REPLY read the
replies NOT_APPLICABLE (never admitted). No check reads that one open
question is answered again on every step: MAIL_LIFECYCLE validity is not
replay eligibility, and a record can be lawful and no longer open work.

Commit 40d8ca501a6188e48167955515c08847af8f5b0e (parent 523de6f) closes
the question ACKNOWLEDGED, with "the answer was refused: <the router's
reason>", whenever the send was refused and the question is still open,
for ANSWER, DECLINE and RAISE_PROBLEM (`src/intelligence/engineer_mail.py`,
`_is_open` and `apply_action`). A replay then finds nothing open.

- Tests: `tests/autobot/test_mail_roles.py` EngineerMailTests, three new: an
  answer to a session that has finished, an answer refused under I-37, a
  problem raised for a session that has finished. Gate -045 (Python 3.8.10):
  on 40d8ca5, `python -m pytest test_mail_roles.py test_mail.py
  test_research_fabric.py` 110 passed; the three against 523de6f's source
  fail, each `'OBSERVED_READ' != 'ACKNOWLEDGED'` (logs
  `tests-c46-40d8ca5.txt` and `tests-c46-523de6f.txt` of wo7).
- Production: the stage launcher resumed the objective on 40d8ca5 with
  `--fix C46` (`experiment-obj-rff-20261209162339-resume-20261210T042557Z.json`
  records the code change). In launch ln_a46f7f66bad5362ae70cce678eb4f4b0,
  step 1 replayed each answer once more, the router refused or expired it
  again, and the three questions were ACKNOWLEDGED at 04:27:42.276Z with
  those reasons (513 replies each, gate -040); the run was stable after 3
  steps with no wait (`closing-F-resume-20261210T042557Z.json`).
- Scan: drv-20261210T042921Z-end reads MAIL_REPLY 73 PASS (70 before: the
  three disposed questions), no mail check FAIL, integrity failures 0,
  planted faults 178 of 178.

## C47. A verified candidate whose branch moved on before its publication waited for a permit nobody could grant (recorded 2026-12-10)

The runbook fix of obj-cand-b42c954667add949 (unit fix_runbook, sequence
sq_003d972f29fc9e35106445d64541c47f, attempt
at_2f896ff1732a660eb38f8e0ef5fd3c75) was verified on 2026-12-04 in launch S
of work order 7 as commit 8eda94e7cb99aaca7926d86c16bcad9de739825c (tree
87a97ec7efb928580b2fb3efabc679f1110fb88a), made from b628647 for the proof
repository's main. No authority covered it (its findings were
documentation_mismatch, which the standing objective does not receive: C35),
so it waited at the publication boundary (O19) with request
pq_4ed1d33acf65b9fdac54bd145679a4c9. That evening launch S2 published
0a09af6b onto the proof repository's main, and from then on every permit
source refused the request: the operator's authorization and the standing
allowance both require the target at the candidate's expected old value
(`publication_authority._operator_reasons`, `_standing_reasons`). The
authority's last evaluation reads "the target is at 0a09af6be4f8, not the
expected old value b628647c03ab" (pe_baadb3320e5c9f9045e4e90eb327917a,
2026-12-04T20:54:53Z).

O19 permits no decision (D-TF-92: the same verified candidate is published
once a permit is granted), so the unit waited for good, and every later
launch that allowed the objective resumed the same wait. O20 (D-TF-104)
already names a candidate that "can be published by nobody" because the
branch had moved, but it was derived only once a publication had begun. The
Stage F closure work order (2026-12-10) authorized publishing A after its
live durable binding was confirmed; it could not be confirmed, and the
user's answer was "Rebuild A on main". The fix belongs on the proof
repository's main: the live root's main (c13d54cd) still has the old
store_true --authorize-publication, so the runbook text A replaces is right
there (gate 20261209-autobot-next-060).

Commit ce41a38c1ff9f715682a8276cb688361464f892f (parent c2efb33): after a
publication request no authority covers, the Taskforce reads the target
(observation only, as its re-entry of an interrupted publication does) and,
when the target names another commit that descends from the candidate's
base, records that once for the verified attempt: workforce event
`publication_target_moved:<sequence>:<attempt>` with the target, the base,
the commit observed and the candidate (`taskforce._observe_moved_target`). A
target at a commit that does not descend from the base, another line of
history under the same name, is not recorded: the candidate keeps waiting.
A recorded candidate is O20 (`outcomes._stale_candidate`), with a refused
publication's permissions: REVISE_UNIT and RETIRE_UNIT, and RETRY_UNIT while
the contract's frozen retry policy allows another attempt; it is no longer a
publication wait (`publication_wait`). The Orchestrator's policy says O20
covers a branch that moved before the publication began. The replaced
candidate stays VERIFIED in the ledger, inert (`taskforce._replaced`).

The scan reads the record (scan-extractor/v20): each publication wait states
it, with whether Git shows the observed commit descending from the base (in
the repository the standing scope names, then the scan's own). A wait ends
at a record that holds (how TARGET), so a decision after it is not one taken
while it waited; a record that does not hold ends nothing and fails
PUBLICATION_WAIT_OUTCOME. One new planted fault.

- Tests: `tests/autobot/test_publication_authority.py` StaleCandidateTests,
  five driven tests (the branch moved on: O20 and nothing published; one
  record, no longer a wait; nobody decides: the unit is given up; a retry
  rebuilds it from the branch as it is and the operator's word publishes the
  rebuilt candidate; a branch on another line: still O19, nothing recorded);
  `verification/scan/test_scan.py` four and the names check. Python 3.8.10:
  test_publication_authority.py and test_publication_wait.py 75 passed (gate
  20261209-autobot-next-069); eleven runtime modules with only the three
  known failures (-064, -069); test_scan.py 295 passed (-064). Against
  c2efb33's own tree the five fail (-067): three because the name they read,
  outcomes.TARGET_MOVED_KIND, does not exist there, and two on behaviour: a
  run whose branch moved stays ACTIVE ('ACTIVE' != 'COMPLETED') and no retry
  binds a second sequence.
- Production: the rebuild launcher
  (`E:\Users\dimas\autobot-proof-snapshots\wo7-rebuild-a\run_rebuild_a.py`,
  bytes kept as run_rebuild_a-r1.py) resumed the objective on ce41a38 with
  [authority] repo_path and workspace set to the proof repository
  (C:\Users\dimas\autobot-selfdeploy-repo, main 0a09af6b), launch
  ln_84bd9d13216d055ed1cef12a7c4ae129
  (`experiment-obj-cand-b42c954667add949-rebuild-20261210T140516Z.json`).
  Its first step recorded the target moved at 14:05:21.025Z (observed
  0a09af6b); fix_runbook was O20, and the Orchestrator decided RETRY_UNIT at
  14:05:22.216Z ("Publication refused because main moved past the commit the
  verified change was based on. Retrying runs the same contract from the
  current state of main"). Binding 1 became SUPERSEDED; the new sequence
  sq_26629b8dac98599f15eca951d4732d10 built candidate
  e64396e8c9a923acb5bd7917560ca90b46ca08cc (tree 0e4d79f8…) on 0a09af6b,
  verified at 14:27:47Z, waiting at O19
  (`closing-rebuild-20261210T140516Z.json`, stable after 93 steps). Nothing
  was published. Its commit was fetched into the live repository's object
  store before the end scan (C36: the scan reads a request's commit there
  only; gate -075).
- Scan: drv-20261210T142813Z-end (scan-extractor/v20): integrity failures 0,
  planted faults 179 of 179; PUBLICATION_WAIT_* 13 PASS and 1 FAIL each (the
  historical D-TF-92 case), A's old wait ending at its record (how TARGET)
  with the retry after it; PUBLICATION_REQUEST 6 PASS; every FAIL and OPEN
  count equals drv-20261210T060239Z-end's.

## C48. A verified candidate could be published or left waiting, but not sent back (recorded 2026-12-10)

The rebuilt runbook fix (C47's first use: sequence
sq_26629b8dac98599f15eca951d4732d10, attempt
at_305fd1d3b23f75a8bc2b8c5e621406fa, candidate e64396e8) was verified while
its new test could not pass on this machine's interpreter: test_cli_help_flags
starts the CLI with python -I, which ignores PYTHONPATH, so under Python
3.8.10 the subprocess cannot import intelligence and prints nothing (five
tests, one failure; gate 20261209-autobot-next-077). The earlier candidate
8eda94e7 used -s and passed. The builder's own finding blamed the
interpreter's version (requires-python >= 3.11). Verification ran the
contract's assertions (a1, a2, role-transform/builder: PASS), and none runs
the tests a change adds. The change's review comes after publication and
reads changed lines, not command output. O19 permits no decision, so the
operator could publish the candidate or leave it waiting, nothing else.
Shown this, the user's word was "Send it back".

Commit f95be7c7b45c68e372b83bac372464cd519e5f42 (parent ce41a38):
`engineer --decline-publication SEQUENCE … --operator-word WORDS
[--decline-reason TEXT]` records the operator's refusal in the plan before
the first step, once per verified attempt (meta
`operator_declined:<sequence>:<attempt>`, with the candidate, the words, the
reason and how they were given). Each named sequence must be VERIFIED, not
replaced or retired, with no permit and no publication begun, and not
declined already; one run either authorizes or declines, and an
authorization of a declined candidate is refused. The Taskforce asks no
permit for a declined candidate, so it is never published. Its unit is O21,
"declined by the operator", which permits REVISE_UNIT and RETIRE_UNIT (the
same instruction again could make the same change, so no RETRY_UNIT); O21 is
a stuck kind and not a publication wait. A revision's instruction carries
the operator's refusals after the Orchestrator's words and the correction
ledger ("## What the operator declined"), and its effect records them. The
Orchestrator's policy names O21.

The scan reads the refusal (scan-extractor/v21): each publication wait
states it. A refusal that holds (it names the waiting attempt, the
candidate's commit and tree and the operator's words, and was made after the
verification and before any permit or publication) ends the wait (how
OPERATOR); one that does not hold fails PUBLICATION_WAIT_OUTCOME; a
publication after a refusal fails PUBLICATION_WAIT_AUTHORITY. Two new
planted faults.

- Tests: `tests/autobot/test_publication_authority.py`
  DeclinedCandidateTests, five (a declined candidate is O21 and never
  published; nobody decides: the unit is given up; a revision carries the
  words and the operator's word publishes the revised candidate; what cannot
  be declined is refused, and an authorization of a declined candidate is
  refused; a candidate with a permit cannot be declined);
  `verification/scan/test_scan.py` two and the names check. Python 3.8.10:
  DeclinedCandidateTests 5 passed (gate -079); twelve runtime modules 506
  passed with only the three known failures, test_scan.py 297 passed (-080).
- Production: the launcher (bytes sha256 d6b00075…) resumed the objective on
  f95be7c with `--decline-publication sq_26629b8dac98599f15eca951d4732d10
  --operator-word "Send it back" --decline-reason "…"` (the reason as stated
  to the user in the message they answered), launch
  ln_4cea0b4151d2c6eca49b58358c84f05a
  (`experiment-obj-cand-b42c954667add949-decline-20261210T151917Z.json`).
  The refusal was recorded at 15:19:18.841Z; fix_runbook was O21; the
  Orchestrator decided REVISE_UNIT at 15:19:22.473Z, restating the six rules
  and adding the operator's correction, and Autobot added the refusal under
  "## What the operator declined"; the effect records the words' and
  reason's digests. Binding 2 became FAILED (e64396e8 stays VERIFIED,
  inert); the new sequence sq_3c7cc8166b35e92452517a875fbb3881 built
  candidate b4525cba9294133a596133d598acd157cf0a55dd (tree c41ca2eb…) on
  0a09af6b. It differs from e64396e8 in one line (-I to -s) and its five
  tests pass under Python 3.8.10 (gate -087). It was verified at
  15:41:27Z and waited at O19 (`closing-decline-20261210T151917Z.json`,
  stable after 87 steps). Nothing was published by that launch. On the
  user's word "Publish it" the launcher resumed the objective with
  `--authorize-publication sq_3c7cc8166b35e92452517a875fbb3881`, launch
  ln_20c76ae775e2f2baa7042ec6d034fbb9
  (`experiment-obj-cand-b42c954667add949-publish-20261210T162324Z.json`):
  authorization oa_de04a8f44e153daa8cff68a5fa469125 (16:23:26.084Z), permit
  pp_fb503dfc854c61cd03dd76bef266c9c8, and the CAS of the proof repository's
  refs/heads/main from 0a09af6b to b4525cba at 16:23:30Z (intent
  in_c602d276be8b91fe68a41871b39169a1, HAPPENED); the sequence was COMPLETED
  at 16:23:37Z and the review of the published change was released. That
  review (review_runbook_fix, sq_72250de2f30d6d3c699a25004c80803b, a Codex
  attempt) judged ACCEPT_WITH_NOTES, but its one finding named no
  observation, so its evidence did not hold at b4525cba
  (REVIEW_EVIDENCE_MISMATCH) and it governs nothing. The Engineer asked for
  another review of the same record at 17:07:52Z (review_runbook_fix_2,
  sq_6d3c3dc561baa9c8b87cad1536f3c74f, attempt
  at_bc078f0b4a7a28a5ca80e47c2aa164b1). It found every rule met, cited
  fourteen observations at b4525cba, reported no findings and judged
  ACCEPT_WITH_NOTES (its notes: it read the tests and did not run them); it
  governs. The objective was COMPLETE at 18:19:15.207Z
  (`closing-publish-20261210T162324Z.json`, stable after 457 steps). The
  live repository's main is unchanged (c13d54cd; gate -094).
- Scan: drv-20261210T154159Z-end (scan-extractor/v21): integrity failures 0,
  planted faults 181 of 181 (the two new ones caught); PUBLICATION_WAIT_* 14
  PASS and 1 FAIL each (the historical D-TF-92 case), the declined
  candidate's wait ending at the refusal (how OPERATOR) with the revision
  after it; PUBLICATION_REQUEST 7 PASS; every FAIL and OPEN count equals
  drv-20261210T142813Z-end's. After the publication,
  drv-20261210T181947Z-end: integrity failures 0, planted faults 181 of
  181; the revised candidate's wait ends at its permit (how PERMIT) and
  passes all five wait checks; PUBLICATION_SETTLED 9,
  PUBLICATION_AUTHORIZATION_BINDING 4, PUBLICATION_AUTHORITY_SOURCE 5 and
  PUBLICATION_PERMIT_DERIVATION 5 PASS (one more each); CHANGE_REVIEW reads
  fix_runbook ACCEPTED under the second review; REVIEW_EVIDENCE_GROUNDING
  and REVIEW_OBLIGATION 7 PASS (both reviews); every FAIL and OPEN count
  equals drv-20261210T154159Z-end's.
