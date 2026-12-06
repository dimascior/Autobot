# Research stage B: four streams, then six, and a restart that lost nothing

Work order 7, Phase 21, stages B and C, run as one objective,
obj-rfb-20261204234644, in two launches on code 4b9c348 (tree 12f93c2f) with
the frozen configuration sha256:3313b70e48541b3a…:

- **First launch** ln_38c4e596b7bb78ba48d4403634abe5ab, 23:46:44Z on
  2026-12-04. The Orchestrator asked question B of four streams
  (documentation, history, source, state), then question C of six (source,
  state, runtime, evidence, tester, challenge). The two-hour wall stopped the
  driver at 01:46:44Z with four of question C's sessions still running
  (`closing-first-launch.txt`: timed_out true, four attempts in flight).
- **Resume** ln_2a19707a4fdd45f6b215f29861e805bb, 02:12:10Z, after the first
  launch's end scan. The same objective, code and configuration ran again
  (`run_research_stage.py --resume`; `experiment-resume.txt` names the first
  launch's record and the four attempts). The four sessions had finished
  while no driver ran. The restarted driver adopted and collected all four in
  its first step (each VERIFIED and accepted, QUALIFYING), and the
  Orchestrator completed the run in its second (02:13:45Z). This is restart
  reconstruction of research state in production.

Every session ran on the route luna-6-max (gpt-6-luna, effort max).

## Result

| | Question B | Question C |
|---|---|---|
| Question | rq_051e3c775b6d935cc277f3301eebd22f: "Does the Taskforce record a publication request before any permit exists for a verified source change, and where is that request kept?" | rq_99ebe8e5848cf80374ba581534c09eb3: "Why did the second review of work order 6's launch B count for nothing, and does the current code still lose such a review?" |
| Streams | 4 of 4 COMPLETED | 6 of 6 COMPLETED |
| View | cv_7979901233fbdc0f1a5ce06702f48a0f: 3 of 3 subquestions MULTI_SURFACE_CORROBORATED | cv_c182b4982e3412eb4357acd72b08afac: 2 MULTI_SURFACE_CORROBORATED, 1 CONTESTED (the first contested subquestion in production) |
| Positions | 9 SUPPORTS, 3 INCONCLUSIVE | 15 SUPPORTS, 1 CONTRADICTS, 2 INCONCLUSIVE |
| Surfaces | DATABASE 156, SOURCE 23, DOCUMENT 17, GIT 7, VERIFICATION 2 | VERIFICATION 45, SOURCE 31, DATABASE 27, TEST 13, DOCUMENT 12, GIT 1 |
| Consumption | the Orchestrator 11 times, the Engineer once | the Orchestrator 4 times |

Research budget at the end: 2 questions, 10 internal streams, 10 packets, 10
research attempts. Engineering budget: 0 contracts, 0 attempts; the two
retention decisions went to research seats (source tracer, state reviewer),
and later retention proposals were refused for budget (correction C41).

## Measures (`measure-stage-b.txt`, `stage-record.txt`)

| Measure | Stage B (both launches) |
|---|---|
| Wall time | 146.6 min from start to completion, including the stop at the wall, the end scan and the resume; planning 1.87 min |
| Sessions | 10, from 24 to 66 min each |
| Governed commands | 548 (532 admitted) |
| Gate refusals | 16, all after a session's first admitted command |
| Time to first evidence | 32.0 min |
| Terminal conflicts | 0 (no terminal lent) |
| Database conflicts | 0 (one stable snapshot per question) |

## What this stage found

- Two questions asked one after the other do not fit one two-hour launch.
  Stages D and E became one question each, stage F got a longer wall, and the
  launcher gained `--resume`.
- **C38**: the scan read this stage's two launches as LAUNCH_IDENTITY FAIL
  (the browser route's instructions skipped). Fixed in fc79e35; this
  package's scan reads them PASS.
- **C41**: FULFILLMENT_RECORDED (D-TF-75) reads FAIL for this run: four
  RETAIN_SPECIALIST proposals were refused because the objective's two
  retention decisions were spent. Left open on the user's word (2026-12-05:
  no fixes now).

## What the scan reads

This package is built from `drv-20261205T072450Z-end` (integrity failures 0,
177 of 177 planted faults caught across 96 check kinds). The stage's own end
scans are in `scan-summary-drv-20261205T014756Z-end.txt` (first launch) and
`scan-summary-drv-20261205T021627Z-end.txt` (resume): integrity 0 and 177/177
each. `audit/requirement_reconciliation.md`: 35 PASS, 3 PASS_FOR_NEW_WORK, 1
OPEN, 15 FAIL, each with its reason.

## Records

Byte copies under `.txt` names: the stage text, both experiment and closing
records, the resume's check, the frozen configuration, the measures and the
scan summaries. `launcher-run_research_stage.py.txt` is the launcher's latest
version (sha256:3bfe70d4…); the first launch ran sha256:50fdef31… and the
resume sha256:df344990… (each experiment record's `launcher_sha256`).

## Regression

No full regression has run on 4b9c348 yet (work order 7, Phase 29). Its own
tests passed at commit time: the research fabric tests (88 passed) and the
scan suite (299 passed).

## How it was produced

As for `research-stage-a`, with `--objective obj-rfb-20261204234644`. The
gates: the first launch was typed at -1085 and awaited at -1086, its end scan
awaited at -1092; the resume's check -1090, typed at -1094, awaited at -1095,
its end scan awaited at -1097; the staged copies -1115; the package and the
audit -1118. The validation follows this README, so the manifest covers it.
