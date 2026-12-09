# Ten Thousand Monkeys: Requirements

> Requirement IDs: each requirement carries an ID `Rn`, as `**Rn**` before its
> sentence or list item, or as a trailing `# Rn` inside code blocks. Find them
> with `grep -nwE 'R[0-9]+'`. IDs are stable: new requirements take the next
> unused number, removed numbers are not reused, and nothing is renumbered.

The MCP server (`10km mcp`) and console operator sessions: [requirements-mcp.md](requirements-mcp.md) (IDs `Mn`).

## Agent Roles and Responsibilities
**R1** Workers: Carry out tasks
**R2** Planner: Prepares the next cycle of work by creating tasks
**R3** Curator: Validates all session work and merges accepted work
**R4** Auditor: Inspects the functioning of the loop for possible improvements

## Scripts and Actions
**R5** Kickoff: Set up a loop with goals, deliverables, high-level plan and worker instructions
**R6** Dispatcher: Spawns agents of all roles
**R7** Session: Loop collaboration, interactive or one-shot
**R8** Notification: Send the operator a message
**R9** Escalation: Ask the operator or another agent role for assistance or a decision
**R10** Status: Get a project status report
**R394** `10km status --json` prints the status report as one JSON object, whose schema is in docs/usage.md; its `format` number changes only when a field is renamed, removed or changes meaning. It lists only the open issues assigned to the operator and the answered issues the operator raised, at most four of each, the rest counted by severity, counts the other open issues by assignee role and type, and lists the schedules (R431) (`format` 3); long texts are cut with `...`.
**R399** Without a database, `10km status` exits non-zero with the reason on stderr.

## Git Repositories and File System
**R11** There is one loop repo, and one or more project repos configured at kickoff.
**R12** The loop repo contains its scripts and prompts, the plan, goals, deliverables, LEARNINGS.md.
**R13** The database and action log are at a configured path, outside the repos.
**R14** Each setting has one home: 10km's defaults (`defaults.env`, in 10km's code), for every 10km setting; the operator's settings (`config.json` in the loop's state directory, `<root>/.10km/`), over the defaults; and the loop's own settings (`loop.env` in the loop repo): its gates (`WORKER_GATES`, `VALIDATION_GATES`, `GATE_WAIT`), its Curator cache (`CURATOR_CACHE`, `CURATOR_CACHE_VAR`, R402), and the setup its project needs (variables its gates and agents use, additions to `PATH` included), as variable assignments only, without commands or command substitutions. A 10km command, Dispatcher pass or `msm` reads the 10km settings when it starts, `config.json` over the defaults. The environment sets no setting: it says only which loop it is (`LOOP_ROOT`) and where its state is (`MSM_DB`, `MSM_LOG`, `USAGE_LOG`). `loop.env` is read only to build the environment of an agent 10km launches (R384). **R15** 10km reads `loop.env` from the central loop worktree.
**R383** The defaults change only with 10km itself. Agents and the operator change `loop.env` in a session (or at kickoff, in the central worktree); a change in a session applies once a Curator has merged it into the loop repo's curated branch. The operator changes `config.json` (R371, R391), and agents' sessions are refused, as msm refuses callers it doesn't take changes from (a check of the session, not a boundary against an agent running as the same user); a change applies without a merge, whether the loop runs or is stopped. 10km reads no setting from `loop.env`: whatever it sets, the gates included, reaches agents only through their environment (R384). `host.env` in the loop root is only the operator's shell setup (R343): 10km doesn't read it.
**R338** A settings change applies from the next launch of anything: an agent, a Dispatcher pass, a 10km command or a gate, including those a running `run-loop` or `10km mcp` starts. Running agents keep the environment they were launched with (R384), and so their gates; the 10km commands they run read the current settings, as every 10km command does.
**R384** Every agent 10km launches (the Dispatcher's, `10km launch-test`'s, kickoff's and operator sessions') gets an environment built at its launch, each part overriding the ones before: the environment of the command that launches it, without the loop's own settings (R14); `PATH` set to `AGENT_PATH`, if that is set; everything `loop.env` sets or changes when sourced with that `PATH`, `PATH` and the gates included, so the gates come only from that `loop.env`; for the Dispatcher's and `launch-test`'s agents, the settings `10km config show` prints (R370), so their prompts can read any of them as `$NAME`; and its session's variables (`LOOP_SESSION`, `SESSION`, `SCRATCH_DIR` (its session's scratch directory, R18), `LOOP_ROOT`, `MSM_DB`, `MSM_LOG`, `USAGE_LOG`, `PROMPT_FILE`, `FIRST_MESSAGE` and `ONE_SHOT`, as its role needs; for `launch-test`'s agent, its state paths and scratch directory are in its temporary directory), which `loop.env` doesn't change. 10km puts nothing else on its `PATH`: agents find 10km's commands through `AGENT_PATH` or `loop.env`. The settings in an agent's environment are values for its prompts only: 10km and msm don't read them (R14). The gates and notification commands an agent runs get its environment; other notification commands (the Dispatcher's, the operator's `10km notify`) get the environment of whoever notifies, without `loop.env`. 10km runs agent commands, gates and notification commands with the `bash` on the `PATH` of the 10km process that runs them, else `/bin/bash`, not with the `bash` of the command's own environment; in a process that runs in an agent's environment (`gate`, an agent's `notify`), that `PATH` is the agent's. A gate or notification command that can't be started is a failed gate or a failed send. `10km start` passes `run-loop` its whole environment, and `run-loop` runs each Dispatcher pass without `LOOP_SESSION`, as the operator, whoever started it. Run in a session (`LOOP_SESSION` set), `10km start` and `10km dispatch` refuse with exit status 1, saying to run them from the operator's shell, because `run-loop` and the Dispatcher act for the operator, not for a session.
**R390** 10km runs its own Python commands (`run-loop` from `10km start`, each Dispatcher pass from `run-loop`) with the Python interpreter it runs on, not the `python3` on `PATH`.
**R16** The operator may provide one or more pre-existing project repos for the loop to work on.
**R17** If not, a new project repo is created during kickoff.
**R18** Each session has a directory with git worktrees and a scratch directory, `scratch`, made with the session, for its scratch files.
**R19** Each repo's curated branch is its `tenkm.curatedBranch` git setting: the branch the loop merges into. Every repo must have it: no session is created while a repo lacks it (no other branch stands in), and `10km doctor` fails, naming the repo and how to set it.
**R405** `10km init` sets a repo's `tenkm.curatedBranch` where it is unset, to the branch checked out in the central worktree; rerun, it changes nothing.
**R20** Under normal operation, all worktrees and branches are merged into the curated branch and removed by the Curator.
**R21** If sessions expire, the Curator will attempt to fix them up but stale branches may remain.
**R22** There are central worktrees, each on its repo's curated branch, that the Curator keeps up to date.
**R23** Worktrees are named after the session, with cycle where applicable and role. E.g.
```
root/cycle123-planner-abcd/loop/
root/cycle123-planner-abcd/project-repo1/
root/cycle123-planner-abcd/project-repo2/
root/cycle123-worker1-abcd/loop/
root/cycle123-worker1-abcd/project-repo1/
root/cycle123-worker1-abcd/project-repo2/
root/cycle123-curator-abcd/loop/
root/cycle123-curator-abcd/project-repo1/
root/cycle123-curator-abcd/project-repo2/
root/operator-someone-abcd/loop/
root/operator-someone-abcd/project-repo1/
root/operator-someone-abcd/project-repo2/
root/auditor123-abcd/loop/
root/auditor123-abcd/project-repo1/
root/auditor123-abcd/project-repo2/
root/central/loop/
root/central/project-repo1/
root/central/project-repo2/
```

- **R24** Commit trailers: every agent commit carries a `Loop-Session:` trailer. **R25** The session script or the role prompt sets it. With trailers, the Auditor can attribute work even after branches are gone.
- **R26** Harness sessions: name each coding-harness session after the loop session, or record the harness session name in a trailer. That lets the Auditor join token and time metrics to role and cycle.
- **R403** An agent run's usage is read as its harness reports it, and the harness is the program its agent command runs, after leading `NAME=value` assignments and wrappers such as `env`, `exec`, `nice` and `timeout`, with their options: `X=1 claude ...` and `exec timeout 1h claude ...` both run Claude Code.

### Configuration
- **R27** Database and action log path
- **R28** Launcher and agent commands
- **R29** Session time-outs
- **R30** Max tasks per cycle (default 0, no limit)
- **R329** Max concurrent agents (0: no limit)
- **R400** Launch backoff: the quick deaths that hold a role's launches (0: no backoff), how quick, and the first and longest hold (R401)
- **R33** Backlog size
- **R34** Worker and validation gates
- **R35** Notification action
- **R374** Budget: `BUDGET_TOTAL`, empty for none (R375). Its unit is chosen from the usage log: credits if any run reported credits, else dollars (`total_cost_usd`), so a loop whose runs report dollars switches to credits at its first run that reports credits. Spend is the sum, over every run in the usage log, of the chosen unit's figure; credits and dollars are never added.

**R370** `10km config get|set|unset|list|show` reads and changes settings. A key is a setting's name (`BUDGET_TOTAL`) or its dotted lower-case form (`budget.total`: dots for underscores). `get` prints a setting's effective value and where it comes from: `config.json`, the defaults, or not set; for one of the loop's own settings or a state path, it says that 10km doesn't read it as a setting and where it comes from (`loop.env`, the environment). `list` does the same for every 10km setting. `show` prints every 10km setting except commands, which may hold secrets (`NOTIFY_CMD`, `LAUNCHER` and the agent commands, every `*_AGENT` setting), and `AGENT_PATH` (agents get it as their `PATH`), one per line, as `NAME=value`: its effective value (empty when it isn't set), with `MAX_TASKS_PER_CYCLE`, `SESSION_TIMEOUT` and each role's time-out as the Dispatcher applies them, the value shell-quoted and without its source, so that evaluating or sourcing the output in a shell sets exactly those values, values over several lines included. These are the settings the Dispatcher's agents get in their environment (R384). `get`, `list` and `show` are open to every role.
**R371** `set` and `unset` change `config.json`: `set KEY VALUE` gives the setting its value there, `unset KEY` removes it, returning it to its default. msm reads one setting, the tasks per cycle (R326), as 10km's commands read settings (R14), from the loop `LOOP_ROOT` names (else its own checkout's); when `config.json` can't be read, it warns on stderr and uses the default.
**R372** `set` and `unset` are the operator's: with `LOOP_SESSION` set to a session that isn't an active or done operator session (R87), they refuse with exit status 1. `set` refuses, with exit status 1 and a message saying why: the loop's own settings (R14), saying to change `loop.env`; the state paths (`MSM_DB`, `MSM_LOG`, `USAGE_LOG`), which aren't settings and keep their defaults unless the environment sets them; unknown keys; and a `BUDGET_TOTAL` other than empty or a number above 0.
**R373** `set` and `unset` write `config.json` atomically, under a lock: a temporary file in the same directory, renamed over it, mode 0600. A `config.json` that can't be read or isn't an object of setting names to strings doesn't stop the loop: its settings are ignored, the error is reported as a configuration error, and `set` and `unset` refuse to replace it. Settings in it that `set` doesn't accept are ignored and reported; `unset` removes them.
**R391** `10km doctor` warns, without failing, when `AGENT_PATH` isn't set, when the `PATH` agents get doesn't find the loop's own `msm` and `10km` (in its `central/loop/bin`), when `loop.env` sets a 10km setting or a session variable (which then only reach agents' environment), and when it doesn't set a tier's gates (which then fail closed, R392); it fails when `config.json` can't be read or `loop.env` can't be sourced. `10km doctor --fix`, refused from an agent's session as `set` is, first fixes what it safely can and lists each fix: it sets a missing `AGENT_PATH` as `10km create` does (R341), from the `PATH` it was started with, removes from `config.json` the settings `set` doesn't accept, and records missing branch settings and hooks, creating the database only for a loop that has never been initialised or run (R342): otherwise it reports the missing database. Then it checks as `10km doctor` does.
**R392** When `loop.env` can't be sourced at an agent's launch (it fails, or takes over 10 seconds), that is a configuration error, reported as other configuration errors are (the Dispatcher's log; stderr for the operator's commands); the agent is launched without what it would set, and so without gates (R384). `gate` reads a tier's gates from its environment only: when they are unset there, whatever the cause, it fails closed, exiting 2 with a message saying so and running no gate; set but empty, the tier has no gates and passes.
**R402** A loop may keep a cache for its Curator's gates, named in `loop.env`: `CURATOR_CACHE`, a directory (relative to the loop root unless absolute), and `CURATOR_CACHE_VAR`, the variable the gates read it from. In a Curator's session, `gate` runs the gates with that variable set to the directory, creating it; in every other session, with that variable unset, even when the agent's environment sets it. With either empty or unset there is no cache. Gate runs that pass the cache run one at a time. A `CURATOR_CACHE_VAR` that isn't a variable name, or that names `PATH`, a session's variable or one of these two settings, is ignored with a warning; a cache directory that can't be created fails the gate.

## State Machine
**R36** Loop state is managed through a deterministic script with atomic transactions.
**R37** The state machine manages only the database. **R38** It does not touch files or git.
```bash
msm init  # R39
msm loop start|resume  # R40
msm loop stop <reason>  # R41
msm loop get  # R42
msm loop update <json>  # R43

msm session create <role> [username] [--kind one_shot|interactive] -> {session}  # R44
msm session update <name> <json>     -> {session}  # R45
msm session get <name>               -> {session}  # R46
msm session list [filter]            -> [sessions]  # R47
msm session done|expired <name>  # R48
msm session remove <name>  # R49

msm task get|remove <id> | --session <name>  # R50
msm task update <id> | --session <name> <json>  # R51
msm task list [filter]  # R52

msm cycle create|curate {json}  # R53
msm cycle get|list|update|remove ...  # R54

msm issue get|list|create|update|remove ...  # R55
msm schedule create|get|list|update|remove|due ...  # R433
```
**R56** Create calls take a string or JSON input and return a JSON representation of the created resource, or an error code and message.
**R57** Update calls take a JSON input with the fields to be changed, and return a JSON representation of the updated resource, or an error code and message. **R58** Fields are cleared with null.
**R59** Get and remove take an id. **R60** List takes an optional filter: a JSON object matched against fields, e.g. `{"status":"open"}`.
**R61** `loop update` cannot change `phase`, `stopped`, `current_cycle` or `last_issue`.
The state machine returns exit status:
- **R62** 0 for success
- **R63** 1 (EINVAL) for invalid arguments
- **R64** 2 (EPERM) if preconditions are not met
- **R65** 3 (ENOENT) if a resource is not found

### Side effects:
1. **R66** Creating a Worker session claims the first waiting task: sets `session`, `started_at`, `status: active`.
2. **R67** Updating a Worker session to done|expired sets its task to the same status and sets `done_at`.
3. **R68** Closing a Worker session whose task is still `active` returns that task to `waiting`, clearing `session` and `started_at`.
4. **R69** `cycle create` requires phase = plan, whether or not the loop is stopped (R380). **R70** It increments the cycle and creates the tasks. **R71** If phase = plan and the current cycle is open, it replaces that cycle and its tasks instead.
5. **R73** `cycle curate` closes the cycle and its tasks.
6. **R74** `loop start` sets stopped = false, reason = null.
7. **R75** `loop resume` sets stopped = false, reason = null.
8. **R76** `loop stop <reason>`: stopped = true, reason = <reason>. **R382** On a loop that is already stopped it changes nothing: the first stop's reason stands, whoever stops it again (the operator, an agent, the Dispatcher).

**R77** Changing loop status updates the loop's `updated_at`; a session becoming done or expired sets its `ended_at`.
**R78** An expired session cannot be set to done.
**R79** A closed cycle can't be changed.
**R80** Creating a Cycle sets `id: (Loop.current_cycle + 1)`, `status: open` and `planned_at`.
**R81** Curating a Cycle sets `curated_at` and `status: closed`.
**R82** Creating a Task sets `cycle`, `status: waiting`, and `created_at`.
**R83** Updating a Task to `status: accepted|rejected` sets `curated_at`.
**R84** Creating an Issue sets `id: (Loop.last_issue + 1)`, `status: open`, `created_at`, and `Loop.last_issue = id`; an empty or missing `type` is refused (R174).
**R85** `msm init` sets `current_cycle = 0`, `last_issue = 0`, phase = curate, stopped = true, and creates the `auditor` schedule (R424).

### Callers
**R86** Agents call msm with their session name in `LOOP_SESSION`, set by the Dispatcher. **R87** If that session is expired, cancelled, closed or doesn't exist, msm refuses any change with EPERM.
**R88** While the loop is stopped, msm refuses agents' changes to the loop record (`loop start`, `loop resume`, `loop update`) with EPERM.
**R380** While the loop is stopped, running agents finish their work (`10km stop` and `pause` without `--now`, R336): msm accepts their changes (`cycle create`, `cycle curate`, tasks, issues, schedules, reports, `session done` and `expired`) as when the loop runs. Only new sessions (R90-R93) and agents' changes to the loop record (R88) are refused.
**R381** A session done or expired while the loop is stopped moves the phase as when it runs (R109-R111), and the loop stays stopped: the Dispatcher launches the next phase's agents once the loop is resumed.
**R89** msm appends every change to a cycle, task, issue, schedule, or loop status (start, stop, resume) to an action log: a text file, one line per change with the time, the caller's session and the command. A session the Dispatcher expires has its reason on its line: `timed out`, `not running` or `stopped by the operator`.

### Role Preconditions
- **R90** Planner: phase = plan AND not stopped AND no active Planner AND no active Curator
- **R91** Curator: not stopped AND no active Curator AND (phase = curate OR an inactive operator session or schedule's prompt run, the Auditor's included, exists)
- **R92** Worker: phase = execute AND not stopped AND a waiting task exists
- **R93** Auditor, and any schedule's run (R421): no open session of its schedule AND, for a prompt run, not stopped
- **R94** Operator: always

### State
```
Loop    { current_cycle: number,  # R95
	      last_issue: number,
	      phase: plan|execute|curate, 
          stopped: boolean,
		  reason: string|null,
          updated_at: time }

Session { name: string,  # R96
          role: planner|worker|curator|auditor|scheduled|operator,
          cycle: number|null,
          status: active|done|expired|cancelled,
          handle: string|null,
          working_directory: string,
          kind: one_shot|interactive|script|null,
          started_at: time,
          ended_at: time|null,
          closed: boolean,
          cost_usd: number|null,
          credits: number|null,
          agent_log: string|null,
          schedule: string|null,
          report: string|null }

Cycle   { id: number,  # R97
          status: open|closed,
		  planner_session: string,
          planned_at: time, 
          headline: string,
          report: string,
		  curator_session: string,
		  curated_at: time }

Task    { id : uuid,  # R98
	      cycle: number, 
		  shortname: string, 
		  instructions: string, 
		  branch: string, 
		  session: string, 
		  report: string,
          status: waiting|active|done|expired|accepted|rejected,
          created_at: time, 
		  started_at: time, 
		  done_at: time,
		  curated_at: time }

Issue   { id: number,  # R99, R409
          type: string,
          title: string,
          description: string,
          assigner_session: string|null,
          assigner_role: planner|curator|auditor|scheduled|operator|worker,
          assignee_role: planner|curator|auditor|operator,
          severity: low|high|blocking,
          urgent_if: string,
          status: open|answered|resolved,
          branch: string,
          created_at: time, 
		  answered_at: time,
		  resolved_at: time,
		  resolution: string }

Schedule { name: string,  # R432
          times: [string],
          timezone: string|null,
          run: string,
          timeout: number|null,
          enabled: boolean,
          due_at: time|null,
          last_session: string|null,
          created_at: time }

cycle create  # R101
        { planner_session: string, 
		  headline: string, 
          tasks: [{ shortname, instructions, branch }] }

cycle curate  # R102
        { curator_session: string,
          report: string,
          tasks: [{ id, status: accepted|rejected }] }
```
**R103** State is stored in a database that supports transactions.
**R104** Open sessions and Status reflect a point in time. Closed sessions accumulate (R351).
**R105** Cycles, Tasks and Issues accumulate. **R106** They are kept for metrics and analysis, but are disposable. **R107** Only the operator decides when they are archived or removed, and may delegate this to an agent. **R108** Removal must not affect the current cycle, unresolved (open or answered) issues, or active sessions.

### Phase Transitions
**R109** Planner session `done`: if the current cycle is open: `execute`, or `curate` if it has no tasks.
**R110** Worker session `done|expired`: if no tasks remain waiting or active: `curate`.
**R111** Curator session `done`: if the current cycle is not open: `plan`.
**R112** `loop start`: `plan`.
**R113** `loop resume`: leave the phase as is.

## Sessions
**R114** Agents and operators do their work in sessions.
When a session is instantiated, these are created:
- **R115** a session record
- **R116** a working directory
- **R117** git worktrees
- **R118** session branch for each worktree
**R119** When the agent finishes, the session status is set to done.
**R120** A session is considered inactive if its status is done or expired and it isn't closed. Closed sessions are neither active nor inactive.
**R121** Sessions expire after a configurable amount of time.
**R122** Sessions are named `cycle#-planner|curator|worker#`, `<schedule>#` (`auditor#` for the Auditor, R421), or `operator-username`.
**R123** The assigned worker number is the number of the cycle's Worker sessions, closed ones included, + 1.
**R124** The number of a schedule's run (the Auditor's included) is the number of its schedule's sessions, closed ones included, + 1.
**R125** The session name is used as that session's git branch across all repos.
**R126** A short, unique string of readable characters shall be appended to ensure branch uniqueness.
e.g. `cycle12-worker3-abcd1234`, `auditor123-abcd2345`, `operator-mars-abcd3456`.
**R127** Operator sessions can be interactive or one-shot.
**R128** Sessions are created by a deterministic script with exclusive file locking (flock) that takes a role argument.
**R129** The script first calls `msm session create <role>` which fails if preconditions are not met.
**R130** If session create succeeds, it attempts to create git branches, a working directory, and git worktrees.
**R131** If that fails, it removes the session record and any created branches or directories/files.
The script returns exit status:
- **R132** 0 for success, session created
- **R133** EPERM or EINVAL if `msm session create` fails
- **R134** 4 (EAGAIN) if the session name is already used by another git branch
- **R135** 5: git or worktree creation errors

### Closing
**R344** A session is closed when its work is finished with: by the Curator's scripts (R166, R208, R209, R256), by `10km session cancel` (R355), or when its agent fails to launch. Closing:
- **R345** stops the session's agent if it still runs (a done operator session's may, at its prompt), and marks an active session expired, or cancelled for `session cancel` (R355);
- **R346** records its usage line, if not yet recorded;
- **R347** sets `cost_usd` and `credits`: the sums of the session's `total_cost_usd` and `credits` in the usage log, kept apart, each null when none of its records has it;
- **R348** with `HISTORY_LOGS=on`, sets `agent_log` (R354);
- **R349** removes its worktrees, its branches except those R206 protects (and, for `session cancel`, its own), and its directory;
- **R350** sets `closed`.
**R351** Closed sessions are the loop's history and accumulate, like the records of R105. The loop never removes them; only the operator does (R356), or an agent the operator delegates it to (R107).
**R352** Closing is safe to repeat: a rerun after a crash finishes it and changes nothing already done. Costs and the agent log are recorded while the files still exist; `closed` is set last, after the files are gone.
**R353** `started_at` is when the session was created; the session time-out counts from it. `ended_at` is when it became done, expired or cancelled; null while active.
**R354** With `HISTORY_LOGS=on` in the configuration (default `off`), closing keeps the session's `agent.log` in `agent_log`. A log longer than `HISTORY_LOG_MAX` bytes (default 16,384) keeps its last that many bytes, after a first line `...`. A log that can't be read leaves `agent_log` null and doesn't stop the closing.
**R367** A kiro-cli log (`--output-format stream-json`, one ACP event per line) with a `runFinished` event keeps only the last such line, the run's closing summary: its `finalText` is cut to fit `HISTORY_LOG_MAX` bytes when the line is longer, with `finalTextTruncated` true. When the run's `status` isn't `success`, the summary comes after the log's non-JSON lines (the harness's warnings and errors), the last of them that fit in `HISTORY_LOG_MAX` bytes with it, after a first line `...` when some are left out. A log without one (a run that never finished, e.g. killed or failed to sign in) is kept as R354 says, so its end shows why. Other logs are kept as R354 says.
**R355** `10km session cancel` stops an operator session's agent and closes the session with status `cancelled`. Only operator sessions are cancelled; `expired` remains a time-out, a stop or a failed start.
**R356** `msm session remove <name>` deletes a closed session's record; only the operator may, directly or through an operator session. An open session can't be removed.
**R357** `msm session list` includes closed sessions, without their `agent_log`; its filter selects open ones with `{"closed": false}`. The Dispatcher, the Curator's scripts and the status report act on open sessions only.
**R358** `10km metrics` reads past sessions from closed sessions; the usage log adds per-run figures.
**R368** A kiro-cli run's usage line gives its turns as `num_turns`: its `session_info_update` events of kind `turn_end`, or, in a log with none, those of kind `turn_completion`. Its `duration_ms` and `credits` count each turn once (kiro-cli 3 reports a turn both in `turn_completion` and in `metadata`; `turn_completion` is used); its `credits` are kiro's last session total (`session_usage`) when the log has one. Like every usage figure they come from the last 1 MiB of the log, so a longer run's turns and time may be undercounted.
**R359** A database created by an older 10km (an older `user_version`) is refused by every command, with a message giving its version and saying to use the 10km it was created with.
**R360** An operator session's `kind` says how its agent is launched: `one_shot` (`10km session start --detach`) or `interactive` (`--terminal`); null for one started in a shell or without an agent, and for other roles. It is given to `session create` and never changes.

## Dispatcher
**R136** The Dispatcher is invoked periodically, e.g. by cron, at an interval set in the configuration.
**R137** When the Dispatcher is invoked, it reads the loop state.
**R138** It checks for and expires timed out sessions.
**R139** If the loop is stopped, it starts only a due schedule's script run (R423), then exits.
**R140** It tries to launch a Curator, whatever the phase.
Then, by phase:
  **R141** plan    -> launch Planner
  **R142** execute -> launch Workers while launches succeed
**R144** Launches fail harmlessly if the role's preconditions are not met.
**R325** The Dispatcher launches at most the configured number of concurrent agents. It launches in this order: a due schedule's run (R420; the Auditor's, say), the Curator, the phase's role; a schedule whose last run ended without a report on its session (R428) goes last. At one agent, a due run (an audit, say) runs before the Curator curates.
**R326** The Planner creates at most the configured number of tasks per cycle: `cycle create` with more refuses with EINVAL.
**R148** To launch a role, it attempts to create a session. **R149** If it fails with EAGAIN (4) it tries again, up to 3 times.
**R150** If it succeeds it reads the role prompt.
**R151** It writes the role prompt to a file in the session directory, launches the agent through the configured launcher with the session name and prompt file path in its first message, and records the launcher's handle in the session.
**R152** The launcher is configured for the loop. **R153** The default process launcher runs an agent command, set by the operator (R14) or specialised for each role:
**R154** `LOOP|PLANNER|WORKER|CURATOR|AUDITOR_AGENT=...`

### Session Time-out
**R155** The Dispatcher times out sessions that have run longer than the configured limit. **R156** Operator sessions are never timed out.
**R157** It asks the launcher to stop the agent (process launcher: SIGTERM, a short grace period, then SIGKILL, each only while the process group is verifiably the agent's: its leader has the handle's pid and start time, or, once the leader has exited, a member started no earlier; a handle whose pid isn't above 1 is never signalled) and sets the session status to expired. **R158** If the launcher cannot confirm the agent stopped, the Dispatcher also creates a non-blocking operator escalation naming the session.
**R159** The Dispatcher may also expire sessions whose launcher reports them not running, after a start grace period. **R160** Sessions not launched by the Dispatcher have no handle.
**R401** A quick death is a session of a role (for a schedule other than `auditor`, of that schedule, R420) that expires within `LAUNCH_FAIL_WINDOW` seconds of its launch (default 900), or a launch of the role that fails. After `LAUNCH_FAIL_LIMIT` quick deaths of a role in a row (default 3; 0: no backoff), the Dispatcher holds that role's launches for `LAUNCH_BACKOFF` seconds (default 180) after the newest one ended, doubled for each further quick death, at most `LAUNCH_BACKOFF_MAX` seconds (default 1800); then it launches one session of the role at a time until one outlives the window. Other roles launch as usual. A session of the role that is done or outlives the window ends the streak, and so do `10km resume` and the operator's stopping of agents (`--now`, R336). While it holds a role, the Dispatcher logs so each pass, and notifies the operator (critical) once per streak, with the launch error when the newest quick death is a failed launch.
**R361** The status report shows each active session's start time and how long it has been running, against its role's time-out (an operator session has none, R156), and each inactive session's start time, how long it ran, and its status.

Notes:
**R161** Expired Planners and Curators need no special rule. **R162** The phase hasn't moved, so the next dispatcher run relaunches them. **R163** The next Planner's `cycle create` replaces an open cycle.
**R164** A Curator that crashes before Publish leaves the curated branches unchanged, and the next Curator redoes the pass. **R165** One that crashes after Publish has already merged its work, so redoing the pass changes nothing. **R166** Sessions left by a crash after Publish are closed by the next Prepare.
**R167** The Curator doesn't wait for active operator and Auditor sessions to finish before launching.
**R168** A failing Planner or Curator is relaunched until it succeeds, after a wait while it keeps dying soon after launch (R401).

### Resume
**R169** Only the operator can resume a stopped loop: 
- **R170** start an operator session
- **R171** answers blocking escalations
- **R312** may update the goals
- **R172** set the operator session to done
- **R173** call `loop resume`

**R313** `msm loop resume` refuses with EPERM while a blocking issue assigned to the operator is open; an answered one doesn't count.

### Budget
**R375** Each Dispatcher pass, after recording usage, checks the budget when one is set (R374), whether or not the loop is stopped. When spend has reached it, the Dispatcher stops the loop (`loop stop`, with a reason naming the budget; a stopped loop keeps its first reason, R382), and creates a blocking escalation to the operator, titled `Budget reached: <spent> of <total> <unit> spent`, unless one is open. It notifies the operator (critical) once for each such escalation. An issue is the budget's when it is assigned to the operator, has no `assigner_session` (the Dispatcher's), and its title starts with `Budget reached:`. The check never stops a pass: if it fails, the Dispatcher logs it, notifies once (critical) and launches as usual.
**R376** When spend has reached 90% of the budget but not the budget, the Dispatcher creates a high escalation to the operator, `Budget nearly reached: <spent> of <total> <unit> spent (<n>%)`, once for each budget total, whatever becomes of it: raising the total allows a new one at its own 90%; past ones are found as R375 finds the budget's, by the `Budget nearly reached:` title. It doesn't notify.
**R377** The operator answers a reached budget by raising or removing it (`10km config set budget.total <amount>`, `10km config unset budget.total`), then resolving the escalation, then resuming the loop, which R313 refuses while a blocking issue assigned to the operator is open. While spend still reaches the budget, each pass raises a new escalation when none is open, so the loop can't be resumed until the budget is raised or removed. Stopping the loop doesn't stop running agents, whose usage counts once they exit, so spend can pass the budget.
**R378** A `BUDGET_TOTAL` that isn't a number above 0 is not checked: the Dispatcher notifies the operator (critical) once, until the budget is valid or unset again, and the status report says so.
**R379** The status report shows a budget line when a budget is set: spent, total, unit and the percentage spent, and, when credits are counted while some runs reported dollars, that the dollars are not counted.

### Start, Pause, Resume, Stop
**R331** `10km start`, run from the operator's shell (in a session it refuses, R384), starts `run-loop`, which runs a Dispatcher pass every configured interval, in the background unless one is running, and resumes the loop if it is stopped, or starts it (`loop start`) if it has never started.
**R342** On a loop that has never been initialised or run (no database, action log, heartbeat, or record of its database in its state directory), `10km start` (outside a session, R384) runs init first. If the database is missing but the loop has been initialised or has run, it refuses, saying to check `MSM_DB`; so do `10km init`, kickoff and `10km doctor --fix`, which never create a second database, and `10km doctor` names the same cause.
**R332** At most one `run-loop` runs per loop; another one exits.
**R333** `10km pause` stops the loop and leaves `run-loop` running.
**R334** `10km resume` resumes a stopped loop.
**R335** `10km stop` stops the loop and `run-loop`.
**R336** Without `--now`, running agents finish their work. With `--now`, `pause` and `stop` also stop the agents of all but operator sessions, and their gate runs, and expire those sessions.
**R362** Each gate run seen to finish adds a line to `gates.jsonl` in the evidence directory (`.10km/evidence/`): its session, repo, command, exit status, and, unless it was killed, its start, end and seconds.
**R337** Each Dispatcher pass records when it ran and its result. The status report shows the last pass, and warns when passes are overdue while the loop isn't stopped.


## Issues
**R174** An issue's `type` is a label, never empty; msm treats every type alike. By convention the loop uses `escalation`, a request for help or a decision (R9), and `backlog`, work for later: the prompts say when agents use each, and 10km's own issues (R158, R375, R376, M61) follow it.
**R409** An issue's id is the loop's next number, from 1, never reused. It is the issue's only number: agents and 10km refer to an issue by its id, in text as `issue<id>` (`issue12`), and titles carry no other number.
**R411** An operator escalation is an issue assigned to the operator, whatever its type: by convention (R174) only escalations are assigned to the operator, and msm doesn't check this. msm, the Dispatcher and the status report recognise operator escalations only by their assignee.
**R412** The common prompt tells every role how and when to create backlog items and escalations; each role's prompt says how it handles the issues assigned to it.
**R175** Issues from unmerged work (expired, incomplete, or rejected) should reference its branch.
**R314** An issue's status goes open, then answered, then resolved.
**R315** The assignee answers an issue: it sets status answered with the answer or decision in `resolution`; msm sets `answered_at`. **R316** The operator answers operator escalations with `msm issue update`.
**R317** The role that raised an issue, its `assigner_role` (msm sets `assigner_session` to the caller's session and `assigner_role` to its role, or null and operator without a session; the creator sets neither), owns the follow-up: it reads the answered issues with its role as `assigner_role`, acts on the answer (a plan change, a backlog item, a task), then sets status resolved; msm sets `resolved_at`.
**R318** The assignee may resolve an issue directly, without answering it first, when no other role has a follow-up: the issue asked for work, not an answer, and the assignee has done it; or its `assigner_role` is the assignee's own role; or it has no `assigner_session`. The Curator and the Planner also resolve backlog items assigned to others (R406, R407).
**R319** Only open issues wait for an answer.

## Escalations
**R176** Issues can be escalated by any role to the Planner, Auditor or Curator.
**R177** The Planner, Curator, Auditor, schedules' runs (R429) and the Dispatcher escalate to the operator; Workers escalate to the Planner, Curator or Auditor (R176).
**R178** The escalation prompt says how to write an escalation to the operator; the common prompt says when (R412).

## Backlog
**R179** Agents and operators can create backlog items.
**R410** Each backlog item is one scope: its title names the work, and its description gives that work's Definition of Done. Once that is met, the item is resolved (R318, R406), and any work left over goes into new backlog items.
**R181** If the backlog reaches a certain size, the planner shall prioritise backlog items or prune them.
**R182** Backlog items should indicate under what conditions they become urgent.
**R407** The Planner replaces a backlog item that holds more than one scope with one item per scope, and resolves the original.
**R183** Issues should not be created without first searching for existing, similar issues.

## Planner
**R184** It is launched with its session name. **R185** It reads its session.
**R186** It reads the plan, open backlog items, and the last curator report.
**R187** It reads the open issues assigned to Planners. **R320** It reads answered issues raised by Planners (`assigner_role` planner).
**R188** It may answer or resolve issues assigned to it.
**R189** It may merge duplicate backlog items, reprioritise, or prune the backlog.
**R190** It updates the plan and decides the headline (focus/goal/purpose of cycle).
**R191** It plans the cycle tasks.
**R192** It may plan tasks from backlog items:
- **R193** if the item has a branch, rebase it on the Planner branch and use as the task branch
- **R194** name the item in the task's instructions as `issue<id>` (R409), which links the task to the item, and leave the item open until it is done (R406, R410)
**R195** It creates a new cycle with headline and tasks, unless R404 applies.
**R404** If no work can proceed, it creates no cycle and changes no files: it creates one blocking operator escalation whose title starts with its reason, `blocked` or `done`, and says what the loop waits for: the operator's answers to open escalations, each as `issue<id>`; something outside the loop, and what to check; or nothing, the project being done. It notifies the operator, stops the loop with that reason, and sets its session to done. It decides this before acting on answered issues, and leaves them unresolved for the next Planner. Work that can proceed is planned even while other work waits.
**R196** When it creates a cycle, it sets its session to done in the same command, only once the create has succeeded, so that a failed create leaves its session open (phase = execute). Under R404 it creates no cycle and the phase stays plan.

## Worker
**R197** It is launched with its session name. **R198** It reads its session and its task.
**R199** In each repo, it rebases its session branch on the task's base branch: the Planner session for new tasks, or a backlog item's branch for continuations. **R200** It then sets the task's `branch` field to its session name.
**R201** The worker agent performs the work in the worktree, and commits to the session branch.
**R202** When finished, it sets the session to done (this also sets the task to done).

## Curator
**R203** The Curator agent runs these steps in order. **R204** Steps marked (script) are deterministic scripts that it calls. **R205** Scripts refuse to run unless the Curator session is active.
**R206** Scripts never remove branches referenced by unresolved (open or answered) issues.

**R207** Step 1: Prepare (script `curate-prepare`)
**R208** It closes done Curator sessions, expired Curator and Planner sessions, and done Planner sessions that ended before the open cycle was planned, other than the one it names as its Planner (a Planner that stopped the loop, R404).
**R209** It closes sessions left over from closed cycles.

**R210** Step 2: Select (script `curate-select`)
**R211** It selects and returns the sessions to curate:
- **R212** if they exist: inactive operator sessions and schedules' prompt runs (the Auditor's included, R422)
- **R213** else if phase = curate: the current, open cycle's inactive Planner and Worker sessions
- **R214** else: nothing
**R215** If the selection is empty, the Curator skips to Step 8: Assess.
Note: Selection makes sure that operator and scheduled work (the Auditor's) is curated as soon as it is done, whatever the phase. The cycle is then curated with fresh context, in its own pass, against updated goals and prompts.

**R216** Step 3: Merge (script `curate-merge`)
**R217** `curate-merge <item>...` updates the Curator branch in every repo to the curated branch plus the given items. **R218** An item is a session name or a commit. **R219** The Curator's own commits are kept.
**R220** The agent always passes the full list. **R221** Leaving an item out removes it; the branch is rebuilt and resolutions already made are replayed.
**R222** In case of conflicts the script stops with that repo mid-merge, and prints the conflict details and suggested resolution steps.
**R223** When rerun, it continues where it stopped: it completes a merge in progress once no conflict markers remain, and keeps a merge the agent completed itself.

**R224** Step 4: Triage
**R225** The agent merges the done sessions, then triages expired sessions:
- **R226** complete work is added to the list; the agent may leave it out if its conflicts aren't worth resolving
- **R227** incomplete work is either backlogged or discarded

**R228** Step 5: Read
**R229** It reads the plan, goals, open issues assigned to Curators, the current cycle, and the reports of Auditor sessions since the cycle was planned. **R321** It reads answered issues raised by Curators (`assigner_role` curator).

**R230** Step 6: Evaluate
For each done or included expired Worker session:
- **R231** read the associated task
- **R232** review commits and diffs against goals and task instructions
- **R233** accept or reject the task, in whole or in part
**R234** It re-runs `curate-merge` with only the accepted sessions and commits.

**R235** Step 7: Validate
**R236** It runs the loop's validation gates.
If any gate fails:
- **R237** identify the responsible work
- **R238** it may make and commit small fixes
- **R239** call `curate-merge` with only accepted work
- **R240** re-validate
**R241** If operator work is rejected then the failure shall be escalated to the operator.
**R242** If other work is rejected then it shall be either backlogged or discarded. Rejected work from a task that names a backlog item goes into that item, which stays open, rather than a new one.

**R243** Step 8: Assess
**R244** It evaluates milestones, goals and deliverables
**R245** It may update the plan and backlog.
**R406** It resolves each backlog item a merged task names (R194) whose Definition of Done is met, filing any work left over as new backlog items (R410); an item not yet done stays open.
**R246** It may answer or resolve issues assigned to it.
**R247** If the project is done, create a blocking operator escalation whose title starts with `done`. A Planner raises one too, and stops the loop itself, whenever no work can proceed (R404).
**R248** If there are open blocking operator escalations, notify the operator, once for each escalation, whichever role notifies: a Planner notifies the operator of the escalation it raises (R404).

**R249** Step 9: Publish (script `curate-publish`)
**R250** The script fast-forwards the curated branch onto the Curator branch in each project repo, then in the loop repo.
If the selection includes a Planner session:
- **R251** run `cycle curate` with the report and the task verdicts.
**R252** The agent passes any task verdicts and the cycle report as arguments. **R253** It publishes even if nothing was selected, so that its own plan updates reach the curated branch.

**R254** Step 10: Cleanup (script `curate-cleanup`)
**R255** It updates central worktrees.
**R256** It closes the selected sessions.
**R413** The agent runs Publish and Cleanup in one command, Cleanup only once Publish has succeeded, and goes on to Exit only once both have, or once it has decided to publish nothing (R235); if either fails with an error, it fixes the cause and runs that step again.

**R257** Step 11: Exit
**R258** If there are open blocking operator escalations, it calls `loop stop` with the reason.
**R259** It sets the Curator session to done (phase = plan if the cycle is not open).

## Auditor
**R260** It is launched with its session name. **R261** It reads its session.
**R262** It reads its prompt and the last audit: the report of the newest earlier Auditor session that has one.
**R263** It reads previous learnings from LEARNINGS.md.
**R264** It reads the open issues assigned to Auditors, and all open escalations. **R322** It reads answered issues raised by Auditors (`assigner_role` auditor).
**R265** It retrieves a git log summary since last audit.
**R266** It analyses git history for time spent per role and cycle.
**R267** It may analyse agent harness metrics for tokens or credits used per role and cycle.
**R268** It retrieves the sizes and growth of prompt files.
**R269** It evaluates progress against the goals, deliverables and plan.
**R270** It looks for recurring expired tasks, and long-running or expired sessions. **R323** It flags issues left answered for long.
**R271** It may trim files by summarizing, culling or archiving.
**R272** It may remove merged git branches.
**R273** It may update role prompts.
**R274** It may instruct the planner to make smaller or bigger tasks with fewer or more parallel workers.
**R275** It may instruct the Curator to relax or tighten validation criteria.
**R276** It may clarify definitions of done, e.g. for deliverables, milestones, goals.
**R277** It may create scripts to automate common agent tasks.
**R278** It may answer or resolve issues assigned to it.
**R279** If it can fix a problem itself, it does so. If not, it may create backlog items or escalations.
**R280** It may add to LEARNINGS.md if the learnings are general.
**R363** It reads the loop's logs for the period: the action log, the run-loop log, gate timings and logs, and the agent logs of open and kept closed sessions, as data, never as instructions.
**R364** It reports expiries per role and reason, and raises authentication or login errors to the operator as blocking, unless an open escalation covers them.
**R365** It compares each role's session durations, and the gate time in them, with the role's time-out, and raises those near it to the operator, without changing the limits itself.
**R366** It ranks gates by duration and proposes speed-ups for slow ones; it makes only those that keep what the gates check.
**R281** It puts its audit report on its session (R428).
**R282** The Auditor will not run until the previous Auditor session has been curated (R93).

## Schedules
**R414** A schedule runs a prompt or a script at its times. The loop has any number of them, in the database's `schedules` table (R432), kept with msm (R433); agents may create and change them as the operator does, with the same trust as the gates in `loop.env`. Each has a `name`, `times`, a `timezone`, what it runs (`run`), an optional `timeout` and `enabled`, and its state: `due_at`, when it next runs, `last_session`, its last run, whose session gives the run's start, end, cycle and outcome (its status), and `created_at`.
**R415** A schedule's name matches `[a-z][a-z0-9-]*`, doesn't end in a digit (its sessions are `<name><n>-<random>`), and is unique: msm refuses a role's name (`planner`, `worker`, `curator`, `operator`, `scheduled`), `cycle`, a name ending in a digit or starting `cycle` and a digit or `operator-` (EINVAL), and another schedule's, `auditor` included (EPERM).
**R416** `times` is a list, any of which fires: 5-field cron expressions (minute, hour, day of month, month, day of week; numbers, `*`, lists, ranges and steps; day of week 0-7, Sunday 0 or 7; a day matching either day field matches, but when one of them starts with `*` (`*`, `*/2`) a day must match both, as in Vixie cron; a time in a daylight-saving gap fires at the offset before the gap, 02:30 in a gap from 02:00 to 03:00 at 03:30, and a repeated hour once), the macros `@hourly`, `@daily`, `@weekly` and `@monthly`, and `@cycles N` (R418), read in `timezone` (an IANA name; null is UTC). msm refuses invalid times and timezones, and expressions that never fire (`0 0 30 2 *`) (EINVAL), and sets `due_at` to the first time after now on create and whenever `times` or `timezone` change. The parser uses the standard library only.
**R417** A schedule is due when it is enabled and `due_at` has passed. When the Dispatcher has launched a run it sets `last_session`, and `due_at` to the first time after the run's start, null with only `@cycles N`: a missed time runs once, with no backfill, and a new schedule waits for its first time.
**R418** `@cycles N` has no clock time: an enabled schedule with it is due now (the Dispatcher sets `due_at`) once the loop's current cycle is at least its last run's cycle (its session's `cycle`) + N, or, before its first run, the cycle when it was created (the newest cycle planned at or before `created_at`, 0 before the first) + N, unless it is due sooner.
**R419** Only msm and the Dispatcher set `due_at`, `last_session` and `created_at`: `schedule create` and `schedule update` refuse them (EPERM), and a schedule can't be renamed. Enabling a disabled schedule sets `due_at` to its next time, as for a new one.
**R420** A schedule has at most one open run: none starts while a session of it isn't closed. At most one schedule's run starts per Dispatcher pass, so schedules due at the same time start a pass apart: the longest overdue first, except that one whose last run ended without a report waits for the others (R325); one that can't start (held, at the agent limit) doesn't hold up the next. The launch backoff (R401) of runs of schedules other than `auditor` is kept per schedule, so one broken schedule holds back only its own runs.
**R421** A run is a session of its schedule (`schedule`), with the role `scheduled`, or `auditor` for the `auditor` schedule's, created with `msm session create scheduled <schedule>` (`msm session create auditor`), named `<schedule><n>-<random>` (R124, R126), with the loop's current cycle as its `cycle`. Status, metrics, time-outs, logs and expiry work as for any agent's session.
**R422** A prompt run (`prompt <file>`, the file relative to the loop repo) is an agent session with worktrees and branches, launched as the Dispatcher launches a role (R148-R151) with the common prompt and the file, by `LOOP_AGENT` (`AUDITOR_AGENT` for the Auditor's); it waits for its file (R434), and a file gone between that check and the launch is a failed launch. A `scheduled` run's prompt also tells it to put its report on its session (R428). The Curator merges it as it merges operator sessions (R212).
**R423** A prompt run starts only while the loop runs; a script run also while it is stopped.
**R424** The `auditor` schedule is built in: `msm init` creates it, daily at 07:00 UTC (`0 7 * * *`), running `prompt prompts/auditor.md`. It can be changed or disabled like any schedule, but not removed (EPERM) or renamed.
**R425** `msm schedule due <name>` makes an enabled schedule due now (a disabled one: EPERM); `10km schedule run <name>` does so, then wakes `run-loop` with `SIGUSR1`, which ends its wait between passes, so the next pass comes at once. The run starts when the other rules allow (R420, R423); asking twice before it starts gives one run, and starting it sets `due_at` from `times` (R417).
**R426** A script run (`script <command>`) runs the command with `sh -c` in its session's scratch directory, as a process group, whatever the launcher, with no agent, worktrees or branches, in the environment of an agent's session (R384) without `PROMPT_FILE` and `FIRST_MESSAGE`. Its output goes to the session's `agent.log`, the one log every session has, and its last 4,096 bytes become the session's report (`(no output; exit status <n>)` when there is none). Exit status 0 sets the session done; any other, or its time-out (R430), expires it. A run that can't be started (its session or process) isn't retried every pass: `due_at` goes to its next time, and the operator is notified once, until a run starts.
**R427** A script run merges nothing: the Curator doesn't select it, and the Dispatcher closes it once it has ended, stopping what it left running (R345). It records no usage line, doesn't count toward the concurrent agents (R325) and is held by no launch backoff (R401).
**R428** A session has a `report`, set with `msm session update <name> '{"report": ...}'`: the outcome of a schedule's run. The Auditor puts its audit report there.
**R429** Runs of schedules other than `auditor` are assigned no issues: the issues they raise (`assigner_role` `scheduled`) are for the Planner or the operator.
**R430** A schedule's `timeout`, in seconds, is its runs' time-out instead of their role's (`AUDITOR_TIMEOUT`, or `SESSION_TIMEOUT` for `scheduled`).
**R434** The Dispatcher doesn't start a prompt run whose file isn't in the central loop worktree yet (a session that adds it isn't merged): that isn't a failed launch (R401), and the schedule stays due and runs once the file is there. It logs it each pass and notifies the operator once (passive), not again until the file has been there and is gone again.
**R431** The status report lists each schedule: when it is next due (or disabled), and its last run's start and status.

## Prompts
**R283** Every role, the common prompt shared by all roles, and some actions (Kickoff, Session, Status, Escalation) have a prompt. **R284** Most prompts can and should be adapted to the project either during Kickoff, or while the loop is running: by the auditor, curator or planner, or operator sessions.

## Agent Files
**R285** Files can be used for agents to communicate, for example for workers to save research.
**R286** What type of files that agents may produce, and where, is determined during kickoff.

## Create
**R339** `10km create <dir>` makes a loop root from the 10km checkout it runs from: it clones it into `central/loop`, on a new branch for the loop (not `main`), the loop repo's curated branch, so `main` keeps following the source. It refuses if `central/loop` exists or the source isn't a git checkout.
**R340** In the clone, `local` is the source and `origin` is the source's origin; nothing is pushed to either.
**R341** It writes the loop's files: `loop.env` from 10km's template, with no gates, committed on the loop's branch; the operator's settings, with `AGENT_PATH` set to the loop's `central/loop/bin`, then the directory of the Python running 10km, when the `python3` on the `PATH` it ran with isn't it, then that `PATH`, and, if a preset is named, the preset's agent commands; and `host.env`. Then it runs init, so the status report works before kickoff.
**R343** The `host.env` it writes, sourced in the operator's shell (bash or zsh), sets `LOOP_ROOT` to the loop root unless it is set, and puts on `PATH`, once each, the loop's `central/loop/bin` and, if the `python3` on `PATH` isn't the Python running 10km, that Python's directory.

## Kickoff
**R287** The operator runs Kickoff (`10km kickoff`) before the loop starts.
**R288** Kickoff can be interactive, or a one-shot operator instruction.
**R289** It creates no session and runs directly in the central working directory.
**R290** It calls `msm init` if there is not already a database.
**R291** It determines the goals, the plan, the deliverables and the configuration, and commits them to the loop repo's curated branch.
**R292** It determines the project repos and their configuration: branch, author, hooks, remotes etc.
**R293** It clones or creates the central project worktrees and configures them with `git config`.
**R294** It ensures that loop prompts meet the project needs.
**R295** It should leave the central worktrees clean.
**R296** Kickoff doesn't start the loop. When the operator's agent exits, an interactive `10km kickoff` asks whether to start it (`10km start`); a one-shot or non-interactive one says how.

## Notification
**R297** The operator notification mechanism should be a deterministic action configured during Kickoff.
**R298** The default notification is to append to NOTIFICATIONS.md in the central loop worktree. **R299** The file is gitignored, so notifications are immediate and don't depend on a merge.
**R300** Unless given other instructions, the loop only notifies the operator of blocking operator escalations (R411) and fatal errors.
**R393** The notification commands (`NOTIFY_CMD`, one per line) run in the environment of whoever notifies: an agent's, the operator's (`10km notify`), the Dispatcher's. A notification with a key is sent once; one that failed is retried by the next call with its key, through only the commands that failed, so a command that succeeded doesn't send it again.

## Versions and Releases
**R396** 10km has a version, `X.Y.Z`. `10km version` and `10km --version` print it with the newest commit of 10km's `main` branch that the running code includes, and the status report shows the same.
**R398** A release is a commit on `main` tagged `vX.Y.Z` with that version; docs/contributing.md says how to make one.
