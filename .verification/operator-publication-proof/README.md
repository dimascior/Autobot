# One exact sequence published on the operator's word, and its two reviews

Work order 6, sections 27, 28 and 29, in production. This package is one
objective, obj-auth-20261204091410, run twice:

- **Launch A2** (ln_d5ad81d6dd0a741d7351db5774916006, code e2610d6) built the
  candidate. It recorded a PublicationRequest and waited at the authority
  boundary (O19), because no authority covered it yet.
- **Launch B** (code 0d75b3a) carried the operator's word for that one
  sequence. It derived the permit, published the candidate by compare-and-swap,
  and ran two reviews in identical words under a two-review policy.

The work order suggested four packages for these claims (a request proof, an
operator proof, a grounding proof and an obligation proof). They are all
records of one objective and one run, so they are one package here, with one
section per claim.

## Result

- The request named the exact work and granted nothing.
- One operator authorization named one sequence while five were VERIFIED. One
  permit was derived from it. Its one use moved swarm-coordinator's `main` from
  2be7bbd to 1a2688a8. The other four VERIFIED sequences got nothing.
- Review 1's evidence was grounded VALID. Review 2's was not: three of its four
  observations were command output, which nothing can check (C31).
- The two-review policy read both reviews and stayed PENDING. The run could not
  get the missing review, for two reasons that 4c0d838 fixed (C30, D-TF-121).
  The run ended COMPLETED_WITH_RETIRED_UNITS, not FULFILLED.

`verification/scan/package.py` and `audit.py` at 66173a9 wrote the JSON
documents and `audit/`; `validate.py` at the same commit validated and sealed
them. The final scan is wo6-final-4. The `.txt` files are byte copies of the
records they are named for, with three exceptions:
- `driver-console.txt` is the Driver terminal's buffer, saved as UTF-8;
- `published-change-1a2688a8.txt` is `git show` of the commit without its
  author and date lines;
- `git-after.txt` is `git log` and `git show --stat` of `main` after launch B.

## Section 27: exact-work operator publication

| What | Record |
|---|---|
| VERIFIED sequences visible | 5: sq_1415819a…, sq_36d3f632…, sq_5c21c034…, sq_88f32bc3…, sq_d04ade0323bde8c1e6f31e0b04ef5aca (`publish-check-2.txt`) |
| Selected sequence | sq_d04ade0323bde8c1e6f31e0b04ef5aca, attempt at_ae10819b3e437faba4dec3fe3e8a05d7 |
| Candidate | commit 1a2688a81bb431c93adaff1b20915fc635b4737f, tree c864ca7b8251273b8bf9112c4f3f063d1d0241d8; adds `docs/notes/publication-authority.md` only |
| Repository, target, expected old | autobot, `refs/heads/main`, 2be7bbd1dfe83bccbaeacc6eef9393e613a76d53 |
| PublicationRequest | pq_c30486dfe20b820a3e2a4374eb10236f (launch A2, 09:23:39.233Z) |
| Evaluation before any word | pe_815381ac4ee7119bbbe07ae86a521828: NO_MATCHING_AUTHORITY |
| Operator word | "Work order 6, section 27: \"Create an explicit operator authorization for one exact sequence.\"" |
| OperatorPublicationAuthorization | oa_ed85b0728dd1ee2d5cc7b9491d9debcc, one entry oe_265b66f810f3425f433e98e0a6a13e9b (10:38:32.271Z) |
| PublicationPermit | pp_c579be16d56f961ccb86c652b204fc32, from OPERATOR_AUTHORIZATION, 1 use (10:38:35.309Z) |
| Permit states before | 4 counters, all made before work order 6 (sq_290bd26f…, sq_c61ae119…, sq_d4f1590b…, sq_d6fd9660…), each 1 of 1 used |
| Permit states after | the same 4, and sq_d04ade03… 1 of 1 used. The other four VERIFIED sequences have none. |
| EffectIntent | in_165c0ab847ba1278432cea4bccd96335: HAPPENED, 2be7bbd to 1a2688a8 |
| CAS | `main` moved from 2be7bbd to 1a2688a8 at 10:38:41Z (`git-after.txt`) |
| Dependent release | the two reviews were released by the publication (10:38:51.131Z) |
| Fulfillment | COMPLETED_WITH_RETIRED_UNITS (see "What this launch found") |

The scan reads all of it: PUBLICATION_REQUEST, PUBLICATION_AUTHORITY_SOURCE,
PUBLICATION_AUTHORIZATION_BINDING and PUBLICATION_PERMIT_DERIVATION each PASS
for this objective (`authority.json`).

## Section 28: grounded review evidence

Review 1 (sq_4e110413c5c2156afade837fb309a2a7, luna-reviewer,
sp_e6e6ac70dbb917bdcf9124b3d0bd45ee) gave one observation: lines 1 to 8 of
`docs/notes/publication-authority.md` at 1a2688a8, with their exact text. The
grounding resolved the locator at the reviewed commit, compared the bytes, and
recorded REVIEW_EVIDENCE_VALID. Its judgment was ACCEPT. The full result is
`review-1-result.txt`.

One limit, recorded in C31: review 1 also carried command output in an extra
field that the grounding does not read. VALID covers only what the locator
names.

The adversarial cases (a wrong path, a wrong range, a quote that is not there,
an earlier or later revision, a finding resting on nothing) are tests, not
production: `tests/autobot/test_review_evidence.py`, `GroundingTests`.

## Section 29: two independent reviews in identical words

| | Review 1 | Review 2 |
|---|---|---|
| Reviewed record | sha256:4999e819… | the same |
| Task wording | identical | identical |
| ReviewObligation | ro_636ce0d13154cdcf42ec90ae057b694d (slot 1) | ro_d7a2a12f584ad24aece79337a1a1081b (slot 2) |
| Contract | sha256:3071c345… | sha256:04605e71… |
| Attempt (session) | at_a98453c156139fe837f972a667f8542f | at_3e4dbedc4ef66f82e4c06a4526033fc8 |
| Reviewer | luna-reviewer (sp_e6e6ac70…) | luna-investigator (sp_9a8d2ec4…) |
| Author of the work | opus-counsel (sp_1b5a69b5…), neither reviewer | |
| Grounding | REVIEW_EVIDENCE_VALID | REVIEW_EVIDENCE_MISMATCH |
| Judgment | ACCEPT | ACCEPT (counts for nothing) |

Review policy two-independent-reviews/v1 read both and gave PENDING: one
counted accepting review, one more needed. Semantic completion followed that
result: the change was never accepted under the policy.

A satisfied two-review policy is shown production-equivalent, by the tests
`TwoReviewDrivenTests` in `tests/autobot/test_review_evidence.py`. One of them,
`test_a_reviewer_whose_review_counted_for_nothing_reviews_again`, is exactly the
case launch B needed.

## What this launch found

- **The Delegator was told something false.** The O12 message said review 1
  "stated no judgment" when it had judged ACCEPT and counted.
- **Staffing barred the reviewer the policy needed.** It barred every earlier
  reviewer of the record, including luna-investigator, whose review counted for
  nothing. Reviews 3 to 5 could not be staffed, and reviews 6 to 8 were refused
  when the contracts budget ran out. The build unit was retired.

Both are fixed in 4c0d838 (C30, D-TF-121). The scan of launch A2's end failed
on the scan tools' own code (`scan-runner-drv-20261204T092358Z-end.txt`,
fixed in 0d75b3a, C29).

## Regression

`regression-series-66173a9.log` (gate 20261127-roimpl-994): 34 failed, all 34
known by name (`known-failures-34.txt`), and 2,044 passed, in 1,185.92 s, under
CPython 3.8.10, at 66173a9 (tree 2d03e20a), 13:04:09Z to 13:23:56Z. The launches
ran 0d75b3a; the source changed after it only in 4c0d838 and ab83c06, which
the regression covers.

## How it was produced

```
python verification/scan/package.py --scan <scans>/wo6-final-4 \
    --objective obj-auth-20261204091410 --repo C:/Users/dimas/swarm-coordinator \
    --out .verification/operator-publication-proof \
    --regression-log regression-series-66173a9.log=<log> \
    --regression-gate <gate 20261127-roimpl-994> \
    --known-failures .verification/o18-proof/known-failures-34.txt
python verification/scan/audit.py --scan <scans>/wo6-final-4 \
    --out .verification/operator-publication-proof/audit \
    --reasons .verification/authority-final-proof/audit/reasons.json
python verification/scan/validate.py --package .verification/operator-publication-proof \
    --scan <scans>/wo6-final-4 --repo C:/Users/dimas/swarm-coordinator
```

The gates: the launches -930 to -958 (A2 -942, B -957); the records and copies
-972, -978, -986 to -988; the package and the audit -997; the validation is the
next gate.

The validation and seal ran after this README was written, so the manifest
covers it. Checked from Git:

```
git archive <commit> .verification | tar -x -C <tmp>
python verification/scan/validate.py --check-sealed <tmp>/.verification/operator-publication-proof
```
