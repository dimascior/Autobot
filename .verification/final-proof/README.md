# Work order 5: the final generation, the audit and the reconciliation

Work order 5, sections 12 to 18, 22 to 25, 27 to 30. This package carries the
final generation, read through the standing engineering objective, and the
documents that close the work order:

| Document | Section |
|---|---|
| `LOOP.md` | 22, 23, 30: the self-improvement loop, each step with its record |
| `audit/fulfillment_audit.md` (and `.json`) | 24: every production objective, its lifecycle and its meaning kept apart |
| `audit/requirement_reconciliation.md` (and `.json`) | 25: every requirement row, its verdict, and the reason of each that is not PASS |
| `audit/reasons.json` | 25: those reasons, as given to the tool |
| `RECONCILIATION.md` | 12 to 18: the target, the relation, the link to a completed objective, the two commits without rows, the historical rows, the O18 retry, DIRECT |
| `ADVERSARIAL-REVIEW.md` | 29: every finding, its correction, its tests, and what is left to the operator |
| `archive-check.txt` | 28: every sealed package read from the Git archive, with its file count and manifest |
| `earlier-evidence.txt` | 28: the earlier evidence folders, unchanged byte for byte |
| `pr-state.txt` | 27: the two pull requests, origin's refs and the merge base |
| `driver-console.txt` | the whole console of the Driver terminal, as it was |

The objective of the package is obj-standing-engineering: ACTIVE by design,
authored by the operator, planning nothing of its own. Its 45 JSON documents
were written by `verification/scan/package.py` at 8392b3b and validated and
sealed by `validate.py` at the same commit; the audit and the reconciliation by
`audit.py` at the same commit. The `.txt` files are byte copies of the records
they are named for, except the three that gates 20261127-roimpl-897 and -898
wrote (archive-check, earlier-evidence, pr-state).

## The final generation

Scan drv-20261204T015353Z-end, generation
`gen:sha256:884f452c58fa36818aa016d2dd63c87ffab81e38855b70cae0c3ba4704f7caa9`,
verified 2026-12-04T02:07:05Z by a tool that imports nothing of Autobot
(`scan-summary-drv-20261204T015353Z-end.txt`): lease-absent freeze, journal
head 12464, pair guard STABLE; CONTINUITY, JOURNAL_CHAIN, ORPHAN_SEQUENCE and
SNAPSHOT_FREEZE PASS; 0 integrity failures; 143 of 143 planted faults caught
over 68 check kinds; 25 objectives, 135 sequences, 125 sessions.

## The sealed packages

Read again from `git archive` of c3ac7dd (the commit of the five packages of
this work order), each HOLDS byte for byte (`archive-check.txt`). Validation
and faults are each package's own, from `independent_validation.json` and
`adversarial_matrix.json`; the faults that a package has nothing to plant in are
not counted.

| Package | Files | Validation | Planted faults caught | Archive | Manifest |
|---|---|---|---|---|---|
| `b23` | 235 | PASS | 20 of 20 | HOLDS | `e9b437db…` |
| `b26` | 35 | PASS | 11 of 11 | HOLDS | `2c4323b4…` |
| `b26-production` | 38 | PASS | 9 of 9 | HOLDS | `a7c6ece5…` |
| `mail-proof` | 40 | PASS | 14 of 14 | HOLDS | `e3dfac29…` |
| `mail-proof-2` | 40 | PASS | 12 of 12 | HOLDS | `ba1c8168…` |
| `realization-proof` | 55 | PASS | 19 of 19 | HOLDS | `1b60dac1…` |
| `o18-proof` | 52 | PASS | 19 of 19 | HOLDS | `c9a2f39d…` |
| `o19-proof` | 61 | PASS | 18 of 18 | HOLDS | `3e132be3…` |
| `direct-proof` | 59 | PASS | 17 of 17 | HOLDS | `b3dee400…` |
| `o19-publication` | 58 | PASS | 17 of 17 | HOLDS | `a02323c3…` |
| `engineering-review-proof` | 64 | PASS | 22 of 22 | HOLDS | `e800ebbc…` |
| `objective-relation-proof` | 64 | PASS | 24 of 24 | HOLDS | `908cd6b7…` |
| `self-repair-proof-1` | 69 | PASS | 36 of 36 | HOLDS | `7ce4451b…` |
| `self-repair-proof` | 61 | PASS | 28 of 28 | HOLDS | `5ee28585…` |
| `self-deployment-proof` | 60 | PASS | 34 of 34 | HOLDS | `26158973…` |
| `recurrence-proof` | 66 | PASS | 27 of 27 | HOLDS | `2c1f73b6…` |
| `o18-retry-proof` | 61 | PASS | 27 of 27 | HOLDS | `d17e465f…` |

The first ten, and `b27-measurement` and `series-seal`, have the same Git tree
now as at a5a9489, where this work order began; the two engineering packages of
this work order have the same tree as when they were sealed (80cf2b8)
(`earlier-evidence.txt`). Of the registers, the corrections register only grew
(no line was removed). Sixteen requirement rows were added (D-TF-94 to D-TF-109)
and two were scoped to the contracts they are about (D-TF-69, D-TF-71; C11).

## Seats at the end

Three members hold six seats, three of them established by their accepted work;
two outside specialists hold none.

| Seat | Work | Standing | Qualifying demonstrations |
|---|---|---|---|
| ts_6a26de82ae65ca53345727589e279ee4 | research / investigator | ESTABLISHED | 46 |
| ts_12f6e0b0f9c5eeea0b0a1016e66c35ba | verification / reviewer | ESTABLISHED | 39 |
| ts_b6f1c94d5ab708f9c01b7354bb28f3c1 | architecture / builder | ESTABLISHED | 15 (two of the first three rejected: see the review) |
| ts_a00b38008da14327dee90e1281c23c25 | research / builder | RETAINED | 2 |
| ts_2dc12c03fc1b2fa797105118160e7567 | documentation / builder | RETAINED | 1 |
| ts_959e7138cebe860137ecfce640e17b60 | software_implementation / builder | RETAINED | 2 |

## Where every objective stands

25 production objectives (`audit/fulfillment_audit.md`): 11 FULFILLED, 2
FULFILLED_SINCE (own work done, awaited the objectives they require, each
fulfilled since), 1 NOT_FULFILLED_BY_ITS_REVIEWS, 1 REJECTED, 2 RETIRED, 2
BOUNDED_INCOMPLETE, 4 NOT_RECORDED (before fulfillment was recorded), 1 STANDING
and 1 WAITING_AT_AUTHORITY.

## Where every requirement stands

41 rows (`audit/requirement_reconciliation.md`): 34 PASS, 3 PASS_FOR_NEW_WORK
(D-TF-69, D-TF-70, D-TF-72: what fails after the era belongs to pilot 4, begun
before it), 2 OPEN (D-TF-106, D-TF-108: production has had no occasion; their
post-era observations are deterministic), 2 FAIL (D-TF-73, D-TF-77: real old
records that nothing may change, each with its reason).

## Left to the operator

- **The O18 retry proof's candidate** waits at the authority boundary (O19):
  commit 2be7bbd1dfe83bccbaeacc6eef9393e613a76d53, one documentation file on top
  of 3257db58. Nothing here grants its permit. obj-o18r-20261204013615 stays
  ACTIVE until the owner decides.
- **`--authorize-publication`** reaches every VERIFIED sequence of every active
  objective (not one its run replaced or retired).
- **I-33 does not list the code that applies the standing allowance**
  (taskforce.py, problems.py, deployment.py, driver.py). An accepted self-fix
  may change it, behind the independent review of the exact commit.
- **A review's factual claim** is not checked against the bytes it reviewed
  (C17). The closing rule reads which review governs, not whether it is right.
- **A second review in the same words** is the same contract.
- **The architecture builder's seat** (ts_b6f1c94d…) was given on 2026-11-28 on
  three results of which two had been rejected. Giving it back is theirs or the
  steward's.
- **`faf47972…`**, the first O18 run's verified fix to the Coordinator's
  constraint counting, was retired before O19 existed (C6). The series has its
  own correction of the same defect (e5c7a32), and the patch no longer applies.
- **Merging** #46, then #48.

## Regression

`regression-series-8392b3b.log` (gate 20261127-roimpl-886): 34 failed
(`known-failures-34.txt` by name), 1,946 passed, in 1,039.77 s, CPython 3.8.10,
at 8392b3b (tree 6a10f920), 2026-12-04T01:37:53Z to 01:55:15Z. The requirements
file's hash is sha256:5fb3c07c…; the configuration of the run is 8392b3b's
`config.toml` (sha256 6ccb909a…).

## How it was produced

```
python verification/scan/package.py --scan <scans>/drv-20261204T015353Z-end \
    --objective obj-standing-engineering --repo C:/Users/dimas/swarm-coordinator \
    --out .verification/final-proof \
    --regression-log regression-series-8392b3b.log=<log> \
    --regression-gate <gate 20261127-roimpl-886> \
    --known-failures .verification/o18-proof/known-failures-34.txt
python verification/scan/audit.py --scan <scans>/drv-20261204T015353Z-end \
    --out .verification/final-proof/audit --reasons .verification/final-proof/audit/reasons.json
python verification/scan/validate.py --package .verification/final-proof \
    --scan <scans>/drv-20261204T015353Z-end --repo C:/Users/dimas/swarm-coordinator
```

The gates: the package and the audit -890, the copies -891 and -892, the commit
of the other five packages -896, the archive check, the earlier evidence and the
pull requests -897 (with the ancestry and the corrections register's own count
of changed lines -898), the validation -898.

The validation and seal ran after this README was written, so the manifest
covers it.

Checked from Git:

```
git archive <commit> .verification | tar -x -C <tmp>
python verification/scan/validate.py --check-sealed <tmp>/.verification/final-proof
```
