# Changelog

The notable changes in each release of 10km. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html). How to make a release:
[docs/contributing.md](docs/contributing.md#releases).

## [Unreleased]

## [0.6.0] - 2026-12-11

### Upgrading

No schema or settings change: merge the release into the loop repo; `10km init` has
nothing to migrate. Restart `run-loop` (`10km stop`, then `10km start`) so it runs the new
code. Loops with their own `prompts/common.md` merge its two new rules (project repos hold
only the project; comments only where they add value). Over MCP, `issues.create_backlog`
is gone (use `issues.create`); mtv 0.6.0 is the matching release.

### Added

- MCP write tool `issues.update(id, severity?, urgent_if?, assignee_role?)` (M117):
  runs `msm issue update <id>` with the fields given, at least one (severity `low`,
  `high` or `blocking`; an empty or null `urgent_if` clears it; msm checks the
  assignee), for a console to change an issue, backlog items included; as the
  operator, or as the calling session under msm's rules. Absent with `--read-only`.
- MCP write tool `issues.create(type, title, assignee_role, description?, severity,
  urgent_if?)` (M61): runs `msm issue create` with those fields (severity `low` by
  default; msm checks the assignee); stdout is the created issue as JSON, with its id.

- MCP `loop.live` has `launch_backoff` (M118): each of the Dispatcher's roles and
  the schedules' roles with strikes in a row, as `{role, strikes, held_until, limit}`,
  from the Dispatcher's own count (R401);
  `held_until` is null unless its launches are held, `limit` null for no limit.
- MCP read tool `gates.failures(cycle?, session?, offset=0, limit=20, tail_bytes=400)`
  (M120): the latest failed gate runs in the last 4 MB of the evidence `gates.jsonl`,
  newest first, of a cycle or a session if given, after the newest `offset`, with each one's
  session, cycle, repo, command, exit status, times and the end of its log, as plain
  text (no ANSI escapes or control characters) of at most `tail_bytes` once in JSON.
- MCP read tool `host.stats()` (M121): the host's load, CPUs, CPU time (`cpu`:
  `{busy, total}` since boot, from `/proc/stat` on Linux, steal time counted busy, null elsewhere; CPU use is
  the change in `busy` over the change in `total` between two readings), memory and
  the loop root's disk, null for what the host doesn't report.
- MCP write tool `budget.set(total)` (M119): runs `10km config set budget.total
  <total>` (a number above 0). It changes a loop setting: a client with write tools
  can now raise, lower or set the budget, as the operator; agents' sessions are
  refused, as `10km config set` refuses them.

### Changed

- `prompts/common.md`: project repos hold only the project, with the `Loop-Session:`
  trailer as the one loop reference a project commit carries; comment only where it
  adds what the code can't say, and never record history in comments or docs. Loops
  merge this with their prompts.

### Removed

- MCP write tool `issues.create_backlog`: `issues.create` with type `backlog` and
  assignee `planner` does the same.

### Fixed

- `10km doctor` checks a gate's or agent command's program: its first word after
  any leading `NAME=value` assignments (which may hold `$(...)`, backticks or
  `${...}` with spaces) and redirections, or past a command of assignments only
  (`X=1; make`). A program that is itself an expansion (`$(...)`, `${...}`,
  backticks, `$NAME`) or a subshell is not checked (it passes, saying so). Before,
  `X=$(realpath ../a) cmd` failed as `../a): not found`.
- `10km notify --help` (or `-h`) prints its usage and sends nothing; before, it sent
  a notification titled `--help`. Any other argument starting with `-` that isn't
  `--priority` or `--key` is a usage error (exit 1, nothing sent); `--` ends the
  options, for a title starting with `-`.

## [0.5.0] - 2026-12-10

### Upgrading

The database schema is now version 5: every command but `10km init` refuses a
version 4 database (R359), saying to run `10km init`. A version 3 database is no
longer migrated: upgrade a 0.3 loop to 0.4 first. Upgrade in this order:

1. In an operator session, merge the release and run the tests, without running
   the new `10km init`, then mark the session done.
2. `10km resume` if the loop was stopped or paused. The Curator merges the session
   while the database is still version 4, so the previous release, that Curator
   included, works unchanged until then.
3. Once it has merged the session, and no agent session is active, run `10km init`
   (this release's, on `PATH`). A session whose agent has exited, or that has run
   past its role's time-out, doesn't count. It migrates the database, in one
   transaction, after a backup next to it, `loop.db.v4-<UTC time>.bak`:
   - it creates the `schedules` table and its `auditor` row from the loop's
     `AUDIT_TIME` and `AUDIT_TIMEZONE` (a daily cron time in that zone) and
     `AUDIT_CYCLES_LIMIT` (`@cycles N`), as `config.json` has them, else as the
     old defaults (07:00 UTC, no cycle limit); with neither trigger set, the
     schedule is disabled. Its last run is the newest Auditor session, and it is
     next due at its first time after that run started, so an audit missed today
     runs once. Auditor sessions get the cycle planned last before they started
     (for `@cycles N`);
   - the `audits` table and its rows go (the backup keeps them);
   - sessions and issues lose the checks on their roles (a schedule's name
     is a role); Auditor sessions keep their role, `auditor`, and their names; the
     loop record's `last_audit` is dropped;
   - after the commit, `AUDIT_TIME`, `AUDIT_TIMEZONE` and `AUDIT_CYCLES_LIMIT` are
     removed from `config.json`, and `AUDITOR_AGENT` and `AUDITOR_TIMEOUT` become
     `SCHEDULE_AGENT` and `SCHEDULE_TIMEOUT` (if that fails, the result says so:
     change them with `10km config set` and `unset`).

   Rerunning it changes nothing. The result lists the schedule it made and any
   setting it couldn't read.

Between steps 2 and 3 this release refuses the version 4 database, as 0.4 did a
version 3 one: the Dispatcher launches nothing and notifies you once.

Also:

- Adapted prompts: the Auditor writes no audit report (`msm audit create` is gone):
  its output is its commits and the issues it raises, and it no longer reads the
  last audit; the Curator no longer reads audits, and the status prompt reads the
  last Auditor session's commits and issues. `msm audit` is gone. The common prompt now says
  how every role but the Worker finds the open issues assigned to it (the
  Dispatcher's preamble has a `Role:` line), so a role prompt needn't. Compare the loop's
  `prompts/auditor.md`, `curator.md`, `status.md`, `common.md` and `kickoff.md` with
  this release's.
- Over MCP, `audits.list` and `audits.get` are gone, and `loop.live` has
  `schedules` where it had `audits` (its `counts` have no `audits` or
  `last_audit_at`, its `loop` no `last_audit`); `loop.schema` reports version 5.
  `10km status --json` is format 3, with `schedules` where `audits` was. mtv 0.5.0
  is the matching release.

### Added

- Schedules (R414-R418): any number of schedules, kept in the database with
  `msm schedule create|get|list|update|remove|due`, open to agents and the
  operator. A schedule runs an agent session on its `prompt` file (worktrees, merged
  by the Curator) at its `times`: 5-field cron expressions, `@hourly`, `@daily`,
  `@weekly`, `@monthly`, or `@cycles N`, in its timezone. At most one run per
  schedule is open and one schedule's run starts per Dispatcher pass, the longest
  overdue first, before the Curator, as the Auditor did. The Auditor is the built-in
  `auditor` schedule, daily at 07:00 UTC for new loops; change it with
  `msm schedule update auditor`. For scripts, use the host's cron.
- `10km schedule run <name>`: run a schedule once, now (it makes it due and wakes
  run-loop with `SIGUSR1`). Over MCP: `schedules.list`, `schedules.get` (read) and
  `schedules.create`, `schedules.update`, `schedules.run` (write).
- Roles: the fixed roles are the Planner, Worker, Curator and operator; each
  schedule is a role, its name (the Auditor's, `auditor`), to which issues can be
  assigned. msm checks an issue's `assignee_role` (a fixed role but `worker`, or a
  schedule's), and refuses to remove a schedule while open issues are assigned to
  it. Runs are named `schedule-<name>-<n>-<random>`.
- `SCHEDULE_AGENT` and `SCHEDULE_TIMEOUT`, for every schedule's runs; a schedule's
  `timeout` wins.
- `10km doctor` warns about an enabled schedule whose prompt file isn't in the
  central loop worktree, and about a disabled one with open issues assigned to it
  (which `10km status` marks too).
- `10km status` lists the schedules, with when each is next due and its last run.
- A schedule waits, still due and without a failed launch, until its prompt file is
  in the curated loop worktree, so an operator session can add both the file and
  the schedule (`prompts/session.md`), and it runs once the session is merged
  (R418).

### Changed

- Launch backoff (R401): a strike is a failed launch or a session that ended
  without being done, however long it ran, for every role, Workers and schedules
  included. After each strike the role's launches are held for `LAUNCH_BACKOFF`
  seconds (now 30 by default), doubled for each earlier strike in a row (by when
  they ended, no done session of the role between them), with no cap; at
  `LAUNCH_STRIKE_LIMIT` (8) strikes in a row the Dispatcher stops the loop, naming
  the role, or disables the schedule whose role it is, and notifies you (critical),
  instead of notifying at the longest hold. `10km resume` ends every streak;
  stopping the agents (`--now`) no longer does. A hold only delays the role's later
  launches; the sessions that struck, and their tasks, are handled as before (a
  Worker's task expires, the cycle moves on). `LAUNCH_FAIL_LIMIT`,
  `LAUNCH_FAIL_WINDOW` and `LAUNCH_BACKOFF_MAX` are no longer settings: leftovers in
  `config.json` are ignored, and `10km doctor --fix` removes them.

### Removed

- The settings `AUDIT_TIME`, `AUDIT_TIMEZONE` and `AUDIT_CYCLES_LIMIT`: the
  `auditor` schedule's `times` and `timezone` replace them. The Auditor no longer
  waits for a first curated cycle (R147): it runs at its first time.
- `msm audit`, the `audits` table and `Loop.last_audit`; Auditor sessions are
  numbered by the `auditor` schedule's sessions (R124).
- `AUDITOR_AGENT` and `AUDITOR_TIMEOUT`: `SCHEDULE_AGENT` and `SCHEDULE_TIMEOUT`
  replace them.

## [0.4.0] - 2026-12-06

### Upgrading

The database schema is now version 4: every command but `10km init` refuses a
version 3 database (R359), saying to run `10km init`. Upgrade in this order:

1. In an operator session, merge the release and run the tests, without running
   the new `10km init`, then mark the session done.
2. `10km resume` if the loop was stopped or paused. The Curator merges the session
   while the database is still version 3, so the previous release, that Curator
   included, works unchanged until then.
3. Once it has merged the session, and no agent session is active, run `10km init`
   (this release's, on `PATH`). A session whose agent has exited, such as that
   Curator's, or that has run past its role's time-out, doesn't count. It
   migrates the database, in one transaction, after a backup next to it,
   `loop.db.v3-<UTC time>.bak`:
   - each issue's uuid becomes a number, 1, 2, ..., by `created_at` (ties by
     insertion order), and the loop's `last_issue` is the last one;
   - each issue uuid in task instructions, issue descriptions and resolutions, and
     cycle reports becomes `issue<id>`;
   - titles are kept, agents' `ESC<n>` labels included, except the Dispatcher's own
     budget escalations (no `assigner_session`), which lose their leading `ESC<n>: `;
   - notification keys in `.10km/notices.json` that name an issue uuid
     (`escalation-<uuid>`, `budget-reached-<uuid>`) name its number instead;
   - the action log gets one `issue migrate` line per issue, mapping its uuid to its
     number;
   - the loop record's `empty_cycles` column is dropped.

   Rerunning it changes nothing. The first pass after it expires the sessions of
   agents that ran across the merge, and the next Curator treats them as expired
   sessions.

Between steps 2 and 3 this release refuses the version 3 database, with R359's
message: each Dispatcher pass launches nothing and notifies you once that the
database is unreadable, giving that message; agents still running have their last
`msm` calls refused; and the loop does nothing until `10km init` has run.

Also:

- Adapted prompts: drop `ESCn` numbering from escalation titles (an issue's number is
  its id: refer to issues as `issue<id>`, `issue12`), and drop `BACKLOG.md` (the
  backlog is the open issues of type `backlog`; the file is no longer kept or read).
  Read the issues assigned to a role by `assignee_role`, not by `type`. Compare the
  loop's prompts with this release's `prompts/common.md` (which now says when and
  how to create backlog items and escalations) and `prompts/escalation.md` (now only
  how to write an escalation to the operator).
- mtv 0.4.0 is the matching release: over MCP, issue ids are integers, `loop.live`'s
  `loop` has no `empty_cycles`, and `10km status --json` (and `status.get`) is
  format 2, whose `loop` has no `empty_cycles` either.
- `IDLE_CYCLE_LIMIT` is no longer a setting. If the loop's `config.json` sets it,
  `10km doctor` warns that it is ignored; `10km doctor --fix` removes it.
- In adapted prompts, replace empty-cycle planning with `prompts/planner.md` step 3,
  remove the Curator's `idle` escalation and stop reason, and take the new commands
  of the Planner's step 8 and the Curator's steps 9-11.

### Changed

- The Planner creates the cycle and ends its session in one command,
  `msm cycle create '<json>' && msm session done <session>`, so a failed create
  leaves its session open, to fix and run again (R196). Before, a Planner that ran
  the two one after the other ended its session after a failed create, the phase
  stayed plan, and a second Planner redid the work.
- The Curator runs `curate-publish ... && curate-cleanup` as one command and exits
  only once both have succeeded (or once it decided to publish nothing), fixing the
  cause and rerunning the step that failed (R413).
- No empty cycles: whenever no work can proceed, the Planner stops the loop with a
  blocking operator escalation, `blocked: ...` or `done: ...`, saying what the
  loop waits for: the operator's answers to open escalations, something outside
  the loop (and what to check), or nothing, the project being done (R404, R195).
  The Curator still raises `done` when it finds the project done (R247). `msm cycle
  create` still accepts `"tasks": []` (the phase goes to curate, R109), but no
  prompt plans one.
- The Planner turns an issue of another type that asks for work (a feature request,
  say) into backlog items, and answers it with their ids.

- Generic issues (R174, R409-R412): an issue's `type` is any non-empty label (empty
  or missing is EINVAL); msm, the Dispatcher and the status report treat every type
  alike. `escalation` and `backlog` are the loop's conventions. An operator
  escalation is any open issue assigned to the operator, whatever its type: it holds
  `msm loop resume` when blocking (R313), counts for the budget (R375-R377), the
  status report and notifications.
- An issue's id is a number, `Loop.last_issue + 1`, never reused (R84, R85, R409):
  `msm issue get 12` (or `issue12`). The Dispatcher no longer numbers escalations
  `ESCn`: its titles carry no number (`Budget reached: ...`, `Agent may still be
  running: ...`). `loop update` can't change `last_issue` (R61).
- `10km status --json` is format 2 (R394): `escalations` lists the open issues
  assigned to the operator, any type, each with its `type`; `other_escalations` and
  `backlog_open` are replaced by `other_issues`, the other open issues counted by
  `assignee_role` and `type`; issue ids are integers. The text report names issues
  `issue<id>` and lists the other open issues per role and type.
- MCP (M41, M43, M46, M47, M58, M59): issue ids are integers in every tool that
  returns or takes one (`issues.list`, `issues.get`, `loop.live`'s `escalations` and
  `backlog`, `status.get`, `issues.answer`, `issues.resolve`); `issues.list`'s `type`
  is any label, matched exactly, or `all`; `loop.schema` reports version 4.
- Prompts: `prompts/common.md` says, for every role, when and how to create backlog
  items and escalations (search first; one scope per backlog item, with its
  Definition of Done; only escalations go to the operator, and Workers escalate to
  the Curator); each role reads the open issues assigned to it by assignee. No
  prompt or doc keeps `BACKLOG.md` (R12, R180 removed).

### Removed

- Empty-cycle counting and the idle stop: `Loop.empty_cycles` (schema version 4,
  `msm loop get`), its count in `cycle create` and reset in `loop resume`, the
  `IDLE_CYCLE_LIMIT` setting, the Curator's `idle` escalation and stop reason, the
  status report's `N empty cycles in a row`, `empty_cycles` in `10km status
  --json` (format 2) and in the MCP `loop.live` `loop` row (M41) (R32, R72, R324
  removed; R85, R247).

## [0.3.0] - 2026-12-03

### Upgrading

- Before resuming the loop, run this release's `10km init`: in the operator session
  that merges the release, `loop/bin/10km init` in the session's directory (the
  `10km` on `PATH` is the previous release until the Curator merges it). Where a
  repo's `tenkm.curatedBranch` is unset, it takes the value of the old
  `tenkm.defaultBranch`, else `tenkm.mainBranch`, else the branch checked out in
  central. The old names are kept, so agents still on the previous prompts work.
  Until it has run, this release launches no sessions in a repo without
  `tenkm.curatedBranch`.
- In the same session, search the loop's own adapted prompts and scripts for
  `tenkm.defaultBranch` and `tenkm.mainBranch`, and read the branch with
  `git config --get tenkm.curatedBranch` instead.
- Once the Curator has merged the release, run `10km doctor --fix` (the loop's own,
  on `PATH`): it removes the old names, which `10km doctor` warns of until then.

### Changed

- Backlog items (R194, R242, R406, R407): an open item is one scope with a Definition
  of Done, holding only work still to do. A task planned from an item names it and
  leaves it open; the Curator resolves the item once a merged task completes it, and
  files what remains as a new item. The Planner splits items that hold more than one
  scope.
- Each repo's curated branch, the branch the loop merges into, is the git setting
  `tenkm.curatedBranch` (renamed from `tenkm.defaultBranch`, and before that
  `tenkm.mainBranch`); 10km reads only that name, from the repo's own config. It
  is required: a repo without it no longer falls back to its checked-out branch or
  `main`, so launches fail, saying how to set it, and `10km doctor`'s
  `repo <name> curated branch` check fails, naming the repo and the fix. Prompts
  read it with `git config --get tenkm.curatedBranch`.
- The MCP read tool `sessions.worktrees` (M84) gives each repo's curated branch and
  its commit as `curated_branch` and `curated_commit`, renamed from `main_branch` and
  `main_commit`. mtv 0.2.1 and older read `main_branch`: for a loop on this release,
  where an operator session's *cancel session* confirmation, and the note after it,
  list a repo with commits not on its curated branch, they say "not on undefined";
  mtv 0.2.2 reads either name. `10km status --json` has neither field and keeps
  format 1.

### Fixed

- The commit hook skips the `Loop-Session` trailer on the repo's curated branch
  (`tenkm.curatedBranch`), not on a branch named `main`.
- Failed launches count toward a role's launch hold (R401) as quick deaths, and
  when the newest quick death is a failed launch, the hold's notice gives its
  error. Before, only sessions that expired soon after launch counted, so a launch
  that failed every pass (a session that couldn't be created, say) was retried every
  pass without end. A session
  still running past `LAUNCH_FAIL_WINDOW` now ends a streak, as one that ended
  after living that long does.

## [0.2.3] - 2026-12-02

### Fixed

- Image: `:latest` stayed at 0.1.0: the step that decided it couldn't fetch the
  release's own tag, so no later release got it. A run on a tag uses that tag's
  workflow, so this applies from the first release after 0.2.2.

### Changed

- Image: each pushed release tag publishes `:X.Y.Z`, `:sha-<commit>` and `:latest`,
  so `:latest` is the release tagged last, not the highest version. The image is
  pushed by digest and tagged only once the pushed linux/amd64 image's layers are
  found to be the smoke-tested image's; runs of one ref are one at a time, and a
  manual run on a branch other than `main` publishes nothing.

### Removed

- The image workflow's weekly rebuild of `main` and of the newest release, and
  `scripts/newest-release` and `scripts/still-newest`.

## [0.2.2] - 2026-12-02

### Changed

- A Planner that finds no work can proceed, because the remaining work waits on
  open operator escalations or the project is done, now stops the loop itself
  instead of creating an empty cycle: it decides before changing anything, raises
  one blocking operator escalation, `blocked: ...` or `done: ...`, listing what
  the loop waits for, notifies the operator, runs `msm loop stop blocked` (or
  `done`) and ends its session, creating no cycle, editing no files and leaving
  answered issues for the next Planner. The phase stays plan; after the operator
  answers and resumes, the next Planner plans. Work that can proceed is still
  planned while other work waits on the operator. Before, the loop ran
  `IDLE_CYCLE_LIMIT` empty Planner and Curator rounds before the Curator stopped
  it as idle; that stays the backstop for empty cycles (R404, R195, R196, R247,
  R248; `prompts/planner.md` step 3).
- `curate-prepare` closes done Planner sessions that ended before the open cycle
  was planned (a Planner that stopped the loop), so the next cycle's curation
  selects only its own Planner (R208).
- The Planner and the Curator notify each blocking operator escalation with
  `notify --key "escalation-<id>"`, so it is notified once, whoever notifies
  (R248).

## [0.2.1] - 2026-12-01

### Added

- Launch backoff: when the latest `LAUNCH_FAIL_LIMIT` (3) sessions of a role all
  expired within `LAUNCH_FAIL_WINDOW` (900) seconds of their start, as an agent that
  can't start does (lapsed credentials, a broken agent command), the Dispatcher holds
  that role's launches for `LAUNCH_BACKOFF` (180) seconds after the newest, doubling
  with each further quick death up to `LAUNCH_BACKOFF_MAX` (1800), logs each held
  pass and notifies the operator (critical) once per streak, instead of relaunching
  it every pass. After a hold it launches one session of the role at a time until
  one outlives the window. `10km resume` and `pause --now`/`stop --now` end a
  streak, so agents the operator stopped are no quick deaths. The four are 10km
  settings (`10km config set`); `LAUNCH_FAIL_LIMIT=0` turns it off (R400, R401).
- A cache for the Curator's gates, set in `loop.env`: `CURATOR_CACHE`, a directory
  (relative to the loop root unless absolute), and `CURATOR_CACHE_VAR`, the variable
  the gates read it from. `gate` creates it and passes it to a Curator's gates
  only; other sessions' gates run with that variable unset, even when their
  environment sets it; runs that get it take turns, holding `<cache>.lock` (R402).
  For build outputs that outlive Curator sessions, so a validation run doesn't
  rebuild from nothing.

### Fixed

- Every agent 10km launches in a session (the Dispatcher's, `launch-test`'s and
  operator sessions') gets `SCRATCH_DIR`, its session's `scratch` directory, which
  is now made with the session; until now only gates got it, so a prompt that
  used `$SCRATCH_DIR` outside a gate found it unset (R18, R384). The common prompt
  says to put scratch files there.

- An agent command starting with variable assignments (`X=1 claude ...`) or `env`
  (`env X=1 kiro-cli ...`) was taken for a harness named after its first word: its
  runs were recorded under a harness `X=1` (`unknown` in `10km mcp`), and read with
  Claude Code's parser, so a kiro-cli run's credits weren't recorded and didn't
  count towards the budget. The harness is now the program the command runs, after
  assignments and wrappers (`env`, `exec`, `command`, `nohup`, `nice`, `timeout`,
  `stdbuf`) with their options (R403).
- On hosts with procps-ng 3.3.10, every agent looked dead: that `ps` reads
  `-o pgid=,stat=,lstart=` as one column, so the process launcher found no process
  in any group. The Dispatcher expired running agents after the start grace, and a
  gate run waited on by a later `gate` call counted as killed. It now asks `ps` for
  one field per `-o` (R157).

## [0.2.0] - 2026-12-01

### Added

- `10km version` and `10km --version`: the 10km version and the newest commit of
  10km's `main` the loop includes, such as `10km 0.2.0 (a1b2c3d)`, or
  `10km 0.2.0 (unknown)` when git can't read the checkout (R396).
- `10km status --json`: the status report as a JSON object, with ISO 8601 UTC times
  and durations in seconds, documented in docs/usage.md (R394). It is compact
  unless stdout is a terminal.
- `10km mcp`: the read tool `status.get`, the object `10km status --json` prints
  (M114).
- The status report ends with the version line (R396).
- `__version__` in `tenkm/__init__.py`, `CHANGELOG.md`, and `scripts/check-release`,
  which the image workflow runs on a `v*` tag so that a release is published only
  when the tag, `__version__` and this file agree (R398).

### Changed

- `10km status` shows sessions by their start and duration: `started 19:47  running
  for 25s of 1h` for active ones, `started 19:37  ran 4m  done` for those
  waiting to be curated (R361); open escalations as `raised 19:35, open for 12m`
  rather than `since 19:35, 12m ago`. It lists only the open escalations to the
  operator (counting those to other roles) and the answered issues the operator
  raised, four of each by severity then most recent, the rest counted by severity,
  and cuts long free text with `...` (R394).
- `10km mcp`'s `serverInfo.version` is the 10km version (`0.2.0`), no longer
  `git describe` of its checkout (M12); the commit is in `status.get`'s `version`.
- The image's `latest` tag is the newest release: a release tag publishes `X.Y.Z`,
  and `latest` when it is the highest release; builds of `main` publish `main` (no
  longer `latest`) (R398). The newest release is the highest `vX.Y.Z` tag on `main`
  that passes `scripts/check-release`. The weekly run rebuilds `main` and the newest
  release (`X.Y.Z` and `latest`, smoke-tested) on newer base packages, without the
  build cache. A release image's local `main` is the release.

### Fixed

- The image no longer contains a GitHub Actions job token: `actions/checkout`
  wrote it into `.git/config`, which the image ships. Images published before this
  (v0.1.0 and builds of `main`) contain one, expired when its job ended.
- `10km status` on a loop without a database says so (`no database at ...`) and
  exits non-zero, instead of a traceback (R399).
- A loop created with its database elsewhere (`MSM_DB`) but never started was taken
  for one that never ran when `MSM_DB` was forgotten, so `10km start` created a
  second, empty database. `10km init` now records the database's path in
  `.10km/database`, and start, init, kickoff and `doctor --fix` refuse, saying to
  check `MSM_DB` and where the database was created (R342).

## [0.1.0] - 2026-11-30

The first release: 10km as it was on `main` at commit e197e8e, before it had a
version in its code.

- The loop: Planner, Workers, Curator and Auditor sessions, dispatched by
  `run-loop` or any scheduler, with the `msm` state machine and its database.
- Operator sessions from a shell or an MCP client: one-shot, interactive on a
  terminal, stop and cancel.
- `10km mcp`: the loop over MCP (revision 2026-07-28), read tools for mtv and agents,
  and write tools for the operator.
- Settings with one home each (`10km config`, `loop.env`), a budget, gates,
  notifications, metrics and `10km doctor`.
- The container image `ghcr.io/<owner>/10km`.
