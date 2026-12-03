# Work order 4: requirement reconciliation and final review

The readings are those of the final generation, `drv-20261203T055735Z-end`
(`gen:sha256:52375505…`, made by d78b00c), in `requirement_results.json` and
`scan-summary-drv-20261203T055735Z-end.txt`. The class of each row follows
work order 4, section 9.

Classes:
- **PASS**: current PASS.
- **BEFORE**: a historical BEFORE defect, which demonstrates the defect.
- **ERA**: historical era evidence.
- **ACTIVE**: an active current defect.
- **OPEN**: current OPEN, with its reason.
- **N/A**: NOT_APPLICABLE.

## Every row

| Row | Mechanism / fix / proof | Class | Evidence |
|---|---|---|---|
| D-TF-69 (B23) | PASS / FAIL / PASS | ERA, and OPEN for CONTRACT_MARK | See note 1. |
| D-TF-70 (B23) | PASS / FAIL / PASS | ERA | INPUTS_READ fails after the era for three sessions (`at_74d0f234…`, `at_3622a9fd…`, `at_a9c59772…`). CORRECTIONS_CARRIED fails for two revisions (`prop:01c0847f…`, `prop:16fe7269…`), which did not carry C8. All are of `obj-eng-20261128195156` (pilot 4, 2026-11-28). REVISION_SELECTION after PASS. |
| D-TF-71 (B24) | PASS / FAIL / PASS | OPEN | TERMINAL_CLAIM after PASS. TERMINAL_EXACT_PATH: see note 2. |
| D-TF-72 (B24) | PASS / FAIL / PASS | ERA | STAGED_PARTS after PASS. INPUTS_READ fails after the era for `at_3622a9fd…` (pilot 4, 11-28). |
| D-TF-73 (B25) | PASS / FAIL / PASS | ERA | NOTE_MARK era-consistent PASS. RESULT_NAMES_NO_REVIEW fails after the era for `at_3622a9fd…` (pilot 4, 11-28). |
| D-TF-74 (B26) | PASS / PASS / PASS | PASS, BEFORE shown | CORRECTIONS_LEDGER before FAIL, after PASS. |
| D-TF-75 (B26) | PASS / PASS / PASS | PASS, BEFORE shown | FULFILLMENT_RECORDED before FAIL, after PASS. |
| D-TF-76 (B26) | PASS / PASS / PASS | PASS | SCAN_LIFECYCLE after PASS (124 items). |
| D-TF-77 | PASS / FAIL / PASS | OPEN | ROUTE_INSTRUCTIONS after PASS (27). ROUTE_IDENTITY fails for one session after the era: `at_0b6b7ed2…`, the second mail proof's `review_runbook_sections_2`. The gate refused all seven of its commands because an earlier reviewer had used its gate ids (`.verification/mail-proof-2`). The other 26 PASS, the DIRECT session among them, with 0 refusals. The id choice is the Luna session's, the refusal text is the Helios gate's, and what the Engineer is shown is Autobot's; each is a follow-up. |
| D-TF-78 | PASS / PASS / PASS | PASS | PART_CHAIN after PASS. |
| D-TF-79 | PASS / PASS / PASS | PASS | END_STATE_CONVERGED after PASS (7), the DIRECT run among them. |
| D-TF-80 | PASS / PASS / PASS | PASS | LAUNCH_IDENTITY after PASS (10). |
| D-TF-81 | PASS / PASS / PASS | PASS, BEFORE shown | ENVIRONMENT_EVIDENCE and ENVIRONMENT_DIAGNOSIS before FAIL (B26's three halts), after PASS (9). It read fix OPEN at the start of the work order (C9). |
| D-TF-82 | PASS / PASS / PASS | PASS | The eight mail checks after PASS (60 messages). |
| D-TF-83 | PASS / PASS / PASS | PASS, BEFORE shown | MAIL_ANSWER_READ before FAIL (4), after PASS (3). |
| D-TF-84 | PASS / PASS / PASS | PASS, BEFORE shown | OBJECTIVE_REALIZATION before FAIL (8), after PASS (4): ORCHESTRATOR_ELEVATED, ENGINEER_ELEVATED and now DIRECT. |
| D-TF-85 | PASS / PASS / PASS | PASS | ENGINEERING_REASONING_APPLIED and ENGINEERING_ROUTE after PASS. |
| D-TF-86 | PASS / PASS / PASS | PASS | DESIGN_CONSTRAINTS after PASS (24). |
| D-TF-87 | PASS / PASS / PASS | PASS | ORCHESTRATION_ROUTE after PASS (3): the O18 candidate run, the O19 run and the DIRECT run. |
| D-TF-88 | PASS / PASS / PASS | PASS, BEFORE shown | FINDING_OWNERSHIP before FAIL (229), after PASS (62). |
| D-TF-89 | PASS / PASS / PASS | PASS | OBJECTIVE_CANDIDATE, PROMOTION, DEDUPLICATION and RELATION after PASS. |
| D-TF-90 | PASS / OPEN / PASS | OPEN | OBJECTIVE_RELATION before PASS (1), after OPEN (0). See note 3. |
| D-TF-91 | PASS / PASS / PASS | PASS | END_STATE_CONVERGED after PASS (2). |
| D-TF-92 | PASS / PASS / PASS | PASS, BEFORE shown | PUBLICATION_WAIT_OUTCOME, BINDING, AUTHORITY and CLOSURE before FAIL (the O18 resume's retired verified unit, `sq_36d3f632…`), after PASS (the O19 unit). PUBLICATION_WAIT_RESUME is N/A in production, because no permit was granted. It is proven by `test_a_permit_publishes_the_same_candidate_and_the_review_proceeds`. |
| D-TF-93 | PASS / PASS / PASS | PASS, BEFORE shown | ENVIRONMENT_DIAGNOSIS before FAIL (9), after PASS (3): the O19 launch, its resume and the DIRECT launch. |

### Notes

1. **D-TF-69's CONTRACT_MARK.** The row asks every *governed* contract after
   the era to carry "the directory your session starts in". Four sessions'
   contracts do not: `at_e0ecec26…`, `at_654499b0…` and `at_fd62b082…` (the
   O18 candidate objective) and `at_3c8566bc…` (the O19 builder).
   - Every one of them was lent no terminal (TERMINAL_CLAIM and
     TERMINAL_EXACT_PATH NOT_APPLICABLE).
   - Their contracts carry no terminal clause, since that clause
     (`prompts.TERMINAL_BRIDGE_RULES`) belongs to the contracts that lend one.
   - The row's requirement is "A governed session finds the terminal lent to
     it". Its own TERMINAL_CLAIM entry applies to `lent`, but its
     CONTRACT_MARK entry applies to `governed`.

   The FAIL is the entry's scope, not the runtime. The row is not changed
   here, because it is historical; narrowing it to `lent` is the owner's
   call. Its TERMINAL_CLAIM fails after the era only for two sessions of
   pilot 4 (`at_337f3c03…`, `at_cbe5456e…`, 11-28), which is ERA.
2. **D-TF-71's TERMINAL_EXACT_PATH.** Five sessions after the era were lent
   a terminal and never read `.autobot/inputs/TERMINAL.md`:
   - `at_c334ea19…` (B27, 12-01);
   - `at_0b6b7ed2…` (the second mail proof, 12-02);
   - `at_b94347d2…`, `at_cce10dbd…` and `at_22ffb24c…` (the realization
     proof, 12-02).

   Each probed nothing and reported no terminal: none used the terminal it
   was lent. The contract asks a session to read the file to use the
   terminal. The check fails every lent session that never reads it.
   Whether a lent session that runs no terminal command must read the file
   is the row's scope, the owner's call. The newest lent session, the DIRECT
   proof's, reads it at the exact path and passes.
3. **D-TF-90.** No objective relation has been created on code that holds
   f0c3c6e, so OBJECTIVE_RELATION has no item after the era (C8). No defect
   showed in the relation mechanism. Its post-era observation is
   deterministic: `verification/scan/test_scan.py::RelationObservationTests`
   (513d2c9). A REQUIRED_BY relation made by the runtime after the era is
   read alike by both scan tools and reads after PASS. DISCOVERED_BY and
   REQUIRED_BY stay distinct there: only REQUIRED_BY holds the parent's
   fulfillment back.

No row reads ACTIVE. Every FAIL after an era is either a session of pilot 4
(11-28), or one of the three scope questions above, each traced to its
records.

## Final adversarial review (section 19)

Each role was traced to its deterministic authority boundary, in code at
d78b00c and in this generation.

| Boundary | Owner and boundary | Production evidence |
|---|---|---|
| Coordinator route | `DeclaredRealizationCoordinatorPolicy` routes from the objective's frozen fields; no keywords (B8). | OBJECTIVE_REALIZATION after PASS for all three modes; this run's decision `cd_2acf8164…`. |
| Engineer.Planning | Plans only ENGINEER_ELEVATED objectives (`ROUTED_AWAY_FROM_ENGINEER`). | ENGINEERING_ROUTE PASS (realization proof); ORCHESTRATION_ROUTE PASS: no Engineer.Planning for the O18, O19 or DIRECT runs. |
| Engineer.Assessment | Every contract unit is assessed before admission, including the Coordinator's direct unit (`driver._assess_units`). | READY before admission on every route; here `er_86a55e0f…`. |
| Orchestrator (Delegator) | Plans only ORCHESTRATOR_ELEVATED runs. Its unit decisions are bounded by each outcome's permits (`outcomes.refusal`). | It never planned the DIRECT objective (ORCHESTRATION_ROUTE). For O19 it decided nothing, in three launches. |
| Taskforce | Staffs and executes. No contract names who executes it. | `assignments.json`: RETAINED_SEAT chosen by the Taskforce. |
| Finding ownership | One owner per finding, by route. | FINDING_OWNERSHIP after PASS (62). |
| ObjectiveCandidate promotion and relations | A deterministic admission, then DISCOVERED_BY or REQUIRED_BY. | OBJECTIVE_CANDIDATE, PROMOTION and DEDUPLICATION PASS; RELATION see note 3. |
| O18 repair state | A finished session with no frozen candidate. It permits RETRY_UNIT while the frozen retry policy authorizes one (C7), and REVISE_UNIT and RETIRE_UNIT. | D-TF-91 PASS (`.verification/o18-proof`). No production run has retried an O18 unit. |
| O19 authority wait | Derived from authority state alone. It permits nothing and is not in `ENGINEERING_KINDS`, so no engineering problem gives it permits. `retire_unit`'s cascade touches only BLOCKED or DECLARED dependents and reviews, never a VERIFIED unit. | D-TF-92 PASS. The wait survived two restarts. |
| PublicationPermit | `Sequencer.grant_permit` is called only by the operator's `--authorize-publication` (`cli._grant_permits`) and by the standing allowance of the standing engineering objective (`taskforce._standing_permit`, which needs `[deployment] self_update`; off live). Neither the Delegator nor the Engineer can grant one. | No `permit_state` row before the DIRECT launch (`launch-direct-experiment-record.txt`). In this generation the waiting sequence has "permit": null (`facts/publication.json`). |
| Sequencer transitions | Driver, outcomes and closure read authority state through the read-only connection. The new records (`authority_wait:`, `authority_shown:`, the environment diagnoses) are plan-side. | JOURNAL_CHAIN and CONTINUITY PASS. The journal moved only by lease entries during the waits. |
| Closure vs stable wait | `end_state` records a waiting run and does not end it; `end_run` returns WAITING; `_unended` leaves out waiting runs. | Stable launches with the O19 run ACTIVE (`closing-direct.txt`). |
| Completion vs fulfillment | A run COMPLETED vs its objective's fulfillment. | DIRECT: COMPLETE and FULFILLED. O19: ACTIVE and NOT_TERMINATED. O18: COMPLETED_WITH_RETIRED_UNITS (C6). |
| Historical evidence vs current behavior | Sealed packages are unchanged, and corrections are append-only (C1 to C10). | `--check-sealed` HOLDS for every package from a git archive. |

The review found no defect that needs a runtime correction. It records these
findings, each with its evidence and none hidden:
- **A DIRECT unit is READ_ONLY by construction.**
  `CoordinatorService.create_initial_node` gives the direct unit no work
  profile, and `workstream_bridge._to_proposal` admits a unit without one as
  INVESTIGATE. A DIRECT run therefore cannot reach the publication boundary.
  The DIRECT branch of `publication_waits` is defensive and proven at
  derivation level only (`test_a_direct_run_waits_without_a_delegator_outcome`).
- **A waiting run holds its other stuck units.** While a run waits at the
  authority boundary, the end state neither tells the Delegator that the run
  cannot move nor retires its other stuck units. They wait with it until
  authority resolves the boundary. The closing report still names them under
  stuck units.
- **`--authorize-publication` is broad.** It grants one use to every VERIFIED
  sequence of every active objective. Today that is exactly
  `sq_d6fd966006ccd72c85efc90f8a72231d`, since the O19 objective is the only
  active one. A sequence retired before O19 existed (C6) would be granted too
  if its objective were still active. None is.
- **The scope questions** in notes 1 and 2.
