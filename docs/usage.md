# Using 10km

See the [README](../README.md) for what 10km is and how to run it.

## Create

`10km create <dir> [--agent NAME] [--branch NAME]` makes a loop root from the 10km
checkout it runs from (yours, or your fork's):

- `central/loop` is a clone, on the loop's own branch (default: `<dir>`'s name). That
  branch is the loop repo's main for the loop; `main` itself keeps following 10km.
- Remotes, both fetch only (pushes go to `no-push`): `origin` is where the checkout
  came from; `local` is the checkout. To take 10km's updates, merge `origin/main` or
  `local/main` into the loop's branch in an operator session; `prompts/session.md`
  says how, and agents never push to either. From a shallow source, updates come
  from `origin`, after `git fetch --unshallow origin` once.
- `host.env` gets the preset's agent commands (`claude`, `kiro`, `codex`), or none.
- The database is created, so `10km status` and `10km doctor` work before kickoff.

## Kickoff

`10km kickoff` runs the operator's agent (`OPERATOR_AGENT`) in `central/loop`,
with no session, after creating the database. With you, it sets the goals,
deliverables, plan, configuration, gates and prompts, and clones or creates the
project repos in `central/`, each with its branch and author in its own git
config. It commits to main and leaves the loop stopped; when the agent exits,
`10km kickoff` asks whether to start it (`10km start`: the first Planner runs).
`10km kickoff -- "<instructions>"` does it in one shot, and leaves starting to you. See
[prompts/kickoff.md](../prompts/kickoff.md).

To add a repo later, clone it into `central/`, set its `tenkm.mainBranch` and
author with `git config`, and run `10km init`.

## Configuration

Settings are in `config.env` in the central loop worktree, sourced as shell. Repos and
their settings (branch, author, remotes) are not: they are the git repos in `central/`,
configured with `git config`. An environment variable of the same name overrides a
setting. Change them in a session's loop worktree: they take effect once a Curator has
merged them into main. The ones operators usually set:

| Setting | Meaning |
|---|---|
| `WORKER_GATES` | Commands Workers run (`gate worker`) before done; one per line, or `repo: command`. |
| `VALIDATION_GATES` | Commands the Curator runs (`gate validation`); same format. |
| `NOTIFY_CMD` | Notification commands, one per line, run with `TENKM_PRIORITY`, `TENKM_TITLE`, `TENKM_BODY` and `TENKM_PROJECT` set. Empty: append to `NOTIFICATIONS.md` in the central loop worktree. |

Settings for this host, rather than for the loop (agent commands, tool locations, gate inputs, `PATH`), go in `<root>/host.env`, outside the repos. It is sourced before `config.env`, so its values win over `config.env`'s, and what it sets is exported to agents, gates and the commands they run. Write each setting as `X="${X-value}"` so the environment can still override it. Agents don't change it, and don't put keys in it: agents can read it.

| Setting (`host.env`) | Meaning |
|---|---|
| `LOOP_AGENT` | Agent command for every role, run with `SESSION`, `PROMPT_FILE` and `FIRST_MESSAGE` set. |
| `PLANNER_AGENT`, `WORKER_AGENT`, `CURATOR_AGENT`, `AUDITOR_AGENT` | Per-role overrides of `LOOP_AGENT`, e.g. to choose a model. |
| `OPERATOR_AGENT` | The operator's agent, for kickoff and operator sessions; run with `FIRST_MESSAGE` and, for one-shot instructions, `ONE_SHOT=1`. It doesn't fall back to `LOOP_AGENT`. |

[tenkm/presets.py](../tenkm/presets.py) has commands for Claude Code, kiro-cli, codex, pi and Hermes. There is no default: with no command set, launches fail and `10km doctor` says so. Usage figures (`10km metrics`) come only from harnesses that print them: Claude Code with `--output-format json`, kiro-cli with `--output-format stream-json`.

Also in `config.env`: `SESSION_TIMEOUT` (and per-role `PLANNER_TIMEOUT` etc.), `MAX_TASKS_PER_CYCLE` (tasks per cycle, default no limit), `MAX_CONCURRENT_AGENTS` (agents the Dispatcher runs at once, 2 or more so the Auditor gets a place; operator sessions don't count), `BACKLOG_SIZE`, `AUDIT_TIME`, `AUDIT_TIMEZONE`, `AUDIT_CYCLES_LIMIT`, `IDLE_CYCLE_LIMIT`, `DISPATCH_INTERVAL`, `KILL_GRACE`, `START_GRACE`, `GATE_WAIT` (how long `gate` waits before exiting 3; keep it under the agent's tool-call limit), `LAUNCHER`, `PROJECT_NAME`, `MSM_DB`, `MSM_LOG` and `USAGE_LOG`. Each is described in the file.

## Interacting with a loop

There are two ways to act on a running loop: change its state directly with `msm`, or work in an operator session. Use `msm` for decisions and bookkeeping; use a session for anything that changes files in a repo. Both are for the operator, or an agent acting for the operator.

Run the commands from your own shell, with `LOOP_ROOT` and `PATH` set as in [Run it on a host](../README.md#run-it-on-a-host); in the container both are set already. Unset `LOOP_SESSION`: msm treats a set `LOOP_SESSION` as an agent's session.

```sh
10km status               # phase, cycle, Dispatcher, tasks, sessions, issues, audits, repos
```

For example:

```
10km loop, Nov 15 19:47 CET
Loop: running, phase curate, cycle 1
Dispatcher: last pass 19:46, 40s ago (ok); run-loop running (pid 4120)

Cycle 1 (open, planned 19:35, 12m ago):
  PH1: DEL2 (resume resets the idle count) and DEL3 (small bugs)
  done  msm-fixes       cycle1-worker1-uru425rs
  done  dispatch-fixes  cycle1-worker2-bhuva5n5

Active sessions: 1
  cycle1-curator-y7hgc9yb  since 19:47  25s  pid 20940
Waiting to be curated or removed: 3
  cycle1-planner-48y3tkot  done 19:37  10m ago
  cycle1-worker1-uru425rs  done 19:44  3m ago
  cycle1-worker2-bhuva5n5  done 19:46  1m ago

Open escalations: 0
Open backlog items: 0
Answered issues: 0
Audits: 0

Repository  Branch  Commit   When     Message
loop        main    47b55b0  0s ago   Kickoff: goals, plan and settings
10km        main    e6075ca  54m ago  Metrics: skip trailer values with control characters
```

Times are local (`TZ`, else the system zone), with the zone in the first line.

Agents raise escalations as issues for the Planner, Curator, Auditor or you. The loop notifies you only of blocking escalations and fatal errors, through `NOTIFY_CMD`. Test it with `10km notify <title> [body]`.

### 1. With msm: state only

`msm` changes the database at once: no session, no merge, no Curator pass. It never touches files or git, so it can't change goals, prompts, code or `docs/requirements.md` directly.

**Answer an escalation.** List what is waiting for you, read it in full, then record your decision as the resolution:

```sh
msm issue list '{"status": "open", "assignee_role": "operator"}'
msm issue get <id>
msm issue update <id> '{"status": "answered", "resolution": "<your decision>"}'
```

Write the resolution as an instruction: what you decided, and what the loop should do now. An issue goes open, answered, resolved: the role that raised it (its `assigner_role`) reads your answer, acts on it (a plan change, a backlog item, a task) and resolves it. An escalation with no `assigner_session`, such as the Dispatcher's, has no role to follow up: resolve it yourself (`"status": "resolved"`).

**Create a backlog item.** The Planner turns open backlog items into tasks:

```sh
msm issue create '{"type": "backlog", "title": "<one line>",
  "description": "<what you want, and why>", "assignee_role": "planner",
  "severity": "low|high|blocking", "urgent_if": "<when it becomes urgent>"}'
```

Search first (`msm issue list '{"status": "open"}'`) and update a similar item instead of adding another. Say in the description if you approve a change that would otherwise need you, such as a change to `docs/requirements.md`.

**Start, pause, resume and stop.**

```sh
10km start                  # start run-loop unless one runs; start or resume the loop
10km pause [--now] [reason] # stop the loop: the Dispatcher launches nothing new
10km resume                 # continue a stopped loop from its phase
10km stop [--now]           # stop the loop and run-loop
msm loop get                # stopped or not, the reason, phase and cycle
```

Without `--now`, running agents finish their work; with it, they and their gate runs are stopped and their sessions expired (operator sessions are left alone). After `pause` the Dispatcher still runs, so it expires timed-out sessions and records usage; after `stop` nothing does until `10km start`. `run-loop` logs to `<root>/.10km/run-loop.log`; only one runs per loop. In the container `run-loop` is the main process, so `10km stop` ends the container: use `pause` there.

`run-loop` is optional: anything that runs `10km dispatch` every `DISPATCH_INTERVAL` seconds will do, such as cron (`* * * * * LOOP_ROOT=<root> <root>/central/loop/bin/dispatch >> <root>/.10km/dispatch.log 2>&1`), a systemd timer or launchd. Then use `pause` and `resume`, and start or stop the scheduler yourself. `10km status` shows the last Dispatcher pass, and flags it OVERDUE when passes stop coming while the loop runs.

`10km start` initialises a loop that has never run, and starts one that has never started (`msm loop start`, phase plan); `10km resume` is `msm loop resume`, and `10km pause` is `msm loop stop` with a reason. A stopped loop keeps its state and worktrees. Agents can't restart it: msm refuses loop changes from agent sessions while the loop is stopped. `10km resume` is refused while a blocking escalation assigned to you is open; answer it first.

### 2. In an operator session: files and repos

An operator session is a session like an agent's: its own directory, `<root>/operator-<username>-<suffix>/`, with a worktree of every repo on a branch of the same name. Changes made there reach main the way agents' work does: when the session is marked done, the next Dispatcher pass launches a Curator, whatever the phase, which merges and validates it. Operator sessions never time out. The Curator escalates rather than drop operator work.

Use a session to change goals, the plan, prompts, `config.env`, `docs/requirements.md` or code. Don't edit or commit in `central/`: those worktrees belong to the Curator.

There are three kinds:

**Interactive.** You talk with your agent (`OPERATOR_AGENT`), in the session's loop worktree. It follows [prompts/session.md](../prompts/session.md).

```sh
10km session start <username>
```

**One-shot.** The agent gets your instructions as its first message and runs them without asking:

```sh
10km session start <username> -- "<instructions>"
10km session start <username> -- "Follow prompts/status.md"   # a status report
```

Write one-shot instructions to be complete: what to change, in which repo, what is approved (for example a `docs/requirements.md` change), which escalations to answer and with what decision, "mark the session done" at the end (or run `10km session done <session>` yourself), and "do not resume the loop" if the loop should stay stopped. For long instructions, put them in a file and pass `"$(cat file)"`. Start one session per topic, after the previous one is done; two sessions that change the same files conflict when the Curator merges them. A status report ([prompts/status.md](../prompts/status.md): state, deliverables, recent cycles, audits, cost and open escalations) changes nothing but marking its session done.

**Detached one-shot.** The same, but the agent runs in the background, through `LAUNCHER` as the loop's agents do, and the command returns at once, printing only the session name. The agent's output goes to `<root>/<session>/agent.log`, its handle to the session record, and its usage to `usage.jsonl` (role `operator`) once it has exited. The Dispatcher never times out, stops or counts it, and `pause --now` and `stop --now` leave it alone.

```sh
10km session start <username> --detach -- "<instructions>"   # prints the session name
10km session stop <session>      # stop its agent (within KILL_GRACE); the session stays active
10km session cancel <session>    # end the session without merging it
```

`--detach` needs instructions. After `session stop`, the session and its commits stay: mark it done, or work on in its worktrees. `session cancel` stops the agent, then removes the session's worktrees, directory and record, so no Curator sees or merges it; it keeps the session's branches and prints each with its last commit, so the work can be recovered. Uncommitted changes are lost. It is recorded in the action log, and in `<root>/.10km/cancelled/<session>.json` (user, kind, time, and each branch with its last commit), so `sessions.get` still reports the session, as cancelled. Both work on operator sessions only; `cancel` also takes a done session, unless a Curator (which may be merging it) is running. A detached one-shot agent's exit code is recorded in `<root>/<session>/agent.json` when it exits (128 + n if signal n ended it, as when `session stop` stops it).

**Interactive, detached.** The agent runs as in your terminal (no `ONE_SHOT`), but on a pseudo-terminal held by a small host process that `LAUNCHER` starts in the background, so it outlives the command and anything watching it, such as mtv's session page. The command returns at once, printing only the session name. Everything the agent writes goes to `<root>/<session>/terminal.log` as raw bytes (escape sequences included); what is written to the FIFO `<root>/<session>/terminal.in` reaches the agent as typed input, and a line `<cols> <rows>` written to the FIFO `terminal.ctl` resizes its terminal. When the agent exits, the host exits too and records the exit code in `terminal.json`; the session stays active. The handle, usage line, Dispatcher and `pause --now` behave as for a detached one-shot, and `session stop` and `session cancel` work the same.

```sh
10km session start <username> --terminal [--cols 120 --rows 36]   # prints the session name
printf 'hello\r' > <root>/<session>/terminal.in   # type, Enter included
tail -c +1 -f <root>/<session>/terminal.log         # watch, raw
echo "100 30" > <root>/<session>/terminal.ctl       # resize
10km session run <session> --terminal               # a new agent, once the last has exited
```

`session run --terminal` is refused while the agent runs (stop it first) and for sessions not started with `--terminal`; the new agent starts at the terminal's last size, after a separator line in the same terminal.log. Writing to `terminal.in` with no host running blocks a plain `printf … >`; the MCP tools fail instead.

**Manual.** No agent: you, or an agent you run yourself, work in the worktrees by hand.

```sh
10km session start <username> --no-agent      # prints the session name and directory
cd <root>/<session>/<repo>                     # one worktree per repo
# edit, then commit on the session branch as usual
git add <files> && git commit -m "<what and why>"
10km session done <session>                    # hand the work to the Curator
```

Commit everything before `session done`: the Curator merges commits only, and uncommitted changes are lost when the session is removed. Commits get a `Loop-Session:` trailer from the session branch, added by the hooks `10km init` generates; each session worktree uses them, and they then run your own hooks. Commits made in `central/` run only your own hooks.

**Which to use.**

| You want to | Use |
|---|---|
| Answer an escalation with a decision | `msm issue update` |
| Ask for work | `msm issue create` (backlog item) |
| Pause or continue the loop | `10km pause` / `10km resume` |
| Change files yourself | a manual session |
| Have your agent change files, with you | an interactive session |
| Have your agent change files from written instructions | a one-shot session |

### Checking a loop

After kickoff, a configuration change, or when agents fail to start. None of these
creates a session or writes to the database.

```sh
10km doctor                    # tools, repos, database, config, agents, gates: ok or FAIL
10km launch-test [role]        # launch a role's agent with a trivial prompt (default: worker)
10km gate worker|validation    # run a tier's gates in the central worktrees
```

`doctor` only looks commands up, running no agent or gate; it exits 1 if a check fails.
`launch-test` starts a real agent through `LAUNCHER`, as the Dispatcher would, in a
temporary directory (kept) with its own `LOOP_ROOT` and `MSM_DB`, and prints the
exit code, time and log (`--timeout SECONDS`, default 600). `10km gate` waits until
the gates finish and keeps its logs in `<root>/.10km/evidence/operator/`; such a
run never counts as a session's gate.

### Over MCP

`10km mcp [--read-only]` serves the loop's state as an MCP server (revision
2026-07-28 only) on stdin and stdout, for mtv or any MCP-capable agent. It finds
its loop from where it is installed and reads host.env and config.env itself, so
a client just runs it: `<root>/central/loop/bin/10km mcp` locally, `docker exec -i
<name> /home/monkey/loop/central/loop/bin/10km mcp` for a container. Logs go to
stderr; it exits when stdin closes. The caller is whoever started it: the operator,
or the session in `LOOP_SESSION`. `--read-only` leaves out the tools that change the
loop. The requirements are in [requirements-mcp.md](requirements-mcp.md).

Its read tools, in the order `tools/list` gives them (each result is JSON in
`structuredContent`, with a one-line text summary; defaults suit an agent's
context, and clients may pass larger limits):

| Tool | Parameters | Returns |
|---|---|---|
| `loop.live` | | the live summary: state, current cycle and tasks, sessions, open escalations and backlog, latest audits, counts and cost, repos |
| `loop.changes` | `since?` | `{token, changed}`: pass the token back as `since` to learn whether to re-read (it changes with loop.db, usage.jsonl and dispatch.json, and every 15 s) |
| `loop.schema` | | `{user_version, supported, missing}` |
| `cycles.list` | `q?, offset=0, limit=20` | a page of cycles, newest first |
| `cycles.get` | `id` | one cycle, its report, tasks and usage |
| `tasks.get` | `id` | one task, its instructions and report |
| `issues.list` | `type?, status?, severity?, assignee_role?, assigner_role?, q?, offset=0, limit=20` | a page of issues, newest first |
| `issues.get` | `id` | one issue |
| `audits.list` | `limit=20` | `{rows}`: the latest audits |
| `audits.get` | `id` | one audit |
| `sessions.get` | `name` | one session: its record, usage and task; for an operator session, its `kind` (`one_shot`, `interactive`, or null without a detached agent), `exit_code` (the agent's last exit code; null while it runs, before it has run, or when unknown), `cancelled` (true after `session cancel`, with `cancelled_at`, `user` and `branches`: each repo's kept branch and its last commit) and, once removed from loop.db, `commits`: those on each main branch whose `Loop-Session:` trailer names it |
| `sessions.worktrees` | `name, max_commits=50, max_files=200` | per repo, the session's worktree: path, branch, main branch and commit, commits not on main (`ahead`, `behind`), uncommitted files (`git status --porcelain`) and a diffstat since the merge base |
| `sessions.log` | `name, tail_bytes=65536` | the end of its agent.log, as events |
| `sessions.terminal_read` | `name, offset=0, max_bytes=8192` | `{data, offset, alive, code}`: an interactive session's terminal.log from `offset`, base64, exactly the bytes after it (at most `max_bytes`, up to 1 MB); `offset` to read from next; whether the agent runs; its exit code once it has exited |
| `sessions.timeline` | `from?, to?, limit=500` | session spans (epoch seconds) |
| `metrics.buckets` | `by=cycle\|hour\|day\|month, from?, to?` | task outcomes, cost and credits per bucket |
| `docs.get` | `name=GOALS\|PLAN\|LEARNINGS` | `{name, text}` from `central/loop` |
| `repos.status` | | `{repos}`: each central repo's branch, last commit, uncommitted files, ahead/behind |
| `status.report` | | `10km status`'s `{code, stdout, stderr, secs}` |
| `metrics.report` | `cycle?` | `10km metrics [--cycle <cycle>]`'s `{code, stdout, stderr, secs}` |

`q` is a case-insensitive substring match. An unknown id, or bad arguments, give a
result with `isError: true` and the reason. On a loop that has never run, the
reads that need loop.db say it has no database yet.

The write tools run the same commands an operator would, from the server's own
`bin/`, with the server's environment, one at a time:

| Tool | Runs |
|---|---|
| `issues.answer(id, resolution, operator?)` | `msm issue update <id> {"status":"answered","resolution":…}` |
| `issues.resolve(id, resolution, operator?)` | `msm issue update <id> {"status":"resolved","resolution":…}` |
| `issues.create_backlog(title, description?, severity=low)` | `msm issue create` for a Planner backlog item |
| `loop.stop(reason?)`, `loop.kill(reason?)` | `10km pause [reason]`, `10km pause --now [reason]` |
| `loop.resume()`, `loop.dispatch()` | `10km resume`, `10km dispatch` |
| `loop.start()` | `10km start`, detached, so run-loop outlives the server |
| `sessions.start_one_shot(user, message)` | `10km session start <user> --detach -- <message>` |
| `sessions.start_interactive(user, cols=120, rows=36)` | `10km session start <user> --terminal --cols <cols> --rows <rows>` |
| `sessions.restart_interactive(name)` | `10km session run <name> --terminal` |
| `sessions.terminal_write(name, data)` | no command: writes base64-decoded `data` to the session's `terminal.in`; an error when the agent isn't alive |
| `sessions.terminal_resize(name, cols, rows)` | no command: writes `<cols> <rows>` to the session's `terminal.ctl`; an error when the agent isn't alive |
| `sessions.stop_agent(name)`, `sessions.cancel(name)` | `10km session stop <name>`, `10km session cancel <name>` |
| `sessions.done(name)` | `10km session done <name>` |

With `LOOP_SESSION` set they act as that session, under msm's rules (an agent can't
answer the operator's escalations). `operator` adds `(by <operator> via <client>)`
to the resolution, after a blank line, the client being the caller's `clientInfo` name. An empty
`resolution` or `title` runs nothing. Each returns `{code, stdout, stderr, secs}`;
a non-zero code is an error result. A command still running after 120 s is killed.
In 10km's container (`TENKM_CONTAINER=1`), run-loop is the main process, so
`loop.start` refuses.

## Metrics and logs

`10km metrics [--cycle N] [--json]` lists every session the loop still knows of, by cycle and role: its task and outcome, start and duration, commits on main (by `Loop-Session:` trailer) and harness usage (agent time, turns, tokens, cost or credits); then totals per cycle and role. Sessions are removed once curated, so times come from what survives: the session row, the Worker's task, the session's lines in the action log, and usage records. `--json` gives the same data for agents.

Each session directory holds the agent's `agent.log` and its `prompt.txt` until the session is removed. Usage outlives it in `usage.jsonl` next to the database (`USAGE_LOG`): one JSON line per agent run, with its session, role, cycle and harness, and the figures its harness reports: Claude Code with `--output-format json` (as in the default `LOOP_AGENT`), kiro-cli with `--output-format stream-json` (credits and time).

## Recovering from a stop

The Curator stops the loop when there is an open blocking operator escalation: a decision only you can make (reason `blocked`), the project is done (`done`), or the loop has been idle for `IDLE_CYCLE_LIMIT` empty cycles (`idle`). A stopped loop launches nothing, but its state and worktrees stay as they were. Inspect it:

```sh
10km status
msm loop get
msm issue list '{"status": "open", "severity": "blocking"}'
msm session list '{"status": "expired"}'
msm task list '{"status": "rejected"}'
```

To resume (see [Interacting with a loop](#interacting-with-a-loop)):

1. Answer each blocking escalation with `msm issue update <id> '{"status": "answered", "resolution": "..."}'`. If a decision needs changes to files, make them in an operator session and mark it done, or create a backlog item for them.
2. `msm loop resume`. msm refuses it while a blocking operator escalation is still open; answered ones don't count.

The next Curator merges any operator sessions, then the loop carries on from its phase, and the roles that raised the escalations act on your answers.
