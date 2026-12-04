"""Conformance map: Planner. See tests/conformance.py."""
SECTION = "Planner"

P = "prompts/planner.md"
M = "tests/test_msm.py:MsmTest."
STOPS = ("tests/test_requirements_roles.py:TestPlannerStops."
         "test_planner_stops_the_loop_without_a_cycle_until_the_operator_answers")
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
    "R195": [(P, "Create the cycle, with `\"tasks\": []` if there is nothing to do"),
             (P, "stop the loop instead of creating a cycle"),
             M + "test_full_cycle", M + "test_empty_cycle_goes_to_curate"],
    "R196": [(P, "Finish with `msm session done <session>`. This sets the phase to execute, or "
                 "to curate if the cycle has no tasks."),
             M + "test_full_cycle", M + "test_empty_cycle_goes_to_curate", STOPS],
    "R404": [(P, "Decide whether any work can proceed. If some can, plan it, even if other "
                 "work waits on the operator."),
             (P, "If none can, because the remaining work waits on open operator escalations "
                 "or the project is done, stop the loop instead of creating a cycle"),
             (P, "edit no files, and leave answered issues unresolved for the next Planner"),
             (P, "Create one blocking operator escalation whose title starts with its reason, "
                 "`blocked: ...` or `done: ...`, and lists what the loop waits for, each as "
                 "`issue<id>`"),
             (P, "`notify --key \"escalation-<id>\" \"<title>\" \"<body>\"` with its id; "
                 "`msm loop stop <reason>`"),
             (P, "Don't create a cycle or commit"),
             (P, "Plan an empty cycle only if no work can proceed and nothing waits on the "
                 "operator."),
             STOPS, NEXT_CURATION],
    "R320": (P, "answered issues raised by Planners (`msm issue list '{\"status\": \"answered\", \"assigner_role\": \"planner\"}'`)"),
}

PENDING = set()
