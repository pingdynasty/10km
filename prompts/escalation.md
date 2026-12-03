# Escalations to the operator

How to write an escalation to the operator: an issue with `type: escalation` and
`assignee_role: operator`. When to escalate, and to whom, is in `prompts/common.md`.

- `title`: the question, in one line.
- `description`, in this order: what is needed, the context (why the loop can't
  settle it, with evidence: commits, logs, test names), the options, and your
  recommendation.

Write for a reader without the loop's files open: name issues as `issue<id>`, say
what each id or name is, and spell out each shortname on first use.

## Severity

- `low` and `high` don't stop the loop; the operator answers in their own time.
- `blocking` stops the loop: the Curator notifies the operator and stops the loop
  at the end of its pass (a Planner that can plan nothing for it stops the loop
  itself), and `msm loop resume` is refused until it is answered. Use it only when
  the loop cannot make progress without the answer.

The operator answers with `msm issue update`, as any assignee does
(`prompts/common.md`); the role that raised it follows up.
