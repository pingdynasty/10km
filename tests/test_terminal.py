"""Interactive operator sessions (docs/requirements-mcp.md, Operator Sessions,
Interactive: M90-M100, and M66, M77, M78, M80, M81, M85, M110, M111 for them): the terminal
host (tenkm/termhost.py), `10km session start --terminal`, `session run
--terminal`, and the terminal tools, against a temporary loop (ScriptLoop) with
tests/fake-terminal-agent as OPERATOR_AGENT. No real agent harness (M105).

Timing: every wait is a wait_for with the suite's deadline, never a fixed sleep,
so a loaded host only makes the tests slower (LEARNINGS.md).
"""
import base64
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: E402  (test config, no caller env: tests/testenv.py)
from testenv import SUFFIX, wait_for  # noqa: E402
from test_opsessions import OneShotCase  # noqa: E402
from tenkm import config, mcp, mcpwrite, opsessions, sessions  # noqa: E402
from tenkm.mcptools import ToolError  # noqa: E402

FAKE = os.path.join(testenv.TESTS, "fake-terminal-agent")
HOST = os.path.join(testenv.CODE, "tenkm", "termhost.py")


def _b64(data):
    return base64.b64encode(data).decode("ascii")


@unittest.skipUnless(shutil.which("bash"), "needs bash")
class TestHost(unittest.TestCase):
    """The host on its own, in a temporary directory (M91-M93)."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="10km-termhost-")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def host(self, command=FAKE, cols=80, rows=24, grace=1):
        env = dict(testenv.clean_env(), TENKM_TERMINAL_AGENT=command)
        out = open(os.path.join(self.dir, "host.out"), "wb")
        self.addCleanup(out.close)
        p = subprocess.Popen([sys.executable, "-I", HOST, self.dir, str(cols), str(rows),
                              str(grace), shutil.which("bash")], env=env, stdin=subprocess.DEVNULL, stdout=out,
                             stderr=out, start_new_session=True)
        self.addCleanup(self.end, p)  # the host it started; the host ends its agent
        self.assertTrue(wait_for(lambda: b"fake> " in self.log() or p.poll() is not None))
        return p

    @staticmethod
    def end(p):
        """SIGTERM to the host this test started (its own child, by pid): the host stops
        its agent, which runs in a session of its own. A host that won't go is killed;
        its agent then sees its terminal close."""
        if p.poll() is None:
            p.terminate()
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()

    def log(self):
        try:
            with open(os.path.join(self.dir, "terminal.log"), "rb") as f:
                return f.read()
        except OSError:
            return b""

    def send(self, fifo, data):
        fd = os.open(os.path.join(self.dir, fifo), os.O_WRONLY | os.O_NONBLOCK)
        try:
            os.write(fd, data)
        finally:
            os.close(fd)

    def status(self):
        return opsessions.terminal_status(self.dir)

    def test_records_output_takes_input_and_resizes(self):  # M91 M92
        p = self.host(cols=80, rows=24)
        self.assertTrue(self.log().startswith(b"fake agent ready\r\n"))
        self.assertEqual(self.status()["code"], None)
        self.send("terminal.in", b"hello\rsize\r")
        self.assertTrue(wait_for(lambda: b"size 24 80" in self.log()))
        self.assertIn(b"echo: hello\r\n", self.log())
        self.send("terminal.ctl", b"100 30\n")
        self.assertTrue(wait_for(lambda: b"winch 30 100" in self.log()))  # SIGWINCH
        self.send("terminal.in", b"size\r")
        self.assertTrue(wait_for(lambda: b"size 30 100" in self.log()))
        self.assertEqual((self.status()["cols"], self.status()["rows"]), (100, 30))
        self.send("terminal.ctl", b"nonsense\n0 0\n")  # ignored
        self.send("terminal.in", b"exit 0\r")
        self.assertEqual(p.wait(timeout=testenv.DEADLINE), 0)

    def test_records_the_exit_code_and_exits_with_the_agent(self):  # M93
        p = self.host()
        self.send("terminal.in", b"exit 7\r")
        self.assertEqual(p.wait(timeout=testenv.DEADLINE), 0)
        status = self.status()
        self.assertEqual(status["code"], 7)
        self.assertTrue(status["exited_at"])
        # No host reads the FIFOs now: a writer can tell (M98).
        with self.assertRaises(OSError):
            self.send("terminal.in", b"x")

    def test_sigterm_stops_an_agent_that_ignores_it(self):  # M80 (the host's part)
        p = self.host("trap '' TERM HUP; echo 'fake> '; while :; do sleep 1; done", grace=1)
        agent = self.status()["agent_pid"]
        t0 = time.monotonic()
        p.send_signal(signal.SIGTERM)
        self.assertEqual(p.wait(timeout=testenv.DEADLINE), 0)
        self.assertLess(time.monotonic() - t0, 1 + 5)  # its grace, and a margin
        self.assertEqual(self.status()["code"], 128 + signal.SIGKILL)
        self.assertTrue(wait_for(lambda: not _exists(agent)))


def _exists(pid):
    return testenv.running(pid)


@unittest.skipUnless(shutil.which("bash") and shutil.which("jq"), "needs bash and jq")
class TerminalCase(OneShotCase):
    settings = {"OPERATOR_AGENT": FAKE, "KILL_GRACE": "2"}

    def start(self, *args, user="ann", **env):
        return self.loop.run("10km", "session", "start", user, "--terminal", *args, env=env)

    def started(self, *args, **env):
        t0 = time.monotonic()
        p = self.start(*args, **env)
        self.assertExit(p, 0)
        self.secs = time.monotonic() - t0
        name = p.stdout.strip()
        self.assertEqual(p.stdout, name + "\n")  # stdout: the session name only
        self.assertRegex(name, rf"^operator-ann-{SUFFIX}$")
        # the host, through its session's handle (verified); the host ends its agent
        self.addCleanup(testenv.kill_handle, self.record(name)["handle"])
        self.assertTrue(wait_for(lambda: b"fake> " in self.log(name)), self.log(name))
        return name

    def dir(self, name):
        return os.path.join(self.loop.root, name)

    def log(self, name):
        try:
            with open(os.path.join(self.dir(name), "terminal.log"), "rb") as f:
                return f.read()
        except OSError:
            return b""

    def tools(self):
        cfg = config.Config({"LOOP_ROOT": self.loop.root, "MSM_DB": self.loop.db})
        return {t["name"]: t for t in mcpwrite.write_tools(cfg)}

    def type(self, name, data):
        return self.tools()["sessions.terminal_write"]["handler"](
            {"name": name, "data": _b64(data)})

    def read(self, name, **args):
        return self.data().terminal_read(name, **args)

    def exited(self, name):
        return opsessions.terminal_status(self.dir(name)).get("code") is not None


@testenv.slow
class TestStartTerminal(TerminalCase):
    def test_starts_detached_on_a_terminal(self):  # M90 M91 M77 M85 M93
        name = self.started("--cols", "90", "--rows", "20")
        s = self.record(name)
        self.assertEqual(s["status"], "active")
        self.assertRegex(s["handle"], r"^process:\d+:.+")
        self.assertTrue(self.alive(name))  # its caller, 10km, has exited (M93)
        self.assertEqual(self.data().session(name)["kind"], "interactive")
        self.assertEqual(self.data().session(name)["session"]["alive"], True)
        self.type(name, b"size\renv\r")
        self.assertTrue(wait_for(lambda: b"size 20 90" in self.log(name)))
        env = re.compile(rb"env (\S+) (\S+) ([^\r\n]+)\r\n")
        self.assertTrue(wait_for(lambda: env.search(self.log(name))))
        one_shot, session, cwd = (g.decode() for g in env.search(self.log(name)).groups())
        self.assertEqual((one_shot, session), ("unset", name))  # no ONE_SHOT (M90)
        self.assertEqual(os.path.realpath(cwd), os.path.realpath(self.loop.worktree(name, "loop")))
        # The agent exits: the host does too, with its code (M93).
        self.type(name, b"exit 3\r")
        self.assertTrue(wait_for(lambda: self.alive(name) is False))
        self.assertEqual(opsessions.terminal_status(self.dir(name))["code"], 3)
        self.assertEqual(self.record(name)["status"], "active")
        self.dispatch()  # records the exited agent's usage (M77)
        [line] = self.usage()
        self.assertEqual((line["session"], line["role"]), (name, "operator"))
        self.assertEqual(self.record(name)["kind"], "interactive")      # R360

    def test_default_size(self):  # M90
        name = self.started()
        self.type(name, b"size\r")
        self.assertTrue(wait_for(lambda: b"size 36 120" in self.log(name)))

    def test_bad_arguments_create_nothing(self):  # M90
        for args, env in ((("--cols",), {}), (("--cols", "x"), {}), (("--rows", "0"), {}),
                          ((), {"OPERATOR_AGENT": ""})):
            p = self.start(*args, **env)
            self.assertNotEqual(p.returncode, 0, args)
        p = self.loop.run("10km", "session", "start", "--terminal")
        self.assertExit(p, 1)
        self.assertEqual(self.loop.sessions(), [])
        self.assertEqual([d for d in os.listdir(self.loop.root) if d.startswith("operator-")], [])

    def test_plain_start_is_unchanged(self):  # M95
        p = self.loop.run("10km", "session", "start", "ann", "--no-agent")
        self.assertExit(p, 0)
        name = p.stdout.split()[1]
        self.assertIsNone(self.record(name)["handle"])
        self.assertFalse(os.path.exists(os.path.join(self.dir(name), "terminal.log")))
        self.assertIsNone(self.data().session(name)["kind"])


@testenv.slow
class TestRunTerminal(TerminalCase):
    def test_refused_while_alive_then_continues_the_log(self):  # M94
        name = self.started("--cols", "70", "--rows", "21")
        p = self.loop.run("10km", "session", "run", name, "--terminal")
        self.assertExit(p, 2)
        self.assertIn("still running", p.stderr)
        self.assertIsNone(self.data().session(name)["exit_code"])   # M110: running
        self.type(name, b"exit 5\r")
        self.assertTrue(wait_for(lambda: self.alive(name) is False))
        self.assertTrue(wait_for(lambda: self.exited(name)))
        self.assertEqual(self.data().session(name)["exit_code"], 5)  # M110: from terminal.json
        before = self.log(name)
        p = self.loop.run("10km", "session", "run", name, "--terminal")
        self.assertExit(p, 0)
        self.assertEqual(p.stdout, name + "\n")
        self.assertTrue(wait_for(lambda: self.log(name).count(b"fake> ") > before.count(b"fake> ")))
        after = self.log(name)
        self.assertTrue(after.startswith(before))  # the same log, appended to
        added = after[len(before):]
        self.assertRegex(added.split(b"fake agent ready")[0],
                         rb"--- 10km: agent restarted at \S+ \(the last exited 5\) ---\r\n$")
        self.assertIsNone(opsessions.terminal_status(self.dir(name))["code"])
        self.assertIsNone(self.data().session(name)["exit_code"])   # M110: running again
        self.assertTrue(self.alive(name))
        self.type(name, b"size\r")  # the last size again
        self.assertTrue(wait_for(lambda: b"size 21 70" in self.log(name)))

    def test_refused_for_other_sessions(self):  # M94
        plain = self.loop.session("operator", "ann")["name"]
        p = self.loop.run("10km", "session", "run", plain, "--terminal")
        self.assertExit(p, 2)
        self.assertIn("not an interactive session", p.stderr)
        self.loop.start()
        planner = self.loop.session("planner")["name"]
        self.assertExit(self.loop.run("10km", "session", "run", planner, "--terminal"), 2)
        self.assertExit(self.loop.run("10km", "session", "run", "operator-x-abcd1234",
                                      "--terminal"), 3)
        self.assertExit(self.loop.run("10km", "session", "run", plain), 1)  # usage


@testenv.slow
class TestStopAndCancel(TerminalCase):
    def test_stop_stops_the_agent_and_its_host(self):  # M80
        name = self.started()
        self.assertTrue(wait_for(lambda: opsessions.terminal_status(self.dir(name))
                                 .get("agent_pid") is not None))
        agent = opsessions.terminal_status(self.dir(name))["agent_pid"]
        t0 = time.monotonic()
        out = self.loop.ok("10km", "session", "stop", name)
        self.assertLess(time.monotonic() - t0, 2 + 5)  # KILL_GRACE, and a margin
        self.assertIn(f"Stopped the agent of {name}", out)
        self.assertIs(self.alive(name), False)
        self.assertTrue(wait_for(lambda: not _exists(agent)))
        self.assertEqual(self.record(name)["status"], "active")
        self.assertTrue(self.exited(name))
        self.assertEqual(self.data().session(name)["exit_code"],
                         opsessions.terminal_status(self.dir(name))["code"])   # M110
        self.assertIn(self.data().session(name)["exit_code"], (128 + 1, 128 + 15, 128 + 9))
        # Stopped: it can be started again (M94).
        self.assertExit(self.loop.run("10km", "session", "run", name, "--terminal"), 0)
        self.assertTrue(self.alive(name))

    def test_cancel_closes_the_session(self):  # M81 H6
        name = self.started()
        self.assertTrue(wait_for(lambda: opsessions.terminal_status(self.dir(name))
                                 .get("agent_pid") is not None))
        agent = opsessions.terminal_status(self.dir(name))["agent_pid"]
        out = self.loop.ok("10km", "session", "cancel", name)
        self.assertIn("not merged", out)
        self.assertTrue(wait_for(lambda: not _exists(agent)))
        self.assertNotIn(name, [s["name"] for s in self.loop.sessions()])
        self.assertFalse(os.path.exists(self.dir(name)))
        self.assertIn(name, self.loop.branches("project"))
        got = self.data().session(name)   # H6: the closed, cancelled record
        self.assertEqual((got["cancelled"], got["kind"], got["session"]["status"]), (True, "interactive", "cancelled"))
        self.assertIsNone(got["exit_code"])     # M110: null once closed
        self.assertIn(("project", name), [(b["repo"], b["branch"]) for b in got["branches"]])

    def test_the_dispatcher_leaves_it_alone(self):  # M78
        self.loop.start()
        name = self.started()
        self.dispatch(OPERATOR_TIMEOUT="-1", SESSION_TIMEOUT="900", START_GRACE="0",
                      MAX_CONCURRENT_AGENTS="1")
        self.assertEqual(len(self.loop.active("planner")), 1)  # the operator doesn't count
        self.loop.ok("10km", "pause", "--now")
        self.assertEqual(self.record(name)["status"], "active")
        self.assertTrue(self.alive(name))


class TestTerminalTools(TerminalCase):
    @testenv.slow
    def test_read_from_an_offset_returns_exactly_the_bytes_after_it(self):  # M97
        name = self.started()
        self.type(name, b"caf\xc3\xa9 \x1b[1mbold\x1b[0m\r")
        self.assertTrue(wait_for(lambda: b"echo: caf" in self.log(name)))
        whole = self.log(name)
        got = self.read(name)
        self.assertEqual(base64.b64decode(got["data"]), whole)
        self.assertEqual((got["offset"], got["alive"], got["code"]), (len(whole), True, None))
        for offset in (0, 1, 7, len(whole) - 1, len(whole), len(whole) + 10):
            got = self.read(name, offset=offset)
            self.assertEqual(base64.b64decode(got["data"]), whole[offset:], offset)
            self.assertEqual(got["offset"], offset + len(whole[offset:]))
        chunks, offset = b"", 0
        while offset < len(whole):  # max_bytes pieces add up to the log
            got = self.read(name, offset=offset, max_bytes=5)
            self.assertLessEqual(len(base64.b64decode(got["data"])), 5)
            chunks += base64.b64decode(got["data"])
            offset = got["offset"]
        self.assertEqual(chunks, whole)
        self.type(name, b"exit 4\r")
        self.assertTrue(wait_for(lambda: self.exited(name)))
        got = self.read(name, offset=len(whole))
        self.assertEqual((got["alive"], got["code"]), (False, 4))
        with self.assertRaises(ToolError):
            self.read("operator-nobody-abcd1234")

    @testenv.slow
    def test_a_done_session_s_agent_is_alive_until_it_exits(self):  # M97
        name = self.started()
        self.loop.msm("session", "done", name, session=name)   # as its agent does
        self.assertEqual(self.record(name)["status"], "done")
        got = self.read(name)
        self.assertEqual((got["alive"], got["code"]), (True, None))   # still at its prompt
        self.assertIs(self.data().session(name)["session"]["alive"], True)   # sessions.get agrees
        self.type(name, b"exit 5\r")
        self.assertTrue(wait_for(lambda: self.exited(name)))
        got = self.read(name)
        self.assertEqual((got["alive"], got["code"]), (False, 5))

    @testenv.slow
    def test_closing_a_done_session_stops_its_agent(self):  # R345
        name = self.started()
        self.loop.msm("session", "done", name, session=name)   # then it stays at its prompt
        self.assertTrue(self.alive(name))
        cfg = config.Config({"LOOP_ROOT": self.loop.root, "MSM_DB": self.loop.db, "KILL_GRACE": "2"})
        sessions.close(cfg, name)                               # as the Curator's scripts do
        self.assertIs(self.alive(name), False)                  # not left running without its worktree
        self.assertEqual((self.record(name)["status"], self.record(name)["closed"]), ("done", 1))

    @testenv.slow
    def test_write_and_resize(self):  # M98 M99
        name = self.started()
        tools = self.tools()
        out = tools["sessions.terminal_resize"]["handler"]({"name": name, "cols": 99, "rows": 33})
        self.assertEqual(out["code"], 0)
        self.assertTrue(wait_for(lambda: b"winch 33 99" in self.log(name)), self.log(name))
        out = self.type(name, b"hi\r")
        self.assertEqual((out["code"], out["stderr"]), (0, ""))
        self.assertTrue(wait_for(lambda: b"echo: hi" in self.log(name)), self.log(name))
        self.assertEqual(self.type(name, b"exit 0\r")["code"], 0)
        # Wait for what the tools go by: the exit code in terminal.json (M93, M98),
        # as well as the launcher's view (the host gone).
        self.assertTrue(wait_for(lambda: self.exited(name) and self.alive(name) is False),
                        self.log(name))
        for tool, args in (("sessions.terminal_write", {"name": name, "data": _b64(b"x")}),
                           ("sessions.terminal_resize", {"name": name, "cols": 10, "rows": 10})):
            with self.assertRaisesRegex(ToolError, "isn't alive"):
                tools[tool]["handler"](args)
        # Not base64, or not an interactive session of this loop: nothing written.
        with self.assertRaisesRegex(ToolError, "base64"):
            tools["sessions.terminal_write"]["handler"]({"name": name, "data": "!!"})
        plain = self.loop.session("operator", "ann")["name"]
        for bad in (plain, "..", "operator-nobody-abcd1234"):
            with self.assertRaisesRegex(ToolError, "no session|not an interactive"):
                self.type(bad, b"x")

    def test_absent_with_read_only(self):  # M100 M31
        cfg = config.Config({"LOOP_ROOT": self.loop.root, "MSM_DB": self.loop.db})
        listed = [t["name"] for t in mcp.Server(mcp.tools(cfg), open(os.devnull, "wb"),
                                                read_only=True).tools]
        self.assertIn("sessions.terminal_read", listed)
        for name in ("sessions.start_interactive", "sessions.restart_interactive",
                     "sessions.terminal_write", "sessions.terminal_resize"):
            self.assertNotIn(name, listed)


if __name__ == "__main__":
    unittest.main()
