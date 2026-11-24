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
    # No real harness; the Python versions are the gates' (Python 3.9 in VALIDATION_GATES).
    "M105": [NA + "TestTestConfig.test_every_agent_command_is_the_failing_one",
             NA + "TestNoHarness.test_dispatcher_launches_the_failing_command",
             NA + "TestNoHarness.test_kickoff_runs_the_failing_operator_command"],
    "M107": "tests/test_mcp_read.py:TestSdkConformance.test_sdk_client_on_every_fixture",
}
# M104: the gates are the loop's config.env (WORKER_GATES, VALIDATION_GATES), outside
#   this repo; nothing here can test them.
# M106: all but the write-tool part is built: protocol test
#   (test_mcp_read.py:TestReadTools.test_every_read_tool_conforms_on_every_fixture),
#   data rules (test_loopdata.py:TestDataRules), never writable
#   (test_loopdata.py:TestReadOnly.test_never_opens_writable), payload budget
#   (test_mcp_read.py:TestPayloadBudget), isolation (test_isolated.py). Map it when the
#   write tools' stub-msm tests land.
# M108: test_mcp.py:TestCommand.test_runtime_imports_only_the_standard_library.
PENDING = {"M104", "M106", "M108"}
