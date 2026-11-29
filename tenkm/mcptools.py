"""tenkm.mcptools: what `10km mcp` tool handlers share (docs/requirements-mcp.md)."""


class ToolError(Exception):
    """An isError tool result (M19, M20). `data`, when given, is still returned as
    the result's structuredContent: a write that ran and failed keeps its
    {code, stdout, stderr, secs} (M34)."""

    def __init__(self, message, data=None):
        super().__init__(message)
        self.data = data
