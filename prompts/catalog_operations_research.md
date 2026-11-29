# Objective: Catalog Operations Research — Denials, the Command Census, the Execution Layer, and the Authority Ledger

## Units of work

This objective is strictly read-only research in six units: four investigations, one synthesis, and one review of the synthesis. Create exactly these six units, each with its own instruction from "The units" below.

| Unit key | Title | Capability | Role | Depends on |
|---|---|---|---|---|
| `denial_chains` | Denials in the catalog | research | investigator | — |
| `command_census` | The command census | research | investigator | — |
| `execution_layer` | The execution layer | research | investigator | — |
| `authority_ledger_audit` | The authority ledger | research | investigator | — |
| `evidence_synthesis` | Evidence synthesis | architecture | builder | the four investigations |
| `review_evidence_synthesis` | Review of the synthesis | verification | reviewer | a REQUEST_REVIEW of `evidence_synthesis` |

Every unit's work profile is RESEARCH and its realization kind is TASK_CONTRACT. The four investigations run in parallel. The synthesis consumes their accepted results: it has an edge (ACCEPTED_ARTIFACT) from each of them. The review is one REQUEST_REVIEW of the synthesis. It covers the four investigations through the synthesis that consumes them, so it is the run's one review.

## Where this run starts

Two earlier runs are recorded in the same ledgers this run reads.

- **Pilot run 1** (objective `obj-eng-20261127184752`, 2026-11-27 18:47Z to 2026-11-28 09:38Z). Its synthesis was run again as `stream7_revised_synthesis` (Claude Code, accepted 09:18Z) and reviewed by `review_stream7_revised` (Codex, accepted 09:38Z), and the run completed at 09:38:58Z.
- **Run 2** (objective `obj-eng-20261128013329`, 2026-11-28 01:33Z to 03:47Z). Its sessions reached the catalog through CODEAPI terminals. It settled that the evidence chain closes for admitted commands: Autobot's command-governance witnesses (`obj-12`), Helios's decision files and the catalog's DECISION records carry the same bytes.

Run 2's synthesis ranked what stays open (its section 5). This run takes up six of its seven items, with the catalog's richer operations (its item 5, digest currency, waits on the catalog's own followers):

- **How the catalog holds denied commands** (run 2's item 1). Run 2's artifact lookups of denied probes came back empty. A later read found the denials as Akashic records: `query search '701d078e92bf517910b8f6e4bddc16aa4908cac281514003b97d7c207ad83b6a' --source akashic --field reason --format summary` returned decision 303587 (DENY, GATE_REQUIRED), decision 303589 (DENY, GATE_REJECTED) and blocked record 303603, while `show 303589 --namespace record_id --json` returned an empty context. So a denial reaches the catalog, and the lookups run 2 used reach only part of it.
- **Pilot 1's stream 1, the authority plane** (item 2): its reviewer's commands were all refused, so it stayed unexamined.
- **The witness population** (item 3): run 2 sampled 6 of 109 command-governance witnesses.
- **The TOOL_INVOCATION role** (item 4): every admitted record run 2 read showed `capture_status: NOT_CAPTURED_BY_PRODUCER` for it.
- **`attempt_id` on the plan ledger's node outputs** (item 6): reported empty for every output.
- **The transition journal's chain** (item 7), checked so far over a 40-row window only.

## How the sessions read

Two routes, each for its own sources:

- **SQLite databases and files: your own shell.** `sqlite3 -readonly <database> "<query>"` for `C:\Users\dimas\swarm-coordinator\autobot.db` and `C:\Users\dimas\swarm-coordinator\intelligence.db`, with sqlite3 3.48.0 (window functions, common table expressions, JSON functions, and the `-json` and `-box` output modes are all available); `Get-Content -Raw`, `Get-ChildItem` and `Get-FileHash` for files. A content-store object is the file `C:\Users\dimas\swarm-coordinator\store\objects\<first two hex digits>\<all 64 hex digits>`.
- **The Helios Evidence Catalog: a CODEAPI terminal of your own** in the swarm-coordinator VS Code window. That terminal can read the catalog's runtime secret.

Read the route's documentation before your first catalog command:
- `C:\Users\dimas\swarm-coordinator\docs\architecture\orchestration\RUNBOOK.md`, section 5.10 "Reaching the Helios Evidence Catalog through CODEAPI": the verified sequence and where each step is documented.
- `C:\Users\dimas\Desktop\HeliosEvidenceCatalog\docs\command-awareness.md`: Part I "CODEAPI terminal bridge" (lines 319–506), C9 and C10 (lines 893–961), Part III "Execution cycle: write, read, parse" (lines 1313–1427), "Gotchas" (lines 1607–1628), "Output format guide" (lines 1629–1647), "Investigation recipes" (lines 1648–1731), "Helios vs akashic" (lines 1782–1797), "Operation table" (lines 1830–1904), Part II "Search surfaces" and "Match modes" (lines 1087–1122), and Part IV "Evidence interpretation" (lines 1905–2174).

The sequence, as verified:

1. **Find the window.** `Invoke-RestMethod -Uri 'http://127.0.0.1:47338/session'` answered on 2026-11-28 at 10:43Z with a `workspaceUri` ending in `swarm-coordinator`. When it names another folder or stays silent, find the window on ports 47337 to 47400 with `/health` and `/session`, and use the port whose `workspaceUri` names swarm-coordinator in every request below. When a request stops answering mid-work, find the window again the same way and create a new terminal there.
2. **Create your terminal, sized for long output.** `Invoke-RestMethod -Uri 'http://127.0.0.1:47338/term/create' -Method Post -ContentType 'application/json' -Body '{"shell":"powershell.exe","show":true,"cols":220,"rows":50,"maxBytes":5242880}'`. Keep the `id` it returns. `show:true` opens a visible terminal tab in the window; `maxBytes` 5242880 keeps 5 MB of output, counted in characters.
3. **Write one command at a time**, in the one form the gate verifies:

   ```powershell
   Invoke-RestMethod -Uri 'http://127.0.0.1:47338/term/<id>/write' -Method Post -ContentType 'application/json' -Body (ConvertTo-Json -Compress @{
   data='<one command, with each single quote doubled>'
   enter=(1 -eq 1)
   })
   ```

   A write's gate also states `data_sha256`, `terminal_id` (your terminal's id) and `enter: true`. Start with 64 zeros in `data_sha256`; the refusal answers `computed='<hash>'`; put that hash in the gate and run the identical command. Each write has its own gate. Your first write is `Remove-Module PSReadLine`. Send every CODEAPI request from PowerShell: the gate reads a terminal write in PowerShell's own syntax.
4. **Read the output.** `(Invoke-RestMethod -Uri 'http://127.0.0.1:47338/term/<id>/read?tail=20000').buffer` returns the last 20,000 characters; raise `tail` for a longer output. A command has finished when the marker `ESC]633;D;<exit code>` follows the marker `ESC]633;E;<command line>` that names it; until then, read again. The identical read keeps its SHA under each new correlation id.
5. **Leave your terminal open at its prompt** when your work is done. The operator closes the session terminals after the run.

Each catalog command is `& 'C:\Users\dimas\Desktop\HeliosEvidenceCatalog\scripts\Invoke-Catalog.ps1' <operation>`, written into your terminal inside `data` with each single quote doubled. Keep each write to one bare catalog command, with its output read back through the buffer, and keep each whole request under 1,100 characters. Three sessions read the catalog at the same time, so keep each query narrow: `--limit`, `--format summary` to scan and `--json` for the one record you need, scoped Akashic searches (`--schema` with `--field`), as C9, "Gotchas" and "Helios vs akashic" advise.

**Use the catalog's full operation set.** Run 2 read with `status`, `show`, `query gate`, `query correlation`, `query trace` and `query artifact-trace`. Each investigation below works a family of richer operations from the operation table and names a first set of commands. From there, follow the investigation cycle (command-awareness lines 26–48): find, retrieve, interpret, act, with each result deciding the next command, and change term, field or source when a search lands in the wrong domain.

Catalog values that move (counts, watermarks, digest positions, record ids) hold at the moment you read them: state each with its capture time in UTC. Record ids belong to the catalog's current epoch, so confirm each one named here still resolves before relying on it. Claims rest on identities that stay fixed: command hashes, correlation ids, tool use ids, session ids, content hashes.

## The units

### denial_chains

Find how the catalog records a denied command, and how a denial relates to the admitted run of the same command.

The operation family: Akashic search with schema and field scoping, record traversal, and identity traces. The five Akashic schemas are decision, blocked, integrity_before, integrity_after and integrity_compare; common identity fields include correlation id, tool use id and session id (command-awareness lines 1096–1099).

Seeds:

| What | Identity |
|---|---|
| Pilot 1 builder session (`stream7_synthesis`, Claude Code) | `c2ebcb30-0f9f-43ab-b01c-87b293ab4bb8` |
| Its correlation `20261127-synthesis-001`: command hash | `701d078e92bf517910b8f6e4bddc16aa4908cac281514003b97d7c207ad83b6a` |
| Admitted tool use | `toolu_01SBuo4q9cFecb9cSPNtcx4q` |
| Denied probes of the same command | `toolu_01FxNR3XDqvj9yf8k8YYXNPW`, `toolu_012mUcPsA2AteQn2HHsDdYFq` |
| Records found on 2026-11-28 | decision 303587, decision 303589, blocked 303603 |
| Pilot 1's revised synthesis session (Claude Code, 09:02Z to 09:18Z) | `76479bc5-37fb-4266-9a56-64c5aea02557` |

The revised synthesis session completed each gate by the SHA round-trip (command-awareness lines 1566–1606): its first attempt of each command was refused for an empty `command_sha256`, then the identical command was admitted. So its denials and admissions come in pairs of the same command.

Run, through your terminal:
- `query search '701d078e92bf517910b8f6e4bddc16aa4908cac281514003b97d7c207ad83b6a' --source akashic --field reason --format summary --limit 20`
- `query search 'GATE_REJECTED' --source akashic --schema blocked --field reason_code --limit 20 --format summary` (recipe 4)
- the same session's decisions: `query search '76479bc5-37fb-4266-9a56-64c5aea02557' --source akashic --schema decision --limit 50 --format summary`, with the session-id field the decision schema carries
- `browse <record id> --namespace record_id --depth 2 --compact` for one decision record and one blocked record
- `query tool-use <tool use id>` for the admitted tool use and for one denied probe
- `query gate-trace 20261127-synthesis-001`
- `query gates --command-contains '<a distinctive fragment of that command>' --limit 20`

Report:
- per denial you examine: its record, schema, decision, reason code and time, and the identities it carries (command hash, tool use id, correlation id, session id);
- which operations reach a denial and which return nothing or an empty context (`show`, `browse`, `query trace`, `query gate-trace`, `query tool-use`), with the resolution state each reports (Part IV, "Resolution and capture states", lines 2061–2110);
- how the catalog relates a denial to the admitted run of the same command: by command hash, tool use id, correlation, session, or through nothing it records;
- for the revised synthesis session: its decisions counted by ALLOW and DENY, and whether each DENY pairs with an ALLOW of the same command hash.

### command_census

Measure which of the organization's gated commands reached the catalog, session by session, and what the organization's commands look like as a population.

The operation family: command-text search with behavioral matching and grouping (`query commands`), and bounded gate search with its filters (`query gates`).

Four sessions with a known Autobot attempt:

| Session | Provider | Pilot 1 unit | Attempt |
|---|---|---|---|
| `c2ebcb30-0f9f-43ab-b01c-87b293ab4bb8` | Claude Code | `stream7_synthesis` (halted) | `at_6281461e97c7fedbf685b92846cfc73a` |
| `01a21ed7-1030-7882-9f86-4948ef55a16e` | Codex | `review_stream6` | `at_cf281d61c235bbb3a26ac16471dca863` |
| `76479bc5-37fb-4266-9a56-64c5aea02557` | Claude Code | `stream7_revised_synthesis` | `at_f999d72875cdf633691175cb76f996ae` |
| `01a22173-0a8c-7120-94bb-4c9e60deaf92` | Codex | `review_stream7_revised` | `at_4c37d5dd725983dc8752e7be9d4f2fef` |

In your own shell:
- `sqlite3 -readonly -box C:\Users\dimas\swarm-coordinator\autobot.db "SELECT a.attempt_id, w.witness_kind, COUNT(*) AS n, MIN(w.admitted_utc) AS first_admitted, MAX(w.admitted_utc) AS last_admitted FROM attempt_witnesses w JOIN attempts a ON a.attempt_id = w.attempt_id WHERE a.attempt_id IN ('at_6281461e97c7fedbf685b92846cfc73a','at_cf281d61c235bbb3a26ac16471dca863','at_f999d72875cdf633691175cb76f996ae','at_4c37d5dd725983dc8752e7be9d4f2fef') GROUP BY a.attempt_id, w.witness_kind ORDER BY a.attempt_id, w.witness_kind"`
- the decision files Helios wrote per session: `(Get-ChildItem 'C:\Users\dimas\Desktop\MythosJustAFable\.command-gate\evidence\integrity\sessions\<session id>\commands' -Filter *.decision.json).Count`. When your own shell is refused that folder, read it through your terminal.

Through your terminal:
- `query commands 'sqlite3 -readonly' --match substring --group-by tool --format summary --limit 500`, and the same with `--group-by risk-tier`
- `query commands 'Invoke-Catalog.ps1' --match substring --group-by tool --format summary --limit 500`
- `query commands '127.0.0.1:47338' --match substring --group-by risk-tier --format summary --limit 500` (the CODEAPI requests of run 2's and pilot 1's sessions)
- `query commands '<one sqlite3 command a session ran>' --match behavior --format summary`: the same operation however it was spelled
- `query gates --multi-command --limit 50`, `query gates --writes --limit 20` and `query gates --expired --limit 20`
- per session, its records: `query search '<session id>' --source helios --limit 100 --format summary`; when the session id reaches no Helios field, try the Akashic decision schema's session-id field and the `catalog` source

Report:
- per session: Autobot's `obj-12` count, the decision files Helios wrote, the catalog records you found (and the query that found them), and the difference between the three, with what explains it (ingest currency, denied probes, governed tool calls that are not shell commands);
- the population: commands by tool, by risk tier, and by multi-command and write declarations, with what the behavioral match adds over the substring match;
- which search surfaces can count a session's commands, and which cannot.

### execution_layer

Find what the catalog's execution layer holds for an Autobot session's admitted command, and what it leaves uncaptured.

The operation family: execution envelopes and traces, the physical correlation chain, the timeline, extracted facts, artifact maps, and digest traversal (recipes 2, 3, 6 and 8).

Seeds: three admitted commands, two sessions apart:
- `20261127-synthesis-001` (pilot 1's Claude Code builder);
- `20261127-review-readme-003` (pilot 1's Codex reviewer);
- `20261128-synthesis-010` (run 2's Claude Code synthesis, one of its own catalog reads).

Run, through your terminal, for each:
- `show <correlation id> --namespace correlation_id --json`: it names the execution key, the physical correlation key and the artifact hashes the next commands take;
- `query execution <execution key>`, `query execution-trace <execution key>` and `query operation <execution key>`;
- `query chain <correlation key>` with the physical key from `show`.

And for one of the three:
- `query timeline <start_utc> <end_utc>` over the two minutes around its execution;
- `query fact <kind> <value>` for one fact kind its `show` output names (for example its tool use id);
- `query artifact-map <artifact sha256>` for its RESULT or STDOUT artifact, then `query ancestors <digest key> --depth 3` and `query descendants <digest key> --depth 2 --format tree` for the digest key the map returns.

Report, per execution, the evidence packet (command-awareness lines 113–132):
- its resolution state, and the evidence family roles present and absent with each one's capture status (lines 1970–2014 and 2061–2110), the TOOL_INVOCATION role included;
- whether exit code and duration are captured;
- the navigation basis it reports (for example `SEMANTIC_ID_ONLY`, `AMBIGUOUS_PREDECESSOR`);
- its digest coverage: which profile, and which levels of L0 artifact to L5 session it reaches.

Also report whether the timeline and the ancestor and descendant traversals expose the links `query trace` shows, at this capture time (on 2026-11-01 they returned `[]`: command-awareness lines 3628–3632).

### authority_ledger_audit

Establish whether Autobot's authority ledger holds together end to end, and whether the plan ledger's links to it carry what they should. Pilot 1's stream 1 asked this and was never examined.

The operation family: analytical SQL in your own shell, with sqlite3 3.48.0: aggregates with `GROUP BY` and `HAVING`, window functions, common table expressions, and JSON functions over the journal's payloads. Both databases are read with `-readonly`. Add `-json` when you want structured rows, or `-box` for a table.

Read stream 1's result first, from the content store: `sha256:be4ae2b501bf37ad8940da476852c801582d6422d73dcfe88547b48258131424`.

Run, in your own shell, at least these (adapt them as each result directs):
- sequences by state: `SELECT state, COUNT(*) AS n, MIN(created_utc) AS first, MAX(updated_utc) AS last FROM sequences GROUP BY state ORDER BY n DESC`
- sequences with more than one attempt, each attempt's state in order: `SELECT sequence_id, COUNT(*) AS attempts, group_concat(state, ' > ') AS states FROM (SELECT sequence_id, state FROM attempts ORDER BY sequence_id, rowid) GROUP BY sequence_id HAVING COUNT(*) > 1`
- verification outcomes: `SELECT assertion_id, verifier_id, outcome, COUNT(*) AS n FROM attempt_verifications GROUP BY assertion_id, verifier_id, outcome ORDER BY assertion_id`
- receipts by completeness: `SELECT completeness, COUNT(*) AS n FROM attempt_receipts GROUP BY completeness`
- the journal's linkage, every row whose `previous_hash` is the `entry_hash` of the row before it, counted against the rows where it is something else: `SELECT SUM(previous_hash IS prior) AS linked, SUM(previous_hash IS NOT prior) AS unlinked, COUNT(*) AS rows FROM (SELECT previous_hash, LAG(entry_hash) OVER (ORDER BY seq) AS prior FROM transition_journal)`, and the `seq` values of any unlinked rows
- gaps in the journal's sequence numbers: `SELECT seq, prior FROM (SELECT seq, LAG(seq) OVER (ORDER BY seq) AS prior FROM transition_journal) WHERE seq - prior > 1`
- transitions by machine and rule: `SELECT json_extract(payload, '$.machine') AS machine, json_extract(payload, '$.rule') AS rule, COUNT(*) AS n FROM transition_journal GROUP BY machine, rule ORDER BY n DESC LIMIT 40`
- each halt and the rule that made it: `SELECT json_extract(payload, '$.subject_id') AS sequence, json_extract(payload, '$.rule') AS rule, appended_utc FROM transition_journal WHERE json_extract(payload, '$.to_state') = 'HALTED'`
- in `intelligence.db`: node outputs with and without an attempt id: `SELECT COUNT(*) AS outputs, SUM(attempt_id IS NULL) AS without_attempt FROM orchestration_node_outputs`; bindings by status: `SELECT status, COUNT(*) AS n FROM orchestration_authority_bindings GROUP BY status`; and the bindings' sequence ids, to compare with `autobot.db`'s sequences in a second query

The journal's hashes are checked here for linkage; recomputing a hash calls for an interpreter, which lies outside a read-only command session, so name what linkage alone establishes.

Report:
- each of stream 1's claims, one by one: confirmed, refuted (with the current value and its capture time), or moved (the ledger advanced since);
- the journal: rows, linked and unlinked rows, gaps, and what that establishes about its chain;
- the halts and their rules;
- the plan ledger: node outputs without an attempt id, bindings by status, and any binding whose sequence `autobot.db` lacks.

### evidence_synthesis

From the accepted results of the four investigations (in your working directory, one file per unit) and the earlier results named below, answer: does the organization's evidence chain hold end to end, for admitted and for denied commands, and what do the catalog's richer operations add over the lookups run 2 used?

Cover:
1. The chain for a denied command, link by link: the session's refused attempt → the Helios decision → the catalog's Akashic record → its relation to the admitted run of the same command. Name the identity that carries each link, and say where the chain closes, where it breaks, and where it stays unverified (`denial_chains`, `command_census`).
2. The witness population: for the four sessions, Autobot's witnesses against Helios's decision files against the catalog's records, and what explains each difference (`command_census`).
3. What the execution layer records and leaves uncaptured, and which surfaces expose which links (`execution_layer`).
4. The authority ledger's integrity and the plan ledger's links to it, settling pilot 1's stream 1 (`authority_ledger_audit`).
5. Which conclusions depend on the catalog's currency at capture time.
6. Corrections to run 2's and pilot 1's results.
7. The deeper research these results call for, most important first.

The earlier results are in the content store (file path as above). Each was accepted by the authority plane; read its review before relying on it:

| Result | Content address | Its review | Review verdict |
|---|---|---|---|
| Run 2 `catalog_currency` | `sha256:b0146094ecb7e9dcc75b05340ca6964e98271e467d092497e3aed8a0463c8bde` | through the run 2 review below | |
| Run 2 `pilot_gate_chains` | `sha256:28795d181a16dd23806b2aab85bda6a6e5b5f1d80e8f58d0fc8dbce8582e44c2` | through the run 2 review below | |
| Run 2 `witness_catalog_join` | `sha256:6905e88bfd790719c5251bad3f669a3fc8ad7cd7ff44e41e2ebcd23a4fea6f6b` | through the run 2 review below | |
| Run 2 `cross_system_synthesis` | `sha256:719eda9c379976aa890cec961b1f559c494fbf68defb1e8c9613f3c373310fea` | `sha256:96059bffef1d167242e7ad257ec9425112e3083727c9931660f3351a8b0fbb5e` | accept with notes |
| Pilot 1 `stream7_revised_synthesis` | `sha256:749367d89f502ec0b0f0e5194d563f4bbf61c38a4b3933bf1d6cc1e46c59acbc` | `sha256:71ecc91d5999aa132b42fd0568877ab63b990445bd1eba668efa9e9ca78eaa6e` | examined |

To settle a link the investigations left open, run your own commands and cite them: catalog commands through a CODEAPI terminal of your own, SQLite and files in your own shell.

### review_evidence_synthesis

Review `evidence_synthesis`. Your working directory holds the synthesis and the four results it was given. Re-run at least one command behind each of the synthesis's central claims, through a CODEAPI terminal of your own and in your own shell, and compare. Judge values that move (counts, watermarks, digest positions) at the capture time the result states; judge identities and hashes by equality. Name what you read as `path:line` or as the command. State your judgment on its own line as one of `ACCEPT`, `ACCEPT_WITH_NOTES` or `REJECT`, with the reasons.

## Deliverable

Each unit reports its findings and states its conclusions as claims that cite what it read: `path:line`, or the command whose output it quotes, with the capture time for values that move. The synthesis builds on the accepted results of the four investigations, on the earlier results above, and on what it reads itself. Each session that opens a CODEAPI terminal leaves it open at its prompt.

## Done when

All six units exist, each with its own instruction. The synthesis has an edge from each investigation. Every unit has completed, and the review examined the synthesis.
