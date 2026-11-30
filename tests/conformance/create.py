"""Conformance map: Create. See tests/conformance.py."""
SECTION = "Create"

C = "tests/test_create.py:TestCreate."
K = "tests/test_create.py:TestContainer."

MAP = {
    "R339": [C + "test_clones_onto_the_loops_own_branch", C + "test_refusals",
             K + "test_container_start_creates_the_loop_once",
             C + "test_a_full_image_updates_through_local",
             C + "test_a_shallow_image_updates_through_origin"],
    "R340": [C + "test_clones_onto_the_loops_own_branch",
             C + "test_source_without_origin_gives_only_local",
             C + "test_a_full_image_updates_through_local",
             C + "test_a_shallow_image_updates_through_origin"],
    "R341": [C + "test_writes_the_loops_files_and_initialises", C + "test_without_an_agent_says_so",
             C + "test_a_sources_gates_are_not_copied",
             C + "test_agent_path_is_the_loops_bin_then_the_creating_path",
             C + "test_host_env_puts_the_python_running_10km_on_path",
             K + "test_install_agent_knows_the_presets_and_checks_names_first",
             K + "test_container_start_creates_the_loop_once"],
    "R343": [C + "test_host_env_sets_up_a_shell",
             C + "test_host_env_puts_the_python_running_10km_on_path"],
}
