# B26 production evidence: the run that completed on 2026-12-01

Collected after the B26 production run ended: objective
`obj-eng-20261130080220`, run `run_3c5ebf0feda72889d2752de843c6f819`. Every
JSON document here was written by the committed tools from one generation.
None was written by hand. Pilot 4's package, from before any run on the B26
tree, is beside it in `.verification/b26`.

## The run

The workload is `prompts/catalog_causal_research.md`: four investigations, a
synthesis of them, and its review.

- **2026-11-30T08:02Z**, on 1b50c15. The driver ran CPython 3.12.11; the
  verifier closures were pinned to 3.8.10, and the first verification
  stopped it at 09:39Z (`launch-incident-obj-eng-20261130080220.txt`).
- **13:47Z, resumed on 3.8.10.** Three contracts frozen for 3.12.11 halted
  in verification and the plan replaced them. The launch reached its wall
  bound at 18:47Z with the four investigations accepted.
- **23:44Z, resumed.** The review rejected the synthesis (4 findings). The
  Delegator revised it, the run's fourth and last repair. The review
  rejected the revision (3 findings). A second revision and a retry were
  refused: the repairs budget was spent. The Delegator retired the
  synthesis at 03:11Z and asked three times to complete the run; each time
  the answer was "3 unfinished", the three halted sequences. The driver
  then repeated its end state without end and was stopped by hand at
  04:24:58Z.
- **2026-12-01T13:56:38Z, the completion launch**, on e1f99c4: 1b50c15 with
  the quiet-run correction 1a7f7cd (D-TF-79). No session ran and nobody
  was asked. The driver's end state completed the run in four steps, and
  the objective with it, at 13:56:44Z.
  `launch-completion-20261201T135638Z.txt` is what the launcher recorded
  before the first step, and `launcher-run_b26_completion.py.txt` is the
  launcher.

## The generation

- **Scan and identity.** The scan is
  `E:\Users\dimas\autobot-proof-snapshots\scans\b26-prod-3`, generation
  `gen:sha256:4d5525e2b306723f564d7ad9deb5c3a5cb06379dff7da0a94296687402876937`
  (`generation.json`).
- **Extraction** (`scan-extractor/v2` at ed8ac7f, gate
  20261130-b27route-093). The live databases were copied as one bounded
  pair after the launch had ended. Pair guard STABLE, driver lease absent,
  journal head 7884.
- **Previous generation.** It follows the completion launch's own end scan,
  `drv-20261201T135646Z-end`
  (`gen:sha256:d2786ef91f1406410395ce48b4808ca7499bcb383278c719bdb0e2b64c2bcf96`).
  Continuity against it is PASS: nothing moved between the two.
- **Verification** (`scan-verifier/v2`, the same gate):
  - 0 integrity failures;
  - 30 of 30 planted faults caught, over 25 check kinds;
  - CONTINUITY, JOURNAL_CHAIN, ORPHAN_SEQUENCE and SNAPSHOT_FREEZE all
    PASS;
  - every requirement's tests run on its commit and its parent: mechanism
    PASS for all nine rows.

  Its summary is `scan-summary-b26-prod-3.txt`. The launch's end scan read
  the run root's five requirement files with the tools at e1f99c4, which
  still counted a replaced terminal as a failure; its summary is
  `scan-summary-drv-20261201T135646Z-end.txt`.

## How it was produced

```
python verification/scan/extract.py --repo C:/Users/dimas/swarm-coordinator \
    --scan <scans>/b26-prod-3 --requirements .verification/requirements
python verification/scan/verify.py --scan <scans>/b26-prod-3 \
    --repo C:/Users/dimas/swarm-coordinator \
    --previous <scans>/drv-20261201T135646Z-end --matrix --run-tests
python verification/scan/package.py --scan <scans>/b26-prod-3 \
    --objective obj-eng-20261130080220 --repo C:/Users/dimas/swarm-coordinator \
    --out .verification/b26-production \
    --regression-log regression-b27route-094.log=<log> \
    --regression-gate <its gate> \
    --known-failures .verification/b26/known-failures-31.txt
python verification/scan/validate.py --package .verification/b26-production \
    --scan <scans>/b26-prod-3 --repo C:/Users/dimas/swarm-coordinator
```

The package and its validation were made by the tools at aed7f1e (gates
20261130-b27route-103 and -104). Between ed8ac7f and aed7f1e only
`package.py`, `validate.py` and their tests changed.

## The documents

| Kind | Documents |
|---|---|
| Identity | `generation.json`, `snapshot_identity.json`, `requirement.json`, `source_identity.json` |
| Records | `objective.json`, `orchestration_run.json`, `orchestration_nodes.json`, `authority_bindings.json`, `assignments.json`, `attempts.json`, `verification_receipts.json`, `acceptance_receipts.json`, `transition_journal.json` |
| Analysis | `sessions.json`, `terminal_usage.json` (D-TF-71), `revision_inputs.json` (D-TF-72), `review_history.json`, `instruction_carry.json` (C8), `review_delta.json`, `citation_visibility.json` (D-TF-73), `budget_and_closure.json`, `fulfillment_status.json` (D-TF-75) |
| Verdicts | `requirement_results.json` (the verifier's rows D-TF-69 to D-TF-76 and D-TF-79), `continuity.json`, `fault_matrix.json`, `regression_summary.json`, `content_objects.json`, `claim_reconciliation.json` |
| Validation | `independent_validation.json`, `adversarial_matrix.json`, `manifest.json`, `manifest.sha256` |
| Beside them | `regression-b27route-094.log` with `known-failures-31.txt`, the two scan summaries, and byte copies of the two launch records and the launcher (named `.txt` so that no tool takes them for package documents) |

Every value names where it came from: a row (database, table, key and row
hash), a store object (address and size), a source blob, a gate, or a fact
or verdict of the generation.

## What the documents show

- **D-TF-79 (quiet runs converge): shown.** The run that could not end on
  1b50c15 is COMPLETED, and the launch that completed it took four steps
  and left no run unended. Mechanism PASS: its ten tests pass on 1a7f7cd;
  on the parent they fail, one of them because it never returns and is
  stopped at 180 s. `budget_and_closure.json` keeps the state the run
  could not leave: COMPLETE_RUN refused "3 unfinished" at 03:11:10Z,
  03:11:40Z and 03:12:04Z. In this generation the check's items are the
  five runs as they now stand, all completed, so its "before" side holds
  no failing item; the stuck run is in the scans of 2026-12-01 up to
  `drv-20261201T042458Z-end`.
- **D-TF-75 (fulfillment apart from lifecycle): shown.** Lifecycle
  COMPLETE; fulfillment LIMIT_EXHAUSTED. The run recorded it, the package
  derives it, and the two agree (`fulfillment_status.json`). The basis:
  the synthesis retired; a REVISE_UNIT and a RETRY_UNIT refused, "the
  objective's repairs budget is spent"; the newest review of the
  synthesis REJECT. Repairs 4 of 4 and contracts 13 of 16 were used. The
  ledger's four earlier completed runs record no fulfillment: the defect
  is shown.
- **D-TF-74 (the correction ledger): shown.** The one revision that
  followed a rejecting review, decided at 01:06Z, records a ledger of that
  review's four findings and its instruction names each. The second
  revision, refused for budget at 03:09Z, carried all seven
  (`instruction_carry.json`: no finding absent from any instruction). The
  three replacements of 13:47Z followed verification halts, not reviews,
  and had nothing to carry: they are counted apart, not as passes. The
  seven revisions before the fix carry no ledger: the defect is shown.
- **D-TF-76 (`--verify`): shown.** 40 driver scans read; each names the
  code it ran on and the generation it follows, and each end scan how its
  launch ended.
- **D-TF-71: PASS.** Seven sessions read the lent terminal's file at the
  exact path, reported it and created no other. Three used theirs and then
  reported one they had created; they are counted apart, since the scan
  cannot tell whether the replacement was needed. One reported none: it
  did not finish (`terminal_usage.json`).
- **D-TF-72: PASS for the previous result.** The revision read its previous
  result in full: 289 of 289 distinct lines (`revision_inputs.json`). Of
  its four investigation inputs it read three in full and
  `currency_and_runtime.md` in part, 105 of 208 lines.
- **D-TF-73: PASS for this run.** No citation of the revision names what
  its reviewer was not given (`citation_visibility.json`).
- **Review 3 against review 2:** 3 NEW findings (`review_delta.json`).
- **The verifier's rows D-TF-69, D-TF-70, D-TF-72 and D-TF-73 stay FAIL**
  (`requirement_results.json`). Each fails on sessions of Pilot 4, as it
  did in `.verification/b26`.
- **Regression of ed8ac7f** (tree 61a6a04, Python 3.8.10, gate
  20261130-b27route-094): 31 failed (exactly the known list), 1528 passed,
  in 847.81 s. Commits after it change only `verification/scan` and
  `.verification`.

## Not shown here

- The work itself was not fulfilled. The synthesis was rejected twice by
  its review and retired. The four investigations completed.
- Why three contracts halted, and what the Engineer made of it, is not
  judged by any check here.
- D-TF-73's rule held for this run's one revision. Pilot 4's revision 7
  still fails it.
- The route's developer instructions (D-TF-77) were not in use: every
  session of this run started without them.
