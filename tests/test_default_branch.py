"""tenkm.defaultBranch, and tenkm.mainBranch, its old name, still read."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: E402,F401  (test config, no caller env: tests/testenv.py)
from tenkm import gitutil  # noqa: E402


class TestConfiguredBranch(unittest.TestCase):
    def setUp(self):
        self.repo = tempfile.mkdtemp(prefix="10km-branch-")
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        subprocess.run(["git", "init", "-q", self.repo], check=True)

    def config(self, key, value):
        subprocess.run(["git", "-C", self.repo, "config", key, value], check=True)

    def test_none_when_neither_is_set(self):
        self.assertIsNone(gitutil.configured_branch(self.repo))

    def test_the_old_name_is_read(self):
        self.config("tenkm.mainBranch", "trunk")
        self.assertEqual(gitutil.configured_branch(self.repo), "trunk")

    def test_the_new_name_wins(self):
        self.config("tenkm.mainBranch", "trunk")
        self.config("tenkm.defaultBranch", "main")
        self.assertEqual(gitutil.configured_branch(self.repo), "main")

    def test_not_a_repo(self):
        self.assertIsNone(gitutil.configured_branch(os.path.join(self.repo, "missing")))


if __name__ == "__main__":
    unittest.main()
