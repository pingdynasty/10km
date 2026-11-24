"""Conformance map (docs/requirements-mcp.md): Concurrency. See tests/conformance.py."""
SECTION = "Concurrency"

CON = "tests/test_mcp.py:TestConcurrency."

MAP = {
    "M25": [CON + "test_a_slow_call_delays_neither_discover_nor_other_reads",
            "tests/test_mcp.py:TestProtocol.test_string_and_integer_ids_are_distinct",
            "tests/test_mcp.py:TestCommand.test_finishes_calls_already_read_when_stdin_closes",
            "tests/test_mcp_read.py:TestReadTools.test_every_read_tool_conforms_on_every_fixture"],
    "M26": CON + "test_a_slow_call_delays_neither_discover_nor_other_reads",
    "M27": CON + "test_writes_run_one_at_a_time_in_arrival_order",
}
PENDING = set()
