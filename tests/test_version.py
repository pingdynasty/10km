"""10km's version and the code it runs (R396): tenkm.version on temporary git
checkouts, `10km version` and `10km --version`; scripts/check-release and the image
workflow (docs/contributing.md, "Releases")."""
import os
import re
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
        self.git("symbolic-ref", "HEAD", "refs/heads/main")
        self.commit("first")

    def git(self, *args, cwd=None):
        return subprocess.run(["git", "-C", cwd or self.repo, *args], check=True,
                              capture_output=True, text=True).stdout.strip()

    def commit(self, message, name="file"):
        """A commit, each a minute after the last (committer dates order main refs)."""
        self.clock = getattr(self, "clock", 0) + 60
        with open(os.path.join(self.repo, name), "a") as f:
            f.write(message + "\n")
        self.git("add", name)
        date = f"@{1795000000 + self.clock} +0000"
        with mock.patch.dict(os.environ, {"GIT_COMMITTER_DATE": date, "GIT_AUTHOR_DATE": date}):
            self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "--short=7", "HEAD")

    def info(self, tenkm="0.2.0"):
        with mock.patch.object(version, "__version__", tenkm):
            return version.info(self.repo)


class TestRevision(GitCase):
    def test_a_checkout_on_main_is_its_head(self):  # R396
        self.git("branch", "-M", "main")
        sha = self.commit("second")
        self.assertEqual(self.info(), {"tenkm": "0.2.0", "commit": sha,
                                       "text": f"10km 0.2.0 ({sha})"})
        with open(os.path.join(self.repo, "file"), "a") as f:
            f.write("edit\n")   # local changes aren't shown
        self.assertEqual(self.info()["text"], f"10km 0.2.0 ({sha})")

    def test_a_loop_branch_shows_the_main_commit_it_includes(self):  # R396
        """As in a loop: central/loop on the loop's branch, its own commits and a
        merge of a later main; `main` locally behind the remote's (`local/main`)."""
        self.git("branch", "-M", "main")
        first = self.git("rev-parse", "--short=7", "HEAD")
        self.git("switch", "-q", "-c", "myloop")
        self.git("config", "tenkm.defaultBranch", "myloop")  # the loop's configured branch
        self.commit("loop.env", "loop.env")
        self.assertEqual(self.info()["commit"], first)
        self.git("switch", "-q", "main")
        later = self.commit("10km update")
        newest = self.commit("10km update not merged yet")
        self.git("update-ref", "refs/remotes/local/main", "HEAD")
        self.git("reset", "-q", "--hard", first)   # local main stays behind
        self.git("switch", "-q", "myloop")
        self.git("merge", "-q", "--no-edit", later)
        self.commit("loop work", "loop.env")
        self.assertEqual(self.info()["commit"], later)
        self.assertNotEqual(later, newest)

    def test_without_a_main_ref_unknown(self):  # R396: HEAD may not be on main
        self.git("branch", "-M", "trunk")
        self.assertEqual(self.info()["text"], "10km 0.2.0 (unknown)")
        self.git("switch", "-q", "--detach")    # as a release image's checkout, without main
        self.git("update-ref", "refs/remotes/origin/trunk", "HEAD")
        self.assertIsNone(self.info()["commit"])
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")   # any remote's main will do
        self.assertEqual(self.info()["commit"], self.git("rev-parse", "--short=7", "HEAD"))

    def test_the_newest_main_ref_by_date(self):  # R396
        """Several main refs (local, origin, a fork): the newest merge base by committer
        date, whatever the refs' names sort as."""
        self.git("branch", "-M", "main")
        old = self.git("rev-parse", "HEAD")
        new = self.commit("newer")
        self.git("update-ref", "refs/remotes/aaa/main", "HEAD")
        self.git("update-ref", "refs/remotes/zzz/main", old)
        self.git("update-ref", "refs/heads/main", old)
        self.git("switch", "-q", "--detach", "refs/remotes/aaa/main")
        self.assertEqual(self.info()["commit"], new)

    def test_no_commits_is_unknown(self):  # R396
        empty = os.path.join(self.tmp, "empty")
        os.makedirs(empty)
        self.git("init", "-q", cwd=empty)
        with mock.patch.object(version, "__version__", "0.2.0"):
            self.assertEqual(version.info(empty)["text"], "10km 0.2.0 (unknown)")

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
                self.assertIsNone(v["commit"])
                self.assertEqual(v["text"], "10km 0.2.0 (unknown)")

    def test_without_git(self):  # R396
        with mock.patch.dict(os.environ, {"PATH": self.tmp}):
            self.assertEqual(self.info()["text"], "10km 0.2.0 (unknown)")

    def test_git_refuses_the_checkout(self):  # R396: dubious ownership, say
        stub = os.path.join(self.tmp, "stub")
        os.makedirs(stub)
        with open(os.path.join(stub, "git"), "w") as f:
            f.write("#!/bin/sh\necho 'fatal: detected dubious ownership' >&2\nexit 128\n")
        os.chmod(os.path.join(stub, "git"), 0o755)
        with mock.patch.dict(os.environ, {"PATH": stub + os.pathsep + os.environ["PATH"]}):
            v = self.info()
        self.assertEqual((v["commit"], v["text"]), (None, "10km 0.2.0 (unknown)"))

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
        self.assertRegex(out[0], rf"^10km {__version__} \(([0-9a-f]{{7}}|unknown)\)\n$")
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
        self.assertIn("type=raw,value=latest,enable=${{ steps.newest.outputs.latest == 'true' }}", text)
        self.assertIn("type=semver,pattern={{version}}", text)
        self.assertNotIn("value=latest,enable={{is_default_branch}}", text)

    def test_latest_only_for_the_highest_release_tag(self):  # R398
        """The workflow's `newest` step, run on tags: true only for the highest vX.Y.Z."""
        with open(os.path.join(testenv.CODE, ".github", "workflows", "image.yml")) as f:
            text = f.read()
        step = text[text.index("id: newest"):]
        script = step[step.index("run: |") + len("run: |"):step.index("- id: meta")]
        script = "\n".join(line.strip() for line in script.splitlines() if line.strip())
        tmp = tempfile.mkdtemp(prefix="10km-newest-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        env = dict(os.environ, **GIT_ENV)
        subprocess.run(["git", "init", "-q", tmp], check=True, env=env)
        subprocess.run(["git", "-C", tmp, "commit", "-q", "--allow-empty", "-m", "x"], check=True, env=env)
        for tag in ("v0.1.0", "v0.2.0", "v0.10.0", "v0.9.3", "v1.0.0-rc1", "v01.0.0", "loop-tag"):
            subprocess.run(["git", "-C", tmp, "tag", tag], check=True, env=env)
        shutil.copytree(os.path.join(testenv.CODE, "scripts"), os.path.join(tmp, "scripts"))
        p = subprocess.run([os.path.join(testenv.CODE, "scripts", "newest-release"), tmp], env=env,
                           capture_output=True, text=True, check=True)
        self.assertEqual(p.stdout, "v0.10.0\n")   # semver order; no pre-releases, no leading zeros
        out = os.path.join(tmp, "out")
        for ref_type, name, want in (("tag", "v0.10.0", "true"), ("tag", "v0.9.3", "false"),
                                     ("tag", "v0.2.0", "false"), ("branch", "main", "false")):
            with self.subTest(name=name):
                open(out, "w").close()
                subprocess.run(["bash", "-c", script], cwd=tmp, check=True, env=dict(
                    env, GITHUB_REF_TYPE=ref_type, GITHUB_REF_NAME=name, GITHUB_OUTPUT=out))
                self.assertEqual(testenv.read(out), f"latest={want}\n")

    def test_the_weekly_run_rebuilds_the_newest_release(self):  # R398
        """rebuild-release, on the schedule only, after main's image: checks out the
        highest vX.Y.Z tag, checks it is on main and agrees with __version__ and
        CHANGELOG.md, then builds without cache, smoke-tests, and pushes X.Y.Z and latest."""
        with open(os.path.join(testenv.CODE, ".github", "workflows", "image.yml")) as f:
            text = f.read()
        job = text[text.index("\n  rebuild-release:"):]
        self.assertIn("if: github.event_name == 'schedule'", job)
        self.assertIn("needs: image", job)
        self.assertIn("fetch-depth: 0", job)
        self.assertIn("Smoke test", job)
        self.assertEqual(job.count("no-cache: true"), 2)
        self.assertIn("${{ env.IMAGE }}:${{ steps.release.outputs.version }}\n", job)
        self.assertIn("${{ env.IMAGE }}:latest\n", job)
        self.assertIn("no-cache: ${{ github.event_name == 'schedule' }}", text)   # main's weekly build too
        step = job[job.index("id: release"):]
        script = step[step.index("run: |") + len("run: |"):step.index("- uses: docker/setup-qemu-action")]
        script = "\n".join(line.strip() for line in script.splitlines() if line.strip())
        tmp = tempfile.mkdtemp(prefix="10km-rebuild-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        env = dict(os.environ, **GIT_ENV)

        def git(*args):
            subprocess.run(["git", "-C", tmp, *args], check=True, env=env, capture_output=True)

        def run():
            out = os.path.join(tmp, "..", os.path.basename(tmp) + ".out")
            open(out, "w").close()
            p = subprocess.run(["bash", "-e", "-c", script], cwd=tmp, env=dict(env, GITHUB_OUTPUT=out),
                               capture_output=True, text=True)
            return p, testenv.read(out)

        git("init", "-q")
        git("symbolic-ref", "HEAD", "refs/heads/main")
        shutil.copytree(os.path.join(testenv.CODE, "scripts"), os.path.join(tmp, "scripts"))
        os.makedirs(os.path.join(tmp, "tenkm"))
        with open(os.path.join(tmp, "tenkm", "__init__.py"), "w") as f:
            f.write('__version__ = "0.2.0"\n')
        with open(os.path.join(tmp, "CHANGELOG.md"), "w") as f:
            f.write("## [0.2.0] - 2026-12-01\n")
        git("add", ".")
        git("commit", "-q", "-m", "0.2.0")
        p, out = run()
        self.assertEqual((p.returncode, out), (0, ""), p.stderr)   # no release yet: nothing to rebuild
        git("tag", "v0.2.0")
        git("update-ref", "refs/remotes/origin/main", "HEAD")
        p, out = run()
        self.assertEqual((p.returncode, out), (0, "tag=v0.2.0\nversion=0.2.0\n"), p.stderr)
        git("switch", "-q", "-c", "side")
        with open(os.path.join(tmp, "tenkm", "__init__.py"), "w") as f:
            f.write('__version__ = "0.3.0"\n')
        with open(os.path.join(tmp, "CHANGELOG.md"), "w") as f:
            f.write("## [0.3.0] - 2026-12-08\n")
        git("commit", "-q", "-am", "0.3.0, not on main")
        git("tag", "v0.3.0")
        git("switch", "-q", "main")
        p, out = run()
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("v0.3.0 is not on main", p.stderr)
        git("update-ref", "refs/remotes/origin/main", "v0.3.0")
        git("switch", "-q", "--detach", "v0.2.0")
        git("tag", "-d", "v0.3.0")
        git("tag", "v0.3.0", "HEAD")   # on main, but its __version__ is 0.2.0
        p, out = run()
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("__version__", p.stderr)


class TestImage(GitCase):
    def test_a_release_build_gets_a_local_main(self):  # R396
        """The Dockerfile's step on a tag build's checkout (detached at the tag, with
        origin/main and no main): a local main, which `10km create`'s clone (git clone
        copies only branches) has as local/main, so the loop's version is the tag's."""
        with open(os.path.join(testenv.CODE, "Dockerfile")) as f:
            step = re.search(r"(?m)^RUN cd /opt/10km && (.*)$", f.read()).group(1)
        tag = self.commit("release")
        self.commit("after the release")
        ci = os.path.join(self.tmp, "ci")
        self.git("clone", "-q", self.repo, ci, cwd=self.tmp)
        self.git("switch", "-q", "--detach", tag, cwd=ci)
        self.git("branch", "-D", "main", cwd=ci)
        for _ in range(2):  # safe to run again
            subprocess.run(["sh", "-c", step], cwd=ci, check=True, capture_output=True)
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD", cwd=ci), "HEAD")  # still the tag
        self.git("show-ref", "--verify", "refs/heads/main", cwd=ci)
        loop = os.path.join(self.tmp, "loop-root")
        self.git("clone", "-q", "--origin", "local", ci, loop, cwd=self.tmp)
        self.git("switch", "-q", "-c", "myloop", tag, cwd=loop)
        self.git("show-ref", "--verify", "refs/remotes/local/main", cwd=loop)
        with mock.patch.object(version, "__version__", "0.2.0"):
            self.assertEqual(version.info(loop)["commit"], tag)


if __name__ == "__main__":
    unittest.main()
