"""Conformance map (docs/requirements-mcp.md): Payload Budget. See tests/conformance.py."""
SECTION = "Payload Budget"

MAP = {
    "M57": ["tests/test_loopdata.py:TestPayloadBudget.test_defaults_under_16k",
            "tests/test_mcp_read.py:TestPayloadBudget.test_defaults_under_16k_on_every_fixture",
            "tests/test_loopdata.py:TestSessionOutcome.test_terminal_read_defaults_under_16k",
            "tests/test_loopdata.py:TestSessionSearch.test_a_default_page_of_many_sessions_is_under_16k",
            "tests/test_status_json.py:TestCollect.test_long_non_ascii_text_is_cut_and_under_the_payload_budget"],
}
PENDING = set()
