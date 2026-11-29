# B23 evidence: the terminal path and cumulative revisions

B23 is commit `bae8067`, and that commit stays as it is. This folder first
held an evidence archive, committed with it: logs and hash lists that showed
a command ran and a file existed. The operator's word (2026-11-29) was that
an archive is not a proof-carrying commit. What follows was added in a
forward commit and makes the folder a proof package.

The package is built from durable records in three steps.

1. **Freeze.** `intelligence.db` and `autobot.db` are copied with SQLite's
   online backup, through read-only connections, into a folder outside the
   repository. The copies are then hashed.
2. **Extract.** `verification/b23_extract.py` reads every fact from those
   copies and from the content store, never from the live files. Every row
   it exports names its database, table and primary key, and carries the
   SHA-256 of its canonical JSON. Every store object is named by its content
   address and re-hashed when read.
3. **Verify.** `verification/b23_verify.py` is a second implementation. It
   imports nothing of Autobot and nothing of the extractor. It re-derives
   every fact from the same snapshots, the store and git, by its own
   reading, and compares the package with it. It checks that each link of
   the two causal chains holds, plants faults, runs B23's tests on the
   commit's tree and its parent's, and writes the reconciliation and the
   manifest.

The truth stays where it was recorded: the two databases, the content store
(`store/objects`), git, and the command gate's evidence
(`C:\Users\dimas\Desktop\MythosJustAFable\.command-gate\evidence`). The
runtime never reads this folder.

## Where each proof domain is

| Domain | File |
|---|---|
| Requirement, mechanism, tests | `requirement.json` |
| Source identity: snapshots, git, freeze | `source_snapshot.json` |
| Objective, run, nodes, edges | `pilot4_objective.json` |
| Bindings, assignments, attempts, calls, witnesses, artifacts, verifications, receipts, acceptance | `units.json` |
| Every exported row, with its key and hash | `durable_rows.json` |
| Terminal lent, terminal used, session provenance (D-TF-69) | `terminal_lease_chain.json` |
| Revisions, reviews, decisions, inherited results (D-TF-70) | `revision_chain.json` |
| Accepted sequences, released edges, journal head | `authority_path.json` |
| The journal, from just before pilot 4's first entry to the snapshot's head | `transition_journal.jsonl` |
| Every store object used: copied (≤ 600 KB, not transcripts) or cited | `content_objects.json`, `objects/` |
| The independent check, the planted faults | `independent_validation.json`, `adversarial_matrix.json` |
| Requirement × mechanism × production evidence × independent proof | `claim_reconciliation.json` |
| B23's tests on `bae8067`'s tree and its parent's; the full regression on `bae8067`'s tree | `test_runs.json`, `tests-b23-commit.log`, `tests-b23-parent.log`, `regression-bae8067-tree.log` |
| Every file's hash | `manifest.json`, `manifest.sha256` |

The first commit's files are still here, unchanged:
- `regression-roimpl-184.log`, `focused-roimpl-183.log`, `wait-roimpl-175.log`;
- `gate-evidence.sha256`, `artifacts.sha256`.

They are described under "The first archive" below.

## How the trust is built

No document here is believed for being well-formed JSON. The verifier
checks each of these.

- **Snapshots.** Each copy hashes to the value in `source_snapshot.json`.
  Every generated document carries the same two hashes.
- **Rows.** Each exported row re-hashes to its `row_sha256` and equals the
  snapshot's row under its primary key. Every `source` reference in every
  document resolves to one of those rows.
- **Objects.** Each copied object re-hashes to its own name and to the
  store's object. Every address a document cites is listed.
- **Journal.** The snapshot's whole journal re-hashes from genesis, under
  the D-29 rule. The exported segment is contiguous, chains, and equals the
  snapshot entry for entry.
- **Chains.** Every terminal claim and every revision fact is re-derived
  field by field from the snapshot, the store and the session transcripts,
  with the verifier's own parsers. The causal links are then checked on the
  re-derived facts, not on the package's.
- **Faults.** `adversarial_matrix.json` lists the faults planted one at a
  time into a copy of the package, each of which must be caught for its
  stated reason. They are: a lent or reported terminal changed, a claim
  turned to MATCH, a transcript's cwd changed, a review's address or review-of
  target changed, a judgment changed, a previous result given that was not,
  a revision instruction said to carry a correction it dropped, a regression
  removed, an object's byte flipped, a snapshot hash changed, a journal entry
  removed, a journal payload altered, the git tree changed, a row altered
  with or without its hash, and a file changed after the manifest.

## D-TF-69: the terminal lent to each unit

`terminal_lease_chain.json` has one claim per binding of every pilot 4 unit
(`B23-T01` onward). Each claim carries, with its source:
- the binding, sequence, record and frozen prompt;
- the assignment and the attempt;
- the terminal lent (`project_assignments.execution.terminal`);
- the terminal reported (`execution.terminal_report.reported`), and the
  `AUTOBOT_TERMINAL` line of the accepted result, cited by byte offset and
  line hash;
- the session (provider, native session id, transcript address);
- the session's own facts, each cited by transcript line and line hash: its
  starting directory, every tool call that names `TERMINAL.md` with the
  paths it named, the calls that addressed the lent terminal, and every
  terminal it created;
- the ledger row that retired the lent terminal;
- the journal entry that accepted the sequence.

The four investigators' chains hold link by link (the verifier's
`claim_links`). In each:
- the frozen guidance said to look for `.autobot\TERMINAL.md` in
  `C:\Users\dimas\swarm-coordinator`, and the session received that line;
- the session started in its own `autobot-wt-…` worktree;
- no probe looked in its own directory;
- it never addressed the lent terminal;
- it created the terminal it reported;
- the ledger retired the lent terminal for that attempt;
- the sequence was accepted.

A session's guidance is its frozen prompt. B23's text therefore reaches only
records frozen after the boundary. A unit dispatched after B23 on a record
frozen before it ran on the old text. Review 4 did exactly that: the old
contract said "under .autobot", it probed `.autobot/TERMINAL.md`, and it
missed `.autobot/inputs/TERMINAL.md`.

The reconciliation lists every such pre-B23 mismatch and where each session
looked. Three of them looked under `.autobot` but not in `inputs`.

B23's contract sentence (`prompts.TERMINAL_BRIDGE_RULES`) still says "under
.autobot in your working directory". The exact `.autobot/inputs/TERMINAL.md`
is named only in the Engineer's instructions. Whether that is enough is
shown only by a unit whose record was frozen after B23, that was lent a
terminal and collected.

## D-TF-70: what each revision was given and told

`revision_chain.json` has five parts:
- each synthesis binding, with what it was given;
- each review, with the record it examined (its frozen `review-of` edge), the
  result address it was given, its judgment from the result's judgment line
  (and the judgment the driver recorded), and its findings' correction
  phrases;
- each applied `REVISE_UNIT`, with the correction phrases its instruction
  carried;
- the corrections that came back after a revision dropped them;
- for units run again after B23, the previous result and the reviews they
  were given.

The correction phrases are the ones gate roimpl-177 located: "query text",
"metavariable", "2026-11-01", "C8", "303583" and "identity basis".

Before B23:
- every revision was given only the four investigation results;
- each instruction carried only its newest review's corrections;
- "query text", required by review 1, was raised again by review 3, after
  revision 2 had dropped it.

For every unit run again after B23, the verifier answers three questions,
each from its own reading of the sources.

1. **Did Autobot select the right history?** `Taskforce.revision_inputs`
   takes its history from `closure.review_history()` and records the
   selection in `execution.revision_inputs`. The verifier re-derives what
   that rule gives from the snapshot, then compares the two entry by entry
   (name, kind, sequence, attempt, address, judgment, order). The rule is:
   every review binding before this one whose result says
   `AUTOBOT_REVIEW: EXAMINED` and states a judgment, oldest first; and, as
   the previous result, the one the newest review's `review-of` edge names.
2. **Did the Taskforce stage the right bytes?** Each input's address must
   be the accepted artifact of its sequence's VERIFIED attempt, and must
   re-hash in the store. The inputs note (the staged `README.md`, itself in
   the store at `execution.inputs_note`) must name each file with its
   sequence and judgment.
3. **Did the session actually consume them?** The answer comes from the
   session transcript (obj-13) and the gate's decisions (obj-12, matched by
   `tool_use_id`). For each staged file it gives the calls that name the
   file, the verdict on each, and how many of the file's distinct lines
   reached those calls' outputs and any output of the session. A file
   counts as consumed when at least 95% of its lines did.

The verifier also lists every correction phrase that an instruction
applied after B23 does not carry.

## The first archive

| File | What it is |
|---|---|
| `regression-roimpl-184.log` | The full `tests/autobot` regression of the B23 working tree (gate 20261127-roimpl-184): 31 failed, exactly `.verification/stewardship-trigger/known-failures-31.txt`, and 1454 passed. It ran in the background, so this is its only copy; the harness appended `[exited with code 1]`. Some bytes are not UTF-8. |
| `focused-roimpl-183.log` | The five focused suites, 172 passed (gate roimpl-183). |
| `wait-roimpl-175.log` | A background read of pilot 4's state (gate roimpl-175): the third review's completion and cycle 51's REVISE_UNIT. |
| `gate-evidence.sha256` | SHA-256 of every evidence file of the eleven gates cited by `bae8067`. |
| `artifacts.sha256` | SHA-256 of the three logs beside their temporary sources, the 31-failure baseline, and the digest_traversal transcript. |

## Running it again

The extractor refuses a snapshot folder that is not empty. Each run
therefore freezes a new copy, and the package is rebuilt from it.

```
python verification/b23_extract.py --repo C:/Users/dimas/swarm-coordinator --objective obj-eng-20261128195156 --commit bae8067 --snapshot-dir <new folder> --out .verification/b23
python verification/b23_verify.py --package .verification/b23 --repo C:/Users/dimas/swarm-coordinator --matrix --write
```

`--run-tests` re-runs B23's tests on both trees. `--full-regression` also
runs `tests/autobot` on `bae8067`'s tree. `--require-freeze` makes the
extractor refuse while the driver lease is held. That gives the freeze
boundary the procedure asks for: driver stopped, lease absent, then
snapshot.

## What is open

`claim_reconciliation.json` gives each row as PASS, FAIL, OPEN or
NOT_APPLICABLE, and names the artifacts behind it.

- **Freeze.** The snapshots were taken while pilot 4's driver ran (its lease
  is in `source_snapshot.json`). They are consistent online copies, not
  copies at a quiescent point, so `SNAPSHOT_FREEZE` stays OPEN until the
  extractor is re-run with `--require-freeze` after the driver stops.
- **Privacy.** Session transcripts are cited, never copied, because they
  hold the provider account's identifiers. Checking a transcript line needs
  the content store.
- **External sources.** The row, journal and chain checks need the
  snapshots, which are outside the repository (their paths and hashes are in
  `source_snapshot.json`). Without them, the package's own hashes, objects,
  journal linkage and manifest can still be checked.
