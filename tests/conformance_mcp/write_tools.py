"""Conformance map (docs/requirements-mcp.md): Write Tools. See tests/conformance.py."""
SECTION = "Write Tools"

W = "tests/test_mcp_write.py"
ARGV = f"{W}:TestArgv.test_each_tool_runs_its_command"

MAP = {
    "M58": [ARGV, f"{W}:TestResults.test_empty_arguments_run_nothing"],
    "M59": [ARGV, f"{W}:TestResults.test_empty_arguments_run_nothing"],
    "M60": f"{W}:TestOperator.test_operator_and_client_appended",
    "M61": [ARGV, f"{W}:TestArgv.test_create_issue_defaults",
            f"{W}:TestRealMsm.test_create_returns_the_issue"],
    "M117": [ARGV, f"{W}:TestResults.test_empty_arguments_run_nothing",
             f"{W}:TestRealMsm.test_operator_and_agents_change_severity",
             f"{W}:TestRealMsm.test_assignee_and_urgent_if"],
    "M62": f"{W}:TestResults.test_empty_arguments_run_nothing",
    "M63": [ARGV, f"{W}:TestArgv.test_reason_never_becomes_the_now_option",
            f"{W}:TestStart.test_start_and_dispatch_are_refused_in_a_session"],
    "M64": [f"{W}:TestStart.test_start_is_detached_and_returns_once_started",
            f"{W}:TestStart.test_start_and_dispatch_are_refused_in_a_session"],
    "M65": [f"{W}:TestStart.test_no_start_in_a_container",
            f"{W}:TestStart.test_image_marks_the_container"],
    "M66": [ARGV, f"{W}:TestIdentity.test_read_only_command"],
    "M119": [ARGV, f"{W}:TestResults.test_empty_arguments_run_nothing",
             f"{W}:TestBudgetSet.test_sets_the_budget_with_10km_config"],
    "M116": [f"{W}:TestArgv.test_schedule_tools_run_msm_and_10km",
             f"{W}:TestIdentity.test_read_only_command"],
    "M67": f"{W}:TestDescriptions.test_say_what_runs_and_what_cant_be_undone",
}
PENDING = set()
