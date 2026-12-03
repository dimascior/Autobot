# The Engineer's design loop, accepted by review

Work order 5, section 7: the production proof of Engineer semantic completion
(D-TF-94), with the completion guard's correction (D-TF-98) and each session's
own gate ids (D-TF-99) in effect. The objective is obj-eng-20261203123216, the
second run of the proof. The first run (obj-eng-20261203081704) is in
`.verification/objective-relation-proof`; it ended in a bounded REJECT, and
C12 says why it was run again.

The JSON documents were written by `verification/scan/package.py` at 433aa1b,
and validated and sealed by `validate.py` at the same commit. The scan is the
run's own end scan, made by f8abc6c. The `.txt` files are byte copies of the
records they are named for. The console is the terminal's buffer, saved as
UTF-8; it begins with earlier launches.

## The launch

- **Launcher:** `launcher-run_engineering_review_proof_2.py.txt` (sha256
  `37098d02…`). Its record, `experiment.txt`, was written before the first
  step.
- **Code:** f8abc6c (tree f963478b), in the clean worktree
  `C:\Users\dimas\autobot-o19-run` (`run-worktree-checkout.txt`).
- **Sessions' repository:** `C:\Users\dimas\autobot-selfdeploy-repo`, whose
  main was f8abc6c. The first run's sessions read the live repository's main,
  which does not hold the code the objective asks about (C12).
- **Configuration:** one frozen file, sha256 `9583ca06…`: the live root's
  configuration, f8abc6c's Luna route text, the sessions' repository, and
  Codex's trust for it on the route. `preflight.txt` shows two Luna probes
  received that text and used ids of their own.
- **Objective:** `objective-2.md.txt`, declared ENGINEER_ELEVATED with three
  design constraints: a runbook section in two passes, each reviewed against
  a four-item checklist and one judging rule.
- **Launch id:** ln_102e501c70b1da350ed02661bbb69275, typed into the user's
  CODEAPI terminal `Driver` (gate 20261127-roimpl-755).

## What happened

Times are the records' (2026-12-03).

| Time | Step | Record |
|---|---|---|
| 12:32:17.245Z | The Coordinator routes the objective from its declaration. Cycle 102: the Engineer opens the project and plans draft-v1 and review-v1. | pj_b1a957ae…, run_4222e383… |
| 12:58:05Z | draft-v1 accepted | sq_41779887… |
| 12:58:10.835Z | Cycle 105: from draft-v1's finding the Engineer proposes one objective candidate; it is LINKED (see below). | oc_e2781e7b… |
| 13:29:05Z | review-v1: EXAMINED, **ACCEPT_WITH_NOTES**, one finding | sq_16e909b4… |
| 13:29:09.677Z | Cycle 108: the Engineer takes the finding as its stimulus and plans draft-v2 and review-v2. | fnd:967c6836… |
| 13:59:01Z | draft-v2 accepted; it states the step review-v1 asked for | sq_3ee43834… |
| 14:22:13Z | review-v2: EXAMINED, **REJECT**, one finding | sq_c0f14515… |
| 14:22:17.358Z | Cycle 114: the Engineer plans draft-v3 and review-v3 from that finding. | fnd:cc8c825f… |
| 14:39:53Z | draft-v3 accepted, with a finding that review-v2 was mistaken | sq_d43a6bda…, fnd:caf1768b… |
| 15:10:00Z | review-v3: EXAMINED, **ACCEPT_WITH_NOTES**, one finding | sq_8c4a45a4… |
| 15:10:05.193Z | Cycle 120: **PROJECT_COMPLETE** (prop:1dd48347…). The run is COMPLETED, the objective COMPLETE, the fulfillment FULFILLED under `engineering-review/v1`. | `fulfillment_status.json` |

Every unit was assessed READY before it ran. All six sessions were staffed
from the two established Luna seats (investigator and reviewer), and each
assignment settled VERIFIED_ACCEPTED. Six of eight contracts and six of
twelve attempts were used. No permit was granted by anyone.

## The REJECT was a mistake, and the record says so

review-v2's one reason was that draft-v2's item (d) cites
`src/intelligence/sequencer.py`. The bytes it was given
(`draft-v2-result.txt`, sha256 f1abd910…) name `src/autobot/sequencer.py`
eight times and the other path never. The next session found this and
reported it. C17 has the details.

So this package proves the loop and the rule, REJECT, revision, ACCEPT,
FULFILLED, on real records. It does not prove that the REJECT was right. The
correction review-v1 asked for was real, and draft-v2 made it. The first run
had two examined REJECTs with corrections that were real (C12).

## What the scan reads

Scan drv-20261203T151036Z-end, generation
`gen:sha256:f299e2bebbf42c2e5bed905171aba51ad32b76fd7e99563721a6292e155531c6`
(`scan-summary-drv-20261203T151036Z-end.txt`): lease-absent freeze, journal
head 11459, pair guard STABLE; CONTINUITY, JOURNAL_CHAIN, ORPHAN_SEQUENCE and
SNAPSHOT_FREEZE PASS; 0 integrity failures; 99 of 99 planted faults caught
over 56 check kinds; 15 objectives, 115 sequences, 107 sessions.

- **D-TF-94: mechanism, fix and proof PASS.** ENGINEERING_REVIEW_CURRENT and
  ENGINEERING_FULFILLMENT: before FAIL (the realization proof's objective),
  after PASS (2: this run, FULFILLED, and the first run,
  COMPLETED_WITH_REJECTED_WORK). `engineering_review.json` has this run's
  three designs, the review that governs each, and that the runtime's record
  and the verifier's derivation agree.
- **D-TF-98: PASS.** Nothing here was held open by a replaced draft.
- **D-TF-99: PASS.** OWN_GATE_IDS: before FAIL, after PASS (6, this run's
  sessions).
- **D-TF-84 to D-TF-88 and D-TF-90: PASS.**
- **D-TF-77: FAIL, unchanged.** ROUTE_IDENTITY's three failures are older
  sessions whose ids collided with an earlier reviewer's (C12). This run's
  six pass.
- **D-TF-96 and D-TF-97: OPEN.** No self-update had run.

## The linked candidate

The Engineer proposed the same candidate as the first run, word for word,
from a finding admitted after the first candidate's objective
(obj-cand-c237ab4d7da6e644) had completed. The admission LINKED it to that
COMPLETE objective (or_52947d17…, DISCOVERED_BY), so nothing new was made
visible. OBJECTIVE_RECURRENCE reads FAIL (1). This is the production evidence
of the recurrence defect (D-TF-95) before its fix, which the self-repair
proof makes; it is not a claim of this package.

## Regression

`regression-series-29bf6db.log` (gate 20261127-roimpl-751): 34 failed
(`known-failures-34.txt` by name), 1,842 passed, in 956.73 s, CPython 3.8.10,
at 29bf6db. The run's code, f8abc6c, changes only `verification/scan` and
`.verification` from there.

## How it was produced

```
python verification/scan/package.py --scan <scans>/drv-20261203T151036Z-end \
    --objective obj-eng-20261203123216 --repo C:/Users/dimas/swarm-coordinator \
    --out .verification/engineering-review-proof \
    --regression-log regression-series-29bf6db.log=<log> \
    --regression-gate <gate 20261127-roimpl-751> \
    --known-failures .verification/o18-proof/known-failures-34.txt
python verification/scan/validate.py --package .verification/engineering-review-proof \
    --scan <scans>/drv-20261203T151036Z-end --repo C:/Users/dimas/swarm-coordinator
```

The gates: the launch -755, the waits -756 and -761, the terminal -759 and
-764, the package -767, the copies -765.

The validation and seal ran after this README was written, so the manifest
covers it.

Checked from Git:

```
git archive <commit> .verification | tar -x -C <tmp>
python verification/scan/validate.py --check-sealed <tmp>/.verification/engineering-review-proof
```
