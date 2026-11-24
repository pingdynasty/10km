"""Conformance map (docs/requirements-mcp.md): Operator Sessions, including its
`###` subsections (Shared, One-shot, Interactive). See tests/conformance.py."""
SECTION = "Operator Sessions"

O = "tests/test_opsessions.py:"
W = "tests/test_mcp_write.py:"
D = "tests/test_loopdata.py:"
T = D + "TestSessionWorktrees."
C = D + "TestOperatorCommits."
DETACH = O + "TestDetach.test_returns_at_once_with_handle_log_and_usage"
ARGV = W + "TestArgv.test_each_tool_runs_its_command"

MAP = {
    "M77": [DETACH, O + "TestDetach.test_agent_environment_and_directory",
            O + "TestStop.test_stops_the_agent_and_the_session_stays_active",
            "tests/test_usage.py:UsageTest.test_records_operator_agents_with_their_kind"],
    "M78": O + "TestDispatcherLeavesItAlone.test_never_timed_out_stopped_or_counted",
    "M80": [O + "TestStop.test_stops_the_agent_and_the_session_stays_active",
            O + "TestStop.test_refuses_other_sessions", O + "TestStop.test_a_session_without_an_agent"],
    "M81": [O + "TestCancel.test_removes_the_session_keeps_its_branches",
            O + "TestCancel.test_a_done_session_is_not_cancelled_under_a_curator",
            O + "TestCancel.test_a_session_without_an_agent"],
    "M82": [O + "TestCancel.test_removes_the_session_keeps_its_branches",
            O + "TestCancel.test_a_done_session_is_not_cancelled_under_a_curator"],
    "M83": [ARGV, W + "TestDescriptions.test_say_what_runs_and_what_cant_be_undone"],
    "M84": [T + "test_commits_files_and_moved_main", T + "test_any_session_with_worktrees",
            T + "test_limits", T + "test_unknown_session_or_missing_worktree_is_an_error",
            T + "test_reads_only", T + "test_defaults_under_16k",
            "tests/test_mcp_read.py:TestReadTools.test_session_worktrees_and_commits_through_the_server",
            "tests/test_mcp_read.py:TestReadTools.test_every_read_tool_conforms_on_every_fixture"],
    "M85": [O + "TestKind.test_kind_only_for_operator_sessions",
            C + "test_removed_operator_session_has_its_trailer_commits",
            C + "test_known_only_from_trailers", C + "test_no_commits_while_in_loop_db_or_for_other_roles"],
    "M86": [DETACH, O + "TestDetach.test_agent_environment_and_directory",
            O + "TestDetach.test_without_an_operator_agent_creates_nothing"],
    "M87": O + "TestDetach.test_without_a_message_fails_and_creates_nothing",
    "M88": DETACH,
    "M89": [ARGV, W + "TestResults.test_empty_arguments_run_nothing"],
}
# M79: OPERATOR_AGENT's permission flags are host.env's (kickoff), not yet checked.
# M90-M100: task B (interactive sessions).
PENDING = {"M79"} | {f"M{n}" for n in range(90, 101)}
