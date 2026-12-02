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


class TestWorkflow(unittest.TestCase):
    def test_image_workflow_checks_releases(self):  # R398
        """The image workflow checks a tag (version, CHANGELOG, on main) before the tests
        and publishing; only main and tags publish, one run of a ref at a time."""
        text = workflow()
        self.assertIn('tags: ["v*"]', text)
        release = job(text, "release")
        self.assertIn("if: github.ref_type == 'tag'", release)
        self.assertIn('run: python3 scripts/check-release "$GITHUB_REF_NAME"', release)
        self.assertIn("fetch-depth: 0", release)
        self.assertIn('git merge-base --is-ancestor "$GITHUB_SHA" origin/main', release)
        self.assertIn("\n  test:\n    needs: release\n    uses: ./.github/workflows/test.yml\n", text)
        with open(os.path.join(os.path.dirname(WORKFLOW), "test.yml")) as f:
            self.assertIn("\n  workflow_call:", f.read())
        image = job(text, "image")
        self.assertIn("\n  image:\n    needs: test\n", image)
        self.assertIn("if: github.ref == 'refs/heads/main' || github.ref_type == 'tag'", image)
        self.assertIn("concurrency:\n  group: image-${{ github.ref }}\n  cancel-in-progress: false\n", text)

    def test_tags(self):  # R398
        """X.Y.Z, sha-* and latest for a pushed release tag (a manual run on a tag: no
        latest), main and sha-* for main; no weekly rebuild, no other job, no fetch (a tag
        checkout's tag is lightweight: `git fetch --tags` refuses it)."""
        text = workflow()
        self.assertNotIn("schedule:", text)
        self.assertNotIn("\n  rebuild-release:\n", text)
        self.assertNotIn("git fetch", text)
        self.assertEqual(re.findall(r"(?m)^  ([\w-]+):$", text[text.index("\njobs:\n"):]),
                         ["release", "test", "image"])
        image = job(text, "image")
        self.assertIn("IMAGE: ghcr.io/${{ github.repository_owner }}/10km", text)
        self.assertIn("images: ${{ env.IMAGE }}", image)
        self.assertIn("latest=false", image)  # only the explicit rule below sets latest
        self.assertIn("type=raw,value=main,enable={{is_default_branch}}", image)
        self.assertIn("type=semver,pattern={{version}}", image)
        self.assertIn("type=sha", image)
        self.assertIn("type=raw,value=latest,enable=${{ github.event_name == 'push' && github.ref_type == 'tag' }}",
                      image)
        self.assertEqual(image.count("value=latest"), 1)

    def test_image_name_in_lower_case(self):
        script = re.search(r"- name: Image name in lower case\n(?:        #[^\n]*\n)*        shell: bash\n"
                           r"        run: ([^\n]*)\n", job(workflow(), "image")).group(1)
        tmp = tempfile.mkdtemp(prefix="10km-wf-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        out = os.path.join(tmp, "env")
        p = self.bash(script, dict(os.environ, IMAGE="ghcr.io/Alice/10km", GITHUB_ENV=out))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(testenv.read(out), "IMAGE=ghcr.io/alice/10km\n")

    def test_the_tested_build_is_pushed_by_digest_then_tagged(self):  # R398
        """The smoke test runs on a build whose cache the push reuses (no new pull, no
        no-cache); the push is by digest, with no tags; the layer check, then the tags."""
        image = job(workflow(), "image")
        smoke, push = image.split("- name: Build and push by digest")
        self.assertIn("load: true", smoke)
        self.assertIn("cache-to: type=gha,mode=max", smoke)
        self.assertNotIn("no-cache", smoke)
        self.assertNotIn("push=true", smoke)
        self.assertNotIn("push: true", smoke)
        self.assertIn("cache-from: type=gha", push)
        self.assertNotIn("no-cache", push)
        self.assertNotIn("pull: true", push)
        self.assertIn("outputs: type=image,name=${{ env.IMAGE }},push-by-digest=true,name-canonical=true,push=true",
                      push)
        self.assertIn("labels: ${{ steps.meta.outputs.labels }}", push)
        self.assertNotIn("tags: ${{", push)
        self.assertLess(push.index("The pushed amd64 image is the tested one"), push.index("Tag the pushed image"))
        self.assertLess(smoke.index("- name: Smoke test"), smoke.index("docker/login-action"))

    def test_a_release_builds_main_as_the_release(self):  # R396
        self.assertIn("if: github.ref_type == 'tag'\n        run: git branch -f main HEAD", job(workflow(), "image"))

    def test_the_smoke_test_checks_the_version_and_credentials(self):  # R396 R398
        """The smoke step: the smoke test and scenarios in the image; `10km version` must
        succeed, print something and know its commit; no git credentials in the image's
        .git/config, nor in the build context's."""
        text = job(workflow(), "image")
        smoke = step(text, "- name: Smoke test")
        self.assertIn("/opt/10km/tests/smoke.sh", smoke)
        self.assertIn("python3 -m unittest tests/test_scenarios.py", smoke)
        self.assertIn('v=$(/opt/10km/bin/10km version) && [ -n "$v" ] ||', smoke)
        self.assertIn('case "$v" in *"(unknown)"*)', smoke)
        self.assertIn("git -C /opt/10km config --includes --list --show-origin", smoke)
        self.assertEqual(text.count(CREDENTIALS), 2, text)   # the image, and the build context
        self.assertIn("git config --local --includes --list --show-origin", text)

    def stub_docker(self):
        """A stand-in `docker` on PATH: `image inspect` prints $TESTED, `buildx imagetools
        inspect` $PUSHED_LAYERS (linux/amd64's), `buildx imagetools create` appends its
        argv to $CALLS."""
        tmp = tempfile.mkdtemp(prefix="10km-wf-docker-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        with open(os.path.join(tmp, "docker"), "w") as f:
            f.write('#!/bin/sh\ncase "$1 $2 $3" in\n'
                    '  "image inspect "*) echo "$TESTED";;\n'
                    '  "buildx imagetools inspect") echo "$PUSHED_LAYERS";;\n'
                    '  "buildx imagetools create") shift 3; printf "%s\\n" "$@" >> "$CALLS";;\n'
                    '  *) exit 2;;\nesac\n')
        os.chmod(os.path.join(tmp, "docker"), 0o755)
        return dict(os.environ, PATH=tmp + os.pathsep + os.environ.get("PATH", ""), CALLS=os.path.join(tmp, "calls"),
                    PUSHED="ghcr.io/alice/10km@sha256:" + "c" * 64)

    def bash(self, script, env):
        """A step's script as GitHub runs a step with `shell: bash`: bash -eo pipefail
        (its default, without `shell`, is bash -e)."""
        return subprocess.run(["bash", "-eo", "pipefail", "-c", script], capture_output=True, text=True,
                              env=env, stdin=subprocess.DEVNULL)

    def test_the_pushed_image_is_checked_against_the_tested_one(self):  # R398
        """The pushed linux/amd64 image's diff_ids must be 10km:smoke's."""
        after = job(workflow(), "image").split("- name: Build and push by digest")[1]
        self.assertIn("PUSHED: ${{ env.IMAGE }}@${{ steps.push.outputs.digest }}", after)
        script = step(after, "- name: The pushed amd64 image is the tested one")
        for name in ("The pushed amd64 image is the tested one", "Tag the pushed image"):
            rest = after[after.index(name):]
            self.assertIn("\n        shell: bash", rest[:rest.index("run: |")])
        env = self.stub_docker()
        a, b = '"sha256:' + "a" * 64 + '"', '"sha256:' + "b" * 64 + '"'

        def run(tested, pushed):
            return self.bash(script, dict(env, TESTED=tested, PUSHED_LAYERS=pushed))
        self.assertEqual(run(f"[{a},{b}]", f"[{a},{b}]").returncode, 0)
        for tested, pushed in ((f"[{a},{b}]", f"[{a}]"), (f"[{a},{b}]", f"[{b},{a}]"),
                               ("", "null")):   # nothing to compare: a failure, said
            with self.subTest(tested=tested, pushed=pushed):
                p = run(tested, pushed)
                self.assertEqual(p.returncode, 1)
                self.assertIn("other layers than the smoke-tested 10km:smoke", p.stderr)

    def test_the_tags_are_added_to_the_pushed_digest(self):  # R398
        script = step(job(workflow(), "image"), "- name: Tag the pushed image")
        env = self.stub_docker()
        tags = "ghcr.io/alice/10km:0.2.0\nghcr.io/alice/10km:sha-1234567\nghcr.io/alice/10km:latest\n"
        p = self.bash(script, dict(env, TAGS=tags))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(testenv.read(env["CALLS"]).split("\n"),
                         ["-t", "ghcr.io/alice/10km:0.2.0", "-t", "ghcr.io/alice/10km:sha-1234567",
                          "-t", "ghcr.io/alice/10km:latest", env["PUSHED"], ""])
        p = self.bash(script, dict(env, TAGS=""))
        self.assertEqual(p.returncode, 1)
        self.assertIn("no tags", p.stderr)

    def test_no_token_in_the_checkouts(self):  # R398: .git ships in the image
        """Every checkout of every workflow is without persisted credentials
        (actions/checkout would write the job's token into .git/config, which COPY puts
        in the image)."""
        folder = os.path.dirname(WORKFLOW)
        for name in sorted(os.listdir(folder)):
            with self.subTest(workflow=name), open(os.path.join(folder, name)) as f:
                text = f.read()
                self.assertEqual(text.count("uses: actions/checkout@"), text.count("persist-credentials: false"))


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
