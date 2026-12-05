# Work order 6: the authority architecture, reviewed against its code and evidence

Section 38 of work order 6 asks 23 questions. Each answer names the code that
does it, at 66173a9 (the source of the work order came in baefcd5, e2610d6,
0d75b3a, 4c0d838 and ab83c06), and the evidence that shows it. The findings
this review and the launches turned up, and where each went, are at the end.

The rule the work order sets: **reasoning may ask for an effect; only an
authority object that already exists may allow it.**

## Publication

**1. What produces a PublicationRequest?**
The Taskforce, and only when a unit is ready: its sequence is VERIFIED, its
newest verified attempt proposed a commit, its run did not replace or retire
it, and, when the work needs a review before publication, an accepting review
exists. `Taskforce._request_publication` (src/intelligence/taskforce.py) asks
`PublicationAuthority.record_request` (src/autobot/publication_authority.py),
which checks the facts against the ledger and Git and records the request. The
request names the exact work and carries no power: nothing reads a request as
permission. Production: launch A2 recorded request
pq_c30486dfe20b820a3e2a4374eb10236f for sq_d04ade03 (candidate 1a2688a8). No
source covered it yet, so its evaluation said NO_MATCHING_AUTHORITY and the
unit waited at O19.

**2. What authority objects can satisfy one?**
Two kinds: an `OperatorPublicationAuthorization` entry that names exactly this
work, and a `StandingPublicationAllowance` whose rule covers it. They are
tried in a fixed order, the operator's first (`SOURCE_ORDER`). Nothing else
can: a request no source covers gets an evaluation that says why
(`NO_MATCHING_AUTHORITY`), once per distinct set of sources.

**3. How does a StandingPublicationAllowance get its authority?**
From configuration you froze: at each driver start,
`PublicationAuthority.establish_standing_allowance` reads the launch's frozen
configuration bytes back from the content store by their address, checks
their hash against the launch's recorded identity, and requires
`[deployment] self_update = true` and the same repository. The allowance binds
that configuration's hash, the repository (its root commits), the target ref,
the effect kind, the delegation (id and hash), the review requirement and 3
uses, and is valid for that launch only. A new launch makes a new allowance.

**4. How does an OperatorPublicationAuthorization get its authority?**
From your words. `engineer --authorize-publication SEQ [SEQ ...]
--operator-word TEXT` (src/intelligence/cli.py, `_operator_authorization`)
resolves each named sequence and records one authorization with your words and
one entry per sequence, before the run's first step. The bare flag, a missing
word, a sequence named twice, one already permitted, one its run replaced or
retired, or one with no verified commit are refused. A restart does not repeat
your word (`deployment.resume_argv` drops the flags). Production: launch B
recorded oa_ed85b0728dd1ee2d5cc7b9491d9debcc, with one entry, for sq_d04ade03
alone, while five sequences were VERIFIED. The other four got nothing.

**5. What exact data binds an authorization to work?**
Each entry binds the sequence, its verified attempt, the candidate commit, the
commit's tree, the repository (root commits), the target ref, the value the
ref must still have (expected old), and one permitted use. Its identity is a
digest of those fields with the authorization's, so the same words for the
same work give the same identity.

**6. How is a PublicationPermit derived?**
`PublicationAuthority.derive_permits`: for each request with no permit, the
first source that matches. An operator entry matches when every bound field
equals the request's and the entry is unused. The standing allowance matches
when the launch is its own, uses remain, the work is the standing objective's
(its own or received with a standing receipt), the repository, target and
expected old value hold (the ref is read from Git), the delegation is the
allowance's, every changed path is inside the delegation and outside the
delegation-excluded surfaces, and the required review (read again by the
authority plane, never taken from the request) accepted it. The permit
(Chapter 0's obj-22) names its request and its source, and is written with its
counter (obj-23) in one transaction and journaled. The same facts give the
same permit identity.

**7. What component consumes the permit?**
The Sequencer: `begin_commit` consumes the counter's one use when the effect
starts. Before that the Taskforce checks that the permit binds this attempt,
commit, target and expected old value (`PublicationAuthority.permit_covers`).

**8. What component performs the compare-and-swap?**
The effect plane: `git_executor`'s local update-ref, which moves the target
ref only if it still holds the expected old value. The EffectIntent (obj-25)
records the attempt, target, old and new values. Production: launch B's one
permit use moved swarm-coordinator's `main` from 2be7bbd to 1a2688a8 at
10:38:41Z. The commit adds one 8-line file and nothing else.

## Scope

**9. What delegation controls standing self-repair's reach?**
The ordinary DelegationContract (obj-00) the work's TaskContractRecord binds.
Its allowed paths are the reach; the production delegation allows `docs`,
`src/autobot` and `src/intelligence`.

**10. Which authority surfaces lie outside that delegation?**
`DELEGATION_EXCLUDED_AUTHORITY_SURFACES` (src/autobot/publication_authority.py):
the frozen surfaces of I-33 (the Sequencer, database, models, journal,
registry, principals, receipts, witnesses, the Chapter 3 schemas, the contract
library, Chapter 0's documents) and the publication policy's own code
(publication_authority.py, review_evidence.py, git_adapter.py,
git_executor.py, src/autobot/schemas, src/intelligence/review_policy.py). A
delegation reaches one of them only by naming it or a path inside it; a broad
prefix such as `src/autobot` does not.

**11. What path authorizes changes to those surfaces?**
The same path with another source: such a candidate is verified and its
request recorded; the standing allowance does not match it (the evaluation
says which surfaces); an operator authorization naming that exact sequence, or
a delegation written for that work, can. Tested by
`test_publication_authority.CaptureTests` and
`test_authority_scenario.StandingChainScenarioTests.test_a_surface_the_delegation_leaves_out_takes_your_word`.

## Reviews

**12. How are review facts grounded?**
A review may end with an evidence block of observations, each with a locator
(`git`: a path at a revision and a line range; `artifact`: a JSON pointer in a
stored object) and the quoted text or the sha256 of the exact bytes.
`review_evidence.ground_review` resolves each locator at the revision the
review was given (`git show REV:PATH`, the lines each ending in LF), compares
the bytes, and checks that each finding names observations that resolved.
The result is REVIEW_EVIDENCE_VALID or a named mismatch. The scan grounds each
review again on its own (`verify.rg_ground`). Production: launch B's review 1
(luna-reviewer) was REVIEW_EVIDENCE_VALID and review 2 (luna-investigator) was
REVIEW_EVIDENCE_MISMATCH, because three of its four observations were command
output no resolver reads. The scan's own grounding agreed with both. A VALID
result covers only what its locators name: review 1 carried command output in
an extra field nobody checks (C31).

**13. How are findings kept apart from observations?**
Observations are facts with locators; findings are interpretations that name
the observations they rest on, in their own block. Grounding checks the facts;
it does not judge the findings.

**14. How is the judgment kept apart from the evidence?**
The judgment line (`AUTOBOT_REVIEW_JUDGMENT`) stays the reviewer's reasoning.
Grounding decides only whether the review may govern: a review whose facts do
not hold stays on record, governs nothing
(`review_evidence.grounding_governs`), and its mismatch is admitted as a
finding (`verification_gap`, role `review_evidence_verifier`) for the
Engineer and the Delegator.

**15. How are two reviews in the same words kept apart?**
Each review fills a ReviewObligation whose identity binds the reviewed record,
the policy, the independence slot, the capability and role and the purpose
(`review_evidence.obligation`). The slot is the review unit's place among the
units that review the same unit, in the order they were made
(`review_policy.review_slot`), so a restart derives the same slot. The
obligation is written into the review's frozen prompt, so two reviews in the
same words compile to two contracts. Production: launch B's review-pub-auth-1
and review-pub-auth-2 had identical words, obligations in slots 1 and 2,
contracts sha256:3071c345… and sha256:04605e71…, and two sessions.

**16. How is reviewer independence shown?**
Under two-independent-reviews/v1, `query.review_authors` bars the change's
author, reviewers of the same record whose reviews are still running, and
reviewers whose reviews count. A reviewer whose finished review counts for
nothing (it judged nothing, or its evidence did not hold) is not yet counted
and may review again (D-TF-121, 4c0d838). The policy result then counts each
reviewer once. Each review's assignment, session, attempt, obligation,
grounding and judgment are recorded. Production: launch B's reviews were done
by luna-reviewer and luna-investigator, and neither made the change
(opus-counsel did). Launch B also showed the rule had been too strict: it
barred luna-investigator, whose review counted for nothing, so the policy's
missing review could never be staffed (C30).

## Workforce

**17. How does a review change a demonstration's current support?**
`seat_support.demonstration_support` reads, for each demonstration, the
review that governs that exact result: SUPPORTED (accepted),
REJECTED_BY_REVIEW, SUPERSEDED (replaced without a rejection), UNREVIEWED. The
demonstration's own record is never rewritten.

**18. How does a change in support reach stewardship?**
`seat_support.reconcile_seat_support`, at every driver start and before each
stewardship pass: for a seat that lost support it was acknowledged on, the
roster moves an ESTABLISHED seat below the threshold back to RETAINED (cause
`support_below_threshold`), one DEMONSTRATION_INVALIDATED trigger is minted
(its identity a digest of its kind, the before and after support and the
pair), and the change is recorded once. The planner then decides RETAIN or
RELEASE; the decision is validated against the frozen input and applied by
the roster. Production: the architecture seat ts_b6f1c94d (opus-counsel,
architecture/builder) was established on three designs, two of which reviews
had rejected before the seat was established. At launch A's start its current
support was 1, below the threshold of 3, so it went back to RETAINED and one
trigger asked the planner. At launch A's end the planner released it
(RELEASE_SPECIALIST, applied).

**19. How is a seat's historical establishment kept?**
Nothing is rewritten: the establishing decision, its demonstrations and the
seat's history stay as they were; reconciliation only adds history, a
trigger, the planner's reasoning and its result.

**20. How is a seat's current support derived?**
`seat_support.seat_support`: the seat's acknowledged demonstrations, each one's
current support, the independent ones that count (one per sequence and per
unit of work), compared with the threshold. The same facts give the same
result.

## Determinism and history

**21. How do restart and replay converge?**
Every new object has an identity that is a digest of its facts: requests
(`pq_`), allowances (`pa_`), authorizations and entries (`oa_`, `oe_`), permits
(`pp_`), evaluations (`pe_`), obligations (`ro_`), triggers (`trg:`). Each is
written with INSERT OR IGNORE under the Sequencer's lease and journal, so a
replay finds what it would write. Tested in each new test file's restart cases.

**22. How does expected-old protect publication order?**
Every request, entry and permit binds the value the target ref must still
have. The standing allowance reads the ref before deriving; the CAS moves the
ref only from that value. If anything moved the ref in between, the swap
fails, nothing is published (O20), and the unit can run again from the
branch as it is.

**23. How does the architecture keep old evidence while deriving the present?**
Corrections are appended, never edited; sealed packages stay byte-identical;
old permits stay as they were and read as granted before D-TF-110; old reviews
without an obligation govern as they did; a seat's history keeps its
establishment. What is current (a seat's support, an assignment's place, a
policy result) is derived from the records each time, never stored over them.
The final scan checks this: every earlier package reads back byte for byte from
Git, and the corrections register only grew (186 lines added, none removed).

## What the work order found, and where each finding went

| Finding | Where it went |
|---|---|
| Permits were bare counters with no permit object | C26; now derived objects (D-TF-110, D-TF-111) |
| A Luna session cannot commit in a Git worktree | C27; recorded, nothing built (the builder seat for source changes is an Opus session) |
| A question to the Engineer rewrote a unit's role, so its retry became another contract | C27; fixed in e2610d6 (D-TF-120) |
| Two schema tests were not run before commit A | C28; both fixed in 0d75b3a |
| The scan tools failed on the first real request | C29; fixed in 0d75b3a, with a test that reads a real request |
| The Delegator was told a counted review "stated no judgment" | C30; fixed in 4c0d838 (D-TF-121) |
| Staffing barred the reviewer a two-review policy needed | C30; fixed in 4c0d838 (D-TF-121) |
| A review fact about the whole commit has no locator | C31; open, nothing built |
| A finding raised by mail was consumed before anyone owned it | C32; fixed in ab83c06 (D-TF-122) |
| The work order's own commit A changes a frozen surface (db.py) | the scan's mechanism check fails D-TF-110 to D-TF-119 by design; an owner-controlled authority result |
