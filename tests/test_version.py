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


CREDENTIALS = 'grep -qiE "extraheader|credential\\.|gh[pousr]_|github_pat_|://[^/]*@"'
WORKFLOW = os.path.join(testenv.CODE, ".github", "workflows", "image.yml")


def workflow():
    with open(WORKFLOW) as f:
        return f.read()


def job(text, name):
    """A job's text in image.yml: from `  <name>:` to the next job or the end."""
    start = text.index(f"\n  {name}:\n")
    nxt = re.search(r"\n  [\w-]+:\n", text[start + 1:])
    return text[start:start + 1 + nxt.start()] if nxt else text[start:]


def step(text, name):
    """A step's `run: |` script, by its name or id, dedented."""
    at = text.index(name)
    rest = text[at:]
    body = rest[rest.index("run: |") + len("run: |"):]
    lines = []
    for line in body.splitlines()[1:]:
        if line.strip().startswith("- ") or (line.strip() and not line.startswith(" " * 10)):
            break
        lines.append(line[10:])
    return "\n".join(lines)


class Repo:
    """A temporary git repo for the workflow's scripts, with 10km's scripts/."""

    def __init__(self, case):
        self.path = tempfile.mkdtemp(prefix="10km-wf-")
        case.addCleanup(shutil.rmtree, self.path, ignore_errors=True)
        os.makedirs(self.path + ".tmp")   # RUNNER_TEMP
        case.addCleanup(shutil.rmtree, self.path + ".tmp", ignore_errors=True)
        self.env = dict(os.environ, **GIT_ENV)
        self.n = 0
        self.git("init", "-q")
        self.git("symbolic-ref", "HEAD", "refs/heads/main")
        shutil.copytree(os.path.join(testenv.CODE, "scripts"), os.path.join(self.path, "scripts"))

    def git(self, *args):
        return subprocess.run(["git", "-C", self.path, *args], check=True, env=self.env,
                              capture_output=True, text=True).stdout.strip()

    def release(self, version, changelog=None, tag=True):
        """A commit with __version__ and CHANGELOG.md, tagged v<version>."""
        os.makedirs(os.path.join(self.path, "tenkm"), exist_ok=True)
        with open(os.path.join(self.path, "tenkm", "__init__.py"), "w") as f:
            f.write(f'__version__ = "{version}"\n')
        with open(os.path.join(self.path, "CHANGELOG.md"), "w") as f:
            f.write(f"## [{changelog or version}] - 2026-12-01\n")
        self.n += 1
        date = f"@{1795000000 + 60 * self.n} +0000"
        self.git("add", ".")
        subprocess.run(["git", "-C", self.path, "commit", "-q", "-m", version], check=True,
                       env=dict(self.env, GIT_COMMITTER_DATE=date, GIT_AUTHOR_DATE=date))
        if tag:
            self.git("tag", f"v{version}")
        return self.git("rev-parse", "HEAD")

    def newest(self):
        return subprocess.run([os.path.join(testenv.CODE, "scripts", "newest-release"), self.path],
                              env=self.env, capture_output=True, text=True, check=True).stdout

    def run(self, script, **env):
        out = self.path + ".out"
        open(out, "w").close()
        p = subprocess.run(["bash", "-e", "-c", script], cwd=self.path, capture_output=True, text=True,
                           env=dict(self.env, GITHUB_OUTPUT=out, RUNNER_TEMP=self.path + ".tmp", **env))
        return p, testenv.read(out)


class TestWorkflow(unittest.TestCase):
    def test_image_workflow_checks_releases(self):  # R398
        """The image workflow checks a tag (version, CHANGELOG, on main) before the tests
        and publishing, publishes a release as X.Y.Z (and latest if newest), main as
        `main`; what it pushes comes from the smoke-tested build's cache."""
        text = workflow()
        release = job(text, "release")
        self.assertIn("if: github.ref_type == 'tag'", release)
        self.assertIn('run: python3 scripts/check-release "$GITHUB_REF_NAME"', release)
        self.assertIn("fetch-depth: 0", release)
        self.assertIn('git merge-base --is-ancestor "$GITHUB_SHA" origin/main', release)
        self.assertIn("\n  test:\n    needs: release\n", text)
        image = job(text, "image")
        self.assertIn("\n  image:\n    needs: test\n", image)
        self.assertIn('tags: ["v*"]', text)
        self.assertIn("latest=false", image)  # only the explicit rule below sets latest
        self.assertIn("type=raw,value=main,enable={{is_default_branch}}", image)
        self.assertIn("type=raw,value=latest,enable=${{ steps.newest.outputs.latest == 'true' }}", image)
        self.assertIn("type=semver,pattern={{version}}", image)
        self.assertNotIn("value=latest,enable={{is_default_branch}}", image)
        smoke, push = image.split("- name: Build and push")
        self.assertIn("cache-to: type=gha,mode=max", smoke)
        self.assertIn("no-cache: ${{ github.event_name == 'schedule' }}", smoke)
        self.assertIn("cache-from: type=gha", push)
        self.assertNotIn("no-cache", push)
        self.assertNotIn("pull: true", push)

    def test_a_release_builds_main_as_the_release(self):  # R396
        image = job(workflow(), "image")
        self.assertIn("if: github.ref_type == 'tag'\n        run: git branch -f main HEAD", image)
        self.assertIn("git branch -f main HEAD", job(workflow(), "rebuild-release"))

    def test_the_smoke_test_checks_the_version_and_credentials(self):  # R396 R398
        """Both smoke steps: `10km version` must succeed, print something and know its
        commit (rebuild-release skips it for a release without it, v0.1.0); no git
        credentials in the image's .git/config."""
        for name, check in (("image", 'VERSION_CHECK: "yes"'),
                            ("rebuild-release", "VERSION_CHECK: ${{ steps.release.outputs.version_check }}")):
            with self.subTest(job=name):
                text = job(workflow(), name)
                self.assertIn(check, text)
                self.assertIn('v=$(/opt/10km/bin/10km version) && [ -n "$v" ] ||', text)
                self.assertIn('case "$v" in *"(unknown)"*)', text)
                self.assertIn("git -C /opt/10km config --includes --list --show-origin", text)
                self.assertEqual(text.count(CREDENTIALS), 2, text)   # the image, and the build context
                self.assertIn("git config --local --includes --list --show-origin", text)
        self.assertIn('echo "version_check=$([ -f tenkm/version.py ] && echo yes || echo no)"',
                      job(workflow(), "rebuild-release"))

    def test_no_token_in_the_checkouts(self):  # R398: .git ships in the image
        """Every checkout of every workflow is without persisted credentials
        (actions/checkout would write the job's token into .git/config, which COPY puts
        in the image); the one fetch that needs it gets it through git's GIT_CONFIG_*
        environment, not argv or a config file, on a copy of .git."""
        folder = os.path.dirname(WORKFLOW)
        for name in sorted(os.listdir(folder)):
            with self.subTest(workflow=name), open(os.path.join(folder, name)) as f:
                text = f.read()
                self.assertEqual(text.count("uses: actions/checkout@"), text.count("persist-credentials: false"))
        with open(os.path.join(testenv.CODE, "scripts", "still-newest")) as f:
            script = f.read()
        self.assertIn("GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=http.https://github.com/.extraheader", script)
        code = [line for line in script.splitlines() if not line.lstrip().startswith("#")]
        self.assertFalse([line for line in code if "git config" in line or " -c " in line])

    def test_newest_release_skips_stray_tags(self):  # R398
        """scripts/newest-release: the highest vX.Y.Z (semver order) on origin/main that
        passes check-release where it has it; not a pre-release, a leading zero, a tag
        off main or one whose __version__ or CHANGELOG disagree."""
        r = Repo(self)
        self.assertEqual(r.newest(), "")          # no main ref, no tags
        r.release("0.1.0")
        r.release("0.2.0")
        r.release("0.9.3")
        r.release("0.10.0")
        for stray in ("v1.0.0-rc1", "v01.0.0", "loop-tag"):
            r.git("tag", stray)
        r.release("0.11.0", changelog="0.10.0")   # its CHANGELOG has no 0.11.0 section
        r.git("tag", "v0.12.0", "v0.10.0")        # __version__ 0.10.0
        r.git("update-ref", "refs/remotes/origin/main", "HEAD")
        r.git("switch", "-q", "-c", "side")
        r.release("0.20.0")                       # not on main
        r.git("switch", "-q", "main")
        self.assertEqual(r.newest(), "v0.10.0\n")
        os.remove(os.path.join(r.path, "scripts", "check-release"))   # a tag without the check
        r.git("rm", "-q", "--cached", "scripts/check-release")
        r.release("0.13.0", changelog="none")
        r.git("update-ref", "refs/remotes/origin/main", "HEAD")
        shutil.copy(os.path.join(testenv.CODE, "scripts", "check-release"), os.path.join(r.path, "scripts"))
        self.assertEqual(r.newest(), "v0.13.0\n")   # no check-release in it: not checked

    def test_latest_only_for_the_newest_release(self):  # R398
        """The image job's `newest` step: latest only on a tag that is the remote's
        newest release now, checked by scripts/still-newest right before pushing."""
        r, origin = self.with_origin()
        for v in ("0.1.0", "0.2.0", "0.9.3", "0.10.0"):
            r.release(v)
        r.git("push", "-q", "origin", "main:refs/heads/main", "--tags")
        script = step(job(workflow(), "image"), "id: newest")
        for ref_type, name, want in (("tag", "v0.10.0", "true"), ("tag", "v0.9.3", "false"),
                                     ("tag", "v0.2.0", "false"), ("branch", "main", "false")):
            with self.subTest(name=name):
                p, out = r.run(script, GITHUB_REF_TYPE=ref_type, GITHUB_REF_NAME=name)
                self.assertEqual((p.returncode, out), (0, f"latest={want}\n"), p.stderr)

    def with_origin(self):
        """A Repo with a bare `origin` remote."""
        r = Repo(self)
        origin = tempfile.mkdtemp(prefix="10km-wf-origin-")
        self.addCleanup(shutil.rmtree, origin, ignore_errors=True)
        r.git("init", "-q", "--bare", origin)
        r.git("remote", "add", "origin", origin)
        return r, origin

    def test_still_newest_leaves_the_checkout_alone(self):  # R398
        """scripts/still-newest fetches the remote's tags and main into a copy of .git:
        a release tagged meanwhile is seen, and the checkout (the build context) keeps
        its refs, tags and config."""
        r, origin = self.with_origin()
        tag = r.release("0.2.0")
        r.git("push", "-q", "origin", "main:refs/heads/main", "v0.2.0")
        still = os.path.join(r.path, "scripts", "still-newest")
        p, out = r.run(f"{still} v0.2.0")
        self.assertEqual((out, p.returncode), ("latest=true\n", 0), p.stderr)
        r.git("switch", "-q", "-c", "later")       # v0.3.0, released by someone else
        r.release("0.3.0")
        r.git("push", "-q", "origin", "later:refs/heads/main", "v0.3.0")
        r.git("tag", "-d", "v0.3.0")
        r.git("switch", "-q", "main")
        r.git("branch", "-D", "later")
        r.git("update-ref", "refs/remotes/origin/main", tag)
        before = (r.git("for-each-ref"), r.git("config", "--list", "--local"))
        p, out = r.run(f"{still} v0.2.0", GITHUB_TOKEN="t0ken")
        self.assertEqual((out, p.returncode), ("latest=false\n", 0), p.stderr)
        self.assertEqual((r.git("for-each-ref"), r.git("config", "--list", "--local")), before)
        self.assertNotIn("t0ken", testenv.read(os.path.join(r.path, ".git", "config")))
        r.git("remote", "set-url", "origin", os.path.join(r.path, "no-such-remote"))
        p, out = r.run(f"{still} v0.2.0")   # a failed fetch: no latest, and the push goes on
        self.assertEqual((out, p.returncode), ("latest=false\n", 0), p.stderr)
        self.assertIn("::warning::still-newest: fetching the remote's tags and main failed", p.stdout)

    def test_the_weekly_run_rebuilds_the_newest_release(self):  # R398
        """rebuild-release, on the schedule, not waiting for main's build: checks out the
        newest release, checks it, sets main to it, smoke-tests a no-cache build, and
        pushes that build (its cache) as X.Y.Z, with labels, and latest only if it is
        still the newest when it pushes."""
        text = workflow()
        rebuild = job(text, "rebuild-release")
        self.assertIn("if: github.event_name == 'schedule'", rebuild)
        self.assertIn("needs: release\n", rebuild)
        self.assertNotIn("needs: image", rebuild)
        smoke, push = rebuild.split("- name: Build and push")
        self.assertIn("no-cache: true", smoke)
        self.assertIn("cache-to: type=gha,mode=max,scope=release", smoke)
        self.assertIn("cache-from: type=gha,scope=release", push)
        self.assertNotIn("no-cache", push)
        self.assertIn("labels: ${{ steps.meta.outputs.labels }}", push)
        self.assertIn("persist-credentials: false", rebuild)
        self.assertIn("type=raw,value=${{ steps.release.outputs.version }}", rebuild)
        self.assertIn("type=raw,value=latest,enable=${{ steps.newest.outputs.latest == 'true' }}", rebuild)

        r = Repo(self)
        check = step(rebuild, "id: release")
        p, out = r.run(check)
        self.assertEqual((p.returncode, out), (0, ""), p.stderr)   # no release: nothing to do
        self.assertIn("::warning::no release to rebuild", p.stdout)
        tag = r.release("0.2.0")
        r.release("0.3.0-dev", tag=False)          # main moves on
        r.git("update-ref", "refs/remotes/origin/main", "HEAD")
        p, out = r.run(check)
        self.assertEqual((p.returncode, out), (0, f"tag=v0.2.0\nversion=0.2.0\nsha={tag}\n"
                                                  "version_check=no\n"), p.stderr)   # no tenkm/version.py
        self.assertEqual(r.git("rev-parse", "refs/heads/main"), tag)   # the release's main

        # Then the still-newest step, for real, with the scripts the first step copied.
        origin = tempfile.mkdtemp(prefix="10km-wf-origin-")
        self.addCleanup(shutil.rmtree, origin, ignore_errors=True)
        r.git("init", "-q", "--bare", origin)
        r.git("remote", "add", "origin", origin)
        r.git("push", "-q", "origin", "refs/remotes/origin/main:refs/heads/main", "v0.2.0")
        still = re.search(r"id: newest\n.*?\n        run: '([^\n]*)'\n", rebuild, re.S).group(1)
        self.assertEqual(still, '"$RUNNER_TEMP/scripts/still-newest" "$TAG"')
        p, out = r.run(still, TAG="v0.2.0")
        self.assertEqual((p.returncode, out), (0, "latest=true\n"), p.stderr + p.stdout)
        self.assertIn("org.opencontainers.image.revision=${{ steps.release.outputs.sha }}", rebuild)
        self.assertIn("org.opencontainers.image.version=${{ steps.release.outputs.version }}", rebuild)


class TestImage(GitCase):
    def test_a_release_build_gets_a_local_main(self):  # R396
        """A tag build's checkout (detached at the tag, origin/main past it, no main):
        the workflow sets main to the release, and the Dockerfile's step leaves it, so a
        `10km create` clone (git copies only branches) has local/main at the release, and
        the loop's version is the tag's. Without the workflow's step, the Dockerfile's
        gives it origin/main."""
        with open(os.path.join(testenv.CODE, "Dockerfile")) as f:
            step = re.search(r"(?m)^RUN cd /opt/10km && (.*)$", f.read()).group(1)
        tag = self.commit("release")
        self.commit("after the release")
        ci = os.path.join(self.tmp, "ci")
        self.git("clone", "-q", self.repo, ci, cwd=self.tmp)
        self.git("switch", "-q", "--detach", tag, cwd=ci)
        self.git("branch", "-D", "main", cwd=ci)
        bare = os.path.join(self.tmp, "bare")
        self.git("clone", "-q", self.repo, bare, cwd=self.tmp)
        self.git("switch", "-q", "--detach", tag, cwd=bare)
        subprocess.run(["git", "-C", bare, "branch", "-D", "main"], capture_output=True)  # if any
        subprocess.run(["sh", "-c", step], cwd=bare, check=True, capture_output=True)
        self.assertNotEqual(self.git("rev-parse", "--short=7", "refs/heads/main", cwd=bare), tag)  # main's tip
        self.git("branch", "-f", "main", "HEAD", cwd=ci)   # the workflow's step for a tag
        for _ in range(2):  # safe to run again
            subprocess.run(["sh", "-c", step], cwd=ci, check=True, capture_output=True)
        self.assertEqual(self.git("rev-parse", "--abbrev-ref", "HEAD", cwd=ci), "HEAD")  # still the tag
        self.assertEqual(self.git("rev-parse", "--short=7", "refs/heads/main", cwd=ci), tag)
        loop = os.path.join(self.tmp, "loop-root")
        self.git("clone", "-q", "--origin", "local", ci, loop, cwd=self.tmp)
        self.git("switch", "-q", "-c", "myloop", tag, cwd=loop)
        self.assertEqual(self.git("rev-parse", "--short=7", "refs/remotes/local/main", cwd=loop), tag)
        with mock.patch.object(version, "__version__", "0.2.0"):
            self.assertEqual(version.info(loop)["commit"], tag)


if __name__ == "__main__":
    unittest.main()
