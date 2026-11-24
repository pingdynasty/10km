"""Conformance map (docs/requirements-mcp.md): Read Tools. See tests/conformance.py."""
SECTION = "Read Tools"

D = "tests/test_loopdata.py:"
GOLDEN = D + "TestGolden.test_every_golden_file"
R = "tests/test_mcp_read.py:TestReadTools."
WIRE = R + "test_every_read_tool_conforms_on_every_fixture"
LIMITS = R + "test_limits_are_honoured_through_the_server"

MAP = {
    "M41": [GOLDEN, D + "TestGolden.test_golden_tools_cover_spec_reads", WIRE],
    "M42": [D + "TestToolDefinitions.test_defaults", LIMITS],
    "M112": [D + "TestToolDefinitions.test_caps", D + "TestSessionWorktrees.test_limits"],
    "M43": [GOLDEN, WIRE],
    "M44": [GOLDEN, WIRE],
    "M45": [GOLDEN, D + "TestToolDefinitions.test_defaults", LIMITS],
    "M46": [D + "TestToolDefinitions.test_unknown_ids", R + "test_unknown_ids_are_tool_errors"],
    "M47": [GOLDEN, LIMITS, WIRE],
    "M48": [GOLDEN, LIMITS],
    "M49": [GOLDEN, LIMITS],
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
    "M109": [D + "TestStatusReport.test_metrics_report", D + "TestStatusReport.test_real_10km_metrics",
             D + "TestStatusReport.test_timeout_kills_the_process_group",
             D + "TestPayloadBudget.test_defaults_under_16k", WIRE,
             R + "test_read_only_lists_the_same_read_tools"],
}
MAP["M50"] = [GOLDEN, D + "TestDataRules.test_sessions_from_usage",
              D + "TestOperatorCommits.test_removed_operator_session_has_its_trailer_commits",
              "tests/test_opsessions.py:TestKind.test_kind_only_for_operator_sessions"]
PENDING = set()
