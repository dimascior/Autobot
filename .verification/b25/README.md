# B25 evidence: a revision cites what its reviewer is given

Collected for the B25 commit, at the operator's words ("Fix citation gap
first", then "Finish B25 ... Then I commit B25, and push", 2026-11-29).

The defect came from pilot 4's sixth review. Review 6 (sequence
sq_45ebcf7c..., Codex session 01a22666-ae8e-7902-875a-046e5a975a2d) ended
REJECT at 2026-11-29T10:01:26Z, after the driver had stopped, so authority
has not collected it. Its result is in AutoSwarm's
`calls/call_5fdddd43aec1f89c2242289123f3ccca/result.json`. One of its four
corrections: C4 states record 303583's historical physical state on the
strength of "Review 4". Synthesis 6 was given that review as a revision
input (D-TF-70). A review of the unit's result is given only that result
and the accepted results it rests on, so review 6 could not check the
claim.

| File | What it is |
|---|---|
| `regression-roimpl-230.log` | The full `tests/autobot` regression of cef942b's code with B25's four files copied in, run in the generated tree `C:\Users\dimas\b24-tree` beside the repository (gate 20261127-roimpl-230): 31 failed, exactly `.verification/stewardship-trigger/known-failures-31.txt`, and 1464 passed. It ran in the background, so this is its only copy (copied at roimpl-232). |

The focused suites with B25's two tests passed, 182 (gate roimpl-229).

Not yet here: B25 in production. Revision 7 is the first unit to run on
it.

Correction (2026-11-29, after the merge): this README first said that
`verification/b23_verify.py` could check whether revision 7's inputs note
carries the citation rule, and whether its result still cites a review.
The verifier committed with B25 (cd6c713) had no such check. The tools'
v2, at the operator's "Yes, extend it", adds both checks as row D-TF-73.
A revision dispatched after B25's commit must have the rule in its inputs
note, and its accepted result must name no review: each line naming one
is listed. A control run with B25's era moved back to B23's boundary
lists 28 such lines in synthesis 5's result and 16 in synthesis 6's,
among them the "Review 4" line review 6 rejected.
