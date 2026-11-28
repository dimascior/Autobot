# Objective: Catalog Causal Research — Execution Envelopes, Correlation Chains, Digest Traversal, and the Timeline

## Units of work

This objective is strictly read-only research in six units: four investigations, one synthesis, and one review of the synthesis. Create exactly these six units, each with its own instruction from "The units" below.

| Unit key | Title | Capability | Role | Depends on |
|---|---|---|---|---|
| `execution_envelopes` | The execution envelope | research | investigator | — |
| `correlation_chains` | Correlation chains | research | investigator | — |
| `digest_traversal` | Digest traversal | research | investigator | — |
| `timeline_and_facts` | The timeline and its facts | research | investigator | — |
| `causal_synthesis` | Causal synthesis | architecture | builder | the four investigations |
| `review_causal_synthesis` | Review of the synthesis | verification | reviewer | a REQUEST_REVIEW of `causal_synthesis` |

Every unit's work profile is RESEARCH and its realization kind is TASK_CONTRACT. The four investigations run in parallel. The synthesis consumes their accepted results: it has an edge (ACCEPTED_ARTIFACT) from each of them. The review is one REQUEST_REVIEW of the synthesis. It covers the four investigations through the synthesis that consumes them, so it is the run's one review.

## Where this run starts

Three earlier runs are recorded in the same ledgers this run reads.

- **Run 2** (objective `obj-eng-20261128013329`) settled that the evidence chain closes for admitted commands: Autobot's command-governance witnesses (`obj-12`), Helios's decision files and the catalog's DECISION records carry the same bytes.
- **Pilot 3** (objective `obj-eng-20261128111116`) settled four things:
  - how the catalog holds a denial: as Akashic decision and blocked records, with empty command, correlation and tool-use fields;
  - the witness population: 24, 85, 36 and 38 across the four sessions;
  - the authority ledger's linkage;
  - that every plan-ledger output lacks an `attempt_id`.
- **Pilot 3's gaps.** Its `execution_layer` investigation never reached the catalog: its session wrote its gate file at paths outside its sandbox, and every command was refused. So the catalog's causal operations have never been run: the execution envelope, the physical correlation chain, the timeline, extracted facts, artifact maps, digest traversal and the `--format tree` output.
- **Pilot 3's review** rejected its synthesis for two overclaims and one mixed metric:
  - linkage among the stored rows presented as proof that history was never changed;
  - a snapshot `UNIQUE` resolution presented as permanent;
  - an occurrence count compared with a resolved count.

  This run states every catalog value with its capture time, claims nothing beyond what was captured, and compares like with like.

Pilot 3's accepted results are in the content store (`C:\Users\dimas\swarm-coordinator\store\objects\<first two hex digits>\<all 64 hex digits>`):

| Result | Content address |
|---|---|
| Pilot 3 `evidence_synthesis` | `sha256:5217b4803243cf11ee960baa6311fc7ef2da67a04114de9b6bfe42b4ddecc975` |
| Its review (REJECT) | `sha256:fea11e99c87f54f8a4509e1e5c0d7f4692d08934d3f1a8ab89834038c3ef15d3` |
| Pilot 3 `denial_chains` | `sha256:69fcb95e4dc8959e8a402a146fc607f76a5f224911de1a62a64dc483be7ec811` |
| Pilot 3 `command_census` | `sha256:604012043e14911dffbead5a90ff675397f818d1858a74a2cd702685b8a13566` |

Seeds: three admitted commands, two sessions apart:
- `20261127-synthesis-001`: pilot 1's Claude Code builder, command hash `701d078e92bf517910b8f6e4bddc16aa4908cac281514003b97d7c207ad83b6a`;
- `20261127-review-readme-003`: pilot 1's Codex reviewer;
- `20261128-synthesis-010`: run 2's Claude Code synthesis, one of its own catalog reads.

## How the sessions read

Two routes, each for its own sources:

- **SQLite databases and files: your own shell.** Use `sqlite3 -readonly <database> "<query>"` for `C:\Users\dimas\swarm-coordinator\autobot.db` and `C:\Users\dimas\swarm-coordinator\intelligence.db`, and `Get-Content -Raw`, `Get-ChildItem` and `Get-FileHash` for files.
- **The Helios Evidence Catalog: a CODEAPI terminal** in the swarm-coordinator VS Code window. That terminal can read the catalog's runtime secret.

Read the route's documentation before your first catalog command:
- `C:\Users\dimas\swarm-coordinator\docs\architecture\orchestration\RUNBOOK.md`, section 5.10, "Reaching the Helios Evidence Catalog through CODEAPI".
- `C:\Users\dimas\Desktop\HeliosEvidenceCatalog\docs\command-awareness.md`, these parts:
  - Part I, "CODEAPI terminal bridge" (lines 319–506), and the evidence packet (lines 113–132);
  - Part III, "Execution cycle: write, read, parse" (lines 1313–1427);
  - "Gotchas" (lines 1607–1628) and the "Output format guide" (lines 1629–1647);
  - "Investigation recipes" (lines 1648–1731), recipes 2, 3, 6 and 8 especially;
  - the "Operation table" (lines 1830–1904);
  - Part IV, "Evidence interpretation" (lines 1905–2174), which covers the roles, capture states and resolution states (lines 1970–2014 and 2061–2110).

**Your terminal.**
- **If you were lent one.** When the organization placed `TERMINAL.md` for you under `.autobot` in your working directory, it names a terminal lent to you and the port of its window (47338). Read the end of its output first, with `(Invoke-RestMethod -Uri 'http://127.0.0.1:47338/term/<id>/read?tail=2000').buffer`. It is yours when its last command's finish marker (`ESC]633;D`) is followed by a prompt. Its PSReadLine module is already removed.
- **Otherwise, create one.**
  1. Confirm the window: `Invoke-RestMethod -Uri 'http://127.0.0.1:47338/session'` names a `workspaceUri` ending in `swarm-coordinator`. When it names another folder or stays silent, find the window on ports 47337 to 47400 with `/health` and `/session`.
  2. Create the terminal: `Invoke-RestMethod -Uri 'http://127.0.0.1:<port>/term/create' -Method Post -ContentType 'application/json' -Body '{"shell":"powershell.exe","show":true,"cols":220,"rows":50,"maxBytes":5242880}'`.
  3. Make your first write `Remove-Module PSReadLine`.

**Writing gate files.** Write each gate file with your own file-writing tool, at the exact path the refusal gives: a full Windows path beginning with its drive letter (`C:\Users\dimas\Desktop\MythosJustAFable\.command-gate\pending\<name>.gate.json`). Fill in the refusal's template, with its shell value exactly as printed.

**Writing to your terminal.** Write one command at a time, in the one form the gate verifies:

```powershell
Invoke-RestMethod -Uri 'http://127.0.0.1:47338/term/<id>/write' -Method Post -ContentType 'application/json' -Body (ConvertTo-Json -Compress @{
data='<one command, with each single quote doubled>'
enter=(1 -eq 1)
})
```

- A write's gate also states `data_sha256`, `terminal_id` and `enter: true`.
- Start with 64 zeros in `data_sha256`. The refusal answers `computed='<hash>'`: put that hash in the gate and run the identical command.
- Read the output with `(Invoke-RestMethod -Uri 'http://127.0.0.1:47338/term/<id>/read?tail=20000').buffer`. A command has finished when `ESC]633;D;<exit code>` follows the `ESC]633;E;<command line>` that names it.

**When your work is done**, leave the terminal at its prompt. Put the line `AUTOBOT_TERMINAL: <port> <terminal id>` in your final response, naming the terminal you used last. The organization lends it to later work.

**Catalog commands and values.**
- Each catalog command is `& 'C:\Users\dimas\Desktop\HeliosEvidenceCatalog\scripts\Invoke-Catalog.ps1' <operation>`, written into your terminal inside `data` with each single quote doubled.
- Keep each write to one bare catalog command, and keep each whole request under 1,100 characters.
- Four sessions read the catalog at the same time, so keep each query narrow: use `--limit`, use `--format summary` to scan, and use `--json` for the one record you need.
- Catalog values that move hold at the moment you read them: counts, watermarks, digest positions, record ids, resolution states. State each with its capture time in UTC, and claim nothing about it beyond that time.
- Claims rest on identities that stay fixed, judged by equality: command hashes, correlation ids, tool use ids, session ids, content hashes, execution keys.

## The units

### execution_envelopes

Find what the catalog's execution layer holds for each seed's admitted command.

Run, through your terminal, for each of the three seeds:
- `show <correlation id> --namespace correlation_id --json`: it names the execution key, the physical correlation key and the artifact hashes the other units take. Record them for the synthesis.
- `query execution <execution key>`, `query execution-trace <execution key>` and `query operation <execution key>`.

Report, per execution, the evidence packet (command-awareness lines 113–132):
- its resolution state at its capture time;
- the evidence family roles present and absent, each with its capture status, TOOL_INVOCATION included;
- whether exit code and duration are captured;
- the navigation basis it reports (for example `SEMANTIC_ID_ONLY` or `AMBIGUOUS_PREDECESSOR`);
- what `execution-trace` and `operation` add over `show`.

### correlation_chains

Find how the catalog links one command's records: by correlation, by the physical correlation chain, and by the gate chain (`previous_correlation_id`).

Run, through your terminal, for each seed:
- `show <correlation id> --namespace correlation_id --json`, for the physical correlation key;
- `query correlation <correlation id>`, which reports its `assessment_state`, `gap_code` and `gap_text`;
- `query chain <physical correlation key>`;
- `query gate-trace <correlation id>` and `query trace <correlation id>`.

And for one seed:
- `query fact chain.previous_correlation_id <its correlation id>`.

Report, per seed: what each surface links, where the surfaces agree and differ, and each gap the catalog names, all at their capture times.

### digest_traversal

Find what the catalog's digest layer holds over one admitted command, and how far its traversals reach.

Run, through your terminal, for `20261127-synthesis-001`:
- `show 20261127-synthesis-001 --namespace correlation_id --json`, for its RESULT or STDOUT artifact hash;
- `query artifact-map <artifact sha256>`;
- `query digest <digest key>` for the digest key the map returns;
- `query ancestors <digest key> --depth 3`;
- `query descendants <digest key> --depth 2 --format tree`, then the same with `--format summary` and with `--json`;
- `query members <digest key>`;
- `status`, for the digest profiles and their positions.

Report:
- the digest coverage: which profile, and which of the levels from L0 artifact to L5 session it reaches;
- whether the ancestor and descendant traversals expose the links `query trace` shows. On 2026-11-01 they returned `[]` (command-awareness lines 3628–3632).
- what each output format (`tree`, `summary`, `--json`) shows and leaves out for the same traversal.

### timeline_and_facts

Find what the catalog's timeline and its extracted facts record around one admitted command.

Run, through your terminal:
- `show 20261128-synthesis-010 --namespace correlation_id --json`, for its execution start and end;
- `query timeline <start_utc> <end_utc>` over the two minutes around that execution;
- `query fact execution.success <value>` and `query fact execution.exit_code <value>`, with the values that execution's records show. These return every matching row, so read the count first with `--format summary` where the operation allows it.

Report:
- what the timeline lists in that window, and whether its nodes carry the causal links `query trace` shows;
- the timeline's `source_time_start` and `execution_time_*` against `show`'s times;
- which fact kinds exist for that execution, and how many rows each returned, at its capture time.

### causal_synthesis

From the accepted results of the four investigations (in your working directory, one file per unit) and pilot 3's results above, answer this: what do the catalog's causal operations record about an admitted command, end to end, and which surface exposes which link?

Cover:
1. **The execution envelope.** Its roles, capture statuses, exit code, duration and navigation basis, per seed (`execution_envelopes`).
2. **The links.** Correlation, physical chain and gate chain: which surface links what, and where they disagree (`correlation_chains`).
3. **The digest layer.** Coverage, traversal reach and the three output formats (`digest_traversal`).
4. **The timeline and its facts** (`timeline_and_facts`).
5. **What stays uncaptured,** and which conclusions depend on the catalog's currency at capture time.
6. **Corrections to pilot 3's synthesis.** Its review's three findings stand corrected here, without repeating them.
7. **The deeper research** these results call for, most important first.

To settle a link the investigations left open, run your own commands and cite them: catalog commands through a CODEAPI terminal, and SQLite and files in your own shell.

### review_causal_synthesis

Review `causal_synthesis`. Your working directory holds the synthesis and the four results it was given.
- Re-run at least one command behind each of the synthesis's central claims, through a CODEAPI terminal and in your own shell, and compare.
- Judge values that move at the capture time the result states. Judge identities and hashes by equality.
- Name what you read as `path:line` or as the command.

## Deliverable

Each unit reports its findings and states its conclusions as claims. Each claim cites what it read: `path:line`, or the command whose output it quotes, with the capture time for values that move. Each session that uses a CODEAPI terminal leaves it at its prompt and names it on its `AUTOBOT_TERMINAL` line.

## Done when

- All six units exist, each with its own instruction, and the synthesis has an edge from each investigation.
- Every unit has completed.
- The review examined the synthesis and accepts it, or the run revised, re-ran, re-reviewed or retired what it rejected.
