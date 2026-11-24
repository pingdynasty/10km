"""Conformance map (docs/requirements-mcp.md): Operator Sessions, including its
`###` subsections (Shared, One-shot, Interactive). See tests/conformance.py."""
SECTION = "Operator Sessions"

D = "tests/test_loopdata.py:"
W = D + "TestSessionWorktrees."

MAP = {
    "M84": [W + "test_commits_files_and_moved_main", W + "test_any_session_with_worktrees",
            W + "test_limits", W + "test_unknown_session_or_missing_worktree_is_an_error",
            W + "test_reads_only", W + "test_defaults_under_16k",
            "tests/test_mcp_read.py:TestReadTools.test_session_worktrees_and_commits_through_the_server",
            "tests/test_mcp_read.py:TestReadTools.test_every_read_tool_conforms_on_every_fixture"],
}
# M85: its `commits` part is tested (tests/test_loopdata.py:TestOperatorCommits, and
# TestReadTools.test_session_worktrees_and_commits_through_the_server); `kind` comes
# with session-oneshot.
PENDING = {f"M{n}" for n in range(77, 101)} - set(MAP)
