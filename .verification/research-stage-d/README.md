# Research stage D: ten internal streams at once, and what they exposed

Work order 7, Phase 21, stage D: one question asked of all ten internal
research streams at once. One objective, obj-rfd-20261205024604, in two
launches on code fc79e35 (tree 6b13b279: exact quoting, the `excerpt` recipe
and the scan's fix for extended routes) with the frozen configuration
sha256:3313b70e48541b3a…:

- **First launch** ln_beb82ca8efc2838b13d01cb6fb75df77, 02:46:04Z on
  2026-12-05. The Orchestrator asked the question with REQUEST_RESEARCH; the
  Engineer assessed all ten units READY and all ten contracts were admitted
  at 02:49:35Z and staffed at 02:50:29Z. The two-hour wall stopped the driver
  with five units COMPLETED and five sessions still running
  (`closing-first-launch.txt`).
- **Resume** ln_9a3fb9fbfbe60914eee93785f56ee486, 05:37:13Z, after the first
  launch's 47-minute end scan (`experiment-resume.txt`). Its first step
  collected the sessions that had finished: two VERIFIED and accepted; the
  runtime stream's attempt REJECTED by verification; the state stream's
  attempt FAILED for integrity ("provider_command_missing_governance",
  correction C40). The Engineer diagnosed the integrity problem TRANSIENT.
  The Orchestrator retried both units (05:39:38Z), then retired the state unit
  before its retry was staffed (05:40:17Z). The history stream's session was
  accepted at 05:44:14Z and the runtime retry at 07:21:44Z; the run completed
  at 07:22:19Z.

Every session ran on the route luna-6-max (gpt-6-luna, effort max).

## Result

| What | Record |
|---|---|
| Question | rq_9382ffcde49bf111c0680288c6049063: "Where does Autobot make sure that read-only work changes nothing, and what shows that this held in production?" |
| Units | 9 COMPLETED, 1 CANCELLED (state) |
| Packets | 11; every accepted packet grounded completeness 1.0; the state stream's packet is empty (its blocks were not valid JSON, "Extra data") and scores 0 |
| View | cv_6836204987905fb055ee907038379482: 2 MULTI_SURFACE_CORROBORATED, 1 CONTESTED, 1 SINGLE_STREAM; positions 22 SUPPORTS, 2 CONTRADICTS, 12 INCONCLUSIVE |
| Evidence surfaces | 7: SOURCE 67, VERIFICATION 38, DOCUMENT 32, TEST 30, DATABASE 17, GIT 12, RUNTIME 12 |
| Consumption | the Orchestrator was shown the view 15 times |
| Research budget | 1 question, 10 internal streams, 11 packets, 11 research attempts |
| Engineering budget | 2 contracts, 1 attempt, 2 repairs, 2 retention decisions (see C39 and C41) |

## Measures (`measure-stage-d.txt`, `stage-record.txt`)

| Measure | Stage D (both launches) |
|---|---|
| Wall time | 275.8 min (02:46:04Z to 07:21:49Z), including the stop at the wall, a 47-min end scan and the resume; planning 3.5 min |
| Sessions | 11 (the ten streams and one retry) |
| Governed commands | 1,357 (1,320 admitted) |
| Gate refusals | 37, all after a session's first admitted command; 26.2 min in refused cycles |
| Time to first evidence | 62.4 min, about twice stages A and B, with ten sessions starting at once |
| Terminal conflicts | 0 (no terminal lent) |
| Database conflicts | 0 (RESEARCH_DATABASE_SNAPSHOT PASS for all four snapshots so far) |

## What this stage found (recorded, not fixed)

The user's word, 2026-12-05: "we dont need to do fixes in this moment". These
are recorded as corrections in `.verification/corrections/README.md` and left
open.

- **C39**: research retries spent the engineering budget. The two RETRY_UNIT
  decisions on research units were counted as engineering repairs, and the
  retried units' sequences as engineering contracts and an attempt. The
  scan's RESEARCH_BUDGET check reads PASS and did not catch it.
- **C40**: one command of the state stream's session ran with no gate
  decision: `Get-ChildItem -Force .autobot`, a listing of the session's own
  folder (Codex item exec-4762b1c6-a776-48eb-b870-c1701012e1f7, source
  `unified_exec_startup`, 02:52:56Z to 02:53:06Z, while ten sessions started).
  `ungated-command-at_6f7ecdf7.txt` is that line of the session's transcript.
  GATE_COVERAGE reads FAIL for that session (126 governed commands, 125
  admitted). The integrity check failed the attempt, as designed. Why the gate
  saw no decision for it is not yet known.
- **C41**: FULFILLMENT_RECORDED (D-TF-75) reads FAIL for this run (recorded
  LIMIT_EXHAUSTED): four RETAIN_SPECIALIST proposals were refused because the
  objective's two retention decisions were spent by research seats.
- Ten sessions at once outran two hours; stage F's wall became four hours.

## What the scan reads

This package is built from `drv-20261205T072450Z-end`, the resume's end scan
(`scan-summary-drv-20261205T072450Z-end.txt`): integrity failures 0, 177 of
177 planted faults caught across 96 check kinds. LAUNCH_IDENTITY reads 35 of
35 PASS (correction C38 holds). RETRY_CONTRACT reads PASS after its era for
the first time. Every research check kind reads PASS: CORROBORATION,
EVIDENCE_REFERENCE, REVIEW_PACKET, SESSION_CONTEXT_PROFILE,
RESEARCH_PACKET_FRESHNESS, RESEARCH_ROUTE and RESEARCH_TERMINAL_ISOLATION 23
each; RESEARCH_CONSUMPTION 34; RESEARCH_BUDGET 6; RESEARCH_CATALOG 5;
RESEARCH_QUESTION, RESEARCH_FANOUT, RESEARCH_STREAM_INDEPENDENCE and
RESEARCH_DATABASE_SNAPSHOT 4. The first launch's end scan
(`scan-summary-drv-20261205T044821Z-end.txt`) read integrity 0 and 177/177.

`audit/requirement_reconciliation.md`: 35 PASS, 3 PASS_FOR_NEW_WORK, 1 OPEN,
15 FAIL, each with its reason. D-TF-120 now reads PASS; D-TF-75 now reads FAIL
(C41).

## Records

Byte copies under `.txt` names: the stage text, both experiment and closing
records, the launch check and the checkout move, the frozen configuration,
the measures, the scan summaries and the one transcript line.
`launcher-run_research_stage.py.txt` is the version that ran the resume
(sha256:3bfe70d4…); the first launch ran sha256:df344990…
(`experiment-first-launch.txt`).

## Regression

No full regression has run on fc79e35 yet (work order 7, Phase 29). Its own
tests passed at commit time: the research fabric tests at 2985114 (90 passed)
and the scan suite at fc79e35 (300 passed).

## How it was produced

As for `research-stage-a`, with `--objective obj-rfd-20261205024604`. The
gates: the launch check and checkout move -1101, typed at -1103, awaited at
-1104, its end scan awaited at -1106; the resume typed at -1108 and awaited at
-1109; the measures and staged copies -1112 and -1113; the package and the
audit -1116. The validation follows this README, so the manifest covers it.
