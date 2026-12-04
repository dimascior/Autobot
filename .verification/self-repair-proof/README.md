# The second self-repair: Autobot finds what its first fix left

Work order 5, sections 8 to 12 and 22. Autobot read its own objective
admission against one rule (D-TF-95), found the two parts its first fix had
left unmet, and had them fixed as an objective of its own. Its record counts
as fulfilled only since that fix was built, reviewed, published and accepted.

The objective of this package is obj-sr-20261203201758, the one that looked
and proposed. The fix itself (obj-cand-c00be70f04329bac), its publication and
its deployment are in `self-deployment-proof`. The first self-repair is in
`self-repair-proof-1`.

The JSON documents were written by `verification/scan/package.py` at
8392b3b and validated and sealed by `validate.py` at the same commit. The
scan is the end scan of the work order's last run; it reads the whole ledger,
this objective included. The `.txt` files are byte copies of the records they
are named for. The console of every run is in
`final-proof/driver-console.txt`.

## The rule (D-TF-95)

A completed objective must not hide a later return of the problem it answered,
and is not answered again for evidence it already answered. If a problem is
reported again after its objective completed, that is new work, with a record
that says it came back. If the report rests only on older evidence, the
completed result is reused, and the decision says so.

## The launch

- **Launcher:** `launcher-run_self_repair_proof_2.py.txt` (sha256
  `faeebc99…`). Its record, `experiment.txt`, was written before the first
  step.
- **Code:** 074c6e1 (tree 39460ef6), in the clean deployment checkout
  `C:\Users\dimas\autobot-selfdeploy-code`. It holds Autobot's first fix
  (5ba37a77) and the corrected publication path (D-TF-102 to D-TF-105).
- **Sessions' repository, and the only one a self-fix may be published to:**
  `C:\Users\dimas\autobot-selfdeploy-repo`, whose main was 074c6e1.
- **Configuration:** one frozen file, sha256 `0aa2e598…`, with `[deployment]
  self_update` on in that file only.
- **Standing objective:** obj-standing-engineering, unchanged since the
  operator made it (scope `bca10b2e…`, 16:48:17.878Z).
- **Objective:** `objective-2.md.txt`, declared ENGINEER_ELEVATED. The fix's
  six rules are inside the text the fix objective gets, because a Delegator's
  sessions read the text and not the design constraints (C21).
- **Launch id:** ln_3d52acfac14a7e14c612c584b60eefcd, typed into the user's
  CODEAPI terminal `Driver` (gate 20261127-roimpl-827).

## What happened

Times are the records' (2026-12-03).

| Time | Step | Record |
|---|---|---|
| 20:17:58.968Z | The launch. The Coordinator routes the objective from its declaration. | ln_3d52acfa…, cd_a576af43… |
| 20:56:23.717Z | The investigator's two findings, admitted: evidence older than the completion makes new work; a return makes no record of itself. | sq_fdebe7d1…, fnd:54dde3d3…, fnd:59456e03… |
| 20:56:30.681Z | The Engineer proposes the fix from both findings. In one transaction it is MINTED as obj-cand-c00be70f04329bac, related REQUIRED_BY to this objective, and received under the standing objective. | oc_9dea0d3c…, sr_b75f45b1… |
| 20:58:44.821Z | The Engineer completes the project. Its own work is FULFILLED; the objective's record says AWAITING_REQUIRED_OBJECTIVES, because the fix it requires is not done yet. | run_a1bd59e8…, `fulfillment_status.json` |
| 21:39:27Z | The fix's one review: EXAMINED, ACCEPT_WITH_NOTES, all six rules met. | sq_1bf4bf32… |
| 21:39:46.980Z | The fix is published by the standing allowance: main moves 074c6e1 → f4636ae. | in_074d9334…, HAPPENED |
| 21:39:52.308Z | The fix's run is FULFILLED. This objective's own record is not rewritten: `fulfillment_status.json` states the fix's later fulfillment beside it, and the audit reads the objective FULFILLED_SINCE. | run_303326ca… |
| 21:40:03.922Z | `self_update`; after the end scan the driver restarts from f4636ae. | ln_ae102e9d…, 21:57:49.845Z |
| 21:57:51.250Z | The fix's own tests run from the deployed code: "5 passed". | event 1085 |

One contract, one attempt, one finding round. Nobody granted a permit by hand.

## What the scan reads

Scan drv-20261204T015353Z-end, generation
`gen:sha256:884f452c58fa36818aa016d2dd63c87ffab81e38855b70cae0c3ba4704f7caa9`
(`scan-summary-drv-20261204T015353Z-end.txt`): lease-absent freeze, journal
head 12464, pair guard STABLE; CONTINUITY, JOURNAL_CHAIN, ORPHAN_SEQUENCE and
SNAPSHOT_FREEZE PASS; 0 integrity failures; 143 of 143 planted faults caught
over 68 check kinds; 25 objectives, 135 sequences, 125 sessions. The run's own
end scans are beside it (`…T214005Z-end`, `…T215752Z-end`).

- **OBJECTIVE_CANDIDATE, OBJECTIVE_PROMOTION, OBJECTIVE_RELATION,
  FINDING_OWNERSHIP: PASS** for this objective's candidate (D-TF-88 to D-TF-90,
  D-TF-107).
- **STANDING_RECEIPT (D-TF-96): PASS.**
- **D-TF-95:** the fix it led to is exercised in `recurrence-proof`.

## Regression

`regression-series-8392b3b.log` (gate 20261127-roimpl-886): 34 failed
(`known-failures-34.txt` by name), 1,946 passed, in 1,039.77 s, CPython
3.8.10, at 8392b3b (tree 6a10f920), the code of the work order's last run.

## How it was produced

```
python verification/scan/package.py --scan <scans>/drv-20261204T015353Z-end \
    --objective obj-sr-20261203201758 --repo C:/Users/dimas/swarm-coordinator \
    --out .verification/self-repair-proof \
    --regression-log regression-series-8392b3b.log=<log> \
    --regression-gate <gate 20261127-roimpl-886> \
    --known-failures .verification/o18-proof/known-failures-34.txt
python verification/scan/validate.py --package .verification/self-repair-proof \
    --scan <scans>/drv-20261204T015353Z-end --repo C:/Users/dimas/swarm-coordinator
```

The gates: the proof checkout -825, the launch -827, the waits -828, -835 and
-841, the terminal -826, -834 and -840, the published commit read -836, the
package -890, the copies -891, the validation -894.

The validation and seal ran after this README was written, so the manifest
covers it.

Checked from Git:

```
git archive <commit> .verification | tar -x -C <tmp>
python verification/scan/validate.py --check-sealed <tmp>/.verification/self-repair-proof
```
