"""Conformance map: Git Repositories and File System (with Configuration).
See tests/conformance.py."""
SECTION = "Git Repositories and File System"

S = "tests/test_scripts.py:"
L = "tests/test_loop.py:"
C = "tests/test_curate.py:"
RL = "tests/test_requirements_loop.py:"
OT = "tests/test_operator_tools.py:"
B = "tests/test_budget.py:"
TWO_REPOS = ("tests/test_scenarios_more.py:TestTwoProjectRepos."
             "test_worker_commits_in_both_repos_are_merged")

MAP = {
    "R11": [L + "TestInit.test_init_registers_central_repos_and_rerun_is_safe", TWO_REPOS],
    "R12": [("prompts/auditor.md", "Your loop worktree holds the prompts, scripts, plan, goals, "
                                   "deliverables, BACKLOG.md and LEARNINGS.md."),
            "tests/test_init_loop_repo.py:CreateLoopRepoTest."
            "test_checkout_copies_tracked_files_only_from_the_working_copy"],
    "R13": RL + "TestStatePaths.test_database_and_action_log_are_at_the_configured_paths",
    "R14": [RL + "TestCentralConfig.test_scripts_read_config_env_from_the_central_loop_worktree",
            L + "TestConfig.test_environment_overrides_config",
            B + "TestStore.test_precedence_and_what_is_exported"],
    "R338": ["tests/test_loop.py:TestHostEnv.test_host_env_is_read_first_and_exported",
             "tests/test_loop.py:TestHostEnv.test_broken_host_env_is_reported",
             B + "TestStore.test_precedence_and_what_is_exported",
             B + "TestConfigCommand.test_get_names_each_source_in_precedence_order",
             B + "TestStore.test_a_child_reads_the_files_again_after_an_export"],
    # 10km config
    "R370": [B + "TestConfigCommand.test_set_get_unset_with_either_key_form",
             B + "TestConfigCommand.test_get_names_each_source_in_precedence_order",
             B + "TestConfigCommand.test_list_shows_every_setting_set_accepts"],
    "R371": [B + "TestConfigCommand.test_set_get_unset_with_either_key_form",
             B + "TestConfigCommand.test_get_names_each_source_in_precedence_order",
             B + "TestStore.test_precedence_and_what_is_exported",
             B + "TestStore.test_a_change_applies_to_the_next_load",
             B + "TestStore.test_a_child_reads_the_files_again_after_an_export",
             B + "TestBudgetCheck.test_resume_is_refused_until_resolved_then_raising_lets_it_run"],
    "R372": [B + "TestConfigCommand.test_unknown_and_refused_keys_and_values",
             "tests/test_loop.py:TestAgentPath.test_config_set_refuses_it_as_a_host_setting",
             B + "TestConfigCommand.test_only_the_operator_changes_settings",
             B + "TestConfigCommand.test_list_shows_every_setting_set_accepts"],
    "R373": [B + "TestConfigCommand.test_file_is_the_operators_and_writes_leave_no_temporary_files",
             B + "TestConfigCommand.test_broken_file_is_reported_ignored_and_not_replaced",
             B + "TestStore.test_a_failed_write_leaves_the_file_as_it_was",
             B + "TestStore.test_settings_set_would_refuse_are_ignored_and_reported"],
    "R386": ["tests/test_loop.py:TestAgentPath."
             "test_bins_then_own_bin_then_agent_path_else_the_callers",
             "tests/test_loop.py:TestAgentPath.test_agent_environments_get_it_and_are_marked",
             "tests/test_loop.py:TestAgentPath.test_an_edit_applies_to_the_next_load",
             S + "TestDispatchScript.test_agent_path_from_host_env_is_the_agents_path",
             "tests/test_opsessions.py:TestDetach.test_agent_path_is_the_operator_agents_path",
             "tests/test_requirements_auditor.py:TestKickoff.test_kickoff_agent_gets_agent_path",
             OT + "TestLaunchTest.test_agent_gets_agent_path",
             OT + "TestDoctor.test_agents_are_looked_up_on_agent_path"],
    "R387": [S + "TestDispatchScript.test_without_agent_path_agents_get_the_callers_path",
             "tests/test_loop.py:TestAgentPath."
             "test_bins_then_own_bin_then_agent_path_else_the_callers",
             "tests/test_loop.py:TestAgentPath.test_agent_environments_get_it_and_are_marked"],
    "R388": ["tests/test_loop.py:TestAgentPath."
             "test_doctor_suggests_the_path_the_command_started_with",
             OT + "TestDoctor.test_without_agent_path_it_warns_and_suggests_a_line",
             OT + "TestDoctor.test_agents_are_looked_up_on_agent_path"],
    "R389": [S + "TestDispatchScript.test_agent_path_from_host_env_is_the_agents_path",
             "tests/test_loop.py:TestAgentPath.test_a_command_in_a_pinned_agent_keeps_its_path"],
    "R15": RL + "TestCentralConfig.test_scripts_read_config_env_from_the_central_loop_worktree",
    "R16": [("prompts/kickoff.md", "then clone, copy or create each one in `central/<name>`"),
            TWO_REPOS],
    "R17": ("prompts/kickoff.md", "then clone, copy or create each one in `central/<name>`"),
    "R18": [S + "TestSessionScript.test_creates_record_directory_branch_and_worktree_per_repo",
            S + "TestGateScript.test_gate_runs_in_the_session_worktree_with_scratch_dir"],
    "R19": [L + "TestInit.test_init_registers_central_repos_and_rerun_is_safe",
            C + "TestEdgeCases.test_main_branch_is_recorded_not_guessed"],
    "R20": [C + "TestContributionPass.test_operator_work_reaches_main_and_session_is_removed",
            TWO_REPOS],
    "R21": ("prompts/curator.md", "Of expired sessions, add complete work (unless its conflicts "
                                  "aren't worth it); backlog or discard the rest."),
    "R22": C + "TestContributionPass.test_operator_work_reaches_main_and_session_is_removed",
    "R23": [S + "TestSessionScript.test_creates_record_directory_branch_and_worktree_per_repo",
            S + "TestSessionScript.test_names_follow_role_cycle_and_counters", TWO_REPOS],
    "R24": [RL + "TestCommitTrailer.test_commits_carry_a_loop_session_trailer",
            "tests/test_init.py:InitHooksTest."
            "test_session_worktree_sets_hooks_path_and_central_does_not",
            "tests/test_init.py:InitHooksTest.test_chains_to_inherited_hooks"],
    "R25": [RL + "TestCommitTrailer.test_commits_carry_a_loop_session_trailer",
            ("prompts/common.md", "Commits get a `Loop-Session:` trailer from the commit hook")],
    "R26": ["tests/test_requirements_roles.py:TestHarnessSessionName."
            "test_agent_sessions_are_named_after_the_loop_session",
            "tests/test_requirements_roles.py:TestHarnessSessionName."
            "test_operator_sessions_are_named_and_kickoff_is_not",
            "tests/test_metrics_e2e.py:TestMetricsOfACuratedLoop."
            "test_metrics_report_every_session_of_a_curated_cycle",
            "tests/test_metrics.py:TestText."
            "test_start_is_local_clock_and_durations_are_elapsed"],
    # Configuration
    "R27": [RL + "TestStatePaths.test_database_and_action_log_are_at_the_configured_paths",
            "tests/test_requirements_roles.py:TestStatePathSettings.test_defaults_are_unchanged",
            "tests/test_requirements_roles.py:TestStatePathSettings."
            "test_config_env_paths_reach_agents_and_this_process"],
    "R28": [RL + "TestCentralConfig.test_agent_command_per_role_falls_back_to_loop_agent",
            S + "TestDispatchScript.test_launches_agent_with_prompt_handle_and_environment",
            OT + "TestDoctor.test_healthy_loop_passes_every_check_and_changes_nothing",
            OT + "TestLaunchTest.test_runs_the_role_agent_outside_the_loop_state"],
    "R29": L + "TestConfig.test_environment_overrides_config",
    "R30": [S + "TestDispatchScript.test_workers_up_to_max_then_as_slots_free",
            "tests/test_requirements_msm.py:TestLoopRecord.test_cycle_create_refuses_more_tasks_than_the_limit"],
    "R329": S + "TestDispatchScript.test_agent_limit_caps_every_role_curator_first",
    "R31": [L + "TestAuditorDue.test_daily_time_in_timezone",
            L + "TestAuditorDue.test_cycle_limit"],
    "R32": ("prompts/curator.md", "`empty_cycles` at `IDLE_CYCLE_LIMIT`"),
    "R33": ("prompts/planner.md", "when the open backlog reaches `BACKLOG_SIZE` from `config.env`"),
    "R34": [S + "TestGateScript.test_tiers_read_their_own_setting",
            S + "TestGateWait.test_a_quick_run_gives_its_own_status_whatever_ps_says",
            S + "TestGateWait.test_a_late_status_of_another_calls_run_is_not_taken_for_killed",
            S + "TestGateScript.test_a_quick_gate_returns_well_under_a_second",
            S + "TestGateWait.test_waiting_on_another_calls_run_polls_quickly_then_backs_off",
            OT + "TestOperatorGate.test_runs_in_central_worktrees_without_a_session",
            OT + "TestDoctor.test_healthy_loop_passes_every_check_and_changes_nothing"],
    "R35": L + "TestNotify.test_commands_get_variables_and_keys_send_once",
    "R374": [B + "TestSpend.test_unit_is_credits_if_any_run_reported_credits",
             B + "TestSpend.test_values_and_text",
             B + "TestBudgetCheck.test_no_budget_no_check_and_no_line"],
}

PENDING = set()
