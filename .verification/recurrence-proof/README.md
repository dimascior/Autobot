# A problem that comes back is new work, and the record says so

Work order 5, sections 11, 14 and 22: the fix that Autobot made to its own
objective admission (D-TF-95, f4636ae), exercised in production on the code it
deployed. The same problem was reported twice. The first report became an
objective, which was done and closed. The second report, with evidence found
after that, became the problem's next objective, with a permanent record that
it had come back.

The objective of this package is obj-cand-8ab197953290f8b7-r2, the one the
return made. Its family includes the objective that reported the return,
obj-rec-20261204001238.

The JSON documents were written by `verification/scan/package.py` at
8392b3b and validated and sealed by `validate.py` at the same commit. The
scan is the end scan of the work order's last run; it reads the whole ledger,
these objectives included. The `.txt` files are byte copies of the records
they are named for. The console of every run is in
`final-proof/driver-console.txt`.

## The problem

Which sequences `engineer --authorize-publication` grants a permit to: every
VERIFIED sequence of every active objective, not only the one the operator
means. The problem is real and left to the operator (corrections C19); it was
chosen because it is in the code, small and read-only to investigate. Its
identity (`ock_8ab197953290f8b7d1efb221d9db05fd`) is its target, its route and
its constraints: not its wording, and not who found it.

## The launches

- **Launcher:** `launcher-run_recurrence_proof.py.txt` (sha256 `b16c4585…`),
  run twice, with `--step first` and `--step recurrence`. Each launch's record
  was written before its first step (`experiment-first.txt`,
  `experiment-recurrence.txt`), and the launcher refuses the second step while
  the problem's objective is not COMPLETE (`check-recurrence.txt` shows what
  it read before the second launch).
- **Code:** f4636ae (tree cfdf480d), the revision Autobot deployed, in the
  clean deployment checkout `C:\Users\dimas\autobot-selfdeploy-code`. The proof
  repository's main was the same commit (`proof-checkout.txt`,
  `proof-checkout-2.txt`).
- **Configuration:** one frozen file, sha256 `9583ca06…`, `self_update` off.
  No permit was granted by anyone.
- **Launch ids:** ln_ed0cd8bbcfbb1f727d8eeb299afc3adf and
  ln_1f35ae600f892ed1d7d9eebac6654067, both typed into the user's CODEAPI
  terminal `Driver` (gates 20261127-roimpl-848 and -866).

## What happened

| Time | Step | Record |
|---|---|---|
| 2026-12-03 22:22:08.990Z | **First report.** The objective that reports it, ENGINEER_ELEVATED. | obj-rec-20261203222208 |
| 22:38:33.459Z | The Engineer proposes it from the session's finding; it has no objective yet, so it is MINTED. | fnd:4cd1493a…, oc_7d247aa90bbe3070ce55481cbcad51b3 → obj-cand-8ab197953290f8b7 |
| 22:39:41Z | The Coordinator routes it DIRECT from its declaration; Engineer.Assessment judges its unit READY. | run_f517e15e… |
| 23:54:38.150Z | Its work is accepted; it is **COMPLETE**. | sq_dd8206db… |
| 2026-12-04 00:12:39.199Z | **Second report**, by another objective. | obj-rec-20261204001238 |
| 00:33:50.627Z | Its finding is admitted, after that completion. | fnd:4020d6be7e18f9b96dec4c558b8f374ad046ba4167a348c8a95b63719b5caedd |
| 00:33:57.578Z | The Engineer proposes the same problem. It is a **recurrence**: MINTED as the problem's next objective, related DISCOVERED_BY, with one row of `objective_recurrences`, in one transaction. | oc_f63f14a3f6409e26673ac78b8c92b63b → **obj-cand-8ab197953290f8b7-r2**; **rc_962aa0b4164903ea9365fe43c869bb5e**; or_c0a65008… |
| 00:35:06Z | Routed DIRECT from its declaration; its unit assessed READY. | run_4ca030f90ae3ca338ddb2fe282be0b39 |
| 01:18:55.951Z | Accepted; the driver closes the run; the objective is COMPLETE and FULFILLED. | sq_af9bd1601dcc7f3f78306273080660f1 |

The recurrence row (`objective_candidates.json`, `recurrences`) names the
completed objective, when it completed, the finding that came after, when that
was admitted, and the new objective.

Both DIRECT objectives' work was read-only; neither changed a file. Every
session was staffed from the established research/investigator seat
(ts_6a26de82ae65ca53345727589e279ee4).

## Before and after

- **Before** (`.verification/engineering-review-proof`): the candidate
  oc_e2781e7b… named a problem whose objective (obj-cand-c237ab4d7da6e644) was
  COMPLETE, and was LINKED to it. Nothing recorded the return.
  OBJECTIVE_RECURRENCE FAIL.
- **After:** the return is an objective of its own, and its record says what
  came back, after what, and on which evidence. OBJECTIVE_RECURRENCE PASS.

What else the rule says is in tests, with the runtime's own code: the same
problem while its objective is open is LINKED to it; a report resting only on
older evidence is LINKED to the completed objective, and its decision says its
result is reused; a second return is `-r3`
(`src/intelligence/test_candidate_recurrence.py`, Autobot's own five; the
scan's `RecurrenceObservationTests`).

## What the scan reads

Scan drv-20261204T015353Z-end, generation
`gen:sha256:884f452c58fa36818aa016d2dd63c87ffab81e38855b70cae0c3ba4704f7caa9`
(`scan-summary-drv-20261204T015353Z-end.txt`): lease-absent freeze, journal
head 12464, pair guard STABLE; CONTINUITY, JOURNAL_CHAIN, ORPHAN_SEQUENCE and
SNAPSHOT_FREEZE PASS; 0 integrity failures; 143 of 143 planted faults caught
over 68 check kinds; 25 objectives, 135 sequences, 125 sessions. The two runs'
own end scans are beside it (`…T235446Z-end`, `…T011903Z-end`).

- **D-TF-95: mechanism, fix and proof PASS.** OBJECTIVE_RECURRENCE: before
  FAIL (1), after PASS (1).
- **D-TF-89, D-TF-90, D-TF-107: PASS.** Both candidates' admission and
  relations (DISCOVERED_BY).
- **D-TF-108:** neither candidate states design constraints.

## Regression

`regression-series-8392b3b.log` (gate 20261127-roimpl-886): 34 failed
(`known-failures-34.txt` by name), 1,946 passed, in 1,039.77 s, CPython
3.8.10, at 8392b3b (tree 6a10f920), the code of the work order's last run.

## How it was produced

```
python verification/scan/package.py --scan <scans>/drv-20261204T015353Z-end \
    --objective obj-cand-8ab197953290f8b7-r2 --repo C:/Users/dimas/swarm-coordinator \
    --out .verification/recurrence-proof \
    --regression-log regression-series-8392b3b.log=<log> \
    --regression-gate <gate 20261127-roimpl-886> \
    --known-failures .verification/o18-proof/known-failures-34.txt
python verification/scan/validate.py --package .verification/recurrence-proof \
    --scan <scans>/drv-20261204T015353Z-end --repo C:/Users/dimas/swarm-coordinator
```

The gates: the checks -846 and -864, the terminal -847, -858, -865 and -878,
the launches -848 and -866, the waits -849, -859, -867 and -879, the package
-890, the copies -892, the validation -894.

The validation and seal ran after this README was written, so the manifest
covers it.

Checked from Git:

```
git archive <commit> .verification | tar -x -C <tmp>
python verification/scan/validate.py --check-sealed <tmp>/.verification/recurrence-proof
```
