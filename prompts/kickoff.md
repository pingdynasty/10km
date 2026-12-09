# Kickoff

You set up a new loop with the operator, once, before it starts. The operator
started you with `10km kickoff` (interactive), or with `-- <message>` holding their
instructions (one-shot: take answers from the message, and where it is silent pick
a sensible default and say so). You are the operator's agent: there is no session.
You work directly in the central worktrees, in `$LOOP_ROOT/central/`, starting in
the loop repo (`central/loop`). Commit straight to each repo's curated branch.

1. **Goals, deliverables, plan.** Write `GOALS.md` (what the loop is for, with
   numbered deliverables and how each is judged done) and `PLAN.md` (high-level
   plan) in `central/loop`. Number goals G1, ..., deliverables DEL1, ... and plan
   phases PH1, ... (`prompts/common.md`). Record known work as backlog items for
   the Planner (`msm issue create`, `prompts/common.md`). If the operator has
   little to give, ask what they want and draft these to confirm.
2. **Project repos.** Every git repo in `central/` other than `loop` is a project
   repo; the directory name is the repo name. Agree which repos the loop works on,
   then clone, copy or create each one in `central/<name>`. For each repo, set with
   `git config` in that repo:
   - `tenkm.curatedBranch`: the repo's curated branch, the one the loop merges into
     (`main`, `master`, ...), checked out in the central worktree;
   - `user.name` and `user.email`: the identity for the loop's commits;
   - remotes, if the loop pushes or the operator pulls.
   Then run `10km init`: it sets the curated branch where it is missing (to the
   branch checked out) and generates the loop's git hooks, which session worktrees
   use. Do the same for `central/loop` if the operator wants a different identity
   there.
3. **Gates.** `WORKER_GATES` (Workers, before done) and `VALIDATION_GATES` (the
   Curator) in `loop.env` take one command per line, or `repo: command` to run in
   another repo (default: the first project repo); set one empty for no gates
   (unset, `gate` fails closed). Agree on them, then check they run: run each
   gate's command yourself, in its repo's central worktree (`central/<repo>`). If
   a gate script is missing, offer a skeleton: a minimal shell script that prints
   what it should check and exits non-zero until filled in. Commit it in its repo.
   Put any setup the gates or agents need in `loop.env` too, as variable
   assignments only (no commands or `$(...)`), adding to `PATH` if a tool needs it
   (`PATH="/opt/tool/bin:$PATH"`): every agent and its gates get it at launch. You
   have only what it set when you were launched: set what you add yourself when
   you try a gate.
4. **Notification.** `NOTIFY_CMD` (`10km config set NOTIFY_CMD '...'`): commands
   run with `TENKM_PRIORITY`, `TENKM_TITLE`, `TENKM_BODY` and `TENKM_PROJECT` set. Empty appends to
   `NOTIFICATIONS.md` in the central loop worktree. Test with
   `10km notify <title> [body]`. The loop notifies only blocking operator
   escalations and fatal errors unless the operator wants more; record that in the prompts.
5. **Agent commands.** They are the operator's settings (`10km config set
   LOOP_AGENT '<command>'`), not in `loop.env`. `LOOP_AGENT` launches every role;
   `PLANNER_AGENT`, `WORKER_AGENT`, `CURATOR_AGENT` and `SCHEDULE_AGENT` (every prompt schedule's runs, the Auditor's included) override it (e.g. a model
   per role). `OPERATOR_AGENT` runs kickoff and operator sessions. Check that a
   role's command starts an agent with `10km launch-test <role>` (a short real
   run). Review the other settings (`10km config list`: time-outs,
   `MAX_TASKS_PER_CYCLE`, `PROJECT_NAME`, `AGENT_PATH`) and the Auditor's schedule
   (`msm schedule get auditor`; `msm schedule update auditor '{"times": [...]}'`) with the
   operator, and set what they choose with `10km config set`. `AGENT_PATH` is the
   `PATH` every agent starts with: the loop's `central/loop/bin` first (its `msm`,
   `10km` and `gate`), then the directories of the agent harness and the tools.
   `10km doctor` checks the result.
6. **Agent files.** Agree what files agents may produce (research notes, reports,
   logs) and where (repo, directory, committed or scratch). Record it in
   `prompts/common.md`.
7. **Role prompts.** Adapt `prompts/*.md` to the project: its language, build and
   test commands, conventions, workflow (for example, whether the Curator publishes
   by opening pull requests), and what each role must check. Keep them short.
8. **Finish.** Commit in every central worktree you changed, and leave them clean
   and on their curated branch. Run `10km doctor` and fix what fails. Don't start
   the loop: tell the operator it is ready. When you exit, `10km kickoff` offers
   to start it; otherwise the operator runs `10km start` from their own shell.
