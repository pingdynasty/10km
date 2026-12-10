"""Conformance map (docs/requirements-mcp.md): Read Tools. See tests/conformance.py."""
SECTION = "Read Tools"

D = "tests/test_loopdata.py:"
GOLDEN = D + "TestGolden.test_every_golden_file"
R = "tests/test_mcp_read.py:TestReadTools."
WIRE = R + "test_every_read_tool_conforms_on_every_fixture"
LIMITS = R + "test_limits_are_honoured_through_the_server"

MAP = {
    "M41": [GOLDEN, D + "TestGolden.test_golden_tools_cover_spec_reads", WIRE,
            D + "TestIssueIds.test_ids_are_integers_in_and_out",
            D + "TestIssueIds.test_fixture_issues_are_numbered_by_creation"],
    "M42": [D + "TestToolDefinitions.test_defaults", LIMITS],
    "M112": [D + "TestToolDefinitions.test_caps", D + "TestSessionWorktrees.test_limits",
             D + "TestSessionSearch.test_paging"],
    "M43": [GOLDEN, WIRE],
    "M44": [GOLDEN, WIRE],
    "M45": [GOLDEN, D + "TestToolDefinitions.test_defaults", LIMITS],
    "M46": [D + "TestToolDefinitions.test_unknown_ids", R + "test_unknown_ids_are_tool_errors",
            D + "TestIssueIds.test_ids_are_integers_in_and_out"],
    "M47": [GOLDEN, LIMITS, WIRE, D + "TestIssueIds.test_type_is_any_label_matched_exactly"],
    "M48": [GOLDEN, LIMITS],
    "M115": ["tests/test_schedules.py:TestReports.test_status_and_the_read_tools",
             D + "TestToolDefinitions.test_unknown_ids", WIRE],
    "M115": ["tests/test_schedules.py:TestReports.test_status_and_the_read_tools", GOLDEN, WIRE],
    "M51": [GOLDEN, D + "TestToolDefinitions.test_defaults", D + "TestDataRules.test_agent_log_formats",
            LIMITS],
    "M52": [GOLDEN, D + "TestDataRules.test_timeline_range_and_limit", LIMITS],
    "M53": [GOLDEN, D + "TestDataRules.test_metrics_hour_default_last_7_days",
            D + "TestDataRules.test_local_days_utc_hours"],
    "M54": D + "TestReposAndDocs.test_docs_get",
    "M55": [D + "TestReposAndDocs.test_repos_status", D + "TestReposAndDocs.test_repos_cached"],
    "M56": [D + "TestStatusReport.test_runs_10km_status", D + "TestStatusReport.test_timeout",
            D + "TestStatusReport.test_real_10km_status",
            D + "TestStatusReport.test_timeout_kills_the_process_group"],
}
MAP["M50"] = [GOLDEN, D + "TestDataRules.test_sessions_from_usage",
              D + "TestOperatorCommits.test_removed_operator_session_has_its_trailer_commits",
              D + "TestSessionOutcome.test_cancelled_session",
              "tests/test_schedules.py:TestReports.test_status_and_the_read_tools"]
MAP["M113"] = ["tests/test_schedules.py:TestReports.test_status_and_the_read_tools",
               D + "TestSessionSearch.test_open_and_closed_newest_first_with_totals",
               D + "TestSessionSearch.test_usage_sums_per_row", D + "TestSessionSearch.test_non_finite_usage_is_skipped",
               D + "TestSessionSearch.test_a_default_page_of_many_sessions_is_under_16k",
               D + "TestSessionSearch.test_filters", D + "TestSessionSearch.test_paging",
               "tests/test_mcp_read.py:TestReadTools.test_every_read_tool_conforms_on_every_fixture"]
MAP["M43"] = MAP["M43"] + [D + "TestSessionSearch.test_open_sessions_only_in_loop_live",
                          D + "TestIssueIds.test_ids_are_integers_in_and_out"]
MAP["M51"] = MAP["M51"] + [D + "TestSessionSearch.test_a_closed_sessions_kept_log",
                          D + "TestDataRules.test_kiro_acp_log_shows_only_its_summary",
                          D + "TestSessionSearch.test_a_closed_kiro_sessions_kept_summary"]
MAP["M114"] = [D + "TestStatusReport.test_status_get_runs_10km_status_json",
               D + "TestStatusReport.test_status_get_errors", D + "TestStatusReport.test_status_get_output_truncated",
               "tests/test_status_json.py:TestCollect.test_long_non_ascii_text_is_cut_and_its_size_reasonable", D + "TestStatusReport.test_real_10km_status_json",
               D + "TestDataRules.test_never_run_loop",
               WIRE, "tests/test_status_json.py:TestText.test_golden_conforms_to_the_mcp_schema"]
MAP["M118"] = ["tests/test_requirements_dispatch.py:TestLaunchBackoff.test_backoff_state_for_clients",
               D + "TestGolden.test_every_golden_file", WIRE]
MAP["M120"] = [D + "TestGatesAndHost.test_failed_runs_newest_first_with_their_log_tails",
               D + "TestGatesAndHost.test_log_tails_are_plain_text_within_tail_bytes",
               D + "TestGatesAndHost.test_a_bad_log_path_is_no_tool_error",
               D + "TestGatesAndHost.test_line_ends_and_a_cut_window",
               D + "TestGatesAndHost.test_the_largest_call_works",
               D + "TestGatesAndHost.test_within_the_payload_budget", WIRE]
MAP["M121"] = [D + "TestGatesAndHost.test_host_stats", D + "TestGatesAndHost.test_host_cpu_times",
               D + "TestGatesAndHost.test_host_memory", WIRE]
MAP["M112"] = MAP["M112"] + [D + "TestGatesAndHost.test_within_the_payload_budget"]
PENDING = set()
