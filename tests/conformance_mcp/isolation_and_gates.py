"""Conformance map (docs/requirements-mcp.md): Isolation and Gates. See tests/conformance.py."""
SECTION = "Isolation and Gates"

I = "tests/test_isolated.py:IsolatedTest."
NA = "tests/test_no_agent.py:"

MAP = {
    "M101": [I + "test_loop_variables_unset_others_pass_through",
             I + "test_tmpdir_fresh_and_removed", I + "test_tmpdir_removed_on_failure"],
    "M102": [I + "test_path_stripped_own_bin_kept",
             I + "test_central_bin_with_trailing_slash_stripped",
             I + "test_live_tools_not_found"],
    "M103": [I + "test_refuses_when_loop_variable_still_visible",
             I + "test_refuses_when_environment_cannot_be_checked"],
    # No real harness. The Python versions are CI's (make test-all, which includes make
    # test, on 3.9 and the newest: .github/workflows/test.yml) and the gates'.
    "M105": [NA + "TestTestConfig.test_every_agent_command_is_the_failing_one",
             NA + "TestNoHarness.test_dispatcher_launches_the_failing_command",
             NA + "TestNoHarness.test_kickoff_runs_the_failing_operator_command"],
    "M106": ["tests/test_mcp_read.py:TestReadTools.test_every_read_tool_conforms_on_every_fixture",
             "tests/test_mcp_write.py:TestArgv.test_each_tool_runs_its_command",
             "tests/test_mcp_write.py:TestIdentity.test_loop_session_passed_through",
             "tests/test_mcp_write.py:TestResults.test_exit_codes",
             "tests/test_mcp_write.py:TestResults.test_time_out_kills_the_command_and_what_it_started",
             "tests/test_mcp_write.py:TestIdentity.test_read_only_command",
             "tests/test_loopdata.py:TestDataRules.test_usage_incremental",
             "tests/test_loopdata.py:TestReadOnly.test_never_opens_writable",
             "tests/test_mcp_read.py:TestPayloadBudget.test_defaults_under_16k_on_every_fixture",
             I + "test_loop_variables_unset_others_pass_through"],
    "M107": "tests/test_mcp_read.py:TestSdkConformance.test_sdk_client_on_every_fixture",
    "M108": "tests/test_mcp.py:TestCommand.test_runtime_imports_only_the_standard_library",
}
# M104: the gates are the loop's config.env (WORKER_GATES, VALIDATION_GATES), outside
#   this repo; nothing here can test them.
PENDING = {"M104"}
