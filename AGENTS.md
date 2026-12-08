# AGENTS.md

Guidance for agents working on 10km, and on loops forked from it.

10km is an agent loop: a Planner plans cycles of tasks, Workers carry them out,
a Curator validates and merges, an Auditor improves the loop.

- [docs/requirements.md](docs/requirements.md) is the source of truth. If the code
  and the requirements disagree, raise it; don't change the requirements without
  the operator.
- [docs/contributing.md](docs/contributing.md): layout, conventions, testing,
  commits. Run the quick tests (`make test`) before every commit, and all of them
  (`make test-all`) before a pull request, or let CI run them.
- [docs/usage.md](docs/usage.md): how operators run and work with a loop.

## Interacting with the loop

If you are asked to do work on a running loop, do it in a session. You probably
want to use `10km session start <username> --no-agent` and close it with `10km session done`.
Exceptions include creating backlog items and answering escalations, which can be 
done directly with `msm issue`.

## Upgrading the loop

To upgrade a running loop to a new 10km release, in an operator session:

1. `10km pause`, and let running agents finish (any still running keep the
   prompts they were launched with).
2. In the session's loop worktree, fetch 10km and merge the release tag or `main`
   into the session branch, as `prompts/session.md` ("10km updates") says: keep the
   loop's own adapted prompts and scripts, take 10km's code, and leave conflicts in
   `docs/requirements.md` or in the operator's changes to the operator. Run the
   tests through `scripts/isolated make test` (docs/contributing.md, "Testing").
3. Read `CHANGELOG.md`'s entries since the loop's previous version (`10km version`
   before the merge) and the 10km commit messages merged
   (`git log <previous commit>..<release>`), and do their upgrade steps with the
   merged release's 10km, `loop/bin/10km` in the session's directory: the `10km`
   on your `PATH` is the loop's previous one until the Curator merges the session.
   Do the steps in the order the CHANGELOG gives, leaving those it says come after
   the merge. Then run its `10km doctor`, which may report what those later steps
   fix (a database to migrate, say).
4. `10km session done <name>`, then `10km resume`: the next Dispatcher pass
   launches a Curator, which merges the session into the loop repo's curated
   branch (see [docs/usage.md](docs/usage.md), "In an operator session"). Then do
   the upgrade steps meant for after the merge.

## Settings

`10km config list` shows every 10km setting and where it comes from, `config.json`
or `defaults.env` (`10km config show`: those agents get, as `NAME=value`, for a
shell); the operator changes them with `10km config set`, and the environment sets
none of them. The loop's gates and project setup are in `loop.env` (variable
assignments only), which 10km sources only to build an agent's environment at its
launch; `gate` reads the gates from there. A change applies to whatever is launched
next; a running agent keeps the environment it was launched with (`AGENT_PATH` as
its `PATH`, what `loop.env` sets, and, for the Dispatcher's agents, every 10km
setting but the commands, as `10km config show` prints them, for its prompts). See [docs/usage.md](docs/usage.md), "Settings".

## Budget

When the loop reaches its budget (`budget.total`), the Dispatcher stops it and raises a
blocking escalation. To go on, in this order: raise or remove the budget
(`10km config set budget.total <amount>`, or `10km config unset budget.total`), resolve
the escalation (`msm issue update <id> '{"status": "resolved", "resolution": "..."}'`),
then `10km resume`. Resolving it first, while spend still reaches the budget, only brings
a new one. `10km status` shows the budget and what has been spent.

## Customising the loop

If you are running a loop in a 10km fork then feel free to adapt prompts and
scripts to your project needs. The database is best left alone and the `msm` state
machine should be the last thing that you touch.
