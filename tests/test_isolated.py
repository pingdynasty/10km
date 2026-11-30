"""scripts/isolated: runs a command cut off from any live loop (spec-10km-mcp §0
Isolation; §6 isolation gate; M101-M103 in docs/requirements-mcp.md). Each test
builds a fake loop environment (variables, a central/x/bin and a directory with
`msm` and `10km` on PATH) in a temporary directory and runs the script on it as a
subprocess."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: E402  (test config, no caller env: tests/testenv.py)
from testenv import BIN, CODE  # noqa: E402

ISOLATED = os.path.join(CODE, "scripts", "isolated")
LOOP_VARS = ("LOOP_ROOT", "MSM_DB", "USAGE_LOG", "MSM_LOG", "LOOP_SESSION")
PASSED = ("PYTHON39_BIN", "MCP_SDK_PYTHON", "MCP_WHEELS")

# Prints what the command sees: its environment, working directory and whether
# TMPDIR exists.
DUMP = ("import json, os; print(json.dumps({'env': dict(os.environ), 'cwd': os.getcwd(), "
        "'tmp_exists': os.path.isdir(os.environ.get('TMPDIR', ''))}))")


def executable(path, body="#!/bin/sh\nexit 0\n"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(body)
    os.chmod(path, 0o755)


class IsolatedTest(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.central_bin = os.path.join(self.tmp, "loop", "central", "x", "bin")
        executable(os.path.join(self.central_bin, "live-only-tool"))
        self.msm_dir = os.path.join(self.tmp, "tools-msm")
        executable(os.path.join(self.msm_dir, "msm"))
        self.tenkm_dir = os.path.join(self.tmp, "tools-10km")
        executable(os.path.join(self.tenkm_dir, "10km"))
        self.plain_dir = os.path.join(self.tmp, "plain")
        executable(os.path.join(self.plain_dir, "other-tool"))
        self.parent_tmp = os.path.join(self.tmp, "parent-tmp")
        os.mkdir(self.parent_tmp)
        self.base_path = testenv.clean_env().get("PATH", os.defpath)
        self.env = dict(testenv.clean_env())
        self.env.update({v: os.path.join(self.tmp, v.lower()) for v in LOOP_VARS})
        self.env.update({v: f"/opt/{v.lower()}" for v in PASSED})
        self.env["TMPDIR"] = self.parent_tmp
        self.env["PATH"] = os.pathsep.join([self.central_bin, self.msm_dir, self.tenkm_dir,
                                            BIN, self.plain_dir, self.base_path])

    def run_isolated(self, *cmd, env=None, cwd=None):
        return subprocess.run([ISOLATED, *cmd], env=env or self.env, cwd=cwd or self.tmp,
                              capture_output=True, text=True, timeout=testenv.DEADLINE)

    def dump(self, **kw):
        p = self.run_isolated(sys.executable, "-c", DUMP, **kw)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def test_executable_posix_sh(self):
        self.assertTrue(os.access(ISOLATED, os.X_OK))
        with open(ISOLATED) as f:
            self.assertEqual(f.readline().strip(), "#!/bin/sh")

    def test_loop_variables_unset_others_pass_through(self):
        seen = self.dump()
        for v in LOOP_VARS:
            self.assertNotIn(v, seen["env"])
        for v in PASSED:
            self.assertEqual(seen["env"].get(v), self.env[v])
        self.assertEqual(seen["env"].get("LOOP_DEFAULTS"), self.env["LOOP_DEFAULTS"])

    def test_tmpdir_fresh_and_removed(self):
        first, second = self.dump(), self.dump()
        tmp1, tmp2 = first["env"]["TMPDIR"], second["env"]["TMPDIR"]
        self.assertTrue(first["tmp_exists"])
        self.assertNotEqual(tmp1, self.parent_tmp)
        self.assertNotEqual(tmp1, tmp2)
        self.assertFalse(os.path.exists(tmp1))
        self.assertFalse(os.path.exists(tmp2))
        self.assertEqual(os.listdir(self.parent_tmp), [])

    def test_tmpdir_removed_on_failure(self):
        p = self.run_isolated("sh", "-c", 'echo "$TMPDIR"; touch "$TMPDIR/x"; exit 4')
        self.assertEqual(p.returncode, 4)
        self.assertFalse(os.path.exists(p.stdout.strip()))

    def test_path_stripped_own_bin_kept(self):
        path = self.dump()["env"]["PATH"].split(os.pathsep)
        self.assertNotIn(self.central_bin, path)
        self.assertNotIn(self.msm_dir, path)
        self.assertNotIn(self.tenkm_dir, path)
        self.assertIn(BIN, path)
        self.assertIn(self.plain_dir, path)
        self.assertEqual(path.index(BIN) + 1, path.index(self.plain_dir))  # order kept

    def test_central_bin_with_trailing_slash_stripped(self):
        self.env["PATH"] = os.pathsep.join([self.central_bin + "/", self.base_path])
        path = self.dump()["env"]["PATH"].split(os.pathsep)
        self.assertNotIn(self.central_bin + "/", path)

    def test_live_tools_not_found(self):
        p = self.run_isolated("sh", "-c", "command -v live-only-tool || command -v other-tool")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.strip(), os.path.join(self.plain_dir, "other-tool"))
        p = self.run_isolated("sh", "-c", "command -v msm; command -v 10km")
        self.assertEqual(p.stdout.split(), [os.path.join(BIN, "msm"), os.path.join(BIN, "10km")])

    def test_exit_code_propagated(self):
        for code in (0, 1, 3, 42):
            p = self.run_isolated("sh", "-c", f"exit {code}")
            self.assertEqual(p.returncode, code)
        self.assertEqual(self.run_isolated("no-such-command-xyz").returncode, 127)

    def test_arguments_and_cwd_unchanged(self):
        cwd = os.path.join(self.tmp, "work dir")
        os.mkdir(cwd)
        p = self.run_isolated("sh", "-c", 'pwd -P; printf "%s|" "$@"', "sh", "a b", "*", "",
                              cwd=cwd)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout, cwd + "\na b|*||")

    def test_no_command_is_usage_error(self):
        p = self.run_isolated()
        self.assertEqual(p.returncode, 2)
        self.assertIn("usage", p.stderr)

    def test_refuses_when_loop_variable_still_visible(self):
        # A PATH entry whose `env` reports a variable the unset could not remove,
        # standing in for anything that defeats unsetting.
        for var in ("LOOP_ROOT", "MSM_DB"):
            leaky = os.path.join(self.tmp, "leaky-" + var)
            executable(os.path.join(leaky, "env"),
                       f"#!/bin/sh\n/usr/bin/env\necho {var}=/live/loop\n")
            marker = os.path.join(self.tmp, "ran-" + var)
            env = dict(self.env, PATH=os.pathsep.join([leaky, self.base_path]))
            p = self.run_isolated("touch", marker, env=env)
            self.assertEqual(p.returncode, 2)
            self.assertIn(var, p.stderr)
            self.assertIn("refusing", p.stderr)
            self.assertFalse(os.path.exists(marker), "the command must not run")

    def test_refuses_when_environment_cannot_be_checked(self):
        broken = os.path.join(self.tmp, "broken")
        executable(os.path.join(broken, "env"), "#!/bin/sh\nexit 1\n")
        marker = os.path.join(self.tmp, "ran")
        env = dict(self.env, PATH=os.pathsep.join([broken, self.base_path]))
        p = self.run_isolated("touch", marker, env=env)
        self.assertEqual(p.returncode, 2)
        self.assertIn("refusing", p.stderr)
        self.assertFalse(os.path.exists(marker))


if __name__ == "__main__":
    unittest.main()
