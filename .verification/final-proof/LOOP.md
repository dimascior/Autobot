# The self-improvement loop, step by step

Work order 5, sections 22, 23 and 30. Every row names the durable record of
its step and the sealed document that carries it. Times are the records'
(2026-12-03 unless said). The loop shown is the second self-repair; the first
one has the same steps in `self-repair-proof-1`.

## The loop (section 22)

| Step | What happened | Record | Where |
|---|---|---|---|
| **The runtime** | Autobot runs from 074c6e1, with `self_update` on in its frozen configuration only. | launch ln_3d52acfac14a7e14c612c584b60eefcd, 20:17:58.968Z, configuration `0aa2e598…` | `self-deployment-proof/configuration_identity.json` |
| **A defect in Autobot is found** (finding) | A session reads Autobot's own admission against one rule and reports two faults. | sq_fdebe7d19f0eb68d987be2b8b63daa20; fnd:54dde3d3…, fnd:59456e03…, admitted 20:56:23.717Z | `self-repair-proof/findings.json` |
| **The Engineer owns and diagnoses it** | Both findings are the Engineer's; it proposes one fix from both. | oc_9dea0d3c7b4eb4b74a3dbaeb23bb34c1, 20:56:30.681Z | `self-repair-proof/finding_ownership.json`, `objective_candidates.json` |
| **An objective of its own** (objective) | Admitted in one transaction: MINTED, REQUIRED_BY the one that found it, received under the standing objective. | obj-cand-c00be70f04329bac; receipt sr_b75f45b15d8617c0e4ad2ab4a2d77f6a | `self-deployment-proof/objective_relations.json`, `self_deployment.json` |
| **Planning** | The Coordinator routes it from its declaration. The Delegator plans two units: the change and its review. | cd_dac8588424b9327098630665ab8e8485, 20:58:44.821Z; run_303326ca26018d393ea6fe48da75af43 | `coordinator_decisions.json`, `orchestration_run.json`, `orchestration_nodes.json` |
| **Engineer.Assessment** | Both units READY before either ran. | er_9b22ee396eabbe2b4d5cd83cb44e3b00, er_db121d14dc4537976450609bc3dfa490 | `engineering_assessments.json` |
| **Taskforce execution** (execution) | The builder from a retained seat, the reviewer from an established one. | asg_adbe62acab97205975d5504308ef68e6 (21:01:05.144Z); asg_03306fb5ad1b37d1dfca442b7c7fb573 (21:15:39.594Z) | `assignments.json`, `sessions.json` |
| **The candidate** | Two files, frozen before its review. | cnd_33a815ffaa94f8db56005cc12a930c58, 21:15:38.783Z; commit f4636aed3278f60d3612d64e11d2a78a1f54786b, tree cfdf480d… | `self_deployment.json` |
| **Verification** | The assertions a1, a2 and role-transform/builder PASS. | at_b05c3bb3273f4d5369534c4c70167f1b | `verification_receipts.json` |
| **Independent review** | From that exact commit, before publication: EXAMINED, ACCEPT_WITH_NOTES. | sq_1bf4bf327787f87cdf6d9f939c94d18a, at_7331cbeb05c6e7050cc83db282e60e7e, 21:39:27.166Z | `change_review.json` |
| **Publication authority** | The operator's standing scope; the grant, then the permit for one use. | event 1082, 21:39:32.061Z; journal 12075, 21:39:46.887Z | `self_deployment.json` (`authority`) |
| **Publication** | Compare and swap of `refs/heads/main`, 074c6e1 → f4636ae. | in_074d9334cb7d0545d6212887df6137e2, HAPPENED, 21:39:46.980Z | `self_deployment.json`, `transition_journal.json` |
| **Fulfillment** | The fix's run is FULFILLED by its accepted review. | 21:39:52.308Z, `change-review/v1` | `fulfillment_status.json` |
| **Deployment** | The deployment checkout moves to f4636ae. | event 1084, 21:40:03.922Z | `self_deployment.json` |
| **The new runtime** | The driver restarts; its launch identity names f4636ae. | ln_ae102e9dae31aa242c0001d467f0f3f7, 21:57:49.845Z | `self_deployment.json` |
| **Effectiveness** | The fix's own five tests run from the deployed code. | event 1085, 21:57:51.250Z, "5 passed in 0.33s" | `self_deployment.json` |
| **The corrected behavior, in production** | The same problem is reported again after its objective completed (23:54:38.150Z): a new objective, with a record that it came back. | rc_962aa0b4164903ea9365fe43c869bb5e; obj-cand-8ab197953290f8b7-r2, MINTED 2026-12-04T00:33:57.578Z, COMPLETE and FULFILLED 01:18:55.951Z | `recurrence-proof` |
| **Independent scan** | Two tools that import nothing of Autobot read the copies and agree. | drv-20261204T015353Z-end, gen:sha256:884f452c58fa36818aa016d2dd63c87ffab81e38855b70cae0c3ba4704f7caa9 | `scan-summary-drv-20261204T015353Z-end.txt` |
| **The requirements** | D-TF-95, D-TF-96 and D-TF-97: mechanism, fix and proof PASS. | `audit/requirement_reconciliation.md` | here |

Kept apart, each with its own record: the finding, the objective, the plan,
the execution, the verification, the review, the publication, the deployment,
the effect and the fulfillment.

## The authority (section 23)

Who may publish is decided by records, never by the sessions that did the
work:

- **The operator** made the standing objective and its scope
  (`bca10b2e…`, 16:48:17.878Z), and turned `self_update` on in the launch's
  frozen configuration.
- **The Engineer** proposed the work. It cannot grant a permit.
- **The Delegator** planned and decided on the units. It cannot grant a
  permit.
- **The Taskforce** staffed and ran them, and applies the standing allowance
  to the candidate its review accepted. What the allowance may do is bounded
  by the recorded scope: one repository, one branch, no frozen authority
  surface, three publications per driver start.
- **The Sequencer** granted the permit, ran the effect and accepted the
  result.

The whole chain of each self-publication, entry by entry, is in
`self-deployment-proof/self_deployment.json`.

## What the work order asked to see (section 30)

| Standard | Shown by |
|---|---|
| **Organizational autonomy**: Coordinator, Engineer or Orchestrator, Engineer.Assessment, Taskforce, verifier, owner | every production run; the loop above end to end |
| **Organizational learning**: work, retention, established seats, later staffing from them | At the end three members hold six seats, three of them established by their accepted work. The second fix was built from the seat the first one earned (ts_959e7138cebe860137ecfce640e17b60, retained 19:49:17.411Z) and reviewed from an established one. The architecture seat's count is questioned by `ADVERSARIAL-REVIEW.md`. |
| **Semantic engineering governance**: design, review, revision, ACCEPT, truthful fulfillment | `engineering-review-proof` (REJECT, revision, ACCEPT, FULFILLED); `objective-relation-proof` (closed on a REJECT, recorded COMPLETED_WITH_REJECTED_WORK) |
| **Self-repair**: defect, diagnosis, objective, fix, verification, independent review | `self-repair-proof-1` (three REJECTs, then ACCEPT), `self-repair-proof` |
| **Self-deployment**: accepted fix, authority, publication, deployment, new runtime, corrected behavior, independent proof | `self-deployment-proof`, `recurrence-proof` |
