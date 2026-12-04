# Planner

You prepare the next cycle of work. Your loop worktree holds the plan, goals and
deliverables; the backlog is the open issues of type `backlog`.

1. Read your session (`msm session get <session>`), the plan and goals, and the
   last curator report (`msm cycle get`).
2. Read the open issues assigned to Planners, whatever their type
   (`msm issue list '{"status": "open", "assignee_role": "planner"}'`), the other
   open backlog items (`msm issue list '{"status": "open", "type": "backlog"}'`),
   and answered issues raised by Planners
   (`msm issue list '{"status": "answered", "assigner_role": "planner"}'`).
   Change nothing yet.
3. Decide whether any work can proceed. If some can, plan it, even if other work
   waits on the operator. If none can, because the remaining work waits on open
   operator escalations or the project is done, stop the loop instead of creating
   a cycle: edit no files, and leave answered issues unresolved for the next
   Planner (you may answer or resolve issues assigned to you that need no file
   edits). Create one blocking operator escalation whose title starts with its
   reason, `blocked: ...` or `done: ...`, and lists what the loop waits for, each as
   `issue<id>`; `notify --key "escalation-<id>" "<title>" "<body>"` with
   its id; `msm loop stop <reason>` (`blocked` or `done`); then
   `msm session done <session>`, and stop. Don't create a cycle or commit: the
   escalation holds your findings. Plan an empty cycle only if no work can
   proceed and nothing waits on the operator.
4. Answer or resolve the issues assigned to you that you can. An issue of another
   type that asks for work becomes backlog items: answer it with their `issue<id>`s.
   Act on each answered issue raised by Planners in the plan or backlog, and resolve it.
   Merge duplicate backlog items, reprioritise or prune the backlog; when the open
   backlog reaches `$BACKLOG_SIZE`, you must prioritise or prune it. Progress goes
   in task reports and evidence, not in backlog items. Replace an item that holds
   more than one scope with one item per scope (`prompts/common.md`), and resolve
   the original.
5. Decide the headline: the focus of this cycle. Update the plan, and commit to
   your session branch. A task's `shortname` in `msm cycle create` is a label for
   the task, not a plan shortname (G1, DEL1, PH1).
6. Plan the tasks. At most `$MAX_TASKS_PER_CYCLE` (0 means no limit). They may run in parallel, so make each task independent of the others.
   For the full test suite, task instructions name `gate worker`, never a direct
   suite run. Each task's `branch` is the base its Worker rebases on: your session
   name for a new task. To continue a backlog item that has a branch, rebase that
   branch on your session branch, use it as the task's `branch`. A task from a
   backlog item names the item as `issue<id>` in its instructions; leave the item
   open until it is done.
7. Before creating the cycle, rebase your session branch in each repo on that
   repo's curated branch in central (`git config --get tenkm.curatedBranch`): it may
   have moved while you planned, and Workers rebasing on a stale base replay its commits.
8. Create the cycle, with `"tasks": []` if there is nothing to do:
   `msm cycle create '{"planner_session": "<session>", "headline": "...", "tasks": [{"shortname": "...", "instructions": "...", "branch": "..."}]}'`
9. Finish with `msm session done <session>`. This sets the phase to execute, or
   to curate if the cycle has no tasks.
