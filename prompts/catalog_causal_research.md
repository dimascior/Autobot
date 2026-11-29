# Objective: Catalog Command Research — the Helios Evidence Catalog's Read Surface, Its Output Formats and Its Causal Links

## Units of work

This objective is strictly read-only research in six units: four investigations, one synthesis, and one review of the synthesis. Create exactly these six units, each with its own instruction from "The units" below.

| Unit key | Title | Capability | Role | Depends on |
|---|---|---|---|---|
| `record_and_trace` | Record inspection and causal traces | research | investigator | — |
| `search_surfaces` | Search surfaces, gates and facts | research | investigator | — |
| `digest_traversal` | Digest traversal and the digest-plane lookups | research | investigator | — |
| `currency_and_runtime` | Currency, attestation and runtime authority | research | investigator | — |
| `command_synthesis` | The read surface end to end | architecture | builder | the four investigations |
| `review_command_synthesis` | Review of the synthesis | verification | reviewer | a REQUEST_REVIEW of `command_synthesis` |

Every unit's work profile is RESEARCH and its realization kind is TASK_CONTRACT. The four investigations run in parallel. The synthesis consumes their accepted results: it has an edge (ACCEPTED_ARTIFACT) from each of them. The review is one REQUEST_REVIEW of the synthesis. It covers the four investigations through the synthesis that consumes them, so it is the run's one review.

## The command reference

The catalog documents its own commands and where to probe them. Each unit takes its commands from these sources, its family's part of them named in its instruction:

- **`C:\Users\dimas\Desktop\HeliosEvidenceCatalog\docs\command-awareness.md`**, the operating reference:
  - the "Operation table" (lines 1830–1904): every read operation, in four families, with its argument shape;
  - the "Investigation recipes" (lines 1648–1730), the "Output format guide" (lines 1629–1646) and the "Gotchas" (lines 1607–1627);
  - the "Evidence lifecycle" (lines 1732–1780), whose table names the level each command queries (lines 1755–1767), and "Helios vs akashic" (lines 1782–1797);
  - Part IV, "Evidence interpretation" (lines 1905–2174): representation layers, evidence family roles, identity classes, resolution and capture states, chronology, and the record a conclusion carries (lines 2147–2159);
  - the "Database architecture verification — 2026-11-01" (lines 3601–3637), whose failures this run re-tests.
- **The installed runtime's help**, the authoritative surface for the active generation (`README.md` lines 274–276): `--help`, `query --help`, `<operation> --help`, and for the nested families `attest --help`, `digest --help`, `runtime --help` and `runtime bootstrap --help`. The Operation table's shapes were checked against the source parser and ask to be confirmed against the installed runtime (command-awareness lines 1832–1834). The source parser is `C:\Users\dimas\Desktop\HeliosEvidenceCatalog\src\helios_evidence_catalog\cli.py`, lines 203–538.
- **`C:\Users\dimas\Desktop\HeliosEvidenceCatalog\README.md`**, the operating guide: each operation's intent and expected output structure, in the sections each unit names, and the lifecycle model of sections 28 and 29 (lines 2584–2831).
- **`C:\Users\dimas\Desktop\HeliosEvidenceCatalog\DATABASE.md`**: the tables behind each surface, the edge vocabulary (lines 367–381), the stable query functions (lines 408–420), the identity classes (lines 710–754), null semantics (lines 756–760), and currency as several independent boundaries (lines 762–785).
- **The contracts** in `C:\Users\dimas\Desktop\HeliosEvidenceCatalog\docs\`: `search-query-contract.md`, `search-field-registry.md`, `execution-query-contract.md`, `DIGEST_ARCHITECTURE.md`, `DIGEST_PROFILES.md` and `CAUSAL_DIGEST_PROFILE.md`, cited in each unit's instruction.

**The read operations.** The four families below hold every read operation the parser defines, and this run reads with them. The catalog's maintenance and ingest operations belong to its operator: `init-runtime`, `migrate`, `scan`, `watch`, `inspect`, `ingest`, `doctor --fix`; the digest verbs `plan`, `build`, `rebuild`, `resume`, `facts`, `facts-correct`, `follow` and `semantic-backfill`; `runtime bootstrap apply` and `runtime bootstrap verify`; and `runtime bootstrap plan --out`.

**Formats.** Each operation's formats are its own (command-awareness lines 1902–1903):
- `--format json|tree|summary` on `query tree` and `query descendants`;
- `--format json|summary|tree` on `query search` and `query commands`, and `--full` on `query search`;
- `--json` on `show` and `browse`, and `--compact` or `--full` on `browse`;
- every other operation prints JSON as it is.

**What the source shows about five operations:**
- `query chain <correlation key>` returns `correlation_digests`: the digest nodes that directly contain the correlation entity (`cli.py:1010–1011`; `DIGEST_ARCHITECTURE.md:154–161`).
- `query timeline <start_utc> <end_utc>` returns `digest_timeline`: the digest nodes whose `execution_time_start` falls in the interval, each with `execution_started_before_expiry` (`cli.py:1006–1007`; `DATABASE.md:417`).
- `query gate-trace <identity>` reads an all-digit identity as a gate id and any other as a correlation id (`cli.py:1044–1050`).
- `query tool-use`, `query execution-trace` and `query artifact-trace` are `query trace` with its namespace fixed; `query trace` probes every namespace (`cli.py:1032–1043`).
- `query fact <kind> <value>` returns every matching row (`stores\postgres.py:2550–2560`).

## Where this run starts

Three earlier runs are recorded in the same ledgers this run reads.

- **Run 2** (objective `obj-eng-20261128013329`) settled that the evidence chain closes for admitted commands: Autobot's command-governance witnesses (`obj-12`), Helios's decision files and the catalog's DECISION records carry the same bytes.
- **Pilot 3** (objective `obj-eng-20261128111116`) settled how the catalog holds a denial: as Akashic decision and blocked records, with empty command, correlation and tool-use fields. Its `execution_layer` investigation stopped at the gate: its session wrote its gate files at paths outside its sandbox, and every command was refused. The causal operations, the digest traversals and their output formats are therefore this run's to read.
- **Pilot 3's review** rejected its synthesis for two overclaims and one mixed metric:
  - linkage among the stored rows presented as proof that history was never changed;
  - a snapshot `UNIQUE` resolution presented as permanent;
  - an occurrence count compared with a resolved count.

  This run states every catalog value with its capture time, claims what was captured, and compares like with like.

Pilot 3's accepted results are in the content store (`C:\Users\dimas\swarm-coordinator\store\objects\<first two hex digits>\<all 64 hex digits>`):

| Result | Content address |
|---|---|
| Pilot 3 `evidence_synthesis` | `sha256:5217b4803243cf11ee960baa6311fc7ef2da67a04114de9b6bfe42b4ddecc975` |
| Its review (REJECT) | `sha256:fea11e99c87f54f8a4509e1e5c0d7f4692d08934d3f1a8ab89834038c3ef15d3` |
| Pilot 3 `denial_chains` | `sha256:69fcb95e4dc8959e8a402a146fc607f76a5f224911de1a62a64dc483be7ec811` |
| Pilot 3 `command_census` | `sha256:604012043e14911dffbead5a90ff675397f818d1858a74a2cd702685b8a13566` |

**Seeds.**
- Three admitted commands, two sessions apart:
  - `20261127-synthesis-001`: pilot 1's Claude Code builder. Command hash `701d078e92bf517910b8f6e4bddc16aa4908cac281514003b97d7c207ad83b6a`, session `c2ebcb30-0f9f-43ab-b01c-87b293ab4bb8`, tool use `toolu_01SBuo4q9cFecb9cSPNtcx4q`.
  - `20261127-review-readme-003`: pilot 1's Codex reviewer.
  - `20261128-synthesis-010`: run 2's Claude Code synthesis, one of its own catalog reads.
- Refusals of the first seed's command in the same session, from pilot 3's `denial_chains`:
  - decision record `303587` (`DENY`, `GATE_REQUIRED`);
  - decision record `303589` (`DENY`, `GATE_REJECTED`);
  - blocked record `303603` (`GATE_REJECTED`);
  - a refused probe's tool use, `toolu_01FxNR3XDqvj9yf8k8YYXNPW`.

  Record ids are addresses within the current database epoch (`DATABASE.md:731–737`).

Each unit runs its whole family on `20261127-synthesis-001` and its refusals, and on the other two seeds the operations that resolve them.

## How the sessions read

Two routes, each for its own sources:

- **SQLite databases and files: your own shell.** Use `sqlite3 -readonly <database> "<query>"` for `C:\Users\dimas\swarm-coordinator\autobot.db` and `C:\Users\dimas\swarm-coordinator\intelligence.db`, and `Get-Content -Raw`, `Get-ChildItem` and `Get-FileHash` for files.
- **The Helios Evidence Catalog: a CODEAPI terminal** in the swarm-coordinator VS Code window. That terminal can read the catalog's runtime secret.

Read the route's documentation before your first catalog command:
- `C:\Users\dimas\swarm-coordinator\docs\architecture\orchestration\RUNBOOK.md`, section 5.10, "Reaching the Helios Evidence Catalog through CODEAPI".
- command-awareness.md:
  - Part I, "Catalog CLI invocation" and "CODEAPI terminal bridge" (lines 250–506), and the evidence packet (lines 113–132);
  - Part III, "Execution cycle: write, read, parse" (lines 1313–1427).

**Your terminal.**
- **If you were lent one.** Your working directory is the folder your session starts in, an `autobot-wt-…` checkout made for you, apart from `C:\Users\dimas\swarm-coordinator`. When the organization placed `TERMINAL.md` for you, it is `.autobot\inputs\TERMINAL.md` there: read it by that relative path. It names a terminal lent to you and the port of its window (47338). Read the end of its output first, with `(Invoke-RestMethod -Uri 'http://127.0.0.1:47338/term/<id>/read?tail=2000').buffer`. It is yours when its last command's finish marker (`ESC]633;D`) is followed by a prompt. Its PSReadLine module is already removed.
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

**Catalog commands.**
- Each catalog command is `& 'C:\Users\dimas\Desktop\HeliosEvidenceCatalog\scripts\Invoke-Catalog.ps1' <operation>`, written into your terminal inside `data` with each single quote doubled.
- Keep each write to one bare catalog command, and keep each whole request under 1,100 characters.
- Begin with the help of your family's operations, and record the shape the installed runtime prints for each.
- Four sessions read the catalog at the same time, so keep each query narrow:
  - `--limit` where the operation has it, `--format summary` to scan, and `--json` for the one record you need;
  - an identity value for `query fact`: a correlation id, a tool use id or a command hash;
  - a few minutes for a `query timeline` interval;
  - `browse --full` on one record at a time (command-awareness lines 1616 and 1642);
  - `--schema` and `--field` on each Akashic search (command-awareness lines 1794–1797).

**Catalog values.**
- Catalog values that move hold at the moment you read them: counts, watermarks, digest positions, record ids, resolution states. State each with its capture time in UTC, and keep each claim about it to that time.
- Claims rest on identities that stay fixed, judged by equality: command hashes, correlation ids, tool use ids, session ids, content hashes, execution keys, digest keys.
- Judge an empty result by its currency:
  - Each search result carries a currency block. A zero result under `source_current: false` is a stale projection rather than a missing match (`search-query-contract.md:113–140`).
  - `query execution`'s `digest_state` separates an unknown execution from one the projection has yet to reach (`execution-query-contract.md:17–33`).
  - `digest status` gives each profile's position.

## The units

### record_and_trace

**Family:** "Record inspection" and the identity operations of "Identity resolution and causal traces" (command-awareness lines 1836–1841 and 1852–1869): `show`, `browse`, `query trace`, `query correlation`, `query gate`, `query gate-trace`, `query tool-use`, `query execution`, `query execution-trace` and `query operation`.

**Read first:**
- README sections 7 and 8 (lines 896–1085), 12 to 15 (lines 1349–1747) and 30 (lines 2832–2951);
- `execution-query-contract.md`;
- command-awareness recipes 2, 3 and 8 (lines 1666–1681 and 1723–1730), evidence family roles (lines 1970–2013), and resolution and capture states (lines 2061–2110);
- DATABASE.md's functional evidence plane (lines 519–707).

**Run**, through your terminal, for `20261127-synthesis-001`:
- `show` by correlation id (`--namespace correlation_id`), rendered and with `--json`;
- `browse` by correlation id at `--depth 2`, with `--compact`, rendered, and with `--json`, and `--full` on one record;
- `query trace`, `query correlation` and `query gate` by its correlation id; `query gate-trace` by its correlation id and by its gate id;
- `query tool-use` by its tool use id; `query execution`, `query execution-trace` and `query operation` by its execution key.

For the other two seeds, `show --json`, `query trace` and `query execution`. For the refusals, `show` and `browse` of each record by `--namespace record_id`, and `query trace` and `query tool-use` of the refused probe's tool use.

**Report:**
- per operation: its installed help shape, the input, and what it resolves and links, with resolution status, link basis and authoritative standing (DATABASE.md lines 661–694; command-awareness lines 2057–2059);
- per admitted execution, the evidence packet (command-awareness lines 113–132):
  - the evidence family roles present and absent, each with its capture status, TOOL_INVOCATION included;
  - whether exit code and duration are captured;
  - the navigation basis it reports (for example `SEMANTIC_ID_ONLY` or `AMBIGUOUS_PREDECESSOR`);
  - `query execution`'s `digest_state` and its coverage per profile;
- each seed's lifecycle states (README lines 2811–2826) against the acceptance matrix (lines 2584–2633), and the refusals against the blocked lifecycle shape (lines 2635–2656), with the operation that shows each state;
- what `browse` adds over `show`, what `execution-trace` and `operation` add over `query execution`, and what each display mode shows and leaves out.

### search_surfaces

**Family:** "Search surfaces" (command-awareness lines 1843–1850) with `query gates` and `query fact` (lines 1858 and 1860): `query search`, `query text`, `query commands`, `query digest-search`, `query gates` and `query fact`.

**Read first:**
- `search-query-contract.md` and `search-field-registry.md`;
- README sections 4 to 6 (lines 334–895), 10 and 11 (lines 1127–1348), and section 29's first stage (lines 2664–2681);
- command-awareness Part II, "Discovery and search" (lines 1058–1222), and recipes 1, 4 and 5 (lines 1653–1699).

**Run**, through your terminal:
- `query search` for `20261127-synthesis-001`:
  - its correlation id on the Helios field `correlation_id` with `--match exact`;
  - its command hash on the Akashic field `command_sha256` and in the Akashic `reason` text, `--schema decision` and `--schema blocked`;
  - its session's Akashic decisions (`--schema decision --field session_id`);
  - each in `--format summary`, and one in `tree` and in `json`;
- the same correlation id through `--source catalog` and `--source digest`, and through `query text` and `query digest-search`;
- one invalid tuple from the contract's rejection examples (`search-query-contract.md:45–53`);
- `query commands` with a distinctive fragment of the first seed's command text (from `query gate`): under the `substring`, `normalized` and `behavior` match modes in `--format summary`, then the `behavior` match in `--format tree` and `json`, and in `summary` with `--group-by tool` and with `--group-by risk-tier`;
- `query gates` with `--need` and with `--command-contains`, each with a fragment of the first seed's gate and each against its equivalent `query search` (`search-query-contract.md:192–193`);
- `query fact` for the lifecycle fact kinds that take an identity (`DIGEST_PROFILES.md:93–115`): `chain.previous_correlation_id`, `gate.tool_use_id` and `gate.command_sha256`, each with a seed's value.

For the other two seeds, the Helios `correlation_id` search and the Akashic `command_sha256` search.

**Report:**
- per operation: its installed help shape, the input, the hits, and the currency block each result carries (`search-query-contract.md:79–140`), with each zero result stated in the contract's form (lines 126–130);
- which surface finds which seed record, and where the surfaces agree and differ, compared by identity: correlation id, command hash, and record id within the epoch;
- the typed `command_sha256` field against the `reason` text for the refusals;
- what each format shows and leaves out for the same search;
- which fact kinds exist for the seeds, and how many rows each returned at its capture time.

### digest_traversal

**Family:** "Digest traversal" (command-awareness lines 1871–1880) and the digest-plane lookups among the identity operations (lines 1864–1869): `query digest`, `query tree`, `query ancestors`, `query descendants`, `query edges`, `query members`, `query artifact-map`, `query artifact-trace`, `query chain` and `query timeline`, with `digest profiles` and `digest status`.

**Read first:**
- `DIGEST_ARCHITECTURE.md` (lines 130–259), `DIGEST_PROFILES.md` and `CAUSAL_DIGEST_PROFILE.md`;
- README sections 9 and 16 (lines 1086–1126 and 1748–1911);
- DATABASE.md's semantic map plane (lines 281–431);
- command-awareness recipe 6 (lines 1701–1713), representation layers (lines 1936–1968), and the 2026-11-01 timeline, graph and digest checks (lines 3628–3637).

**Run**, through your terminal:
- `digest profiles` and `digest status` for the configured profile, operational-default; then `digest --profile C:\Users\dimas\Desktop\HeliosEvidenceCatalog\profiles\digest\causal-command.json profiles` and the same with `status`, for causal-command;
- for `20261127-synthesis-001`: `show` by correlation id with `--json`, and `query execution` by its execution key, for its digest nodes, keys and coverage;
- `query artifact-map` and `query artifact-trace` for its RESULT or STDOUT artifact, and `query chain` for its physical correlation key;
- from one of its nodes in each profile that holds one:
  - `query digest` and `query ancestors`;
  - `query tree` and `query descendants`, each in `--format tree`, `summary` and `json`, then with `--hide-artifacts` and with one `--boundary` or `--digest-type` filter;
  - `query edges` as it is, and with `--edge-type`;
  - `query members` with `--limit`, and the next page by `--cursor`;
- `query timeline` over the few minutes around `20261128-synthesis-010`'s execution, with its times from `show`.

For the other two seeds, `query execution` and `query artifact-map`. For the refusals, `query artifact-map` of each record's artifact hash, from `show`.

**Report:**
- each seed's digest coverage: per profile, its node keys and its levels from L0 to L5 (`DIGEST_PROFILES.md:61–73`; `CAUSAL_DIGEST_PROFILE.md:66–121`), and the edge families present (DATABASE.md lines 367–381);
- the L3 invariant (`CAUSAL_DIGEST_PROFILE.md:16–50`): whether each admitted execution has a causal-command L3 node, and which disposition each refusal takes (lines 123–137);
- whether the ancestor and descendant traversals reach the links `query trace` shows. On 2026-11-01 `query ancestors` was given record ids and returned `[]` (command-awareness line 3632); its parser takes a digest key (`cli.py:360–364`).
- the timeline's nodes and times against `show`'s times, judged against each profile's position at capture time. On 2026-11-01 a valid range returned `[]` (line 3631).
- what each format and filter shows and leaves out for the same traversal.

### currency_and_runtime

**Family:** "Runtime inspection" (command-awareness lines 1882–1900) and the catalog's state surfaces: `status`, `doctor`, `digest profiles`, `digest status`, `attest status`, `attest failures`, `attest artifact`, `attest observation`, `runtime correlation`, `runtime chain`, `runtime events`, `runtime reservations` and `runtime bootstrap plan --summary`.

**Read first:**
- DATABASE.md: "Currency and Awareness" (lines 762–785), attestation records (lines 162–181) and the runtime authority plane (lines 433–516);
- README section 3 (lines 185–333) and the "Infrastructure Reference" (from line 3398);
- command-awareness: "What a status result can establish" (lines 507–613), C5 and C11 (lines 723–774 and 963–1000), recipe 7 (lines 1715–1721), and the 2026-11-01 health and digest checks (lines 3605–3608 and 3634–3637).

**Run**, through your terminal:
- `status`, and `doctor` as it is;
- `digest profiles` and `digest status` for operational-default and for causal-command, as in `digest_traversal`, so that the two units' captures can be compared;
- `attest status`, and `attest failures` for each `--state`;
- `attest artifact --sha256` for `20261127-synthesis-001`'s gate artifact, and `attest observation --observation-key` for one of its observations, both from `show --json`;
- `runtime correlation` for each seed, `runtime chain` and `runtime events` for any chain it names, `runtime reservations`, and `runtime bootstrap plan --summary`.

In your own shell, read `C:\Users\dimas\Desktop\HeliosEvidenceCatalog\INSTALL_MANIFEST.json` and `C:\ProgramData\HeliosEvidenceCatalog\runtime-manifest.json` for the source and runtime generations (DATABASE.md lines 772–773).

**Report:**
- each currency boundary on its own (DATABASE.md lines 770–776), at its capture time: source generation, runtime generation, ingest watermark, semantic revision, and each digest profile's position;
- whether each seed's records lie within the ingest watermark and within each profile's checkpoint;
- the attestation state of the first seed's artifacts;
- the runtime authority tables now, against command-awareness lines 1884–1891 (observed 2026-10-25), and what `runtime bootstrap plan --summary` reports now;
- `doctor`'s checks against the 2026-11-01 run (line 3608).

### command_synthesis

From the accepted results of the four investigations (in your working directory, one file per unit) and pilot 3's results above, answer this: what does the catalog's read surface record about an admitted command and its refusals, end to end, and which operation and format exposes which link?

Cover:
1. **The read surface.** One table of every read operation: its installed help shape against the Operation table and the source parser, the formats it defines, what it resolves, and what each format shows and leaves out.
2. **Each seed's lifecycle** (README sections 28 and 29): each state it reaches and the operation that shows it, and the refusals in the blocked lifecycle shape.
3. **The links.** Correlation, physical correlation key, gate chain (`previous_correlation_id`), execution, artifact, digest hierarchy and edges, and timeline: which surface links what, and where the surfaces agree and differ.
4. **The digest layer** under both profiles: coverage, the L3 invariant, and how far the traversals reach.
5. **Currency.** Each boundary at its capture time, and which conclusions depend on it.
6. **What stays uncaptured,** and the 2026-11-01 verification's failures re-tested (command-awareness lines 3601–3637): each confirmed, changed or explained, with its evidence.
7. **Corrections to command-awareness.md** that these results support, each with its evidence: rows of the Operation table the installed help confirms or revises, and interpretations the results settle. The run proposes them; the document's owner applies them.
8. **Corrections to pilot 3's synthesis:** each of its review's three findings, corrected.
9. **The deeper research** these results call for, most important first.

State each central claim with the record a conclusion carries (command-awareness lines 2147–2159). To settle a link the investigations left open, run your own commands and cite them: catalog commands through a CODEAPI terminal, and SQLite and files in your own shell.

### review_command_synthesis

Review `command_synthesis`. Your working directory holds the synthesis and the four results it was given.
- Re-run at least one command behind each of the synthesis's central claims, through a CODEAPI terminal and in your own shell, and compare.
- Check its read-surface table against the installed help for at least four operations, one from each family.
- Judge values that move at the capture time the result states. Judge identities and hashes by equality.
- Name what you read as `path:line` or as the command.

## Deliverable

Each unit reports its findings and states its conclusions as claims. Each claim cites what it read: `path:line`, or the command whose output it quotes, with the capture time for values that move. Each session that uses a CODEAPI terminal leaves it at its prompt and names it on its `AUTOBOT_TERMINAL` line.

## Done when

- All six units exist, each with its own instruction, and the synthesis has an edge from each investigation.
- Every unit has completed.
- The review examined the synthesis and accepts it, or the run revised, re-ran, re-reviewed or retired what it rejected.
