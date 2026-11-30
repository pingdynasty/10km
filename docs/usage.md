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
  It also sets up your shell when you source it (`. <dir>/host.env`): `LOOP_ROOT`,
  unless set, and the loop's `central/loop/bin` on `PATH`. And it pins the `PATH`
  agents get to the one `10km create` ran with (`AGENT_PATH`, see
  [Configuration](#configuration)), so run it from the shell your agent harness
  and tools work in.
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

To add a repo later, clone it into `central/`, set its `tenkm.defaultBranch` and
author with `git config`, and run `10km init`.

## Configuration

Settings are in `config.env` in the central loop worktree, sourced as shell. Repos and
their settings (branch, author, remotes) are not: they are the git repos in `central/`,
configured with `git config`. An environment variable of the same name overrides a
setting. Change them in a session's loop worktree: they take effect once a Curator has
merged them into main; or at once with `10km config set` (below). The ones operators usually set:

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
| `AGENT_PATH` | The `PATH` agents find their harness and tools on, and the gates they run, whatever shell started `run-loop` or the command. `10km create` writes the `PATH` it ran with; edit it when tools move. Unset (a loop created before it): agents get the `PATH` of whatever started them, and `10km doctor` warns. |

Every agent 10km launches (the Dispatcher's, `launch-test`'s, kickoff's and operator sessions') gets as `PATH` the loop's `bin` directories, then `<root>/.10km/bin` if it exists (for tools pinned to this loop, such as a `python3`), then `AGENT_PATH`. A `PATH` set in `host.env` is your shell's and 10km's own, and doesn't reach agents while `AGENT_PATH` is set, nor the gates and `10km` commands they run, which keep the agent's `PATH`: to give agents a tool, add its directory to `AGENT_PATH`. `AGENT_PATH` is set in `host.env` only; `10km config set` refuses it. `AGENT_PATH` doesn't change your shell's `PATH` when you source `host.env`.

[tenkm/presets.py](../tenkm/presets.py) has commands for Claude Code, kiro-cli, codex, pi and Hermes. There is no default: with no command set, launches fail and `10km doctor` says so. Usage figures (`10km metrics`) come only from harnesses that print them: Claude Code with `--output-format json`, kiro-cli with `--output-format stream-json`.

### Changing settings at once: `10km config`

`10km config` reads and changes settings without a session or a merge: it keeps your settings in `<root>/.10km/config.json`, outside the repos, so a change applies to the next command and Dispatcher pass, whether the loop runs or is stopped.

```sh
10km config get budget.total        # the effective value and where it comes from
10km config set budget.total 120    # write it to .10km/config.json
10km config unset budget.total      # remove it from config.json
10km config list                    # every setting `set` accepts, as `get` shows it
```

A key is a setting's name (`BUDGET_TOTAL`) or its dotted lower-case form (`budget.total`, dots for underscores). Precedence, highest first: the environment, `config.json`, `host.env`, `config.env`. `set` accepts the settings `config.env` sets, the per-role time-outs and `BUDGET_TOTAL`; it refuses the state paths (`MSM_DB`, `MSM_LOG`, `USAGE_LOG`), the agent commands (they go in `host.env`) and unknown keys. `get` and `list` show each value with its source: `environment`, `config.json`, `host.env` or `config.env`, with the file's path. Writes are atomic (a temporary file renamed over `config.json`), and the file is mode 0600: it is yours, and may hold `NOTIFY_CMD`'s webhook. Every `10km` command and Dispatcher pass started after a change reads it, including those a running `run-loop` or `10km mcp` starts; `msm` reads no settings files. `config.json`'s settings are exported to agents' environment only where they override one `host.env` sets (what `host.env` sets is exported at its effective value, and marked in `LOOP_EXPORTED` so that child processes read the files again rather than take it for the environment's). `set` and `unset` are yours: from an agent's session (`LOOP_SESSION` naming a non-operator session) they are refused; `get` and `list` work for anyone. Settings in `config.json` that `set` wouldn't accept (put there by hand) are ignored and reported; `unset` removes them. A `config.json` that can't be read is ignored and reported (`10km doctor`, the Dispatcher's log), and `set` refuses to replace it until you fix or remove it.

### Budget

`BUDGET_TOTAL` caps what the loop spends; empty (the default) is no budget. Its unit is chosen from the usage log (`usage.jsonl`): credits if any run reported credits (kiro-cli), else dollars (Claude Code's `total_cost_usd`). The two are never added: in a loop with both, only credits count, so a loop whose runs reported dollars switches to credits at its first run that reports credits, and `10km status` then says that dollars are not counted. Spend is the total over every run in the usage log, the operator's included; a run counts once its agent has exited and its usage is recorded. Stopping the loop doesn't stop running agents (use `10km pause --now` for that), so the loop can go past the budget by what they spend.

Each Dispatcher pass checks it:

- At 90% of the budget, it raises a high escalation to you, `ESCn: Budget nearly reached: 108 of 120 credits spent (90%)`, once for each budget total: resolving it doesn't bring it back, and raising the total allows one at the new total's 90%.
- At the budget, it stops the loop (reason `budget reached: ...`; a loop already stopped keeps its first reason), raises a blocking escalation to you, `ESCn: Budget reached: 123.4 of 120 credits spent`, unless one is open, and notifies you (critical) once for it. This happens whether or not the loop is stopped, and `10km resume` is refused while the escalation is open.

Only escalations the Dispatcher raised (no `assigner_session`) count. If the check itself fails, the pass goes on and the Dispatcher notifies you once.

To go on, raise or remove the budget first, then resolve the escalation and resume (resolving it while spend still reaches the budget only brings a new one):

```sh
10km config set budget.total 200    # or: 10km config unset budget.total
msm issue update <id> '{"status": "resolved", "resolution": "Budget raised to 200"}'
10km resume
```

Raising the budget and resolving the escalation can come in either order. `10km resume` is refused while the escalation is open. If the budget is still reached when you resume, the next pass stops the loop again, with a new escalation. A `BUDGET_TOTAL` that isn't a number above 0 isn't checked: the Dispatcher notifies you once, and `10km status` says so. `10km status` shows the budget when one is set: `Budget: 108 of 120 credits spent (90%)`.

Also in `config.env`: `SESSION_TIMEOUT` (and per-role `PLANNER_TIMEOUT` etc.), `MAX_TASKS_PER_CYCLE` (tasks per cycle, default no limit), `MAX_CONCURRENT_AGENTS` (agents the Dispatcher runs at once, a due Auditor first; operator sessions don't count), `BACKLOG_SIZE`, `AUDIT_TIME`, `AUDIT_TIMEZONE`, `AUDIT_CYCLES_LIMIT`, `IDLE_CYCLE_LIMIT`, `DISPATCH_INTERVAL`, `KILL_GRACE`, `START_GRACE`, `GATE_WAIT` (how long `gate` waits before exiting 3; keep it under the agent's tool-call limit), `LAUNCHER`, `PROJECT_NAME`, `MSM_DB`, `MSM_LOG`, `USAGE_LOG`, `HISTORY_LOGS`, `HISTORY_LOG_MAX` and `BUDGET_TOTAL`. Each is described in the file.

## Interacting with a loop

There are two ways to act on a running loop: change its state directly with `msm`, or work in an operator session. Use `msm` for decisions and bookkeeping; use a session for anything that changes files in a repo. Both are for the operator, or an agent acting for the operator.

Run the commands from your own shell, with `LOOP_ROOT` and `PATH` set as in [Run it on a host](../README.md#run-it-on-a-host); in the container both are set already. Unset `LOOP_SESSION`: msm treats a set `LOOP_SESSION` as an agent's session.

```sh
10km status               # phase, cycle, Dispatcher, budget, tasks, sessions, issues, audits, repos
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
  cycle1-curator-y7hgc9yb  started 19:47  ran 25s of 1h  pid 20940
Waiting to be curated or closed: 3
  cycle1-planner-48y3tkot  done 19:37  ran 4m   10m ago
  cycle1-worker1-uru425rs  done 19:44  ran 8m   3m ago
  cycle1-worker2-bhuva5n5  done 19:46  ran 10m  1m ago

Open escalations: 0
Open backlog items: 0
Answered issues: 0
Audits: 0

Repository  Branch  Commit   When     Message
loop        main    47b55b0  0s ago   Kickoff: goals, plan and settings
10km        main    e6075ca  54m ago  Metrics: skip trailer values with control characters
```

Times are local (`TZ`, else the system zone), with the zone in the first line. With a budget set, a `Budget:` line follows the Dispatcher's (see [Budget](#budget)).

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

Without `--now`, running agents finish their work: msm accepts their changes (a Planner's cycle, a Curator's pass, tasks, issues, audits, marking their sessions done) and moves the phase as usual, but the Dispatcher launches no new agent until you resume, then the next phase's; with it, they and their gate runs are stopped and their sessions expired (operator sessions are left alone). After `pause` the Dispatcher still runs, so it expires timed-out sessions and records usage; after `stop` nothing does until `10km start`. `run-loop` logs to `<root>/.10km/run-loop.log`; only one runs per loop. In the container `run-loop` is the main process, so `10km stop` ends the container: use `pause` there.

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

`--detach` needs instructions. After `session stop`, the session and its commits stay: mark it done, or work on in its worktrees. `session cancel` stops the agent, then closes the session with status `cancelled`: its worktrees and directory are removed, so no Curator sees or merges it, and its record stays as history; it keeps the session's branches and prints each with its last commit, so the work can be recovered. Uncommitted changes are lost. It is recorded in the action log. Both work on operator sessions only; `cancel` also takes a done session, unless a Curator (which may be merging it) is running. A detached one-shot agent's exit code is recorded in `<root>/<session>/agent.json` when it exits (128 + n if signal n ended it, as when `session stop` stops it).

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

Commit everything before `session done`: the Curator merges commits only, and uncommitted changes are lost when the session is closed. Commits get a `Loop-Session:` trailer from the session branch, added by the hooks `10km init` generates; each session worktree uses them, and they then run your own hooks. Commits made in `central/` run only your own hooks.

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

`doctor` only looks commands up, on the `PATH` agents get, running no agent or gate;
it exits 1 if a check fails. A `warn` doesn't fail: without `AGENT_PATH` it warns and
gives a line for `host.env` that pins agents' `PATH` to your shell's.
`launch-test` starts a real agent through `LAUNCHER`, as the Dispatcher would, in a
temporary directory (kept) with its own `LOOP_ROOT` and `MSM_DB`, and prints the
exit code, time and log (`--timeout SECONDS`, default 600). `10km gate` waits until
the gates finish and keeps its logs in `<root>/.10km/evidence/operator/`; such a
run never counts as a session's gate. Each finished gate run adds a line to
`gates.jsonl` in its evidence directory (session, repo, command, exit status, start,
end and seconds), which the Auditor reads.

### Over MCP

`10km mcp [--read-only]` serves the loop's state as an MCP server on stdin and
stdout, for mtv's console or any MCP-capable agent. The requirements are in
[requirements-mcp.md](requirements-mcp.md).

**Running it.** It finds its loop from where it is installed and reads host.env and
config.env itself, so a client sets no `PATH` or `LOOP_ROOT` and sources nothing; it
just runs the command, with stdio as the only transport:

| Loop | Command |
|---|---|
| local | `<root>/central/loop/bin/10km mcp` |
| container | `docker exec -i <name> /home/monkey/loop/central/loop/bin/10km mcp` |
| remote | `ssh <host> docker exec -i <name> /home/monkey/loop/central/loop/bin/10km mcp` |

`-i` keeps stdin open; without it the server sees stdin closed and exits at once. Its
stdout carries MCP messages only; logs go to stderr. It exits when stdin closes, once
it has answered the requests it had read. Add `--read-only` to serve the read tools
only.

**Protocol.** MCP revision 2026-07-28 and no other: newline-delimited JSON-RPC 2.0,
stateless (no `initialize` or `ping`), with the methods `server/discover`,
`tools/list` and `tools/call`. Every request carries
`io.modelcontextprotocol/protocolVersion` and
`io.modelcontextprotocol/clientCapabilities` in its `_meta` (without them: -32602);
`io.modelcontextprotocol/clientInfo` is optional, and its name is the `<client>` in
resolutions (below). A request for another revision gets -32022
(`UnsupportedProtocolVersionError`) with `data: {supported: ["2026-07-28"],
requested}`. Requests may be pipelined: each tool call runs on its own, so a slow
`repos.status` doesn't hold up `loop.changes`, and write tools run one at a time in
the order they arrive. State between calls is in arguments: the `loop.changes` token
and terminal offsets.

**An older 10km.** A 10km from before `mcp` exits non-zero with its usage on stderr,
writing nothing to stdout. A client should treat exactly that, an exit before any
output, as "this loop's 10km needs updating" (merge 10km's `main` into the loop's
branch in an operator session, as in [Create](#create)), not look for a message: this
10km prints `unknown command <name>` for a command it doesn't know, older ones don't.

**Who the caller is.** Whoever started the server, with its environment; the server
has no authentication of its own, so whoever can run it, or `docker exec` into the
container, has its tools. With `LOOP_SESSION` unset the caller is the operator; with
it set, the server acts as that session: the same read tools, and write tools that
run msm as that session under msm's own rules (an expired session can change
nothing, and an agent can't change a stopped loop, so it can't resume it). An MCP
client acting for the operator should start the server with `LOOP_SESSION` unset.
With `--read-only`, the write tools are not listed and calling one is an unknown
tool (-32602), so nothing can change the loop; `sessions.terminal_read` and the other
reads still work.

Its read tools, in the order `tools/list` gives them (each result is JSON in
`structuredContent`, with a one-line text summary; defaults suit an agent's
context, and clients may pass larger limits):

| Tool | Parameters | Returns |
|---|---|---|
| `loop.live` | | the live summary: state, current cycle and tasks, sessions, open escalations and backlog, latest audits, counts and cost, repos |
| `loop.changes` | `since?` | `{token, changed}`: pass the token back as `since` to learn whether to re-read (it changes with loop.db, its WAL, usage.jsonl and dispatch.json, and at least every 15 s; agent.log and terminal.log are not covered) |
| `loop.schema` | | `{user_version, supported, missing}` |
| `cycles.list` | `q?, offset=0, limit=20` | a page of cycles, newest first |
| `cycles.get` | `id` | one cycle, its report, tasks and usage |
| `tasks.get` | `id` | one task, its instructions and report |
| `issues.list` | `type?, status?, severity?, assignee_role?, assigner_role?, q?, offset=0, limit=20` | a page of issues, newest first |
| `issues.get` | `id` | one issue |
| `audits.list` | `limit=20` | `{rows}`: the latest audits |
| `audits.get` | `id` | one audit |
| `sessions.get` | `name` | one session: its record, usage and task; for an operator session, its `kind` (`one_shot`, `interactive`, or null without a detached agent), `exit_code` (the agent's last exit code; null while it runs, before it has run, or when unknown), `cancelled` (true after `session cancel`, with `cancelled_at`, `user` and `branches`: each repo's kept branch and its last commit) and, once closed, `commits`: those on each main branch whose `Loop-Session:` trailer names it |
| `sessions.search` | `role?, cycle?, status?, closed?, from?, to?, q?, offset=0, limit=20` | sessions, open and closed, newest first, with their times, costs and usage (runs, agent time, turns, tokens), and `totals` of cost and credits |
| `sessions.worktrees` | `name, max_commits=50, max_files=200` | per repo, the session's worktree: path, branch, main branch and commit, commits not on main (`ahead`, `behind`), uncommitted files (`git status --porcelain`) and a diffstat since the merge base |
| `sessions.log` | `name, tail_bytes=65536` | the end of its agent.log, as events (a kiro-cli run: only its closing summary, with its credits) |
| `sessions.terminal_read` | `name, offset=0, max_bytes=8192` | `{data, offset, alive, code}`: an interactive session's terminal.log from `offset`, base64, exactly the bytes after it (at most `max_bytes`, up to 1 MB); `offset` to read from next; whether the agent runs; its exit code once it has exited |
| `sessions.timeline` | `from?, to?, limit=500` | session spans (epoch seconds) |
| `metrics.buckets` | `by=cycle\|hour\|day\|month, from?, to?` | task outcomes, cost and credits per bucket |
| `docs.get` | `name=GOALS\|PLAN\|LEARNINGS` | `{name, text}` from `central/loop` |
| `repos.status` | | `{repos}`: each central repo's branch, last commit, uncommitted files, ahead/behind |
| `status.report` | | `10km status`'s `{code, stdout, stderr, secs}` |

`q` is a case-insensitive substring match. An unknown id, or bad arguments (an
argument a tool doesn't take included), give a result with `isError: true` and the
reason. A limit above its cap (500 rows a page, 3000 spans, 2 MB of agent.log, 1 MB
of terminal) is reduced to the cap. On a loop that has never run, the reads that
need loop.db say it has no database yet.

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

With `LOOP_SESSION` set they act as that session, under msm's rules (see *Who the
caller is*). `operator` adds `(by <operator> via <client>)` to the resolution, after
a blank line, the client being the caller's `clientInfo` name (`unknown` without
one). An empty `resolution` or `title` runs nothing. Each returns `{code, stdout,
stderr, secs}`; a non-zero code is an error result with the same fields. A command
still running after 120 s is killed, with the processes it started, and `code` is
null. In 10km's container (`TENKM_CONTAINER=1`), run-loop is the main process, so
`loop.start` refuses.

#### Operator sessions from an MCP client

mtv's console drives [operator sessions](#2-in-an-operator-session-files-and-repos)
with these tools; any client can do the same. Every session they start has an agent
running through `LAUNCHER`, detached from the server, so it keeps running when the
client or the server exits.

- **One-shot**: `sessions.start_one_shot(user, message)`; the result's `stdout` is
  the session name. Follow the agent with `sessions.log(name)` (its agent.log) and
  `sessions.get(name)` (`alive`, `exit_code`).
- **Interactive**: `sessions.start_interactive(user, cols, rows)`, then a loop of
  `sessions.terminal_read(name, offset)`, passing back the `offset` it returns,
  which gives the terminal's raw bytes (base64) and `alive`/`code`. Type with
  `sessions.terminal_write(name, data)` (base64 bytes: `\r` for Enter, `\x03` for
  Ctrl-C, escape sequences for arrows), and resize with
  `sessions.terminal_resize(name, cols, rows)`. Reading from offset 0 replays the
  terminal from the start, so a client can reattach at any time. Once the agent has
  exited (`alive` false, `code` its exit code), `sessions.restart_interactive(name)`
  starts a new one, after a separator line.
- **Both**: `sessions.worktrees(name)` shows each repo's branch, commits ahead and
  behind main, uncommitted files and diffstat. `sessions.stop_agent(name)` stops the
  agent within `KILL_GRACE` and leaves the session's status as it is (closing a done
  session, the Curator also stops an agent still at its prompt); `sessions.done(name)`
  hands its commits to the Curator (uncommitted files are lost);
  `sessions.cancel(name)` ends it unmerged, keeping its branches. Afterwards
  `sessions.get(name)` still answers: `cancelled: true` with `cancelled_at` and the
  kept `branches`, or, once a Curator has merged and closed it, the `commits` on
  each main branch whose `Loop-Session:` trailer names it.

`kind` on `sessions.get` says which it is (`one_shot`, `interactive`, or null for a
session started in a terminal or with `--no-agent`). Under `--read-only` only the
reads are there: `sessions.get`, `sessions.worktrees`, `sessions.log` and
`sessions.terminal_read`.

## Metrics and logs

`10km metrics [--cycle N] [--json]` lists every session the loop still knows of, by cycle and role: its task and outcome, start and duration, commits on main (by `Loop-Session:` trailer) and harness usage (agent time, turns, tokens, cost or credits); then totals per cycle and role. Sessions are closed once curated, not deleted: each keeps its row, with its start and end times and its cost and credits, as the loop's history. The Worker's task, the action log and usage records add outcomes and per-run figures. `--json` gives the same data for agents.

Each session directory holds the agent's `agent.log` and its `prompt.txt` until the session is closed; with `HISTORY_LOGS=on` in `config.env`, closing keeps `agent.log` in the session's record (its last `HISTORY_LOG_MAX` bytes, default 16,384, after a `...` line when cut), for `sessions.log`; a kiro-cli log keeps only its closing summary (the `runFinished` event, its text cut to fit), after the log's non-JSON lines (warnings and errors) when the run didn't succeed, or its end as above if the run never finished. A closed kiro session's summary in `sessions.log` has no credits, time or turns; its credits are on its record. `msm session remove <name>` deletes a closed session's record (the operator only). Usage outlives it in `usage.jsonl` next to the database (`USAGE_LOG`): one JSON line per agent run, with its session, role, cycle and harness, and the figures its harness reports: Claude Code with `--output-format json` (as in the default `LOOP_AGENT`), kiro-cli with `--output-format stream-json` (credits, time, and turns counted from its `turn_end` events). The figures are read from the last 1 MiB of `agent.log`: kiro-cli 3's credits are its own session total, but a run whose log is longer may have its turns and time (and kiro-cli 2's credits) undercounted.

## Recovering from a stop

The Curator stops the loop when there is an open blocking operator escalation: a decision only you can make (reason `blocked`), the project is done (`done`), or the loop has been idle for `IDLE_CYCLE_LIMIT` empty cycles (`idle`). The Dispatcher stops it when it reaches its budget (`budget reached: ...`; see [Budget](#budget)). A stopped loop launches nothing, but its state and worktrees stay as they were. Inspect it:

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

## Troubleshooting

**`command not found` in an agent's log** (`<session>/agent.log`, e.g. `kiro-cli:
command not found`), while the command works in your shell: the agent's `PATH` lacks
it. Agents get the loop's `bin` directories, `<root>/.10km/bin`, then `AGENT_PATH`
from `host.env` (see [Configuration](#configuration)). Find the command with
`command -v kiro-cli` in your shell and add its directory to `AGENT_PATH`, or set
`AGENT_PATH` to your shell's `PATH`. Without `AGENT_PATH` (a loop created before it),
agents get the `PATH` of whatever started `run-loop`, which differs between a login
shell, a non-interactive `ssh` command and cron; `10km doctor` warns and gives the
line to add. Check with `10km doctor` and `10km launch-test`. A change applies to
agents launched after it, including by the next pass of a running `run-loop`; agents
already running keep their `PATH`.
