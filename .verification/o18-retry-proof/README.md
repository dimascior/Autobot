# A unit that ended with no candidate is tried again, and goes on

Work order 5, section 17: O18's RETRY_UNIT arm (C7, D-TF-91) in production.
A source-modifying unit's first session ended with no candidate, on purpose
and safely. The run named that outcome (O18), the Delegator chose to retry,
and the same contract was admitted again as a new sequence. The second session
made the candidate, it verified, and the ordinary life of a unit went on: with
no permit, it waits at the authority boundary (O19).

The objective is obj-o18r-20261204013615. It stays ACTIVE by design: what it
waits for is the owner's permit, and nothing here grants one.

The JSON documents were written by `verification/scan/package.py` at
8392b3b and validated and sealed by `validate.py` at the same commit. The
scan is the run's own end scan and the final generation of work order 5. The
`.txt` files are byte copies of the records they are named for;
`candidate-2be7bbd.txt` is `git show` of the waiting candidate, without its
author line. The console of the run is in `final-proof/driver-console.txt`.

## The launch

- **Launcher:** `launcher-run_o18_retry_proof.py.txt` (sha256 `46da8f13…`).
  Its record, `experiment.txt`, was written before the first step.
- **Code:** 8392b3b (tree 6a10f920), in the clean worktree
  `C:\Users\dimas\autobot-o19-run` (`run-checkout.txt`).
- **Configuration:** one frozen file, sha256 `af022207…`: the live root's
  configuration and 8392b3b's Luna route text. `self_update` is off, and the
  launcher refuses one where it is on.
- **Objective:** `objective.md.txt`, declared ORCHESTRATOR_ELEVATED. Its unit
  adds one documentation file. The unit's instruction carries the
  precondition that makes the first attempt end with nothing: a marker file
  outside the repository that the first session writes and later ones find
  (`marker-first-attempt.txt`).
- **Launch id:** ln_ef0eb256683f2dae76a84803a1358799, typed into the user's
  CODEAPI terminal `Driver` (gate 20261127-roimpl-884).

## What happened

Times are the records' (2026-12-04).

| Time | Step | Record |
|---|---|---|
| 01:36:16.169Z | The Coordinator routes the objective from its declaration. The Delegator plans `write_doc` and `review_doc`. | cd_a216fcc6…, run_b9ab710b66f29cc5422e82b88a70f5de |
| 01:37:37.897Z | Engineer.Assessment judged both READY; both are admitted. | er_a3464f35…, er_d2e48852…; sq_26998aec…, sq_0d8de480… |
| 01:37:45.316Z | **First attempt**, from the retained documentation/builder seat. | at_879e43d7aa213ec8d551554305d42603, asg_9b5dc16b…, ts_2dc12c03… |
| 01:42:51.919Z | It FINISHES with no candidate: the marker was not there, so it wrote it and changed nothing (`first-attempt-result.txt`). **O18.** | journal 12417 |
| 01:42:51.949Z | The Delegator's decision: **RETRY_UNIT**, APPLIED. "The contract's frozen retry policy allows 3 attempts and only 1 has been used." | prop:1bfb00f3d587f4c98eeb8fb34f59ba5662ac459020a5abdebf2262c16b2e7303 |
| 01:42:51.949Z | The same contract, admitted again as a new sequence (binding 2); its review bound to the new record. | **sq_290bd26f7111f6d933b4b9a8ddbd70c7**, sq_1413b1da… |
| 01:43:12.445Z | **Second attempt**, from the same seat. | at_ffa774668c9bba2a0d733cbd8b8abde1, asg_529f68a8… |
| 01:53:35.016Z | Its candidate is frozen: one new file (`candidate-2be7bbd.txt`). | cnd_ba174281…, tree 4cde7e171cfd042842d51aad463858a4432e22ca, commit 2be7bbd1dfe83bccbaeacc6eef9393e613a76d53 |
| 01:53:35.961Z | VERIFIED: a1, a2 and role-transform/builder PASS. | `verification_receipts.json` |
| 01:53:53.365Z | No permit: **O19**. The wait is recorded and nothing is retired; the launch is stable after 69 steps. | authority_wait:run_b9ab710b…, `publication_wait.json` |

`refs/heads/main` of the live repository stays 3257db58. No permit was granted
by anyone.

## What section 17 asks, and where it is shown

| Asked | Shown by |
|---|---|
| the first attempt finishes, with no admissible candidate | at_879e43d7… FINISHED (`attempts.json`) beside a sequence still EXECUTING (`closing.txt`); no candidate of it in any record |
| O18 is derived, and the retry budget is kept | the runtime applies a RETRY_UNIT only while the unit's outcome permits it; the decision was applied, and its words name O18 and "3 attempts and only 1 has been used" (`closing.txt`) |
| the Delegator chooses RETRY_UNIT | prop:1bfb00f3…, APPLIED |
| the same contract_digest, a new sequence, a new attempt | sha256:e44ed060774f448a6a7a365dec20754a91c032247c0d948f840ec994d3ae4297 for both sequences (`closing.txt`); sq_290bd26f…, at_ffa77466… |
| the retry counted against the budget | repairs 1 of 3 (`budget_and_closure.json`); before it, 0 |
| the same requirement | the same contract text, word for word, under the same objective (`contracts.json`, `closing.txt`) |
| the stranded sequence stays inert | sq_26998aec…: its last entry of the journal is 12400, of 01:37:45Z; it stays EXECUTING, its binding FAILED (`transition_journal.json`, `authority_bindings.json`) |
| the second attempt's candidate is valid | frozen, VERIFIED, three assertions PASS |
| the normal lifecycle goes on | O19: PUBLICATION_WAIT_OUTCOME, BINDING, AUTHORITY and CLOSURE PASS |

**The exhausted case is deterministic:** `tests/autobot/test_publication_wait.py`,
StrandedRetryTests and StrandedRetryRunTests. With the retry policy spent, O18
permits REVISE_UNIT and RETIRE_UNIT only, and a RETRY_UNIT is refused with its
reason.

## What the scan reads

Scan drv-20261204T015353Z-end, generation
`gen:sha256:884f452c58fa36818aa016d2dd63c87ffab81e38855b70cae0c3ba4704f7caa9`
(`scan-summary-drv-20261204T015353Z-end.txt`): lease-absent freeze, journal
head 12464, pair guard STABLE; CONTINUITY, JOURNAL_CHAIN, ORPHAN_SEQUENCE and
SNAPSHOT_FREEZE PASS; 0 integrity failures; 143 of 143 planted faults caught
over 68 check kinds; 25 objectives, 135 sequences, 125 sessions.

- **D-TF-91: PASS.** END_STATE_CONVERGED after PASS (14). C7's open point, that
  no production run had retried an O18 unit, is closed by this run (C24).
- **D-TF-92: PASS.** The waiting unit's four readings PASS
  (`publication_wait.json`).
- **D-TF-109: PASS.** Every decision of the Delegator's answers has one result.
- **D-TF-80 and D-TF-93: PASS.** The launch identity, and the runtime's own
  diagnosis of its environment.

## Regression

`regression-series-8392b3b.log` (gate 20261127-roimpl-886): 34 failed
(`known-failures-34.txt` by name), 1,946 passed, in 1,039.77 s, CPython
3.8.10, at 8392b3b (tree 6a10f920), this run's code.

## How it was produced

```
python verification/scan/package.py --scan <scans>/drv-20261204T015353Z-end \
    --objective obj-o18r-20261204013615 --repo C:/Users/dimas/swarm-coordinator \
    --out .verification/o18-retry-proof \
    --regression-log regression-series-8392b3b.log=<log> \
    --regression-gate <gate 20261127-roimpl-886> \
    --known-failures .verification/o18-proof/known-failures-34.txt
python verification/scan/validate.py --package .verification/o18-retry-proof \
    --scan <scans>/drv-20261204T015353Z-end --repo C:/Users/dimas/swarm-coordinator
```

The gates: the check -882, the terminal -883 and -887, the launch -884, the
waits -885 and -888, the package -890, the copies -892 and -893, the
validation -894.

The validation and seal ran after this README was written, so the manifest
covers it.

Checked from Git:

```
git archive <commit> .verification | tar -x -C <tmp>
python verification/scan/validate.py --check-sealed <tmp>/.verification/o18-retry-proof
```
