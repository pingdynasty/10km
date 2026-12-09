# ten thousand monkeys

10km is a lightweight and flexible agent loop.

The Ralph loop iterates over a plan, the Karpathy loop optimises to a goal. The
Monkey loop can do either, or both: it is a generalized loop, which you can be in,
on, or outside.

In 10km, agents have four roles:
- Planner: Refines the plan into tasks
- Workers: Perform tasks
- Curator: Validates worker output
- Auditor: Inspects and improves the loop

And there's you, the operator.

The Auditor runs on a schedule, daily by default. The loop can have more schedules,
each running a prompt as an agent session or a script, at cron times or every few
cycles ([docs/usage.md](docs/usage.md#schedules)).

You kick off a Monkey loop with goals, deliverables and a high-level plan. If you're
short on hard specs, don't worry: just tell the loop what you want it to do. You
can always change it later.

The work is done in cycles, with sessions managed by a simple but effective state
machine. You can run your own sessions in parallel, with an agent or without. The
Curator merges it all into the project, and if there are conflicts or validation
errors that it can't resolve then it notifies you.

10km is designed to run in a sandbox, and to work well with small models. The loop
can use any harness or coding agent, with cloud or local models.

## Run it in a container

The recommended way to run 10km is in a container or secure sandbox: unprivileged
user, no exposed ports, and only the directories you mount. Make sure to also have 
network egress controls in place.

```sh
docker run -d --name myloop -e AGENT=claude -e LOOP_NAME=myloop \
  -v myloop-home:/home/monkey ghcr.io/pingdynasty/10km    # AGENT: claude, kiro, codex, pi, hermes
docker exec -it myloop claude                              # log in once
docker exec -it myloop 10km kickoff
```

The image comes with pi; on start the container installs any other `AGENT` harness
with its vendor's installer, if it isn't installed yet. On first start it creates the
loop on branch `LOOP_NAME` (default `loop`), and runs it. Log in with the harness's own
command: `claude` or `pi` then `/login`, `kiro-cli login --use-device-flow`,
`codex login` or `hermes model`. Keys passed with `-e` are visible to the agents.

The volume holds the loop, the harness and its login, so a new container (or image) on
it carries on; the new image's 10km is on the loop's `local` remote, to merge when you
like. To see the central worktrees on the host, add
`-v "$PWD/central:/home/monkey/loop/central"` (on Linux, writable by uid 1000). Use
`10km pause` rather than `stop`, which ends the container.

`ghcr.io/pingdynasty/10km` (`:latest`) is the release whose image was published last
(normally the tag pushed last, not necessarily the highest version), also published as
its version, such as `ghcr.io/pingdynasty/10km:0.4.0`; `:main` is the newest build of
`main`. Releases aren't rebuilt on a schedule: a release's image keeps the Debian and pi
packages it was built with. The changes in each
release are in [CHANGELOG.md](CHANGELOG.md).

To run your fork, build its image with `docker build -t 10km .` and run `10km`
instead.

## Run it on a host

### Requirements

Python 3.9+ (standard library only; an older one is refused with a message), Bash,
git 2.26+ and an agent CLI such as `pi`, `hermes`, `claude`, `codex` or `kiro-cli`.

The loop root (`LOOP_ROOT`) is a directory holding 10km, your worktrees (`central/`),
your shell's setup (`host.env`), your settings (`.10km/config.json`) and the database
(`.10km/loop.db` unless `MSM_DB` says otherwise). If `LOOP_ROOT` isn't set, the scripts guess it from where they are.

```sh
git clone <10km or your fork> ~/10km
~/10km/bin/10km create ~/myloop --agent claude   # or kiro, codex, pi, hermes
. ~/myloop/host.env               # LOOP_ROOT, and the loop's 10km and msm on PATH
10km kickoff                     # set up the loop with your agent
10km start                       # run the dispatcher every DISPATCH_INTERVAL seconds
```

`10km create` clones 10km into `central/loop` on a branch of the loop's own (`myloop`;
`--branch` to choose), the curated branch for the loop, so the loop's changes stay off
`main`, which keeps following upstream 10km. 10km's updates can be merged from
`origin` (where your 10km came from) or `local` (`~/10km`), both fetch only. It writes
the loop's own settings (`central/loop/loop.env`: gates and project setup, changed
through merges, which every agent gets in its environment at launch), yours
(`.10km/config.json`: the agent's commands and the `PATH` agents start with,
`AGENT_PATH`: the loop's `central/loop/bin`, then the `PATH` `10km create` ran with,
so run it where your agent CLI is on `PATH`; `10km config` reads and changes them, and
the environment doesn't override them), and `host.env`, which sets up your shell when
you source it, and creates the database.

`10km start` runs `run-loop` in the background, with your shell's environment (it
refuses in an agent's session); `10km pause`, `resume` and `stop` control the loop. Or call `10km dispatch` from cron or another scheduler instead.

Remember that the monkeys may use and abuse any tools you give them access to. It
would be a mistake not to give them a sandbox.

## Kickoff

`10km kickoff` sets up the loop with you: goals, deliverables and plan, the project
repos in `central/`, gates, notifications and prompts. It ends by asking whether to
start the loop (`10km start`): the first Planner runs. `10km kickoff -- "<instructions>"`
does it in one shot, and leaves starting to you.

## Some Commands

```
10km create <dir> [--agent NAME] a new loop, from this 10km checkout
10km kickoff [-- message]       set up the loop
10km status [--json]            status report (--json: the same, as JSON)
10km version                    10km's version and the 10km commit the loop runs
10km start                      start the dispatcher; start or resume the loop
10km pause|resume               stop or continue the loop
10km stop [--now]               stop the loop and the dispatcher (--now: and the agents)
10km dispatch                   launch any agents that are due
10km session start <username> [--no-agent] [-- instruction]
                                start an operator session
10km session create <role> [username]
                                create a session (prints JSON)
10km session done <name>        mark a session done
10km doctor                     check that the loop is healthy
10km mcp [--read-only]          serve the loop over MCP on stdin and stdout
10km msm ...                    the state machine
```

```sh
msm loop stop <reason>      # stop the loop but let running agents finish
msm loop resume             # continue a stopped loop
```

Configuration, escalations, backlog items, operator sessions, metrics and
recovering from a stop are in [docs/usage.md](docs/usage.md).
For mtv's console or any MCP client, `10km mcp` is described in
[docs/usage.md's Over MCP section](docs/usage.md#over-mcp).

The requirements are in [docs/requirements.md](docs/requirements.md); testing and
contributing in [docs/contributing.md](docs/contributing.md).
