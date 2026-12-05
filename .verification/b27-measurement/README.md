# B27 measured, and PROP-35's disposition

Phases 13 to 15 of the work order of 2026-12-01 (the second). B27 was the
first production run on the Luna route's own text (D-TF-77). This folder
measures what that text left of the gate-refusal cost, against the B26 run
as the control, and records what the measurement decides for PROP-35
(support units).

The four other documents here were written by `verification/scan/measure.py`
at 8bef2ef (gate 20261127-roimpl-448). None was written by hand:

| Document | Run | Scan, generation |
|---|---|---|
| `b27-split.json`, `b27-split.txt` | B27: objective `obj-eng-20261201142250`, launched 14:22:51Z on 3489e0a with the route text `sha256:9e26f91f…` (14,820 characters) | `drv-20261201T163028Z-end`, `gen:sha256:9793c26e857ae7a4e03543752182b11a229652622fd55e7ebbb56c2d3a1803b6` |
| `b26-split.json`, `b26-split.txt` | B26, the control: objective `obj-eng-20261130080220`, no route text | `b26-prod-3`, `gen:sha256:4d5525e2b306723f564d7ad9deb5c3a5cb06379dff7da0a94296687402876937` |

```
python verification/scan/measure.py --scan <scans>/drv-20261201T163028Z-end \
    --objective obj-eng-20261201142250 --out b27-split.json
python verification/scan/measure.py --scan <scans>/b26-prod-3 \
    --objective obj-eng-20261130080220 --out b26-split.json
```

The tool reads a scan's facts and verdicts, the content store and the
gate's own decision files, and nothing else. A refused command leaves no
call in a transcript, so every command's verdict and time come from the
gate's decision file for it.

## Each Luna session of B27

All four sessions are the same in three ways:
- **Route text.** Each was configured and assigned the same text,
  `sha256:9e26f91f…` with 14,820 characters. Each transcript holds it as
  the developer message at line 3: 14,908 characters, once the two
  directories are filled in.
- **Verdicts.** ROUTE_INSTRUCTIONS and ROUTE_IDENTITY are PASS for all
  four.
- **Terminal.** Each was lent a terminal and used it.

| Unit (attempt) | First governed / first admitted command | Refusals before first admitted / in all | Minutes in refused cycles | Terminals made, claim | Duration |
|---|---|---|---|---|---|
| search_surfaces (`at_6ae12ada9d90`) | 1.46 / 1.46 min | 0 / 2 | 1.60 | 2 made after 109 calls on the lent one; MISMATCH | 106.69 min |
| currency_and_runtime (`at_525560103458`) | 1.50 / 1.50 min | 0 / 0 | 0 | none made, 79 calls; MATCH | 65.80 min |
| digest_traversal (`at_6a28f9667e6e`) | 1.43 / 1.43 min | 0 / 0 | 0 | 1 made after 5 calls on the lent one; MISMATCH | 114.00 min |
| record_and_trace (`at_566116a6ed07`) | 1.52 / 2.56 min | 2 / 2 | 1.04 | none made, 96 calls; MATCH | 87.42 min |

**Totals.** 504 governed commands, 500 admitted, 4 refused. B26's nine
sessions without the text had 2,274 commands and 1,313 refused.

## The time split

Each session's time from its creation to its last instant is split into
five parts that add up to it:
- **provider_runtime:** up to the first governed command;
- **gate_learning:** from there to the first admitted command;
- **refusal:** from each later refused command to the next decision;
- **terminal_replacement:** each gap between two decisions in which the
  session made a terminal of its own;
- **useful_execution:** the rest.

| Part | B27, 4 sessions | Share | B26, 9 sessions | Share |
|---|---|---|---|---|
| provider_runtime | 5.91 min | 1.6% | 4.94 min | 0.4% |
| gate_learning | 1.04 min | 0.3% | 16.70 min | 1.4% |
| refusal | 1.60 min | 0.4% | 431.95 min | 35.8% |
| terminal_replacement | 2.11 min | 0.6% | 2.96 min | 0.2% |
| useful_execution | 363.24 min | 97.1% | 750.05 min | 62.2% |
| all | 373.91 min | | 1,206.57 min | |

Around the sessions of B27:
- **Planning: 12.0 min.** The objective was created at 14:22:50.974Z, and
  the first unit was ready at 14:34:50.908Z. In between, the Engineer
  assessed the work and the Delegator planned it, before any contract
  was frozen.
- **Staffing wait: 0.14 to 0.45 min per unit.** This runs from a unit
  being ready (its contract frozen, and every unit it takes a result from
  accepted) to its session's creation.
- **Verification and collection: 0.08 to 0.27 min.** This runs from a
  session's last instant to its unit's acceptance.
- **Span: 127.62 min.**

In B26, two waits for verification and collection lasted 248.22 and
281.22 min. These were when no driver ran: the launch's halt (09:39Z to
13:47Z, the interpreter mismatch) and its wall bound (18:47Z to the resume
at 23:44Z). They are not the route's behavior.

**How B27 ended.** Its synthesis (`opus-4-6-1m`) was ready at
16:29:18.169Z and staffed 0.23 min later. After 0.75 min it failed at the
provider, with exit code 1: "You've hit your 5-hour limit · resets
12:20pm (America/New_York) · out of usage credits" (ATTEMPT_FAILED). The
unit was then retired at 16:30:27.889Z, because its next attempt needed a
repair word. The objective closed with it. Its four investigations were
accepted.

## PROP-35: not activated

**The condition.** In the frozen design, revision 3 (§20, §22 step 2,
B31), PROP-35 is "deferred until a production run on the route text has
measured what latency and gate-refusal cost remains. It is to be
justified by that residual need, not by the behavior before the route
text." OPEN-29 and OPEN-30 wait with it. Support applies only to a unit
that is SLOW, or that blocks the critical path at a DEADLINE mark (§6,
§7).

**The thresholds.** These are DEC-44 (OPEN-31): `slow_factor` 2.0, a
floor of 90 minutes, and DEADLINE marks at 50% and 75% of the launch's
wall bound.

**What remains of the cost.** In B27, gate refusal and gate learning
together took 2.64 min of 373.91 (0.7%). Terminal replacement took 2.11
min more (0.6%). In B26 the same two parts took 448.65 of 1,206.57 min
(37.2%). The route text removed almost all of that cost, and with it the
measured case for support units.

**SLOW: no unit.** This uses the runtime's own rule (`mail.pace_signals`):
a unit runs from selection to settlement, and its peers are units with the
same capability and role. All four investigations were selected at
14:34:51.545Z. They settled at:
- 66.34 min: currency_and_runtime, accepted 15:41:11.905Z;
- 88.05 min: record_and_trace, 16:02:54.594Z;
- 107.06 min: search_surfaces, 16:21:55.003Z;
- 114.44 min: digest_traversal, 16:29:18.169Z.

The mark for the units still running was:
1. 90 min (the floor) while no peer had settled;
2. then 132.68 min (twice 66.34);
3. then 154.39 min (twice the median 77.20);
4. then 176.10 min (twice the median 88.05).

No unit reached its mark.

**DEADLINE: no mark.** The wall bound was 18,000 s from 14:22:51.457Z, so
the 50% mark fell at 16:52:51Z. The run closed at 16:30:27.889Z, 42.5% of
the way through.

**The critical path.** It ran through planning (12.0 min), then
digest_traversal (114.44 min), then the synthesis. digest_traversal's
session spent 111.87 of its 114.00 min on useful execution (98.1%): what
remained was the work itself. Sizing that is PROP-36's declared parts at
planning (DEC-46), not support. What stopped the run was the Opus route's
usage limit, and a support unit on the same route would have met the
same limit.

**Disposition.** PROP-35 is not activated, and the support machinery
stays dormant:
- No `SUPPORT_UNIT` decision exists.
- No decision mints a HAND_OFF. `SEND_MESSAGE` takes NOTICE, QUESTION or
  ANSWER only (`src/intelligence/orchestrator.py:402`). HAND_OFF stays a
  kind reserved in the router's table (`src/intelligence/mail.py:273`).
- The PACE and DEADLINE signals (DEC-44) are built, and they only inform
  the Delegator.
- OPEN-29 and OPEN-30 stay deferred with PROP-35.
- Phase 15 (support units) therefore does not apply.

**What would reopen it.** A production run on the route text in which a
unit is SLOW, or blocks the critical path at a DEADLINE mark, and in
which this tool's split shows refusal, gate learning or terminal
replacement as a material share of that unit's time.
