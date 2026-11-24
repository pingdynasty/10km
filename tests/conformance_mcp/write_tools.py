"""Conformance map (docs/requirements-mcp.md): Write Tools. See tests/conformance.py."""
SECTION = "Write Tools"

W = "tests/test_mcp_write.py"
ARGV = f"{W}:TestArgv.test_each_tool_runs_its_command"

MAP = {
    "M58": ARGV,
    "M59": ARGV,
    "M60": f"{W}:TestOperator.test_operator_and_client_appended",
    "M61": [ARGV, f"{W}:TestArgv.test_create_backlog_defaults"],
    "M62": f"{W}:TestResults.test_empty_arguments_run_nothing",
    "M63": [ARGV, f"{W}:TestArgv.test_reason_never_becomes_the_now_option"],
    "M64": f"{W}:TestStart.test_start_is_detached_and_returns_once_started",
    "M65": [f"{W}:TestStart.test_no_start_in_a_container",
            f"{W}:TestStart.test_image_marks_the_container"],
    "M67": f"{W}:TestDescriptions.test_say_what_runs_and_what_cant_be_undone",
}
# M66: sessions.done is tested (TestArgv.test_each_tool_runs_its_command); the
# operator-session write tools it also lists: start_one_shot, stop_agent and cancel
# there too (M83, M89); the interactive ones come with PH6.
PENDING = {"M66"}
