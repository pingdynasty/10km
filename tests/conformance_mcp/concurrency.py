"""Conformance map (docs/requirements-mcp.md): Concurrency. See tests/conformance.py."""
SECTION = "Concurrency"

MAP = {}
PENDING = {f"M{n}" for n in range(25, 28)}
