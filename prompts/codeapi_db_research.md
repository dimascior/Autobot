# Autobot Research Objective: Database-Driven Architecture Analysis

## Goal

Query the autobot authority databases (intelligence.db, autobot.db) through visible VS Code terminals and produce a structured architecture analysis. This objective requires five parallel work streams, each matching a distinct capability:

1. **Architecture Review** (architecture:reviewer) — Review the orchestration graph structure, node decomposition quality, edge dependency correctness, and completion policy design across all active objectives
2. **Software Implementation Analysis** (software_implementation:builder) — Query and document the sequence lifecycle, attempt state machine, content-addressed object store, and transition journal integrity
3. **Security Review** (security_review:reviewer) — Audit the authority model: lease fencing, admission attribution, delegation contract lifecycle, and the finding that registry admission accepts caller-supplied submitted_by without authentication
4. **Research Investigation** (research:investigator) — Investigate specialist assignment patterns, staffing utilization, cycle reasoning traces, and why cycles 17-21 produced zero proposals despite 15 READY sequences
5. **Verification** (verification:reviewer) — Verify the 16 existing findings from prior sessions against current database state, confirm which REJECTED attempts had valid grounds, and assess whether VERIFICATION_FAILED outcomes were correct

Each work stream creates its own visible terminal session through the CODEAPI bridge, runs its queries independently, and produces findings in its domain.

## CODEAPI Terminal Bridge — Discovery and Execution Sequence

The swarm-coordinator VS Code window runs a CODEAPI runtime on the loopback network. Each specialist session uses this sequence to discover the runtime, create a visible terminal, and run queries.

### Step 1: Discover the CODEAPI Port

Scan ports 47337 through 47400 for a healthy CODEAPI runtime serving the swarm-coordinator workspace.

```
GET http://127.0.0.1:{port}/health
```
Expect: `{"status":"ok","timestamp":"..."}`

Then read the session identity:
```
GET http://127.0.0.1:{port}/session
```
Look for `workspaceUri` containing `swarm-coordinator`. The last verified port for this workspace is **47339**, with:
- `codeapiRuntimeId`: `4e256152-9727-42c9-8534-71ed84931cd4`
- `codeapiWindowId`: `021da224-b06d-4f39-adad-9c5b9ae56c1c`

If port 47339 is unresponsive, scan upward through the band until you find a healthy runtime whose `workspaceUri` contains `swarm-coordinator`.

### Step 2: Verify Existing Terminals

An existing visible terminal `tmwu6lw770` may already be alive on this port:
```
GET http://127.0.0.1:{port}/term/list
```
Look for entries with `"alive":true` and `"surface":"vscode-terminal"`. Each specialist session should create its own terminal rather than sharing one.

### Step 3: Create a Visible PowerShell Terminal

Each specialist creates its own visible PowerShell terminal in the VS Code window:
```
POST http://127.0.0.1:{port}/term/create
Content-Type: application/json

{"shell":"powershell.exe","show":true,"cwd":"C:\\Users\\dimas\\swarm-coordinator"}
```
Expect: `{"id":"tm...","shell":"powershell.exe","cwd":"...","pid":NNNN,"surface":"vscode-terminal"}`

Confirm the terminal appears on `/term/list` with `alive:true` and `surface:"vscode-terminal"`.

### Step 4: Write a Command

```
POST http://127.0.0.1:{port}/term/{terminal_id}/write
Content-Type: application/json

{"data":"your command here","enter":true}
```
Returns `{"id":"...","wrote":N}` — this confirms bytes were accepted. It is transport confirmation only.

### Step 5: Read the Output

Wait 2-3 seconds for execution, then:
```
GET http://127.0.0.1:{port}/term/{terminal_id}/read?tail=50000
```
Returns `{"id":"...","bytes":N,"buffer":"..."}` — the buffer contains raw ANSI/VT sequences. Strip ANSI escape codes to get clean text.

### Step 6: Repeat

Write additional commands and read their output. Each write/read cycle is independent. For long-running queries, increase the wait and the tail parameter.

## Database Schemas

### intelligence.db — Located at `C:\Users\dimas\swarm-coordinator\intelligence.db`

**objectives** — The active research objectives
```
objective_id, text, authored_by, status, created_utc, completed_utc, consumed_in_cycle, constraints
```

**orchestration_runs** — Active orchestration runs
```
orchestration_id, objective_id, coordinator_decision_id, mode, status, created_utc, completed_utc, completion_policy, created_by
```

**orchestration_nodes** — Work decomposition nodes
```
node_id, orchestration_id, node_key, title, description, work_profile, organizational_role, realization_kind, capability, resource_scope, execution_profile, status, completion_policy, created_by_decision, supersedes_node_id, created_utc, completed_utc
```

**orchestration_edges** — Dependencies between nodes
```
edge_id, orchestration_id, source_node_id, target_node_id, dependency_kind, required_acceptance, status, released_utc, authority_edge_kind, authority_edge_target, acceptance_receipt_sha256, dependency_release_receipt_sha256, selected_output_sha256
```

**project_assignments** — Specialist assignment history
```
assignment_id, project_id, specialist_id, sequence_id, attempt_ordinal, attempt_id, call_id, objective_id, capability, role, provider, model, selection_path, decided_by, selected_reason, standing_at_assignment, authorized_by_proposal, assignment_decision, execution, status, outcome, selected_utc, settled_utc, orchestration_node_id
```

**findings** — Research findings with evidence
```
finding_id, attempt_id, sequence_id, call_id, role, finding_class, affected_component, evidence_refs, significance, suggested_follow_up, confidence, relation_to_requirement, admitted_utc, consumed_in_cycle, statement
```

**proposals** — Engineer proposals
```
proposal_id, cycle_id, class, objective_id, status, rationale, body, candidate, contract_digest, task_contract_id, admission_id, sequence_id, snapshot_entries, snapshot_head
```

**cycle_reasoning** — Reasoning traces per cycle
```
cycle_id, input_digest, policy_id, proposals, exchange, recorded_utc
```

**planning_events** — Journal of state transitions
```
journal_seq, entry_hash, event_kind, machine, subject_id, rule, facts, recorded_utc, consumed_in_cycle
```

**orchestration_reasoning** — Orchestrator decision traces
```
orchestration_cycle_id, input_digest, policy_id, decisions, application_results, objectives, route_metadata, recorded_utc
```

**capability_demonstrations** — Evidence of specialist capability
```
demonstration_id, specialist_id, seat_id, assignment_id, project_id, standing, capability, role, environment, system_domains, sequence_id, attempt_id, call_id, task_contract_id, record_hash, contract_digest, verification_refs, evidence_refs, criteria, outcome, observed_findings, recorded_utc
```

### autobot.db — Located at `C:\Users\dimas\swarm-coordinator\autobot.db`

**sequences** — Task contract lifecycle
```
sequence_id, record_hash, requirement_digest, contract_digest, state, version, fence, current_attempt_id, created_utc, updated_utc, repairs_used
```
States: READY, BLOCKED, EXECUTING, FINISHED, COMPLETED, ABANDONED, DELEGATION_REVOKED, SUPERSEDED

**attempts** — Execution attempts per sequence
```
attempt_id, sequence_id, state, version, fence, attempt_contract_hash, created_utc, updated_utc
```
States: RUNNING, FINISHED, VERIFIED, REJECTED

**attempt_verifications** — Verification outcomes per attempt
```
verification_id, attempt_id, assertion_id, mode, verifier_id, outcome, by_principal, receipt_sha256, environment_sha256, recorded_utc
```

**attempt_witnesses** — Evidence witnesses per attempt
```
admission_id, attempt_id, witness_kind, producer, content_sha256, call_id, native_session_id, admitted_utc
```

**attempt_receipts** — Completion receipts
```
admission_id, attempt_id, content_sha256, completeness, evidence_complete_by_utc, minter, call_id, admitted_utc
```

**objects** — Content-addressed store
```
object_hash, kind, content_address, minted_utc
```
Kinds: TaskContractRecord, AttemptContract

**instance_lease** — Sequencer lease (single-writer)
```
lease_key, holder, epoch, acquired_utc, expires_utc
```

**transition_journal** — Append-only state transition log
```
seq, entry_hash, previous_hash, payload, appended_utc
```

**records** — Task contract records
```
record_hash, task_contract_id, requirement_digest, contract_digest, content_address, eligibility, frozen_utc
```

## Per-Stream Queries

### Architecture Review Stream (architecture:reviewer)

```powershell
sqlite3 intelligence.db "SELECT objective_id, status, created_utc, substr(text,1,80) FROM objectives ORDER BY created_utc"
sqlite3 intelligence.db "SELECT orchestration_id, objective_id, mode, status, created_utc FROM orchestration_runs"
sqlite3 intelligence.db "SELECT node_id, orchestration_id, node_key, organizational_role, capability, status FROM orchestration_nodes ORDER BY orchestration_id, created_utc"
sqlite3 intelligence.db "SELECT s.node_key as source, t.node_key as target, e.dependency_kind, e.status FROM orchestration_edges e JOIN orchestration_nodes s ON e.source_node_id = s.node_id JOIN orchestration_nodes t ON e.target_node_id = t.node_id"
sqlite3 intelligence.db "SELECT status, COUNT(*) FROM orchestration_nodes GROUP BY status"
sqlite3 intelligence.db "SELECT orchestration_cycle_id, policy_id, substr(decisions,1,200), recorded_utc FROM orchestration_reasoning ORDER BY recorded_utc DESC LIMIT 5"
```

### Software Implementation Stream (software_implementation:builder)

```powershell
sqlite3 autobot.db "SELECT state, COUNT(*) FROM sequences GROUP BY state"
sqlite3 autobot.db "SELECT sequence_id, state, current_attempt_id, created_utc, updated_utc, repairs_used FROM sequences WHERE state IN ('READY','BLOCKED','EXECUTING') ORDER BY created_utc"
sqlite3 autobot.db "SELECT a.attempt_id, a.sequence_id, a.state, a.created_utc, a.updated_utc FROM attempts a ORDER BY a.created_utc"
sqlite3 autobot.db "SELECT kind, COUNT(*) FROM objects GROUP BY kind"
sqlite3 autobot.db "SELECT seq, substr(payload,1,200), appended_utc FROM transition_journal ORDER BY seq DESC LIMIT 20"
sqlite3 autobot.db "SELECT * FROM instance_lease"
sqlite3 autobot.db "SELECT record_hash, task_contract_id, eligibility, frozen_utc FROM records ORDER BY frozen_utc DESC LIMIT 15"
```

### Security Review Stream (security_review:reviewer)

```powershell
sqlite3 autobot.db "SELECT * FROM instance_lease"
sqlite3 autobot.db "SELECT admission_id, state, submitted_by, decided_utc FROM admissions ORDER BY decided_utc DESC LIMIT 20"
sqlite3 intelligence.db "SELECT finding_id, finding_class, significance, affected_component, substr(statement,1,200) FROM findings WHERE finding_class IN ('security_issue','verification_gap') ORDER BY admitted_utc"
sqlite3 intelligence.db "SELECT proposal_id, cycle_id, class, status, substr(rationale,1,150) FROM proposals WHERE class='RETAIN_SPECIALIST' OR class='ASSIGN_SPECIALIST' ORDER BY rowid DESC LIMIT 15"
sqlite3 autobot.db "SELECT av.verification_id, av.attempt_id, av.mode, av.outcome, av.by_principal, av.recorded_utc FROM attempt_verifications av ORDER BY av.recorded_utc DESC LIMIT 15"
sqlite3 intelligence.db "SELECT assignment_id, specialist_id, capability, role, status, outcome, standing_at_assignment FROM project_assignments ORDER BY selected_utc DESC LIMIT 20"
```

### Research Investigation Stream (research:investigator)

```powershell
sqlite3 intelligence.db "SELECT cycle_id, policy_id, proposals, recorded_utc FROM cycle_reasoning ORDER BY recorded_utc DESC LIMIT 15"
sqlite3 intelligence.db "SELECT pa.specialist_id, pa.capability, pa.role, pa.status, pa.outcome, COUNT(*) as assignments FROM project_assignments pa GROUP BY pa.specialist_id, pa.capability, pa.role, pa.status, pa.outcome"
sqlite3 intelligence.db "SELECT journal_seq, event_kind, subject_id, rule, recorded_utc FROM planning_events ORDER BY journal_seq DESC LIMIT 30"
sqlite3 intelligence.db "SELECT cd.demonstration_id, cd.specialist_id, cd.capability, cd.role, cd.standing, cd.outcome, cd.recorded_utc FROM capability_demonstrations cd ORDER BY cd.recorded_utc DESC LIMIT 15"
sqlite3 intelligence.db "SELECT objective_id, COUNT(*) as proposal_count FROM proposals GROUP BY objective_id"
sqlite3 intelligence.db "SELECT class, status, COUNT(*) FROM proposals GROUP BY class, status"
```

### Verification Stream (verification:reviewer)

```powershell
sqlite3 intelligence.db "SELECT finding_id, finding_class, significance, confidence, affected_component, substr(statement,1,200) FROM findings ORDER BY admitted_utc"
sqlite3 autobot.db "SELECT a.attempt_id, a.sequence_id, a.state FROM attempts a WHERE a.state='REJECTED'"
sqlite3 autobot.db "SELECT av.attempt_id, av.mode, av.outcome, av.by_principal FROM attempt_verifications av"
sqlite3 autobot.db "SELECT aw.attempt_id, aw.witness_kind, aw.producer, aw.admitted_utc FROM attempt_witnesses aw ORDER BY aw.admitted_utc DESC LIMIT 20"
sqlite3 autobot.db "SELECT ar.attempt_id, ar.completeness, ar.minter, ar.admitted_utc FROM attempt_receipts ar ORDER BY ar.admitted_utc DESC LIMIT 15"
sqlite3 intelligence.db "SELECT pa.assignment_id, pa.specialist_id, pa.sequence_id, pa.status, pa.outcome FROM project_assignments pa WHERE pa.outcome='VERIFICATION_FAILED' OR pa.outcome='VERIFIED_ACCEPTED'"
```

## Expected Deliverable

Each specialist produces findings in their domain. The synthesis combines them into:
1. **Orchestration Graph Report** — from the architecture reviewer
2. **Sequence and State Machine Health** — from the implementation analyst
3. **Authority and Admission Audit** — from the security reviewer
4. **Staffing and Reasoning Analysis** — from the research investigator
5. **Findings Verification Report** — from the verification reviewer

## Reusable Discovery Protocol

This terminal bridge sequence is reusable for subsequent sessions:

1. Scan `GET http://127.0.0.1:{port}/health` across ports 47337-47400
2. Identify the target workspace via `GET /session` → `workspaceUri`
3. Use `GET /term/list` to find alive visible terminals (`surface:"vscode-terminal"`, `alive:true`)
4. Create additional visible PowerShell terminals with `POST /term/create {"shell":"powershell.exe","show":true}`
5. Write commands with `POST /term/{id}/write {"data":"...","enter":true}`
6. Read output with `GET /term/{id}/read?tail=50000`
7. Confirm terminal liveness exclusively through `GET /term/list` (the `alive` and `exitCode` fields)
