# The D-TF-83 production proof: a read recorded before its answer

The production mail proof (`.verification/mail-proof`) found a defect. A
session's read of a message it answered was never recorded: the Taskforce
collected the session's answer while the session ran, and the answer
disposed of the message before any read was taken. 8d3a6b9 fixed the
runtime. cb955f2 taught the scan to see the defect and wrote requirement
D-TF-83.

This package is the fix's production proof. The same workload,
`prompts/mail_proof.md`, ran again on cb955f2 as objective
`obj-eng-20261202045442`.

The JSON documents here were written by `verification/scan/package.py` at
cb955f2 and validated and sealed by `validate.py` at the same commit. None
was written by hand. The `.txt` files are byte copies of the records they
are named for, except the two driver-console files (see below). They are
`.txt` so that no tool takes them for package documents.

## The run

Run `run_f9716e68b31a8ac1c16d70c856c82476` ran on the run worktree
`C:\Users\dimas\autobot-mail-run-2`, detached at cb955f2 (tree 3af4c392),
with CPython 3.8.10. Its configuration was the first proof's:
- `effective-config-07c14cb582153d18.json` (sha256 `07c14cb5…ee18`);
- the Luna route text `sha256:b736b161…` (16,142 characters);
- `[mail]` on, with notices in effect for 3 h.

The wall bound was 4 h. The record is `launch-mail-proof-2-experiment.txt`
and the launcher is `launcher-run_mail_proof.py.txt`.

The run was typed into the user's CODEAPI terminal `tmwzqi8gh1` (gate
20261127-roimpl-491) and ran to its end without a resume:
- **04:54:42Z** the experiment was recorded: launch `ln_fb0927aa…`,
  environment CONSISTENT.
- **04:54:44Z** the Delegator planned readme_facts, then runbook_sections
  taking its result, then review_runbook_sections.
- **04:57:27Z, readme_facts's question:**
  - its QUESTION `mm_d728c1ef…` was collected from its outbox;
  - the Engineer read it and forwarded it;
  - the Delegator read the forward and sent the run-scope NOTICE
    `mn_361e62b9…`. It did not answer the forward in that cycle.
- **05:09:51Z** readme_facts was accepted. At 05:09:55Z the Delegator's
  first answer to the forward was refused: "the session has finished".
- **05:10:15Z** runbook_sections launched with the notice's copy
  `mm_f6ff25c3…` in its inbox.
- **05:12:19.652Z** the session's read of that copy was recorded from its
  running transcript. Then its ANSWER was collected.
- **Three reviews rejected runbook_sections** (05:54Z, 06:59Z, 07:45Z):
  - two revisions spent the repairs budget, and each revision was given
    the notice and answered it;
  - a third revision was refused (07:45:43Z);
  - the Delegator renewed the notice and asked for a new review,
    `review_runbook_sections_2`, with a narrower instruction.
- **07:49:48Z** that review's session started. The gate refused every
  command it tried (see D-TF-77 below), and it ended NOT_EXAMINED at
  07:57:22Z.
- **The retirements:** the Delegator retired the new review. A retry of
  runbook_sections was refused for the budget (08:01:09Z), and the Delegator
  retired runbook_sections (08:04:09Z).
- **08:04:09.678Z** the objective was COMPLETE, with fulfillment
  LIMIT_EXHAUSTED. The runtime recorded that, and the package derives the
  same (`fulfillment_status.json`).
- **08:05:58Z** the driver was stable after 703 steps (661 waits) and
  wrote its closing record. The end scan finished at 08:11:37Z, runner
  exit 0.

The budget used was contracts 8 of 8, attempts 8 of 12 and repairs 2 of 2.
The driver's DEADLINE signals reached the Delegator at 50% and 75% of the
wall bound (06:54:58Z, 07:54:54Z).

The closing record is not copied here:
- `closing-20261202T045442Z.json`, sha256 `4446813a…195e`, in
  `E:\Users\dimas\autobot-proof-snapshots\mail-proof-2`.

The times above are the records'. Each driver step stamps its decisions
with the step's start time. The console shows the model's decisions
landing later in the same step, up to three minutes later.

Two copies of the driver's console are here. Neither is a byte copy of a
record:
- **`driver-console-full.txt`** is the whole console, from the launch
  command to the final prompt:
  - the user copied it from the terminal and pasted it into the Claude
    session after this package was first sealed;
  - it was saved from that session's transcript byte for byte (gate
    -507);
  - the paste holds two overlapping copies, and the second starts again
    at driver step #58 (line 245), after a blank line;
  - lines are wrapped at the terminal's width;
  - its end summary lacks the lines from JOURNAL_CHAIN to D-TF-74, which
    `scan-summary-drv-20261202T080558Z-end.txt` holds;
  - where it can be compared with the records it agrees: each decision the
    records stamp with a step's start time appears in that step.
- **`driver-console-tail.txt`** is the terminal's buffer as the CODEAPI
  read returned it (gate -498), saved as UTF-8 with its colour codes. The
  read kept only the end of the run, from 07:49Z (driver steps 668 to
  703), and the end scan's summary.

The full console also shows two refusals that the timeline above does not
name:
- **COMPLETE_RUN, three times.** The Delegator tried to complete the run
  while a revision of runbook_sections was still executing (steps #237,
  #281 and #343, 05:55Z to 06:23Z). The runtime refused each one: "node
  … is EXECUTING".
- **One more review (step #699).** After retiring
  review_runbook_sections_2, the Delegator asked for another review. The
  budget projection refused it, since no contracts remained.

## The generation

- **Scan `mail-prod-3`**,
  `gen:sha256:49cea562555b73c18198814880e650e0e65859dfee5aea030f9b272e92052e04`.
  It read the run's end-scan copies again (`--from-snapshot`) with the
  series checkout's own tools and requirement set at cb955f2:
  - 0 integrity failures;
  - 52 of 52 planted faults caught, over 38 check kinds;
  - D-TF-83: mechanism, fix and proof PASS;
  - D-TF-74 to D-TF-76, D-TF-78 to D-TF-80 and D-TF-82: all PASS;
  - D-TF-77: mechanism and proof PASS, fix FAIL, for one session (below);
  - D-TF-81: mechanism and proof PASS, fix OPEN, since no environment halt
    in these runs gives a diagnosis to read.

  Its summary is `scan-summary-mail-prod-3.txt`.
- **The run's own end scan**, `drv-20261202T080558Z-end`
  (`gen:sha256:91365773…9775`), was made by the same tools at cb955f2, in
  the run worktree. Every count and every requirement reading matches
  mail-prod-3's (`scan-summary-drv-20261202T080558Z-end.txt`).
- **The package** was made by package.py at cb955f2:
  - the independent validation is PASS on all ten checks: ENVELOPE,
    LOCATORS, CAS, D-TF-71, D-TF-72, D-TF-73, C8, CLOSURE, REGRESSION and
    D-TF-82;
  - 12 of 12 planted faults were caught, all four mail faults among them;
  - six faults had nothing to plant in (`adversarial_matrix.json`): no
    partial coverage, no failing citation line, no O17 retirement (two
    faults), no absent finding and no review-7 finding.

  validate.py has no check of its own named D-TF-83. Its D-TF-82 check
  derives each message's lifecycle again from the copy's `mail_events`, in
  event order. It also compares each message's checks, MAIL_ANSWER_READ
  among them, with the scan's verdicts.

## D-TF-83: shown

Every message a session answered in this run was recorded read before the
answer disposed of it. MAIL_ANSWER_READ reads:
- **3 PASS after the era** (8d3a6b9's time, 2026-12-02T04:18:17Z);
- **4 FAIL before it:** the first proof's answered copies, the defect as
  it was;
- 43 NOT_APPLICABLE.

The three answered copies are the notice's copies to runbook_sections and
its two revisions:
- **`mm_f6ff25c3…`** (`at_ffe8a274…`):
  - delivered at launch, 05:10:15.486Z;
  - OBSERVED_READ at 05:12:19.652Z, observed LIVE in the transcript's
    first 154,511 bytes (`sha256:2efa11e5…`). RESPONDED carries the same
    step's time, and the read's event comes first;
  - the admitted transcript (`sha256:9d3f6472…`) begins with those bytes;
  - then RESPONDED with `mm_116213b5…`, which the Delegator acknowledged.
- **`mm_4e763edf…`** (`at_2fdf2c10…`, launched 05:55:29Z): read, then
  answered, twice (`mm_d594d672…`, `mm_883a0dc5…`).
- **`mm_32c65fd5…`** (`at_a0e9455b…`, launched 07:01:05Z): read, then
  answered (`mm_1e57a856…`).

MAIL_READ is PASS for the 15 messages read since the era. A read taken from
a transcript now names the bytes it was read in, and the scan checks that
the session's admitted transcript begins with them. The 13 messages read
before the era are PASS too.

The direction the first proof left OPEN is now shown:
- **Delegator to a later session, and back: shown** (`mail.json`,
  `delegator_to_later_session`, nothing missing);
- notice `mn_361e62b9…`, copy `mm_f6ff25c3…` at launch (delivery
  `md_f7da3be3…`), the session's read, its answer collected, and the
  Delegator's acknowledgement.

## What else the documents show

- **Session to Engineer to Delegator, and back: not shown.**
  - At 04:57:27Z, the question `mm_d728c1ef…` was collected and read by the
    Engineer. It was forwarded as `mm_d1830e93…` (forward `mf_b6c02dc8…`)
    with its provenance, and the Delegator read the forward.
  - The Delegator did not answer then. Its first answer came at 05:09:55Z,
    after readme_facts had finished, and the router refused it.
  - The forward stayed outstanding, so the Delegator answered it again in
    later cycles. In all it answered 17 times, every answer refused ("the
    session has finished"), the last at 08:04:09Z. The forward expired at
    the run's end.
  - `mail.json`'s verdict is therefore OPEN, with "the answer delivered to
    the session" missing.
  - In the first proof, the Delegator answered in the cycle the forward
    arrived, and the answer reached the session.
- **No mail check fails** (`mail.json` lists none failing):
  - the objective has 33 messages: 1 QUESTION, 1 FORWARD, 21 ANSWER (17 of
    them the refused answers), 8 NOTICE copies and 2 DEADLINE signals;
  - there were 8 deliveries, 5 outbox files collected and 15 reads
    observed;
  - the notice reached every session launched while it was in effect.
- **D-TF-77: FAIL, for one session.** ROUTE_INSTRUCTIONS is PASS for all 20
  sessions since the era, and ROUTE_IDENTITY for 19. The FAIL is
  `at_0b6b7ed2…` (review_runbook_sections_2):
  - its route text was configured, assigned and delivered as one text;
  - but none of its governed commands was admitted: 7 decisions, all
    refused.
  - Its transcript and the gate's evidence show why. It named its gates
    `20261202-reviewer-001` to `-009`, ids that an earlier reviewer of this
    run (`at_0019e7a1…`, 06:33Z to 06:41Z) had already used. So each one
    failed "correlation_id already used".
  - The refusal named only the first gate whose hash matched: a stale gate
    of the first proof for the same command (`20261201-review-001`, another
    worktree, expired). So the session was never told its own gate's fault.
  - The Engineer diagnosed the refusals as a governance problem outside
    the organization (EXTERNAL), and the Delegator retired the review on
    that. Its rationale says "the gate policy that blocks all bash commands
    for RESEARCH review sessions on the codex provider is outside what the
    organization may change". No such policy exists; the refusals were the
    id collision (items 2 and 3 below).
- **D-TF-80:** LAUNCH_IDENTITY is PASS for all four launches since the era,
  this one included.
- **D-TF-75 and D-TF-79:** fulfillment is recorded (LIMIT_EXHAUSTED, the
  runtime's and the package's agree), and END_STATE_CONVERGED is PASS.
- **D-TF-71:** PASS (`terminal_usage.json`).
- **D-TF-72: FAIL** for both revisions. Their stagings recorded no parts,
  and their worktrees are no longer on disk (`revision_inputs.json`).
- **D-TF-73:** PASS for this objective (`citation_visibility.json`).
- The scan's rows D-TF-69, D-TF-70, D-TF-72 and D-TF-73 stay "fix FAIL", as
  in every package since B23.

## What this run found

None of these is fixed here:
1. **A refused answer leaves the message it answers outstanding.** The
   router refuses a reply to a session that has finished, but the
   Delegator's forward stays open. So the Delegator answers it again in
   later cycles (17 answers in all here) until the run ends.
2. **A Luna session's gate id can collide with another session's.** The
   hook then reports a different gate's faults: the first candidate whose
   hash matches, not the session's own gate.
3. **The Engineer could not see why the gate refused.**
   - At step #699 (07:58:42Z in the console) it diagnosed the review's
     refusals: "diagnosed governance on review_runbook_sections_2 ->
     EXTERNAL".
   - A governance problem shows the Engineer only the gate's counts and
     codes: "7 refused, 0 admitted (GATE_REJECTED x7)"
     (`intelligence.facts.commands_words`). With them come the gate's
     shells and the session's tool counts (`intelligence.problems`), but
     never the refusals' text, so the id collision of item 2 was hidden
     from it.
   - The Delegator retired the review on that diagnosis, for a policy that
     does not exist.

## Regression

The series head cb955f2 (tree 3af4c392), CPython 3.8.10, gate
20261127-roimpl-486: 34 failed, 1670 passed, in 736.82 s.

`regression-series-cb955f2.log` is the log; `known-failures-34.txt` is the
known list. The 34 failures are that list:
- the known 31;
- three dashboard tests that main's own dashboard change fails on main
  alone.

## How it was produced

```
python verification/scan/extract.py --repo C:/Users/dimas/swarm-coordinator \
    --scan <scans>/mail-prod-3 \
    --from-snapshot <scans>/drv-20261202T080558Z-end/snapshots \
    --gate-root C:/Users/dimas/Desktop/MythosJustAFable/.command-gate
python verification/scan/verify.py --scan <scans>/mail-prod-3 \
    --repo C:/Users/dimas/swarm-coordinator \
    --previous <scans>/drv-20261202T080558Z-end --matrix --run-tests
python verification/scan/package.py --scan <scans>/mail-prod-3 \
    --objective obj-eng-20261202045442 --repo C:/Users/dimas/swarm-coordinator \
    --out .verification/mail-proof-2 \
    --regression-log regression-series-cb955f2.log=<log> \
    --regression-gate <gate 20261127-roimpl-486> \
    --known-failures known-failures-34.txt
python verification/scan/validate.py --package .verification/mail-proof-2 \
    --scan <scans>/mail-prod-3 --repo C:/Users/dimas/swarm-coordinator
```

The gates were:
- the scan, 20261127-roimpl-496;
- the package, -497;
- the console read, -498;
- the copies beside it, -499;
- a first validation, -501;
- the first seal, -502, committed as 1d23e4c;
- the user's full console, saved from the session's transcript, -507.

The final validation and seal ran after this README was written, so the
manifest covers it.

Checked from Git:

```
git archive <commit> .verification/mail-proof-2 | tar -x -C <tmp>
python verification/scan/validate.py --check-sealed <tmp>/.verification/mail-proof-2
```
