# Changelog

The notable changes in each release of 10km. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html). How to make a release:
[docs/contributing.md](docs/contributing.md#releases).

## [Unreleased]

### Changed

- Agents don't assign backlog items to the operator unless asked (R408): what needs the
  operator is an escalation, which `10km status` and mtv show as waiting for the
  operator. A backlog item assigned to the operator wasn't.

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
