"""Conformance map: Planner. See tests/conformance.py."""
SECTION = "Planner"

P = "prompts/planner.md"
M = "tests/test_msm.py:MsmTest."
STOPS = ("tests/test_requirements_roles.py:TestPlannerStops."
         "test_planner_stops_the_loop_without_a_cycle_until_the_operator_answers")
NO_WORK = "tests/test_scenarios_more.py:TestPlannerStop.test_a_planner_with_no_work_stops_the_loop"
R = "tests/test_requirements_roles.py:"
NEXT_CURATION = ("tests/test_requirements_roles.py:TestPlannerStops."
                 "test_the_next_cycles_curation_sees_only_its_own_planner")

MAP = {
    "R184": "tests/test_scripts.py:TestDispatchScript."
            "test_launches_agent_with_prompt_handle_and_environment",
    "R185": (P, "Read your session (`msm session get <session>`)"),
    "R186": [(P, "the plan and goals, and the last curator report"),
             (P, "the other open backlog items (`msm issue list '{\"status\": \"open\", \"type\": \"backlog\"}'`)")],
    "R187": (P, "Read the open issues assigned to Planners, whatever their type (`msm issue list "
                "'{\"status\": \"open\", \"assignee_role\": \"planner\"}'`)"),
    "R188": [(P, "Answer or resolve the issues assigned to you that you can."),
             (P, "you may answer or resolve issues assigned to you that need no file edits")],
    "R189": (P, "Merge duplicate backlog items, reprioritise or prune the backlog"),
    "R190": (P, "Decide the headline: the focus of this cycle. Update the plan"),
    "R191": (P, "Plan the tasks."),
    "R192": (P, "To continue a backlog item"),
    "R193": (P, "To continue a backlog item that has a branch, rebase that branch on your "
                "session branch, use it as the task's `branch`"),
    "R194": (P, "A task from a backlog item names the item as `issue<id>` in its instructions; leave "
                "the item open until it is done."),
    "R195": [(P, "Create the cycle and finish"),
             (P, "stop the loop instead of creating a cycle"),
             M + "test_full_cycle"],
    "R196": [(P, "Create the cycle and finish, in one command, so that your session stays open "
                 "if the create fails"),
             (P, "&& msm session done <session>`. This sets the phase to execute. If it fails, "
                 "fix the cause and run it again"),
             R + "TestPlannerFinish.test_a_failed_create_leaves_the_planner_session_open",
             M + "test_full_cycle", STOPS],
    "R404": [(P, "Decide whether any work can proceed. If some can, plan it, even if other "
                 "work waits. If none can, stop the loop instead of creating a cycle"),
             (P, "edit no files, and leave answered issues unresolved for the next Planner"),
             (P, "Create one blocking operator escalation whose title starts with its reason, "
                 "`blocked: ...` or `done: ...`, and that says what the loop waits for: the "
                 "operator's answers to open escalations, each as `issue<id>`; something outside "
                 "the loop (a service, access, another project), and what the operator should "
                 "check; or nothing, the project being done."),
             (P, "`notify --key \"escalation-<id>\" \"<title>\" \"<body>\"` with its id; "
                 "`msm loop stop <reason>`"),
             (P, "Don't create a cycle or commit"),
             STOPS, R + "TestPlannerStops.test_waiting_outside_the_loop_stops_it_blocked",
             R + "TestPlannerStops.test_a_done_project_stops_it_done", NO_WORK, NEXT_CURATION],
    "R320": (P, "answered issues raised by Planners (`msm issue list '{\"status\": \"answered\", \"assigner_role\": \"planner\"}'`)"),
}

PENDING = set()
