# Work order 6: the final generation, the audit and the reconciliation

This package closes work order 6. It holds the final scan, the audit of every
objective and every requirement row, the architecture review, the five
chains, and the checks that every sealed package still reads back from Git.

| Document | Work order section |
|---|---|
| `CHAINS.md` | 40: the five chains, each step with its record |
| `ARCHITECTURE-REVIEW.md` | 38: the 23 questions, answered from code and evidence, and every finding with where it went |
| `audit/requirement_reconciliation.md` (and `.json`) | 31: every requirement row, its verdict, and why each one that is not PASS is not |
| `audit/fulfillment_audit.md` (and `.json`) | every production objective, its lifecycle and its result |
| `audit/reasons.json` | 31: those reasons, as given to the tool |
| `archive-check.txt` | 37: every sealed package read back from `git archive` of 7be60d6 |
| `earlier-evidence.txt` | 37: every earlier folder's Git tree, unchanged, and what the registers gained |
| `pr-state.txt` | 39: the two pull requests, origin's refs and the merge bases |
| `scan-summary-wo6-final-4.txt` | 35: the final scan's summary |
| `driver-console.txt` | the Driver terminal's whole console through launch B, as UTF-8 |

The package is read through obj-standing-engineering, as work order 5's final
package was. Its 46 JSON documents were written by
`verification/scan/package.py` at 66173a9, and validated and sealed by
`validate.py` at the same commit. `audit.py` at 66173a9 wrote the audit. The
three Git records were written by gates 20261127-roimpl-1002 to -1004.

## The final generation

Scan wo6-final-4, generation
`gen:sha256:b8662337165ebec08cccfaf564cd8026ade34b0e20a0bfa6a3f8252f91ddfad0`,
verified 2026-12-04T13:19:37Z by scan-verifier/v9, with the final head's tools:
- the freeze was taken with the Driver lease absent; journal head 12730;
- pair guard STABLE;
- CONTINUITY, JOURNAL_CHAIN, ORPHAN_SEQUENCE and SNAPSHOT_FREEZE: PASS;
- integrity failures: 0;
- 160 of 160 planted faults caught, over 79 check kinds;
- 27 objectives, 147 sequences, 130 sessions.

## The new readings (section 35)

The split is each reading's era (launch A's start, 2026-12-04T08:36:29.337Z;
for RETRY_CONTRACT, launch A2's). Counts are items.

| Reading | Before the era | After the era |
|---|---|---|
| PUBLICATION_REQUEST | OPEN (0) | PASS (1) |
| PUBLICATION_AUTHORITY_SOURCE | OPEN (0) | PASS (1) |
| PUBLICATION_AUTHORIZATION_BINDING | OPEN (0) | PASS (1) |
| PUBLICATION_PERMIT_DERIVATION | FAIL (4: the bare counters, C26) | PASS (1) |
| DELEGATION_PUBLICATION_SCOPE | OPEN (0) | OPEN (0: no standing permit) |
| REVIEW_OBLIGATION | OPEN (0) | PASS (2) |
| REVIEW_EVIDENCE_GROUNDING | OPEN (0) | PASS (2) |
| REVIEW_POLICY_RESULT | OPEN (0) | OPEN (0: see C30) |
| DEMONSTRATION_CURRENT_SUPPORT | OPEN (0) | PASS (2) |
| STEWARDSHIP_TRIGGER | OPEN (0) | PASS (2) |
| SEAT_CURRENT_SUPPORT | PASS (3) | PASS (1) |
| ASSIGNMENT_OCCUPANCY | PASS (126) | PASS (4) |
| RETRY_CONTRACT | FAIL (2 of 3: C27) | OPEN (0) |

Every one of these readings has planted faults: 19 in all. In this scan, two
of them have nothing to plant into (no standing permit, no recorded policy
result), so the matrix counts 17 of the 19 here. The scan suite's own tests
plant all 19 into built facts.

## The sealed packages

Read back from `git archive` of 7be60d6, each package HOLDS byte for byte
(`archive-check.txt`). Validation and faults are each package's own.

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
| `final-proof` | 63 | PASS | 20 of 20 | HOLDS | `69a3aaae…` |
| `o18-retry-publication` | 67 | PASS | 28 of 28 | HOLDS | `f5521bb3…` |
| `operator-publication-proof` (new) | 81 | PASS | 37 of 37 | HOLDS | `f542a1da…` |
| `workforce-stewardship-proof` (new) | 66 | PASS | 30 of 30 | HOLDS | `6cee7788…` |

`o18-retry-publication`'s manifest is the one work order 6 started from
(`f5521bb3…`). Every earlier folder under `.verification` has the same Git tree
at 99724fd, where the work order began, as at 7be60d6 (`earlier-evidence.txt`).
The registers only grew: 13 requirement rows were added (D-TF-110 to
D-TF-122), none changed, and the corrections register gained 186 lines and
lost none (C26 to C32).

## Seats at the end

Three members hold six seats, three of them established. Two outside
specialists hold none. The architecture seat was released
(`workforce-stewardship-proof`).

| Seat | Work | Standing | Qualifying | Current support |
|---|---|---|---|---|
| ts_6a26de82… | research / investigator | ESTABLISHED | 46 | 38 |
| ts_12f6e0b0… | verification / reviewer | ESTABLISHED | 41 | 27 |
| ts_2dc12c03… | documentation / builder | ESTABLISHED | 3 | 3 |
| ts_a00b3800… | research / builder | RETAINED | 2 | - |
| ts_959e7138… | software_implementation / builder | RETAINED | 2 | - |
| ts_2f35b604… | verification / reviewer | RETAINED | 1 | - |
| ts_b6f1c94d… | architecture / builder | RELEASED | - | 1 at release |

## Where every objective stands

27 production objectives (`audit/fulfillment_audit.md`): 12 FULFILLED, 2
FULFILLED_SINCE, 1 NOT_FULFILLED_BY_ITS_REVIEWS, 1 REJECTED, 4 RETIRED (launches
A and B among them), 2 BOUNDED_INCOMPLETE, 4 NOT_RECORDED (from before
fulfillment was recorded), 1 STANDING.

## Where every requirement stands

54 rows (`audit/requirement_reconciliation.md`):
- **33 PASS.**
- **3 PASS_FOR_NEW_WORK** (D-TF-69, D-TF-70, D-TF-72): what fails after their
  era belongs to pilot 4, which began before it.
- **4 OPEN** (D-TF-108, D-TF-120, D-TF-121, D-TF-122): production has had no
  occasion since their era; their tests fail on the parent and pass on the
  commit.
- **14 FAIL**, each with its reason:
  - D-TF-73 and D-TF-77: real old records that nothing may change;
  - D-TF-88 and D-TF-90: one finding from launch A, consumed before anyone
    owned it (C32; fixed in ab83c06);
  - D-TF-110 to D-TF-119: an owner-controlled authority result. Commit
    baefcd5 adds schema 11 to `src/autobot/db.py`, as the work order asked,
    and the mechanism check fails any commit that touches the authority kernel,
    by design. Their tests fail on the parent and pass on the commit (proof
    PASS).

## Left to the operator

- **A satisfied two-review policy in production** needs one more publication
  on your word. Launch B could not finish its policy (C30; fixed since).
- **The standing chain with the new objects** has run in tests only. A
  production self-repair with `self_update` on would show it.
- **Review facts about a whole commit** (the paths it changes) have no locator
  yet (C31).
- **A Luna session cannot commit in a Git worktree** (C27).
- **Merging:** #46 first, then #48.

## Regression

`regression-series-66173a9.log` (gate 20261127-roimpl-994): 34 failed, all 34
known by name (`known-failures-34.txt`), and 2,044 passed, in 1,185.92 s, under
CPython 3.8.10, at 66173a9 (tree 2d03e20a), 2026-12-04T13:04:09Z to 13:23:56Z.
`config.toml` sha256 `271b5355…`; `pyproject.toml` (the requirements) sha256
`a399395b…`.

## How it was produced

```
python verification/scan/package.py --scan <scans>/wo6-final-4 \
    --objective obj-standing-engineering --repo C:/Users/dimas/swarm-coordinator \
    --out .verification/authority-final-proof \
    --regression-log regression-series-66173a9.log=<log> \
    --regression-gate <gate 20261127-roimpl-994> \
    --known-failures .verification/o18-proof/known-failures-34.txt
python verification/scan/audit.py --scan <scans>/wo6-final-4 \
    --out .verification/authority-final-proof/audit \
    --reasons .verification/authority-final-proof/audit/reasons.json
python verification/scan/validate.py --package .verification/authority-final-proof \
    --scan <scans>/wo6-final-4 --repo C:/Users/dimas/swarm-coordinator
```

The gates: the final scan -995; the regression -994; the package and the audit
-1005; the archive check -1002; the earlier evidence -1003; the pull requests
-1004; the validation is the next gate.

The validation and seal ran after this README was written, so the manifest
covers it. Checked from Git:

```
git archive <commit> .verification | tar -x -C <tmp>
python verification/scan/validate.py --check-sealed <tmp>/.verification/authority-final-proof
```
