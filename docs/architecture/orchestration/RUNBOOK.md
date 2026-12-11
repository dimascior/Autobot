# Operator Runbook: `autobot engineer`

## 1. Purpose and scope

This runbook is for the operator who runs the `engineer` command. It also covers the three reporting commands that go with it: `objectives`, `status` and `taskforce`. It also covers the monitoring tools (`--trace`, the session monitor, and the dashboard).

For the problems that led to the current operational shape, the decisions made, and the full change log, see [ENGINEERING_LOG_20261124.md](ENGINEERING_LOG_20261124.md).

Everything here was checked against the source:

- `src/intelligence/cli.py`
- `src/intelligence/driver.py`
- `src/intelligence/taskforce.py`
- the retry rule in `src/autobot/sequencer.py`
- `signal_resume` in `src/intelligence/runtime.py`

Line references are given as `file:line`. Some things could not be confirmed from source. They are listed in [Not yet verified](#8-not-yet-verified) and should not be relied on.

The commands `run`, `seed`, `bootstrap` and `query` are out of scope.

### Global option placement

`--root` is defined on the top-level parser only (`cli.py:983-984`), so it must come **before** the subcommand:

```
autobot --root <dir> engineer ...    # correct
autobot engineer --root <dir> ...    # argparse error, exit 2
```

### Configuration prerequisite

The reporting commands (`status`, `objectives`, `taskforce`) find the data directory by reading `config.toml` (`cli.py:120-151`). This needs `tomllib` (Python 3.11 or later) or the `tomli` package. If neither is available, the config is **silently treated as empty**. The commands then read `autobot.db` and `intelligence.db` from the project root, not from the configured `data_dir`. They may then show an empty or wrong state, or report "no authority database", without any warning.

---

## 2. Commands

| Command | Takes driver lease | Writes state | Purpose |
|---|---|---|---|
| `engineer` | yes | yes | Bootstraps the runtime, either adds a new objective or resumes, and drives the loop to a stable quiet state. Then reports. |
| `objectives` | no | schema migration; also with `--close` | Lists all objectives, and can close one. |
| `status` | no | schema migration only | Snapshot of active work. Safe to run while a driver is running. |
| `taskforce` | no | schema migration only | Report on the engineering organisation. |

**The reporting commands are not strictly read-only.** Every open of the plan store sets WAL mode and runs the schema migration inside a `BEGIN IMMEDIATE` transaction (`planstore.py:504-512`, `planstore.py:523-526`, `planstore.py:534-535`). Each reporting command therefore takes a brief write lock. If `intelligence.db` is missing, opening it creates an empty one (`planstore.py:506`), and the command reports no active objectives instead of failing.

### 2.1 `engineer` (`cli.py:641-786`)

The command runs these steps in order:

1. It bootstraps the runtime with `--evidence-profile` (`cli.py:655-656`).
2. If `--objective` is non-empty, it adds a new objective. Otherwise it resumes (see [§3](#3-default-behaviour-when---objective-is-omitted-resume)).
3. It calls `rt.run(policy)` until the loop reaches a stable quiet state or times out.
4. If `--authorize-publication` names sequences, one OperatorPublicationAuthorization with the operator's `--operator-word` is recorded before the first step, with one entry (one use) for each named verified sequence. The run then goes on as usual and nothing else is authorized. If `--decline-publication` names sequences instead, the operator's refusal is recorded before the first step, once for each named sequence's verified attempt, with the `--operator-word` and any `--decline-reason` (see [How a publication is declined](#how-a-publication-is-declined)). One run either authorizes or declines, never both.
5. It prints:
   - objectives that are still active;
   - proposals waiting on your authority;
   - attempts still in flight;
   - project lines, including the provider's error text for each workstream (`cli.py:232-238`);
   - the Taskforce summary.
6. If `--report` is set, it writes a JSON report.

**Scope of a run.** The loop always runs over **all** active objectives, including ones from earlier runs. This holds even when you pass a new `--objective` (`cli.py:702`).

The project lines and the `--report` payload use the list of active objectives taken **before** the run. An objective that completed during the run still appears in them (`cli.py:753-755`, `cli.py:766-768`).

#### `engineer` flags

| Flag | Type | Default | Behaviour |
|---|---|---|---|
| `--objective TEXT` | str | none | Text of a new objective. If it is absent or an empty string, the command **resumes** and does not report an error (`cli.py:662`). |
| `--objective-id ID` | str | none | **Fresh run:** the id of the new objective. If omitted, the id is `obj-eng-<YYYYmmddHHMMSS>`, which has one-second resolution (`cli.py:663-664`). **Resume:** selects which active objective the budget flags apply to (`cli.py:683-688`). It does **not** narrow the run. If you give it without any budget flag on a resume, it is silently ignored. |
| `--constraint TEXT` | str, repeatable | none | Passed to `add_objective` on a fresh run only (`cli.py:671`). It is **silently ignored on a resume**. |
| `--evidence-profile` | `READ_ONLY_REPORT` \| `READ_ONLY_GOVERNED` \| `RESEARCH_GOVERNED` \| `SOURCE_MODIFYING_GOVERNED` \| `BY_CLASS` | `BY_CLASS` | Passed to `bootstrap` on **every** invocation, resumes included (`cli.py:655-656`). A resume can therefore run with a different profile from the original run. The `run` command defaults to `READ_ONLY_GOVERNED` (2026-11-27; it was `READ_ONLY_REPORT`): read-only work runs commands, so it is governed. Under `BY_CLASS`, READ_ONLY work is `READ_ONLY_GOVERNED`, and READ_ONLY RESEARCH work is `RESEARCH_GOVERNED` (its session transcript too). |
| `--max-contracts N` | int | not set | Budget key. See [Budget flags](#budget-flags). |
| `--max-attempts N` | int | not set | Budget key. Every attempt, including a retry, spends this budget (`taskforce.py:423-429`). |
| `--max-outside-specialists N` | int | not set | Budget key. |
| `--max-repairs N` | int | not set | Budget key. |
| `--max-retention-decisions N` | int | not set | Budget key. |
| `--report PATH` | path | none | Writes the closing state as JSON (`cli.py:762-783`). See [Report file](#report-file). |
| `--max-wall-seconds S` | float | `3600.0` | Wall-clock bound for **each** `rt.run` call, and it is checked only while waiting (`cli.py:966-968`). See [§5.3](#53-wall-clock-timeout---max-wall-seconds). |
| `--poll-seconds S` | float | `2.0` | Interval between polls while waiting on in-flight work (`cli.py:969-971`). |
| `--authorize-publication` | sequence ids (one or more) | none | Names the VERIFIED sequences the operator's word is for. Each is resolved to its verified attempt, candidate commit and tree, repository, target and expected old value. One entry (one use) is recorded for each. A sequence that is not VERIFIED, was replaced or retired, or already has a permit is refused. No other sequence is reached. |
| `--operator-word` | TEXT | none | The operator's words, required with `--authorize-publication` or `--decline-publication` and recorded with the authorization or the refusal. A restart never repeats them. |
| `--decline-publication` | sequence ids (one or more) | none | Names the VERIFIED sequences whose candidates the operator refuses to publish. Each is resolved to its verified attempt and the commit, tree, target and expected old value it proposes, and one refusal is recorded for that attempt. A sequence that is not VERIFIED, was replaced or retired, has a permit or a publication begun, or was declined already is refused. It cannot be given with `--authorize-publication`: one run either authorizes or declines. |
| `--decline-reason` | TEXT | none | What the declined candidate must change, recorded with the operator's words. It is refused without `--decline-publication`. |

#### Budget flags

- If you leave a budget flag out, its key is left out of the budget. The CLI never fills in a default, so the effective value comes from the plan store's defaults (`planstore.py:35-41`):

  | Key | Default |
  |---|---|
  | `max_contracts` | 12 |
  | `max_attempts` | 24 |
  | `max_outside_specialists` | 6 |
  | `max_repairs` | 6 |
  | `max_retention_decisions` | 12 |

- Zero is accepted. Negative values are **rejected** by `PlanStore.set_budget` with `ValueError` (`planstore.py:585-591`):
  - On a fresh run, the ACTIVE objective is created first (`add_objective` commits), and then the uncaught `ValueError` produces a traceback and exit 1. The objective is **left ACTIVE**.
  - On a resume, the same value gives `cannot change the budget` and exit 1 (`runtime.py:644-650`).
- On a fresh run, the budget keys go to `add_objective(budget=...)` (`cli.py:665-671`).
- On a resume, they go to `rt.set_objective_budget(objective_id, budget)` (`cli.py:677-696`). This **merges**: the keys you give replace the current limits, and the others keep their current values (`runtime.py:644-646`). See [§3](#3-default-behaviour-when---objective-is-omitted-resume).

#### How a publication is authorized

- The flag grants no permit itself.
- The authority plane derives each permit from the authorization when the Taskforce asks for one.
- A permit names the authority object it came from.
- The standing allowance of `[deployment] self_update` is the other source, for the standing objective's work only.
- The compare-and-swap publishes nothing if main moved.
- If main moves on past a candidate's base while it waits for authority, no permit can publish it any more. The Taskforce records the move once, and the unit becomes O20, "publication refused" (`outcomes.py:762`): the Orchestrator retries it from main as it is now (while its retry policy allows), revises it or retires it. A target moved to a commit that does not descend from the base is not recorded, and the candidate keeps waiting.
- A restarted driver never repeats the operator's word.

#### How a publication is declined

- The refusal is recorded in the plan before the run's first step: one record for each named sequence's verified attempt, with the operator's words, the reason, and the candidate commit, tree, target and expected old value (`cli.py:813-918`).
- The Taskforce asks no permit for a declined candidate, so it is never published. A later `--authorize-publication` naming it is refused.
- Its unit stops with outcome O21, "declined by the operator" (`outcomes.py:864-890`). The Orchestrator may revise it (`REVISE_UNIT`) or retire it (`RETIRE_UNIT`). It may not retry it, because the same instruction could make the same change again.
- A revision's instruction carries every refusal of the unit, under "What the operator declined", after the Orchestrator's own words (`outcomes.py:893-933`). The revised change is built as a new sequence and waits for its own publication authority.
- Naming the same sequence again is refused as declined already.

#### Report file

The report file:

- is written after a run completes normally, both on exit 0 and on exit 2;
- is **not** written on any exit-1 early return;
- silently **overwrites** an existing file;
- requires the parent directory to exist already.

If the path cannot be opened, the error is raised **after** the whole run, as a traceback.

The payload contains:

- the objectives that were active at the start;
- the projects;
- the Taskforce report;
- a run summary: `stable`, `timed_out`, `steps`, `waits`, `active_objectives` and `in_flight`.

#### Output streams

- Errors go to **stderr**.
- `TIMED OUT`, "waiting on your authority" and "attempts still in flight" go to **stdout**. These sections come from the **last** run result only.

### 2.2 `objectives` (`cli.py:789-840`)

The command lists every objective with its status, id, author and timestamps. Objective text is cut at 160 characters.

**`--close ID`** tries to close the objective before printing the listing. It checks these conditions in order:

1. The objective exists. If not, the command exits 1.
2. No driver lease is live. If one is, the command exits 1. The test compares timestamps as strings, and it is **not atomic** with the close.
3. No unfinished sequenced task exists. If one does, the command exits 1. Only tasks that already have a `sequence_id` are checked, so **planned work without a sequence does not block closing**.
4. The objective's status is checked. If the objective is already non-ACTIVE, the command prints `already <STATUS>` and exits 0.

The listing is printed only when the close succeeds or the objective is already non-ACTIVE (`cli.py:827-836`). The refusal paths in steps 1-3 exit 1 before the listing (`cli.py:803-805`, `cli.py:811-813`, `cli.py:819-821`).

`objectives --close` **writes** to the plan store.

### 2.3 `status` (`cli.py:392-432`)

`status` changes no work state, though opening the plan store takes a brief schema-migration write lock (see [§2](#2-commands)). It does not take the lease, so it is safe to run beside a running driver. It prints:

- active objectives;
- sequences that are not in a terminal state. COMPLETED, ABANDONED and REJECTED sequences are hidden, and only COMPLETED ones are counted;
- **ACTIVE** projects only, with their workstreams, failed attempts and teams. Project titles are cut at 100 characters and provider errors at 160;
- the Taskforce summary.

The help text does not mention projects, but `status` prints them.

### 2.4 `taskforce` (`cli.py:843-906`)

`taskforce` prints:

- the Taskforce summary;
- all members, of every status;
- outside specialists;
- why each retained seat is held;
- the assignment history;
- **all** projects and their teams. `status`, by contrast, shows only ACTIVE projects.

The headline "members" count includes ACTIVE members only, while the `members:` list shows every status. Output is not truncated, so it can be long.

With `--json`, the command prints only the raw `taskforce_report`, without project data.

### 2.5 `preflight`

Run `autobot preflight` before dispatching engineering work, especially after changing routing or provider configuration. Without `--probe`, it resolves the configured routing policy, Engineer model, specialist routes and AutoSwarm-reported provider availability; this report does not make a model call (`cli.py:318-389`, `preflight.py:1-26, 62`, `runtime.py:714-732`).

Use `--probe` when you need to check real session launches and responses. It runs only if the initial report has no problems, launches real sessions and asks the Engineer model a question. With a routing policy, it probes the default route with a specialist and independent reviewer, plus the escalation route when configured; utility is resolved but not probed. Without a routing policy, it probes distinct specialist provider/model/effort combinations. Probe sessions use isolated worktrees and a `READ_ONLY` task, check the returned answer, and check that the specialist and reviewer use distinct sessions (`cli.py:993-1004`, `preflight.py:11-20, 130, 240`, `runtime.py:733-758`).

Preflight creates no objective, contract or attempt, and its output is not accepted work state. `--timeout` defaults to 900 seconds for probe sessions; `--report PATH` writes the report as JSON. Exit **1** means bootstrap raised `ConfigError` or the report has problems; exit **0** means `report["ok"]` is true (`cli.py:323-326, 386-389`, `preflight.py:25-26`, `runtime.py:757-758`).

---

## 3. Default behaviour when `--objective` is omitted (resume)

`engineer` resumes when `--objective` is absent or empty (`cli.py:673-706`). It runs these steps in order:

1. **Budget change (optional).** This step happens only if at least one budget flag is given.
   - `--objective-id` is required. Without it, the command prints an error and **exits 1** (`cli.py:683-686`).
   - The command calls `set_objective_budget(objective_id, budget)`. A `ConfigError` from this call **exits 1** (`cli.py:687-692`).
   - On success it prints `budget set for <id>: k=v, ...` (`cli.py:693-696`).
2. **`signal_resume`** is always called. It emits `operator_resumed` for **every** active objective, which makes the Engineer reason again (`runtime.py:657-674`). If it returns anything, the command prints `resuming: ...` (`cli.py:699-701`).
3. **Run scope.** The loop runs over **all** active objectives, not just the one named by `--objective-id` (`cli.py:702`).
4. **No active objective.** The command prints to stderr and **exits 1** (`cli.py:703-706`). By this point the budget change and `signal_resume` have **already been applied**.

On a resume, `--constraint` is ignored. `--evidence-profile` still applies, with a default of `BY_CLASS`.

A fresh run (with `--objective`) sends the budget and constraints to `add_objective` and does **not** call `signal_resume` (`cli.py:662-672`).

---

## 4. Exit codes

### `engineer`

| Code | Meaning | Source |
|---|---|---|
| `0` | The last run was stable **and** no objective remains active. | `cli.py:784` |
| `1` | Bootstrap raised `ConfigError`. | `cli.py:657-659` |
| `1` | Budget flags were given on a resume without `--objective-id`. | `cli.py:683-686` |
| `1` | `set_objective_budget` raised `ConfigError`. | `cli.py:689-692` |
| `1` | Resume found no active objective. | `cli.py:703-706` |
| `1` | Building the engineer policy raised `ConfigError`. | `cli.py:709-711` |
| `1` (traceback) | Any other uncaught exception. Examples: an unwritable `--report` path, or the runaway guard's `RuntimeError` (more than 512 active steps, `driver.py:210-213`). A transport launch error (a non-zero exit from `autoswarm run`) escapes as an uncaught `RuntimeError` (traceback, exit 1) and leaves the attempt DISPATCHED; neither `launch_manifest`, `launch_with_manifest` nor `_drive` catches it. Provider-reported outcomes (session failures after a successful launch) are recorded as failed attempts (`taskforce.py:998-1000`). | `autoswarm_transport.py:106-108` |
| `2` | The run **timed out**, **or** it was stable but objectives are **still active**. | `cli.py:784` |
| `2` | An argparse usage error, such as `--root` placed after the subcommand. | argparse |
| platform-dependent | Interrupted (Ctrl-C). A `KeyboardInterrupt` at any point during the command is not caught: `cmd_engineer` has only `try`/`finally` and `main()` has no handler. The process exits immediately; on POSIX the exit code is typically 130. | `cli.py:660-786`, `cli.py:1098-1099` |

These are the cases established from source; the table is not claimed to be exhaustive.

> **Exit 2 is ambiguous.** It covers a timeout, parked work after a stable run, and a usage error. The code does not separate these cases. To tell them apart:
>
> - Look for `TIMED OUT` on stdout.
> - Look for the "waiting on your authority" and "attempts still in flight" sections.
> - Read `stable` and `timed_out` in `--report`.

### Other commands

| Command | Exit 1 when | Otherwise |
|---|---|---|
| `objectives` | The database is missing, the id is unknown, a lease is live, or unfinished sequenced tasks exist. | 0 |
| `status` | The authority database is missing. | 0, whatever the state of the work |
| `taskforce` | The authority database is missing. | 0 |
| *(no subcommand)* | The program prints help and exits 1 (`cli.py:1080-1082`). | – |

---

## 5. Runtime concepts

### 5.1 Stable quiet state

A step is **quiet** when both of these hold (`driver.py:46-54`, `driver.py:140`):

- the Engineer opened no planning cycle (`cycle_id` is None);
- the Taskforce sweep reported no activity: nothing was allocated, adopted, collected, verified, supervised or settled, and no authority-arc list has entries.

A run is **stable** after `quiet_steps` (default **2**) quiet steps **in a row** with nothing in flight (`driver.py:215-227`).

A wait step resets the quiet counter (`driver.py:216`). The run therefore always takes at least two more steps after the last attempt lands.

**Stable does not mean finished.** The loop also reaches a stable state while work is parked, for example:

- verified SOURCE_MODIFYING work that has no publication permit. An operator authorization naming the sequence, or the standing allowance for the standing objective's work, releases it. An operator's refusal (`--decline-publication`) sends it back instead: it is never published, and its unit waits for the Orchestrator to revise or retire it (O21).
- work that needs human attestation (HUMAN_ATTESTED verification);
- `staffing_unavailable`, `budget_exhausted` or `retry_exhausted`;
- a FINISHED attempt with no candidate tree (`BLOCKED_NO_CANDIDATE_TREE`).

Only the exit code tells finished work apart from parked work: 0 means finished, 2 means parked.

**Runaway guard.** More than `max_active_steps` (**512**) steps that did something raise `RuntimeError` (`driver.py:210-213`). `engineer` does not catch it, so the command exits with a traceback.

### 5.2 In flight

An attempt is **in flight** if it is in one of these states (`taskforce.py:230-236`):

- `DISPATCHED`;
- `RUNNING`;
- `CANDIDATE_FROZEN`, but only while its sequence is also `CANDIDATE_FROZEN`. This means the evidence window is still incomplete (`taskforce.py:1116-1125`).

`DECLARED` and `RESERVED` attempts are **not** in flight.

While anything is in flight, quiet steps become **wait** steps. The driver polls every `--poll-seconds` and checks the wall clock.

The operator sees only bare attempt ids, in the line `attempts still in flight: …` (`cli.py:749-750`) and in the report's `in_flight` list (`driver.py:149`). The workstream and state are not shown.

> **A hung provider session never times out by itself.** The loop leaves a `RUNNING` attempt alone while it has no provider result (`taskforce.py:979-984`). The staleness rule `mark_member_stale` (`sequencer.py:3954`) exists, but nothing in `src` calls it. A hung session keeps every run waiting until `--max-wall-seconds`, and it does so on every later run too.

### 5.3 Wall-clock timeout (`--max-wall-seconds`)

- **It bounds waiting, not the whole run.** The clock is checked only in the wait branch, when a step was quiet but work is still in flight (`driver.py:215-220`). Steps that do something, including slow Engineer reasoning, never check it. The docstring of `driver.py:186` says it "bounds the whole run", which is not what the code does. The elapsed time is measured from the start of that `rt.run` call.
- **It applies to each `rt.run` call.** Each `rt.run` call has its own budget. The total time can be many times the flag's value.
- **On timeout the run returns at once**, with `stable=False` and `timed_out=True`. Then:
  - nothing is aborted or drained, and no checkpoint is written;
  - **specialist sessions keep running at the provider**;
  - only the durable ledger and the plan-store state remain;
  - the CLI prints `TIMED OUT` on stdout and exits **2**. It does not report the timeout as an error;
  - no publication permits are granted in that round.

**Operator action after a timeout:** check `status`, then run `engineer` again without `--objective`. The new run adopts sessions that are still alive (see [§7](#7-resume-semantics)).

### 5.4 Execution routing

Staffing selects a specialist first; execution routing then selects the provider, model, reasoning effort and native session arguments. In `[routing]`, `default` covers specialist sessions, `escalation` handles escalated work, `fallback` applies while the default is disabled, `utility` is for lightweight work, and `escalate` can name capabilities or capability/role pairs (`routing.py:4-35`).

A Project Manager staffing decision can request an escalation class for an assignment. Route names are organization-defined, and configured provider and model identifiers are passed through. Routes are execution state: they can change between attempts while the specialist and work identities stay the same. The Engineer expresses work needs or escalation requests without choosing the provider or model; use preflight to see the resolved routes (`routing.py:36-52`, `cli.py:336-356`).

### 5.5 The sandbox edge

For a sandboxed `SOURCE_MODIFYING` assignment, only `git add [--] <path in the frozen scope>...` and `git commit -m "<message>"` may run outside the sandbox (`supervision.py:91-97`). `git add` must name at least one path and may use `-A`, `--all`, `-u`, `--update`, `-v` or `--verbose`. `git commit` must provide a message with `-m`, `--message` or `--message=...`; it may use `-q`, `--quiet`, `-v`, `--verbose`, `-s` or `--signoff`. Any path arguments must be plain paths inside the frozen scope; unsupported flags, absolute paths, `..`, pathspec magic and wildcards are refused (`supervision.py:98-100`, `supervision.py:294-347`).

The assignment must allow shell use and have `SOURCE_MODIFYING` finalization. The request must wrap exactly one plain command in a trusted system shell; any nonempty `commandActions` must contain exactly that command. The command must run from the assignment worktree root, whose `.git` pointer must still identify the repository-created linked worktree (`supervision.py:187-240`, `supervision.py:243-291`, `supervision.py:350-374`, `supervision.py:403-428`).

Every other sandbox-exit request is refused with a reason. Taskforce sends the decision and reason to the transport and records them in an `assignment_approvals` row, along with the request, assignment, call, tool, subject and decision time (`supervision.py:377-440`, `taskforce.py:913-930`).

### 5.6 Review verdicts

Reviewers are asked to put exactly one `AUTOBOT_REVIEW: EXAMINED` or `AUTOBOT_REVIEW: NOT_EXAMINED` line in their final response. `EXAMINED` means they read the work under review and the source it must agree with, name what they read as `path:line`, and state what is wrong or report `[]` findings; if they could not read either, they state `NOT_EXAMINED` and what stopped them (`prompts.py:140-154`).

`extract_review_verdict` reads the explicit verdict line; an absent, unrecognized or conflicting verdict produces no verdict, and prose is not used to infer one (`findings.py:91-114`). A review workstream's `review_verdict` is the latest collected attempt's value: `EXAMINED`, `NOT_EXAMINED`, or `NOT_STATED` when there is no verdict line; it is `None` until an attempt is collected (`query.py:193-203`).

Among completed reviews for a record, `unexamined_reviews` lists it when none says `EXAMINED` and at least one says `NOT_EXAMINED`; reviews that only say nothing do not list the record (`query.py:206-229`). `PROJECT_COMPLETE` is refused when a reviewed record has no completed review reporting `EXAMINED` and at least one completed review reporting `NOT_EXAMINED` (`query.py:206-229`, `policy.py:1097-1111`).

### 5.7 One assignment, one session

`SESSION_RULES` tells each specialist to do its own task in one session (`prompts.py:79-87`). It is included in both `READ_ONLY_CONTRACT` and `SHELL_NOTE` (`prompts.py:102-120`, `prompts.py:123-130`). `compose_specialist_prompt` adds `SHELL_NOTE` to `SOURCE_MODIFYING` prompts and adds either `READ_ONLY_CONTRACT` or `SHELL_NOTE` for other prompts, so each prompt gets one of the two (`prompts.py:241-253`).

For a provider that asks permission before each tool use (`can_use_tool`), `decide` checks `READ_TOOLS`, `SHELL_TOOLS` and `WRITE_TOOLS`; its last return denies any tool outside those lists (`supervision.py:76-79`, `supervision.py:443-525`).

For sandboxed Codex, the approval request is one of three native kinds: command execution, file change or permissions. `decide` sends these requests to `_decide_codex`, which handles the request as leaving the sandbox (`supervision.py:83-90`, `supervision.py:377-440`, `supervision.py:443-456`). That path asks about leaving the sandbox, not each tool use; the one-session rule on this provider is carried by the prompt contract alone (`supervision.py:377-394`, `supervision.py:443-456`, `prompts.py:117`, `prompts.py:129`, `prompts.py:241-253`).

### 5.8 What a session may reach

1. **What every specialist is told.** `TOOL_RULES` says that work may reach only this machine's files and the session's shell; connectors, apps, plugins, web access, browser or desktop control, and remote repository copies are outside the assignment (`prompts.py:94-100`). Both `READ_ONLY_CONTRACT` and `SHELL_NOTE` carry the rule (`prompts.py:118`, `prompts.py:129`), and prompt composition gives every specialist one of those texts (`prompts.py:241-249`).

2. **What a per-tool approval provider can reach.** For a provider that asks before each tool use (`can_use_tool`), `decide` recognizes only the three tool lists, and its last statement refuses any tool outside them. Connectors and the web are not in those lists (`supervision.py:76-79`, `supervision.py:523-525`).

3. **What the sandboxed default route can reach.** The default `luna-6-max` route uses `workspace-write` sandboxing, `on-request` approval and configured writable gate paths. Its session arguments switch off apps and plugins, computer and browser use, image generation, goals, web search and the configured `node_repl` MCP server (`config.toml:63`, `config.toml:91-106`). They also set `features.multi_agent=false`, which the comment says does not remove sub-agent tools; the execution contract forbids those tools (`config.toml:83-86`). The comment says the overrides switch off inherited apps and connectors, plugins, MCP servers, web search, browser and desktop control for this session only, without changing the operator's configuration (`config.toml:75-82`). `_route` preserves the route's argument values when it builds the route (`routing.py:93-123`).

### 5.9 Read-only orchestration (the Coordinator path)

Added 2026-11-27 (design `autobot-readonly-orchestration-design-20261127.md`, DEC-1..14). Enabled with `--coordinator --orchestrator` on `engineer` or `run`. It is for strictly research work, with no engineering project.

1. **Coordinator.** It admits each new objective and routes it. An objective it routes `DIRECT` or `ORCHESTRATOR_ELEVATED` is never planned by the Engineer's planning cycle (I-1). Only `ENGINEER_ELEVATED` objectives, and objectives without a decision, are planned there.
2. **Delegator** (the Objective Orchestrator). It runs under its own system prompt and field schema. It creates units (`CREATE_NODE`), dependencies (`ADD_EDGE`) and review units (`REQUEST_REVIEW`), and closes the run (`COMPLETE_RUN`). Every answer is recorded before use, empty answers included; unchanged state is never asked twice.
   - A `COMPLETE_RUN` that passes the closure check completes the objective in the same transaction, unless another run or a project of that objective is still `ACTIVE`. The applied result then carries `objective_status`, and a `note` says why the objective stays `ACTIVE` when it does (`orchestrator.py`, `_complete_projectless_objective`).
   - Before 2026-11-28 only a decision that named a project closed an objective. Run 2's objective `obj-eng-20261128013329` stayed `ACTIVE` after its run completed, and objectives from before the fix still need `objectives --close`.
3. **Engineer block.** Every contract unit gets one engineering request, filed by the applicator. The Engineer assesses each batch of units in one call, under its own system prompt, and returns one `research-assessment/v1` per unit:
   - `READY`: the unit is admitted, and its session is seeded with the Engineer's guidance byte for byte.
   - `NEEDS_OPERATOR`: the unit waits for you. The trace says `the Engineer assessed it NEEDS_OPERATOR`, and the Delegator's view shows the operator action.
   - `INFEASIBLE`: the unit goes back to the Delegator with the reason.

   An answer is recorded before use (plan-store meta `assessment:<digest>` names its address in the content store). An unchanged batch is never re-asked. If the reasoner gives no answer at all, nothing is recorded, and the batch is asked again on a later step.
4. **Admission and staffing.** A unit's contract states the unit's own instruction as its objective. A research unit compiles READ_ONLY with `RESEARCH_GOVERNED` evidence, and its frozen prompt carries the governed read-only contract and the claims contract. Units no project owns are staffed by the standing rule (`standing-outside-rule/v1`, recorded on the assignment's selection reason). A dependent receives each input as `.autobot/inputs/<unit key>.md`.
   - **On Claude Code** (the `opus-4-6-1m` route), a governed read-only session launches with `--disallowedTools=Read,Glob,Grep`. Every read, the inputs included, is then a gated command, so its result carries the command-governance witness (obj-12) its contract requires.
   - **Why.** Before 2026-11-28 such a session could read with its own file tools and run no command. Its receipt then stayed INCOMPLETE until the sequence halted: pilot 1's stream7 re-run, `sq_30dd9415…`.
   - **Where to see it.** AutoSwarm's `task.json` for the call shows the argument in `command`.
5. **Review units.** A `REQUEST_REVIEW` becomes a reviewer unit. Its contract is a `REQUEST_REVIEW` of the reviewed unit's frozen record, waits for that record's acceptance, carries the review contract, and is staffed independently of the reviewed work's specialists.
6. **Closure.** An orchestrated run completes only when every unit is COMPLETED or retired, and an `EXAMINED` review covers every research unit that was not retired. Coverage is either direct or through a reviewed unit that consumes it. The objective's closure reads coverage the same way, so a unit whose own review examined nothing does not hold the objective open when its consumer's review covers it.
7. **Stuck units** (2026-11-28, DEC-15 to DEC-20; ARCHITECTURE.md §3.9).
   - **What it shows.** A unit that cannot move on its own appears in the Delegator's view as an outcome, with its reason and the decisions it permits. The trace prints `unit <key>: <outcome> (<reason>)`. The driver's closing report prints `units that cannot move on their own:` with the same lines.
   - **What the Delegator may do.** `RETRY_UNIT`, `REVISE_UNIT` or `RETIRE_UNIT`. A refused one is recorded with its reason and shown in its next view, and the trace prints it.
   - **Nothing is "yours" any more** (2026-11-28, DEC-35; item 8). A halt the Delegator could once only retire is now an engineering problem the Engineer diagnoses. A `NEEDS_OPERATOR` goes back to the Delegator to revise or retire, and the completion names what was needed.
   - **What is left behind.** A completed run's result names its retired units and the sequences its units replaced that the ledger still holds (HALTED, BLOCKED). `objectives --close` prints them too. Closing them in the ledger waits for the registered operator arcs (OPEN-12).
   - **Not yet built.** The Taskforce waits (nobody offers the pair, everyone busy, budget spent) appear only from DEC-21. A rejected review is not an outcome until DEC-25. The dashboard does not show stuck units yet.
8. **Engineering problems; nothing waits on you** (2026-11-28, DEC-29 to DEC-40; ARCHITECTURE.md §3.10).
   - **What it shows.** A stuck unit whose cause needs engineering (every attempt failed, the result could not be certified, integrity failed, verification halted) carries an engineering problem: its cause in words, for example "the session ran no governed command (its transcript shows Read x12, Glob x3)", and where it stands. The trace prints `diagnosed <kind> on <unit> -> <verdict>`. The closing report prints `engineering problems:` with each one's cause, verdict and state.
   - **What prompts the Engineer.** Only a problem: one diagnosis request per problem, answered once and recorded before use. A run with no problem leaves the Engineer's cycle reflex.
   - **One-time setup: the standing engineering objective.** Run `python -m intelligence.cli objectives --standing` once. A FIX goes there as the Engineer's own finding, and the Engineer plans the fix under it. Without it, a FIX is EXTERNAL "no standing engineering objective is set". Its limits renew at each driver start: 6 contracts, 4 repairs, 12 attempts, 6 outside specialists.
   - **Optional one-time setup: fixes to this repository take effect by themselves.**
     - Run the driver from a clean checkout of the published ref, a detached worktree: `git worktree add --detach <path> main`.
     - Set `[authority] repo_path` to the repository and `[deployment] self_update = true`.
     - Verified fixes of the standing objective are then published under the standing allowance (three per driver start). At a quiet point the driver moves its checkout to the canonical ref, checks that the new code starts, and restarts as a resume.
     - Without this setup a verified fix shows EXTERNAL "publishing it is not set up": the unit is revised or retired, and the fix waits for your `permit` whenever you choose.
     - A checkout with uncommitted changes is never moved.
   - **The end state.** When nothing moves and nothing is in flight, a stuck run's Delegator is told once that the run cannot move. If nothing changes, the driver retires each unit not done, with the reason ("no move left within the run's limits", plus the unit's problem), and completes the run. The completion names the retired units, the sequences left in the ledger, and research no accepting review covered.
   - **What stays yours.** The objective, its limits, the delegation, the routes, standing permits and the deployment setup, all set before a run needs them. You read the completions when you choose.
9. **Taskforce seats from orchestrated work** (2026-11-28, DEC-22; ARCHITECTURE.md D-TF-56).
   - **When.** At each driver end state, the Engineer, as steward of the Taskforce, decides the specialists whose verified, qualifying work on orchestrated units no decision has considered yet. The trace prints `stewardship <class> <specialist> <capability>:<role> -> <status>`. The closing report prints `taskforce stewardship:` with each decision and the objective it was charged to. The Taskforce lines after it show the new members and their retained seats.
   - **What it decides.** RETAIN_SPECIALIST creates the membership and a retained seat; later units asking for that capability and role are staffed from it. A retained seat runs as many sessions at once as its specialist's `max_concurrent`. RELEASE_SPECIALIST lets an outside specialist go for that pair; nothing about its membership changes.
   - **Budget.** Each decision is charged to the objective of the candidate's newest demonstration: `--max-retention-decisions` on that objective's run. A decision past the budget is refused, and the report names it.
   - **Asked once.** An unchanged candidate set is never asked again. A failed answer is asked again at the next end state.
   - **Outside a run.** `python -m intelligence.cli taskforce --steward` runs the same pass once and then prints the Taskforce report. The `engineer` command needs an active objective, so this is how candidates left by earlier runs get decided before the next run. Run it while no driver is running, because it takes the driver lease.

**Before the first research run on an existing ledger, run `seed`.** Seed `pilot-read-only-v2` adds one VerifierRegistration, `research-checker`; every v1 object is unchanged. Only where it is registered does a research contract bind assertion `r1`. That assertion fails a result with no claims block, an empty one, or a claim that cites no source. Without the registration, research contracts compile without `r1`, and nothing reports that.

**Known limits** (design §10):
- The research verifier does not yet check citations against what the session actually read (OPEN-9).
- A v1 record cannot name an execution profile (D-36), so research reach is judged under `luna-local/v1`, which is machine-local (OPEN-10).
- The delegation's mandatory floors are per finalization class, so `r1` is required by the compiler's rule, not by the delegation (OPEN-11).

### 5.11 Stewardship triggers and their proof packages (B22)

Every demonstration commits with a `StewardshipTrigger`; the driver's end state (or `taskforce --steward` with no driver running) evaluates each pending trigger once and applies its RETAIN and RELEASE decisions through the roster. To prove one:

```powershell
$env:PYTHONPATH = "src"
python -m intelligence.cli verify stewardship --list
python -m intelligence.cli verify stewardship <trigger_id> --output .verification\stewardship-trigger\<name> --regression-log <pytest output> --regression-baseline <known failures, one per line> --regression-command "<the pytest command>"
```

- Live state is only read (read-only connections); the replay runs on a copy in a scratch directory.
- The command exits 0 only when the oracle passes, every planted fault is caught and the manifest verifies.
- Recheck a package at any time, with nothing of Autobot imported: `python verification\stewardship_oracle.py <package directory>`.
- A package rebuilds byte for byte from unchanged records.

### 5.10 Reaching the Helios Evidence Catalog through CODEAPI

Added 2026-11-28 at the operator's direction. Verified live through gates `20261127-roimpl-047` to `-053`.

A session reaches the catalog through a visible CODEAPI terminal in the swarm-coordinator VS Code window:
- The session's own shell sends gated HTTP requests to that window's CODEAPI port.
- The catalog command runs in the terminal. That terminal runs inside VS Code, which can read the catalog's runtime secret.

In pilot run 1, the same wrapper run in a session's own sandboxed shell stopped at `Invoke-Catalog.ps1:38` with "Access is denied".

This section points to documents that already exist; read them for the detail.

| What | Where it is documented |
|---|---|
| The route and the endpoints | `C:\Users\dimas\Desktop\HeliosEvidenceCatalog\docs\command-awareness.md`, Part I "CODEAPI terminal bridge" (lines 319–506): endpoints, response shapes, terminal types, line wrapping, line terminators, ANSI codes, PSReadLine |
| Finding the swarm-coordinator window | `C:\Users\dimas\swarm-coordinator\prompts\codeapi_db_research.md`, "Discover the CODEAPI Port" (lines 19–36) and "Reusable Discovery Protocol" (lines 257–268). `docs/ARCHITECTURE.md:55` (codex-handoff matches `codeapiWindowId` the same way). command-awareness C12 (lines 1001–1015) |
| Buffer size | command-awareness C10 (lines 921–961): `maxBytes` sets the retained buffer in characters, default 1,000,000; `scrollback` is ignored |
| Bootstrap | command-awareness Part III "Bootstrap sequence" (lines 1428–1509) |
| One command's cycle | command-awareness "Execution cycle: write, read, parse" (lines 1313–1427) |
| Gates for each HTTP call | command-awareness "Gate schema reference" and "SHA round-trip procedure" (lines 1510–1606), "Gotchas" (lines 1607–1628) |
| Gates for a terminal write | `C:\Users\dimas\Desktop\CODEAPI-clone\docs\SECURITY.md`, "Write-gate verification" (lines 67–93); the hook's write-field step, `C:\Users\dimas\Desktop\MythosJustAFable\.command-gate\hooks\gate_check.ps1:813-924` |
| A write a Codex session made | `C:\Users\dimas\Desktop\MythosJustAFable\.command-gate\evidence\20261106-20261106-014328-luna-095.gate.json` |
| Catalog commands | command-awareness "Operation table" (lines 1830–1904), "Investigation recipes" (lines 1648–1731), "Search surfaces" and "Match modes" (lines 1087–1122), "Output format guide" (lines 1629–1647) |
| When access is denied | command-awareness Part V, Example 5 (lines 2833–3060) |

**The sequence, as verified on 2026-11-28.** Window13's runtime log shows CODEAPI 0.1.8 on port 47339 with `policy=restricted` and `gate_root` set, so every terminal write passes the write guard.

1. **Find the window.** `Invoke-RestMethod -Uri 'http://127.0.0.1:47339/session'` returned `workspaceUri: file:///c%3A/Users/dimas/swarm-coordinator` (roimpl-047). Ports follow window start order and change when a window's extension host restarts: after the 01:02Z crash (step 9) the same window answered on 47338 (roimpl-062). So confirm the window by its `workspaceUri`, and scan 47337–47400 when the port has moved. A window's current port is also on line 2 of its newest `*CODEAPI Runtime.log` under `E:\AppData\Roaming\Code\logs\<session>\window<n>\exthost\output_logging_*\`.
2. **Create the terminal.** `Invoke-RestMethod -Uri 'http://127.0.0.1:47339/term/create' -Method Post -ContentType 'application/json' -Body '{"shell":"powershell.exe","show":true,"cols":220,"rows":50,"maxBytes":5242880}'` returned `surface: vscode-terminal` and `cwd: c:\Users\dimas\swarm-coordinator` (roimpl-048).
   - `show:true` makes it a visible terminal tab.
   - `maxBytes` gives it a 5 MB buffer.
   - A string-literal body keeps the command at tier 0.
3. **Write each command in the shape the hook parses:**

   ```powershell
   Invoke-RestMethod -Uri 'http://127.0.0.1:47339/term/<id>/write' -Method Post -ContentType 'application/json' -Body (ConvertTo-Json -Compress @{
   data='<one command, with each single quote doubled>'
   enter=(1 -eq 1)
   })
   ```

   The gate for a write carries `data_sha256` (the SHA-256 of the command text in `data`), `terminal_id` and `enter: true`, beside the usual fields.
   - On the first try, put any 64-hex placeholder in `data_sha256`. The hook answers `WRITE FIELD: data_sha256 mismatch ... computed='<hash>'`.
   - Copy that hash into the gate and run the identical command (roimpl-049, -050, -052).
   - One gate authorizes one write.
4. **Remove PSReadLine.** The first write is `Remove-Module PSReadLine`. Then the catalog's `status`: `& 'C:\Users\dimas\Desktop\HeliosEvidenceCatalog\scripts\Invoke-Catalog.ps1' status` (roimpl-050).
5. **Read.** `(Invoke-RestMethod -Uri 'http://127.0.0.1:47339/term/<id>/read').buffer` (roimpl-051). Repeating the same read command keeps its SHA under a new correlation id (roimpl-053).
6. **Attribute output by VS Code's shell-integration markers in the buffer:**
   - `ESC]633;E;<command line>` names the command that ran.
   - `ESC]633;C` starts its output.
   - `ESC]633;D;<exit code>` ends it.

   A grey history suggestion can show on a typed line even after PSReadLine is removed (seen in roimpl-051). The `633;E` marker names what actually ran.
7. **Strip escape sequences before reading JSON.** Output lines carry erase sequences (`ESC[<n>X`, `ESC[K`) as well as colours. Strip the CSI and OSC sequences first (command-awareness Part I, "ANSI escape codes").
8. **Keep complex commands short.** Keep each write's whole command under about 1,100 characters: on 2026-11-12, gate matching failed for longer commands. For output that runs long:
   - read with `--format summary`, or `--limit`;
   - the 5 MB buffer keeps all of it for the read.
9. **Leave terminals open, and lend them on (DEC-43, B21).** Nothing closes a CODEAPI terminal: neither a session, nor the driver, nor a run's end. Each session ends with `AUTOBOT_TERMINAL: <port> <terminal id>` naming the terminal it used last; the Taskforce records it and lends it to the next governed read-only assignment, named in that working directory's `.autobot/inputs/TERMINAL.md`. A session reads the lent terminal's tail first, uses it when its last `633;D` finish marker is followed by a prompt (its PSReadLine is already removed, so step 4's first write is skipped), and creates its own when it is busy or gone. `taskforce --terminals` lists the ledger; `taskforce --adopt-terminal PORT:ID` adds one you name. Judge a terminal by its markers, never by `term/list`'s `shellState`: on 2026-11-28 `tmx0ddv1o9` sat idle at its prompt while CODEAPI reported it BUSY with 39 `B_while_busy` anomalies (roimpl-127, -129).
   - **Why nothing closes them.**
   - **What happened.** On 2026-11-28, `Invoke-RestMethod -Uri 'http://127.0.0.1:47339/term/tmwzo30nw2' -Method Delete` ran at 01:02:05.25Z (roimpl-060). It answered `killed: True`. At 01:02:05.97Z the window's extension host exited with code 3221226356, `0xC0000374`, heap corruption (`main.log`). VS Code restarted it (`renderer.log`: "terminated unexpectedly").
   - **Why everything died.** CODEAPI runs each terminal's `node-pty` inside the extension host (`extension.js:516`). A visible terminal's panel close calls the same `rec.pty.kill()` (`extension.js:471`). So one native fault took down every CODEAPI terminal in the window, including two the operator was working in.
   - **The new runtime came up on another port**, 47338, with an empty terminal list (roimpl-062, -063). The old panels stayed on screen with nothing behind them, so they ignored keystrokes.
   - **Earlier closes** of three terminals by another session that day did not crash it, so the fault is intermittent.
   - **For long-running processes** such as the driver, use a normal VS Code terminal (Terminal → New Terminal). VS Code hosts those in its own pty host, outside the extension host.

At 00:26Z, `status` returned `integrity.closed: true` and `latest_committed_utc 2026-11-28T00:26:32Z`, so ingestion is live. A search of helios `command` fields worked the same way (roimpl-052, -053).

**What sessions are told** (added 2026-11-28):
- **The governed read-only contract names the route.** `TERMINAL_BRIDGE_RULES` (`prompts.py`) follows `TOOL_RULES` in `READ_ONLY_GOVERNED_CONTRACT`, the research path's contract. Where a session's instruction names the bridge, it reaches it from its own shell with `Invoke-RestMethod` to 127.0.0.1, uses the terminal lent to it (or creates one visible terminal), writes one read-only command per write, leaves the terminal at its prompt and reports it (step 9). The ungoverned and source-modifying contracts leave it out.
- **Every contract says how a gate file is written (DEC-42, B21).** `GATE_FILE_RULES` (`prompts.py`): with the session's own file-writing tool, at the exact path the refusal gives, a full Windows path beginning with its drive letter, filling in the refusal's template with its shell value as printed. Pilot 3's `execution_layer` session (Codex `01a221e0`) was told "Shell: bash" by the gate, switched to `/c/Users/...` and `../../../../Desktop/...` paths, and its patch tool refused both as outside its sandbox; it finished with both commands refused and no catalog read.
- **The Engineer block is told too.** `GOVERNED_READ_ONLY_CONSTRAINTS` (`engineer.py`) and `ASSESSMENT_INSTRUCTIONS` (`policy.py`) count the bridge as this machine, so a unit that names it is assessed like any other read-only unit.
- **Loopback from the sandbox works.** `codex sandbox -- powershell.exe -NoProfile -Command "Invoke-RestMethod -Uri 'http://127.0.0.1:47339/health'"` returned `status ok` (roimpl-056). That sandbox has network access off, like the `luna-6-max` route's `workspace-write` sandbox, whose pilot-1 sessions reported `network_access: false` (rollout `01a21ed7`, line 8).
- **The objective that uses it** is `prompts/cross_system_catalog_research.md`: `python run_db_research.py prompts\cross_system_catalog_research.md`, on the existing ledgers.

**Still wrong:** `prompts/codeapi_terminal_probe.md` and `prompts/codeapi_parallel_probe.md` say the bridge "is not gated because it is HTTP to localhost". Every request goes through the session's gated shell. Since CODEAPI 0.1.8, a write runs only against an admitted gate with matching write fields.

---

## 6. Provider failure handling

### What happens

1. The provider's outcome is normalized, and the attempt is finished with it (`taskforce.py:998-1000`).
2. In the same sweep, retry rule t-s08 returns the sequence to **READY**, but only while the contract's retry budget lasts (`taskforce.py:1182-1218`).
3. READY does **not** restart anything. A new attempt needs an explicit `REPAIR_TASK` or `ASSIGN_SPECIALIST` authorization from the Engineer (`taskforce.py:253-262`).
4. When the retry budget is spent, which happens only after all `1 + max_retries` attempts have failed, a `retry_exhausted` event is emitted **once**, and the sequence **stays EXECUTING**. That work can continue only as a **new contract**.
5. The CLI prints the provider's error text under each workstream (`cli.py:232-238`). `status` cuts it at 160 characters.

### Retry budgets

Two independent budgets limit retries.

| Budget | Scope | Limit | Default |
|---|---|---|---|
| Contract retry policy | Per sequence | `1 + max_retries` attempts (`sequencer.py:375-381`) | `max_retries = 2` in the production configuration, so **three** attempts |
| Objective `attempts` budget | Per objective | `--max-attempts` | 24 when the flag is omitted (`planstore.py:35-41`) |

**The production effective retry policy is `max_retries = 2`.** The production defaults set it (`production_seed.py:234`). The compiler copies it into every contract that does not set its own (`compiler.py:175-176`), and the runtime applies the production defaults when the authority configuration supplies none (`runtime.py:459-464`). The Sequencer's fallback of `max_retries = 0` (`sequencer.py:375`) applies only to a payload with no `retry_policy`, which compiled contracts never lack.

After a provider failure, the sequence returns to **READY**. It runs again once the Engineer authorizes a `REPAIR_TASK` or `ASSIGN_SPECIALIST` (`taskforce.py:253-262`). `retry_exhausted` occurs only after all three attempts (`1 + max_retries`) have failed.

Every attempt, including a retry, also spends the objective's `attempts` budget (`taskforce.py:423-429`).

### Operator action

- **To read the error:** look at the failed-attempt lines in the `engineer` output or in `status`.
- **If the objective's `attempts` budget is spent:** raise it on a resume:

  ```
  autobot engineer --objective-id <id> --max-attempts <N>
  ```

- **After a first or second failure:** no action is needed for the retry itself. The sequence is READY, and the next attempt starts once the Engineer authorizes a `REPAIR_TASK` or `ASSIGN_SPECIALIST`. Each retry also spends the objective's `attempts` budget, so check it if retries are not starting.
- **If the error is `retry_exhausted`:** all three attempts have failed. Raising the objective budget does not help. The work has to continue as a new contract, which the Engineer must propose.
- **If an attempt hangs in `RUNNING`:** nothing will fail it automatically (see [§5.2](#52-in-flight)). Each run waits until the wall bound and then exits 2.

---

## 7. Resume semantics

A later `engineer` run, whether a resume or a fresh run, keeps no memory of an earlier process. **It re-reads everything from the ledger on every sweep.** The record of which sessions were launched lives only in the old process (`taskforce.py:149`).

### What a later run detects

| Ledger state found | What the run does | Source |
|---|---|---|
| Active objectives | On a resume it emits `operator_resumed` for each one, which forces an Engineer cycle. Every run drives all of them. | `runtime.py:657-674`, `cli.py:702` |
| `DISPATCHED` attempt whose session the transport still has | `resume_interrupted` skips it; adoption happens in `reconcile_dispatched`, which each sweep calls first. | `taskforce.py:865-866`, `taskforce.py:1327`, `transport.py:139` |
| `DISPATCHED` attempt for which the transport reports a definite launch failure | `reconcile_dispatched` fails the attempt on the transport's positive launch-failure determination, then the provider-failure handling in [§6](#6-provider-failure-handling) applies. `resume_interrupted` leaves it alone. | `transport.py:166-169`, `taskforce.py:867-869` |
| `DISPATCHED` attempt in any other case | Re-launches it **under the same call id**. | `taskforce.py:861-874` |
| Attempt with no assignment row, or whose assignment status is not SELECTED or DISPATCHED | Not resumed. | `taskforce.py:858-860` |
| Verified sequences without a permit | Stay parked until an authority object covers them: an operator authorization naming them, or the standing allowance. | `cli.py:725-739` |

**How `reconcile_dispatched` handles DISPATCHED attempts.** `advance()` calls `reconcile_dispatched` before `resume_interrupted` (`taskforce.py:1327`). For each DISPATCHED attempt (`transport.py:139-175`):

- if the transport finds the session, it is adopted: the obj-11 witness is admitted and the attempt is set RUNNING;
- if the transport positively determines a launch failure, the attempt is failed via `fail_dispatched_attempt` (`transport.py:166-169`);
- otherwise the attempt stays DISPATCHED, awaiting the next check.

### Known dead end

If the `Sequencer` refused to start an attempt, its assignment is marked **ABANDONED** (`taskforce.py:745-756`). No attempt row was created, so the attempt number never advances. `allocate_ready` then **skips that sequence permanently**, even after a new Engineer authorization (`taskforce.py:827-835`). No way out was found in source. A test has not yet confirmed this.

---

## 8. Not yet verified

Do not rely on any of the following until it has been checked against source:

- what happens when a second driver starts while the lease is held;
- whether `rt.close()` releases the driver lease when the runaway `RuntimeError` propagates;
- the exact meaning of each `--evidence-profile` value;
- what happens when an auto-generated objective id collides with an existing one. Two fresh runs in the same second produce the same id;
- whether the runtime and the reporting commands always resolve the same data directory when `--root` is omitted (`cli.py:39-44`, `cli.py:144-151`).
