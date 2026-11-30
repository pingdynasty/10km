"""10km's version and code revision (R396, R397, R398): tenkm.version on temporary
git checkouts, `10km version` and `10km --version`, and scripts/check-release."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: E402  (test config, no caller env: tests/testenv.py)
from tenkm import __version__, version  # noqa: E402

CHECK = os.path.join(testenv.CODE, "scripts", "check-release")
GIT_ENV = dict(testenv.GIT_ID, **testenv.HOST_GIT_OFF)


class GitCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="10km-version-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        patch = mock.patch.dict(os.environ, GIT_ENV)
        patch.start()
        self.addCleanup(patch.stop)
        self.repo = os.path.join(self.tmp, "loop")
        os.makedirs(self.repo)
        self.git("init", "-q")
        self.commit("first")

    def git(self, *args, cwd=None):
        return subprocess.run(["git", "-C", cwd or self.repo, *args], check=True,
                              capture_output=True, text=True).stdout.strip()

    def commit(self, message):
        with open(os.path.join(self.repo, "file"), "a") as f:
            f.write(message + "\n")
        self.git("add", "file")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "--short=7", "HEAD")

    def info(self, tenkm="0.2.0"):
        with mock.patch.object(version, "__version__", tenkm):
            return version.info(self.repo)


class TestRevision(GitCase):
    def test_no_release_tag(self):  # R396
        sha = self.git("rev-parse", "--short=7", "HEAD")
        v = self.info()
        self.assertEqual((v["tenkm"], v["commit"], v["tag"], v["commits_after"], v["dirty"]),
                         ("0.2.0", sha, None, None, False))
        self.assertEqual(v["text"], f"10km 0.2.0 ({sha}, release unknown)")

    def test_commits_after_the_last_release(self):  # R396
        self.git("tag", "v0.1.0")
        self.git("tag", "not-a-release")  # only v<digit>... tags are releases
        self.commit("second")
        self.commit("third")
        sha = self.commit("fourth")
        self.git("tag", "loop-tag")
        v = self.info()
        self.assertEqual((v["tag"], v["commits_after"]), ("v0.1.0", 3))
        self.assertEqual(v["text"], f"10km 0.2.0 ({sha}, 3 commits after v0.1.0)")
        self.git("reset", "-q", "--hard", "HEAD~2")
        self.assertIn(", 1 commit after v0.1.0)", self.info()["text"])

    def test_at_a_release(self):  # R396
        self.git("tag", "-a", "-m", "release", "v0.2.0")
        sha = self.git("rev-parse", "--short=7", "HEAD")
        self.assertEqual(self.info()["text"], f"10km 0.2.0 ({sha})")
        self.assertEqual(self.info("0.3.0")["text"], f"10km 0.3.0 ({sha}, at v0.2.0)")

    def test_local_changes(self):  # R396
        self.git("tag", "v0.1.0")
        with open(os.path.join(self.repo, "untracked"), "w") as f:
            f.write("x")
        self.assertFalse(self.info()["dirty"])  # untracked files aren't changes
        with open(os.path.join(self.repo, "file"), "a") as f:
            f.write("edit\n")
        v = self.info()
        self.assertTrue(v["dirty"])
        self.assertTrue(v["text"].endswith(", local changes)"), v["text"])

    def test_takes_no_index_lock(self):  # R396: read-only, no optional locks
        index = os.path.join(self.repo, ".git", "index")
        os.utime(os.path.join(self.repo, "file"), (1, 1))  # stat info stale: git would refresh
        before = os.stat(index).st_mtime_ns
        self.info()
        self.assertEqual(os.stat(index).st_mtime_ns, before)

    def test_without_a_checkout_of_its_own(self):  # R396
        inner = os.path.join(self.repo, "sub")
        os.makedirs(inner)
        bare = os.path.join(self.tmp, "plain")
        os.makedirs(bare)
        for root in (inner, bare):
            with self.subTest(root=root), mock.patch.object(version, "__version__", "0.2.0"):
                v = version.info(root)
                self.assertEqual((v["commit"], v["tag"], v["commits_after"], v["dirty"]),
                                 (None, None, None, None))
                self.assertEqual(v["text"], "10km 0.2.0 (revision unavailable)")

    def test_without_git(self):  # R396
        with mock.patch.dict(os.environ, {"PATH": self.tmp}):
            self.assertEqual(self.info()["text"], "10km 0.2.0 (revision unavailable)")

    def test_git_refuses_the_checkout(self):  # R396: dubious ownership, say
        stub = os.path.join(self.tmp, "stub")
        os.makedirs(stub)
        with open(os.path.join(stub, "git"), "w") as f:
            f.write("#!/bin/sh\necho 'fatal: detected dubious ownership' >&2\nexit 128\n")
        os.chmod(os.path.join(stub, "git"), 0o755)
        with mock.patch.dict(os.environ, {"PATH": stub + os.pathsep + os.environ["PATH"]}):
            v = self.info()
        self.assertEqual((v["commit"], v["text"]), (None, "10km 0.2.0 (revision unavailable)"))

    def test_ignores_the_callers_git_dir(self):  # R396: a hook's GIT_DIR
        other = os.path.join(self.tmp, "other")
        os.makedirs(other)
        self.git("init", "-q", cwd=other)
        sha = self.git("rev-parse", "--short=7", "HEAD")
        with mock.patch.dict(os.environ, {"GIT_DIR": os.path.join(other, ".git")}):
            self.assertEqual(self.info()["commit"], sha)


class TestCommand(unittest.TestCase):
    def test_version_and_dash_dash_version_need_no_loop(self):  # R396
        tmp = tempfile.mkdtemp(prefix="10km-version-cmd-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        env = dict(testenv.clean_env(), **GIT_ENV)  # no LOOP_ROOT
        out = []
        for arg in ("version", "--version"):
            p = subprocess.run([os.path.join(testenv.BIN, "10km"), arg], cwd=tmp, env=env,
                               capture_output=True, text=True, stdin=subprocess.DEVNULL)
            self.assertEqual((p.returncode, p.stderr), (0, ""), arg)
            out.append(p.stdout)
        self.assertEqual(out[0], out[1])
        self.assertRegex(out[0], rf"^10km {__version__} \(([0-9a-f]{{7,}}[^)\n]*|revision unavailable)\)\n$")
        p = subprocess.run([os.path.join(testenv.BIN, "10km"), "version", "--json"], cwd=tmp,
                           env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        self.assertEqual((p.returncode, p.stdout), (1, ""))

    def test_version_is_semantic(self):  # R396
        self.assertRegex(__version__, r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")


class TestReleaseCheck(unittest.TestCase):
    """scripts/check-release, which the image workflow runs on a v* tag (R398)."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="10km-release-")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        os.makedirs(os.path.join(self.root, "tenkm"))

    def write(self, version_line, changelog):
        with open(os.path.join(self.root, "tenkm", "__init__.py"), "w") as f:
            f.write(f'"""tenkm."""\nimport sys\n\n{version_line}\n')
        with open(os.path.join(self.root, "CHANGELOG.md"), "w") as f:
            f.write(changelog)

    def check(self, tag, root=None):
        return subprocess.run([sys.executable, CHECK, tag, root or self.root], capture_output=True,
                              text=True, stdin=subprocess.DEVNULL)

    def test_tag_version_and_changelog_agree(self):  # R398
        for v in ("0.2.0", "10.0.12"):
            self.write(f'__version__ = "{v}"', f"# Changelog\n\n## [{v}] - 2026-12-01\n\n- x\n")
            p = self.check(f"v{v}")
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertIn(f"v{v}", p.stdout)

    def test_refusals(self):  # R398
        cases = (
            ("v0.3.0", '__version__ = "0.2.0"', "## [0.3.0] - 2026-12-01\n", "__version__"),
            ("v0.2.0", '__version__ = "0.2.0"', "## [Unreleased] (0.2.0)\n", "CHANGELOG.md"),
            ("v0.2.0", '__version__ = "0.2.0"', "## [0.2.01]\n", "CHANGELOG.md"),
            ("0.2.0", '__version__ = "0.2.0"', "## [0.2.0]\n", "vX.Y.Z"),
            ("v0.2.0-rc1", '__version__ = "0.2.0"', "## [0.2.0]\n", "vX.Y.Z"),
            ("v0.02.0", '__version__ = "0.02.0"', "## [0.02.0]\n", "leading zeros"),
            ("v01.2.0", '__version__ = "01.2.0"', "## [01.2.0]\n", "leading zeros"),
            ("v0.2.0", "VERSION = 1", "## [0.2.0]\n", "__version__"),
        )
        for tag, line, changelog, word in cases:
            with self.subTest(tag=tag, line=line, changelog=changelog):
                self.write(line, changelog)
                p = self.check(tag)
                self.assertEqual(p.returncode, 1, p.stdout)
                self.assertIn(word, p.stderr)

    def test_this_checkout_has_a_changelog_entry_for_its_version(self):  # R398
        with open(os.path.join(testenv.CODE, "CHANGELOG.md"), encoding="utf-8") as f:
            text = f.read()
        self.assertRegex(text, rf"(?m)^## \[(Unreleased\] \({__version__}\)|{__version__}\])")


class TestWorkflow(unittest.TestCase):
    def test_image_workflow_checks_releases(self):  # R398
        """The image workflow checks a tag (version, CHANGELOG, on main) before the tests
        and publishing, publishes a release as X.Y.Z and `latest`, and main as `main`."""
        with open(os.path.join(testenv.CODE, ".github", "workflows", "image.yml")) as f:
            text = f.read()
        jobs = text[text.index("\njobs:"):]
        release = jobs[jobs.index("\n  release:"):jobs.index("\n  test:")]
        self.assertIn("if: github.ref_type == 'tag'", release)
        self.assertIn('run: python3 scripts/check-release "$GITHUB_REF_NAME"', release)
        self.assertIn("fetch-depth: 0", release)
        self.assertIn('git merge-base --is-ancestor "$GITHUB_SHA" origin/main', release)
        self.assertIn("\n  test:\n    needs: release\n", jobs)
        self.assertIn("\n  image:\n    needs: test\n", jobs)
        self.assertIn('tags: ["v*"]', text)
        self.assertIn("latest=false", text)  # only the explicit rule below sets latest
        self.assertIn("type=raw,value=main,enable={{is_default_branch}}", text)
        self.assertIn("type=raw,value=latest,enable=${{ github.ref_type == 'tag' }}", text)
        self.assertIn("type=semver,pattern={{version}}", text)
        self.assertNotIn("value=latest,enable={{is_default_branch}}", text)


if __name__ == "__main__":
    unittest.main()
