# Objective: Parallel Database Investigation via CODEAPI Terminals

## Goal

Five independent investigations of the autobot authority databases, each running its own visible VS Code terminal through the CODEAPI bridge. Each investigation targets a distinct data domain and runs in parallel.

## Investigations

### 1. Authority Sequence Lifecycle (research:investigator)
Query autobot.db to map every sequence through its full lifecycle: DECLARED through COMPLETED or terminal states. Report the state distribution, identify stuck sequences, measure time-in-state, and flag any sequence with repairs_used > 0.

Queries:
- SELECT state, COUNT(*) FROM sequences GROUP BY state
- SELECT sequence_id, state, version, fence, repairs_used, created_utc, updated_utc FROM sequences ORDER BY created_utc
- SELECT a.attempt_id, a.sequence_id, a.state, a.created_utc FROM attempts a ORDER BY a.created_utc
- SELECT seq, substr(payload,1,300), appended_utc FROM transition_journal ORDER BY seq DESC LIMIT 40

### 2. Orchestration Graph Structure (research:investigator)
Query intelligence.db to analyze how the orchestrator decomposed objectives into work. Report node counts by status, edge dependencies, capability distribution, and whether the graph is well-formed.

Queries:
- SELECT objective_id, status, created_utc, substr(text,1,100) FROM objectives ORDER BY created_utc
- SELECT orchestration_id, objective_id, mode, status FROM orchestration_runs
- SELECT node_key, capability, status, organizational_role FROM orchestration_nodes ORDER BY orchestration_id, created_utc
- SELECT source_node_id, target_node_id, dependency_kind, status FROM orchestration_edges
- SELECT status, COUNT(*) FROM orchestration_nodes GROUP BY status

### 3. Verification and Rejection Analysis (research:investigator)
Query autobot.db to analyze every verification outcome. For each REJECTED attempt, identify which assertion failed and why. Report the pass/fail ratio across verifiers and whether rejections are systematic or isolated.

Queries:
- SELECT av.attempt_id, av.assertion_id, av.verifier_id, av.outcome, av.by_principal FROM attempt_verifications av ORDER BY av.recorded_utc
- SELECT a.attempt_id, a.sequence_id, a.state FROM attempts a WHERE a.state IN ('REJECTED','FAILED')
- SELECT av.verifier_id, av.outcome, COUNT(*) FROM attempt_verifications av GROUP BY av.verifier_id, av.outcome
- SELECT aw.attempt_id, aw.witness_kind, aw.producer, COUNT(*) as cnt FROM attempt_witnesses aw GROUP BY aw.attempt_id, aw.witness_kind, aw.producer

### 4. Specialist Staffing Patterns (research:builder)
Query intelligence.db to analyze how specialists were assigned, what capabilities they served, their outcomes, and whether the staffing decisions were effective.

Queries:
- SELECT specialist_id, capability, role, status, outcome, COUNT(*) FROM project_assignments GROUP BY specialist_id, capability, role, status, outcome
- SELECT class, status, COUNT(*) FROM proposals GROUP BY class, status
- SELECT demonstration_id, specialist_id, capability, role, standing, outcome FROM capability_demonstrations ORDER BY recorded_utc
- SELECT finding_id, finding_class, significance, affected_component, substr(statement,1,200) FROM findings ORDER BY admitted_utc
- SELECT cycle_id, policy_id, substr(proposals,1,300), recorded_utc FROM cycle_reasoning ORDER BY recorded_utc DESC LIMIT 10

### 5. Evidence Integrity Audit (verification:reviewer)
Query autobot.db to verify the integrity of the content-addressed store, the transition journal hash chain, and the evidence-to-attempt bindings. Report any gaps or inconsistencies.

Queries:
- SELECT kind, COUNT(*) FROM objects GROUP BY kind
- SELECT record_hash, task_contract_id, eligibility, frozen_utc FROM records ORDER BY frozen_utc
- SELECT ar.attempt_id, ar.completeness, ar.minter FROM attempt_receipts ar ORDER BY ar.admitted_utc
- SELECT seq, entry_hash, previous_hash FROM transition_journal ORDER BY seq LIMIT 10
- SELECT * FROM instance_lease

## CODEAPI Terminal Bridge

Each investigation creates its own visible terminal. The CODEAPI bridge is a localhost HTTP interface — creating a terminal opens a VS Code tab, not a file. All calls satisfy a READ_ONLY contract.

### Discovery
1. GET http://127.0.0.1:47339/health — expect {"status":"ok"}
2. GET http://127.0.0.1:47339/session — confirm workspaceUri contains 'swarm-coordinator'
3. If 47339 unresponsive, scan 47337-47400

### Terminal Creation
POST http://127.0.0.1:{port}/term/create
Body: {"shell":"powershell.exe","show":true,"cwd":"C:\\Users\\dimas\\swarm-coordinator"}

### Running Queries
POST http://127.0.0.1:{port}/term/{id}/write
Body: {"data":"sqlite3 -readonly autobot.db \"<query>\"","enter":true}

Wait 2-3 seconds then:
GET http://127.0.0.1:{port}/term/{id}/read?tail=50000

Strip ANSI escape codes from the buffer for clean text.

## Databases

Both at C:\Users\dimas\swarm-coordinator\. Use sqlite3 -readonly for safety.

### autobot.db
sequences, attempts, attempt_verifications, attempt_witnesses, attempt_receipts, objects, instance_lease, transition_journal, records

### intelligence.db
objectives, orchestration_runs, orchestration_nodes, orchestration_edges, project_assignments, findings, proposals, cycle_reasoning, planning_events, orchestration_reasoning, capability_demonstrations

## Deliverable

Each investigation produces findings independently. Report query results with interpretation. Flag anomalies.
