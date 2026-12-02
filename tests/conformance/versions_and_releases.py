"""Conformance map: Versions and Releases. See tests/conformance.py."""
SECTION = "Versions and Releases"

V = "tests/test_version.py:"

MAP = {
    "R396": [V + "TestRevision.test_a_checkout_on_main_is_its_head",
             V + "TestRevision.test_a_loop_branch_shows_the_main_commit_it_includes",
             V + "TestRevision.test_without_a_main_ref_unknown",
             V + "TestRevision.test_the_newest_main_ref_by_date", V + "TestRevision.test_no_commits_is_unknown",
             V + "TestRevision.test_takes_no_index_lock", V + "TestRevision.test_without_a_checkout_of_its_own",
             V + "TestRevision.test_without_git", V + "TestRevision.test_git_refuses_the_checkout",
             V + "TestRevision.test_ignores_the_callers_git_dir", V + "TestImage.test_a_release_build_gets_a_local_main",
             V + "TestWorkflow.test_a_release_builds_main_as_the_release", V + "TestWorkflow.test_the_smoke_test_checks_the_version_and_credentials",
             V + "TestWorkflow.test_no_token_in_the_checkouts",
             V + "TestCommand.test_version_and_dash_dash_version_need_no_loop",
             V + "TestCommand.test_version_is_semantic",
             "tests/test_status_json.py:TestText.test_golden_text",
             "tests/test_status_json.py:TestCollect.test_golden_json",
             "tests/test_requirements_loop.py:TestStatus.test_report_times_are_local_and_elapsed"],
    "R398": [V + "TestReleaseCheck.test_tag_version_and_changelog_agree", V + "TestReleaseCheck.test_refusals",
             V + "TestReleaseCheck.test_this_checkout_has_a_changelog_entry_for_its_version",
             V + "TestWorkflow.test_image_workflow_checks_releases",
             V + "TestWorkflow.test_tags", V + "TestWorkflow.test_the_tested_build_is_pushed_by_digest_then_tagged",
             V + "TestWorkflow.test_the_pushed_image_is_checked_against_the_tested_one",
             V + "TestWorkflow.test_the_tags_are_added_to_the_pushed_digest"],
}

PENDING = set()
