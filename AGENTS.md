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
want to use `10km session start --no-agent` and close it with `10km session done`.
Exceptions include creating backlog items and answering escalations, which can be 
done directly with `msm issue`.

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
