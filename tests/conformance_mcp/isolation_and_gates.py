"""Conformance map (docs/requirements-mcp.md): Isolation and Gates. See tests/conformance.py."""
SECTION = "Isolation and Gates"

I = "tests/test_isolated.py:IsolatedTest."

MAP = {
    "M101": [I + "test_loop_variables_unset_others_pass_through",
             I + "test_tmpdir_fresh_and_removed", I + "test_tmpdir_removed_on_failure"],
    "M102": [I + "test_path_stripped_own_bin_kept",
             I + "test_central_bin_with_trailing_slash_stripped",
             I + "test_live_tools_not_found"],
    "M103": [I + "test_refuses_when_loop_variable_still_visible",
             I + "test_refuses_when_environment_cannot_be_checked"],
}
PENDING = {f"M{n}" for n in range(104, 109)}
