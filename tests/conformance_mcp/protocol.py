"""Conformance map (docs/requirements-mcp.md): Protocol. See tests/conformance.py."""
SECTION = "Protocol"

P = "tests/test_mcp.py:TestProtocol."
CMD = "tests/test_mcp.py:TestCommand."
CON = "tests/test_mcp.py:TestConcurrency."
RES = "tests/test_mcp.py:TestToolResults."
CH = "tests/test_mcp.py:TestChanges."
R = "tests/test_mcp_read.py:TestReadTools."

MAP = {
    "M7": [P + "test_discover", P + "test_other_protocol_version"],
    "M8": [P + "test_malformed_lines_get_errors_and_the_server_carries_on",
           CMD + "test_stdout_carries_only_mcp_messages_and_stdin_close_exits"],
    "M9": [P + "test_discover", P + "test_unknown_methods_and_the_old_handshake",
           P + "test_requests_carry_no_state"],
    "M10": P + "test_required_meta",
    "M11": P + "test_other_protocol_version",
    "M12": [P + "test_discover", R + "test_every_read_tool_conforms_on_every_fixture"],
    "M13": P + "test_unknown_methods_and_the_old_handshake",
    "M14": [P + "test_discover", RES + "test_instructions_are_one_line",
            R + "test_discover_and_list_on_every_fixture"],
    "M15": [P + "test_tools_list_is_fixed_and_schemas_stay_in_the_subset",
            P + "test_requests_carry_no_state", CON + "test_tools_list_keeps_registry_order",
            R + "test_discover_and_list_on_every_fixture",
            R + "test_read_only_lists_the_same_read_tools"],
    "M16": [P + "test_tools_list_is_fixed_and_schemas_stay_in_the_subset",
            P + "test_every_tool_without_required_arguments_conforms_to_its_output_schema",
            R + "test_every_read_tool_conforms_on_every_fixture"],
    "M17": [P + "test_tools_list_is_fixed_and_schemas_stay_in_the_subset",
            "tests/test_loopdata.py:TestToolDefinitions.test_schemas_use_allowed_keywords_only"],
    "M18": P + "test_bad_tool_calls_are_invalid_params",
    "M19": [P + "test_arguments_failing_the_input_schema_are_tool_errors",
            RES + "test_arguments_are_checked_against_the_input_schema",
            R + "test_bad_arguments_are_tool_errors_naming_them"],
    "M20": [RES + "test_tool_errors_and_failures_are_is_error_results",
            "tests/test_loopdata.py:TestDataRules.test_bad_database"],
    "M21": [P + "test_notifications_get_no_reply", CON + "test_cancelled_requests_get_nothing_more"],
    "M22": P + "test_unknown_methods_and_the_old_handshake",
    # The loop.changes token; terminal offsets come with interactive sessions (M97).
    "M23": [CH + "test_token_and_changed", P + "test_requests_carry_no_state"],
    "M24": P + "test_malformed_lines_get_errors_and_the_server_carries_on",
}
PENDING = set()
