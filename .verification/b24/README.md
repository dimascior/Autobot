# B24 evidence: the lent terminal's exact path, staged inputs in parts

Collected for the B24 commit, at the operator's word ("WE CAN BUILD NOW",
then "Commit both", 2026-11-29). The defects B24 fixes were found by B23's
proof package (`.verification/b23`): its `terminal_lease_chain.json`
shows synthesis 4 and reviews 2, 4 and 5 probing `.autobot/TERMINAL.md`,
and its `revision_chain.json` shows synthesis 5 and 6 seeing 13 of 178 and
21 of 396 lines of their previous result.

| File | What it is |
|---|---|
| `regression-roimpl-216.log` | The full `tests/autobot` regression of bae8067's tree, extracted from git, with only B24's eight files copied in (gate 20261127-roimpl-216): 31 failed, exactly `.verification/stewardship-trigger/known-failures-31.txt`, and 1462 passed. It ran in the background, so this is its only copy. |
| `regression-roimpl-212-working-tree.log` | The same suite on the working tree (gate roimpl-212). That tree also held six dashboard files changed by someone else and left uncommitted (gate roimpl-215 lists them). There were 34 failures: the 31 known; `test_taskforce_orchestration`'s no-inputs test, updated for D-TF-71 and passing at roimpl-213; and two dashboard tests that pass on bae8067's own tree (roimpl-214). |

Other gates: roimpl-211, the focused suites with B24's tests, 180 passed;
roimpl-217, the copies here.

Not yet here: B24 in production. No unit has run on B24's code. The next
pilot shows whether a governed session finds its lent terminal at
`.autobot/inputs/TERMINAL.md` and reads a long input whole through its
parts, and `verification/b23_verify.py`'s three revision questions can
check it.
