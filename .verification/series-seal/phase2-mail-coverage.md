# Phase 2: the production mail proof, checked against the work order

The production mail proof was finished, packaged, validated, sealed,
committed and pushed before this work order arrived:
- package `.verification/mail-proof-2` (objective `obj-eng-20261202045442`,
  run `run_f9716e68b31a8ac1c16d70c856c82476`);
- generation `gen:sha256:49cea562555b73c18198814880e650e0e65859dfee5aea030f9b272e92052e04`
  (scan mail-prod-3, read from the driver's end-scan copies of
  `drv-20261202T080558Z-end`, `gen:sha256:91365773…9775`);
- scan planted-fault matrix 52 of 52 over 38 check kinds; package matrix
  12 of 12, all four mail faults among them;
- independent validation PASS on ten checks (ENVELOPE, LOCATORS, CAS,
  D-TF-71, D-TF-72, D-TF-73, C8, CLOSURE, REGRESSION, D-TF-82);
- commits `1d23e4c9a7def506bf4d85fd322df7ed19d1f49e` and
  `b06acaae6fe7d32f1fd1347fd71e4edcaa4e4c0d` on `autobot/b27-series`,
  pushed (gates 503, 510);
- read back from Git (`git archive b06acaa .verification/mail-proof-2`)
  and checked against its manifest: HOLDS, 40 files, manifest
  `ba1c81680aeac22d3b92548f1503898b849a31b6f69db74176bca3865bb37987`
  (gate 510). The manifest names each file's sha256, so the check is byte
  equality of every file with the validated package.

Nothing in it is redone here. This record maps the work order's phase 2 onto it.

## The chain the order names, hop by hop

| Hop | Record | Check |
|---|---|---|
| Taskforce session → outbox | readme_facts (`at_dc8ddb77…`) wrote `readme-scope-question.json`; collection `mc_7aa140d0…`, file sha256 `738c5061…` | MAIL_BINDING (the outbox file's bytes, its session) |
| → router → Engineer mailbox | QUESTION `mm_d728c1ef…` CREATED, ADMITTED, DELIVERED to `ENGINEER@obj-eng-20261202045442` | MAIL_POLICY, MAIL_LIFECYCLE |
| → Engineer FORWARD | the Engineer's reasoning `mr_abea0b2a…` read it; action FORWARD → `mm_d1830e93…` (forward `mf_b6c02dc8…`); the question ends FORWARDED, CLOSED | MAIL_READ, MAIL_FORWARD (provenance, body = the original's) |
| → Orchestrator mailbox | `mm_d1830e93…` ADMITTED, DELIVERED to `ORCHESTRATOR@run_f9716e68…`, OBSERVED_READ by the Delegator's reasoning `mr_c113ef01…` (input digest `a39b423b…`, record `sha256:aa0a689f…` names the forward and its body sha256) | MAIL_READ |
| → Orchestrator SEND_MESSAGE | orchestration cycle 115, the same input digest `a39b423b…` (recorded 04:57:48.591Z): SEND_MESSAGE NOTICE, applied as notice `mn_361e62b9…`, first copy `mm_c51f9012…` to readme_facts | MAIL_NOTICE, MAIL_POLICY |
| → later Taskforce session | runbook_sections (`at_ffe8a274…`) launched 05:10:15Z with the copy `mm_f6ff25c3…` in its inbox (delivery `md_f7da3be3…`, STAGED then DELIVERED) | MAIL_LIFECYCLE (staged bytes, index, delivery), MAIL_NOTICE |
| → session response | OBSERVED_READ at 05:12:19.652Z in the transcript's first 154,511 bytes (`sha256:2efa11e5…`), then ANSWER `mm_116213b5…` collected from its outbox | MAIL_READ, MAIL_ANSWER_READ, MAIL_BINDING |
| → router → Orchestrator → ACKNOWLEDGE | the answer delivered to the Delegator's mailbox, read, ACKNOWLEDGED | MAIL_REPLY (reply linkage; only the owner disposes, by an action bound to its reasoning) |

`mail.json` names the second half as `delegator_to_later_session`: shown,
nothing missing. The first half is `session_to_engineer_to_delegator`:
collected, read by the Engineer, forwarded, read by the Delegator. Its
"answer delivered to the session" is missing: the Delegator answered the
forward only after readme_facts had finished, and the router refused all 17
answers ("the session has finished"; finding 1 of the package). So the
package's mail verdict is OPEN for that one leg, with no failing check.

## The properties the order names, and the check that proves each

| Property | Check (verification/scan/verify.py `mail_checks`) |
|---|---|
| MAIL_CHAIN | MAIL_CHAIN: id = its digest, body hashes to its content sha256, mailbox chain gapless, id once |
| MAIL_POLICY | MAIL_POLICY: the route policy for each admitted message |
| MAIL_DELIVERY | MAIL_LIFECYCLE's delivery part: a session's message staged once, into that session, as the bytes admitted, listed in the inbox index, then delivered; delivery record and events agree |
| MAIL_READ | MAIL_READ: a session's read shown in its transcript, in the bytes the read names, with which its admitted transcript begins; a role's read named by its reasoning record |
| sender binding | MAIL_BINDING: a session's message bound to its sender's assignment; an outbox message is the bytes that session wrote |
| recipient binding | MAIL_BINDING: recipient = mailbox |
| mailbox ownership | MAIL_BINDING: the mailbox's owner is the message's objective and run |
| content hash | MAIL_CHAIN (body sha256) |
| staged-byte hash | MAIL_LIFECYCLE (staged bytes hash to the delivery sha256; the staging names them) |
| reply linkage | MAIL_REPLY |
| forward provenance | MAIL_FORWARD |
| notice lifecycle | MAIL_NOTICE (a copy only while the notice is in effect; every session launched in effect given one) |
| role-authority separation | MAIL_POLICY (who may send what to whom) and MAIL_REPLY (only the mailbox's owner disposes, by an action bound to its reasoning) |

For this objective's 33 messages and 1 notice no mail check fails
(`mail.json` `failing: []`). Over the whole ledger at the generation:
MAIL_CHAIN 50/0, MAIL_BINDING 50/0, MAIL_LIFECYCLE 50/0, MAIL_POLICY 33/0
(17 not admitted), MAIL_NOTICE 18/0, MAIL_READ 28/0, MAIL_REPLY 23/0,
MAIL_FORWARD 4/0, MAIL_ANSWER_READ 3 PASS after D-TF-83's era and 4 FAIL
before it (the first proof's copies, the defect the fix removed).

The order's MAIL_DELIVERY is not a check of its own in the scan; it is the
delivery half of MAIL_LIFECYCLE.

## The states the order names

`src/intelligence/mail.py` has exactly these: CREATED; open: ADMITTED,
STAGED, DELIVERED, OBSERVED_READ; disposed: RESPONDED, ACKNOWLEDGED,
FORWARDED; final: EXPIRED, WITHDRAWN, REFUSED, CLOSED. MAIL_LIFECYCLE checks
every message's events against the transition table `NEXT`. In this run's
records (`mail.json` lifecycles):
- the question: CREATED → ADMITTED → DELIVERED → OBSERVED_READ → FORWARDED
  → CLOSED;
- the forward: CREATED → ADMITTED → DELIVERED → OBSERVED_READ → EXPIRED;
- the notice's copies: CREATED → ADMITTED → STAGED → DELIVERED →
  OBSERVED_READ → CLOSED, and for the three copies their sessions answered,
  … → OBSERVED_READ → RESPONDED → CLOSED;
- the answers that reached the Delegator: CREATED → ADMITTED → DELIVERED →
  OBSERVED_READ → ACKNOWLEDGED → CLOSED;
- the 17 answers the router refused: CREATED → EXPIRED. They were never
  admitted, and they expired with the run's mail at the end state.

WITHDRAWN and REFUSED do not occur in this run's message rows.
