# Autobot fixes itself under the standing allowance: found, built, reviewed, published, deployed

Work order 7, Phase 1.2. Autobot found a defect in its own code, fixed it,
had the fix reviewed, and published and deployed it, with no permit granted by
hand. The only authority was the standing publication allowance that the
frozen configuration turns on.

The package's objective is the fix, obj-cand-2baf8d64fb40686e. It holds the
whole authority chain. The objective that found the defect,
obj-sr7b-20261204193714, and the first launch that did not get this far, are
described below with their records.

## Result

- A read-only review found the defect: `cmd_objectives` in
  `src/intelligence/cli.py` read three optional arguments (supersede_sequence,
  close, force) without a default. A caller that left them out got an
  AttributeError. That is why two tests of every full regression failed.
- The Engineer proposed the fix as an objective of its own. The standing
  objective received it (standing receipt), because its findings were
  implementation defects in Autobot itself.
- One build made the fix: commit 0a09af6b (tree 0823c3f3), two files.
- An independent review accepted that exact commit before publication, and
  every fact it cited was found there (REVIEW_EVIDENCE_VALID).
- The standing allowance's permit published it: the proof repository's
  `main` moved from b628647 to 0a09af6b by compare-and-swap.
- The driver restarted into the published code, and its first act was to run
  the fix's own test from that code: "2 passed in 0.23s".
- In the full regression of the result, one of the two long-failing tests now
  passes. The other now fails only on an out-of-date message check (see
  "Regression").

## How the package was made

`verification/scan/package.py` and `audit.py` wrote the JSON documents and
`audit/`, and `validate.py` validated and sealed them, all from the clean run
checkout at 6a74bba. Its scan tools are the same as b628647's: Autobot's fix
changed no scan tool. The series checkout's scan tools carry uncommitted
research changes, so they were not used.

The scan is `wo7-phase1`: integrity failures 0, and 162 of 162 planted faults
caught across 81 check kinds. It was taken after both self-repair commits were
fetched into the live repository's object store (C36, below).

The `.txt` files are byte copies of the records they are named for, with
three exceptions:
- `published-change-0a09af6b.txt` is `git show` of the published commit
  without its author and date lines;
- `unpublished-candidate-8eda94e7.txt` is `git show --stat` of launch S's
  candidate, without its author and date lines;
- `git-after.txt` is `git log` of the proof repository's `main` and the
  deployment checkout's HEAD and status after the restart.

## The setup

| What | Record |
|---|---|
| Proof repository | `C:\Users\dimas\autobot-selfdeploy-repo` (Autobot's own history; its `main` was b628647) |
| Deployment checkout | `C:\Users\dimas\autobot-selfdeploy-code`, clean, at b628647 |
| Frozen configuration | `effective-config-0aa2e5984c664fbd.txt` (sha256:0aa2e598…): the live configuration with `[deployment] self_update = true` and the proof repository as `[authority] repo_path` |
| Standing scope | recorded by `objectives --standing --standing-repo` (scope sha256:bca10b2e…): receives implementation defects and verification gaps the Engineer proposes; three publications per driver start; review before publication |
| Launch | ln_0b686fbff8b41a2b89c24d9b75090961, code b628647, started 19:37:15.269Z |
| Standing allowance | pa_a4a93447b8e708db1978837ea244fb87, made at that launch's start from the frozen configuration |

## What happened

Times are the records' (2026-12-04).

| Time | Step | Record |
|---|---|---|
| 19:37:14 | Launch S2 starts the review objective obj-sr7b-20261204193714 (ENGINEER_ELEVATED). | `experiment-obj-sr7b-20261204193714.txt` |
| before 19:56 | One read-only investigation (luna-investigator, retained research/investigator seat) reports twelve implementation_defect findings citing path:line. | `investigation-result.txt` |
| 19:56:30.851Z | The Engineer's candidate oc_c2b43600… is minted as this objective (REQUIRED_BY) and received by the standing objective, in one transaction. | receipt sr_bbb26877c7f257ef00ee7594781e743f |
| 19:58:27.666Z | The review objective completes once the candidate is proposed. | `closing-launch-s2.txt` |
| 20:00:24.897Z | The builder is staffed from the software_implementation/builder seat (opus-counsel). | sq_922b96fc…, at_d98a2d81… |
| 20:14:48.869Z | The build's candidate is admitted: 0a09af6b, tree 0823c3f3, two files. | cnd_9c43979d… |
| 20:14:50.132Z | The reviewer is staffed (luna-reviewer, established verification/reviewer seat) to review that candidate before publication. | sq_340d3ac0…, at_f9537aa2… |
| before 20:38:19 | The review: ACCEPT_WITH_NOTES, 29 observations at 0a09af6b, all found: REVIEW_EVIDENCE_VALID. | `review-result.txt`, obligation ro_400144f0… |
| 20:38:19.253Z | The standing allowance's grant is recorded: the attempt, the receipt, the review, the branch, both commits, the two changed paths. | event 1137 |
| 20:38:31.037Z | The PublicationRequest is recorded. | pq_c2b256a67fe7e3ae784a4b2b5f282b7c |
| 20:38:31.095Z | The permit is derived from the allowance: one use. | pp_4c9ec778c68d9820d2f9960675d84026, journal 13185 |
| 20:38:31.100Z | The use is reserved; the sequence is COMMITTING; the intent is made. | journal 13186, 13187; in_053d3531… |
| 20:38:31.179Z | `refs/heads/main` moves b628647 → 0a09af6b (the target now equals the new value). | journal 13188, HAPPENED |
| 20:38:31.188Z | The use is consumed; COMMITTED. | journal 13189, 13190 |
| 20:38:31.195Z | ACCEPTED; then released and COMPLETED (20:38:34.859Z). | journal 13191 to 13193 |
| 20:38:37.346Z | The fix's objective is COMPLETE and FULFILLED. | `fulfillment_status.json` |
| 20:39:07.975Z | `self_update`: the deployment checkout moves to 0a09af6b. | event 1140 |
| 20:54:48.803Z | After the end scan, the driver restarts from 0a09af6b. Its first act: the fix's test from the deployed code, "2 passed in 0.23s". | event 1142, launch ln_119a28e33d9157d9d1cc2159af010504 |

Nobody granted a permit by hand. One of the three publications that driver
start allowed was used; two are left.

## Launch S: the first attempt, refused by design

Launch S (obj-sr7-20261204175613) ran the same chain on a different defect:
the operator runbook still describes the old `--authorize-publication`. Its
review found nine errors, but its objective told the review to file them as
`documentation_mismatch` findings. The standing objective receives only
implementation defects and verification gaps, so it did not receive the fix
objective (obj-cand-b42c954667add949). That fix was built and verified
(8eda94e7, tree 87a97ec7), and the authority plane derived no permit for it.
Its evaluation (pe_1f1d88ac…) says: "obj-cand-b42c954667add949 is not the
standing objective's work", and no independent review had accepted it before
publication, a step only received work gets.

So the standing allowance refused work outside its scope, exactly as written.
The error was in launch S's objective, not in Autobot (corrections C33, C35).
Its candidate still waits at O19: publishing it needs the operator's word.

## What the scan reads

From `scan-summary-wo7-phase1.txt` (PASS / FAIL / OPEN / NOT_APPLICABLE over
the whole ledger):

| Check | Reading | Meaning |
|---|---|---|
| STANDING_RECEIPT | 6 / 0 / 0 / 0 | every received objective, this one included |
| REVIEW_BEFORE_PUBLICATION | 6 / 0 / 0 / 0 | each standing publication's review examined the candidate first |
| DELEGATION_PUBLICATION_SCOPE | 1 / 0 / 0 / 0 | the first production reading: both changed paths are inside the delegation, and neither is an excluded surface |
| PUBLICATION_REQUEST | 4 / 0 / 0 / 0 | all four requests, this one included |
| PUBLICATION_PERMIT_DERIVATION | 3 / 4 / 0 / 0 | three permits since the era, this one from the standing allowance; the 4 FAIL are the bare counters made before it (C26) |
| PUBLICATION_AUTHORITY_SOURCE | 3 / 0 / 0 / 0 | each permit names the object it came from |
| REVIEW_EVIDENCE_GROUNDING | 5 / 0 / 0 / 0 | each review's grounding recomputed alike, this one VALID |
| SELF_UPDATE_PUBLICATION, SELF_UPDATE_DEPLOYMENT, SELF_UPDATE_EFFECTIVE | 3 / 0 / 0 / 0 each | the three self-repairs so far, this one included |

`audit/requirement_reconciliation.md` gives each requirement row's current
verdict with its reason: 35 PASS, 3 PASS_FOR_NEW_WORK, 2 OPEN and 14 FAIL.
D-TF-112's production check now reads PASS for the first time. D-TF-110 to
D-TF-119 read FAIL only because their mechanism check fails by design: their
commit changes the authority kernel, which is the owner's. D-TF-122 now reads
PASS: the 23 findings since its commit each had an owner before a planner
used it.

### The scan reads Git from the live repository only (C36)

The proof repository's commits were not in the live repository when the
launch's own end scans ran, so those scans read PUBLICATION_REQUEST (two
requests) and REVIEW_EVIDENCE_GROUNDING (one review) as FAIL
(`scan-summary-drv-20261204T203918Z-end.txt`,
`scan-summary-drv-20261204T205501Z-end.txt`). Both commits were then fetched
into the live object store by id (gates -1064 and -1066). A commit id is the
hash of its content, so the facts are the same wherever the object is kept,
and `wo7-phase1` reads them all as PASS.

## Regression

`regression-series-6a74bba.log` (gate 20261127-roimpl-1071): the series head
with Autobot's fix merged (6a74bba, tree 0823c3f3, the deployed code's tree),
under CPython 3.8.10, 21:27:40Z to 21:45:43Z.

- `tests/autobot`: 33 failed, 2,045 passed, in 1,080.48 s. All 33 are in
  `known-failures-34.txt` by name. The 34th known failure,
  `CliReportingTests::test_reports_and_queries_from_the_command_line`, now
  passes: Autobot's fix repaired it.
- `CliReportingTests::test_an_objective_closes_only_when_its_work_is_completed`
  still fails, now for another reason: it expects the words "are not
  COMPLETED", and the code says "1 unfinished". That test is in `tests/`,
  outside the delegation, so Autobot could not change it.
- `src/intelligence` test modules, on their own line (C34): 7 passed (the
  fix's 2 and work order 5's 5).

## How it was produced

```
cd <run checkout at 6a74bba>
python verification/scan/package.py --scan <scans>/wo7-phase1 \
    --objective obj-cand-2baf8d64fb40686e --repo C:/Users/dimas/swarm-coordinator \
    --out <series>/.verification/standing-self-repair-proof \
    --regression-log regression-series-6a74bba.log=<log> \
    --regression-gate <gate 20261127-roimpl-1071> \
    --known-failures .verification/o18-proof/known-failures-34.txt
python verification/scan/audit.py --scan <scans>/wo7-phase1 \
    --out <series>/.verification/standing-self-repair-proof/audit \
    --reasons <series>/.verification/standing-self-repair-proof/audit/reasons.json
python verification/scan/validate.py --package <series>/.verification/standing-self-repair-proof \
    --scan <scans>/wo7-phase1 --repo C:/Users/dimas/swarm-coordinator
```

The gates: launch S -1041 and its wait -1042; launch S2's check -1053, launch
-1056 and waits -1058 and -1061; the terminal reads -1052, -1055, -1057,
-1060 and -1063; the fix's diff -1062; the merge -1064; the fetch -1066; the
scan -1068; the copies -1069 and -1070; the regression -1071; the package and
the audit -1072; the validation is the next gate.

The validation and seal ran after this README was written, so the manifest
covers it. Checked from Git:

```
git archive <commit> .verification | tar -x -C <tmp>
python verification/scan/validate.py --check-sealed <tmp>/.verification/standing-self-repair-proof
```
