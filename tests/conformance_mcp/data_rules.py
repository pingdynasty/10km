"""Conformance map (docs/requirements-mcp.md): Data Rules. See tests/conformance.py."""
SECTION = "Data Rules"

D = "tests/test_loopdata.py:TestDataRules."
G = "tests/test_loopdata.py:TestGolden."

MAP = {
    "M68": [D + "test_usage_incremental", D + "test_usage_offset_in_loop"],
    "M69": D + "test_credits_apart_from_dollars",
    "M70": D + "test_harness_unknown",
    "M71": D + "test_sessions_from_usage",
    "M72": [D + "test_alive_unknown_without_folder",
            "tests/test_terminal.py:TestTerminalTools.test_a_done_session_s_agent_is_alive_until_it_exits"],
    "M73": [D + "test_imported_cycles", G + "test_to_mtv01_checks_imported", G + "test_every_golden_file"],
    "M74": D + "test_local_days_utc_hours",
    "M75": [D + "test_agent_log_formats", D + "test_kiro_fixture_logs",
            D + "test_kiro_acp_log_shows_only_its_summary"],
    "M76": D + "test_never_run_loop",
}
PENDING = set()
