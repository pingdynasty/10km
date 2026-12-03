"""tenkm.curatedBranch: required, read under that name only (R19), set by 10km init
(R405); and the upgrade from its old names, tenkm.defaultBranch and tenkm.mainBranch,
which 10km init takes and doctor --fix removes (CHANGELOG)."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: E402  (test config, no caller env: tests/testenv.py)
from tenkm import gitutil, init  # noqa: E402


class Cfg:
    """The one thing gitutil.curated_branch asks of a loop's config."""
    def __init__(self, path):
        self.path = path

    def repo_path(self, repo):
        return self.path


class TestCuratedBranch(unittest.TestCase):
    def setUp(self):
        self.repo = tempfile.mkdtemp(prefix="10km-branch-")
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        testenv.project_repo(self.repo, branch="trunk")

    def config(self, *args):
        p = subprocess.run(["git", "-C", self.repo, "config", *args], capture_output=True,
                           text=True)
        return p.stdout.strip() if p.returncode == 0 else None

    def test_only_the_new_name_is_read(self):  # R19
        self.assertIsNone(gitutil.configured_branch(self.repo))
        self.config("tenkm.defaultBranch", "main")
        self.config("tenkm.mainBranch", "main")
        self.assertIsNone(gitutil.configured_branch(self.repo))
        self.config("tenkm.curatedBranch", "trunk")
        self.assertEqual(gitutil.configured_branch(self.repo), "trunk")
        self.assertEqual(gitutil.curated_branch(Cfg(self.repo), "project"), "trunk")

    def test_a_repo_without_it_is_an_error_not_a_guess(self):  # R19
        with self.assertRaises(gitutil.BranchNotSet) as e:
            gitutil.curated_branch(Cfg(self.repo), "project")  # trunk is checked out: not used
        self.assertIn("repo project", str(e.exception))
        self.assertIn(f"git -C {self.repo} config tenkm.curatedBranch <branch>", str(e.exception))
        self.assertIsInstance(e.exception, gitutil.GitError)

    def test_a_global_value_does_not_count(self):  # R19
        home = tempfile.mkdtemp(prefix="10km-home-")
        self.addCleanup(shutil.rmtree, home, ignore_errors=True)
        gitconfig = os.path.join(home, "gitconfig")
        with open(gitconfig, "w") as f:
            f.write("[tenkm]\n\tcuratedBranch = trunk\n")
        with mock.patch.dict(os.environ, GIT_CONFIG_GLOBAL=gitconfig):
            self.assertIsNone(gitutil.configured_branch(self.repo))
            self.assertEqual(self.migrated(), ("trunk", None, None))  # set in the repo

    def test_not_a_repo(self):
        self.assertIsNone(gitutil.configured_branch(os.path.join(self.repo, "missing")))
        self.assertEqual(gitutil.old_branch_keys(os.path.join(self.repo, "missing")), {})

    def migrated(self):
        init.record_branch(self.repo)
        return (self.config("tenkm.curatedBranch"), self.config("tenkm.defaultBranch"),
                self.config("tenkm.mainBranch"))

    def test_init_takes_default_branch_and_keeps_it(self):  # upgrade (CHANGELOG)
        self.config("tenkm.defaultBranch", "main")
        self.assertEqual(self.migrated(), ("main", "main", None))  # kept for old prompts
        self.assertEqual(self.migrated(), ("main", "main", None))  # rerun: no change

    def test_init_takes_main_branch(self):  # upgrade (CHANGELOG)
        self.config("tenkm.mainBranch", "release")
        self.assertEqual(self.migrated(), ("release", None, "release"))

    def test_init_prefers_default_branch(self):  # upgrade (CHANGELOG)
        self.config("tenkm.mainBranch", "release")
        self.config("tenkm.defaultBranch", "main")
        self.assertEqual(self.migrated(), ("main", "main", "release"))

    def test_init_keeps_a_set_curated_branch(self):  # upgrade (CHANGELOG)
        self.config("tenkm.curatedBranch", "trunk")
        self.config("tenkm.defaultBranch", "main")
        self.assertEqual(self.migrated(), ("trunk", "main", None))

    def test_old_names_are_removed_once_the_curated_branch_is_set(self):  # upgrade
        self.config("tenkm.defaultBranch", "main")
        self.config("--add", "tenkm.defaultBranch", "other")  # a garbled second value
        self.config("tenkm.mainBranch", "release")
        self.assertEqual(init.unset_old_branch_keys(self.repo), [])  # not yet: kept
        init.record_branch(self.repo)
        self.assertEqual(sorted(init.unset_old_branch_keys(self.repo)),
                         ["tenkm.defaultBranch", "tenkm.mainBranch"])
        self.assertEqual((self.config("tenkm.curatedBranch"), self.config("tenkm.defaultBranch"),
                          self.config("tenkm.mainBranch")), ("other", None, None))

    def test_init_sets_the_checked_out_branch_where_nothing_is_set(self):  # R405
        self.assertEqual(self.migrated(), ("trunk", None, None))

    def test_init_replaces_an_empty_value(self):  # R405
        self.config("tenkm.curatedBranch", "main")
        self.config("--add", "tenkm.curatedBranch", "")  # the last value, empty: unset
        self.assertEqual(self.migrated(), ("trunk", None, None))
        self.assertEqual(self.config("--get-all", "tenkm.curatedBranch"), "trunk")

    def test_init_says_what_to_do_on_a_detached_head(self):  # R405 R19
        subprocess.run(["git", "-C", self.repo, "checkout", "-q", "--detach"], check=True)
        with self.assertRaises(gitutil.BranchNotSet) as e:
            init.record_branch(self.repo, "project")
        self.assertIn("repo project: tenkm.curatedBranch is not set", str(e.exception))
        self.assertIn("no branch is checked out", str(e.exception))


if __name__ == "__main__":
    unittest.main()
