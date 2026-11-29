# Scan phase 1: the scan tools

Built at the operator's word ("Build phase 1", 2026-11-29), from the design
`E:\Users\dimas\verification-scan-design-2026-11-29.md` (§6, phase 1).
Nothing in Autobot changed.

## What phase 1 built

- `verification/scan/extract.py` reads one snapshot of the whole ledger:
  every objective, sequence, session (Codex and Claude Code), staging,
  review, orchestration run, reasoning record, the journal and the
  append-only rows. It writes facts named by row and address, and copies
  no store object.
- `verification/scan/verify.py` is a second, independent reading of the
  same sources. It compares the two, runs the check catalog, computes each
  requirement file's row, checks continuity against the previous scan,
  plants faults, and writes the verdicts, a summary, a manifest and an
  index line.
- `verification/scan/test_scan.py` holds both tools to Autobot's own
  functions: `taskforce.staged_parts`, `findings.extract_review_judgment`,
  `findings.legacy_review_judgment`, `problems.GOVERNED_COMMAND_TOOLS` and
  `proposals.CONTRACT_CLASSES`.
- `.verification/requirements/D-TF-69.json` to `D-TF-73.json`: the five
  requirements as data, no longer as code.

The scans themselves live outside the repository, in
`E:\Users\dimas\autobot-proof-snapshots\scans\` (design PROP-5). That
folder holds p1-run-1 to p1-run-4, p1-control-1, `index.jsonl` and
`tests-cache`.

| File | What it is |
|---|---|
| `summary-p1-run-4.txt` | The acceptance scan of today's data (gate 20261127-roimpl-261): the extraction, then the verification with the fault matrix and continuity against p1-run-3. |
| `summary-p1-control-1.txt` | The control scan (roimpl-260, roimpl-262): D-TF-71 to D-TF-73's eras moved back to B23's boundary. |

## Acceptance (design §6, phase 1)

1. **Parity with the committed B23 package.** The scans read the
   b25-run-1 copies, which are byte-identical to `b23-frozen`:
   intelligence.db `sha256:dc1d185b…`, autobot.db `sha256:fdb2aff1…`,
   journal head 4801. The rows match `.verification/b23`'s reconciliation:
   - **D-TF-69:** mechanism PASS, defect shown, fix after B23 FAIL
     (review 5 reported another terminal), proof PASS.
   - **D-TF-70:** mechanism PASS. Selection fails before B23 (defect shown)
     and passes after. Staging PASS, reading FAIL, instruction FAIL, proof
     PASS.
2. **Parity with the v2 tools.** D-TF-71 to D-TF-73 are era-consistent,
   show their defect before their era, and are OPEN after it, since no
   unit has run on B24 or B25 yet.
3. **Control.** With the three eras moved to 04:13Z, D-TF-71, D-TF-72 and
   D-TF-73 each fail after the era, for the reasons v2's control run found.
4. **Faults.** 25 of 25 caught, covering all 23 check kinds. Each fault is
   planted in a copy of the facts and caught by the comparison.
5. **Time.** For the whole ledger (4 objectives, 45 sequences, 43
   sessions): extraction 8.2 s; verification 7.3 s to derive and 1.2 s to
   compare and check; the fault matrix and the rest about 30 s.

Also:
- 0 integrity failures from the first verification on (roimpl-254).
- The tools' tests pass, 9 of 9 (roimpl-259).
- Continuity PASS against the scan before.
- Each requirement's tests ran file by file on its commit and its parent
  (roimpl-258), and are cached.

## What the first whole-ledger scans showed

- **Gate coverage.** Every governed command that ran, in 40 sessions, has
  an admitted gate decision. No decision file the gate wrote for an Autobot
  session went unadmitted.
  - Codex runs each command as a `CommandExecution` item whose id
    (`exec-<uuid>`) the decision names. Claude Code's `tool_use` ids are
    named the same way.
  - A denied command never runs, so it leaves no command in the transcript.
- **Inputs read.** Four sessions saw less than 95% of a staged input:
  syntheses 5 and 6 (their previous result), and two run 2 sessions that
  saw none of their stream inputs.
- **Corrections carried.** By the findings' own tokens (claim ids, record
  numbers, file:line references), none of the five revision instructions
  carries every earlier finding. This is the C8 question, still the
  operator's.
- **Results naming a review.** Revisions 2 to 4 named no review. Syntheses
  5 and 6 did, and they were the first revisions B23 gave the reviews to.
- **Review judgments.** All 14 agree with their records once DEC-25's
  first-line rule is read, as Autobot reads it.
- **A writer outside the lease.** `objectives --supersede-sequence` writes
  both databases without checking the driver's lease (`cli.py:1061-1105`).
  The design's OPEN-6 lists it.

## Gates

| Gates | What they ran |
|---|---|
| roimpl-252, 253, 255 | Extraction. |
| roimpl-254, 256 to 258 | Verification. 256 and 257 raised on two verifier bugs, both fixed. |
| roimpl-259 | The tools' tests. |
| roimpl-260 and 262 | The control scan. |
| roimpl-261 | The acceptance scan. |

## Not here

- Phase 2, the driver flag. A driver's start, boundary and end scans come
  from it.
- A promotion command.
- An era read from a recorded driver start. No run has recorded one yet,
  so the eras of B24 and B25 come from their commits' times.
