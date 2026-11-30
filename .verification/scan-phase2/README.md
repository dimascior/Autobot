# Scan phase 2: the driver's `--verify` flag

Built at the operator's order of 2026-11-29: "Resume Pilot 4 now, get
revision 7 plus its manual Phase-1 scan, evaluate D-TF-71–73 and review 7,
then build `--verify` with the report-only rules above." The rules are in
the design, `E:\Users\dimas\verification-scan-design-2026-11-29.md` §8. What
was built is in §9.

Revision 7 ran first, on main a7fe66f, with no driver change. Its manual
scan, p1-run-5 (gate 20261127-roimpl-278), is the "before" line for this
phase.

## What phase 2 built

- **`--verify` and `--verify-dir PATH`** on `engineer` and `run`. The scans
  folder is `--verify-dir`, or else `[verification] scans_dir` in the
  config. A folder inside the repository is refused.
- **`src/intelligence/scan_supervisor.py`:** it observes the driver from
  its lifecycle edge, never inside `step()`.
  - **Start:** before the driver's first step, a guarded copy of both
    databases and a scan. It is mandatory: it is taken even while another
    scan holds the lock, so a DEC-38 restart is observed at its first
    state.
  - **Boundary:** after a step report, when the authority journal head or
    the intelligence plane's inserts moved and 600 s have passed. A
    boundary that finds a scan still running is skipped, and nothing
    queues behind it.
  - **End:** after the runtime closed and the driver released its lease.
    The instance lease is never read. The CLI waits for the end scan there,
    and only there.
  - Each copy is guarded. Each database's `data_version` must be unchanged
    across its copy. The request records that, the holder, and the journal
    head read just before the copy.
- **`verification/scan/run.py`:** the runner the supervisor starts,
  detached and at low priority. It runs one scan at a time, under a lock
  the system releases with its process: the extractor over the driver's
  copies, then the verifier, with the newest scan as `--previous`.
- **Report only.** A scan failure is recorded and printed. It never reaches
  the run: the result gains a `verification` key and nothing else, and the
  exit code stays the run's. `driver.py` is unchanged, and no module of the
  decision path imports the supervisor.
- **The phase 1 tools:**
  - The extractor and the verifier each classify a driver's copy as
    `holder-boundary` from its `request.json`, independently, and the
    verifier fails SCAN_MISMATCH on any difference.
  - The manifest includes `request.json`, and the tools are hashed where
    they ran.
  - A 26th fault, a copy's freeze class changed, joins the matrix.
  - A plant that changes nothing counts as "nothing to plant in".

## Evidence

| File | What it is |
|---|---|
| `regression-roimpl-287.log` | The full `tests/autobot` run on the generated tree `C:\Users\dimas\b24-tree` (main's src and tests) with phase 2's nine files: **31 failed, 1482 passed**. The 31 are exactly the known list in `.verification/b25/regression-roimpl-230.log`, test for test. The 18 more passing are the new tests. |
| `summary-p2-compat-1.txt` | Phase 2's tools re-scanning p1-run-5's frozen copies (roimpl-288): every count, check and requirement row equals p1-run-5's, with 26 of 26 faults caught. |

The focused tests passed 30 of 30 (roimpl-286):
- `tests/autobot/test_scan_supervisor.py`, 18 tests, one of them a real
  scan chain end to end. In it, the start copy reads `holder-boundary`, the
  end copy `lease-absent`, and continuity is checked against the start
  scan.
- `verification/scan/test_scan.py`, 12 tests, adds the two tools' freeze
  agreement and the runner's lock as the supervisor sees it.

## Bugs the end-to-end test found, fixed before the evidence

- A detached runner's children got no output: the runner had no console
  for them to inherit standard handles from. They are given explicitly now
  (roimpl-283, -284).
- `verify.py` hashed its tools under `--repo`. A separate data folder holds
  none (roimpl-284).
- On an empty ledger, two plants changed nothing and were counted as
  missed faults (roimpl-285).

## Gates

| Gates | What they ran |
|---|---|
| roimpl-277 | Not run: the operator resumed pilot 4 from their own terminal. |
| roimpl-278 | The manual phase-1 scan p1-run-5 after revision 7. |
| roimpl-279 to 281 | Read-only queries on p1-run-5's frozen copy: how the run and objective closed, and revision 7's instruction. |
| roimpl-282 to 286 | The phase 2 tests and their fixes. |
| roimpl-287 | The full regression. |
| roimpl-288 | The compatibility scan. |
| roimpl-289 | These evidence copies. |

## Not here

- A production run with `--verify`. It needs a scans folder: give
  `--verify-dir E:\Users\dimas\autobot-proof-snapshots\scans` or set
  `[verification] scans_dir`.
- The flags not ratified: `--verify-every`, `--verify-detach` and
  `--verify-regression`.
- The manual commands (`verify scan`, `scans`, `promote`).
- Retention (OPEN-3).
