"""Operator tools (GOALS DEL5): `10km doctor` and `10km launch-test`, and agents'
`gate`, run as subprocesses against a temporary loop (ScriptLoop). R28 (launcher and
agent commands), R34 (worker and validation gates)."""
import glob
import json
import os
import shlex
import shutil
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: E402  (test config, no caller env: tests/testenv.py)
from test_scripts import ScriptCase  # noqa: E402
from tenkm import doctor, gitutil  # noqa: E402


def snapshot(root):
    """Every path under root with its size and mtime: what a read-only run must keep."""
    out = {}
    for d, _, files in os.walk(root):
        for f in files:
            p = os.path.join(d, f)
            try:
                st = os.lstat(p)
            except FileNotFoundError:
                continue
            out[p] = (st.st_size, st.st_mtime_ns)
    return out


class OperatorCase(ScriptCase):
    def tenkm(self, *args, **env):
        return self.loop.run("10km", *args, env=dict({"TMPDIR": self.tmp}, **env))

    def lines(self, p):
        """{check name: (ok, detail)} from doctor's output; ok is "warn" for a
        warning."""
        out = {}
        for line in p.stdout.splitlines():
            status, rest = line.split(" ", 1)
            name, _, detail = rest.strip().partition(": ")
            out[name] = ("warn" if status == "warn" else status == "ok", detail)
        return out


class TestCommandWord(unittest.TestCase):
    """doctor checks a command's first real word, after NAME=value assignments; one
    holding a shell expansion it can't resolve is skipped, not failed (R34)."""

    def test_first_word_after_assignments(self):
        cases = {
            "make test": "make",
            "A=1 B='x y' ./run.sh --x": "./run.sh",
            "X=$(realpath ../a) cmd": "cmd",
            'X="$(echo ")" ../b)" Y=`pwd` cmd arg': "cmd",
            "X=$(echo $((1 + 2))) cmd": "cmd",
            "X=${A:-a b} cmd": "cmd",
            '"my prog" x': "my prog",
            "cd sub && make": "cd",
            "make # a comment": "make",
            "$(command -v make) test": "$(command -v make)",
            "X=1 `which cc` x.c": "`which cc`",
            "${CC:-cc} x.c": "${CC:-cc}",
            '"$PYTHON" -m x': '"$PYTHON"',
            "X=1; make": "make", "X=1 && make": "make", "\nmake": "make",
            "# a comment\nmake": "make", ">log make": "make", "(cd sub; make)": "(",
            "": None, "X=1": None, "# only a comment": None,
        }
        for command, word in cases.items():
            with self.subTest(command=command):
                self.assertEqual(doctor.first_word(command), word)
        for command in ("X=$(realpath ../a cmd", "'open", 'X="a cmd', "make 'open"):
            with self.subTest(command=command):
                self.assertRaises(ValueError, doctor.first_word, command)

    def test_an_expansion_is_skipped_and_the_real_word_checked(self):
        path = os.environ["PATH"]
        good, _, detail = doctor.check_command("g", "X=$(realpath ../a) true", path)
        self.assertTrue(good, detail)
        self.assertNotIn("../a", detail)
        good, _, detail = doctor.check_command("g", "X=$(realpath ../a) no-such-cmd-x", path)
        self.assertFalse(good)
        self.assertEqual(detail, "no-such-cmd-x: not found")
        for command in ("$(command -v no-such-cmd-x) x", "X=1 ${TOOL:-no-such-cmd-x}", "$TOOL x",
                        "`no-such-cmd-x`", "(no-such-cmd-x)"):
            with self.subTest(command=command):
                good, _, detail = doctor.check_command("g", command, path)
                self.assertIs(good, True)
                self.assertIn("not checked", detail)
        good, _, detail = doctor.check_command("g", "X=$(true", path)
        self.assertFalse(good)
        self.assertIn("can't parse", detail)


class TestDoctor(OperatorCase):
    @testenv.slow
    def test_healthy_loop_passes_every_check_and_changes_nothing(self):  # R28 R34
        with open(os.path.join(self.loop.repo("loop"), "loop.env"), "w") as f:
            f.write('WORKER_GATES="python3 tests/run.py\nloop: test -f loop.env"\n'
                    'VALIDATION_GATES=""\n')
        before = snapshot(self.tmp)
        p = self.tenkm("doctor")
        self.assertExit(p, 0)
        checks = self.lines(p)
        for name in ("bash", "git", "python", "git version", "defaults.env", "loop.env",
                     "config.json", "repo loop",
                     "repo project curated branch", "repo project hooks", "database",
                     "launcher", "worker agent", "operator agent", "worker gate 1",
                     "worker gate 2"):
            self.assertIn(name, checks, p.stdout)
            self.assertTrue(checks[name][0], p.stdout)
        self.assertIn("sleep", checks["worker agent"][1])
        after = snapshot(self.tmp)
        changed = {p for p in set(before) | set(after) if before.get(p) != after.get(p)
                   and not p.endswith(("-shm", "-wal"))}  # SQLite's own read locks
        self.assertEqual(changed, set())

    def test_without_agent_path_it_warns_and_fix_sets_it(self):  # R391
        testenv.unset_settings(self.loop.root, "AGENT_PATH")
        p = self.tenkm("doctor")
        self.assertExit(p, 0)                           # a warning doesn't fail
        self.assertEqual(self.lines(p)["agent PATH"][0], "warn")
        self.assertIn("warn agent PATH: AGENT_PATH not set", p.stdout)
        self.assertIn("10km doctor --fix", p.stdout)
        p = self.tenkm("doctor", "--fix")
        self.assertExit(p, 0)
        self.assertIn("fix  agent PATH: set AGENT_PATH to the loop's bin, then this PATH",
                      p.stdout)
        loop_bin = os.path.join(self.loop.repo("loop"), "bin")
        with open(os.path.join(self.loop.root, ".10km", "config.json")) as f:
            agent_path = json.load(f)["AGENT_PATH"]
        self.assertTrue(agent_path.startswith(loop_bin + os.pathsep), agent_path)
        self.assertTrue(agent_path.endswith(os.pathsep + self.loop.env["PATH"]), agent_path)
        self.assertEqual(self.lines(p)["agent PATH"], (True, agent_path))
        p = self.tenkm("doctor", "--fix")
        self.assertIn("fix  nothing to fix", p.stdout)
        self.assertExit(self.tenkm("doctor", "--fixes"), 2)

    @testenv.slow
    def test_agents_are_looked_up_on_agent_path(self):  # R391 R384
        tools = testenv.pinned_tools(self)
        p = self.tenkm("doctor", WORKER_AGENT="pinned-tool")
        self.assertFalse(self.lines(p)["worker agent"][0])
        pinned = os.pathsep.join([os.path.join(self.loop.repo("loop"), "bin"), tools,
                                  os.environ["PATH"]])
        p = self.tenkm("doctor", WORKER_AGENT="pinned-tool", AGENT_PATH=pinned)
        self.assertExit(p, 0)
        checks = self.lines(p)
        self.assertEqual(checks["agent PATH"], (True, pinned))
        self.assertIn(os.path.join(tools, "pinned-tool"), checks["worker agent"][1])

    def test_each_problem_fails_its_check_and_exits_1(self):
        project = self.loop.repo("project")
        self.loop.git(project, "config", "--unset", "extensions.worktreeConfig")
        os.remove(self.loop.db)
        with open(os.path.join(self.loop.repo("loop"), "loop.env"), "w") as f:
            f.write('WORKER_GATES=""\nVALIDATION_GATES="no-such-gate-cmd\n'
                    'X=\\$(realpath ../a) true"\n')
        p = self.tenkm("doctor", WORKER_AGENT="no-such-agent-cmd --flag",
                       LAUNCHER="no_such_launcher", VALIDATION_GATES="true")  # not the env's
        self.assertExit(p, 1)
        checks = self.lines(p)
        failed = {name for name, (good, _) in checks.items() if not good}
        self.assertEqual(failed, {"repo project hooks", "database", "launcher",
                                  "worker agent", "validation gate 1"}, p.stdout)
        self.assertIn("no-such-agent-cmd: not found", checks["worker agent"][1])
        self.assertTrue(checks["planner agent"][0])  # LOOP_AGENT still resolves
        self.assertTrue(checks["validation gate 2"][0], p.stdout)  # X=$(...) true: true
        self.assertTrue(checks["validation gate 2"][1].startswith("true ("), p.stdout)

    def test_missing_hooks_and_curated_branch_are_reported(self):
        project = self.loop.repo("project")
        gen = self.loop.git(project, "rev-parse", "--absolute-git-dir")
        subprocess.run(["rm", "-rf", os.path.join(gen, "tenkm-hooks")], check=True)
        self.loop.git(project, "config", "tenkm.curatedBranch", "gone")
        p = self.tenkm("doctor")
        self.assertExit(p, 1)
        checks = self.lines(p)
        self.assertFalse(checks["repo project hooks"][0])
        self.assertIn("run 10km init", checks["repo project hooks"][1])
        self.assertEqual(checks["repo project curated branch"], (False, "gone: no such branch"))

    @testenv.slow
    def test_an_old_branch_key_is_taken_by_init_and_removed_by_fix(self):  # upgrade (CHANGELOG)
        project = self.loop.repo("project")
        branch = self.loop.git(project, "config", "tenkm.curatedBranch")
        self.loop.git(project, "config", "--unset", "tenkm.curatedBranch")
        self.loop.git(project, "config", "tenkm.defaultBranch", branch)
        p = self.tenkm("doctor")
        self.assertExit(p, 1)
        ok, detail = self.lines(p)["repo project curated branch"]
        self.assertFalse(ok)
        self.assertIn("run 10km init", detail)
        p = self.tenkm("doctor", "--fix")                  # runs init: takes the old value
        self.assertEqual(self.loop.git(project, "config", "tenkm.curatedBranch"), branch)
        self.assertEqual(self.loop.git(project, "config", "tenkm.defaultBranch"), branch)
        ok, detail = self.lines(p)["repo project curated branch"]
        self.assertEqual(ok, "warn")                       # kept, and a warning doesn't fail
        self.assertExit(p, 0)
        self.assertIn(f"git -C {project} config --unset-all tenkm.defaultBranch", detail)
        p = self.tenkm("doctor", "--fix")                  # not the loop's own 10km: kept
        self.assertIn("kept tenkm.defaultBranch", p.stdout)
        self.assertEqual(self.loop.git(project, "config", "tenkm.defaultBranch"), branch)
        own = subprocess.run([os.path.join(self.loop.repo("loop"), "bin", "10km"), "doctor",
                              "--fix"], env=self.loop.env, capture_output=True, text=True)
        self.assertIn("removed tenkm.defaultBranch", own.stdout, own.stderr)  # merged: removed
        self.assertEqual(self.lines(own)["repo project curated branch"], (True, branch))
        self.assertEqual(gitutil.old_branch_keys(project), {})

    @testenv.slow
    def test_a_detached_repo_says_how_to_set_it_and_init_does_the_rest(self):  # R19 R405
        project = self.loop.repo("project")
        self.loop.git(project, "config", "--unset", "tenkm.curatedBranch")
        self.loop.git(project, "checkout", "-q", "--detach")
        gen = self.loop.git(project, "rev-parse", "--absolute-git-dir")
        subprocess.run(["rm", "-rf", os.path.join(gen, "tenkm-hooks")], check=True)
        self.loop.git(self.loop.repo("loop"), "config", "--unset", "tenkm.curatedBranch")
        p = self.tenkm("init")
        self.assertExit(p, 1)
        self.assertIn("repo project: tenkm.curatedBranch is not set", p.stderr)
        self.assertTrue(self.loop.git(self.loop.repo("loop"), "config", "tenkm.curatedBranch"))
        p = self.tenkm("doctor", "--fix")                  # fixes the rest, then checks
        self.assertExit(p, 1)
        checks = self.lines(p)
        ok, detail = checks["repo project curated branch"]
        self.assertFalse(ok)
        self.assertIn(f"git -C {project} config tenkm.curatedBranch <branch>", detail)
        self.assertNotIn("run 10km init", detail)
        self.assertTrue(checks["repo project hooks"][0])   # init installed them anyway

    def test_a_missing_branch_setting_fails_naming_the_repo_and_the_fix(self):  # R19
        project = self.loop.repo("project")
        self.loop.git(project, "config", "--unset", "tenkm.curatedBranch")
        p = self.tenkm("doctor")
        self.assertExit(p, 1)
        ok, detail = self.lines(p)["repo project curated branch"]
        self.assertFalse(ok)
        self.assertIn("repo project", detail)
        self.assertIn(f"git -C {project} config tenkm.curatedBranch <branch>", detail)

    def test_own_hooks_path_is_left_alone(self):
        self.loop.git(self.loop.repo("project"), "config", "core.hooksPath", "my-hooks")
        checks = self.lines(self.tenkm("doctor"))
        self.assertEqual(checks["repo project hooks"],
                         (True, "repo sets its own core.hooksPath; loop hooks not installed"))

    @testenv.slow
    def test_broken_config_and_old_git_fail(self):
        fake = os.path.join(self.tmp, "fakebin")
        os.makedirs(fake)
        real = subprocess.run(["bash", "-c", "command -v git"], capture_output=True,
                              text=True).stdout.strip()
        with open(os.path.join(fake, "git"), "w") as f:
            f.write(f'#!/bin/sh\n[ "$1" = --version ] && {{ echo "git version 2.20.1"; exit; }}\n'
                    f'exec {real} "$@"\n')
        os.chmod(os.path.join(fake, "git"), 0o755)
        with open(os.path.join(self.loop.repo("loop"), "loop.env"), "w") as f:
            f.write("exit 3\n")
        p = self.tenkm("doctor", PATH=fake + os.pathsep + os.environ["PATH"])
        self.assertExit(p, 1)
        checks = self.lines(p)
        self.assertFalse(checks["git version"][0])
        self.assertIn("needs 2.26", checks["git version"][1])
        self.assertFalse(checks["loop.env"][0])
        self.assertIn("loop.env failed", checks["loop.env"][1])

    @testenv.slow
    def test_database_path_with_uri_characters_is_opened_as_is(self):
        odd = os.path.join(self.tmp, "a?b#c%41d")
        os.makedirs(odd)
        db = os.path.join(odd, "msm.db")
        shutil.copy(self.loop.db, db)
        p = self.tenkm("doctor", MSM_DB=db)
        checks = self.lines(p)
        self.assertTrue(checks["database"][0], p.stdout)
        self.assertTrue(checks["database"][1].startswith(db + " "), p.stdout)

    def test_usage_error_exits_2(self):
        self.assertExit(self.tenkm("doctor", "--all"), 2)


class TestLaunchTest(OperatorCase):
    @testenv.slow
    def test_runs_the_role_agent_outside_the_loop_state(self):  # R28
        before = self.loop.sessions()
        p = self.tenkm("launch-test", "planner", LOOP_AGENT="false",
                       PLANNER_AGENT=testenv.FAKE_AGENT)
        self.assertExit(p, 0)
        self.assertRegex(p.stdout, r"launch-test planner: exit 0 in [\d.]+s")
        log = p.stdout.split("log: ", 1)[1].splitlines()[0]
        self.assertTrue(log.startswith(self.tmp), log)
        with open(log) as f:
            text = f.read()
        self.assertIn("launch test", text)
        where = text.split("fake agent in ", 1)[1].split(":", 1)[0]
        self.assertEqual(os.path.realpath(where), os.path.realpath(os.path.dirname(log)))
        self.assertEqual(self.loop.sessions(), before)  # no session in msm
        self.assertEqual(self.loop.msm("cycle", "list"), [])

    def test_reports_failure_and_default_role_is_worker(self):
        p = self.tenkm("launch-test", LOOP_AGENT=testenv.FAKE_AGENT, FAKE_LAUNCH_TEST="7")
        self.assertExit(p, 1)
        self.assertIn("launch-test worker: exit 7", p.stdout)

    def test_agent_gets_no_session_and_no_live_database(self):
        dump = "env > env.txt"
        usage = os.path.join(self.loop.root, ".10km", "usage.jsonl")  # the loop's
        p = self.tenkm("launch-test", LOOP_AGENT=dump, LOOP_SESSION="cycle1-worker1-x",
                       USAGE_LOG=usage)
        self.assertExit(p, 0)
        log = p.stdout.split("log: ", 1)[1].splitlines()[0]
        env = testenv.read_env(os.path.join(os.path.dirname(log), "env.txt"))
        self.assertNotIn("LOOP_SESSION", env)
        self.assertEqual(env["LAUNCH_TEST"], "1")
        self.assertEqual(env["SESSION"], "launch-test-worker")
        for name in ("MSM_DB", "MSM_LOG", "USAGE_LOG", "LOOP_ROOT"):  # its own, not the loop's
            self.assertTrue(env[name].startswith(os.path.dirname(log)), name)
        self.assertEqual(env["SCRATCH_DIR"], os.path.join(os.path.dirname(log), "scratch"))
        self.assertTrue(os.path.isdir(env["SCRATCH_DIR"]))  # R384
        self.assertNotEqual(env["MSM_DB"], self.loop.db)
        self.assertNotEqual(env["USAGE_LOG"], usage)

    @testenv.slow
    def test_agent_gets_agent_path(self):  # R384
        pinned = testenv.pinned_tools(self) + os.pathsep + os.environ["PATH"]
        p = self.tenkm("launch-test", LOOP_AGENT='pinned-tool > tool.txt; env > env.txt',
                       AGENT_PATH=pinned)
        self.assertExit(p, 0)
        log = p.stdout.split("log: ", 1)[1].splitlines()[0]
        self.assertEqual(testenv.read(os.path.join(os.path.dirname(log), "tool.txt")),
                         "pinned\n")
        env = testenv.read_env(os.path.join(os.path.dirname(log), "env.txt"))
        self.assertEqual(env["PATH"], pinned)  # nothing in front (R384)

    @testenv.slow
    def test_times_out_and_stops_a_hanging_agent(self):
        p = self.tenkm("launch-test", "--timeout", "2", LOOP_AGENT=testenv.FAKE_AGENT,
                       FAKE_LAUNCH_TEST="hang")
        self.assertExit(p, 1)
        self.assertIn("timed out after 2s", p.stdout)

    @testenv.slow
    def test_usage_errors_exit_2(self):
        for args in (("operator",), ("worker", "planner"), ("--timeout",),
                     ("--timeout", "soon")):
            self.assertExit(self.tenkm("launch-test", *args), 2)


class TestGate(OperatorCase):
    """`gate`, the agents' command: the gates from its environment only (R384, R392)."""

    def gate(self, tier, session, **env):
        return self.loop.run("gate", tier, session=session, env=env)

    def test_the_operators_10km_gate_is_gone(self):
        p = self.tenkm("gate", "worker", WORKER_GATES="true")
        self.assertExit(p, 1)
        self.assertIn("unknown command gate", p.stderr)

    def test_unset_fails_closed_and_empty_passes(self):  # R392 R34
        name = self.loop.session("operator", "mars")["name"]
        p = self.gate("worker", name)  # loop.env set none for this agent
        self.assertExit(p, 2)
        self.assertIn("gates not run: WORKER_GATES is not set in this environment: loop.env "
                      "sets no gates for this tier, or couldn't be sourced", p.stderr)
        self.assertEqual(p.stdout, "")
        p = self.gate("worker", name, WORKER_GATES="")
        self.assertExit(p, 0)
        self.assertEqual(json.loads(p.stdout), [])
        self.assertExit(self.gate("validation", name, WORKER_GATES=""), 2)  # per tier

    def test_gates_come_from_the_environment_not_loop_env(self):  # R384
        with open(os.path.join(self.loop.repo("loop"), "loop.env"), "w") as f:
            f.write('WORKER_GATES="false"\nPROJECT_TOOL=/opt/tool\n')  # merged since
        name = self.loop.session("operator", "mars")["name"]
        gates = 'printf %s "$PROJECT_TOOL" > "$SCRATCH_DIR/tool"'
        p = self.gate("worker", name, WORKER_GATES=gates, PROJECT_TOOL="/launched")
        self.assertExit(p, 0)
        scratch = os.path.join(self.loop.root, name, "scratch")
        self.assertEqual(testenv.read(os.path.join(scratch, "tool")), "/launched")

    def test_gates_run_when_the_agents_path_has_no_bash(self):  # R384
        tools = os.path.join(self.tmp, "no-bash")  # git and ps only, through sh, not bash
        os.makedirs(tools)
        for tool in ("git", "ps"):
            with open(os.path.join(tools, tool), "w") as f:
                f.write(f'#!/bin/sh\nexec {shlex.quote(shutil.which(tool))} "$@"\n')
            os.chmod(os.path.join(tools, tool), 0o755)
        name = self.loop.session("operator", "mars")["name"]
        env = dict(self.loop.env, PATH=tools, LOOP_SESSION=name,
                   WORKER_GATES='printf ran > "$SCRATCH_DIR/ran"')  # a builtin
        p = subprocess.run([sys.executable, os.path.join(testenv.BIN, "gate"), "worker"],
                           env=env, capture_output=True, text=True, timeout=testenv.DEADLINE)
        self.assertExit(p, 0)
        self.assertEqual(testenv.read(os.path.join(self.loop.root, name, "scratch", "ran")),
                         "ran")

    def test_a_gate_that_cant_start_fails(self):  # R384
        import io
        from unittest import mock
        from tenkm import config, gate
        name = self.loop.session("operator", "mars")["name"]
        env = {"LOOP_ROOT": self.loop.root, "MSM_DB": self.loop.db, "LOOP_SESSION": name,
               "WORKER_GATES": "true"}
        with mock.patch.dict(os.environ, env):
            with mock.patch.object(config, "bash", return_value=os.path.join(self.tmp, "none")), \
                    mock.patch("sys.stdout", new_callable=io.StringIO) as out, \
                    mock.patch("sys.stderr", new_callable=io.StringIO) as err:
                self.assertEqual(gate.main(["worker"]), gate.EXIT_FAILED)
        results = json.loads(out.getvalue())
        self.assertEqual([r["result"] for r in results], ["failed"])
        self.assertIn("gate did not start", err.getvalue())
        self.assertEqual(glob.glob(os.path.join(self.loop.root, ".10km", "evidence",
                                                "running-*")), [])

    def test_session_gate_still_refuses_without_a_session(self):
        self.assertExit(self.loop.run("gate", "worker", env={"WORKER_GATES": "true"}), 2)


if __name__ == "__main__":
    unittest.main()
