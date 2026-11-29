# B23 evidence: the terminal path and cumulative revisions

Collected for the B23 commit, at the operator's word ("can you commit the
evidence based artifacts that has been collected", 2026-11-29).

The truth stays where it was recorded:
- the command gate's evidence store
  (`C:\Users\dimas\Desktop\MythosJustAFable\.command-gate\evidence`);
- Autobot's `intelligence.db` and `autobot.db`;
- the content store (`store/objects`).

This folder copies what existed only in temporary files, and pins the rest
by SHA-256. Like the rest of `.verification`, the runtime never reads it.

## Files

| File | What it is |
|---|---|
| `regression-roimpl-184.log` | The full `tests/autobot` regression of the B23 tree (gate 20261127-roimpl-184). It ran in the background, so the gate's evidence holds no output of it; this is the only copy. The harness appended the last line, `[exited with code 1]`. Some bytes are not UTF-8, as pytest wrote them. |
| `focused-roimpl-183.log` | The five focused suites, 172 passed (gate roimpl-183): a copy of that gate's stdout evidence. |
| `wait-roimpl-175.log` | A background read of pilot 4's state (gate roimpl-175). It recorded the third review's completion at 03:45:26Z and cycle 51's REVISE_UNIT, APPLIED, outcome O15. Its output existed only in a temporary task file. |
| `gate-evidence.sha256` | SHA-256 of every evidence file of the eleven gates listed below, in name order (gate roimpl-188). |
| `artifacts.sha256` | SHA-256 of the three logs beside their temporary sources (equal hashes: exact copies), the 31-failure baseline, and the pilot 4 investigator transcript cited below (gates roimpl-189, roimpl-191). |

## What each gate shows

| Gate | Shows |
|---|---|
| roimpl-158 | Commit 0062b4a, the pilot 4 objective revision, and its push. |
| roimpl-165 | Pilot 4's assignments. Each investigator was lent a tmwz… terminal and reported a new tmx0… one. Also: the first review's REJECT, the units' accepted outputs, REVISE_UNIT in cycle 45, and the refused COMPLETE_RUN in cycle 46. |
| roimpl-166 | No Orchestrator unit instruction names TERMINAL.md: the wrong path came from the Engineer's guidance. |
| roimpl-174 | The second review's REJECT, and REVISE_UNIT in cycle 48. |
| roimpl-176 | The content addresses of reviews 2 and 3 and syntheses 2 and 3. |
| roimpl-177 | Each revision instruction holds only the newest review's corrections. |
| roimpl-181 | The driver had stopped (no lease row) before any source changed. |
| roimpl-183 | The focused suites: 172 passed. |
| roimpl-185 | The changed tracked files: the twelve B23 files. |
| roimpl-186 | The stewardship triggers: 10 OUT_OF_SCOPE from pilot 4, and the 17:05Z pass's. |
| roimpl-187 | The two test logs copied here. |

## The transcript

`C:\Users\dimas\.codex\sessions\2026\11\28\rollout-2026-11-28T15-00-13-01a223be-7017-7260-8b91-49e6644cd89b.jsonl`
is the digest_traversal investigator's session:
- line 1: its cwd, `autobot-wt-67ax7dj3`;
- line 9: the Engineer's setup step 2, naming `C:\Users\dimas\swarm-coordinator` for `.autobot\TERMINAL.md`;
- lines 278–287: its `Test-Path` of that checkout only;
- line 408: its first `term/create`.

## Checking

- The regression log's 31 `FAILED` lines equal
  `.verification/stewardship-trigger/known-failures-31.txt` line for line.
  Its summary line reads `31 failed, 1454 passed`.
- Each `.sha256` file checks with `sha256sum -c` over the files it names.
  `gate-evidence.sha256` is checked from inside the gate's evidence folder.
