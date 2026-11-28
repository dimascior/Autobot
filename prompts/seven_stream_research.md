# Objective: Seven-Stream Parallel Research — Autobot Counsel and Helios Evidence Catalog

## Units of work

This objective is strictly read-only research. Break it into exactly 7 units, one per stream below. Each unit is its own investigation, with its own instruction: what to find out, from which sources, and what the result must contain. Never give a unit the whole objective as its instruction.

| Unit key | Title | Capability | Role | Depends on |
|---|---|---|---|---|
| `stream1_authority_plane` | Authority plane | research | investigator | — |
| `stream2_orchestration_graph` | Orchestration graph | research | investigator | — |
| `stream3_taskforce_findings` | Taskforce and findings | research | investigator | — |
| `stream4_catalog_schema` | Catalog schema | research | builder | — |
| `stream5_evidence_chains` | Evidence chains | research | builder | — |
| `stream6_documentation` | Command reference | verification | reviewer | — |
| `stream7_synthesis` | Cross-system synthesis | architecture | builder | streams 1–6 |

Every unit's work profile is RESEARCH and its realization kind is TASK_CONTRACT. Streams 1–6 have no dependencies and run in parallel. Stream 7 consumes the accepted results of streams 1–6: it has an edge (ACCEPTED_ARTIFACT) from each of them.

Each research result is independently reviewed before the run completes.

## How the sessions read

Every session works in its own shell on this machine. It reads through commands that only read; every command passes the Helios command gate.

- SQLite databases: `sqlite3 -readonly <database> "<query>"`
- Helios Evidence Catalog: `& 'C:\Users\dimas\Desktop\HeliosEvidenceCatalog\scripts\Invoke-Catalog.ps1' <command>`

## The units

### stream1_authority_plane

Investigate the Autobot authority plane through autobot.db: the sequence lifecycle, the attempt state machine, verification outcomes, and the integrity of the transition journal.

Database: `C:\Users\dimas\swarm-coordinator\autobot.db`

Queries:
- `SELECT state, COUNT(*) FROM sequences GROUP BY state`
- `SELECT sequence_id, state, version, fence, repairs_used, created_utc, updated_utc FROM sequences ORDER BY created_utc`
- `SELECT attempt_id, sequence_id, state, created_utc, updated_utc FROM attempts ORDER BY created_utc`
- `SELECT av.attempt_id, av.assertion_id, av.verifier_id, av.outcome FROM attempt_verifications av ORDER BY av.recorded_utc`
- `SELECT seq, substr(payload,1,300), appended_utc FROM transition_journal ORDER BY seq DESC LIMIT 40`
- `SELECT * FROM instance_lease`

### stream2_orchestration_graph

Investigate how the orchestration decomposes objectives into work, through intelligence.db: the structure of the units, their edges, the capabilities they ask for, and the reasoning that created them.

Database: `C:\Users\dimas\swarm-coordinator\intelligence.db`

Queries:
- `SELECT objective_id, status, created_utc, substr(text,1,100) FROM objectives ORDER BY created_utc`
- `SELECT orchestration_id, objective_id, mode, status FROM orchestration_runs`
- `SELECT node_key, capability, status, organizational_role, orchestration_id FROM orchestration_nodes ORDER BY orchestration_id, created_utc`
- `SELECT source_node_id, target_node_id, dependency_kind, status FROM orchestration_edges`
- `SELECT orchestration_cycle_id, policy_id, substr(decisions,1,300), recorded_utc FROM orchestration_reasoning ORDER BY recorded_utc DESC LIMIT 10`

### stream3_taskforce_findings

Investigate specialist assignments, capability demonstrations, findings and staffing patterns, through intelligence.db.

Database: `C:\Users\dimas\swarm-coordinator\intelligence.db`

Queries:
- `SELECT specialist_id, capability, role, status, outcome, COUNT(*) FROM project_assignments GROUP BY specialist_id, capability, role, status, outcome`
- `SELECT class, status, COUNT(*) FROM proposals GROUP BY class, status`
- `SELECT demonstration_id, specialist_id, capability, role, standing, outcome FROM capability_demonstrations ORDER BY recorded_utc`
- `SELECT finding_id, finding_class, significance, affected_component, substr(statement,1,200) FROM findings ORDER BY admitted_utc`
- `SELECT cycle_id, policy_id, substr(proposals,1,300), recorded_utc FROM cycle_reasoning ORDER BY recorded_utc DESC LIMIT 10`

### stream4_catalog_schema

Investigate the data model of the Helios Evidence Catalog: what tables exist, what record types are stored, how correlations work, and how the digest pipeline processes evidence.

Commands (`Invoke-Catalog.ps1` at the path above):
- `status`
- `doctor`
- `digest status`
- `digest plan`
- `digest facts`
- `query search 'authority' --source catalog --limit 10`

### stream5_evidence_chains

Investigate how evidence flows through the Helios Evidence Catalog: correlation chains, execution records, gate decisions, and how Helios gate evidence relates to Akashic decision records.

Commands (`Invoke-Catalog.ps1` at the path above):
- `query search 'gate' --source helios --limit 10`
- `query search 'integrity' --source akashic --limit 10`
- `query search 'decision' --source akashic --limit 5`
- for each record found: `show <id> --json`
- for each correlation chain: `query trace <correlation_id>`

### stream6_documentation

Read the documentation of the Helios Evidence Catalog and of swarm-coordinator, and build a reference of every available command: its purpose, its parameters, its expected output, and the database or system it touches. The other streams can use this reference.

Read:
- `C:\Users\dimas\Desktop\HeliosEvidenceCatalog\scripts\` (every .ps1 file: its help and comments)
- `C:\Users\dimas\Desktop\HeliosEvidenceCatalog\docs\` (if present)
- `C:\Users\dimas\swarm-coordinator\docs\ARCHITECTURE.md`
- `C:\Users\dimas\swarm-coordinator\docs\SYSTEMS.md`
- `C:\Users\dimas\swarm-coordinator\docs\ROUTES.md`
- `C:\Users\dimas\swarm-coordinator\src\intelligence\cli.py` (the command-line entry points)

### stream7_synthesis

From the accepted results of streams 1–6 (they are in the session's working directory, one file per stream), synthesize one picture:
- cross-cutting patterns between the Autobot authority plane and the evidence catalog;
- gaps in the evidence chain from a gate decision to a catalog record;
- architectural dependencies between the systems;
- the deeper research the other streams' results call for.

## Deliverable

Each unit reports its findings and states its conclusions as claims that cite what it read (`path:line`, or the command whose output it quotes). The synthesis builds only on the accepted results of streams 1–6 and on what it reads itself.

## Done when

All 7 units exist, each with its own instruction. Stream 7 has an edge from each of streams 1–6. Every unit has completed, and every research result has an independent review that examined it.
