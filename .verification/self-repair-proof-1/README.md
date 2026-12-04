# The first self-repair: rejected three times, then accepted, published and run

Work order 5, sections 8 to 12 and 22. Autobot found a defect in its own
objective admission (D-TF-95), proposed the fix, built it, had it reviewed,
published it under the operator's standing allowance, and restarted into it.

The objective of this package is obj-cand-67febadee8a11794, the fix. The
objective that found the defect is obj-sr-20261203164817. The second
self-repair, which finished what this one left, is in `self-repair-proof` and
`self-deployment-proof`.

The JSON documents were written by `verification/scan/package.py` at
8392b3b and validated and sealed by `validate.py` at the same commit. The
scan is the end scan of the work order's last run; it reads the whole ledger,
this objective included. The `.txt` files are byte copies of the records they
are named for; `published-change-5ba37a7.txt` is `git show` of the published
commit, without its author line. The console of every run is in
`final-proof/driver-console.txt`.

## The launch

- **Launcher:** `launcher-run_self_repair_proof.py.txt` (sha256 `f7db9843…`).
  Its record, `experiment.txt`, was written before the first step.
- **Code:** 0a20d83 (tree db87dd2d), in the clean deployment checkout
  `C:\Users\dimas\autobot-selfdeploy-code`.
- **Sessions' repository, and the only repository a self-fix may be published
  to:** `C:\Users\dimas\autobot-selfdeploy-repo`, whose main was 0a20d83. The
  live repository was not a target.
- **Configuration:** one frozen file, sha256 `0aa2e598…`. `[deployment]
  self_update` is on in that file only; no live configuration was edited.
- **Standing objective:** obj-standing-engineering, authored by the operator
  with its scope (`bca10b2e…`) at 16:48:17.878Z, before the launch. The scope
  allows: `refs/heads/main` of the proof repository; findings of class
  implementation_defect or verification_gap; the Engineer as proposer; a file
  outside the frozen authority surfaces (I-33); three publications per driver
  start; and a review of the exact commit before it is published
  (`review-before-publication/v1`).
- **Launch id:** ln_ec0d678771986ab6f7a5c68496b4b735, typed into the user's
  CODEAPI terminal `Driver` (gate 20261127-roimpl-784).

## What happened

Times are the records' (2026-12-03).

| Time | Step | Record |
|---|---|---|
| 16:48:18.382Z | The launch starts with `self_update` on. | ln_ec0d6787… |
| 16:53:41.486Z | The investigator's finding: a candidate with the same key is linked to the earlier objective without asking whether that objective is complete. | fnd:bb8e735b…, sq_9db51045… |
| 16:53:47.365Z | The Engineer proposes the fix; it is MINTED as this objective, REQUIRED_BY the one that found it, and received under the standing objective. | oc_e55391da…, sr_06c4d749… |
| 16:55:55.830Z | The Delegator plans `fix_recurrence` and `review_fix`. The parent's run waits: AWAITING_REQUIRED_OBJECTIVES. | run_6bb5eec7… |
| 17:29:15.681Z | Build 1 (1df3c84a): reviewed before publication, **REJECT**. | sq_9f78a016… |
| 18:10:52.175Z | Build 2 (09e16afb): **REJECT**. | sq_686d561d… |
| 18:55:19.673Z | Build 3 (78f13096): **REJECT**. | sq_b59f8f34… |
| 19:10:58.652Z | Build 4 frozen (5ba37a77, tree 4827be20). | sq_c61ae119…, at_5e1665ea… |
| 19:33:55.316Z | Its review: EXAMINED, **ACCEPT**. | sq_b9771148…, at_a8ff175e… |
| 19:34:00.551Z | The standing allowance records its grant: the candidate, the review, the receipt, the branch and both commits. | event 1070 |
| 19:34:11.141Z | The permit, one use. | journal 11897 |
| 19:34:11.247Z | `refs/heads/main` moves 0a20d83 → 5ba37a77. The permit's use is consumed. | in_3fbaab08…, HAPPENED |
| 19:34:16.845Z | The fix's run is FULFILLED (`change-review/v1`). | run_6bb5eec7… |
| 19:34:29.018Z | `self_update`: the deployment checkout moves to 5ba37a77. | `self_deployment.json` |
| 19:49:15.169Z | The driver restarts from the new code, after its end scan. | ln_97f9f419… |
| 19:49:16.613Z | `self_update_effective`: the fix's own tests run from the deployed code, "3 passed". | `self_deployment.json` |

Nobody granted a permit by hand. Two of the three publications that driver
start allowed were left.

## The three REJECTs were about real faults

1. 17:29Z: a recurrence got the completed objective's own id, so it was linked
   to it again; and the test seeded an id that production never makes
   (fnd:8aa1a239…, fnd:28fd95f8…).
2. 18:10Z: two unused imports in the test file (fnd:cf181390…).
3. 18:55Z: the test for a complete objective had no earlier promoted
   candidate, so it did not cover the changed filter (fnd:ef64895b…); and an
   unused import and a helper nothing calls (fnd:c2402ad7…). That reviewer
   could not run the tests and said so (fnd:fbc269f5…).

After each one the Delegator revised the unit, and the next build was read by
a new review. `REVIEW_BEFORE_PUBLICATION` (D-TF-101) holds for all four: each
review read the exact commit before anything was published, and the rejected
commits never reached the branch. The four builds and the four reviews are
`build-1-result.txt` to `review-4-result.txt`.

## What this run did not reach

The fix's six rules were stated as design constraints, on a route whose
planner and sessions are not shown constraints. No builder and no reviewer of
this objective saw them (C21). The published change makes a recurrence visible
under a new id. It keeps no record of it, and it also makes a new objective
for evidence the completed objective had already answered. The second
self-repair's investigator found both (fnd:59456e03…, fnd:54dde3d3…), and the
second fix corrects them.

So this package proves the loop (found, proposed, received, built, reviewed,
published, deployed, effective) and that a review stops a wrong change. It
does not prove D-TF-95 fixed. The rule that such a candidate is refused unless
the Engineer realizes it is D-TF-108, made after this run.

## What the scan reads

Scan drv-20261204T015353Z-end, generation
`gen:sha256:884f452c58fa36818aa016d2dd63c87ffab81e38855b70cae0c3ba4704f7caa9`
(`scan-summary-drv-20261204T015353Z-end.txt`): lease-absent freeze, journal
head 12464, pair guard STABLE; CONTINUITY, JOURNAL_CHAIN, ORPHAN_SEQUENCE and
SNAPSHOT_FREEZE PASS; 0 integrity failures; 143 of 143 planted faults caught
over 68 check kinds; 25 objectives, 135 sequences, 125 sessions. The run's own
end scans are beside it (`…T193430Z-end`, `…T194934Z-end`).

- **D-TF-95:** see `recurrence-proof`.
- **D-TF-96 and D-TF-97: PASS.** STANDING_RECEIPT, SELF_UPDATE_PUBLICATION,
  SELF_UPDATE_DEPLOYMENT and SELF_UPDATE_EFFECTIVE read this fix's receipt,
  grant, deployment and effect PASS.
- **D-TF-100 and D-TF-101: PASS.** CHANGE_REVIEW governs the run by its newest
  review; SELF_UPDATE_REVIEWED ties the grant to that review.
- **D-TF-73: FAIL, and one of its items is here:** line 12 of the third
  build's result names its review (at_64c84dd2…). Its reviewer judged the
  commit itself.
- `self_deployment.json` has, per standing grant, the whole chain of
  authority: the scope and who recorded it, the launch in force, the receipt,
  the review, the grant, the permit, the effect, the journal's entries and the
  acceptance. `validate.py` derives each again.

## Regression

`regression-series-8392b3b.log` (gate 20261127-roimpl-886): 34 failed
(`known-failures-34.txt` by name), 1,946 passed, in 1,039.77 s, CPython
3.8.10, at 8392b3b (tree 6a10f920), the code of the work order's last run.

## How it was produced

```
python verification/scan/package.py --scan <scans>/drv-20261204T015353Z-end \
    --objective obj-cand-67febadee8a11794 --repo C:/Users/dimas/swarm-coordinator \
    --out .verification/self-repair-proof-1 \
    --regression-log regression-series-8392b3b.log=<log> \
    --regression-gate <gate 20261127-roimpl-886> \
    --known-failures .verification/o18-proof/known-failures-34.txt
python verification/scan/validate.py --package .verification/self-repair-proof-1 \
    --scan <scans>/drv-20261204T015353Z-end --repo C:/Users/dimas/swarm-coordinator
```

The gates: the proof checkout -782, the launch -784, the wait -785, the
terminal -786, -792, -795, -810, -815, -816 and -818, the commit read -821,
the merge of the published commit -822, the package -890, the copies -891 and
-893, the validation -894.

The validation and seal ran after this README was written, so the manifest
covers it.

Checked from Git:

```
git archive <commit> .verification | tar -x -C <tmp>
python verification/scan/validate.py --check-sealed <tmp>/.verification/self-repair-proof-1
```
