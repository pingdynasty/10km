"""Conformance map (docs/requirements-mcp.md): Identity and Permissions. See
tests/conformance.py."""
SECTION = "Identity and Permissions"

W = "tests/test_mcp_write.py"
D = "tests/test_loopdata.py"

MAP = {
    "M28": [f"{W}:TestIdentity.test_loop_session_absent_for_the_operator",
            f"{W}:TestIdentity.test_server_environment_by_default"],
    "M29": f"{W}:TestIdentity.test_loop_session_absent_for_the_operator",
    "M30": [f"{W}:TestIdentity.test_loop_session_passed_through",
            f"{W}:TestStart.test_start_and_dispatch_are_refused_in_a_session",
            f"{W}:TestIdentity.test_msm_rules_apply_not_the_servers"],
    "M31": [f"{W}:TestIdentity.test_read_only_hides_the_write_tools",
            f"{W}:TestIdentity.test_read_only_command"],
    "M32": [f"{W}:TestArgv.test_each_tool_runs_its_command",
            f"{W}:TestArgv.test_commands_from_this_10kms_own_bin",
            f"{W}:TestResults.test_never_touches_the_database"],
    "M33": [f"{W}:TestResults.test_time_out_kills_the_command_and_what_it_started",
            f"{W}:TestResults.test_default_time_out_is_120_s"],
    "M34": [f"{W}:TestResults.test_exit_codes",
            f"{W}:TestIdentity.test_msm_rules_apply_not_the_servers"],
    "M35": [f"{D}:TestReadOnly.test_never_opens_writable",
            f"{D}:TestReadOnly.test_writes_refused"],
    "M36": f"{D}:TestReadOnly.test_shm_error_names_the_file",
}
PENDING = set()
