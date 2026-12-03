# The O19 candidate, published on the owner's word

The O19 proof (`.verification/o19-proof`) left `write_pub_boundary` of
`obj-o19-20261203043208` VERIFIED and waiting for a publication permit (O19).
Its run stayed ACTIVE through two restarts. Until now, the resume half of
D-TF-92 (PUBLICATION_WAIT_RESUME) was proven only by
`test_publication_wait.py::PublicationWaitRunTests::test_a_permit_publishes_the_same_candidate_and_the_review_proceeds`.

On 2026-12-03 the user said "Yes, publish it", twice. The second time came
after they were shown:
- the commit and its one file, with the full text;
- the target: `refs/heads/main` of `C:\Users\dimas\swarm-coordinator`, local
  only;
- the side effect on a checked-out working tree.

This package is that publication, in production.

`verification/scan/package.py` at 9a1076e wrote the JSON documents, and
`validate.py` at the same commit validated and sealed them. 9a1076e's `src`,
`tests` and `verification` trees are 4ad7b0d's. The `.txt` files are byte
copies of the records they are named for. The console is the exception: it is
the terminal's buffer, saved as UTF-8.

## The launch

The launcher is `launcher-publish_o19_proof.py.txt` (sha256 `3b3b59c7…f097`).
It carries the word the one way the runtime provides:
`engineer --authorize-publication` on a resume (`cli._grant_permits`). That
grants one use to each VERIFIED sequence of the active objectives that has no
permit.

Its guards make that exactly one sequence. It refuses unless:
- the O19 objective is the ledger's only active one;
- `sq_d6fd966006ccd72c85efc90f8a72231d` is VERIFIED;
- `permit_state` has no row;
- `refs/heads/main` is 202d25f, the candidate's expected old value;
- the candidate is commit 3257db58 (tree f84eb90c on 202d25f);
- no working tree has `main` checked out.

At the check, the live root was on `refs/heads/autobot/research-org-b15-b22`
with no tracked change (`git-before.txt`, gate 20261127-roimpl-683). The
ledger's other VERIFIED sequence, `sq_36d3f632…`, is the O18 resume's retired
unit, whose objective is COMPLETE. It was out of scope and received nothing.

The check passed (`launcher-check.txt`, gate -684), with the run worktree moved
to 9a1076e (`run-worktree-checkout.txt`). The launcher was typed into the
user's CODEAPI terminal `Driver` at 06:34:21Z (gate -685). Its record,
`publish-record.txt`, carries the user's words as `operator_word`. The launch
is `ln_d662bb98…`.

## What happened

Times are the records' (2026-12-03). Console line numbers refer to
`driver-console-publish.txt`.
- **06:34:22Z:** the first round found the same waiting state and was stable
  after 2 steps.
- **06:34:22.586Z: the permit was granted**, one use, for
  `sq_d6fd966006ccd72c85efc90f8a72231d` alone ("permit granted", line 1592).
- **06:34:22.626Z: the same verified candidate was published.**
  - Effect intent `in_67182aebab3c19455d6e8844aa670721` names the attempt
    that verified, `at_3c8566bc…`. It is still the sequence's only attempt,
    so no replacement attempt was made.
  - The intent moves `refs/heads/main` from
    `202d25f9001335cfff369758cc86879fa18d9c80` to
    `3257db58c966419a7d2fe0ed62544102e3a02557`, and its outcome is HAPPENED.
    The CAS is `git update-ref` in `C:\Users\dimas\swarm-coordinator`.
  - The permit's one use is consumed.
  - In the repository (`git-after.txt`, gate -688): `main` is 3257db58, its
    reflog shows the move at 06:34:22Z, and the live root's checkout is
    untouched (still `autobot/research-org-b15-b22`, no tracked change).
- **06:34:28Z: the unit completed.** The sequence was accepted, released and
  completed ("finalized 1; accepted 1; completed 1", line 1613). O19 ceased:
  - the wait's interval runs from 04:40:43.388Z to 06:34:22.586Z, ended by
    PERMIT;
  - `publication_wait.json` lists nothing waiting at the boundary.
- **06:34:40Z:** the review's dependency was released. Its sequence
  `sq_f76143311e6a…` was staffed from the ESTABLISHED reviewer seat
  (luna-reviewer, line 1625).
- **The review** (`review_pub_boundary-result.txt`, attempt `at_438111d3…`)
  ran six checks, all PASS:
  - the file exists at its path;
  - its heading;
  - 18 prose lines;
  - the three required points;
  - the commit changes nothing else;
  - plain formatting.

  It judged EXAMINED / ACCEPT, with no findings.
  - It notes that its lent terminal showed no shell markers for three
    minutes. It looked for a replacement, found none, and ran its read-only
    checks in its own gated shell.
  - Every session check that applies to it reads PASS. Against the previous
    generation, each of its counts rose by one PASS and no FAIL or OPEN
    count changed.
- **06:54:47Z:** VERIFIED, then accepted, released and completed. The
  assignment settled VERIFIED_ACCEPTED (QUALIFYING).
- **06:55:01Z: the Delegator decided COMPLETE_RUN** (line 1667).
  - The run is COMPLETED and the objective COMPLETE (`completed_utc`
    06:54:51.175Z, the step's stamp).
  - Fulfillment is FULFILLED, with nothing retired (`fulfillment_status.json`,
    agreeing with the runtime's record `outcome:run_bec990b6…`).
- **The Taskforce's stewardship** retained the builder's specialist
  (opus-counsel) for a documentation/builder seat (RETAIN_SPECIALIST, line
  1691). It was charged to the objective's one retention decision.
- The launch was stable after 87 steps (80 waits), with no objective active.

## The generation

The launch's end scan, `drv-20261203T065518Z-end`
(`gen:sha256:1d74186d811f17cb58bf3c43aba18954740aa68176d47d73deeb99332cf12e1f`),
was made by 9a1076e (`scan-summary-drv-20261203T065518Z-end.txt`):
- lease-absent freeze, journal head 10547, pair guard STABLE;
- CONTINUITY, JOURNAL_CHAIN, ORPHAN_SEQUENCE and SNAPSHOT_FREEZE PASS;
- 0 integrity failures;
- 90 of 90 planted faults caught, over 52 check kinds;
- every requirement row's mechanism PASS;
- the ledger: 12 objectives, 100 sequences, 92 sessions.

The readings:
- **PUBLICATION_WAIT_RESUME: 1 PASS (this unit), 1 NOT_APPLICABLE** (the O18
  resume's retired unit, which never had a permit). All five
  PUBLICATION_WAIT readings of `publication_wait.json` are PASS for this
  unit.
- **D-TF-92: mechanism, fix and proof PASS.** Its row was written before any
  permit, so its production list holds the four other checks (before FAIL,
  after PASS). The RESUME reading is in this generation and this package.
- **D-TF-93:** ENVIRONMENT_DIAGNOSIS after PASS (9 before / 4 after).
- **D-TF-91:** END_STATE_CONVERGED after PASS (3).
- **D-TF-80:** LAUNCH_IDENTITY after PASS (11).

## Regression

The regression of record is 4ad7b0d's (tree ba33f786, CPython 3.8.10, gate
20261127-roimpl-656): 34 failed (`known-failures-34.txt` by name) and 1,787
passed, in 912.63 s. 9a1076e adds only `.verification`.

## How it was produced

```
python verification/scan/package.py --scan <scans>/drv-20261203T065518Z-end \
    --objective obj-o19-20261203043208 --repo C:/Users/dimas/swarm-coordinator \
    --out .verification/o19-publication \
    --regression-log regression-series-4ad7b0d.log=<log> \
    --regression-gate <gate 20261127-roimpl-656> \
    --known-failures .verification/o18-proof/known-failures-34.txt
python verification/scan/validate.py --package .verification/o19-publication \
    --scan <scans>/drv-20261203T065518Z-end --repo C:/Users/dimas/swarm-coordinator
```

The gates:
- the repository's state before: -683;
- the worktree and check: -684;
- the launch: -685;
- the terminal reads: -686 and -689;
- the waits: -687 and -690;
- the repository after: -688;
- the console: -691;
- the package: -692;
- the copies: -693.

The validation and seal ran after this README was written, so the manifest
covers it.

Checked from Git:

```
git archive <commit> .verification | tar -x -C <tmp>
python verification/scan/validate.py --check-sealed <tmp>/.verification/o19-publication
```
