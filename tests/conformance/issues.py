"""Conformance map: Issues. See tests/conformance.py."""
SECTION = "Issues"

RR = "tests/test_requirements_roles.py:"

MAP = {
    "R174": [RR + "TestIssueTypes.test_an_issue_type_is_any_label_never_empty",
             "tests/test_loopdata.py:TestIssueIds.test_type_is_any_label_matched_exactly",
             ("prompts/common.md", "Issues are escalations (`type: escalation`, a request for help "
                                   "or a decision) and backlog items (`type: backlog`, work for later)"),
             "tests/test_loop.py:TestDispatch.test_unstopped_escalation_has_no_number_in_its_title",
             "tests/test_budget.py:TestBudgetCheck.test_at_the_budget_stop_escalate_and_notify_once",
             "tests/test_mcp_write.py:TestArgv.test_each_tool_runs_its_command"],
    "R409": ["tests/test_requirements_msm.py:TestIssuesAndAudits."
             "test_issue_ids_are_numbers_from_last_issue_never_reused",
             "tests/test_requirements_msm.py:TestIssuesAndAudits.test_issue_get_and_update",
             "tests/test_loop.py:TestDispatch.test_unstopped_escalation_has_no_number_in_its_title",
             "tests/test_budget.py:TestBudgetCheck.test_a_budget_still_reached_stops_the_loop_again",
             "tests/test_status_json.py:TestCollect.test_operator_escalations_and_answers",
             ("prompts/common.md", "refer to it as `issue<id>` (`issue12`) in titles, descriptions, "
                                   "reports and task instructions, and put no other number in a title")],
    "R411": ["tests/test_requirements_msm.py:TestLoopRecord."
             "test_resume_is_refused_by_assignee_whatever_the_type",
             "tests/test_budget.py:TestBudgetCheck."
             "test_the_budgets_issues_by_assignee_and_title_whatever_the_type",
             "tests/test_status_json.py:TestCollect.test_operator_escalations_and_answers",
             ("prompts/common.md", "Only escalations go to the operator"),
             ("prompts/curator.md", "Operator escalations are the open issues assigned to the operator, "
                                    "whatever their type.")],
    "R412": [("prompts/common.md", "Escalate when you need an answer or a decision you can't make "
                                   "yourself"),
             ("prompts/common.md", "A backlog item is one scope"),
             ("prompts/common.md", "Your role prompt says how you handle the open issues assigned to "
                                   "your role."),
             ("prompts/planner.md", "Read the open issues assigned to Planners, whatever their type"),
             ("prompts/curator.md", "the open issues assigned to Curators, whatever their type"),
             ("prompts/auditor.md", "the open issues assigned to Auditors, whatever their type"),
             ("prompts/session.md", "Answer the open issues assigned to the operator, whatever their type")],
    "R175": [("prompts/common.md", "`branch`: the branch holding unmerged work (expired, "
                                   "incomplete or rejected), if any."),
             "tests/test_scenarios.py:TestExpiry."
             "test_hanging_and_dead_workers_are_expired_their_work_backlogged",
             "tests/test_scenarios.py:TestRejection."
             "test_conflicting_and_failing_branches_are_rejected_and_backlogged"],
    "R314": [RR + "TestIssueLifecycle.test_status_goes_open_answered_resolved",
             RR + "TestIssueLifecycle.test_status_cannot_go_back"],
    "R315": RR + "TestIssueLifecycle.test_status_goes_open_answered_resolved",
    "R316": RR + "TestIssueLifecycle.test_operator_answers_operator_escalations",
    "R317": [RR + "TestIssueLifecycle.test_status_goes_open_answered_resolved",
             RR + "TestIssueLifecycle.test_assigner_role_is_set_by_msm"],
    "R318": [RR + "TestIssueLifecycle.test_assignee_may_resolve_without_answering",
             ("prompts/common.md", "the issue asked for work and the work is done, or its own role "
                                   "raised it, or it has no `assigner_session`"),
             RR + "TestIssueLifecycle.test_status_cannot_go_back"],
    "R319": ["tests/test_requirements_msm.py:TestLoopRecord."
             "test_resume_is_allowed_once_the_blocking_escalation_is_answered",
             RR + "TestIssueLifecycle.test_status_cannot_go_back"],
}

PENDING = set()
