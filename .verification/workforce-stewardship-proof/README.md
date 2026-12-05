# The architecture seat, read again against its reviews, and released

Work order 6, sections 21 to 25 and 30, in production. This package is launch A
of the work order: objective obj-auth-20261204083628, launch
ln_ebe731988a78bb010d2702315cef7f66, code dacc2f1, started
2026-12-04T08:36:29.337Z.

## Result

The architecture seat ts_b6f1c94d5ab708f9c01b7354bb28f3c1 (opus-counsel,
architecture/builder) had been ESTABLISHED on three designs, and reviews had
rejected two of them. When launch A started, the new rule counted the seat's
support again, from the reviews that govern each design: 1, below the
threshold of 3. So:

1. the roster moved the seat back to RETAINED;
2. one StewardshipTrigger asked the organizational planner about it;
3. the planner released the seat.

The seat's history still shows its establishment.

`verification/scan/package.py` and `audit.py` at 66173a9 wrote the JSON
documents and `audit/`; `validate.py` at the same commit validated and sealed
them. The final scan is wo6-final-4. The `.txt` files are byte copies of the
records they are named for, except `driver-console.txt`, the Driver terminal's
buffer saved as UTF-8.

## Section 30: the seat, step by step

| Step | Record | What it says |
|---|---|---|
| Establishment | dec:f644c3cfe7829381f40e62400bd8e2ae01c7b741b9b0847f43265a4f7208102c (2026-11-28T17:05:16.757Z, by the Taskforce) | ESTABLISHED on dem:1ae750c4…, dem:7e6e3d8a… and dem:c6a73860… |
| Later review judgments | the reviews that govern those three designs | dem:1ae750c4… accepted with notes; dem:7e6e3d8a… and dem:c6a73860… rejected. Both rejections came before the establishment. |
| Current support | seat-current-support/v1, 2026-12-04T08:36:29.816Z (event seat_support_changed:ts_b6f1c94d…:sha256:e1a67010…) | 1 counted (dem:1ae750c4…, SUPPORTED); 2 lost (REJECTED_BY_REVIEW); threshold 3 |
| Roster rule | seat_history 10, 08:36:29.816Z | ESTABLISHED to RETAINED, cause support_below_threshold |
| StewardshipTrigger | trg:b6025f9f73370014c56f880e85aad0bb8524617bf527e33eed8fc6978207380e (DEMONSTRATION_INVALIDATED) | the seat's specialist, capability and role; the support before and after |
| Planner evaluation | srn:ddf3c607f96c6b4e4522e64588a8fba25dfb913e955e2852cb5ccc2b67d10b98 | "Of 18 demonstrations on record, 14 were rejected by review" |
| Planner decision | dec:9b27248b91f65932b12d98770232d654d376ee18ede2ce838fa19d43b3ae3558: RELEASE_SPECIALIST, reason poor_performance | checked against the planner's frozen input, then applied by the roster |
| Seat after | the Taskforce report at the end of launches A and B | RELEASED |

The same start checked every other seat too. One more trigger
(trg:07ba2c23…) asked about luna-investigator's research/investigator seat,
which had lost one demonstration that was held back. The planner kept it
(RETAIN_SPECIALIST; 37 qualifying). Checking again changed nothing: launches
A2 and B started with the same seats and made no new trigger (the scan reads 2
triggers in all, both from launch A's start).

The scan reads all of it: DEMONSTRATION_CURRENT_SUPPORT, SEAT_CURRENT_SUPPORT
and STEWARDSHIP_TRIGGER each PASS (`authority.json`).

## The organization, queried

The Taskforce report at the end of launch B (`driver-console.txt`), with each
established seat's current support from the final scan:

| Seat | Work | Specialist | Standing | Qualifying | Current support |
|---|---|---|---|---|---|
| ts_6a26de82… | research / investigator | luna-investigator | ESTABLISHED | 46 | 38 |
| ts_12f6e0b0… | verification / reviewer | luna-reviewer | ESTABLISHED | 41 | 27 |
| ts_2dc12c03… | documentation / builder | opus-counsel | ESTABLISHED | 3 | 3 |
| ts_a00b3800… | research / builder | luna-investigator | RETAINED | 2 | - |
| ts_959e7138… | software_implementation / builder | opus-counsel | RETAINED | 2 | - |
| ts_2f35b604… | verification / reviewer | luna-investigator | RETAINED (since launch B's end) | 1 | - |
| ts_b6f1c94d… | architecture / builder | opus-counsel | RELEASED | - | 1 at release |

Three members hold six seats, three of them established. Two outside
specialists hold none.

For the architecture seat, the four facts section 30 asks for:
- **historical basis:** established on three designs by dec:f644c3cf…;
- **current basis:** one supported design (dem:1ae750c4…); the other two were
  rejected by review;
- **current standing:** RELEASED;
- **current qualifying support:** 1, below the threshold of 3.

## Section 25: where every assignment is

Each assignment has exactly one place. At the end of launch B:
- 0 occupying a specialist now;
- 0 done and waiting at the authority boundary;
- 11 kept as stranded history;
- 119 settled.

Availability reads only current occupancy. The scan reads every assignment
(ASSIGNMENT_OCCUPANCY: 130 PASS).

## What launch A found

- **A Luna session could not commit its change.** Codex's sandbox does not let
  a session write the main repository's `.git` folder, which a commit in a
  worktree needs (C27).
- **A question to the Engineer rewrote the unit's role**, so its retry became
  a different contract (C27; fixed in e2610d6, D-TF-120). The scan reads that
  retry as RETRY_CONTRACT FAIL (`authority.json`). It is the defect itself,
  kept on record.
- **A finding raised by mail was consumed before anyone owned it**
  (fnd:d6482fb9…; C32; fixed in ab83c06, D-TF-122).
- **The architecture seat stood on rejected work**, and was released (above).

## Regression

`regression-series-66173a9.log` (gate 20261127-roimpl-994): 34 failed, all 34
known by name (`known-failures-34.txt`), and 2,044 passed, in 1,185.92 s, under
CPython 3.8.10, at 66173a9 (tree 2d03e20a), 13:04:09Z to 13:23:56Z. Launch A
ran dacc2f1; the regression covers the final code.

## How it was produced

```
python verification/scan/package.py --scan <scans>/wo6-final-4 \
    --objective obj-auth-20261204083628 --repo C:/Users/dimas/swarm-coordinator \
    --out .verification/workforce-stewardship-proof \
    --regression-log regression-series-66173a9.log=<log> \
    --regression-gate <gate 20261127-roimpl-994> \
    --known-failures .verification/o18-proof/known-failures-34.txt
python verification/scan/audit.py --scan <scans>/wo6-final-4 \
    --out .verification/workforce-stewardship-proof/audit \
    --reasons .verification/authority-final-proof/audit/reasons.json
python verification/scan/validate.py --package .verification/workforce-stewardship-proof \
    --scan <scans>/wo6-final-4 --repo C:/Users/dimas/swarm-coordinator
```

The gates: the launch -930; the records and copies -978 and -988; the package
and the audit -999; the validation is the next gate.

The validation and seal ran after this README was written, so the manifest
covers it. Checked from Git:

```
git archive <commit> .verification | tar -x -C <tmp>
python verification/scan/validate.py --check-sealed <tmp>/.verification/workforce-stewardship-proof
```
