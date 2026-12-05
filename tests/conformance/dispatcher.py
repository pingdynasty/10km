"""Conformance map: Dispatcher (with Session Time-out and Resume). See tests/conformance.py."""
SECTION = "Dispatcher"

D = "tests/test_scripts.py:TestDispatchScript."
L = "tests/test_loop.py:TestDispatch."
A = "tests/test_loop.py:TestAuditorDue."
RD = "tests/test_requirements_dispatch.py:"
SC = "tests/test_scenarios.py:"
RM = "tests/test_requirements_msm.py:"
LAUNCHES = D + "test_launches_agent_with_prompt_handle_and_environment"
TIME_OUT = D + "test_time_out_sends_sigterm_first_and_relaunches_the_role"
STOP_RESUME = SC + "TestStopAndResume.test_stop_mid_cycle_then_resume_continues_the_same_cycle"
DEAD_PLANNER = SC + "TestExpiry.test_dead_planner_is_relaunched_until_it_succeeds"
CURATOR_CRASH = RD + "TestCuratorCrash.test_a_pass_cut_short_is_redone_by_the_next_curator"
SM = "tests/test_scenarios_more.py:"
NO_WORK = SM + "TestPlannerStop.test_a_planner_with_no_work_stops_the_loop"
OFF_PHASE = SM + "TestOffPhaseCurator.test_done_auditor_and_operator_work_is_curated_outside_the_curate_phase"

LC = RD + "TestLoopControl."
BC = "tests/test_budget.py:TestBudgetCheck."

MAP = {
    # Budget
    "R375": [BC + "test_below_the_budget_the_loop_runs_on",
             BC + "test_at_the_budget_stop_escalate_and_notify_once",
             BC + "test_exactly_at_the_budget_is_reached",
             BC + "test_a_stopped_loop_keeps_its_reason_and_is_escalated",
             BC + "test_only_the_dispatchers_escalations_count",
             BC + "test_the_budgets_issues_by_assignee_and_title_whatever_the_type",
             BC + "test_resolving_before_raising_brings_a_new_escalation",
             "tests/test_budget.py:TestCheckFailure.test_a_failed_check_never_stops_the_pass"],
    "R376": [BC + "test_near_the_budget_one_high_escalation_per_total",
             BC + "test_only_the_dispatchers_escalations_count",
             BC + "test_the_budgets_issues_by_assignee_and_title_whatever_the_type"],
    "R377": [BC + "test_resume_is_refused_until_resolved_then_raising_lets_it_run",
             RM + "TestLoopRecord.test_resume_is_refused_by_assignee_whatever_the_type",
             BC + "test_a_budget_still_reached_stops_the_loop_again",
             BC + "test_unset_removes_the_budget",
             BC + "test_resolving_before_raising_brings_a_new_escalation"],
    "R378": [BC + "test_an_invalid_budget_is_not_checked_and_notified_once",
             "tests/test_budget.py:TestSpend.test_status_line_only_with_a_budget"],
    "R379": ["tests/test_budget.py:TestSpend.test_status_line_only_with_a_budget",
             BC + "test_below_the_budget_the_loop_runs_on",
             BC + "test_resume_is_refused_until_resolved_then_raising_lets_it_run"],
    "R331": [LC + "test_start_runs_one_run_loop_and_stop_ends_it",
             LC + "test_start_starts_a_loop_that_never_started",
             "tests/test_loop.py:TestOwnPython.test_start_in_a_session_is_refused"],
    "R342": [LC + "test_start_initialises_a_loop_that_never_ran",
             LC + "test_a_forgotten_msm_db_is_refused_on_a_loop_never_started", LC + "test_the_database_record",
             LC + "test_start_refuses_a_missing_database_of_a_loop_that_ran",
             "tests/test_loop.py:TestDoctorFix."
             "test_never_creates_the_database_of_a_loop_that_has_run"],
    "R332": LC + "test_start_runs_one_run_loop_and_stop_ends_it",
    "R333": LC + "test_pause_keeps_run_loop_and_resume_continues",
    "R334": [LC + "test_pause_keeps_run_loop_and_resume_continues",
             LC + "test_resume_is_refused_while_a_blocking_escalation_is_open"],
    "R335": LC + "test_start_runs_one_run_loop_and_stop_ends_it",
    "R336": [LC + "test_now_stops_agents_and_gate_runs", LC + "test_without_now_agents_run_on",
             LC + "test_planner_finishes_while_paused_and_workers_start_on_resume"],
    "R337": [LC + "test_status_reports_the_last_pass_and_overdue_passes",
             "tests/test_status_json.py:TestCollect.test_dispatch_interval_as_run_loop_reads_it"],
    "R362": ["tests/test_scripts.py:TestGateScript.test_each_finished_run_is_timed",
             "tests/test_scripts.py:TestGateScript.test_a_run_waited_on_twice_is_timed_once",
             "tests/test_scripts.py:TestGateScript.test_a_killed_run_has_no_duration"],
    "R361": ["tests/test_requirements_loop.py:TestStatus.test_report_times_are_local_and_elapsed",
             "tests/test_requirements_loop.py:TestStatus.test_report_durations",
             "tests/test_status_json.py:TestText.test_golden_text",
             "tests/test_status_json.py:TestText.test_unknown_durations_and_no_cycle"],
    "R136": RD + "TestDispatchRules.test_run_loop_dispatches_every_interval",
    "R137": [D + "test_stopped_loop_launches_nothing", LAUNCHES],
    "R138": [TIME_OUT, STOP_RESUME],
    "R139": [D + "test_stopped_loop_launches_nothing",
             L + "test_stopped_loop_starts_nothing_and_notifies_nothing", NO_WORK],
    "R140": [D + "test_contributions_get_a_curator_in_any_phase",
             RD + "TestDispatchRules.test_done_auditor_gets_a_curator_in_the_execute_phase",
             OFF_PHASE, RD + "TestDispatchRules.test_curate_phase_launches_a_curator_without_waiting"],
    "R141": LAUNCHES,
    "R142": D + "test_workers_up_to_max_then_as_slots_free",
    "R325": [D + "test_agent_limit_caps_every_role_curator_first",
             "tests/test_loop.py:TestLaunchOrder.test_a_due_auditor_launches_first",
             "tests/test_loop.py:TestLaunchOrder.test_at_one_agent_a_due_audit_gets_the_place",
             "tests/test_loop.py:TestLaunchOrder.test_after_an_auditor_left_no_audit_it_goes_last",
             D + "test_agent_limit_refuses_the_planner_too"],
    "R326": [D + "test_agents_get_max_tasks_per_cycle_in_their_environment",
             RM + "TestLoopRecord.test_cycle_create_refuses_more_tasks_than_the_limit"],
    "R144": [D + "test_workers_up_to_max_then_as_slots_free",
             D + "test_rerun_launches_nothing_twice"],
    "R145": [A + "test_daily_time_in_timezone",
             A + "test_missed_trigger_from_yesterday_is_due_after_midnight",
             A + "test_cycle_limit",
             "tests/test_requirements_auditor.py:TestAuditorLaunch."
             "test_auditor_is_launched_with_its_session_name_and_prompt", OFF_PHASE],
    "R146": A + "test_either_trigger_can_be_disabled",
    "R147": A + "test_never_before_first_curated_cycle",
    "R148": [RD + "TestLaunching.test_taken_branch_name_is_tried_three_times", LAUNCHES,
             "tests/test_curate.py:TestGitCalls."
             "test_a_pass_reads_each_repos_setup_once_for_all_its_launches"],
    "R149": [RD + "TestLaunching.test_taken_branch_name_is_tried_three_times",
             D + "test_taken_branch_names_are_retried_then_given_up"],
    "R150": LAUNCHES,
    "R151": [LAUNCHES, L + "test_launches_curator_with_handle_and_prompt",
             L + "test_failed_prompt_write_closes_the_session"],
    "R152": RD + "TestLaunching.test_launcher_is_configured_for_the_loop",
    "R153": [LAUNCHES, "tests/test_requirements_loop.py:TestCentralConfig."
             "test_agent_command_per_role_falls_back_to_loop_agent",
             "tests/test_requirements_loop.py:TestCentralConfig."
             "test_unset_agent_commands_are_empty",
             "tests/test_requirements_loop.py:TestCentralConfig."
             "test_presets_are_operator_settings"],
    "R154": "tests/test_requirements_loop.py:TestCentralConfig."
            "test_agent_command_per_role_falls_back_to_loop_agent",
    # Session Time-out
    "R155": [TIME_OUT, L + "test_times_out_and_kills_agent",
             SC + "TestExpiry."
             "test_hanging_and_dead_workers_are_expired_their_work_backlogged"],
    "R156": RD + "TestDispatchRules.test_operator_sessions_never_time_out",
    "R157": [TIME_OUT, D + "test_agent_ignoring_sigterm_is_killed",
             "tests/test_process_ps.py:TestPsFields.test_alive_follows_the_group"],
    "R158": [L + "test_unstoppable_sessions_are_expired_with_an_escalation",
             L + "test_unstopped_escalation_has_no_number_in_its_title"],
    "R159": [D + "test_agent_that_died_is_expired_after_the_start_grace",
             L + "test_dead_agent_is_expired_after_start_grace"],
    "R160": [RD + "TestSessionScriptRules."
             "test_sessions_not_launched_by_the_dispatcher_have_no_handle",
             L + "test_session_without_handle_only_times_out"],
    "R401": [RD + "TestLaunchBackoff." + t for t in (
        "test_quick_deaths_hold_the_role_logged_and_notified_once",
        "test_the_hold_doubles_up_to_the_cap",
        "test_a_done_or_long_lived_session_ends_the_streak",
        "test_the_end_of_a_streak_allows_a_new_notice",
        "test_the_hold_is_per_role_and_can_be_disabled",
        "test_rows_started_together_are_ordered_by_insertion",
        "test_a_new_streak_notifies_again",
        "test_after_the_hold_one_trial_launch_at_a_time",
        "test_agents_stopped_by_the_operator_are_no_quick_deaths",
        "test_failed_session_creation_counts_as_a_quick_death",
        "test_a_taken_name_or_a_refused_role_is_no_failed_launch",
        "test_an_unwritten_prompt_counts_as_a_quick_death",
        "test_a_launcher_failure_counts_as_a_quick_death",
        "test_failed_launches_and_quick_deaths_make_one_streak",
        "test_a_long_streak_of_failed_launches_keeps_its_notice_key",
        "test_the_notice_names_the_cause_of_the_newest_quick_death",
        "test_a_failure_after_a_resume_counts_whenever_its_pass_began",
        "test_resume_or_a_long_lived_launch_ends_a_streak_of_failed_launches")],
    # Notes
    "R161": [DEAD_PLANNER, TIME_OUT,
             "tests/test_scripts.py:TestSessionScript."
             "test_crash_after_the_record_is_recovered_by_the_dispatcher"],
    "R162": [DEAD_PLANNER, TIME_OUT],
    "R163": "tests/test_msm.py:MsmTest.test_expired_planner_cycle_is_replaced",
    "R164": [CURATOR_CRASH, "tests/test_curate_scripts.py:TestRefusals."
             "test_curator_expired_mid_pass_removes_nothing"],
    "R165": [CURATOR_CRASH, "tests/test_curate_scripts.py:TestFullPass."
             "test_every_step_twice_in_a_row_gives_the_same_result"],
    "R166": "tests/test_curate_scripts.py:TestPrepare."
            "test_removes_old_curators_and_closed_cycle_sessions",
    "R167": [RD + "TestDispatchRules.test_curate_phase_launches_a_curator_without_waiting",
             OFF_PHASE],
    "R168": [DEAD_PLANNER, RD + "TestLaunchBackoff.test_the_hold_doubles_up_to_the_cap"],
    # Resume
    "R169": [STOP_RESUME, "tests/test_msm.py:MsmTest.test_agents_cannot_restart_a_stopped_loop"],
    "R170": STOP_RESUME,
    "R171": [RM + "TestLoopRecord."
             "test_resume_is_refused_while_a_blocking_operator_escalation_is_open",
             RM + "TestLoopRecord.test_resume_is_allowed_once_the_blocking_escalation_is_resolved",
             ("prompts/session.md", "answer each with the operator's decision, "
              "`msm issue update <id> '{\"status\":\"answered\",\"resolution\":\"...\"}'`")],
    "R172": STOP_RESUME,
    "R173": [STOP_RESUME, "tests/test_msm.py:MsmTest.test_stop_and_resume"],
    "R312": ("prompts/session.md", "**Goals and plan.** Change `GOALS.md`, `PLAN.md`"),
    "R313": [RM + "TestLoopRecord.test_resume_is_refused_by_assignee_whatever_the_type",
             RM + "TestLoopRecord."
             "test_resume_is_refused_while_a_blocking_operator_escalation_is_open",
             RM + "TestLoopRecord.test_resume_is_allowed_once_the_blocking_escalation_is_resolved",
             RM + "TestLoopRecord.test_resume_is_allowed_once_the_blocking_escalation_is_answered",
             BC + "test_resume_is_refused_until_resolved_then_raising_lets_it_run"],
}

PENDING = set()
