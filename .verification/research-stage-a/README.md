# Research stage A: the librarian and the historian answer one question

Work order 7, Phase 21, stage A: the first production research question of the
Research Fabric. One objective, obj-rfa-20261204220810, in one launch:

- **Launch** ln_c0fc5a34f7fed4eec26cd26c610a7dcd, code 4b9c348 (tree
  12f93c2f), frozen configuration sha256:3313b70e48541b3a…
  (`effective-config-3313b70e48541b3a.txt`), 22:08:10Z to 23:26:22Z on
  2026-12-04.
- The Orchestrator asked one question with REQUEST_RESEARCH of two streams:
  documentation (the librarian) and history (the historian). Each stream was
  one research unit on the ordinary authority path: one contract, one
  sequence, one attempt, one assignment, one session. Both sessions ran on the
  route luna-6-max (gpt-6-luna, effort max).

## Result

| What | Record |
|---|---|
| Question | rq_b4a9021c9d9c9c6de1c49fca815bf801: "How does Autobot record an operator's word to publish one exact sequence, and where did that behavior come from?" |
| Packets | 2 (one per stream), each grounded completeness 1.0 |
| References | 40: 26 VALID, 14 MISMATCH (all quoting mistakes, correction C37) |
| View | cv_02dbbc435a3295e6560c49747651fabe: 1 subquestion MULTI_SURFACE_CORROBORATED, 1 SINGLE_STREAM; positions 3 SUPPORTS, 1 INCONCLUSIVE |
| Evidence surfaces | DOCUMENT 7, GIT 5, SOURCE 7, VERIFICATION 7 |
| Consumption | the Orchestrator was shown the view 3 times; the Engineer 0 |
| Research budget | 1 question, 2 packets, 2 research attempts |
| Engineering budget | 0 contracts, 0 attempts; 2 retention decisions (the librarian's and the historian's seats retained) |
| Database snapshot | one, both databases stable (same hash and data_version before and after) |
| Terminals | none lent |

## Measures (`measure-stage-a.txt`, `stage-record.txt`)

| Measure | Stage A |
|---|---|
| Wall time | 78.2 min; planning 1.25 min |
| Sessions | 2 (documentation 29.9 min, history 76.5 min) |
| Governed commands | 142 |
| Gate refusals | 0 |
| Time to first evidence | 31.5 min |

## What this stage found

- **C37**: 14 of 40 references were quoted loosely (a line range one off,
  places joined with ";", Markdown marks dropped). Fixed for later stages by
  2985114 (exact-quote rules and the `excerpt` recipe).
- **C38**: the scan read this launch's LAUNCH_IDENTITY as FAIL, because both
  scan tools skipped the browser route, which extends the Luna route. Fixed in
  fc79e35; this package's scan reads it PASS.

## What the scan reads

This package is built from `drv-20261205T072450Z-end` (the newest end scan,
after stage D; integrity failures 0, 177 of 177 planted faults caught across 96
check kinds). Stage A's own end scan was `drv-20261204T232720Z-end`
(`scan-summary-drv-20261204T232720Z-end.txt`): integrity 0, 177/177, every
research check kind with items PASS.

`audit/requirement_reconciliation.md` gives every requirement row's verdict
with its reason: 35 PASS, 3 PASS_FOR_NEW_WORK, 1 OPEN, 15 FAIL. The rows of
the Research Fabric (D-TF-123 to D-TF-140) are not committed yet.

## Records

The `.txt` files are byte copies of the records they are named for:
`objective.md.txt` (the stage text), `experiment.txt`, `closing.txt`,
`launcher-check.txt`, the frozen configuration, the measures and the scan
summaries. `launcher-run_research_stage.py.txt` is the launcher's latest
version (sha256:3bfe70d4…): it was edited in place between stages (the resume
option and the walls). The version that ran stage A is
sha256:50fdef31… (`experiment.txt`, `launcher_sha256`).

## Regression

No full regression has run on 4b9c348 yet (work order 7, Phase 29). Its own
tests passed at commit time: the research fabric tests (88 passed) and the
scan suite (299 passed).

## How it was produced

```
cd <run checkout at fc79e35>
python verification/scan/package.py --scan <scans>/drv-20261205T072450Z-end \
    --objective obj-rfa-20261204220810 --repo C:/Users/dimas/swarm-coordinator \
    --out <series>/.verification/research-stage-a
python verification/scan/audit.py --scan <scans>/drv-20261205T072450Z-end \
    --out <series>/.verification/research-stage-a/audit \
    --reasons <series>/.verification/research-stage-a/audit/reasons.json
python verification/scan/validate.py --package <series>/.verification/research-stage-a \
    --scan <scans>/drv-20261205T072450Z-end --repo C:/Users/dimas/swarm-coordinator
```

The gates: the launch was typed at -1082 and its closing record awaited at
-1083; the staged copies -1114; the package and the audit -1117. The
validation follows this README, so the manifest covers it.
