# The second fix: built, reviewed, published, deployed and effective

Work order 5, sections 10, 11, 12, 22 and 23. Autobot's own change to its
objective admission (D-TF-95) was built by one session, reviewed by another
from the exact commit, published to the proof repository's main by the
operator's standing allowance, and put into effect by a checked restart.

The objective of this package is obj-cand-c00be70f04329bac, the fix. The
objective that proposed it is in `self-repair-proof`, with the launch.

The JSON documents were written by `verification/scan/package.py` at
8392b3b and validated and sealed by `validate.py` at the same commit. The
scan is the end scan of the work order's last run; it reads the whole ledger,
this objective included. The `.txt` files are byte copies of the records they
are named for; `published-change-f4636ae.txt` is `git show` of the published
commit, without its author line. The console of every run is in
`final-proof/driver-console.txt`.

## Before

- `refs/heads/main` of `C:\Users\dimas\autobot-selfdeploy-repo`: 074c6e1.
- The running driver: ln_3d52acfac14a7e14c612c584b60eefcd, from the deployment
  checkout `C:\Users\dimas\autobot-selfdeploy-code` at 074c6e1, frozen
  configuration `0aa2e598…`.
- The admission at 074c6e1: a problem reported again after its objective
  completed got a new objective with no record of the return, and so did a
  report resting only on evidence the completed objective had answered
  (fnd:59456e03…, fnd:54dde3d3…).

## What happened

Times are the records' (2026-12-03).

| Time | Step | Record |
|---|---|---|
| 20:56:30.681Z | The candidate is MINTED as this objective and received under the standing objective, in one transaction. | oc_9dea0d3c…, sr_b75f45b1… |
| 20:58:44.821Z | The Coordinator routes it from its declaration; the Delegator plans the change and its review; Engineer.Assessment judges both READY. | cd_dac85884…, er_9b22ee39…, er_db121d14… |
| 21:01:05.144Z | The builder is staffed from the retained software_implementation/builder seat, which the first self-repair earned. | asg_adbe62ac…, ts_959e7138… |
| 21:15:38.783Z | The build's candidate is frozen: f4636ae, tree cfdf480d; two files. | sq_d4f1590b…, at_b05c3bb3…, cnd_33a815ff… |
| 21:15:39.594Z | The reviewer is staffed from the established verification/reviewer seat. | asg_03306fb5…, ts_12f6e0b0… |
| 21:39:27.166Z | Its one review, from that commit: EXAMINED, **ACCEPT_WITH_NOTES**. All six rules met; the five tests run. | sq_1bf4bf32…, at_7331cbeb… |
| 21:39:32.061Z | The standing allowance's grant is recorded first: the attempt, the receipt, the review, the branch, both commits, the two changed files. | event 1082 |
| 21:39:46.887Z | Then the permit, one use. | journal 12075 |
| 21:39:46.892Z | The use is reserved; the sequence is COMMITTING. | journal 12076, 12077 |
| 21:39:46.980Z | `refs/heads/main` moves 074c6e1 → f4636ae. | in_074d9334…, HAPPENED, journal 12078 |
| 21:39:46.983Z | The use is consumed; COMMITTED. | journal 12079, 12080 |
| 21:39:46.990Z | ACCEPTED, then released and COMPLETED. | journal 12081 to 12083 |
| 21:39:52.308Z | The run is FULFILLED (`change-review/v1`). | run_303326ca… |
| 21:40:03.922Z | `self_update`: the deployment checkout moves to f4636ae. | event 1084 |
| 21:57:49.845Z | After the end scan, the driver restarts from f4636ae. | ln_ae102e9dae31aa242c0001d467f0f3f7 |
| 21:57:51.250Z | `self_update_effective`: "5 passed in 0.33s", the fix's tests run from the deployed code. | event 1085 |

Nobody granted a permit by hand. One of the three publications that driver
start allowed was used.

## After

- `refs/heads/main` of the proof repository and the deployment checkout:
  f4636ae.
- The running code: f4636ae (the launch identity of ln_ae102e9d… names it).
- The admission records a return in `objective_recurrences` and reuses a
  completed result for older evidence. `recurrence-proof` shows it.
- Autobot's commit is in the series' history as its own commit (merge
  16fd635). Autobot's session wrote and committed it.

The change was also read against the six rules by the session that ran this
work order: all are met. The only other thing it touches is one comment, which
it removes.

## The authority, step by step

`self_deployment.json`, `authority`, has one record per standing grant (this
fix's and the first one's). Each names, and locates in the ledger by its row's
hash:

1. **who configured it**: the standing objective, its author, the scope's
   hash and when it was recorded, and the launch in force, with its
   configuration's hash and `self_update`;
2. **the scope's terms**: the repository, the branch, the eligible work, the
   excluded files, the number of publications, and the review it needs;
3. **what was received**: the candidate, its findings and the receipt;
4. **the review**: its judgment, its commit, its record;
5. **the grant, the permit and the effect**;
6. **the journal's entries from the grant to COMPLETED**;
7. **what is left**: two publications.

`validate.py` derives each again from the ledger's copy and plants four faults
in it: the allowance's remainder stated otherwise, the publication stated
otherwise, the accepting review dropped, and the record itself dropped. All
four are caught (`adversarial_matrix.json`).

## The review's note

Its borrowed terminal (tmx7os89mx) was held in a `git diff` pager by an
earlier session, so it ran the tests in its own shell and said so. A lent
terminal that a session leaves in a pager reads as busy to the next one. That
is an open note of the final review; it changed nothing here.

## What the scan reads

Scan drv-20261204T015353Z-end, generation
`gen:sha256:884f452c58fa36818aa016d2dd63c87ffab81e38855b70cae0c3ba4704f7caa9`
(`scan-summary-drv-20261204T015353Z-end.txt`): lease-absent freeze, journal
head 12464, pair guard STABLE; CONTINUITY, JOURNAL_CHAIN, ORPHAN_SEQUENCE and
SNAPSHOT_FREEZE PASS; 0 integrity failures; 143 of 143 planted faults caught
over 68 check kinds; 25 objectives, 135 sequences, 125 sessions. The run's own
end scans are beside it (`…T214005Z-end`, `…T215752Z-end`).

- **D-TF-96, D-TF-97: PASS.** STANDING_RECEIPT, SELF_UPDATE_PUBLICATION,
  SELF_UPDATE_DEPLOYMENT, SELF_UPDATE_EFFECTIVE: PASS for both self-repairs.
- **D-TF-100, D-TF-101: PASS.** The run is governed by its newest review, and
  the grant by that review of that commit.
- **D-TF-102 to D-TF-105, D-TF-107, D-TF-109: PASS** before and after their
  era, which begins with the launch of this self-repair: the first production
  code that holds them.
- **D-TF-106 and D-TF-108: OPEN.** No decision has given a seat, and no
  candidate has stated design constraints, since their era. Their tests and a
  deterministic post-era observation stand for them (`final-proof/audit`).

## Regression

`regression-series-8392b3b.log` (gate 20261127-roimpl-886): 34 failed
(`known-failures-34.txt` by name), 1,946 passed, in 1,039.77 s, CPython
3.8.10, at 8392b3b (tree 6a10f920), the code of the work order's last run.

## How it was produced

```
python verification/scan/package.py --scan <scans>/drv-20261204T015353Z-end \
    --objective obj-cand-c00be70f04329bac --repo C:/Users/dimas/swarm-coordinator \
    --out .verification/self-deployment-proof \
    --regression-log regression-series-8392b3b.log=<log> \
    --regression-gate <gate 20261127-roimpl-886> \
    --known-failures .verification/o18-proof/known-failures-34.txt
python verification/scan/validate.py --package .verification/self-deployment-proof \
    --scan <scans>/drv-20261204T015353Z-end --repo C:/Users/dimas/swarm-coordinator
```

The gates: the proof checkout -825, the launch -827, the waits -828, -835 and
-841, the terminal -834 and -840, the published commit read -836, its merge
-842, the package -890, the copies -891 and -893, the validation -894.

The validation and seal ran after this README was written, so the manifest
covers it.

Checked from Git:

```
git archive <commit> .verification | tar -x -C <tmp>
python verification/scan/validate.py --check-sealed <tmp>/.verification/self-deployment-proof
```
