# Final adversarial review (work order 5, section 29)

Read at 8392b3b (tree 6a10f920), against the code and against the production
records of the final scan. Each finding: area, source, what was wrong,
severity, the rule it breaks, the correction, its tests, and what production
shows. Nineteen findings were corrected. Five are left to the operator, with
the reason for each. Three notes break no rule.

## Findings corrected

| # | Area | Source | What was wrong | Severity | Rule | Correction | Tests | Production evidence |
|---|---|---|---|---|---|---|---|---|
| 1 | standing publication allowance, self-repair | `workstream_bridge._to_proposal` (no allowed_scope), `taskforce._standing_permit` (0a20d83) | A received fix's session may change whatever the delegation covers, the frozen authority surfaces included; the allowance would have published it. | high | I-33; section 10 (reasoning roles cannot mint publication authority) | D-TF-102, c321d8a: such a candidate is not frozen (O18), and the allowance reads the paths the candidate itself changes | test_publication_authority: CaptureTests, StandingBoundTests | SELF_UPDATE_PUBLICATION reads every grant's commit from Git: PASS |
| 2 | publication authority | `git_adapter.changed_paths` (`git diff --name-only`) | A renamed file was read by its new path only, so a file outside the contract's scope could be moved into it unseen. | high | K-9, INV-28 (allowed scope) | D-TF-102: `--no-renames` | ChangedPathsTests | none needed: no production candidate renames a file |
| 3 | CAS publication, review | `taskforce.collect_running`, `_proposed_effect` | A result could name a ref as its candidate; what is verified and reviewed is not what a ref names later. | high | the same candidate is verified, reviewed and published | D-TF-102: full commit names only | CaptureTests | every production result names full commits |
| 4 | Taskforce execution | `taskforce.collect_running` | A result naming a commit no repository holds raised out of the collection pass and stopped the driver. | medium | one session's words stop nothing but its own unit | D-TF-102 | CaptureTests | none |
| 5 | standing publication allowance | `taskforce._standing_permit` (grant, then record) | A crash between the two left a permit nobody's record explains; the next start published under it. | medium | section 23 (complete authority record) | D-TF-103, c321d8a | StandingGrantRecordTests | SELF_UPDATE_PUBLICATION: PASS |
| 6 | standing publication allowance, review | `taskforce.advance_authority_arcs` | The permit was the sequence's: another candidate of it could use the grant made for the accepted one. | medium | D-TF-101 (exact candidate) | D-TF-103 | StandingGrantRecordTests | SELF_UPDATE_PUBLICATION (attempt): PASS |
| 7 | CAS publication, O19, restart | `taskforce.advance_authority_arcs` (no COMMITTING arm; `git_executor.observe_and_resolve` never called) | A publication interrupted around the branch's move left its unit to be retired at the end state, though the commit may be on the branch. | high | D-TF-92 (a permit publishes the same candidate), truthful fulfillment | D-TF-104, c321d8a | InterruptedPublicationTests | PUBLICATION_SETTLED over every publication begun: PASS (3) |
| 8 | CAS publication, Orchestrator lifecycle | the same | A publication the branch refused (it had moved) had no outcome, so nobody could decide on it. | medium | DEC-15 (every stuck unit is an outcome) | D-TF-104: O20 | RefusedPublicationTests | none yet |
| 9 | publication authority | `taskforce.advance_authority_arcs` | A permitted sequence its run had replaced or retired would still be published. | medium | D-TF-101 (never a replaced sequence) | D-TF-104 | InterruptedPublicationTests | none |
| 10 | self-deployment | `driver.self_update` (the checkout moves to the ref's head) | A published fix whose objective is not fulfilled went into effect with the next one's deployment. | high | D-TF-97 | D-TF-105, c321d8a | DeploymentTests | SELF_UPDATE_DEPLOYMENT: PASS (2) |
| 11 | closure, fulfillment | `driver._close_realized_runs` | A run closed without the Engineer's PROJECT_COMPLETE said the Engineer had completed it. | low | truthful records | c321d8a | test_objective_realization | none |
| 12 | persistent Taskforce establishment, semantic engineering review | `facts.demonstration_hold` | A result its review rejected counted toward a seat on the Engineer's path (the rule read orchestrated units only). | medium | DEC-25 | D-TF-106 | test_engineering_review: DemonstrationTests | the seats' counts; no seat decided since |
| 13 | ObjectiveCandidate promotion, objective relations | `candidates.admit_candidates` | Decision, relation and standing receipt were three transactions: a crash after the first lost the relation for good (a REQUIRED_BY child would no longer hold its parent back) or the receipt (the fix work would have no allowance). | medium | D-TF-89, D-TF-90, D-TF-96 | D-TF-107, 262f475: one transaction; the same candidate's own objective is the one it mints | test_objective_candidates, test_standing_self_repair (a process ended at each step) | OBJECTIVE_PROMOTION and STANDING_RECEIPT over every admitted candidate: PASS |
| 14 | Engineer.Planning ownership, Coordinator realization ownership, ObjectiveCandidate promotion | `candidates.validate`; `orchestrator_policy._render_orchestrator_view` | A candidate could state design constraints and declare a route whose planner reads none. The first self-repair run's builder never saw the fix's six rules. | high | the user's design: design constraints enable the Engineer | D-TF-108, 262f475: refused unless ENGINEER_ELEVATED, and said to the planner; a run whose constraints nobody read says so in its record | test_objective_candidates, test_objective_realization | CANDIDATE_CONSTRAINTS: four candidates of three runs FAIL (before), the first self-repair run's among them; no later one states constraints |
| 15 | Orchestrator lifecycle | `orchestrator.run_cycle` (lenient validation) | A decision of the Delegator's answer that was not well formed was dropped before the answer was recorded: no record, no refusal, and the Delegator, asked once per state, was never told. Its plan could lack a unit or an edge it believed it had made. | medium | DEC-16 (a refused decision is told), I-9; "nothing is dropped silently" (DelegatorApplicationTests) | D-TF-109, 0caf829: told once in the same answer, then kept, refused with the reason, shown, and asked about once more | test_readonly_orchestration (MalformedDecisionTests), test_orchestration_architecture | DECISIONS_ANSWERED over every recorded answer: PASS (90) (a dropped decision is in no record, so the defect itself cannot show) |
| 16 | finding ownership, ObjectiveCandidate promotion, Coordinator realization ownership, Engineer.Planning ownership | `candidates._rows`, `design._rows`, `ownership._rows`, `realization._rows`; `engineer._planning_scope`; `driver._findings_of` | Any database error read as "no rows": a problem with no earlier objective (a second one would be minted), a finding with no owner, an objective not held, work taken as the Engineer's, a run with no findings. | medium | durable facts decide (a fact that could not be read is not absent) | 8b9547d: only a table that is not there yet reads as nothing; any other failed read stops the pass | test_strict_reads: ReadTests | none (a run whose read fails stops) |
| 17 | persistent Taskforce establishment | `workforce.TaskforceRoster.hold` (`except Exception: return None`) | A demonstration whose hold could not be read counted toward a seat. | medium | DEC-25, DEC-41, D-TF-106 | 8b9547d: it counts toward none while it cannot be read | test_strict_reads: HoldTests | none |
| 18 | Orchestrator lifecycle | `orchestrator._apply_set_node_dimension` | A decision about a unit there is none of, and one whose write failed, were recorded APPLIED. | low | truthful records; D-TF-109 | 8b9547d: REFUSED with the reason, which the Delegator is told | test_strict_reads: DecisionTests | none |
| 19 | historical evidence preservation (the packages) | `package.py` (assignments), `extract.fetch`, `verify.Snapshot.rows` | The packager's query of the assignments named a column the table does not have; the reader took the error as "no rows"; so `assignments.json` is empty in all eleven packages sealed before it that carry it, and nothing checked it. Who was staffed is in each session's own record there. | medium | section 21 (runtime records); a package states what its generation holds | 5854291: both readers take only a missing table as empty (scan v17); the packager reads by sequence; the validator derives the document again, with two planted faults. The same commit line (8392b3b) puts the recurrence rows in the package. The eleven sealed packages are unchanged (C24) | StrictReadTests, PackageAssignmentTests, RecurrenceObservationTests | this work order's last packages state every assignment |

A consequence of finding 14's correction: a problem's identity includes its
design constraints, so the problems that earlier candidates named with
constraints on another route cannot be named the same way again. A later
proposal of one states its rules in its text and is a new problem; it is not
read as a recurrence of the old one.

## Findings left to the operator (not changed)

- **The code that applies the standing allowance is not itself a frozen
  surface.** I-33 lists the authority plane's transitions, schemas and
  registries. It does not list taskforce.py, problems.py, deployment.py or
  driver.py, which decide a standing grant and a deployment, so an accepted
  self-fix may change them. Guards today: the independent review of the exact
  candidate, the event record, and the fix's tests. Extending I-33 would make
  most engineering fixes wait for the operator, against DEC-35 and "no runtime
  operator waits". It is their ruling.
- **`--authorize-publication` reaches every VERIFIED sequence of every active
  objective** (candidates oc_ff48e109… and oc_e2781e7b… found it, and the
  recurrence proof's candidate named it again). It is the operator's own word
  and their scope to narrow.
- **A review's factual claim is not checked against the bytes it reviewed**
  (C17). The closing rule reads which review governs, not whether it is right.
- **A second review in the same words is the same contract** (identity by
  content). Documented; the Delegator's policy says to give its own words.
- **One established seat stands on rejected results.** The architecture
  builder's seat (`ts_b6f1c94d…`) was given on 2026-11-28 at 17:05:16Z on three
  results; two had been rejected by their reviews. DEC-25's hold is younger
  than that decision, and nothing reads a seat again once it is given.
  SEAT_EVIDENCE now shows it. Giving a seat back (vacate) is the operator's or
  the steward's decision; no rule here takes one away by itself.

## Notes (no rule is broken)

- A lent terminal that a session leaves in a `git` pager, or without its shell
  markers, reads as busy to the next one. The next session used its own shell
  and said so; nothing was decided on it.
- The taskforce report still lists two old COLLECTED assignments as active
  (`asg_18572fc5…`, `asg_65bcb839…`). It is a line of a report, read by no
  rule.
- Engineer.Assessment judges a unit READY without looking whether a file it
  names exists at the source revision. The session that runs it finds out.

## Areas read with no finding

Engineer.Assessment ownership (engineer.py, `driver._assess_units`: one
recorded answer per unit, replayed by digest); O18 (outcomes.py); Taskforce
staffing ownership apart from findings 4, 12 and 17 (the assignments of every
run come from a seat or a recorded reason).
