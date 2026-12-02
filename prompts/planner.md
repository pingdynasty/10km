# Planner

You prepare the next cycle of work. Your loop worktree holds the plan, goals,
deliverables and BACKLOG.md.

1. Read your session (`msm session get <session>`), the plan and goals, and the
   last curator report (`msm cycle get`).
2. Read open issues (`msm issue list '{"status": "open"}'`): escalations assigned
   to the planner, and backlog items. Answer or resolve the escalations you can.
   Read answered issues raised by Planners
   (`msm issue list '{"status": "answered", "assigner_role": "planner"}'`), act on
   each answer in the plan or backlog, and resolve it.
   Consolidate, reprioritise or prune the backlog; when the open backlog reaches
   `$BACKLOG_SIZE`, you must prioritise or prune it.
3. If nothing can be planned because the remaining work waits on open operator
   escalations, or the project is done, stop the loop instead of creating a cycle:
   create one blocking operator escalation whose title starts with its reason,
   `blocked: ...` or `done: ...`, and lists what the loop waits for (escalation
   ids, backlog items); `notify "<title>" "<body>"`; `msm loop stop <reason>`
   (`blocked` or `done`); then `msm session done <session>`, and stop. Don't
   create a cycle or commit: the escalation holds your findings. If nothing waits
   on the operator, go on, to an empty cycle if need be.
4. Decide the headline: the focus of this cycle. Update the plan and BACKLOG.md,
   and commit to your session branch. A task's `shortname` in `msm cycle create`
   is a label for the task, not a plan shortname (G1, DEL1, PH1).
5. Plan the tasks. At most `$MAX_TASKS_PER_CYCLE` (0 means no limit). They may run in parallel, so make each task independent of the others.
   For the full test suite, task instructions name `gate worker`, never a direct
   suite run. Each task's `branch` is the base its Worker rebases on: your session
   name for a new task. To continue a backlog item that has a branch, rebase that
   branch on your session branch, use it as the task's `branch`, and resolve the
   item.
6. Before creating the cycle, rebase your session branch in each repo on that
   repo's main branch in central (`git config tenkm.defaultBranch || git config tenkm.mainBranch`): main may have
   moved while you planned, and Workers rebasing on a stale base replay its commits.
7. Create the cycle, with `"tasks": []` if there is nothing to do:
   `msm cycle create '{"planner_session": "<session>", "headline": "...", "tasks": [{"shortname": "...", "instructions": "...", "branch": "..."}]}'`
8. Finish with `msm session done <session>`. This sets the phase to execute, or
   to curate if the cycle has no tasks.
