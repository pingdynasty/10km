"""Conformance map: Backlog. See tests/conformance.py."""
SECTION = "Backlog"

MAP = {
    "R179": "tests/test_requirements_roles.py:TestIssueTypes."
            "test_agents_and_operators_create_backlog_items",
    "R410": [("prompts/common.md", "A backlog item is one scope: its title names the work, its "
                                   "description gives that work's Definition of Done."),
             ("prompts/common.md", "Resolve it once its Definition of Done is met, and put any work "
                                   "left over in new backlog items."),
             ("prompts/curator.md", "whose Definition of Done is met")],
    "R181": ("prompts/planner.md", "when the open backlog reaches `$BACKLOG_SIZE`, you "
                                   "must prioritise or prune it."),
    "R182": ("prompts/common.md", "`urgent_if`: for backlog items, the condition under which "
                                  "the item becomes urgent."),
    "R407": ("prompts/planner.md", "Replace an item that holds more than one scope with one item "
                                   "per scope (`prompts/common.md`), and resolve the original."),
    "R183": ("prompts/common.md", "Search first: `msm issue list '{\"status\":\"open\"}'`."),
}

PENDING = set()
