# Two independent reviews, both counted: the two-review policy satisfied in production

Work order 7, Phase 1.1. Work order 6 left the two-review policy PENDING in
production: one of launch B's two reviews counted for nothing (C30, C31). This
package shows the policy SATISFIED by a real run.

It is one objective, obj-rev2-20261204163508, run in two launches:

- **Launch C1** (ln_c3126f6fcb23ce80bf70626f90975087, code b628647) built the
  candidate. It recorded a PublicationRequest and waited at the authority
  boundary (O19), because no authority covered it yet.
- **Launch C2** (ln_9bd19438b5cc195fc070a896ed817765, code b628647) carried the
  operator's word for that one sequence. It derived the permit, published the
  candidate by compare-and-swap, and ran two reviews in identical words. The
  policy read both reviews as accepting and counted. The objective is FULFILLED.

## Result

- The request named the exact work and granted nothing (NO_MATCHING_AUTHORITY).
- One operator authorization named one sequence while five were VERIFIED. One
  permit was derived from it, for one use. That use moved swarm-coordinator's
  `main` from 1a2688a8 to a7477767. The other four VERIFIED sequences got
  nothing.
- Both reviews' evidence was grounded VALID: every fact each review cited was
  found, word for word, at the published commit.
- The two-review policy read two accepting reviews from two reviewers in two
  sessions, neither of them the author: **SATISFIED**.
- The objective is COMPLETE and FULFILLED (`fulfillment_status.json`).

This is the first SATISFIED review policy in production. The scan reads
REVIEW_POLICY_RESULT PASS after its era (1 record), so D-TF-116's and
D-TF-121's production checks now read PASS.

## How the package was made

`verification/scan/package.py` and `audit.py` at b628647 wrote the JSON
documents and `audit/`. `validate.py` at the same commit validated and sealed
them. They ran from the clean run checkout at b628647, because the series
checkout's scan tools carry uncommitted research changes.

The scan is `drv-20261204T173055Z-end`, launch C2's end scan: integrity
failures 0, and 161 of 161 planted faults caught across 80 check kinds.

The `.txt` files are byte copies of the records they are named for, with two
exceptions:
- `published-change-a7477767.txt` is `git show` of the commit without its
  author and date lines;
- `git-after.txt` is `git log` of `main`'s last three commits (hash, tree,
  parent, subject) after launch C2.

## Exact-work operator publication

| What | Record |
|---|---|
| VERIFIED sequences visible | 5: sq_1415819a…, sq_36d3f632…, sq_5c21c034…, sq_88f32bc3…, sq_ba4003727ef515c25099e4c08458129e (`publish-record.txt`) |
| Selected sequence | sq_ba4003727ef515c25099e4c08458129e, attempt at_ffbd96f3445fc2ac6bef389ba3c79ee9 |
| Candidate | commit a7477767c732ced95d52e73733f54b3c3b348c62, tree 50800831b6db6d974a015da787fb1e97b2a06a41; adds `docs/notes/two-review-policy.md` only (7 lines) |
| Repository, target, expected old | autobot, `refs/heads/main`, 1a2688a81bb431c93adaff1b20915fc635b4737f |
| PublicationRequest | pq_6791a35485d9d18687ab0c9691243b0e (launch C1, 16:45:12.874Z) |
| Evaluation before any word | pe_c2ec7abdf64a95ac4d84bce33996a1b3: NO_MATCHING_AUTHORITY (16:45:12.929Z) |
| Operator word | "Work order 7, Phase 1.1: \"Complete the satisfied two-independent-review proof\" and \"Run a harmless bounded production case through the corrected architecture.\"" |
| OperatorPublicationAuthorization | oa_524b16c66d14b144add772167833d5da, one entry oe_ab62cd6015b62788687493d54cd64b14 (17:07:00.251Z) |
| PublicationPermit | pp_1b3fe28c399f1361d7726ee213a88ba0, from OPERATOR_AUTHORIZATION, 1 use (17:07:04.629Z) |
| Permit states before | 5 counters, each 1 of 1 used: sq_290bd26f…, sq_c61ae119…, sq_d04ade03…, sq_d4f1590b…, sq_d6fd9660… |
| Permit states after | the same 5, and sq_ba400372… 1 of 1 used. The other four VERIFIED sequences have none. |
| EffectIntent | in_4ce6b9f6ce2ca739f84bfe8bcdd0aea0: HAPPENED, 1a2688a8 to a7477767 (17:07:04.633Z) |
| CAS | `main` moved from 1a2688a8 to a7477767 (`git-after.txt`) |
| Dependent release | both reviews were staffed at 17:07:30.186Z, after the publication |
| Fulfillment | FULFILLED |

## Two independent reviews in identical words

The objective gave both review units the same instruction, word for word. It
asked each reviewer to cite every fact as lines of the file at the commit, with
their exact text, and never command output or a fact about the whole commit.
That is what the grounding can check (the lesson of C31).

| | Review 1 | Review 2 |
|---|---|---|
| Sequence | sq_e728ad64efb0ede3ebfbd75a273abb21 | sq_059bdb0516cfb04813559e8b590f2484 |
| Reviewed record | sha256:94367a84… (the build's record) | the same |
| Task wording | identical | identical |
| ReviewObligation | ro_cd0e7fc71cabfa55bbf55e5ce330687f (slot 1) | ro_b3e6fa1d36212ba500a558aa4b7448d2 (slot 2) |
| Contract | sha256:11314d50… | sha256:ca3c8f6b… |
| Attempt (session) | at_c06966c44c3e75da1211a270d7f2529a | at_88c25e06fcad2cfa426ce1a161bf0bc1 |
| Reviewer | luna-investigator (sp_9a8d2ec4…) | luna-reviewer (sp_e6e6ac70…) |
| Author of the work | opus-counsel (sp_1b5a69b5…), neither reviewer | |
| Evidence | 8 line locators at a7477767, all found | 7 line locators at a7477767, all found |
| Grounding | REVIEW_EVIDENCE_VALID | REVIEW_EVIDENCE_VALID |
| Judgment | ACCEPT | ACCEPT |
| Full result | `review-1-result.txt` | `review-2-result.txt` |

Review policy two-independent-reviews/v1 read both slots as ACCEPTED, with no
review missing and no slot open: **SATISFIED** (17:30:34.860Z, binding
sha256:063c875d…). Semantic completion followed that result.

## What the scan reads

From `scan-summary-drv-20261204T173055Z-end.txt` (PASS / FAIL / OPEN /
NOT_APPLICABLE, over the whole ledger):

| Check | Reading | After the era |
|---|---|---|
| REVIEW_POLICY_RESULT | 1 / 0 / 0 / 0 | PASS (1) |
| REVIEW_EVIDENCE_GROUNDING | 4 / 0 / 0 / 0 | PASS (4: launch B's two and these two) |
| REVIEW_OBLIGATION | 4 / 0 / 0 / 0 | PASS (4) |
| PUBLICATION_REQUEST | 2 / 0 / 0 / 0 | PASS (2) |
| PUBLICATION_AUTHORITY_SOURCE | 2 / 0 / 0 / 0 | PASS (2) |
| PUBLICATION_AUTHORIZATION_BINDING | 2 / 0 / 0 / 0 | PASS (2) |
| PUBLICATION_PERMIT_DERIVATION | 2 / 4 / 0 / 0 | PASS (2); the 4 FAIL are the bare counters made before the era (C26) |

`audit/requirement_reconciliation.md` gives every requirement row's current
verdict with its reason: 34 PASS, 3 PASS_FOR_NEW_WORK, 3 OPEN and 14 FAIL.
D-TF-121 now reads PASS. D-TF-110 to D-TF-119 read FAIL because their
mechanism check fails by design: their commit changes the authority kernel,
which is the owner's, never a self-repair. D-TF-112's production check is also
still OPEN, because no standing permit existed yet (Phase 1.2 is its case).
D-TF-73, D-TF-77, D-TF-88 and D-TF-90 read FAIL on older records that stay as
they are.

## What this launch found

Nothing new. Both launches ran as planned. Launch C1's end scan
(`scan-summary-drv-20261204T164533Z-end.txt`) read integrity failures 0 and
160 of 160 planted faults caught.

## Regression

`regression-series-66173a9.log` (gate 20261127-roimpl-994): 34 failed, all 34
known by name (`known-failures-34.txt`), and 2,044 passed, in 1,185.92 s, under
CPython 3.8.10, at 66173a9 (tree 2d03e20a). The launches ran b628647. The
only commits between the two add sealed packages (7be60d6, b628647); nothing
under `src`, `tests`, `verification` or `config.toml` changed (gate
20261127-roimpl-1046).

## How it was produced

```
cd <run checkout at b628647>
python verification/scan/package.py --scan <scans>/drv-20261204T173055Z-end \
    --objective obj-rev2-20261204163508 --repo C:/Users/dimas/swarm-coordinator \
    --out <series>/.verification/two-review-production-proof \
    --regression-log regression-series-66173a9.log=<log> \
    --regression-gate <gate 20261127-roimpl-994> \
    --known-failures .verification/o18-proof/known-failures-34.txt
python verification/scan/audit.py --scan <scans>/drv-20261204T173055Z-end \
    --out <series>/.verification/two-review-production-proof/audit \
    --reasons <series>/.verification/two-review-production-proof/audit/reasons.json
python verification/scan/validate.py --package <series>/.verification/two-review-production-proof \
    --scan <scans>/drv-20261204T173055Z-end --repo C:/Users/dimas/swarm-coordinator
```

The gates: launch C1 -1018 and its end scan -1021; launch C2 -1027 and its end
scan -1036; the staged copies -1043 and -1044; the package and the audit -1045;
the regression check -1046; the validation is the next gate.

The validation and seal ran after this README was written, so the manifest
covers it. Checked from Git:

```
git archive <commit> .verification | tar -x -C <tmp>
python verification/scan/validate.py --check-sealed <tmp>/.verification/two-review-production-proof
```
