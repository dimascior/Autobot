# Requirement reconciliation

Scan `drv-20261204T042145Z-end`, generation `gen:sha256:46b72c4550ab475e59ae8ad9109316ce3dcbb98ba54562cec98bd3a9ac74ccf9`. Before and after are each check's readings before and after the row's era, with how many records it read.

| Requirement | Commit | Era from | Scope | Mechanism | Fix | Proof | Before and after, by check | Current | Reason |
|---|---|---|---|---|---|---|---|---|---|
| D-TF-69 | `bae8067` | 2026-11-29T04:13:00Z | governed_read_only, lent | PASS | FAIL | PASS | CONTRACT_MARK: PASS; TERMINAL_CLAIM: FAIL (12) then FAIL (67); new work PASS; not applicable to 9 | PASS_FOR_NEW_WORK | TERMINAL_CLAIM fails after the era only in six sessions of pilot 4 (obj-eng-20261128195156), an objective begun before the era and resumed on each tree from B23 to B25. Every objective begun since reads PASS. |
| D-TF-70 | `bae8067` | 2026-11-29T04:13:00Z | any, revision | PASS | FAIL | PASS | REVISION_SELECTION: FAIL (3) then PASS (11); new work PASS; INPUTS_AS_ACCEPTED: OPEN (0) then PASS (11); new work PASS; INPUTS_READ: OPEN (0) then FAIL (11); new work PASS; CORRECTIONS_CARRIED: FAIL (3) then FAIL (16); new work PASS | PASS_FOR_NEW_WORK | INPUTS_READ and CORRECTIONS_CARRIED fail after the era only in pilot 4 (obj-eng-20261128195156), begun before it. Every objective begun since reads PASS. |
| D-TF-71 | `cef942b` | 2026-11-29T14:09:52Z | governed_read_only, lent | PASS | PASS | PASS | CONTRACT_MARK: PASS; TERMINAL_CLAIM: FAIL (16) then PASS (63); new work PASS; not applicable to 9; TERMINAL_EXACT_PATH: FAIL (16) then PASS (64); new work PASS; not applicable to 8 | PASS | - |
| D-TF-72 | `cef942b` | 2026-11-29T14:09:52Z | revision, staged | PASS | FAIL | PASS | STAGED_PARTS: FAIL (26) then PASS (48); new work PASS; INPUTS_READ: FAIL (2) then FAIL (9); new work PASS | PASS_FOR_NEW_WORK | INPUTS_READ fails after the era only in pilot 4 (obj-eng-20261128195156), begun before it. Every objective begun since reads PASS. |
| D-TF-73 | `cd6c713` | 2026-11-29T15:51:55Z | revision | PASS | FAIL | PASS | NOTE_MARK: PASS; RESULT_NAMES_NO_REVIEW: FAIL (5) then FAIL (9); new work FAIL | FAIL | One line of one new session names its review: line 12 of at_64c84dd2340bcc531cd7e899584ff000, the first self-repair's third build (pilot 4's at_3622a9fd is the other). The note that forbids it was in that session's contract (NOTE_MARK consistent) and the session did not follow it. A note cannot bind a session; its reviewer judged the commit itself, so nothing was decided on that line. Left as it is: the failure is real and stays visible. |
| D-TF-74 | `d04b9b8` | 2026-11-30T00:38:26Z | any | PASS | PASS | PASS | CORRECTIONS_LEDGER: FAIL (7) then PASS (8); not applicable to 4 | PASS | - |
| D-TF-75 | `da29249` | 2026-11-30T00:39:17Z | any | PASS | PASS | PASS | FULFILLMENT_RECORDED: FAIL (4) then PASS (20) | PASS | - |
| D-TF-76 | `77534d8` | 2026-11-30T00:37:32Z | any | PASS | PASS | PASS | SCAN_LIFECYCLE: OPEN (0) then PASS (207) | PASS | - |
| D-TF-77 | `865268a` | 2026-12-01T06:26:05Z | any | PASS | FAIL | PASS | ROUTE_INSTRUCTIONS: OPEN (0) then PASS (55); ROUTE_IDENTITY: OPEN (0) then FAIL (55) | FAIL | Three sessions whose gate ids collided with an earlier reviewer's before D-TF-99 (926d37c) gave every session its own: at_0b6b7ed2a2500719bd5b29e880b248a2, at_4a70f5007ca0253ca871eb380929a2bf, at_c352cad157ef39420754435d7e7e7caf. They are the defect before its fix and stay as records; every later session's route identity holds. |
| D-TF-78 | `3127f03` | 2026-12-01T05:15:14Z | any | PASS | PASS | PASS | PART_CHAIN: OPEN (0) then PASS (74) | PASS | - |
| D-TF-79 | `1a7f7cd` | 2026-12-01T05:41:20Z | any | PASS | PASS | PASS | END_STATE_CONVERGED: PASS (4) then PASS (20) | PASS | - |
| D-TF-80 | `865268a` | 2026-12-01T06:26:05Z | any | PASS | PASS | PASS | LAUNCH_IDENTITY: OPEN (0) then PASS (22) | PASS | - |
| D-TF-81 | `5dab6b3` | 2026-12-01T13:40:18Z | any | PASS | PASS | PASS | ENVIRONMENT_EVIDENCE: FAIL (3) then PASS (21); ENVIRONMENT_DIAGNOSIS: FAIL (3) then PASS (21) | PASS | - |
| D-TF-82 | `cf01fdf` | 2026-12-01T21:43:32Z | any | PASS | PASS | PASS | MAIL_CHAIN: OPEN (0) then PASS (65); MAIL_BINDING: OPEN (0) then PASS (65); MAIL_POLICY: OPEN (0) then PASS (48); MAIL_LIFECYCLE: OPEN (0) then PASS (65); MAIL_NOTICE: OPEN (0) then PASS (18); MAIL_READ: OPEN (0) then PASS (40); MAIL_REPLY: OPEN (0) then PASS (37); MAIL_FORWARD: OPEN (0) then PASS (4) | PASS | - |
| D-TF-83 | `8d3a6b9` | 2026-12-02T04:18:17Z | any | PASS | PASS | PASS | MAIL_ANSWER_READ: FAIL (4) then PASS (3); MAIL_READ: PASS (13) then PASS (27) | PASS | - |
| D-TF-84 | `e5c7a32` | 2026-12-02T16:46:05Z | any | PASS | PASS | PASS | OBJECTIVE_REALIZATION: FAIL (8) then PASS (16) | PASS | - |
| D-TF-85 | `e5c7a32` | 2026-12-02T16:46:05Z | any | PASS | PASS | PASS | ENGINEERING_REASONING_APPLIED: OPEN (0) then PASS (7); ENGINEERING_ROUTE: OPEN (0) then PASS (7) | PASS | - |
| D-TF-86 | `e5c7a32` | 2026-12-02T16:46:05Z | any | PASS | PASS | PASS | DESIGN_CONSTRAINTS: OPEN (0) then PASS (116) | PASS | - |
| D-TF-87 | `e5c7a32` | 2026-12-02T16:46:05Z | any | PASS | PASS | PASS | ORCHESTRATION_ROUTE: PASS (8) then PASS (9) | PASS | - |
| D-TF-88 | `30c9a90` | 2026-12-02T17:07:35Z | any | PASS | PASS | PASS | FINDING_OWNERSHIP: FAIL (229) then PASS (110) | PASS | - |
| D-TF-89 | `30c9a90` | 2026-12-02T17:07:35Z | any | PASS | PASS | PASS | OBJECTIVE_CANDIDATE: OPEN (0) then PASS (7); OBJECTIVE_PROMOTION: OPEN (0) then PASS (7); OBJECTIVE_DEDUPLICATION: OPEN (0) then PASS (7); OBJECTIVE_RELATION: OPEN (0) then PASS (7) | PASS | - |
| D-TF-90 | `f0c3c6e` | 2026-12-02T19:18:08Z | any | PASS | PASS | PASS | OBJECTIVE_RELATION: PASS (1) then PASS (6); FINDING_OWNERSHIP: FAIL (235) then PASS (104) | PASS | - |
| D-TF-91 | `3c8f6ac` | 2026-12-03T01:46:00Z | any | PASS | PASS | PASS | END_STATE_CONVERGED: PASS (9) then PASS (15) | PASS | - |
| D-TF-92 | `4dfc36c` | 2026-12-03T04:06:50Z | any | PASS | PASS | PASS | PUBLICATION_WAIT_OUTCOME: FAIL (1) then PASS (7); PUBLICATION_WAIT_BINDING: FAIL (1) then PASS (7); PUBLICATION_WAIT_AUTHORITY: FAIL (1) then PASS (7); PUBLICATION_WAIT_CLOSURE: FAIL (1) then PASS (7) | PASS | - |
| D-TF-93 | `06e9ac4` | 2026-12-03T04:07:46Z | any | PASS | PASS | PASS | ENVIRONMENT_DIAGNOSIS: FAIL (9) then PASS (15) | PASS | - |
| D-TF-94 | `13c0a1a` | 2026-12-03T07:56:41Z | any | PASS | PASS | PASS | ENGINEERING_FULFILLMENT: FAIL (1) then PASS (2); ENGINEERING_REVIEW_CURRENT: FAIL (1) then PASS (2) | PASS | - |
| D-TF-95 | `f4636ae` | 2026-12-03T21:57:49.845Z | any | PASS | PASS | PASS | OBJECTIVE_RECURRENCE: FAIL (1) then PASS (1) | PASS | - |
| D-TF-96 | `79b1ae1` | 2026-12-03T08:56:07Z | any | PASS | PASS | PASS | STANDING_RECEIPT: OPEN (0) then PASS (4); SELF_UPDATE_PUBLICATION: OPEN (0) then PASS (2) | PASS | - |
| D-TF-97 | `79b1ae1` | 2026-12-03T08:56:07Z | any | PASS | PASS | PASS | SELF_UPDATE_DEPLOYMENT: OPEN (0) then PASS (2); SELF_UPDATE_EFFECTIVE: OPEN (0) then PASS (2) | PASS | - |
| D-TF-98 | `b80893a` | 2026-12-03T11:58:09Z | any | PASS | PASS | PASS | ENGINEERING_CLOSURE: FAIL (1) then PASS (1) | PASS | - |
| D-TF-99 | `926d37c` | 2026-12-03T11:58:10Z | any | PASS | PASS | PASS | OWN_GATE_IDS: FAIL (100) then PASS (25) | PASS | - |
| D-TF-100 | `0ad8794` | 2026-12-03T16:07:13Z | any | PASS | PASS | PASS | CHANGE_REVIEW: FAIL (1) then PASS (3) | PASS | - |
| D-TF-101 | `0ad8794` | 2026-12-03T16:07:13Z | any | PASS | PASS | PASS | REVIEW_BEFORE_PUBLICATION: OPEN (0) then PASS (5); SELF_UPDATE_REVIEWED: OPEN (0) then PASS (2) | PASS | - |
| D-TF-102 | `c321d8a` | 2026-12-03T20:17:58.968Z | any | PASS | PASS | PASS | SELF_UPDATE_PUBLICATION: PASS (1) then PASS (1) | PASS | - |
| D-TF-103 | `c321d8a` | 2026-12-03T20:17:58.968Z | any | PASS | PASS | PASS | SELF_UPDATE_PUBLICATION: PASS (1) then PASS (1) | PASS | - |
| D-TF-104 | `c321d8a` | 2026-12-03T20:17:58.968Z | any | PASS | PASS | PASS | PUBLICATION_SETTLED: PASS (2) then PASS (2) | PASS | - |
| D-TF-105 | `c321d8a` | 2026-12-03T20:17:58.968Z | any | PASS | PASS | PASS | SELF_UPDATE_DEPLOYMENT: PASS (1) then PASS (1) | PASS | - |
| D-TF-106 | `063f8ae` | 2026-12-03T20:17:58.968Z | any | PASS | OPEN | PASS | SEAT_EVIDENCE: FAIL (9) then OPEN (0) | OPEN | Production has had no occasion: no decision has given a seat since the era. The post-era observation is deterministic (verification/scan/test_scan.py SeatObservationTests): asked by the runtime's own retention, a seat is refused on a design its review rejected and given on one it accepted; both tools read it alike and the row reads after PASS. Of nine earlier decisions two FAIL: the architecture seat ts_b6f1c94d, given on 2026-11-28 on three results of which two had been rejected, before the rule existed. |
| D-TF-107 | `262f475` | 2026-12-03T20:17:58.968Z | any | PASS | PASS | PASS | OBJECTIVE_PROMOTION: PASS (4) then PASS (3); OBJECTIVE_RELATION: PASS (4) then PASS (3) | PASS | - |
| D-TF-108 | `262f475` | 2026-12-03T20:17:58.968Z | any | PASS | OPEN | PASS | CANDIDATE_CONSTRAINTS: FAIL (4) then OPEN (0) | OPEN | Production has had no occasion: no candidate has stated design constraints since the era. The post-era observation is deterministic (verification/scan/test_scan.py ConstraintObservationTests): the runtime refuses constraints on the two other routes and admits them with ENGINEER_ELEVATED; both tools read it alike and the row reads after PASS. Four earlier candidates FAIL: the defect before the fix. |
| D-TF-109 | `0caf829` | 2026-12-03T20:17:58.968Z | any | PASS | PASS | PASS | DECISIONS_ANSWERED: PASS (85) then PASS (6) | PASS | - |

What each current verdict means, with how many rows have it:

- FAIL (2): a check fails over work begun after its era, or its mechanism or proof does not hold
- OPEN (2): nothing after its era to read; its tests stand for it
- PASS (34): its mechanism, its fix and its proof read PASS
- PASS_FOR_NEW_WORK (3): its mechanism and proof read PASS, and so does every check over the objectives begun after its era; what fails after the era belongs to objectives begun before it, whose older work came across
