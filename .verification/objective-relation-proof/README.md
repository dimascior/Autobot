# A relation made in production, and a project that closed on a REJECT

Work order 5, sections 7, 13 and 20. The objective is obj-eng-20261203081704,
the first run of the Engineer review proof, with its resume. Two claims:

1. **D-TF-90 has its production relation.** The first objective relation
   created by a run on code that holds D-TF-90's fix.
2. **A budget-boundary REJECT is recorded for what it is.** The project
   closed with its last draft rejected. The organization's work ended; the
   objective is COMPLETED_WITH_REJECTED_WORK, never FULFILLED (D-TF-94,
   D-TF-98).

The accepted run of the same loop is `.verification/engineering-review-proof`.

The JSON documents were written by `verification/scan/package.py` at 433aa1b,
and validated and sealed by `validate.py` at the same commit, from the next
run's end scan, which reads this objective too. The resume's own end scan,
drv-20261203T120653Z-end, was not packaged: the row D-TF-98.json changed
after it (a time, C14), and the packager refuses a row that is not the one
the scan read. The `.txt` files are byte copies of the records they are named
for. The console is the terminal's buffer, saved as UTF-8; it begins with
earlier launches and ends with the next run.

## The launches

| | The run | The resume |
|---|---|---|
| Launcher | `launcher-run_engineering_review_proof.py.txt` | `launcher-run_engineering_review_resume.py.txt` |
| Record | `experiment.txt` | `experiment-resume.txt` |
| Code | fdd8139 | 29bf6db |
| Launch id | ln_2c3f4d48ff0a523ffca1e0e6fd7bdfd1 | ln_f986ff82647a425991e8e7442508d025 |
| Closing record | `closing.txt` | `closing-resume.txt` |
| End scan | drv-20261203T113543Z-end (gen e9f3e777) | drv-20261203T120653Z-end (gen 23524257) |

## The relation (D-TF-90)

| | |
|---|---|
| relation | or_71416892e0524c7e26b1f2704b6c2f66 |
| kind | DISCOVERED_BY |
| created | 2026-12-03T08:44:16.415Z (the era begins 2026-12-02T19:18:08Z) |
| source objective (parent) | obj-eng-20261203081704 |
| target objective (child) | obj-cand-c237ab4d7da6e644 (DIRECT) |
| candidate | oc_ff48e109a933fff164a4c81760da796b, key ock_c237ab4d7da6e644faa604c668453e8c, proposed by the Engineer in cycle 79 from fnd:16ddda31… |
| admission | MINTED |
| the child's end | run_52276dfa…, COMPLETED 09:51:16.890Z, FULFILLED |
| fulfillment consequence | none: a DISCOVERED_BY child is no part of its parent's fulfillment, and the parent's record names no required objective (`objective_relations.json`) |

OBJECTIVE_RELATION reads before PASS, after PASS (1 before, 2 after). The
second one after is the next run's, which linked the same problem to the same
objective (or_52947d17…). D-TF-90: mechanism, fix and proof PASS. The
REQUIRED_BY relation is the self-repair proof's.

## The bounded REJECT (D-TF-94, D-TF-98)

| Time (2026-12-03) | Step | Record |
|---|---|---|
| 08:44:11Z | draft-v1 accepted | sq_722ed264… |
| 09:19:03Z | review-v1: NOT_EXAMINED, REJECT, 8 findings | sq_78f95068… |
| 09:52:26Z | draft-v2 accepted | sq_10983f7f… |
| 10:30:49Z | review-v2: EXAMINED, REJECT, 3 findings | sq_5a4c569e… |
| 10:51:50Z | draft-v3 accepted | sq_29ab0a3e… |
| | review-v3, review-v3b: NOT_EXAMINED (gate ids, D-TF-99) | sq_98e8c6ce…, sq_c86179ac… |
| 11:33:13Z | review-v3c: EXAMINED, REJECT, 3 findings | sq_753bde5b… |
| 11:33:17.418Z | The eight contracts are spent. The Engineer waits for authority, because the closure check still held the first, replaced draft open (D-TF-98's defect, in production). | prop:d60a5064… |
| 12:06:11.398Z | Resumed on 29bf6db: PROJECT_COMPLETE, APPLIED | prop:244175fa… |

The run's record (`fulfillment_status.json`, `engineering_review.json`) names
`engineering-review/v1`, the current design sq_29ab0a3e… and the review that
governs it (sq_753bde5b…, REJECT), and says COMPLETED_WITH_REJECTED_WORK. The
verifier derives the same, and so does this package. An earlier build of this
package derived FULFILLED; it was not sealed (C18).

- ENGINEERING_REVIEW_CURRENT and ENGINEERING_FULFILLMENT: before FAIL (the
  realization proof), after PASS (2, this run one of them).
- ENGINEERING_CLOSURE (D-TF-98): before FAIL (the wait above), after PASS
  (this run's completion).

Why no draft could be accepted: the objective asked about code the sessions'
checkout did not hold (C12). The reviewers were right to reject.

## What the scan reads

Scan drv-20261203T151036Z-end, generation
`gen:sha256:f299e2bebbf42c2e5bed905171aba51ad32b76fd7e99563721a6292e155531c6`:
lease-absent freeze, journal head 11459, pair guard STABLE; CONTINUITY,
JOURNAL_CHAIN, ORPHAN_SEQUENCE and SNAPSHOT_FREEZE PASS; 0 integrity
failures; 99 of 99 planted faults caught over 56 check kinds; 15 objectives,
115 sequences, 107 sessions. The three scans' summaries are beside this file.

## Regression

`regression-series-29bf6db.log` (gate 20261127-roimpl-751): 34 failed
(`known-failures-34.txt` by name), 1,842 passed, in 956.73 s, CPython 3.8.10,
at 29bf6db, the resume's code.

## How it was produced

```
python verification/scan/package.py --scan <scans>/drv-20261203T151036Z-end \
    --objective obj-eng-20261203081704 --repo C:/Users/dimas/swarm-coordinator \
    --out .verification/objective-relation-proof \
    --regression-log regression-series-29bf6db.log=<log> \
    --regression-gate <gate 20261127-roimpl-751> \
    --known-failures .verification/o18-proof/known-failures-34.txt
python verification/scan/validate.py --package .verification/objective-relation-proof \
    --scan <scans>/drv-20261203T151036Z-end --repo C:/Users/dimas/swarm-coordinator
```

The gates: the resume's launch -746, the refused packaging -758, the package
-767, the copies -765.

The validation and seal ran after this README was written, so the manifest
covers it.

Checked from Git:

```
git archive <commit> .verification | tar -x -C <tmp>
python verification/scan/validate.py --check-sealed <tmp>/.verification/objective-relation-proof
```
