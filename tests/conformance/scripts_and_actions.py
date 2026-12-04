"""Conformance map: Scripts and Actions. See tests/conformance.py."""
SECTION = "Scripts and Actions"

S = "tests/test_scripts.py:"
L = "tests/test_loop.py:"
RL = "tests/test_requirements_loop.py:"
J = "tests/test_status_json.py:"

MAP = {
    "R5": ("prompts/kickoff.md", "You set up a new loop with the operator, once, before it starts."),
    "R6": [S + "TestDispatchScript.test_launches_agent_with_prompt_handle_and_environment",
           L + "TestDispatch.test_launches_curator_with_handle_and_prompt",
           S + "TestDispatchScript.test_workers_up_to_max_then_as_slots_free",
           "tests/test_requirements_auditor.py:TestAuditorLaunch."
           "test_auditor_is_launched_with_its_session_name_and_prompt"],
    "R7": S + "TestSessionScript.test_creates_record_directory_branch_and_worktree_per_repo",
    "R8": L + "TestNotify.test_default_appends_to_notifications_file",
    "R9": [("prompts/common.md", "Issues are escalations (`type: escalation`, a request for help or a decision)"),
           "tests/test_msm.py:MsmTest.test_issues"],
    "R10": [RL + "TestStatus.test_report_shows_loop_cycle_sessions_and_issues",
            RL + "TestStatus.test_report_times_are_local_and_elapsed",
            RL + "TestStatus.test_empty_cycles_plural",
            "tests/test_timefmt.py:TestFormat.test_clock_today_other_day_other_year",
            "tests/test_timefmt.py:TestFormat.test_elapsed",
            "tests/test_timefmt.py:TestParse.test_iso_utc_and_git_offset_are_the_same_instant",
            RL + "TestStatus.test_report_shows_loop_cycle_sessions_and_issues"],
    "R394": [J + "TestCollect.test_golden_json", J + "TestCollect.test_command_prints_the_same_data",
             J + "TestCollect.test_reads_without_a_write_lock", J + "TestCollect.test_operator_escalations_and_answers",
             J + "TestCollect.test_reading_never_masks_the_error_that_ended_it", J + "TestCut.test_free_text_is_cut_with_dots",
             J + "TestCollect.test_long_non_ascii_text_is_cut_and_its_size_reasonable",
             J + "TestText.test_golden_conforms_to_the_mcp_schema",
             "tests/test_timefmt.py:TestFormat.test_iso_and_seconds",
             "tests/test_loopdata.py:TestStatusReport.test_real_10km_status_json"],
    "R399": J + "TestCollect.test_without_a_database",
}

PENDING = set()
