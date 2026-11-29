"""Conformance map (docs/requirements-mcp.md): Change Notification. See tests/conformance.py."""
SECTION = "Change Notification"

CH = "tests/test_mcp.py:TestChanges."

MAP = {
    "M37": CH + "test_token_and_changed",
    "M38": CH + "test_token_follows_the_state_files_and_time",
    "M39": CH + "test_token_and_changed",
    "M40": CH + "test_token_follows_the_state_files_and_time",
}
PENDING = set()
