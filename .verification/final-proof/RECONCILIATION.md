# Reconciliation (work order 5, sections 12 to 18)

Every reading is of the final scan, drv-20261204T015353Z-end (generation
`gen:sha256:884f452c58fa36818aa016d2dd63c87ffab81e38855b70cae0c3ba4704f7caa9`,
`scan-summary-drv-20261204T015353Z-end.txt`), unless a record is named. The
whole ledger of requirements is in `audit/requirement_reconciliation.md`.

## Section 12: the Coordinator's constraint count, and the self-repair's target

| Asked | Found |
|---|---|
| does the source still have the defect | no: e5c7a32 (2026-12-02T16:46:05Z) counts the constraints, not the characters of their text (`src/intelligence/coordinator.py:138-141`) |
| does `faf47972` apply | no: `git apply --check` refuses it at `coordinator.py:126` (gate 20261127-roimpl-895) |
| are its tests still valid | they test the same rule, which the series keeps; its source change is the part that no longer fits |
| did newer code supersede it | yes: e5c7a32, and the Coordinator now routes from the objective's own declaration (D-TF-84), so production does not use that policy to route |

So the target of the self-repair is the next smallest real defect the records
show: D-TF-95. A completed objective hid a problem that came back
(candidate oc_e2781e7b… LINKED to a COMPLETE objective, 2026-12-03). It is in
one small module, its rule is deterministic, and a test can decide it.

## Section 13: D-TF-90

Production's first relation after D-TF-90's era (2026-12-02T19:18:08Z) was
made by the first Engineer review run at 2026-12-03T08:44:16.415Z, on code
fdd8139 (which holds f0c3c6e): candidate `oc_ff48e109…`, DISCOVERED_BY, MINTED
as `obj-cand-c237ab4d7da6e644` (DIRECT). `objective-relation-proof` has it.

| | DISCOVERED_BY | REQUIRED_BY |
|---|---|---|
| relations after the era | four: obj-eng-20261203081704 → obj-cand-c237ab4d7da6e644 (and a second, from obj-eng-20261203123216); obj-rec-20261203222208 → obj-cand-8ab197953290f8b7; obj-rec-20261204001238 → obj-cand-8ab197953290f8b7-r2 | two: obj-sr-20261203164817 → obj-cand-67febadee8a11794; obj-sr-20261203201758 → obj-cand-c00be70f04329bac |
| what it does to the parent's fulfillment | nothing: the parent names no required objective | the parent's run reads AWAITING_REQUIRED_OBJECTIVES; `fulfillment_status.json` then states what became of the required objective |

OBJECTIVE_RELATION: before PASS (1), after PASS (6). D-TF-90: mechanism, fix
and proof PASS.

## Section 14: a link to a completed objective

The meaning, as the code now keeps it (f4636ae, D-TF-95):

| Case | What happens |
|---|---|
| the same problem, its objective still open | LINKED to that objective |
| the same problem reported again, with evidence admitted after its objective completed | new work: MINTED as the problem's next objective (`-r2`, `-r3`), with a row of `objective_recurrences` naming the completed objective, when it completed and the finding that came after |
| the same problem reported again, only on older evidence | LINKED to the completed objective; the decision says its result is reused |

Production: `recurrence-proof` (rc_962aa0b4164903ea9365fe43c869bb5e).
OBJECTIVE_RECURRENCE: before FAIL (1), after PASS (1).

## Section 15: the two source commits without rows

| Commit | Changed files | Behavior | Decision basis | Tests | Production evidence | Requirement |
|---|---|---|---|---|---|---|
| `1f42359` (2026-12-01 09:15 -05:00, "How the Taskforce speaks") | `cli.py`, `closure.py`, `driver.py`, `orchestrator_policy.py`, `outcomes.py`, `problems.py`, `taskforce.py`, `workforce.py`, `test_taskforce_voice.py` | Capacity by pool in the Delegator's view; O17 "waiting for staffing"; the spent-budget closing (a unit retired while it waited on a spent budget counts as refused for budget, so the run closes LIMIT_EXHAUSTED); a seat's read-only record (`taskforce --seat`) | PROP-46, PROP-47 (DEC-56, DEC-57); design revision 3 §24.3–24.4; work order 2026-12-01 phase 8 | `tests/autobot/test_taskforce_voice.py` (12); gates 20261127-roimpl-413 to -415 | The spent-budget closing is read by D-TF-75's `FULFILLMENT_RECORDED`: the verifier's `budget_exhaustion` (verify.py, "D-TF-75 with PROP-46") counts APPLIED RETIRE_UNIT decisions of O17 units naming a spent budget. FULFILLMENT_RECORDED after PASS (19) | **Already covered by D-TF-75** (the closing). O17, the capacity view and the seat record are supporting implementation: views and an outcome shown to the Delegator, with no ledger effect of their own (I-46). No row is missing. |
| `71a57f9` (2026-12-01 09:49 -05:00, "The Delegator's mail") | `cli.py`, `driver.py`, `mail.py`, `orchestrator.py`, `orchestrator_policy.py`, `runtime.py`, `test_delegator_mail.py` | Pace and deadline signals from the driver; the Delegator's mailbox; SEND_MESSAGE and ACKNOWLEDGE, validated before they apply; settings fixed at a run's first contract (I-48) | PROP-33, PROP-34, PROP-40 (DEC-44, DEC-45, DEC-50); design revision 3 §5, §6, §12, §16 | `tests/autobot/test_delegator_mail.py` (10); gates -419 to -421 | D-TF-82's eight mail readings (`MAIL_CHAIN`, `MAIL_BINDING`, `MAIL_POLICY`, `MAIL_LIFECYCLE`, `MAIL_NOTICE`, `MAIL_READ`, `MAIL_REPLY`, `MAIL_FORWARD`) read every message of the organization, the Delegator's mailbox and the driver's signals among them: PASS after its era (65, 65, 48, 65, 18, 40, 37 and 4 messages) | **Already covered by D-TF-82**: the row's own `before` expectation names it ("the mail of cf27fa9 and 71a57f9 reached only the Delegator"). No row is missing. |

## Section 16: the historical rows

| Requirement | Historical defect | Era | Applicable observations | Current result | Reason |
|---|---|---|---|---|---|
| D-TF-69 | Ten sessions made a terminal of their own instead of finding the one lent to them | from 2026-11-29T04:13:00Z (B23) | TERMINAL_CLAIM: 66 lent sessions after the era; 9 more are not applicable (C11) | **PASS_FOR_NEW_WORK** | 60 of the 66 belong to objectives begun after the era and PASS. The other 6 are sessions of pilot 4 (`obj-eng-20261128195156`), begun before it and resumed on each tree from B23 to B25: those FAIL. CONTRACT_MARK reads 114 units, consistent: it applies to contracts that carry the terminal clause (governed READ_ONLY work). |
| D-TF-71 | Sessions read `.autobot/TERMINAL.md` instead of `.autobot/inputs/TERMINAL.md` | from 2026-11-29T14:09:52Z (B24) | TERMINAL_CLAIM 62, TERMINAL_EXACT_PATH 63; 9 and 8 not applicable | **PASS** | It judges a lent session that used a terminal. One that used none is NOT_APPLICABLE and is named beside the row (C11). |
| D-TF-70 | Revisions lost corrections; a revision read other inputs | from 2026-11-29T04:13:00Z (B23) | REVISION_SELECTION 11, INPUTS_AS_ACCEPTED 11, INPUTS_READ 11, CORRECTIONS_CARRIED 16 | **PASS_FOR_NEW_WORK** | Of objectives begun after the era: 8, 8, 8 and 12, all PASS. The failures after the era are pilot 4's. |
| D-TF-72 | Staged parts too long to read whole | from 2026-11-29T14:09:52Z (B24) | STAGED_PARTS 47, INPUTS_READ 9 | **PASS_FOR_NEW_WORK** | Of objectives begun after the era: 45 and 8, all PASS. The failure is pilot 4's. |
| D-TF-73 | A revision's result named the review's judgment | from 2026-11-29T15:51:55Z (B25) | RESULT_NAMES_NO_REVIEW 9 (8 of new objectives) | **FAIL** | Two lines of two sessions: pilot 4's `at_3622a9fd…`, and line 12 of `at_64c84dd2340bcc531cd7e899584ff000`, the first self-repair's third build. The note that forbids it was in both contracts. A note cannot bind a session, and the reviewer judged the commit itself, so nothing was decided on that line. It stays FAIL. |
| D-TF-77 | Route identity lost when a session's gate ids collided with an earlier reviewer's | from 2026-12-01T06:26:05Z | ROUTE_INSTRUCTIONS 54, ROUTE_IDENTITY 54 | **FAIL** | ROUTE_INSTRUCTIONS: 54 PASS. ROUTE_IDENTITY: 51 PASS, and three sessions FAIL (`at_0b6b7ed2a2500719bd5b29e880b248a2`, `at_4a70f5007ca0253ca871eb380929a2bf`, `at_c352cad157ef39420754435d7e7e7caf`), all of before D-TF-99 (926d37c) gave every session its own gate ids. They stay as records; every later session's route identity holds. |

The two FAIL rows are not hidden and not repaired: each failure is a record
that nothing may change, and neither points at code that still has the fault.
D-TF-73's is a rule that a note carries, and a note can be ignored.

## Section 17: the O18 retry

`o18-retry-proof`. The run's own code is 8392b3b; C24 closes C7's "no
production run has retried an O18 unit".

## Section 18: DIRECT

Architectural scope fact: the Coordinator's DIRECT unit carries no work profile
and compiles READ_ONLY (`workstream_bridge.py:70`); only a planner's profile
makes work source-modifying. So DIRECT cannot naturally make
SOURCE_MODIFYING work, and its publication-related states are derived by test.

- `tests/autobot/test_direct_scope.py` (3 tests) shows the scope. A DIRECT run's
  publication wait is derived by `test_publication_wait.py`
  (`test_a_direct_run_waits_without_a_delegator_outcome`).
- In production: `.verification/direct-proof` (obj-direct-20261203053905), and
  three more DIRECT objectives since then, each with no Engineer.Planning and no
  Delegator: their one unit is judged by Engineer.Assessment, staffed and
  accepted (`obj-cand-c237ab4d7da6e644`, `obj-cand-8ab197953290f8b7`,
  `obj-cand-8ab197953290f8b7-r2`). `audit/fulfillment_audit.md` reads all four
  FULFILLED with no planner.
