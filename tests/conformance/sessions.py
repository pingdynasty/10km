"""Conformance map: Sessions. See tests/conformance.py."""
SECTION = "Sessions"

S = "tests/test_scripts.py:TestSessionScript."
D = "tests/test_scripts.py:TestDispatchScript."
RD = "tests/test_requirements_dispatch.py:"
H = "tests/test_session_history.py:"
CREATES = S + "test_creates_record_directory_branch_and_worktree_per_repo"
NAMES = S + "test_names_follow_role_cycle_and_counters"
DONE = "Finish with `msm session done <session>`"
TWO_REPOS = ("tests/test_scenarios_more.py:TestTwoProjectRepos."
             "test_worker_commits_in_both_repos_are_merged")

MAP = {
    "R114": [CREATES, D + "test_launches_agent_with_prompt_handle_and_environment"],
    "R115": CREATES,
    "R116": CREATES,
    "R117": [CREATES, TWO_REPOS],
    "R118": [CREATES, TWO_REPOS],
    # Agents set their own session done as their last step.
    "R119": [("prompts/worker.md", DONE), ("prompts/planner.md", "&& msm session done <session>`"),
             ("prompts/auditor.md", DONE),
             ("prompts/curator.md", "`msm session done $LOOP_SESSION`")],
    "R120": RD + "TestSessionScriptRules.test_done_or_expired_sessions_are_inactive",
    "R121": [D + "test_time_out_sends_sigterm_first_and_relaunches_the_role",
             "tests/test_loop.py:TestDispatch.test_times_out_and_kills_agent"],
    "R122": [NAMES, CREATES,
             RD + "TestDispatchRules.test_curate_phase_launches_a_curator_without_waiting"],
    "R123": [NAMES, "tests/test_scenarios.py:TestStopAndResume."
             "test_stop_mid_cycle_then_resume_continues_the_same_cycle"],
    "R124": ["tests/test_msm.py:MsmTest.test_auditor_naming_and_report",
             "tests/test_schedules.py:TestMsmSchedules.test_agents_use_them_as_the_operator_does"],
    "R125": [CREATES, TWO_REPOS],
    "R126": [NAMES, CREATES],
    "R127": RD + "TestSessionScriptRules.test_operator_sessions_are_interactive_or_one_shot",
    "R128": [RD + "TestSessionScriptRules.test_creation_waits_for_the_session_lock",
             NAMES],
    "R129": S + "test_precondition_failures_exit_with_msm_code_and_leave_nothing",
    "R130": [CREATES, "tests/test_curate.py:TestGitCalls."
             "test_a_pass_reads_each_repos_setup_once_for_all_its_launches"],
    "R131": [S + "test_branch_name_taken_is_eagain_and_rolls_back_other_repos",
             S + "test_git_failure_is_egit_and_rolls_back",
             "tests/test_loop.py:TestSessions.test_git_failure_rolls_back"],
    "R132": CREATES,
    "R133": S + "test_precondition_failures_exit_with_msm_code_and_leave_nothing",
    "R134": S + "test_branch_name_taken_is_eagain_and_rolls_back_other_repos",
    "R135": S + "test_git_failure_is_egit_and_rolls_back",
    # Closing (closed sessions as the loop's history).
    "R344": [H + "TestClosing.test_closing_keeps_the_record_with_its_costs",
             "tests/test_curate_scripts.py:TestCleanup.test_rerun_after_a_crash_mid_cleanup_finishes",
             "tests/test_loop.py:TestDispatch.test_failed_prompt_write_closes_the_session"],
    "R345": [H + "TestClosing.test_an_active_session_is_expired_and_its_task_returned",
             "tests/test_terminal.py:TestTerminalTools.test_closing_a_done_session_stops_its_agent",
             "tests/test_loop.py:TestSessions.test_a_bad_handle_never_stops_the_closing",
             "tests/test_opsessions.py:TestCancel.test_removes_the_session_keeps_its_branches"],
    "R346": [H + "TestClosing.test_closing_records_a_missing_usage_line",
             H + "TestClosing.test_closing_keeps_the_record_with_its_costs"],
    "R347": [H + "TestClosing.test_closing_keeps_the_record_with_its_costs",
             H + "TestClosing.test_costs_are_null_without_figures"],
    "R348": H + "TestAgentLog.test_off_by_default_and_kept_when_on",
    "R349": [H + "TestClosing.test_closing_keeps_the_record_with_its_costs",
             H + "TestClosing.test_protected_branches_stay"],
    "R350": H + "TestClosing.test_closing_keeps_the_record_with_its_costs",
    "R351": [H + "TestClosedSessionsAreHistory.test_list_includes_closed_without_the_log_and_filters_open",
             H + "TestRemove.test_only_the_operator_removes_and_only_closed_sessions"],
    "R352": [H + "TestClosing.test_closing_twice_changes_nothing",
             H + "TestClosing.test_a_rerun_after_a_crash_finishes_and_keeps_the_log"],
    "R353": [H + "TestClosing.test_ended_at_is_null_while_active",
             "tests/test_requirements_msm.py:TestLoopRecord.test_status_changes_set_updated_at_and_ended_at",
             H + "TestCancel.test_a_done_session_cancelled_ends_when_cancelled",
             "tests/test_loop.py:TestDispatch.test_times_out_and_kills_agent"],
    "R354": [H + "TestAgentLog.test_off_by_default_and_kept_when_on",
             H + "TestAgentLog.test_a_long_log_keeps_its_end_after_a_marker",
             H + "TestAgentLog.test_the_default_cap_is_16_kb",
             H + "TestAgentLog.test_no_log_doesnt_stop_the_closing"],
    "R367": [H + "TestAgentLog.test_a_kiro_log_keeps_only_its_closing_summary",
             H + "TestAgentLog.test_a_long_kiro_summary_is_cut_to_fit",
             H + "TestAgentLog.test_a_failed_kiro_run_keeps_its_text_lines_too",
             H + "TestAgentLog.test_a_failed_kiro_runs_text_lines_are_cut_to_fit",
             H + "TestAgentLog.test_a_kiro_log_without_its_summary_keeps_its_end",
             "tests/test_loopdata.py:TestSessionSearch.test_a_closed_kiro_sessions_kept_summary"],
    "R368": ["tests/test_usage.py:UsageTest.test_parse_kiro_acp_run_counts_turns",
             "tests/test_usage.py:UsageTest.test_parse_kiro_turns_without_turn_end",
             "tests/test_usage.py:UsageTest.test_parse_kiro_v3_log",
             "tests/test_loopdata.py:TestDataRules.test_kiro_acp_log_shows_only_its_summary"],
    "R355": [H + "TestCancel.test_cancel_closes_as_cancelled_and_only_operator_sessions",
             "tests/test_opsessions.py:TestExitCode.test_cancelled_session"],
    "R356": H + "TestRemove.test_only_the_operator_removes_and_only_closed_sessions",
    "R357": [H + "TestClosedSessionsAreHistory.test_list_includes_closed_without_the_log_and_filters_open",
             H + "TestClosedSessionsAreHistory.test_closed_sessions_are_neither_active_nor_inactive",
             H + "TestClosedSessionsAreHistory.test_a_closed_auditor_doesnt_block_the_next",
             "tests/test_curate_scripts.py:TestPrepare.test_removes_old_curators_and_closed_cycle_sessions"],
    "R358": ["tests/test_metrics.py:TestCollect.test_sessions_outcomes_commits_and_usage",
             "tests/test_metrics.py:TestCollect.test_removed_curator_gets_exact_times_from_the_log"],
    "R360": [H + "TestKind.test_kind_is_set_at_create_for_operator_sessions_only",
             "tests/test_opsessions.py:TestDetach.test_returns_at_once_with_handle_log_and_usage",
             "tests/test_terminal.py:TestStartTerminal.test_starts_detached_on_a_terminal",
             "tests/test_loopdata.py:TestSessionOutcome.test_cancelled_without_a_usage_line"],
    "R359": ["tests/test_loop.py:TestOlderDatabase.test_an_older_database_is_refused",
             "tests/test_loopdata.py:TestSessionSearch.test_an_older_database_is_refused"],
}

PENDING = set()
