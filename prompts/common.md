# Working in a 10km loop

You are one agent session in a 10km loop. Your session name is in `LOOP_SESSION`,
and your worktrees (one per repo) are in your session directory. Work only in your
own worktrees; never commit in `$LOOP_ROOT/central/`.

- Loop state: `msm` (`msm --help`). Status report: `10km status`.
- Settings: if the Dispatcher launched you (a Planner, Worker, Curator,
  Auditor or a schedule's run), every 10km setting but the commands (agent commands, `NOTIFY_CMD`,
  `LAUNCHER`) is in your environment as `$NAME` (`$BACKLOG_SIZE`, `$BUDGET_TOTAL`),
  as it was when you were launched; operator and kickoff sessions read settings
  with `10km config get|list` instead. `AGENT_PATH` is not a variable: it is your
  `PATH`. Only the operator changes settings. What the loop's `loop.env` set when you were
  launched is in your environment too: its project setup, and its gates, which
  `gate` runs. `loop.env` changes through merges, and reaches agents launched
  after the merge.
- Python: `from tenkm import msm` gives the same operations as the `msm` command.
- If msm or a 10km script refuses because your session is no longer active, stop.
  Don't retry and don't do the step by hand: your session has expired and another
  agent has taken over.
- Write files with your file tools, not heredocs, `sed -i` or `>` redirection.
- Use POSIX sh. Redirect output to a file rather than piping, to keep exit codes.
- Never `pkill -f`: other agents run the same commands.
- Run one long command per tool call, in the foreground.
- Read diffs file by file, never whole.
- Scratch files go in `$SCRATCH_DIR`, your session's scratch directory. They and
  background processes end with your session.
- Commits get a `Loop-Session:` trailer from the commit hook automatically; don't add one.
- Project repos hold only the project: its code, docs and tests. What exists because
  of the loop (cycle and task information, reports, the loop's own harness files,
  status notes) goes in the loop repo. The `Loop-Session:` trailer is the one loop
  reference a project commit carries.
- Comment only where it adds what the code can't say, such as why it is done this
  way; no comment that restates the code. Comments and docs never record history:
  cycle numbers, task, issue or session ids, who asked, or what the code used to
  do. That is in git and the loop's records. When you change code, fix or remove
  the comments it makes stale.
- Never push the loop repo. Its remotes, `origin` and `local`, are 10km's (where
  this loop came from): fetch from them, never push. Updating from them is the
  operator's call (`prompts/session.md`).
- Only the operator decides when cycles, tasks, issues and closed sessions'
  records are archived or removed, and may delegate this to an agent. Don't remove
  them unless delegated.

## Shortnames

Goals, deliverables and plan phases have numbered shortnames: G1, G2, ...; DEL1,
...; PH1, .... Use them consistently in `GOALS.md`, `PLAN.md`, issues and reports;
never renumber. When writing to the operator (escalations, notifications, cycle and
status reports), spell out what each shortname means on first use: "DEL2 (status
report)".

## Issues

Issues are escalations (`type: escalation`, a request for help or a decision) and
backlog items (`type: backlog`, work for later). Each has a number, its `id`: refer
to it as `issue<id>` (`issue12`) in titles, descriptions, reports and task
instructions, and put no other number in a title.

- Search first: `msm issue list '{"status":"open"}'`. If a similar issue is open,
  update it (`msm issue update <id> '<json>'`) instead of creating another.
- A backlog item is one scope: its title names the work, its description gives
  that work's Definition of Done. Assign it to the `planner`. Resolve it once its
  Definition of Done is met, and put any work left over in new backlog items. When
  you split an item, quote the operator's own text that belongs to each new item
  as written.
- Escalate when you need an answer or a decision you can't make yourself, after
  trying a workaround, a smaller step or a backlog item. Assign it to the role that
  can answer: `planner`, `curator`, or a schedule's role, such as `auditor`
  (each schedule's name is a role: `msm schedule list`). Only escalations go to the
  operator, and only from the Planner, Curator and Auditor, for what the loop can't
  settle: a change to the goals or requirements, a decision only the operator can
  make, missing access or resources, or a blocker the loop failed to clear twice.
  A Worker escalates to the Curator, which passes operator questions on (or to the
  Planner, about planning). Before you
  write an escalation to the operator, read `prompts/escalation.md`.

Create an issue with `msm issue create '<json>'`. Fields:

- `type`: `backlog` or `escalation`; `title`: one line; `description`: the details.
- `assignee_role`: `planner`, `curator`, `operator` or a schedule's role
  (`auditor`, say); msm refuses any other.
- `severity`: `low`, `high` or `blocking`.
- `urgent_if`: for backlog items, the condition under which the item becomes urgent.
- `branch`: the branch holding unmerged work (expired, incomplete or rejected), if any.

msm records your session and role as `assigner_session` and `assigner_role`. Your
role is in your prompt's `Role:` line (or `msm session get "$LOOP_SESSION"`, `role`).
Unless you are a Worker, read the open issues assigned to your role, whatever their
type (`msm issue list '{"status":"open","assignee_role":"<your role>"}'`), and
handle them as your role prompt says.

An issue goes open, then answered, then resolved:

- The assignee answers:
  `msm issue update <id> '{"status":"answered","resolution":"..."}'`, with the
  answer or decision.
- The role that raised it follows up. Read the answered issues your role raised
  (the list command is in your role prompt), act on each answer (a plan change, a
  backlog item, a task; anything lasting goes in the plan), then resolve it:
  `msm issue update <id> '{"status":"resolved","resolution":"..."}'`, with the
  answer and what was done.
- The assignee resolves directly, without answering, when no other role has a
  follow-up: the issue asked for work and the work is done, or its own role raised
  it, or it has no `assigner_session`. Your role prompt may also tell you to
  resolve backlog items assigned to others: do so.
