"""Conformance map: Notification. See tests/conformance.py."""
SECTION = "Notification"

MAP = {
    "R297": ["tests/test_loop.py:TestNotify.test_commands_get_variables_and_keys_send_once",
             ("prompts/kickoff.md", "**Notification.** `NOTIFY_CMD`")],
    "R298": "tests/test_loop.py:TestNotify.test_default_appends_to_notifications_file",
    "R299": "tests/test_requirements_auditor.py:TestNotification.test_notifications_file_is_gitignored",
    "R300": ["tests/test_requirements_auditor.py:TestNotification.test_routine_passes_notify_nothing",
             "tests/test_loop.py:TestDispatch.test_missing_database_is_notified",
             "tests/test_loop.py:TestDispatch.test_empty_database_notifies_and_starts_nothing",
             "tests/test_loop.py:TestDispatch."
             "test_uninitialised_database_notifies_and_starts_nothing",
             ("prompts/curator.md", "Operator escalations are the open issues assigned to the "
                                    "operator, whatever their type."),
             ("prompts/curator.md", "`notify --key \"escalation-<id>\" \"<title>\" \"<body>\"`"),
             ("prompts/kickoff.md", "The loop notifies only blocking operator escalations and "
                                    "fatal errors unless the operator wants more"),
             "tests/test_budget.py:TestBudgetCheck."
             "test_the_budgets_issues_by_assignee_and_title_whatever_the_type"],
    "R393": ["tests/test_loop.py:TestNotify.test_a_key_resends_only_through_the_commands_that_failed",
             "tests/test_loop.py:TestNotify.test_commands_get_the_callers_environment_not_loop_env",
             "tests/test_loop.py:TestNotify.test_an_agents_commands_get_its_environment",
             "tests/test_loop.py:TestNotify.test_failed_send_is_retried"],
}

PENDING = set()
