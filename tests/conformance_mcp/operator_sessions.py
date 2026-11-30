"""Conformance map (docs/requirements-mcp.md): Operator Sessions, including its
`###` subsections (Shared, One-shot, Interactive). See tests/conformance.py."""
SECTION = "Operator Sessions"

O = "tests/test_opsessions.py:"
W = "tests/test_mcp_write.py:"
D = "tests/test_loopdata.py:"
T = D + "TestSessionWorktrees."
C = D + "TestOperatorCommits."
X = "tests/test_terminal.py:"
TH, TS, TR, TC, TT = (X + c + "." for c in ("TestHost", "TestStartTerminal", "TestRunTerminal",
                                            "TestStopAndCancel", "TestTerminalTools"))
DETACH = O + "TestDetach.test_returns_at_once_with_handle_log_and_usage"
ARGV = W + "TestArgv.test_each_tool_runs_its_command"

MAP = {
    "M77": [DETACH, O + "TestDetach.test_agent_environment_and_directory",
            O + "TestStop.test_stops_the_agent_and_the_session_stays_active",
            "tests/test_usage.py:UsageTest.test_records_operator_agents"],
    "M78": [O + "TestDispatcherLeavesItAlone.test_never_timed_out_stopped_or_counted",
            TC + "test_the_dispatcher_leaves_it_alone"],
    "M80": [O + "TestStop.test_stops_the_agent_and_the_session_stays_active",
            O + "TestStop.test_refuses_other_sessions", O + "TestStop.test_a_session_without_an_agent",
            TC + "test_stop_stops_the_agent_and_its_host"],
    "M81": [O + "TestCancel.test_removes_the_session_keeps_its_branches",
            O + "TestCancel.test_a_done_session_is_not_cancelled_under_a_curator",
            O + "TestCancel.test_a_session_without_an_agent", TC + "test_cancel_closes_the_session"],
    "M82": [O + "TestCancel.test_removes_the_session_keeps_its_branches",
            O + "TestCancel.test_a_done_session_is_not_cancelled_under_a_curator"],
    "M83": [ARGV, W + "TestDescriptions.test_say_what_runs_and_what_cant_be_undone"],
    "M84": [T + "test_commits_files_and_moved_main", T + "test_any_session_with_worktrees",
            T + "test_limits", T + "test_unknown_session_or_missing_worktree_is_an_error",
            T + "test_reads_only", T + "test_defaults_under_16k",
            "tests/test_mcp_read.py:TestReadTools.test_session_worktrees_and_commits_through_the_server",
            "tests/test_mcp_read.py:TestReadTools.test_every_read_tool_conforms_on_every_fixture"],
    "M85": [D + "TestSessionOutcome.test_cancelled_session",
            D + "TestSessionOutcome.test_cancelled_without_a_usage_line",
            C + "test_removed_operator_session_has_its_trailer_commits",
            C + "test_known_only_from_trailers", C + "test_no_commits_while_in_loop_db_or_for_other_roles"],
    "M86": [DETACH, O + "TestDetach.test_agent_environment_and_directory",
            O + "TestDetach.test_without_an_operator_agent_creates_nothing"],
    "M87": O + "TestDetach.test_without_a_message_fails_and_creates_nothing",
    "M88": DETACH,
    "M89": [ARGV, W + "TestResults.test_empty_arguments_run_nothing"],
    "M90": [TS + "test_starts_detached_on_a_terminal", TS + "test_default_size",
            TS + "test_bad_arguments_create_nothing"],
    "M91": [TH + "test_records_output_takes_input_and_resizes", TS + "test_starts_detached_on_a_terminal"],
    "M92": [TH + "test_records_output_takes_input_and_resizes", TT + "test_write_and_resize"],
    "M93": [TH + "test_records_the_exit_code_and_exits_with_the_agent",
            TH + "test_sigterm_stops_an_agent_that_ignores_it", TS + "test_starts_detached_on_a_terminal",
            TC + "test_stop_stops_the_agent_and_its_host"],
    "M94": [TR + "test_refused_while_alive_then_continues_the_log", TR + "test_refused_for_other_sessions",
            TC + "test_stop_stops_the_agent_and_its_host"],
    "M95": [TS + "test_plain_start_is_unchanged", O + "TestDetach.test_plain_start_works_as_before"],
    "M96": [ARGV, W + "TestResults.test_empty_arguments_run_nothing"],
    "M97": [TT + "test_read_from_an_offset_returns_exactly_the_bytes_after_it",
            TT + "test_a_done_session_s_agent_is_alive_until_it_exits",
            "tests/test_mcp_read.py:TestReadTools.test_every_read_tool_conforms_on_every_fixture"],
    "M98": [TT + "test_write_and_resize", TH + "test_records_the_exit_code_and_exits_with_the_agent"],
    "M99": [TT + "test_write_and_resize"],
    "M100": [TT + "test_absent_with_read_only", W + "TestIdentity.test_read_only_command"],
}
E = O + "TestExitCode."
SO = D + "TestSessionOutcome."
SERVER = "tests/test_mcp_read.py:TestReadTools.test_session_worktrees_and_commits_through_the_server"
MAP["M110"] = [E + "test_zero_and_non_zero", E + "test_stopped_agent", E + "test_cancelled_session",
               SO + "test_exit_code_of_operator_sessions", SO + "test_to_mtv01_drops_them",
               TR + "test_refused_while_alive_then_continues_the_log",
               TC + "test_stop_stops_the_agent_and_its_host", SERVER]
MAP["M111"] = [E + "test_cancelled_session", SO + "test_cancelled_session",
               SO + "test_cancelled_without_a_usage_line",
               SO + "test_to_mtv01_drops_them", TC + "test_cancel_closes_the_session", SERVER]
MAP["M97"] = MAP["M97"] + [SO + "test_terminal_read_defaults_under_16k"]
MAP["M79"] = O + "TestPresetPermissions.test_operator_agents_run_without_permission_checks"
PENDING = set()
