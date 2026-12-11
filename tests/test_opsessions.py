"""One-shot operator sessions (docs/requirements-mcp.md, Operator Sessions: M77,
M78, M80-M82, M86-M88, M110, M111, and M85's `kind`): `10km session start --detach`,
`session stop` and `session cancel`, run as subprocesses against a temporary
loop (ScriptLoop) with tests/fake-agent as OPERATOR_AGENT; and the presets'
OPERATOR_AGENT permission flags (M79).
"""
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: E402  (test config, no caller env: tests/testenv.py)
from testenv import SUFFIX, wait_for  # noqa: E402
from test_curate_scripts import CurateScriptCase  # noqa: E402
from tenkm import config, launchers, loopdata, presets  # noqa: E402


@unittest.skipUnless(shutil.which("bash") and shutil.which("jq"), "needs bash and jq")
class OneShotCase(CurateScriptCase):
    settings = {"OPERATOR_AGENT": testenv.FAKE_AGENT, "FAKE_USAGE": "1", "KILL_GRACE": "2"}

    def start(self, *message, user="ann", **env):
        """`10km session start <user> --detach -- <message>`: (process, seconds)."""
        t0 = time.monotonic()
        args = ["--detach", "--", *message] if message else ["--detach"]
        p = self.loop.run("10km", "session", "start", user, *args, env=env)
        return p, time.monotonic() - t0

    def started(self, *message, **env):
        p, _ = self.start(*message, **env)
        self.assertExit(p, 0)
        name = p.stdout.strip()
        self.assertRegex(name, rf"^operator-ann-{SUFFIX}$")
        return name

    def record(self, name):
        return self.loop.msm("session", "get", name)

    def alive(self, name):
        handle = self.record(name)["handle"]
        return launchers.get(config.Config({})).alive(config.Config({}), handle)

    def usage(self):
        try:
            with open(os.path.join(os.path.dirname(self.loop.db), "usage.jsonl")) as f:
                return [json.loads(line) for line in f]
        except OSError:
            return []

    def committed(self, name):
        """The session branch's commits in the project repo, newest first."""
        return self.loop.git(self.loop.repo("project"), "log", "--format=%s",
                             f"main..{name}").splitlines()

    def data(self):
        """loopdata over the ScriptLoop (its database is outside <root>/.10km)."""
        d = loopdata.LoopData(self.loop.root)
        d.db = self.loop.db
        d.usage = loopdata.Usage(os.path.join(os.path.dirname(self.loop.db), "usage.jsonl"))
        return d

    def actions(self):
        with open(os.path.join(os.path.dirname(self.loop.db), "actions.log")) as f:
            return [json.loads(line) for line in f]


class TestNoBashOnAgentPath(OneShotCase):
    """R384: every launcher runs the agent command with the bash 10km's own PATH
    finds, so an AGENT_PATH without bash still launches agents (whose commands here
    are builtins: nothing else is on their PATH)."""

    def setUp(self):
        super().setUp()
        self.empty = os.path.join(self.tmp, "no-bash")
        os.makedirs(self.empty)
        self.loop.set(AGENT_PATH=self.empty)

    def ran(self, path):
        self.assertTrue(wait_for(lambda: testenv.read(path) == "ran"), path)

    def test_the_dispatchers_agents(self):  # the process launcher
        self.loop.start()
        self.dispatch(LOOP_AGENT="printf ran > ran.txt")
        [planner] = self.loop.sessions("planner")
        self.ran(os.path.join(planner["working_directory"], "ran.txt"))

    def test_kickoff_and_a_session_in_the_terminal(self):  # run_operator_agent
        out = os.path.join(self.tmp, "kickoff")
        self.assertExit(self.loop.run("10km", "kickoff", env={
            "OPERATOR_AGENT": f"printf ran > {shlex.quote(out)}"}), 0)
        self.ran(out)
        p = self.loop.run("10km", "session", "start", "ann", "--", "go",
                          env={"OPERATOR_AGENT": "printf ran > ../ran.out"})
        self.assertExit(p, 0)
        [s] = self.loop.sessions("operator")
        self.ran(os.path.join(s["working_directory"], "ran.out"))

    def test_one_shot_and_interactive_sessions(self):  # agentexit.py, termhost.py
        p = self.loop.run("10km", "session", "start", "ann", "--detach", "--", "go",
                          env={"OPERATOR_AGENT": "printf ran > ../ran.out"})
        self.assertExit(p, 0)
        self.ran(os.path.join(self.loop.root, p.stdout.strip(), "ran.out"))
        p = self.loop.run("10km", "session", "start", "bob", "--terminal",
                          env={"OPERATOR_AGENT": "printf ran > ../ran.out"})
        self.assertExit(p, 0)
        self.ran(os.path.join(self.loop.root, p.stdout.strip(), "ran.out"))


class TestDetach(OneShotCase):
    @testenv.slow
    def test_returns_at_once_with_handle_log_and_usage(self):  # M86 M77 M88 M85
        # The agent waits for the release file: the command must return while it
        # still runs, without a wall-clock bound a loaded host could break.
        release = testenv.release_file(self)
        p, _ = self.start("add", "the", "file", FAKE_OPERATOR="wait", FAKE_RELEASE=release)
        self.assertExit(p, 0)
        name = p.stdout.strip()
        self.assertEqual(p.stdout, name + "\n")  # stdout: the session name only
        self.assertIn(f"10km session stop {name}", p.stderr)
        s = self.record(name)
        self.assertEqual(s["status"], "active")
        self.assertRegex(s["handle"], r"^process:\d+:.+")
        self.assertTrue(self.alive(name))
        directory = os.path.join(self.loop.root, name)
        self.assertTrue(os.path.exists(os.path.join(directory, "agent.log")))
        self.assertEqual(self.data().session(name)["kind"], "one_shot")
        self.assertEqual(self.committed(name), [])  # the agent hasn't done its work
        open(release, "w").close()
        # The agent follows its instructions, commits, marks the session done (M88).
        self.assertTrue(wait_for(lambda: self.alive(name) is False))
        self.assertEqual(self.record(name)["status"], "done")
        self.assertEqual(self.committed(name), ["Operator change"])
        text = testenv.read(os.path.join(self.loop.worktree(name), "operator.txt"))
        self.assertIn("prompts/session.md", text)
        self.assertIn("The operator's instructions: add the file", text)
        self.assertEqual(self.usage(), [])
        self.dispatch()  # records the exited agent's usage, once
        self.dispatch()
        [line] = self.usage()
        self.assertEqual((line["session"], line["role"]), (name, "operator"))
        self.assertNotIn("kind", line)                                    # R360: on the record
        self.assertEqual(self.record(name)["kind"], "one_shot")
        self.assertEqual(line["total_cost_usd"], 0.25)  # from agent.log, as for any role

    @testenv.slow
    def test_agent_environment_and_directory(self):  # M86 M77
        agent = ('printf "%s|%s|%s|%s" "${ONE_SHOT-}" "$LOOP_SESSION" "$PWD" "$FIRST_MESSAGE" '
                 '> ../env.out')
        name = self.started("go", OPERATOR_AGENT=agent)
        out = os.path.join(self.loop.root, name, "env.out")
        self.assertTrue(wait_for(lambda: os.path.exists(out) and testenv.read(out)))
        one_shot, session, cwd, first = testenv.read(out).split("|", 3)
        self.assertEqual((one_shot, session), ("1", name))
        self.assertEqual(os.path.realpath(cwd),
                         os.path.realpath(self.loop.worktree(name, "loop")))
        self.assertTrue(first.endswith("The operator's instructions: go"))

    @testenv.slow
    def test_agent_path_is_the_operator_agents_path(self):  # R384
        tools = testenv.pinned_tools(self)
        pinned = tools + os.pathsep + os.environ["PATH"]
        agent = 'pinned-tool > ../tool.out; printf %s "$PATH" > ../path.out'
        name = self.started("go", OPERATOR_AGENT=agent, AGENT_PATH=pinned)
        out = os.path.join(self.loop.root, name, "path.out")
        self.assertTrue(wait_for(lambda: testenv.read(out)))
        self.assertEqual(testenv.read(out), pinned)  # nothing in front
        self.assertEqual(testenv.read(os.path.join(self.loop.root, name, "tool.out")),
                         "pinned\n")

    @testenv.slow
    def test_without_a_message_fails_and_creates_nothing(self):  # M87
        for args in ((), ("--detach", "--"), ("--detach", "--", "  ")):
            p = self.loop.run("10km", "session", "start", "ann", *(args or ("--detach",)))
            self.assertNotEqual(p.returncode, 0, args)
            self.assertIn("--detach needs the instructions", p.stderr)
        self.assertEqual(self.loop.sessions(), [])
        self.assertEqual([d for d in os.listdir(self.loop.root) if d.startswith("operator-")], [])
        self.assertEqual(self.loop.branches("project"), ["main"])

    def test_without_an_operator_agent_creates_nothing(self):  # M86
        p, _ = self.start("go", OPERATOR_AGENT="")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("OPERATOR_AGENT", p.stderr)
        self.assertEqual(self.loop.sessions(), [])

    @testenv.slow
    def test_plain_start_works_as_before(self):  # M95 R127
        p = self.loop.run("10km", "session", "start", "ann", "--no-agent")
        self.assertExit(p, 0)
        name = p.stdout.split()[1]
        self.assertIsNone(self.record(name)["handle"])
        self.assertIsNone(self.data().session(name)["kind"])  # M85: no agent through the launcher
        p = self.loop.run("10km", "session", "start", "ann", "--no-agent", "--detach", "--", "x")
        self.assertExit(p, 1)


@testenv.slow
class TestDispatcherLeavesItAlone(OneShotCase):
    def test_never_timed_out_stopped_or_counted(self):  # M78
        self.loop.start()
        name = self.started("wait", FAKE_OPERATOR="hang")
        self.dispatch(OPERATOR_TIMEOUT="-1", SESSION_TIMEOUT="900", START_GRACE="0",
                      MAX_CONCURRENT_AGENTS="1")
        self.assertEqual(self.record(name)["status"], "active")
        self.assertTrue(self.alive(name))
        self.assertEqual(len(self.loop.active("planner")), 1)  # the operator doesn't count
        for command in (("pause", "--now"), ("stop", "--now")):
            self.loop.ok("10km", *command)
            self.assertEqual(self.record(name)["status"], "active", command)
            self.assertTrue(self.alive(name), command)
        self.assertEqual(self.usage(), [])  # still running: nothing recorded


@testenv.slow
class TestStop(OneShotCase):
    def test_stops_the_agent_and_the_session_stays_active(self):  # M80 M77
        name = self.started("work", FAKE_OPERATOR="hang")
        self.assertTrue(wait_for(lambda: self.committed(name) == ["Operator change"]))
        t0 = time.monotonic()
        out = self.loop.ok("10km", "session", "stop", name)
        self.assertLess(time.monotonic() - t0, 2 + 5)  # KILL_GRACE, and a margin
        self.assertIn(f"Stopped the agent of {name}", out)
        self.assertIs(self.alive(name), False)
        self.assertEqual(self.record(name)["status"], "active")
        self.assertEqual(self.committed(name), ["Operator change"])
        self.assertEqual([u["session"] for u in self.usage()], [name])
        self.assertIn("not running", self.loop.ok("10km", "session", "stop", name))
        self.assertEqual(len(self.usage()), 1)

    def test_refuses_other_sessions(self):  # M80
        self.loop.start()
        planner = self.loop.session("planner")["name"]
        for verb in ("stop", "cancel"):
            p = self.loop.run("10km", "session", verb, planner)
            self.assertExit(p, 2)
            self.assertIn("not an operator session", p.stderr)
            p = self.loop.run("10km", "session", verb, "operator-nobody-abcd1234")
            self.assertExit(p, 3)
        self.assertEqual(self.record(planner)["status"], "active")

    def test_a_session_without_an_agent(self):  # M80
        name = self.loop.session("operator", "ann")["name"]
        self.assertIn("no agent to stop", self.loop.ok("10km", "session", "stop", name))


@testenv.slow
class TestCancel(OneShotCase):
    def test_removes_the_session_keeps_its_branches(self):  # M81 M82 M85
        self.loop.start()
        self.loop.plan()  # an empty cycle: phase curate
        name = self.started("work", FAKE_OPERATOR="hang")
        self.assertTrue(wait_for(lambda: self.committed(name) == ["Operator change"]))
        handle = self.record(name)["handle"]
        with open(os.path.join(self.loop.worktree(name), "scratch.txt"), "w") as f:
            f.write("uncommitted")
        head = self.loop.git(self.loop.repo("project"), "rev-parse", "--short", name)
        out = self.loop.ok("10km", "session", "cancel", name)
        self.assertIn("not merged", out)
        self.assertIn(f"project: branch {name} at {head} Operator change", out)
        self.assertIn(f"loop: branch {name} at ", out)
        cfg = config.Config({})
        self.assertIs(launchers.get(cfg).alive(cfg, handle), False)  # the agent is stopped
        self.assertNotIn(name, [s["name"] for s in self.loop.sessions()])
        self.assertFalse(os.path.exists(os.path.join(self.loop.root, name)))
        for repo in ("loop", "project"):
            self.assertIn(name, self.loop.branches(repo))
            listed = self.loop.git(self.loop.repo(repo), "worktree", "list")
            self.assertNotIn(name, listed)
        self.assertEqual(self.committed(name), ["Operator change"])
        [cancel] = [a for a in self.actions() if a["command"] == "session cancel"]
        self.assertEqual(cancel["name"], name)
        self.assertIn("Operator change", cancel["branches"]["project"])
        # Its usage was recorded at removal, so sessions.get still knows its kind.
        self.assertEqual([u["session"] for u in self.usage()], [name])
        self.assertEqual(self.data().session(name)["kind"], "one_shot")
        # The next curation doesn't see it (M82).
        curator = self.curator()
        self.step_ok(curator, "prepare")
        selected = self.step_ok(curator, "select")
        self.assertNotIn(name, [s["name"] for s in selected])
        self.assertNotIn(name, json.dumps(selected))

    def test_a_done_session_is_not_cancelled_under_a_curator(self):  # M81 M82
        self.loop.start()
        name = self.loop.session("operator", "ann")["name"]
        self.loop.done(name)
        self.curator()
        p = self.loop.run("10km", "session", "cancel", name)
        self.assertExit(p, 2)
        self.assertIn("Curator", p.stderr)
        self.assertIn(name, [s["name"] for s in self.loop.sessions()])

    def test_a_session_without_an_agent(self):  # M81
        name = self.loop.session("operator", "ann")["name"]
        self.loop.ok("10km", "session", "cancel", name)
        self.assertNotIn(name, [s["name"] for s in self.loop.sessions()])
        self.assertIn(name, self.loop.branches("project"))


@testenv.slow
class TestExitCode(OneShotCase):
    """M110: a one-shot agent's exit code in sessions.get, recorded by tenkm/agentexit.py."""

    def code(self, name):
        return self.data().session(name)["exit_code"]

    def agent_json(self, name):
        with open(os.path.join(self.loop.root, name, "agent.json")) as f:
            return json.load(f)

    def test_zero_and_non_zero(self):  # M110 M77
        release = testenv.release_file(self)  # holds the agent: no timing
        name = self.started("work", FAKE_OPERATOR="wait", FAKE_RELEASE=release)
        self.assertIsNone(self.code(name))            # running
        self.assertRegex(self.record(name)["handle"], r"^process:\d+:.+")  # the handle as before
        open(release, "w").close()
        self.assertTrue(wait_for(lambda: self.alive(name) is False))
        self.assertEqual(self.code(name), 0)
        status = self.agent_json(name)
        self.assertEqual(status["code"], 0)
        self.assertRegex(status["exited_at"], r"^\d{4}-\d\d-\d\dT")
        self.dispatch()   # the usage line is as before: agent.log ends with the harness's result
        [line] = self.usage()
        self.assertEqual((line["session"], line["total_cost_usd"]), (name, 0.25))
        failed = self.started("fail", OPERATOR_AGENT="echo failing; exit 7")
        self.assertTrue(wait_for(lambda: self.alive(failed) is False))
        self.assertEqual(self.code(failed), 7)
        log = testenv.read(os.path.join(self.loop.root, failed, "agent.log"))
        self.assertEqual(log, "failing\n")       # the wrapper writes nothing to agent.log

    def test_stopped_agent(self):  # M110 M80
        name = self.started("work", FAKE_OPERATOR="hang")
        self.assertTrue(wait_for(lambda: self.committed(name) == ["Operator change"]))
        self.loop.ok("10km", "session", "stop", name)
        self.assertIs(self.alive(name), False)
        self.assertEqual(self.code(name), 128 + 15)   # SIGTERM, as termhost records it
        # An agent that ignores SIGTERM is killed after half of KILL_GRACE: SIGKILL's code.
        # Stopped only once it says it ignores SIGTERM; KILL_GRACE 10 leaves the wrapper's
        # SIGKILL (at 5s) well ahead of the launcher's (at 10s), however loaded the host.
        ignoring = os.path.join(self.tmp, "ignoring-term")
        stubborn = self.started("x", KILL_GRACE="10", OPERATOR_AGENT=(
            f"trap '' TERM; : > {shlex.quote(ignoring)}; while :; do sleep 0.2; done"))
        self.assertTrue(wait_for(lambda: os.path.exists(ignoring)))
        self.loop.ok("10km", "session", "stop", stubborn)
        self.assertIs(self.alive(stubborn), False)
        self.assertEqual(self.code(stubborn), 128 + 9)

    def test_cancelled_session(self):  # H6 M81
        name = self.started("work", FAKE_OPERATOR="hang")
        self.assertTrue(wait_for(lambda: self.committed(name) == ["Operator change"]))
        heads = {repo: self.loop.git(self.loop.repo(repo), "log", "-1", "--format=%H %s", name).split(" ", 1)
                 for repo in ("loop", "project")}
        self.loop.ok("10km", "session", "cancel", name)
        got = self.data().session(name)
        row = got["session"]
        self.assertEqual((row["status"], row["closed"]), ("cancelled", True))
        self.assertIsNotNone(row["ended_at"])
        self.assertEqual((got["cancelled"], got["user"], got["kind"], got["exit_code"]),
                         (True, "ann", "one_shot", None))
        self.assertEqual(got["cancelled_at"], row["ended_at"])
        self.assertEqual(sorted((b["repo"], b["branch"], b["sha"], b["subject"]) for b in got["branches"]),
                         [(repo, name, *heads[repo]) for repo in ("loop", "project")])
        self.assertTrue(all(isinstance(b["time"], int) for b in got["branches"]))
        self.assertEqual(got["commits"], [])        # nothing merged: told apart by cancelled
        # Any other operator session is not cancelled.
        other = self.loop.session("operator", "bo")["name"]
        self.assertIs(self.data().session(other)["cancelled"], False)


class TestPresetPermissions(unittest.TestCase):
    """M79: each preset's OPERATOR_AGENT turns the harness's permission checks off in
    one-shot and interactive runs, with the flag its LOOP_AGENT uses."""

    @staticmethod
    def argv(cmd, **env):
        """The words the shell runs for `cmd` (its variables expanded as launches do)."""
        env = dict({"PATH": os.environ.get("PATH", "")}, **env)
        p = subprocess.run(["sh", "-c", 'eval "set -- $CMD"; printf "%s\\n" "$@"'],
                           env=dict(env, CMD=cmd), capture_output=True, text=True, check=True)
        return p.stdout.splitlines()

    def test_operator_agents_run_without_permission_checks(self):
        self.assertEqual(set(presets.PERMISSION_FLAGS), set(presets.PRESETS))
        known = {f for f in presets.PERMISSION_FLAGS.values() if f}
        for name, flag in presets.PERMISSION_FLAGS.items():
            loop_argv = self.argv(presets.command(name, "LOOP_AGENT"), SESSION="s", FIRST_MESSAGE="go on")
            for mode, env in (("one-shot", {"ONE_SHOT": "1"}), ("interactive", {})):
                for first in ("go on", ""):
                    with self.subTest(preset=name, mode=mode, message=first):
                        argv = self.argv(presets.command(name, "OPERATOR_AGENT"), SESSION="s",
                                         FIRST_MESSAGE=first, **env)
                        if flag:
                            self.assertIn(flag, argv)
                            self.assertIn(flag, loop_argv)  # the loop's agents' flag
                        else:   # pi asks none; codex's isn't known (tenkm/presets.py)
                            self.assertFalse(known & set(argv + loop_argv))
                        if first:
                            self.assertEqual(argv[-1], first)
        self.assertIsNone(presets.PERMISSION_FLAGS["pi"])


if __name__ == "__main__":
    unittest.main()
