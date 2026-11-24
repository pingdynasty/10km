"""Conformance map (docs/requirements-mcp.md): Payload Budget. See tests/conformance.py."""
SECTION = "Payload Budget"

MAP = {
    "M57": ["tests/test_loopdata.py:TestPayloadBudget.test_defaults_under_16k",
            "tests/test_mcp_read.py:TestPayloadBudget.test_defaults_under_16k_on_every_fixture",
            "tests/test_loopdata.py:TestSessionOutcome.test_terminal_read_defaults_under_16k",
            "tests/test_loopdata.py:TestSessionOutcome.test_bad_records_are_ignored"],
}
PENDING = set()
