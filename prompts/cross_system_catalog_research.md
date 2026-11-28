# Objective: Cross-System Evidence Research — Autobot Attempts in the Helios Evidence Catalog

## Units of work

This objective is strictly read-only research in five units: three investigations, one synthesis, and one review of the synthesis. Create exactly these five units, each with its own instruction from "The units" below.

| Unit key | Title | Capability | Role | Depends on |
|---|---|---|---|---|
| `catalog_currency` | Catalog currency | research | investigator | — |
| `pilot_gate_chains` | Pilot gate chains | research | investigator | — |
| `witness_catalog_join` | Witnesses in the catalog | research | investigator | — |
| `cross_system_synthesis` | Cross-system synthesis | architecture | builder | the three investigations |
| `review_cross_system_synthesis` | Review of the synthesis | verification | reviewer | a REQUEST_REVIEW of `cross_system_synthesis` |

Every unit's work profile is RESEARCH and its realization kind is TASK_CONTRACT. The three investigations run in parallel. The synthesis consumes their accepted results: it has an edge (ACCEPTED_ARTIFACT) from each of them. The review is one REQUEST_REVIEW of the synthesis. It covers the three investigations through the synthesis that consumes them, so it is the run's one review.

## Where this run starts

Pilot run 1 (objective `obj-eng-20261127184752`, 2026-11-27 18:47Z to 22:22Z) is recorded in the same ledgers this run reads. Its central question stayed open: whether an Autobot attempt's evidence lines up with the Helios Evidence Catalog's records of the same commands. Every catalog command run in a session's own shell stopped at `Invoke-Catalog.ps1:38` with "Access is denied", because the catalog's runtime secret is closed to that shell. This run reaches the catalog through this machine's CODEAPI terminal bridge, verified on 2026-11-28 (gates `20261127-roimpl-047` to `-056`).

## How the sessions read

Two routes, each for its own sources:

- **SQLite databases and files: your own shell.** `sqlite3 -readonly <database> "<query>"` for `C:\Users\dimas\swarm-coordinator\autobot.db` and `C:\Users\dimas\swarm-coordinator\intelligence.db`; `Get-Content -Raw`, `Get-ChildItem` and `Get-FileHash` for files. A content-store object is the file `C:\Users\dimas\swarm-coordinator\store\objects\<first two hex digits>\<all 64 hex digits>`.
- **The Helios Evidence Catalog: a CODEAPI terminal of your own** in the swarm-coordinator VS Code window. That terminal can read the catalog's runtime secret.

Read the route's documentation before your first catalog command:
- `C:\Users\dimas\swarm-coordinator\docs\architecture\orchestration\RUNBOOK.md`, section 5.10 "Reaching the Helios Evidence Catalog through CODEAPI": the verified sequence and where each step is documented.
- `C:\Users\dimas\Desktop\HeliosEvidenceCatalog\docs\command-awareness.md`: Part I "CODEAPI terminal bridge" (lines 319–506), C10 "Output, completion, and buffer retention" (lines 921–961), Part III "Execution cycle: write, read, parse" (lines 1313–1427), "Gotchas" (lines 1607–1628), "Investigation recipes" (lines 1648–1731), "Operation table" (lines 1830–1904), Part IV "Evidence interpretation" (lines 1905–2174).

The sequence, as verified:

1. **Find the window.** `Invoke-RestMethod -Uri 'http://127.0.0.1:47338/session'` answers with a `workspaceUri` ending in `swarm-coordinator`. When it names another folder or stays silent, find the window on ports 47337 to 47400 with `/health` and `/session`, and use the port whose `workspaceUri` names swarm-coordinator in every request below. The port changes when the window's extension host restarts: it was 47339 until 01:02Z on 2026-11-28, and 47338 since. When a request stops answering mid-work, find the window again the same way and create a new terminal there.
2. **Create your terminal, sized for long output.** `Invoke-RestMethod -Uri 'http://127.0.0.1:47338/term/create' -Method Post -ContentType 'application/json' -Body '{"shell":"powershell.exe","show":true,"cols":220,"rows":50,"maxBytes":5242880}'`. Keep the `id` it returns. `show:true` opens a visible terminal tab in the window; `maxBytes` 5242880 keeps 5 MB of output, counted in characters, five times the default.
3. **Write one command at a time**, in the one form the gate verifies:

   ```powershell
   Invoke-RestMethod -Uri 'http://127.0.0.1:47338/term/<id>/write' -Method Post -ContentType 'application/json' -Body (ConvertTo-Json -Compress @{
   data='<one command, with each single quote doubled>'
   enter=(1 -eq 1)
   })
   ```

   A write's gate also states `data_sha256`, `terminal_id` (your terminal's id) and `enter: true`. Start with 64 zeros in `data_sha256`; the refusal answers `computed='<hash>'`; put that hash in the gate and run the identical command. Each write has its own gate. Your first write is `Remove-Module PSReadLine`. When your shell offers both Bash and PowerShell, send every CODEAPI request from PowerShell: the gate reads a terminal write in PowerShell's own syntax.
4. **Read the output.** `(Invoke-RestMethod -Uri 'http://127.0.0.1:47338/term/<id>/read?tail=20000').buffer` returns the last 20,000 characters; raise `tail` for a longer output. A command has finished when the marker `ESC]633;D;<exit code>` follows the marker `ESC]633;E;<command line>` that names it; until then, read again. The identical read keeps its SHA under each new correlation id.
5. **Leave your terminal open at its prompt** when your work is done. The operator closes the session terminals after the run: the bridge runs every terminal of the window in one process, and closing one while others work can stop them all (2026-11-28, `-Method Delete`).

Each catalog command is `& 'C:\Users\dimas\Desktop\HeliosEvidenceCatalog\scripts\Invoke-Catalog.ps1' <operation>`, written into your terminal inside `data` with each single quote doubled. Keep each write to one bare catalog command, with its output read back through the buffer, and keep each whole request under 1,100 characters. Three sessions read the catalog at the same time, so choose narrow queries: `--limit`, `--format summary`, one record per `show`, as command-awareness C9 and "Gotchas" advise.

Catalog values that move (counts, watermarks, digest positions) hold at the moment you read them: state each with its capture time in UTC. Claims about pilot 1's records rest on identities that stay fixed: correlation ids, tool use ids, content hashes.

## The units

### catalog_currency

Establish where the catalog stood when this run read it, and where pilot 1's evidence sits in it.

Run, through your terminal:
- `status`
- `digest status`
- `digest --profile 'C:\Users\dimas\Desktop\HeliosEvidenceCatalog\profiles\digest\causal-command.json' status`
- `show 238850 --namespace record_id --json`: the bootstrap's record-id epoch check; record 238850 was `20261017-pg-fix-009`
- `query gate 20261127-synthesis-001` and `query correlation 20261127-review-readme-003`: one admitted gate from each of two pilot 1 sessions

Report:
- the boundaries `status` and `digest status` show (ingest watermarks, semantic revision, each digest profile's last record and whether it is current), each with its capture time; command-awareness C11 (lines 963–999) explains them;
- for the two pilot gates, their record ids and observation times, and whether each digest profile's coverage has reached them;
- what a catalog search that finds nothing about pilot 1 can and cannot mean at this currency;
- whether record 238850 still resolves to `20261017-pg-fix-009`.

### pilot_gate_chains

Follow four of pilot 1's gated commands from the gate to the execution, and find the denied probes that came before each admitted run. Two are from the builder session `c2ebcb30-0f9f-43ab-b01c-87b293ab4bb8` (pilot unit `stream7_synthesis`), two from the reviewer session `01a21ed7-1030-7882-9f86-4948ef55a16e` (pilot unit `review_stream6`):

| Correlation id | Admitted tool use | Denied probes of the same command |
|---|---|---|
| `20261127-synthesis-001` | `toolu_01SBuo4q9cFecb9cSPNtcx4q` | `toolu_01FxNR3XDqvj9yf8k8YYXNPW`, `toolu_012mUcPsA2AteQn2HHsDdYFq` |
| `20261127-synthesis-010` | `toolu_01TfTdwb9zEcfG82kCsTuTAE` | `toolu_01CTv1kBsY4oRYfWDZHxMJyY` |
| `20261127-review-readme-003` | `exec-73383d5a-084e-4cfb-9b6f-fd690f3a8333` | `exec-30f67a62-ec63-4a0c-945f-922cf59e9eab`, `exec-e3c07a94-fd58-4214-a593-fad644c90ddb` |
| `20261127-review-artifact-004` | `exec-05c2d8a4-0357-479f-89fd-ceadc1756ad7` | `exec-8cb0184a-3b87-4454-9ca6-412b88d8bce5`, `exec-3d6bca9c-7553-4cc9-a5f0-842f51db1321` |

Run, through your terminal:
- `show <correlation id> --namespace correlation_id --json` for each of the four;
- `query trace <correlation id>` for `20261127-synthesis-001` and `20261127-review-readme-003`;
- `show <tool use id> --namespace tool_use_id --json` for the first denied probe of `20261127-synthesis-001` and of `20261127-review-readme-003`.

Report, per chain, the evidence packet of command-awareness (lines 113–132):
- its resolution state (Part IV, "Resolution and capture states", lines 2061–2110);
- the evidence family roles present and absent (lines 1970–2014);
- the admitted and denied decisions, with their times;
- how the catalog relates a denied probe to the admitted run of the same command: by command hash, by correlation, or through nothing it records;
- what Helios records and what Akashic records for the same command (lines 1782–1797).

### witness_catalog_join

Check, for two of pilot 1's attempts, that the Helios decision records Autobot admitted as evidence (witness kind `obj-12`) are the same bytes as the decision files Helios wrote, and as the catalog's copies.

| Attempt | Pilot unit | Session | Receipt (content-store address) |
|---|---|---|---|
| `at_6281461e97c7fedbf685b92846cfc73a` | `stream7_synthesis` | `c2ebcb30-0f9f-43ab-b01c-87b293ab4bb8` | `sha256:07e96fe55d6c4360439ef7e1de6cfa00f789b3e20f3d0684595e2142e49c9258` |
| `at_cf281d61c235bbb3a26ac16471dca863` | `review_stream6` | `01a21ed7-1030-7882-9f86-4948ef55a16e` | `sha256:8b774341540d3e8870404ff8267e6aa10525169d9253dfcc228f7af4c241c209` |

In your own shell:
- `sqlite3 -readonly C:\Users\dimas\swarm-coordinator\autobot.db "SELECT attempt_id, witness_kind, producer, content_sha256, admitted_utc FROM attempt_witnesses WHERE attempt_id IN ('at_6281461e97c7fedbf685b92846cfc73a','at_cf281d61c235bbb3a26ac16471dca863') ORDER BY attempt_id, witness_kind, admitted_utc"`
- each receipt, from the content store: its `completeness`, `completeness_by_role` and `command_correlation` (present for one session kind only), and each `obj-12` entry of `causal_joins` with its `content_sha256` and `facts` (`tool_use_id`, `correlation_id`, `decision`);
- the decision files Helios wrote for each session, at `C:\Users\dimas\Desktop\MythosJustAFable\.command-gate\evidence\integrity\sessions\<session id>\commands\<tool use id>.decision.json`: count them per session, and hash six with `Get-FileHash -Algorithm SHA256`: the admitted tool use and the first denied probe of `20261127-synthesis-001`, the same two of `20261127-review-readme-003`, and one more admitted tool use of each session. When your own shell is refused that folder, read it through your terminal.

Through your terminal, for each of the six hashes (64 lowercase hex digits: Autobot writes them as `sha256:<hex>`, and `Get-FileHash` prints them in upper case):
- `show <hash> --namespace artifact_sha256 --json`;
- `query artifact-trace <hash>` for two of them.

Report, per attempt: how many `obj-12` witnesses Autobot admitted, how many decision files Helios wrote for the session, and the receipt's command correlation. Per sampled witness: whether the file's hash, Autobot's content address and the catalog's artifact hash are equal; the catalog record and role that hold it; and whether the catalog's decision agrees with Autobot's (`ALLOW` or `DENY`).

### cross_system_synthesis

From the accepted results of the three investigations (in your working directory, one file per unit) and the pilot 1 results named below, answer pilot 1's central question: does the evidence chain close, from an Autobot attempt through the Helios decisions it admitted to the catalog's records of the same commands?

Cover:
1. The chain for the two attempts in `witness_catalog_join`, link by link: attempt (autobot.db) → admitted witnesses (Autobot's content store) → decision files (Helios) → catalog copies → the catalog's gate, decision and execution records → resolution state. Name the identity that carries each link (tool use id, correlation id, command hash, content hash), and say where the chain is closed, where it breaks, and where it stays unverified.
2. Which conclusions depend on the catalog's currency at capture time (`catalog_currency`).
3. The architectural dependencies between the systems: which program writes each record, which reads it, which identity it preserves, and when.
4. What pilot 1's results left undetermined or got wrong, and which of those this run settles.
5. The deeper research these results call for, most important first.

Pilot 1's results are in the content store (file path as above). Each was accepted by the authority plane; read its review before relying on it:

| Pilot unit | Result | Its review | Review verdict |
|---|---|---|---|
| `stream1_authority_plane` | `sha256:be4ae2b501bf37ad8940da476852c801582d6422d73dcfe88547b48258131424` | `sha256:a710d6ec55b3223db3a6ae542f36279e395653f7255e6cefac3a2ce8bbb74137` | not examined |
| `stream2_orchestration_graph` | `sha256:38d445a764d6f3c76e9cd153864165d48ed54bce487e203205b18d9038b0503b` | `sha256:2cfc49947ad6cfbd2d58f5cbc8c699990bd0691ae85c150dcae78c8e53a9b2db` | accept with notes |
| `stream3_taskforce_findings` | `sha256:6910ff7b0a5e32e8db93cde51c001845f56b7756eed50cd408996b0254ecaebe` | `sha256:f5e29dbd6a25ef362acf6be3bb19dce85acaef3be70111357b1733bceb025bd2` | reject |
| `stream4_catalog_schema` | `sha256:eb6d64fe7abdfaa2a042413d8aeb61e253adbf343d817fb18036b784ced37817` | `sha256:c7528db2e5899cc42b5dc2115b86ff5c2aef4aead5239b971b143371f4d0ca16` | accept with notes; no catalog data |
| `stream5_evidence_chains` | `sha256:9d3501cd85e58002d84119f1c0436befb4ad104caf53cf76166e0c7a11c9d01e` | `sha256:81079f11a2c33e6f3bc6c677a16ae9ac894afe0f248de08b1e93d78da64e5b25` | accept with notes; no catalog data |
| `stream6_documentation` | `sha256:68c7d150b39ef6557b42de0aadccfa78f7cc2791b49b3f116542a195e5d604c8` | `sha256:fd5e92f206943a60d4efaca681d27c8d05a13b81aee49282d4846247815b5ff1` | reject |

Pilot 1's own synthesis, `sha256:2224800a6bae07ea0c44d81a26d3e93dcf190f84aa0d50cbba8ef404556a8d5f`, stayed unaccepted, because its session's transcript was lost: rely on it only where you verify it.

To settle a link the investigations left open, run your own commands and cite them: catalog commands through a CODEAPI terminal of your own, SQLite and files in your own shell.

### review_cross_system_synthesis

Review `cross_system_synthesis`. Your working directory holds the synthesis and the three results it was given. Re-run at least one command behind each of the synthesis's central claims, through a CODEAPI terminal of your own and in your own shell, and compare. Judge values that move (counts, watermarks, digest positions) at the capture time the result states; judge identities and hashes by equality. Name what you read as `path:line` or as the command. State your judgment on its own line as one of `ACCEPT`, `ACCEPT_WITH_NOTES` or `REJECT`, with the reasons.

## Deliverable

Each unit reports its findings and states its conclusions as claims that cite what it read: `path:line`, or the command whose output it quotes, with the capture time for values that move. The synthesis builds on the accepted results of the three investigations, on the pilot 1 results above, and on what it reads itself. Each session leaves the CODEAPI terminal it created open at its prompt.

## Done when

All five units exist, each with its own instruction. The synthesis has an edge from each investigation. Every unit has completed, and the review examined the synthesis.
