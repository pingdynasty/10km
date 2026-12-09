"""Conformance map: Schedules. See tests/conformance.py."""
SECTION = "Schedules"

T = "tests/test_schedules.py:"
MSM = T + "TestMsmSchedules."
ORDER = T + "TestDispatchOrder."
SCRIPT = T + "TestScriptRuns."
OFF_PHASE = ("tests/test_scenarios_more.py:TestOffPhaseCurator."
             "test_done_auditor_and_operator_work_is_curated_outside_the_curate_phase")

MAP = {
    "R414": [MSM + "test_create_get_list_update_remove", MSM + "test_agents_use_them_as_the_operator_does"],
    "R415": MSM + "test_names",
    "R416": [T + "TestCron.test_fields_lists_ranges_steps_and_macros",
             T + "TestCron.test_strictly_after_and_in_the_timezone",
             T + "TestCron.test_a_late_run_in_the_repeated_hour_doesnt_fire_again",
             T + "TestCron.test_vixie_day_fields", T + "TestCron.test_bad_times_and_zones",
             MSM + "test_fields_checked", MSM + "test_due_at_from_times_on_create_and_on_change"],
    "R417": [ORDER + "test_a_prompt_run_and_its_state", ORDER + "test_a_due_run_goes_first_and_one_per_pass"],
    "R418": [T + "TestCron.test_cycles_have_no_clock_time", ORDER + "test_cycles", OFF_PHASE],
    "R419": MSM + "test_fields_checked",
    "R420": [ORDER + "test_a_due_run_goes_first_and_one_per_pass",
             ORDER + "test_after_a_run_without_a_report_it_goes_last",
             ORDER + "test_not_due_disabled_open_or_a_prompt_while_stopped",
             ORDER + "test_one_that_cant_start_doesnt_hold_up_the_others",
             ORDER + "test_launch_backoff_is_per_schedule",
             ORDER + "test_a_schedules_notices_are_its_own",
             "tests/test_requirements_auditor.py:TestAuditorLaunch."
             "test_no_auditor_until_the_previous_audit_is_curated"],
    "R421": [MSM + "test_session_create_for_a_schedule", MSM + "test_agents_use_them_as_the_operator_does",
             "tests/test_msm.py:MsmTest.test_auditor_naming_and_report"],
    "R422": [ORDER + "test_a_prompt_run_and_its_state",
             "tests/test_requirements_auditor.py:TestAuditorLaunch."
             "test_auditor_is_launched_with_its_session_name_and_prompt"],
    "R423": [ORDER + "test_not_due_disabled_open_or_a_prompt_while_stopped",
             MSM + "test_session_create_for_a_schedule",
             SCRIPT + "test_runs_while_the_loop_is_stopped_and_holds_no_agents_place"],
    "R424": [MSM + "test_due_and_the_auditor_stays",
             "tests/test_requirements_msm.py:TestInit.test_init_sets_counters_phase_curate_and_stopped"],
    "R425": [MSM + "test_due_and_the_auditor_stays",
             T + "TestScheduleRun.test_10km_schedule_run_makes_it_due_and_wakes_run_loop",
             T + "TestScheduleRun.test_unknown_or_disabled",
             T + "TestScheduleRun.test_sigusr1_ends_run_loops_wait"],
    "R426": [SCRIPT + "test_exit_0_is_done_and_the_output_is_the_report",
             SCRIPT + "test_a_failing_script_is_expired_with_its_output",
             SCRIPT + "test_its_time_out_stops_it", SCRIPT + "test_a_silent_script_still_has_a_report",
             SCRIPT + "test_a_script_that_cant_start_waits_for_its_next_time"],
    "R427": [SCRIPT + "test_exit_0_is_done_and_the_output_is_the_report",
             SCRIPT + "test_what_it_leaves_running_doesnt_keep_it_open",
             SCRIPT + "test_runs_while_the_loop_is_stopped_and_holds_no_agents_place"],
    "R428": ["tests/test_msm.py:MsmTest.test_auditor_naming_and_report",
             SCRIPT + "test_exit_0_is_done_and_the_output_is_the_report",
             ("prompts/auditor.md", "Put your report on your session")],
    "R429": [MSM + "test_agents_use_them_as_the_operator_does",
             ("prompts/common.md", "is assigned no issues: it raises backlog items for the Planner")],
    "R430": [ORDER + "test_the_schedules_time_out", SCRIPT + "test_its_time_out_stops_it"],
    "R434": [ORDER + "test_a_prompt_waits_for_its_file_without_failing",
             ("prompts/session.md", "A prompt run starts only once its file is merged")],
    "R431": [T + "TestReports.test_status_and_the_read_tools",
             "tests/test_status_json.py:TestCollect.test_golden_json",
             "tests/test_requirements_loop.py:TestStatus.test_report_times_are_local_and_elapsed"],
}

PENDING = set()
