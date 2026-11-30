"""Conformance map (docs/requirements-mcp.md): Command. See tests/conformance.py."""
SECTION = "Command"

C = "tests/test_mcp.py:TestCommand."

MAP = {
    "M1": [C + "test_stdout_carries_only_mcp_messages_and_stdin_close_exits",
           C + "test_bad_option_exits_before_any_output"],
    "M2": [C + "test_stdout_carries_only_mcp_messages_and_stdin_close_exits",
           C + "test_bad_option_exits_before_any_output"],
    "M3": [C + "test_stdout_carries_only_mcp_messages_and_stdin_close_exits",
           C + "test_finishes_calls_already_read_when_stdin_closes"],
    "M4": C + "test_finds_its_root_and_reads_its_settings_itself",
    "M5": C + "test_finds_its_root_and_reads_its_settings_itself",
    "M6": C + "test_unknown_command_names_itself_on_stderr_only",
}
PENDING = set()
