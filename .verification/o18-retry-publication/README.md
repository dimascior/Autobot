# The O18 retry candidate, published on the owner's word

The O18 retry proof (`.verification/o18-retry-proof`) ended with a verified
candidate that waited for a publication permit (O19). The candidate is commit
2be7bbd. It adds one documentation file on top of 3257db58. Its objective,
obj-o18r-20261204013615, stayed ACTIVE.

After work order 5's final report, the owner was asked whether that note should
be published to the live main: "Yes, publish it" or "Leave it waiting". They
answered "Yes, publish it". This package is that publication, in production.

**Result:** one permit use, for that unit alone, moved swarm-coordinator's
`main` from 3257db58 to 2be7bbd. The independent review then accepted the
published commit, the Delegator closed the run, and the objective is FULFILLED.

`verification/scan/package.py` and `audit.py` at 1556ab8 wrote the JSON
documents and `audit/`, and `validate.py` at the same commit validated and
sealed them. 1556ab8's `src`, `tests` and `verification` trees are 8392b3b's,
the code the run used. The `.txt` files are byte copies of the records they are
named for, with two exceptions:
- the console is the terminal's buffer, saved as UTF-8;
- `published-change-2be7bbd.txt` is `git show` of the commit, without its
  author line.

## The launch

The launcher is `launcher-publish_o18_retry_proof.py.txt` (sha256
`9b27ce3b…8f8f`). It carries the word the one way the runtime provides:
`engineer --authorize-publication` on a resume (`cli._grant_permits`). That
grants one use to each VERIFIED sequence of the active objectives that has no
permit and that its run did not replace or retire.

The launcher's guards make that exactly one sequence. They compute the same set
the runtime does, and refuse unless it is `sq_290bd26f7111f6d933b4b9a8ddbd70c7`
alone. They also refuse unless:
- the active objectives are this one and the standing one;
- `refs/heads/main` is 3257db58, the candidate's expected old value;
- the candidate is commit 2be7bbd (tree 4cde7e17 on 3257db58), and it adds
  `docs/notes/o18-retry.md` and changes nothing else;
- no working tree has `main` checked out;
- `self_update` is off in the configuration, so no standing permit can publish.

At the check (`launcher-check.txt`, gate 20261127-roimpl-902), the ledger had
five VERIFIED sequences, and the word reached one. The other four belong to
closed objectives:
- the first self-repair's three builds that its reviews rejected
  (`sq_88f32bc3…`, `sq_1415819a…`, `sq_5c21c034…`), each replaced by its run;
- the O18 resume's retired unit (`sq_36d3f632…`).

The setup:
- **The live root** was on `refs/heads/autobot/research-org-b15-b22`
  (90e9730), with no tracked change (`git-before.txt`).
- **The run's code** was the clean worktree `C:\Users\dimas\autobot-o19-run` at
  8392b3b, tree 6a10f920 (`run-checkout.txt`): the proof's own.
- **The configuration** was the proof's frozen file, sha256 `af022207…`.

The launcher was typed into the user's CODEAPI terminal `Driver` (gate -904).
Its record, `publish-record.txt`, carries the user's words as `operator_word`.
The launch is `ln_f4b1c0ada2aa25446acb6855c2a76cda`.

## What happened

Times are the records' (2026-12-04). Console lines refer to
`driver-console-publish.txt`.

| Time | Step | Record |
|---|---|---|
| 04:03:27Z | The publication record is written, before the first step. | `publish-record.txt` |
| 04:03:28Z | The first round finds the same waiting state, stable after 2 steps. | console line 7224 |
| 04:03:29.122Z | **The permit is granted**: one use, for `sq_290bd26f…` alone. | journal 12466; console line 7225 |
| 04:03:29.230Z | **The same verified candidate is published.** Effect intent `in_bf6248014eba47bf7eb53aea21bc4c5a` names the retry's attempt, `at_ffa77466…`, still the sequence's only attempt. It moves `refs/heads/main` from 3257db58 to 2be7bbd by CAS. Its outcome is HAPPENED, and the permit's one use is consumed. | the scan's `facts/publication.json` |
| 04:03:29Z | Git's reflog records the move. | `git-after.txt` |
| 04:03:29.613Z | The unit is committed, then accepted. | journal 12471, 12472 |
| 04:03:32.737Z | The unit releases what waits on it, so the review may begin. It is completed at 04:03:35.483Z, and its assignment settles VERIFIED_ACCEPTED (QUALIFYING). | journal 12473, 12474; console line 7246 |
| 04:03:52Z | The review is staffed from the ESTABLISHED reviewer seat (luna-reviewer). | console line 7265 |
| 04:21:27Z | The review's result: six checks PASS; EXAMINED, ACCEPT; no findings. | `review_doc-result.txt` |
| 04:21:28.183Z | The review is accepted, then released and completed. | `change_review.json` |
| 04:21:32.678Z | The objective is COMPLETE. | `closing-publication.txt` |
| 04:21:45Z | The Delegator decides COMPLETE_RUN. The launch is stable after 77 steps (70 waits), with no objective active but the standing one. | console lines 7299, 7320 |

**The objective is FULFILLED**, and the runtime's own record agrees
(`fulfillment_status.json`). Under change-review/v1, the published change was
ACCEPTED by the review that governs it, and nothing was rejected, retired or
left unreviewed.

**O19 ended.** The wait ran from 01:53:35.961Z to 04:03:29.122Z and was ended
by PERMIT. `publication_wait.json` lists nothing waiting at the boundary; all
five of its readings for this unit are PASS, PUBLICATION_WAIT_RESUME included.

**The stranded first sequence was left alone.** `sq_26998aec…` stays
EXECUTING, with its binding FAILED. Its last journal entry is still 12400, from
01:37:45Z (`transition_journal.json`).

**The repository after** (`git-after.txt`, gate -907): `main` is 2be7bbd, and
its reflog shows the move at 04:03:29Z. The commit adds
`docs/notes/o18-retry.md` and nothing else. The live root's checkout did not
move: it is still `autobot/research-org-b15-b22` at 90e9730, with no tracked
change.

**The review** (`review_doc-result.txt`, attempt `at_e290b63b…`) read the
published commit itself (`change_review.json`: source revision 2be7bbd). Its
checks:
- the file exists at its path;
- its heading;
- 10 lines of prose (8 to 15 asked);
- the three required points, line by line;
- plain formatting;
- the commit changes nothing else.

The review notes that its lent terminal read busy, so it ran its read-only
checks in its own gated shell. That is the known note about lent terminals;
nothing was decided on it.

**Seats.** The documentation builder's seat (`ts_2dc12c03…`, RETAINED) now has
2 qualifying results; this unit's is the second. The reviewer seat
(`ts_12f6e0b0…`, ESTABLISHED) now has 40.

## The generation

The run's end scan, `drv-20261204T042145Z-end`
(`gen:sha256:46b72c4550ab475e59ae8ad9109316ce3dcbb98ba54562cec98bd3a9ac74ccf9`),
was verified at 04:35:25Z by a tool that imports nothing of Autobot
(`scan-summary-drv-20261204T042145Z-end.txt`):
- lease-absent freeze, journal head 12519, pair guard STABLE;
- CONTINUITY, JOURNAL_CHAIN, ORPHAN_SEQUENCE and SNAPSHOT_FREEZE PASS;
- 0 integrity failures;
- 143 of 143 planted faults caught, over 68 check kinds;
- the ledger: 25 objectives, 135 sequences, 126 sessions.

Against work order 5's final generation (`drv-20261204T015353Z-end`), no FAIL
count rose. What changed:
- PUBLICATION_WAIT_RESUME: 3 PASS, now 4 (this unit);
- CHANGE_REVIEW: 2 PASS, now 3;
- PUBLICATION_SETTLED: 3 PASS, now 4;
- PART_CHAIN: its three OPEN readings now read PASS;
- FULFILLMENT_RECORDED (D-TF-75): 19 PASS after the era, now 20;
- the review's session added one PASS to each session check that applies to
  it.

## Where every objective and row stands now

**25 production objectives** (`audit/fulfillment_audit.md`):

| Reading | Count |
|---|---|
| FULFILLED | 12 |
| FULFILLED_SINCE | 2 |
| NOT_FULFILLED_BY_ITS_REVIEWS | 1 |
| REJECTED | 1 |
| RETIRED | 2 |
| BOUNDED_INCOMPLETE | 2 |
| NOT_RECORDED | 4 |
| STANDING | 1 |

None waits at the publication authority any more.

**41 requirement rows** (`audit/requirement_reconciliation.md`): 34 PASS, 3
PASS_FOR_NEW_WORK, 2 OPEN, 2 FAIL, as at the end of work order 5. The reasons
for the seven that are not PASS are the final package's, unchanged
(`audit/reasons.json`).

## Regression

The regression of record is 8392b3b's, the run's code (tree 6a10f920, CPython
3.8.10, gate 20261127-roimpl-886): 34 failed and 1,946 passed, in 1,039.77 s.
The 34 failures are the known ones, listed by name in `known-failures-34.txt`.

## How it was produced

```
python verification/scan/package.py --scan <scans>/drv-20261204T042145Z-end \
    --objective obj-o18r-20261204013615 --repo C:/Users/dimas/swarm-coordinator \
    --out .verification/o18-retry-publication \
    --regression-log regression-series-8392b3b.log=<log> \
    --regression-gate <gate 20261127-roimpl-886> \
    --known-failures .verification/o18-proof/known-failures-34.txt
python verification/scan/audit.py --scan <scans>/drv-20261204T042145Z-end \
    --out .verification/o18-retry-publication/audit \
    --reasons .verification/final-proof/audit/reasons.json
python verification/scan/validate.py --package .verification/o18-retry-publication \
    --scan <scans>/drv-20261204T042145Z-end --repo C:/Users/dimas/swarm-coordinator
```

The gates:
- the check: -902;
- the terminal reads: -903, -906 and -908;
- the launch: -904;
- the waits: -905 and -909;
- the repository after: -907;
- the console: -910;
- the package, the audit and the copies: -911;
- the validation: -912.

The validation and seal ran after this README was written, so the manifest
covers it.

Checked from Git:

```
git archive <commit> .verification | tar -x -C <tmp>
python verification/scan/validate.py --check-sealed <tmp>/.verification/o18-retry-publication
```
