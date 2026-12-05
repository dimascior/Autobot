# The five chains of work order 6, section 40

Section 40 says the work is complete when the repository shows five chains.
Each step below names the record that shows it. "Production" means the live
ledger, read by the final scan (wo6-final-4). "Test" means a test that runs
the real Sequencer, Taskforce and local CAS over a real repository.

## 1. Standing self-repair

| Step | Where it is shown |
|---|---|
| Autobot defect, Engineer diagnosis | production, work order 5: `.verification/self-repair-proof` (the Engineer read Autobot's own objective admission against D-TF-95 and found two unmet parts) |
| ObjectiveCandidate, fix objective | production, work order 5: obj-cand-c00be70f04329bac, promoted to a fix objective (`.verification/self-repair-proof`, `.verification/self-deployment-proof`) |
| Taskforce execution, verified candidate | production, work order 5; test: `test_authority_scenario.StandingChainScenarioTests` |
| Independent grounded review | test: the same scenario, two reviews grounded VALID under two-independent-reviews/v1 |
| PublicationRequest | test: the same scenario (it names the exact work and carries no power) |
| StandingPublicationAllowance | test: the same scenario (established from the frozen configuration's `self_update`) |
| Deterministic permit derivation, PublicationPermit | test: the same scenario (source STANDING_ALLOWANCE, scope holds, policy SATISFIED) |
| Sequencer, EffectIntent, CAS | test: the same scenario (one intent HAPPENED; `main` moved) |
| Deployment, corrected runtime evidence | test: the same scenario (`self_update` moves the deployed checkout; the restarted runtime records its fix's tests) |

The honest limit: no production launch of work order 6 ran with `self_update`
on, so the new objects of this chain (request, allowance, derived permit) have
not yet run it in production. Work order 5 ran the whole chain in production
(`.verification/self-repair-proof`, `.verification/self-deployment-proof`),
with the permit as a bare counter (C26).

## 2. Operator publication

| Step | Production record (launch B; `.verification/operator-publication-proof`) |
|---|---|
| The operator selects one exact sequence | sq_d04ade0323bde8c1e6f31e0b04ef5aca, while five were VERIFIED |
| OperatorPublicationAuthorization | oa_ed85b0728dd1ee2d5cc7b9491d9debcc, one entry |
| The exact PublicationRequest | pq_c30486dfe20b820a3e2a4374eb10236f |
| Candidate binding | commit 1a2688a8…, tree c864ca7b… |
| Repository, target and expected-old binding | autobot, `refs/heads/main`, 2be7bbd… |
| PublicationPermit | pp_c579be16d56f961ccb86c652b204fc32 (one use) |
| EffectIntent | in_165c0ab847ba1278432cea4bccd96335 (HAPPENED) |
| CAS | `main` moved from 2be7bbd to 1a2688a8 at 10:38:41Z |

## 3. Review

| Step | Production record (launch B, review 1) |
|---|---|
| Review obligation | ro_636ce0d13154cdcf42ec90ae057b694d (slot 1) |
| Exact reviewed record | sha256:4999e819… (the build at 1a2688a8) |
| Factual observations | o1: lines 1 to 8 of `docs/notes/publication-authority.md`, quoted |
| Deterministic grounding | REVIEW_EVIDENCE_VALID; the scan's own grounding agrees |
| Engineering findings | none stated (an empty findings block) |
| Semantic judgment | ACCEPT |
| Review-policy result | PENDING under two-independent-reviews/v1 (review 2 counted for nothing) |
| Semantic completion | the change was not accepted under the policy; the unit was retired |

The other outcomes (a grounded ACCEPT governs completion; a grounded REJECT
governs a revision; a mismatch governs nothing and is reported) are tests:
`test_review_evidence.GroundedReviewDrivenTests`.

## 4. Independent reviews

| Step | Production record (launch B) |
|---|---|
| One reviewed record | sha256:4999e819… |
| R1 and R2, in identical words | review-pub-auth-1 and review-pub-auth-2 |
| Distinct obligation identities | ro_636ce0d1… (slot 1), ro_d7a2a12f… (slot 2) |
| Distinct assignments and sessions | at_a98453c1… and at_3e4dbedc…, two contracts (3071c345…, 04605e71…) |
| Independently grounded judgments | VALID + ACCEPT; MISMATCH + ACCEPT |
| The review policy evaluates both | PENDING: one counted, one more needed |

A satisfied policy is a test: `TwoReviewDrivenTests`, including
`test_a_reviewer_whose_review_counted_for_nothing_reviews_again`, the case
launch B could not finish before 4c0d838 (C30).

## 5. Organizational learning

| Step | Production record (launch A; `.verification/workforce-stewardship-proof`) |
|---|---|
| Historical CapabilityDemonstration | dem:1ae750c4…, dem:7e6e3d8a…, dem:c6a73860… (the seat's establishment, 2026-11-28) |
| Later governing semantic review | the reviews that rejected dem:7e6e3d8a… and dem:c6a73860… |
| Current support derivation | 1 counted of 3 (seat-current-support/v1) |
| Support change | ESTABLISHED to RETAINED, support_below_threshold |
| StewardshipTrigger | trg:b6025f9f73370014c56f880e85aad0bb8524617bf527e33eed8fc6978207380e |
| Organizational planner | srn:ddf3c607… |
| Durable decision | dec:9b27248b…: RELEASE_SPECIALIST, applied |
| Current seat state | RELEASED |
