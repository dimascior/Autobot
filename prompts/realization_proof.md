Design how the organization closes out admitted work that is still waiting
when its objective ends (the production proof of the engineering-design
route, work order 2026-12-02, phases 13 and 14).

Today an objective can end while one of its authority sequences is READY:
admitted, never staffed, and planned by nobody once its objective is gone.
Production holds one such sequence now. Design it; do not build it:
- which role notices leftover READY work when an objective ends, and when;
- the typed decision that retires it, and what that decision records
  before it is applied;
- which authority transition the retirement uses, or why none of the
  existing ones fits;
- how the organization's end state and the objective's fulfillment record
  the retired work;
- the tests that would prove the design.

Read the code the design touches in your working directory:
src/intelligence/closure.py, src/intelligence/taskforce.py,
src/intelligence/driver.py, src/intelligence/planstore.py and
docs/architecture/orchestration/RUNBOOK.md. Read src/autobot/sequencer.py
only to learn which transitions exist. Cite path:line for every claim.

Report as a finding anything the design depends on that the code you read
does not settle: that is follow-up work inside this objective.

The first unit also reads ProductionCoordinatorPolicy in
src/intelligence/coordinator.py and states, as a finding of its own, how
it counts an objective's design constraints. That defect is outside this
objective: the Engineer proposes it as an objective candidate of its own
(relation DISCOVERED_BY, declared ORCHESTRATOR_ELEVATED: research the
Delegator decomposes) and does not plan it here.

The research is read-only: no session edits a file.
