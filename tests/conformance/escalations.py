"""Conformance map: Escalations. See tests/conformance.py."""
SECTION = "Escalations"

E = "prompts/escalation.md"

MAP = {
    "R176": ("prompts/common.md", "Assign it to the role that can answer: `planner`, `curator`, "
                                  "or a prompt schedule's role, such as `auditor`"),
    "R177": [("prompts/common.md", "Only escalations go to the operator, and only from the Planner, "
                                   "Curator and Auditor"),
             ("prompts/common.md", "A Worker escalates to the Curator, which passes operator "
                                   "questions on"),
             ("prompts/worker.md", "create an escalation for the Curator"),
             "tests/test_loop.py:TestDispatch.test_unstopped_escalation_has_no_number_in_its_title",
             "tests/test_budget.py:TestBudgetCheck.test_at_the_budget_stop_escalate_and_notify_once"],
    "R178": [(E, "`description`, in this order: what is needed, the context (why the loop "
                 "can't settle it, with evidence: commits, logs, test names), the options, "
                 "and your recommendation."),
             (E, "When to escalate, and to whom, is in `prompts/common.md`."),
             ("prompts/common.md", "Before you write an escalation to the operator, read "
                                   "`prompts/escalation.md`.")],
}

PENDING = set()
