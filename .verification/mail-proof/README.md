# The production mail proof: role mail in both directions

Phase 16 of the work order of 2026-12-01 (the second). The objective
`obj-eng-20261201223452` was a small read-only workload,
`prompts/mail_proof.md` at 9dcb2b6, built to move mail through the
organization in two ways:
- **Session to Engineer to Delegator, and back:** a session asks the
  Engineer a question, and the Engineer forwards it to the Delegator, who
  answers the session.
- **Delegator to a later session, and back:** the Delegator sends a
  notice to the run; a session launched later is given it, reads it and
  answers it, and the Delegator acknowledges the answer.

The JSON documents here were written by `verification/scan/package.py` at
020ddf0 and validated and sealed by `validate.py` at the same commit. None
was written by hand. The `.txt` files are byte copies of the records they
are named for; they are `.txt` so that no tool takes them for package
documents.

## The run

Run `run_b3ebb0ecd0a9e9dcb95a4b2a40b241d3`, on the run worktree at 9dcb2b6,
with CPython 3.8.10. The effective configuration was
`effective-config-07c14cb582153d18.json`
(sha256 `07c14cb5…ee18`): the live root's configuration, plus the Luna
route text with its YOUR MAIL section (`sha256:b736b161…`, 16,142
characters), plus `[mail]` on with notices in effect for 3 h. The record
is `launch-mail-proof-experiment.txt` and the launcher is
`launcher-run_mail_proof.py.txt`.

- **Launch 1, 2026-12-01T22:34:52Z.** Claude launched it as a background
  process of its own session. The user then ruled that drivers are
  launched through their CODEAPI terminal. The launcher removed that
  session's `CLAUDE*` and `ANTHROPIC_*` variables by name; the record
  lists them. Its trace is `driver-log-launch-1.txt`:
  - 22:35:39 the Delegator planned readme_facts, then runbook_sections
    taking its result, then review_both.
  - 22:37:37 readme_facts's QUESTION was collected from its outbox.
  - 22:37:45 the Engineer FORWARDed the question.
  - 22:37:57 the Delegator answered it in reply to the forward and sent a
    run-scope NOTICE.
  - 22:49:03 readme_facts was accepted. runbook_sections launched with
    the notice in its inbox.
  - 22:51:41 its ANSWER to the notice was collected.
  - 22:51:52 the Delegator acknowledged the answer.
  - The review rejected runbook_sections three times (23:29, 00:28,
    01:19). Two revisions spent the repairs budget (2 of 2), and the third
    was refused. The Delegator then asked for a new review of the second
    revision.
  - 01:34:52Z the wall bound was reached, with that review in flight. The
    end scan is `scan-summary-drv-20261202T013458Z-end.txt`.
- **The resume, about 01:43Z.** It was typed into the user's CODEAPI
  terminal `tmwzqi8gh1` (gate 20261127-roimpl-467, read back by -468):
  - the review accepted with notes (ACCEPT_WITH_NOTES, one low finding);
  - the Delegator completed the run;
  - the objective was COMPLETE at 01:43:47.609Z, with fulfillment
    FULFILLED, as the runtime recorded it and the package derives it
    (`fulfillment_status.json`).

  The end scan is `scan-summary-drv-20261202T014410Z-end.txt`.

The budget used was contracts 8 of 8, attempts 8 of 12 and repairs 2 of
2. The two closing records are not copied here:
- `closing-20261201T223452Z.json`, sha256 `80426a5d…6f88`;
- `closing-20261202T014341Z.json`, sha256 `103974d3…465e`.

Both are in `E:\Users\dimas\autobot-proof-snapshots\mail-proof`.

## The generation

- **Scan `mail-prod-1`**, `gen:sha256:bfa74581fb34af78ff746bd931af76ae79c50a8e6f35456100f17209f1ca6ab1`.
  The run's final end scan's frozen copies were read again
  (`--from-snapshot`) by the series tools at b957248. Their requirement
  set holds D-TF-82's corrected row (c69403c).
  - 0 integrity failures;
  - 50 of 50 planted faults caught, over 37 check kinds;
  - D-TF-74 to D-TF-80 and D-TF-82: mechanism, fix and proof all PASS;
  - D-TF-81: mechanism and proof PASS, fix OPEN, since no environment
    halt in these runs gives a diagnosis to read.

  Its summary is `scan-summary-mail-prod-1.txt`.
- **The run's own end scan**, `drv-20261202T014410Z-end`
  (`gen:sha256:2236ddf0…d96d`, tools at 9dcb2b6). It reads the same, but
  with D-TF-82 mechanism FAIL. The row then took all of `src/autobot/` as
  frozen, and cf01fdf changed the transport adapter
  `src/autobot/autoswarm_transport.py`. That adapter is no frozen
  authority surface under I-33, and c69403c names I-33's surfaces in the
  row.
- **The package** was made by package.py at 020ddf0. The independent
  validation is PASS on all ten checks (ENVELOPE, LOCATORS, CAS, D-TF-71,
  D-TF-72, D-TF-73, C8, CLOSURE, REGRESSION, D-TF-82). 14 of 14 planted
  faults were caught, all four mail faults among them. Four had nothing to
  plant in: no partial coverage, no O17 retirement (two faults), and no
  absent finding (`adversarial_matrix.json`).

## What the documents show

- **Session to Engineer to Delegator, and back: shown** (`mail.json`):
  - question `mm_c1ff4414…`, collected from readme_facts's outbox, read
    by the Engineer;
  - forward `mf_639e7b8d…`, as message `mm_467dfb44…`, with the
    original's provenance, read by the Delegator;
  - reply `mm_8e2701fb…`, delivered into readme_facts's inbox and read
    there, as its transcript shows.
- **Delegator to a later session, and back: shown except one step.**
  Notice `mn_93f74a2a…` was copied as `mm_47d3a41f…` to runbook_sections
  at its launch (delivery `md_14ce978a…`, its bytes recorded). The answer
  `mm_769dd7df…` was collected from that session's outbox and
  acknowledged by the Delegator. The step not recorded is the session's
  read: see the next section. `mail.json`'s verdict is therefore OPEN.
- **Every mail check passes.** The objective has 17 messages: 1
  QUESTION, 1 FORWARD, 5 ANSWER, 8 NOTICE copies and 2 DEADLINE signals.
  There were 9 deliveries, 5 outbox files collected and 13 reads
  observed.
  - MAIL_CHAIN, BINDING, POLICY and LIFECYCLE are PASS for all 17;
    MAIL_NOTICE for 9; MAIL_READ and REPLY for 13; MAIL_FORWARD for 2.
  - The notice reached every session launched while it was in effect.
  - At the first launch's timeout the closing report listed the open
    mail (ANSWER x1, NOTICE x4). At completion all 17 were CLOSED.
- **The driver's DEADLINE signals** (PROP-33, DEC-44) reached the
  Delegator's mailbox at the 50% and 75% marks of the wall bound.
- **D-TF-77:** all 12 sessions since the era read ROUTE_INSTRUCTIONS and
  ROUTE_IDENTITY PASS. The mail-bearing route text was configured,
  assigned and delivered as one text.
- **D-TF-80:** LAUNCH_IDENTITY is PASS for both launches of this
  objective.
- **D-TF-75 and D-TF-79:** fulfillment recorded, and END_STATE_CONVERGED
  PASS.
- **D-TF-71:** PASS for all eight sessions (`terminal_usage.json`).
- **D-TF-72: FAIL for the last revision** (`at_58ebd762…`). Its staging
  recorded no parts and its worktree is no longer on disk, so its staged
  previous result cannot be rebuilt (`revision_inputs.json`).
- **D-TF-73: FAIL.** Seven citation lines of the last revision name what
  its reviewer was not given (`citation_visibility.json`). The scan's
  rows D-TF-69, D-TF-70, D-TF-72 and D-TF-73 stay "fix FAIL", as in
  every package since B23.

## The defect this proof found

A session's read of a message it answers is never recorded. The runtime
records OBSERVED_READ only for a message still DELIVERED when the
session's transcript is read, which happens when its result is collected.
But the Taskforce collects a session's outbox while the session runs, so
its answer moves the message on to RESPONDED first. `mm_47d3a41f…`'s
lifecycle is CREATED, ADMITTED, STAGED, DELIVERED, RESPONDED, CLOSED.

The read did happen. runbook_sections's transcript
(`sha256:56820c213bd1f31311b9ecb30941542bf1ea793fb737f9e698f0707658d4ab7e`,
line 38) holds the copy as the session printed it, with its id and its
whole body. Nothing in the package or the scan
claims a read that was not recorded:
- MAIL_READ is NOT_APPLICABLE for that copy;
- the package's direction is OPEN, not PASS.

The fix belongs to the runtime (`mail.Router.observe_session_reads`, the
Taskforce's collection) and needs a production run of its own to show.
It is named in the series' report as a follow-up.

## Regression

The series head 700c090 (tree f6a4d888), CPython 3.8.10, gate
20261127-roimpl-464: 34 failed, 1665 passed, in 822.32 s.

`regression-series-700c090.log` is the log; `known-failures-34.txt` is
the known list. The 34 failures are that list:
- the known 31;
- three dashboard tests that main's own dashboard change fails on main
  alone.

Commits after 700c090 change only `verification/scan` and
`.verification`.

## How it was produced

```
python verification/scan/extract.py --repo C:/Users/dimas/swarm-coordinator \
    --scan <scans>/mail-prod-1 \
    --from-snapshot <scans>/drv-20261202T014410Z-end/snapshots
python verification/scan/verify.py --scan <scans>/mail-prod-1 \
    --repo C:/Users/dimas/swarm-coordinator \
    --previous <scans>/drv-20261202T014410Z-end --matrix --run-tests
python verification/scan/package.py --scan <scans>/mail-prod-1 \
    --objective obj-eng-20261201223452 --repo C:/Users/dimas/swarm-coordinator \
    --out .verification/mail-proof \
    --regression-log regression-series-700c090.log=<log> \
    --regression-gate <gate 20261127-roimpl-464> \
    --known-failures known-failures-34.txt
python verification/scan/validate.py --package .verification/mail-proof \
    --scan <scans>/mail-prod-1 --repo C:/Users/dimas/swarm-coordinator
```

The scan ran with gate 20261127-roimpl-472, the package with -475, and
the copies beside it with -476. The final validation and seal ran after
this README was written, so the manifest covers it.

Checked from Git:

```
git archive <commit> .verification/mail-proof | tar -x -C <tmp>
python verification/scan/validate.py --check-sealed <tmp>/.verification/mail-proof
```
