# The B27 series, sealed before the realization work

The work order of 2026-12-02 (21 phases) changes how objectives are routed.
Before any of that, the series as it stood was sealed: its starting point
recorded, the production mail proof checked against the order, and the
focused suites run on its exact head. Nothing in the source changed here.

## The starting point (phase 1)

`starting-point.json`, from gates 20261127-roimpl-515 to -517:
- branch `autobot/b27-series` at `b06acaae6fe7d32f1fd1347fd71e4edcaa4e4c0d`,
  tree `0669f1f10b455bbcb7e708970c2514f12e594d57`, no tracked change, no
  untracked file, the same as origin;
- main at `01d55a1b31d4361a274fb9f2d779b6a5ac2aa8f2` (the PR #47 merge);
- open PRs #48 (this branch) and #46 (`autobot/b26-evidence` at 0ab8fdd),
  both MERGEABLE / CLEAN;
- no active objective, no ACTIVE orchestration run, no driver lease row;
- eight Coordinator decisions, all ORCHESTRATOR_ELEVATED: the first by
  `production-coordinator/v1`, the other seven by `opus-coordinator/v1`;
- CPython 3.8.10; the root's effective configuration `sha256:3da28b87…`
  and the last launch's frozen one `sha256:07c14cb5…`; requirement set
  `sha256:dd61af04…`, the last launch's;
- the latest scans: the mail proof's end scan `drv-20261202T080558Z-end`
  (`gen:sha256:91365773…`) and `mail-prod-3` (`gen:sha256:49cea562…`).

Eleven authority sequences are not terminal (five HALTED, five BLOCKED, one
READY) with no active objective; they belong to earlier objectives.

## The production mail proof (phase 2)

It was finished, packaged, validated, sealed, committed (1d23e4c, b06acaa)
and pushed before this order. `phase2-mail-coverage.md` maps the order's
chain, properties and states onto it:
- the chain the order names is in the records, hop by hop: a session's
  question through its outbox to the Engineer, the Engineer's FORWARD, the
  Delegator's read of it, the NOTICE the Delegator sent in the same
  reasoning (input digest `a39b423b…`), its copy delivered to a later
  session at launch, that session's read and answer, and the Delegator's
  ACKNOWLEDGE;
- every property the order names is proved by one of the scan's mail
  checks; MAIL_DELIVERY is the delivery half of MAIL_LIFECYCLE;
- the states the order names are mail.py's own;
- one leg is not shown: the Delegator's direct answer to the asking session
  was refused 17 times because that session had finished.

## The focused suites (phase 3)

On HEAD `b06acaa`, CPython 3.8.10:

| Suites | Gate | Result | Time |
|---|---|---|---|
| tests/autobot: mail, Delegator mail, Taskforce (3), Engineer problems and policy, planning view, Orchestrator and orchestration architecture, read-only orchestration, Coordinator integration, closure, unended runs, stuck and completed units, fulfillment, quiet driver, scan supervisor | 20261127-roimpl-518 | 552 passed, 6 failed | 299.79 s |
| verification: scan, measure, package and validator tests | 20261127-roimpl-519 | 157 passed | 6.25 s |

The six failures are all in the known list
(`.verification/mail-proof-2/known-failures-34.txt`), compared by name:
- `test_taskforce_orchestration.py::CliReportingTests::test_an_objective_closes_only_when_its_work_is_completed`
- `test_taskforce_orchestration.py::CliReportingTests::test_reports_and_queries_from_the_command_line`
- `test_chief_engineer_policy.py::ReasonedLoopTests::test_completion_is_guarded_deterministically`
- `test_chief_engineer_policy.py::PolicyUnitTests::test_a_refused_proposal_is_not_work_to_complete`
- `test_orchestration_architecture.py::TestSchemaV6::test_schema_version_is_6`
- `test_orchestration_architecture.py::TestApplicatorWithNodes::test_complete_node_decision`

The full regression of record is cb955f2's (gate 20261127-roimpl-486: 34
failed, the known 34; 1670 passed; 736.82 s), and it holds for this head:
`subtrees.txt` shows that `src`, `tests` and `verification` are the same
trees at cb955f2 and b06acaa (`1771553c…`, `ce057660…`, `ac3b04d9…`).

The commands were:

```
cd tests/autobot && PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=<checkout>/src \
  python -m pytest -q -p no:cacheprovider --tb=line -rf test_mail*.py \
  test_delegator_mail.py test_taskforce_*.py test_engineering_problems.py \
  test_chief_engineer_policy.py test_planning_view.py test_orchestrat*.py \
  test_readonly_orchestration.py test_coordinator_integration.py \
  test_closure_invariant.py test_unended_runs.py test_stuck_units.py \
  test_completed_units.py test_fulfillment.py test_quiet_driver.py \
  test_scan_supervisor.py
cd <checkout> && PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=<checkout>/src \
  python -m pytest -q -p no:cacheprovider --tb=line -rf verification
```

## Corrections

The known historical corrections of the series, gate clocks and gate
numbers among them, are recorded append-only in `.verification/corrections/`.

## Files

- `starting-point.json`: the phase 1 record.
- `phase2-mail-coverage.md`: the phase 2 mapping.
- `focused-autobot.log`, `focused-verification.log`, `subtrees.txt`: byte
  copies of the phase 3 outputs.
