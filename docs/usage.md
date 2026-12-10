# Using 10km

See the [README](../README.md) for what 10km is and how to run it.

## Create

`10km create <dir> [--agent NAME] [--branch NAME]` makes a loop root from the 10km
checkout it runs from (yours, or your fork's):

- `central/loop` is a clone, on the loop's own branch (default: the loop's name, that
  of `<dir>`). That branch is the curated branch for the loop; `main` keeps following
  upstream 10km.
- Remotes, both fetch only (pushes go to `no-push`): `origin` is where the checkout
  came from; `local` is the checkout. To take 10km's updates, merge `origin/main` or
  `local/main` into the loop's branch in an operator session; `prompts/session.md`
  says how, and agents never push to either. From a shallow source, updates come
  from `origin`, after `git fetch --unshallow origin` once.
- `central/loop/loop.env`, the loop's own settings, is 10km's template, with no gates
  yet (both tiers set empty), committed on the loop's branch (see
  [Settings](#settings)).
- `.10km/config.json`, your settings, gets the preset's agent commands (`--agent`:
  `claude`, `kiro`, `codex`, `pi`, `hermes`), or none, and `AGENT_PATH`, the `PATH`
  agents start with: the loop's `central/loop/bin` (so agents find its `msm`, `10km`
  and `gate`), then the directory of the Python running `10km create` if the
  `python3` on its `PATH` is another one, then the `PATH` it ran with. Run it from
  the shell your agent harness and tools work in.
- `host.env` is for your shell only: `. <dir>/host.env` sets `LOOP_ROOT`, unless set,
  and puts the loop's `central/loop/bin` on `PATH`, and the directory of the Python
  that ran `10km create` if the `python3` on `PATH` is another one. 10km never reads
  it.
- The database is created, so `10km status` and `10km doctor` work before kickoff.

## Kickoff

`10km kickoff` runs the operator's agent (`OPERATOR_AGENT`) in `central/loop`, with
no session, after creating the database. With you, it sets the goals, deliverables,
plan, configuration, gates and prompts, and clones or creates the project repos in
`central/`, each with its curated branch and author in its own git config. It
commits to the curated branches and leaves the loop stopped; when the agent exits,
`10km kickoff` asks whether to start it (`10km start`: the first Planner runs).
`10km kickoff -- "<instructions>"` does it in one shot, and leaves starting to you.
See [prompts/kickoff.md](../prompts/kickoff.md).

To add a repo later, clone it into `central/`, set its `tenkm.curatedBranch` and
author with `git config`, and run `10km init`.

## Settings

Repos and their settings (curated branch, author, remotes) are the git repos in
`central/`, configured with `git config`. Every other setting has one home:

| File | Holds | Changed by |
|---|---|---|
| `defaults.env`, in 10km's code | 10km's defaults, for every 10km setting, as `KEY=value` lines | 10km's updates only |
| `central/loop/loop.env`, in the loop repo | the loop's own settings: `WORKER_GATES`, `VALIDATION_GATES`, `GATE_WAIT`, `CURATOR_CACHE`, `CURATOR_CACHE_VAR`, and the setup the project needs (variables its gates and agents use, such as a tool's location, and additions to `PATH`), sourced as shell into agents' environment at their launch | agents and you, in a session (or kickoff); applies once a Curator merges it |
| `<root>/.10km/config.json` | the 10km settings you set: time-outs, limits, history, `NOTIFY_CMD`, `LAUNCHER`, `BUDGET_TOTAL`, `PROJECT_NAME`, the agent commands, `AGENT_PATH` | you, with `10km config set` or `10km doctor --fix` (agents' sessions are refused) |

A change applies from the next launch of anything: an agent, a Dispatcher pass, a
`10km` command or a gate, even under a running `run-loop` or `10km mcp`. Running
agents keep the environment they were launched with (below), and so their gates;
the `10km` commands they run read the current settings.

10km's own processes (each Dispatcher pass, `msm`, `gate`, `10km` commands, `10km
mcp`) read the settings from the files when they start: `config.json` over
`defaults.env`. The environment sets no setting: a `BUDGET_TOTAL` or `LOOP_AGENT`
you export is ignored (use `10km config set`). It says only which loop it is:
`LOOP_ROOT`, and where its state is: `MSM_DB`, `MSM_LOG` and `USAGE_LOG`, which keep
their defaults (`.10km/loop.db`, with `actions.log` and `usage.jsonl` next to it)
unless the environment sets them. 10km reads no setting from `loop.env`: it is
sourced only when an agent is launched, to build its environment, and its gates
reach `gate` only that way. `loop.env` holds no other 10km setting: `10km doctor`
warns, because there it would do nothing but reach agents' environment. `host.env`
is only your shell's convenience.

`loop.env` is sourced as shell (`bash`, with `set -a`): quote values with spaces or
several lines (`WORKER_GATES="make test"`), as the template does. Put only variable
assignments in it (`NAME="value"`, `$OTHER` allowed, `PATH="/opt/tool/bin:$PATH"` to
add to `PATH`), no commands or command substitutions (`$(...)`): it is sourced at
every launch, and on a time-out 10km stops only the shell it started, not commands
that shell started. Set each gate tier, empty for none: a tier `loop.env` doesn't
set is unset in agents' environment, and `gate` then fails closed (exit 2, saying
so) rather than pass with no gates. If `loop.env` fails, or takes over 10 seconds,
that is a configuration error (the Dispatcher's log; stderr for an operator
session's launch; `10km doctor`): the agent is launched without it, so its gates
are unset and fail closed.

### What agents get

Every agent 10km launches (the Dispatcher's, `launch-test`'s, kickoff's and operator
sessions') gets an environment built at its launch, each step overriding the last:

1. the environment of the command that launches it (for the Dispatcher's agents,
   whatever started `run-loop` or `10km dispatch`), without `WORKER_GATES`,
   `VALIDATION_GATES`, `GATE_WAIT`, `CURATOR_CACHE` and `CURATOR_CACHE_VAR`: the
   gates and the Curator cache come only from `loop.env`, so an exported one never
   reaches an agent;
2. `PATH` = `AGENT_PATH`, if it is set;
3. everything `loop.env` sets or changes, sourced with that `PATH`: its gates, its
   project variables, and `PATH` if it adds to it;
4. for the Dispatcher's agents, what `10km config show` prints: every 10km setting
   at its effective value (`BACKLOG_SIZE`, `BUDGET_TOTAL`, ..., each role's time-out
   as the Dispatcher applies it), so prompts read any of them as `$NAME`, except
   commands, which may hold secrets (`NOTIFY_CMD`, `LAUNCHER` and the agent commands,
   `*_AGENT`), and `AGENT_PATH` (step 2). Operator and kickoff sessions don't get
   these: they read and change settings with `10km config`;
5. the session's variables: `LOOP_SESSION`, `SESSION`, `SCRATCH_DIR` (the
   `scratch` directory in the session's directory, made with the session (and at
   the agent's launch if it is missing), for its scratch files; `gate` gives its gates the same), `LOOP_ROOT`, `MSM_DB`,
   `MSM_LOG`, `USAGE_LOG`, `PROMPT_FILE`, `FIRST_MESSAGE`, `ONE_SHOT`, as the role
   needs (kickoff has no session; for `launch-test`'s agent, `LOOP_ROOT`, the state
   paths and `SCRATCH_DIR` are in its temporary directory).

Nothing is put in front of `PATH` after that: agents find the loop's `msm`, `10km`,
`gate` and `curate-*` through `AGENT_PATH` (which `10km create` starts with the loop's
`central/loop/bin`) or `loop.env`. The settings of step 4 are copies for the agent's
prompts: 10km and `msm` don't read them, and a `10km` command an agent runs reads
the current files. The gates and notification commands an agent runs get its
environment, so `gate` runs the gates it was launched with. To give agents a tool,
add its directory to `AGENT_PATH`, or to `PATH` in `loop.env`. The Dispatcher's own
notification commands, and your `10km notify`'s, run in that process's environment,
without `loop.env`. `10km start` passes `run-loop` your whole environment; run it,
and `10km dispatch`, from your own shell: in a session (`LOOP_SESSION` set) both
refuse, as `run-loop` and the Dispatcher act for you, not for a session. 10km runs
agent commands, gates and notification commands with the `bash` on its own process's
`PATH`, else `/bin/bash`, as `AGENT_PATH` may not hold bash; for `gate` and an
agent's `notify`, which run in the agent's environment, that `PATH` is the agent's.
A gate or notification command that can't be started fails. 10km runs its own
commands (`run-loop` from `10km start`, each Dispatcher pass) with the Python it
runs on, not the `python3` on `PATH`.

Environment variables 10km itself doesn't set (credentials, `AWS_PROFILE`, a proxy)
reach agents and gates only from the environment of whatever starts them: for the
Dispatcher's agents, the shell or service that runs `10km start` (or `run-loop`, or
`10km dispatch` from cron). 10km doesn't read `host.env`, so export them there and
source it before `10km start`, or set them in that service's environment. Keep keys
out of `loop.env`: it is in the loop repo, and agents read it.

### Common settings

`10km config list` shows every 10km setting with its value and where it comes from;
`defaults.env` describes each, `loop.env`'s template the gates. The ones operators usually set:

| Setting | Meaning |
|---|---|
| `WORKER_GATES` | (`loop.env`) Commands Workers run (`gate worker`) before done; one per line, or `repo: command`. Empty: no gates; unset: `gate` fails closed. |
| `VALIDATION_GATES` | (`loop.env`) Commands the Curator runs (`gate validation`); same format. |
| `CURATOR_CACHE`, `CURATOR_CACHE_VAR` | (`loop.env`) A cache for the Curator's gates that outlives its sessions, such as a build's output directory: the directory (relative to the loop root unless absolute, e.g. `.10km/cache/curator`), and the variable `gate` passes it in, which the project's gate scripts read (`CURATOR_CACHE_VAR=PROJECT_BUILD_CACHE`). `gate` creates it; only a Curator's gates get the variable, other sessions' gates run without it, even when it is in their environment (an agent can still reach the directory itself). Gate runs that get it take turns: each holds `<cache>.lock` while it runs. Keep it out of `central/` and the session directories, which 10km's git and session clean-up touch; under `.10km/` is fine. Put there only what the project rebuilds correctly from any worktree path; test outputs stay in the session's scratch. Either empty or unset: no cache. |
| `NOTIFY_CMD` | Notification commands, one per line, run with `TENKM_PRIORITY`, `TENKM_TITLE`, `TENKM_BODY` and `TENKM_PROJECT` set, in the environment of whoever notifies (an agent's, yours, the Dispatcher's). A notification with a key (the Dispatcher's) is sent once: a retry goes only through the commands that failed. Empty: append to `NOTIFICATIONS.md` in the central loop worktree. |
| `LOOP_AGENT` | Agent command for every role, run with `SESSION`, `PROMPT_FILE` and `FIRST_MESSAGE` set. |
| `PLANNER_AGENT`, `WORKER_AGENT`, `CURATOR_AGENT`, `SCHEDULE_AGENT` | Per-role overrides of `LOOP_AGENT`, e.g. to choose a model; `SCHEDULE_AGENT` runs every schedule's runs, the Auditor's included. |
| `OPERATOR_AGENT` | The operator's agent, for kickoff and operator sessions; run with `FIRST_MESSAGE` and, for one-shot instructions, `ONE_SHOT=1`. It doesn't fall back to `LOOP_AGENT`. |
| `AGENT_PATH` | The `PATH` every agent starts with, whatever shell started `run-loop` or the command: the loop's `central/loop/bin` first, then where the harness and tools are. `10km create` sets it; change it when tools move. Unset: agents get the `PATH` of whatever started them. `10km doctor` warns when it is unset or doesn't find the loop's own `msm` and `10km` first; `10km doctor --fix` sets a missing one as `10km create` does, from the `PATH` you run it with. |
| `PROJECT_NAME` | The name in notifications (`TENKM_PROJECT`) and `10km status`. Empty: the first project repo. |

[tenkm/presets.py](../tenkm/presets.py) has commands for Claude Code, kiro-cli, codex, pi and Hermes. There is no default: with no command set, launches fail and `10km doctor` says so. Usage figures (`10km metrics`) come only from harnesses that print them: Claude Code with `--output-format json`, kiro-cli with `--output-format stream-json`. The harness is the program the command runs, after any leading `NAME=value` assignments and wrappers (`env`, `exec`, `command`, `nohup`, `nice`, `timeout`, `stdbuf`) with their options: `exec timeout 1h env X=1 claude ...` is Claude Code.

### `10km config`

`10km config` reads every setting and changes yours without a session or a merge:
your settings are in `<root>/.10km/config.json`, outside the repos, so a change
applies to whatever is launched next (a command, a Dispatcher pass, an agent),
whether the loop runs or is stopped; running agents keep the values they started with.

```sh
10km config get budget.total        # the effective value and where it comes from
10km config set budget.total 120    # write it to .10km/config.json
10km config unset budget.total      # remove it from config.json: back to its default
10km config list                    # every setting, as `get` shows it
10km config show                    # the settings agents get, NAME=value, for a shell
```

A key is a setting's name (`BUDGET_TOTAL`) or its dotted lower-case form (`budget.total`, dots for underscores). `get` and `list` show each value with its source, `config.json` or `defaults.env`, with the file's path; they work for anyone (operator sessions read settings with them). For a gate setting, `get` says it is in `loop.env`, and for a state path that it comes from the environment: 10km reads neither as a setting. `show`, also open to anyone, prints what the Dispatcher's agents get in their environment ([What agents get](#what-agents-get), step 4), one setting per line, as `NAME=value` at its effective value (time-outs and `MAX_TASKS_PER_CYCLE` as the Dispatcher applies them), shell-quoted and without its source, so `eval "$(10km config show)"`, or sourcing its output saved to a file, sets exactly those values, values over several lines included. It leaves out commands, which may hold secrets (`NOTIFY_CMD`, `LAUNCHER`, every `*_AGENT`), and `AGENT_PATH`: `list` shows those. `set` and `unset` are yours: from an agent's session (`LOOP_SESSION` naming a non-operator session) they are refused. That is a check of the session, as msm checks its callers, not a security boundary: an agent running as your user can write the file. `set` refuses the loop's own settings (change `loop.env` in a session), the state paths and unknown keys. Writes are atomic (a temporary file renamed over `config.json`), and the file is mode 0600: it is yours, and may hold `NOTIFY_CMD`'s webhook. `msm` reads one setting, `MAX_TASKS_PER_CYCLE`, from the files as `10km` does (from the loop `LOOP_ROOT` names), and warns on stderr, using the default, when `config.json` can't be read. Settings in `config.json` that `set` wouldn't accept (put there by hand) are ignored and reported; `unset` or `10km doctor --fix` removes them. A `config.json` that can't be read is ignored and reported (`10km doctor`, the Dispatcher's log), and `set` refuses to replace it until you fix or remove it.

### Budget

`BUDGET_TOTAL` caps what the loop spends; empty (the default) is no budget. Its unit is chosen from the usage log (`usage.jsonl`): credits if any run reported credits (kiro-cli), else dollars (Claude Code's `total_cost_usd`). The two are never added: in a loop with both, only credits count, so a loop whose runs reported dollars switches to credits at its first run that reports credits, and `10km status` then says that dollars are not counted. Spend is the total over every run in the usage log, the operator's included; a run counts once its agent has exited and its usage is recorded. Stopping the loop doesn't stop running agents (use `10km pause --now` for that), so the loop can go past the budget by what they spend.

Each Dispatcher pass checks it:

- At 90% of the budget, it raises a high escalation to you, `Budget nearly reached: 108 of 120 credits spent (90%)`, once for each budget total: resolving it doesn't bring it back, and raising the total allows one at the new total's 90%.
- At the budget, it stops the loop (reason `budget reached: ...`; a loop already stopped keeps its first reason), raises a blocking escalation to you, `Budget reached: 123.4 of 120 credits spent`, unless one is open, and notifies you (critical) once for it. This happens whether or not the loop is stopped, and `10km resume` is refused while the escalation is open.

Only issues assigned to you that the Dispatcher raised (no `assigner_session`), with those titles, count. If the check itself fails, the pass goes on and the Dispatcher notifies you once.

To go on, raise or remove the budget first, then resolve the escalation and resume (resolving it while spend still reaches the budget only brings a new one):

```sh
10km config set budget.total 200    # or: 10km config unset budget.total
msm issue update <id> '{"status": "resolved", "resolution": "Budget raised to 200"}'
10km resume
```

`10km resume` is refused while the escalation is open. If you resolve it before raising the budget, the next pass raises a new one; if you resume between the two, the next pass stops the loop again, with a new escalation. A `BUDGET_TOTAL` that isn't a number above 0 isn't checked: the Dispatcher notifies you once, and `10km status` says so. `10km status` shows the budget when one is set: `Budget: 108 of 120 credits spent (90%)`.

### Launch backoff

An agent that can't start (lapsed credentials, a broken agent command) dies soon after each launch, or its launch fails (say, on a repo without its curated branch), or a run always hangs until its time-out, and the Dispatcher would relaunch it every pass. Instead, each strike of a role (a launch that failed, or a session that ended without being done) holds that role's launches for a while after it: `LAUNCH_BACKOFF` seconds (default 30), doubled for each earlier strike of the role in a row (counted by when they ended, with no done session of the role between them). With the defaults:

| Strike in a row | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 |
|---|---|---|---|---|---|---|---|---|
| Hold after it | 30 s | 1 min | 2 min | 4 min | 8 min | 16 min | 32 min | the loop stops |

about an hour of holds in all, plus the time the failing sessions ran. At the `LAUNCH_STRIKE_LIMIT`th strike in a row (default 8) the Dispatcher stops the loop, with a reason naming the role and its strikes, and notifies you (critical); for a schedule's role it disables the schedule instead (`msm schedule update <name> '{"enabled": true}'` once fixed), and the loop runs on. The other roles launch as usual. A hold only delays the role's later launches; the sessions that struck, and their tasks, are handled as without it: a Worker's task expires, the cycle moves on to curation, and the Curator recovers the work. A session of the role that is done ends the streak, and `10km resume` ends every streak. It logs `launch <role> held: <n> strikes, retry after <time>` in `.10km/run-loop.log` each pass it holds. A schedule is a role, so one whose runs keep failing holds back only its own runs. Fix the cause (the notice, or the newest session's `agent.log`), then resume. `10km config set launch.backoff 0` turns the holds off, `launch.strike.limit 0` the stop.

The other settings, each described in `defaults.env`: `SESSION_TIMEOUT` (and per-role `PLANNER_TIMEOUT` etc., `SCHEDULE_TIMEOUT` for schedules' runs), `MAX_TASKS_PER_CYCLE` (tasks per cycle, default no limit), `MAX_CONCURRENT_AGENTS` (agents the Dispatcher runs at once, a due schedule's run first; operator sessions don't count), `BACKLOG_SIZE`, `DISPATCH_INTERVAL`, `KILL_GRACE`, `START_GRACE`, `LAUNCHER`, `HISTORY_LOGS`, `HISTORY_LOG_MAX`, `BUDGET_TOTAL` and the launch backoff's `LAUNCH_BACKOFF` and `LAUNCH_STRIKE_LIMIT` (`10km config set`); `GATE_WAIT` (how long `gate` waits before exiting 3, default 540; keep it under the agent's tool-call limit; `loop.env`); `MSM_DB`, `MSM_LOG` and `USAGE_LOG` (where the state is, not settings: the environment). When the Auditor and other scheduled work run is not a setting: see [Schedules](#schedules).

## Schedules

A schedule runs an agent session on its prompt at its times. Schedules are kept in the loop's database, with `msm schedule`, and agents may create and change them as you can (with the same trust as the gates in `loop.env`): an Auditor tuning its own times, say. 10km ships one, `auditor`, which `msm init` creates daily at 07:00 UTC; it can be changed or disabled, not removed. For scripts, use the host's own cron.

```sh
msm schedule list                                  # every schedule, with when it is next due
msm schedule get auditor
msm schedule update auditor '{"times": ["30 6 * * 1-5"], "timezone": "Europe/Oslo"}'
msm schedule create '{"name": "<name>", "times": ["@daily"], "prompt": "prompts/<name>.md"}'
msm schedule update <name> '{"enabled": false}'
msm schedule remove <name>
10km schedule run <name>                           # once, now
```

A schedule's fields:

- `name`: lower case, `[a-z][a-z0-9-]*`, unique; not `planner`, `worker`, `curator`, `operator` or `all` (filters' "any"). A schedule's name is a role, its runs': issues can be assigned to it as to the Planner (`"assignee_role": "auditor"`), and it can't be removed while open issues are assigned to it. Runs are sessions named `schedule-<name>-<n>-<random>` (Auditor sessions from before schedules keep their `auditor<n>-<random>` names).
- `times`: a list, any of which fires: 5-field cron expressions (`minute hour day-of-month month day-of-week`, with numbers, `*`, lists, ranges and steps; Sunday is 0 or 7; a day matching either day field matches, but when one of them starts with `*` (`*`, `*/2`) this switches from OR to AND, as in Vixie cron; an expression that never fires, such as `0 0 30 2 *`, is refused), `@hourly`, `@daily`, `@weekly`, `@monthly`, and `@cycles N`, every N curated cycles.
- `timezone`: the IANA zone `times` are read in, e.g. `Europe/Oslo`; null is UTC.
- `prompt`: its prompt file, relative to the loop repo.
- `timeout`: seconds; its runs' time-out instead of `SCHEDULE_TIMEOUT` (else `SESSION_TIMEOUT`).
- `enabled`: true or false (default true).
- Set by msm and the Dispatcher only: `due_at`, when it next runs; `last_session`, its last run, whose session has its start, end, cycle and status (how it went); `created_at`. Re-enabling a schedule makes it wait for its next time.

msm checks times and zones, and sets `due_at` to the next time on create and whenever `times` or `timezone` change, so a new schedule waits for its first time. A schedule is due once `due_at` has passed; when the Dispatcher starts a run it sets `due_at` to the next time after the start, so a time missed while the loop was stopped runs once, with no backfill. `@cycles N` has no clock time: the Dispatcher makes it due once the loop's cycle is N past its last run's (a run's session has the loop's cycle when it started), or, before its first run, N past the cycle it was created in.

How runs start: at most one run of a schedule is open at a time (until its session is closed), and at most one schedule's run starts per Dispatcher pass, the longest overdue first; it takes a free place before the Curator and the phase's role, so at `MAX_CONCURRENT_AGENTS=1` a due audit runs before curation. A schedule whose runs keep failing (or timing out) is held by the launch backoff, as any role is (see [Launch backoff](#launch-backoff)), so it can't take every free place; one that can't start (held, or at the agent limit) doesn't hold up the next.

A run is an agent session, as the Planner or the Auditor is: worktrees and a branch in every repo, the common prompt and the schedule's prompt file as its prompt, `SCHEDULE_AGENT` (else `LOOP_AGENT`) as its agent command. Its prompt's `Role:` line names its role, so it finds the issues assigned to it. The Curator merges its work as it merges operator sessions. It starts only while the loop runs, and only once its file is in the curated loop worktree (`central/loop`): until then it waits, still due (`10km doctor` warns about it). Create a schedule in an operator session: write the file on the session's branch and run `msm schedule create`; it runs once the Curator has merged the session.

A run's output is what any session's is: its commits (merged by the Curator), the issues it raises, and its `agent.log`; its sessions are its role's (`msm session list '{"role": "<name>"}'`). An issue assigned to a schedule waits for its next run: it doesn't make the schedule due, and while the schedule is disabled it waits (`10km doctor` warns, and `10km status` says so).

`10km schedule run <name>` makes a schedule due now (`msm schedule due <name>`) and wakes run-loop (`SIGUSR1`), so the next pass comes at once. The other rules still apply: an open run is waited for, and a prompt waits for the loop to run. Asking twice before it starts gives one run; after it, the schedule keeps its times. `10km status` lists the schedules, with when each is next due and how its last run went.

## Interacting with a loop

There are two ways to act on a running loop: change its state directly with `msm`, or work in an operator session. Use `msm` for decisions and bookkeeping; use a session for anything that changes files in a repo. Both are for the operator, or an agent acting for the operator.

Run the commands from your own shell, with `LOOP_ROOT` and `PATH` set as in [Run it on a host](../README.md#run-it-on-a-host); in the container both are set already. Unset `LOOP_SESSION`: msm treats a set `LOOP_SESSION` as an agent's session.

```sh
10km status               # phase, cycle, Dispatcher, budget, tasks, sessions, issues, schedules, repos
10km status --json        # the same, as JSON (below)
10km version              # 10km's version and the 10km commit the loop runs
```

For example:

```
10km loop, Nov 15 19:47 CET
Loop: running, phase curate, cycle 1
Dispatcher: last pass 19:46, 40s ago (ok); run-loop running (pid 4120)

Cycle 1 (open, planned 19:35, 12m ago):
  PH1: DEL2 (status report) and DEL3 (small bugs)
  done  msm-fixes       cycle1-worker1-uru425rs
  done  dispatch-fixes  cycle1-worker2-bhuva5n5

Active sessions: 1
  cycle1-curator-y7hgc9yb  started 19:47  running for 25s of 1h  pid 20940
Waiting to be curated or closed: 3
  cycle1-planner-48y3tkot  started 19:33  ran 4m   done
  cycle1-worker1-uru425rs  started 19:36  ran 8m   done
  cycle1-worker2-bhuva5n5  started 19:36  ran 10m  done

Open escalations to the operator: 1
  issue3 [blocking] Pick a licence  raised 19:35, open for 12m
Other open issues: 3
  curator: 1 escalation
  planner: 2 backlog
Answered, for the operator to resolve: 0
Schedules: 1
  auditor: due Nov 16 08:00, last 08:00, 11h47m ago (done)

Repository  Branch  Commit   When     Message
loop        myloop  47b55b0  0s ago   Kickoff: goals, plan and settings
10km        main    e6075ca  54m ago  Metrics: skip trailer values with control characters

10km 0.4.0 (e6075ca)
```

Times are local (`TZ`, else the system zone), with the zone in the first line. A session or an open escalation shows when it started and how long it has lasted (an active session against its role's time-out; an operator's has none); a plan, a pass, an answer or a schedule's last run shows when it happened and how long ago; a schedule also shows when it is next due (`disabled`; `due after cycles` with only `@cycles N`) and its last run's status. It lists four of the open escalations to you, the open issues assigned to you whatever their type: the highest severity first (blocking, high, low), then the most recent, with the rest counted by severity (`and 6 more: 2 blocking, 3 high, 1 low`); it counts the other open issues by the role they are assigned to and their type; it lists four of the issues you raised that are answered, for you to act on and resolve (`"status": "resolved"`), the same way by their answer. Issues are named by their number, `issue3`. `msm issue list` has the rest. Free text is cut with `...` to keep the report about a page: stop reasons and cycle headlines at 120 characters, cycle reports at 300, task names at 40, issue titles at 80, commit subjects at 72. With a budget set, a `Budget:` line follows the Dispatcher's (see [Budget](#budget)). The last line is `10km version`'s: the 10km version and the 10km the loop runs, as the newest commit of 10km's `main` that the loop repo's curated branch includes (the 10km it was created from or last merged; the loop branch's own commits are under Repository). In a 10km checkout on `main` it is `HEAD`; code on a branch `main` hasn't merged shows only the commit where it left `main`, so unmerged changes aren't visible in it. It is `(unknown)` when git is missing or can't read the checkout (dubious ownership, for one), or when the checkout has no `main` (local or a remote's).

Agents raise escalations as issues for the Planner, Curator, Auditor or you; any open issue assigned to you is an escalation to you. The loop notifies you only of blocking escalations to you and fatal errors, through `NOTIFY_CMD`. Test it with `10km notify <title> [body]`.

### Status as JSON

`10km status --json` prints the same report as one JSON object, for programs such as mtv; over MCP it is the read tool `status.get`. Times are ISO 8601 in UTC, to the second (`"2026-11-15T18:47:10Z"`), or null when unknown; durations are whole seconds. Nothing is formatted for reading except `budget.error` and what agents and git wrote (titles, headlines, reports, commit subjects); how long ago something happened is `generated_at` minus its time. Fields are added over time; `format` changes only when one is renamed, removed or changes meaning. It is compact, one line, unless stdout is a terminal, where it is indented.

The JSON has the same content and cuts as the text report. Without a database, `10km status` prints nothing on stdout and exits non-zero, saying so on stderr.

```
{
 "format": 3,                       the shape's version (2: escalations by assignee, other_issues, no empty_cycles;
                                    3: schedules where audits were)
 "project": "proj",                 PROJECT_NAME, else the first project repo
 "generated_at": "2026-11-15T18:47:10Z",
 "version": {"tenkm": "0.4.0", "commit": "e6075ca"},   as `10km version`; commit null: unknown
 "loop": {"stopped": false, "reason": null, "phase": "curate", "cycle": 1},
 "dispatcher": {
  "last_pass": {"finished_at": "2026-11-15T18:46:30Z", "result": "ok"},   null: none recorded
  "run_loop": {"running": true, "pid": 4120},                             pid null: not known yet
  "overdue": false,                 passes overdue on a loop that isn't stopped
  "interval_secs": 60},             DISPATCH_INTERVAL
 "budget": {                        null without BUDGET_TOTAL
  "valid": true, "error": null,     valid false: BUDGET_TOTAL isn't a number above 0, error says why
  "source": "config.json", "total": 120, "spent": 108, "unit": "credits",   or "dollars"
  "percent": 90, "dollars_not_counted": false},   true: credits count, some runs reported dollars
 "cycle": {                         the current cycle, null before the first
  "id": 1, "status": "open", "planned_at": "2026-11-15T18:35:00Z",
  "headline": "PH1: ...", "report": null,
  "tasks": [{"id": "3f2b9c1e-8a4d-4e7b-9c21-5d6f0a1b2c3d", "shortname": "msm-fixes", "status": "done",
             "session": "cycle1-worker1-uru425rs"}]},
 "sessions": {
  "active": [{"name": "cycle1-curator-y7hgc9yb", "role": "curator", "cycle": 1,
              "started_at": "2026-11-15T18:46:45Z", "running_secs": 25,
              "timeout_secs": 3600,          null for an operator session (none)
              "handle": "process:20940:...", "pid": 20940}],   pid: a process launcher's
  "inactive": [{"name": "cycle1-planner-48y3tkot", "role": "planner", "cycle": 1,
                "status": "done", "started_at": "2026-11-15T18:33:00Z",
                "ended_at": "2026-11-15T18:37:00Z", "ran_secs": 240}]},   waiting to be curated or closed
 "escalations": [{"id": 3, "type": "escalation",   open, assigned to the operator, any type:
                  "severity": "blocking",                at most 4: highest severity,
                  "title": "Pick a licence",             then most recent, first;
                  "created_at": "2026-11-15T18:35:00Z",  id: the issue's number
                  "open_secs": 730}],
 "escalations_more": {"blocking": 0, "high": 0, "low": 0},   the rest, by severity
 "other_issues": [{"assignee_role": "curator", "type": "escalation", "count": 1},   the other open
                  {"assignee_role": "planner", "type": "backlog", "count": 2}],    issues, counted by
                                    assignee_role (null: none) and type, sorted by both
 "answered": [{"id": 2, "type": "escalation", "severity": "low",   raised by the operator,
               "title": "...", "answered_at": "..."}],   answered: at most 4, as escalations
 "answered_more": {"blocking": 0, "high": 0, "low": 0},     the rest, by severity
 "schedules": [{"name": "auditor", "enabled": true,   each schedule, by name
                "due_at": "2026-11-16T07:00:00Z",      next due; null: only @cycles N
                "last_at": "2026-11-15T07:00:00Z",     its last run's start, and its
                "last_status": "done",                 session's status (null: none)
                "open_issues": 0}],                    open issues assigned to it
 "repos": [{"name": "loop", "branch": "curated-branch",   each repo's curated branch ("": unset)
            "commit": "47b55b0",                          and its latest commit;
            "committed_at": "2026-11-15T18:47:10Z",       commit, committed_at and
            "subject": "Kickoff: goals, plan and settings"}]   subject null: no commits
}
```

### 1. With msm: state only

`msm` changes the database at once: no session, no merge, no Curator pass. It never touches files or git, so it can't change goals, prompts, code or `docs/requirements.md` directly.

**Answer an escalation.** List what is waiting for you, read it in full, then record your decision as the resolution:

```sh
msm issue list '{"status": "open", "assignee_role": "operator"}'
msm issue get <id>
msm issue update <id> '{"status": "answered", "resolution": "<your decision>"}'
```

Every open issue assigned to you is an escalation to you, whatever its type; a blocking one stops the loop until you answer it. An issue's id is its number, `12`; the loop writes it as `issue12`, and `msm issue get issue12` takes that too.

Write the resolution as an instruction: what you decided, and what the loop should do now. An issue goes open, answered, resolved: the role that raised it (its `assigner_role`) reads your answer, acts on it (a plan change, a backlog item, a task) and resolves it. An escalation with no `assigner_session`, such as the Dispatcher's, has no role to follow up: resolve it yourself (`"status": "resolved"`).

**Create a backlog item.** The Planner turns open backlog items into tasks:

```sh
msm issue create '{"type": "backlog", "title": "<one line>",
  "description": "<what you want, and why>", "assignee_role": "planner",
  "severity": "low|high|blocking", "urgent_if": "<when it becomes urgent>"}'
```

Search first (`msm issue list '{"status": "open"}'`) and update a similar item instead of adding another. Give each item one scope: the title names the work, the description says when it is done (its Definition of Done); the Curator resolves it once a merged task has done that. An issue's `type` is a free label, never empty; the loop's prompts use `backlog` and `escalation`. Say in the description if you approve a change that would otherwise need you, such as a change to `docs/requirements.md`.

**Start, pause, resume and stop.**

```sh
10km start                  # start run-loop unless one runs; start or resume the loop
10km pause [--now] [reason] # stop the loop: the Dispatcher launches nothing new
10km resume                 # continue a stopped loop from its phase
10km stop [--now]           # stop the loop and run-loop
msm loop get                # stopped or not, the reason, phase and cycle
```

Without `--now`, running agents finish their work: msm accepts their changes (a Planner's cycle, a Curator's pass, tasks, issues, schedules, marking their sessions done) and moves the phase as usual, but the Dispatcher launches no new agent until you resume, then the next phase's; with it, they and their gate runs are stopped and their sessions expired (operator sessions are left alone). After `pause` the Dispatcher still runs, so it expires timed-out sessions and records usage; after `stop` nothing does until `10km start`. `run-loop` logs to `<root>/.10km/run-loop.log`; only one runs per loop. In the container `run-loop` is the main process, so `10km stop` ends the container: use `pause` there.

`run-loop` is optional: anything that runs `10km dispatch` every `DISPATCH_INTERVAL` seconds will do, such as cron (`* * * * * LOOP_ROOT=<root> <root>/central/loop/bin/dispatch >> <root>/.10km/dispatch.log 2>&1`), a systemd timer or launchd. Then use `pause` and `resume`, and start or stop the scheduler yourself. `10km status` shows the last Dispatcher pass, and flags it OVERDUE when passes stop coming while the loop runs.

`10km start` initialises a loop that has never been initialised or run, and starts one that has never started (`msm loop start`, phase plan); `10km resume` is `msm loop resume`, and `10km pause` is `msm loop stop` with a reason. A stopped loop keeps its state and worktrees. Agents can't restart it: msm refuses loop changes from agent sessions while the loop is stopped. `10km resume` is refused while a blocking escalation assigned to you is open; answer it first.

### 2. In an operator session: files and repos

An operator session is a session like an agent's: its own directory, `<root>/operator-<username>-<suffix>/`, with a worktree of every repo on a branch of the same name. Changes made there reach the curated branch the way agents' work does: when the session is marked done, the next Dispatcher pass launches a Curator, whatever the phase, which merges and validates it. Operator sessions never time out. The Curator escalates rather than drop operator work.

Use a session to change goals, the plan, prompts, `loop.env`, `docs/requirements.md` or code. Don't edit or commit in `central/`: those worktrees belong to the Curator.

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

Write one-shot instructions to be complete: what to change, in which repo, what is approved (for example a `docs/requirements.md` change), which escalations to answer and with what decision, "mark the session done" at the end (or run `10km session done <session>` yourself), and "do not resume the loop" if the loop should stay stopped. For long instructions, put them in a file and pass `"$(cat file)"`. Start one session per topic, after the previous one is done; two sessions that change the same files conflict when the Curator merges them. A status report ([prompts/status.md](../prompts/status.md): state, deliverables, recent cycles, the last audit (the newest Auditor session's report), cost and open escalations) changes nothing but marking its session done.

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
10km doctor                    # tools, repos, database, settings, agents, gates, schedules: ok or FAIL
10km doctor --fix              # first fix what it safely can, and say what it did
10km launch-test [role]        # launch a role's agent with a trivial prompt (default: worker)
```

`doctor` only looks commands up, on the `PATH` agents get, running no agent or gate;
it exits 1 if a check fails. A `warn` doesn't fail: it warns without `AGENT_PATH`, when
the `PATH` agents get doesn't find the loop's own `msm` and `10km` (in
`central/loop/bin`), when `loop.env` sets 10km settings or session variables (10km
doesn't read them there; they only reach agents), when it doesn't set a gate tier
(`gate` then fails closed), and when `config.json` holds ones `set` doesn't accept
(ignored), when an enabled schedule's prompt file isn't in `central/loop`, and
when a disabled schedule has open issues assigned to it; a `config.json` that can't be read, or a `loop.env` that can't be
sourced, fails. It looks up the gates `loop.env` sets. `doctor --fix` (yours: refused from an agent's session) fixes, then
checks: it sets a missing `AGENT_PATH` as `10km create` does (the loop's
`central/loop/bin`, then the `PATH` you run it with), removes from `config.json` what
`set` doesn't accept, sets a missing curated branch (`tenkm.curatedBranch`, to the
branch checked out in central; on a detached HEAD the check still fails, giving the
`git config` command that sets it) and hooks, as `10km init` does, and, run as the
loop's own 10km, removes the setting's old name left by an upgrade (which `doctor` warns
of). It creates a missing
database only for a loop that has never been initialised or run; for one that
has, it says so (`check MSM_DB`) and leaves it to you, since a
new, empty database would split the loop's state. `10km init` (which `10km create`
runs) records the database's path in `.10km/database`, so a loop created with its
database elsewhere (`MSM_DB`) and not started yet is caught too, and the message names
where its database was created. To start over with a fresh, empty database on purpose (the loop's cycles, sessions, issues and schedules are lost), stop the loop (`10km stop --now`), then remove the database and what says the loop has one: `loop.db` and its `loop.db-wal` and `loop.db-shm` (or the files at `MSM_DB`), `actions.log` (or `MSM_LOG`), `dispatch.json` and `database`, all in `<root>/.10km/` by default; `10km init` then creates a new database. `10km init`, kickoff and `10km start` refuse the same way, and `10km
doctor` reports it as `missing, but this loop has run before: check MSM_DB`. It lists each fix (`fix  ...`, or
`fix  nothing to fix`); the rest (a broken `config.json`, settings in `loop.env`, a
missing agent) is yours to fix.
`launch-test` starts a real agent through `LAUNCHER`, as the Dispatcher would, in a
temporary directory (kept) with its own `LOOP_ROOT`, `MSM_DB`, `MSM_LOG` and
`USAGE_LOG`, and prints the exit code, time and log (`--timeout SECONDS`, default
600). To try the gates, run their commands yourself in the repos' worktrees, with
the setup `loop.env` gives them; agents run them with `gate`. Each finished gate
run adds a line to `gates.jsonl` in `<root>/.10km/evidence/` (session, repo,
command, exit status, start, end and seconds), which the Auditor reads.

### Over MCP

`10km mcp [--read-only]` serves the loop's state as an MCP server on stdin and
stdout, for mtv's console or any MCP-capable agent. The requirements are in
[requirements-mcp.md](requirements-mcp.md).

**Running it.** It finds its loop from where it is installed and reads the loop's
settings itself, so a client sets no `PATH` or `LOOP_ROOT` and sources nothing; it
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
`tools/list` and `tools/call`. Every result's `_meta` has
`io.modelcontextprotocol/serverInfo`, `{"name": "10km", "version": "0.4.0"}`: the 10km
version. Every request carries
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
client acting for the operator should start the server with `LOOP_SESSION` unset;
with it set, `loop.start` and `loop.dispatch` are refused, as `10km start` and
`10km dispatch` are in a session.
With `--read-only`, the write tools are not listed and calling one is an unknown
tool (-32602), so nothing can change the loop; `sessions.terminal_read` and the other
reads still work.

Its read tools, in the order `tools/list` gives them (each result is JSON in
`structuredContent`, with a one-line text summary; defaults suit an agent's
context, and clients may pass larger limits):

| Tool | Parameters | Returns |
|---|---|---|
| `loop.live` | | the live summary: state, current cycle and tasks, sessions, open issues of type `escalation` and of type `backlog`, schedules, counts and cost, repos, and `launch_backoff`: each role with strikes in a row (see *Launch backoff*), `{role, strikes, held_until, limit}`, `held_until` null unless its launches are held, `limit` null for no limit |
| `loop.changes` | `since?` | `{token, changed}`: pass the token back as `since` to learn whether to re-read (it changes with loop.db, its WAL, usage.jsonl and dispatch.json, and at least every 15 s; agent.log and terminal.log are not covered) |
| `loop.schema` | | `{user_version, supported, missing}` |
| `cycles.list` | `q?, offset=0, limit=20` | a page of cycles, newest first |
| `cycles.get` | `id` | one cycle, its report, tasks and usage |
| `tasks.get` | `id` | one task, its instructions and report |
| `issues.list` | `type?, status?, severity?, assignee_role?, assigner_role?, q?, offset=0, limit=20` | a page of issues, newest first; `type` matched exactly, `all` for any |
| `issues.get` | `id` | one issue; ids are integers |
| `schedules.list` | | `{rows}`: every schedule, with its last run's `last_started_at`, `last_ended_at` and `last_status` |
| `schedules.get` | `name` | one schedule |
| `sessions.get` | `name` | one session: its record usage and task; for an operator session, its `kind` (`one_shot`, `interactive`, or null without a detached agent), `exit_code` (the agent's last exit code; null while it runs, before it has run, or when unknown), `cancelled` (true after `session cancel`, with `cancelled_at`, `user` and `branches`: each repo's kept branch and its last commit) and, once closed, `commits`: those on each curated branch whose `Loop-Session:` trailer names it |
| `sessions.search` | `role?, cycle?, status?, closed?, from?, to?, q?, offset=0, limit=20` | sessions, open and closed, newest first, with their times, costs and usage (runs, agent time, turns, tokens), and `totals` of cost and credits |
| `sessions.worktrees` | `name, max_commits=50, max_files=200` | per repo, the session's worktree: path, branch, curated branch and its commit (`curated_branch`, `curated_commit`), commits not on the curated branch and those it lacks (`ahead`, `behind`), uncommitted files (`git status --porcelain`) and a diffstat since the merge base |
| `sessions.log` | `name, tail_bytes=65536` | the end of its agent.log, as events (a kiro-cli run: only its closing summary, with its credits) |
| `sessions.terminal_read` | `name, offset=0, max_bytes=8192` | `{data, offset, alive, code}`: an interactive session's terminal.log from `offset`, base64, exactly the bytes after it (at most `max_bytes`, up to 1 MB); `offset` to read from next; whether the agent runs; its exit code once it has exited |
| `sessions.timeline` | `from?, to?, limit=500` | session spans (epoch seconds) |
| `metrics.buckets` | `by=cycle\|hour\|day\|month, from?, to?` | task outcomes, cost and credits per bucket |
| `docs.get` | `name=GOALS\|PLAN\|LEARNINGS` | `{name, text}` from `central/loop` |
| `repos.status` | | `{repos}`: each central repo's branch, last commit, uncommitted files, ahead/behind |
| `status.report` | | `10km status`'s `{code, stdout, stderr, secs}` |
| `status.get` | | the status report as data: `10km status --json`'s object (see [Status as JSON](#status-as-json)), with the 10km version and commit in `version` |
| `gates.failures` | `cycle?, session?, offset=0, limit=20, tail_bytes=400` | `{rows}`: the latest failed gate runs in the evidence `gates.jsonl` (its last 4 MB: older runs aren't listed), newest first, only a cycle's or a session's when given, after skipping the newest `offset` (for the next page): `session`, its `cycle`, `repo`, `command`, `rc`, `killed`, `started_at`, `ended_at`, `secs`, and the end of its log as plain text, at most `tail_bytes` once in JSON (`log_tail`, `log_truncated`) |
| `host.stats` | | `{load, cpus, cpu, mem_total, mem_available, disk_total, disk_free, at}`: load averages (1, 5, 15 minutes), CPUs, `cpu` as `{busy, total}` CPU time since boot (Linux; CPU use between two readings is the change in `busy` over the change in `total`; steal time, taken by a virtual machine's host, counts as busy), memory and the loop root's file system in bytes, and when read (epoch seconds); null for what the host doesn't report |

`q` is a case-insensitive substring match. An unknown id, or bad arguments (an
argument a tool doesn't take included), give a result with `isError: true` and the
reason. A limit above its cap (500 rows a page, 3000 spans, 2 MB of agent.log, 1 MB
of terminal, 200 gate runs and 64 KB of each one's log) is reduced to the cap. On a loop that has never run, the reads that
need loop.db say it has no database yet.

The write tools run the same commands an operator would, from the server's own
`bin/`, with the server's environment, one at a time:

| Tool | Runs |
|---|---|
| `issues.answer(id, resolution, operator?)` | `msm issue update <id> {"status":"answered","resolution":…}` |
| `issues.resolve(id, resolution, operator?)` | `msm issue update <id> {"status":"resolved","resolution":…}` |
| `issues.update(id, severity?, urgent_if?, assignee_role?)` | `msm issue update <id>` with the fields given, at least one: severity `low`, `high` or `blocking`; `urgent_if` (empty or null clears it); `assignee_role` (msm checks it) |
| `issues.create(type, title, assignee_role, description?, severity=low, urgent_if?)` | `msm issue create`; stdout is the created issue |
| `loop.stop(reason?)`, `loop.kill(reason?)` | `10km pause [reason]`, `10km pause --now [reason]` |
| `loop.resume()`, `loop.dispatch()` | `10km resume`, `10km dispatch` |
| `loop.start()` | `10km start`, detached, so run-loop outlives the server |
| `budget.set(total)` | `10km config set budget.total <total>`, a number above 0: a loop setting, which only the operator changes |
| `schedules.create(name, times, run, timezone?, timeout?, enabled?)` | `msm schedule create` |
| `schedules.update(name, times?, run?, timezone?, timeout?, enabled?)` | `msm schedule update <name>` with the fields given |
| `schedules.run(name)` | `10km schedule run <name>` |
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
one). An empty `resolution`, `type` or `title` runs nothing. Each returns `{code, stdout,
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
- **Both**: `sessions.worktrees(name)` shows each repo's branch, commits ahead of
  and behind the curated branch, uncommitted files and diffstat.
  `sessions.stop_agent(name)` stops the agent within `KILL_GRACE` and leaves the
  session's status as it is (closing a done session, the Curator also stops an agent
  still at its prompt); `sessions.done(name)` hands its commits to the Curator
  (uncommitted files are lost); `sessions.cancel(name)` ends it unmerged, keeping
  its branches. Afterwards `sessions.get(name)` still answers: `cancelled: true`
  with `cancelled_at` and the kept `branches`, or, once a Curator has merged and
  closed it, the `commits` on each curated branch whose `Loop-Session:` trailer
  names it.

`kind` on `sessions.get` says which it is (`one_shot`, `interactive`, or null for a
session started in a terminal or with `--no-agent`). Under `--read-only` only the
reads are there: `sessions.get`, `sessions.worktrees`, `sessions.log` and
`sessions.terminal_read`.

## Metrics and logs

`10km metrics [--cycle N] [--json]` lists every session the loop still knows of, by cycle and role: its task and outcome, start and duration, commits on the curated branches (by `Loop-Session:` trailer) and harness usage (agent time, turns, tokens, cost or credits); then totals per cycle and role. Sessions are closed once curated, not deleted: each keeps its row, with its start and end times and its cost and credits, as the loop's history. The Worker's task, the action log and usage records add outcomes and per-run figures. `--json` gives the same data for agents.

Each session directory holds the agent's `agent.log` and its `prompt.txt` until the session is closed; with `HISTORY_LOGS=on` (`10km config set history.logs on`), closing keeps `agent.log` in the session's record (its last `HISTORY_LOG_MAX` bytes, default 16,384, after a `...` line when cut), for `sessions.log`; a kiro-cli log keeps only its closing summary (the `runFinished` event, its text cut to fit), after the log's non-JSON lines (warnings and errors) when the run didn't succeed, or its end as above if the run never finished. A closed kiro session's summary in `sessions.log` has no credits, time or turns; its credits are on its record. `msm session remove <name>` deletes a closed session's record (the operator only). Usage outlives it in `usage.jsonl` next to the database (`USAGE_LOG`): one JSON line per agent run, with its session, role, cycle and harness, and the figures its harness reports: Claude Code with `--output-format json` (as in the default `LOOP_AGENT`), kiro-cli with `--output-format stream-json` (credits, time, and turns counted from its `turn_end` events). The figures are read from the last 1 MiB of `agent.log`: kiro-cli 3's credits are its own session total, but a run whose log is longer may have its turns and time (and kiro-cli 2's credits) undercounted.

## Recovering from a stop

The Curator stops the loop when there is an open blocking operator escalation: a decision only you can make (reason `blocked`), or the project is done (`done`). A Planner that finds no work can proceed stops the loop itself, without planning a cycle: it raises one blocking escalation, `blocked: ...` or `done: ...`, saying what the loop waits for (your answers to open escalations, each as `issue<id>`; something outside the loop, and what to check; or nothing, the project being done), notifies you and stops the loop (reason `blocked` or `done`). The loop never plans a cycle without tasks. Once you have answered it and resumed, the next Planner plans. The Dispatcher stops it when it reaches its budget (`budget reached: ...`; see [Budget](#budget)). A stopped loop launches nothing, but its state and worktrees stay as they were. Inspect it:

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
it. Agents start with `AGENT_PATH`, which `loop.env` may add to (see [What agents
get](#what-agents-get)); a `PATH` set in `host.env` doesn't reach them. Find the
command with `command -v kiro-cli` in your shell and add its directory to
`AGENT_PATH` (`10km config get AGENT_PATH`, then `10km config set AGENT_PATH
<path>`, keeping the loop's `central/loop/bin` first). Without `AGENT_PATH`, agents get the
`PATH` of whatever started `run-loop`, which differs between a login shell, a
non-interactive `ssh` command and cron; `10km doctor` warns, and `10km doctor --fix`,
run from the shell your tools work in, sets it. Check with `10km doctor` and `10km
launch-test`. A change applies to agents launched after it, including by the next
pass of a running `run-loop`; agents already running keep their `PATH`.

**An agent runs another 10km's `msm`** (or finds none): `AGENT_PATH` doesn't start
with the loop's `central/loop/bin`; `10km doctor` warns. Put it first.

**A gate or agent needs a tool's setting** (`JAVA_HOME`, a licence server, a tool's
directory on `PATH`): put it in `loop.env` in a session; once merged, every agent
launched after it, and the gates it runs, get it.

**An old `python3` on `PATH`**: 10km runs its own commands with the Python it was
started with, so start it with a new one (`/path/to/python3 central/loop/bin/10km
start`, or source `host.env`, which puts the one that created the loop on `PATH`).
Agents run `10km` and `msm` with the `python3` on their `PATH`: put a new one's
directory in `AGENT_PATH` right after the loop's `central/loop/bin` (`10km create`
does, when the `python3` on its `PATH` isn't the one running it).
