"""`10km mcp`'s write tools (docs/requirements-mcp.md M28-M34, M58-M67, M106's
write-tool part).

The write tools run on tenkm.mcp.Server in this process, on a fixture loop
(tests/mtvfixtures.py), with stub msm and 10km scripts that record their argv,
environment, working directory, process session and stdin, and exit, print,
sleep or leave a child running as each test plans. `10km mcp` itself runs as a
subprocess for the tools/list checks. Every result is checked against its tool's
outputSchema with tests/schemacheck.py.
"""
import json
import os
import queue
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: E402  (test config, no caller env: tests/testenv.py)
import schemacheck  # noqa: E402
from mtvfixtures import make_loop  # noqa: E402

sys.path.insert(0, testenv.CODE)
from tenkm import config, mcp, mcpwrite  # noqa: E402

VERSION = "2026-07-28"
META = {"io.modelcontextprotocol/protocolVersion": VERSION,
        "io.modelcontextprotocol/clientCapabilities": {}}
CLIENT = {"io.modelcontextprotocol/clientInfo": {"name": "mtv", "version": "0.2"}}
WAIT = 60
WRITES = ["issues.answer", "issues.resolve", "issues.update", "issues.create", "loop.stop", "loop.kill",
          "loop.resume", "loop.start", "loop.dispatch", "budget.set", "schedules.create", "schedules.update",
          "schedules.run", "sessions.start_one_shot",
          "sessions.start_interactive", "sessions.restart_interactive", "sessions.terminal_write",
          "sessions.terminal_resize", "sessions.stop_agent", "sessions.cancel", "sessions.done"]

# The stub msm and 10km: one record per run in $STUB_DIR/runs.jsonl; what to do
# from $STUB_DIR/plan.json (exit, stdout, stderr, sleep, child).
STUB = r'''
import json, os, subprocess, sys, time
d = os.environ["STUB_DIR"]
try:
    with open(os.path.join(d, "plan.json")) as f:
        plan = json.load(f)
except OSError:
    plan = {}
rec = {"exe": os.path.basename(sys.argv[0]), "argv": sys.argv[1:],
       "LOOP_SESSION": os.environ.get("LOOP_SESSION"), "LOOP_ROOT": os.environ.get("LOOP_ROOT"),
       "cwd": os.getcwd(), "sid": os.getsid(0), "pid": os.getpid(),
       "stdin": sys.stdin.read(), "start": time.time()}
if plan.get("child"):
    # it ends on its own: when the test removes STUB_DIR, or after 120 s (no test kills it)
    c = subprocess.Popen([sys.executable, "-c", "import os, sys, time\n"
                          "for _ in range(600):\n"
                          "    if not os.path.isdir(sys.argv[1]):\n"
                          "        break\n"
                          "    time.sleep(0.2)\n", os.environ["STUB_DIR"]])
    rec["child"] = c.pid
with open(os.path.join(d, "runs.jsonl"), "a") as f:
    f.write(json.dumps(rec) + "\n")
sys.stdout.write(plan.get("stdout", "ok\n"))
sys.stderr.write(plan.get("stderr", ""))
sys.stdout.flush()
time.sleep(plan.get("sleep", 0))
with open(os.path.join(d, "ends.jsonl"), "a") as f:
    f.write(json.dumps({"pid": os.getpid(), "end": time.time()}) + "\n")
sys.exit(plan.get("exit", 0))
'''


def alive(pid):
    return testenv.running(pid)


class Out:
    """The server's stdout: replies by id."""

    def __init__(self):
        self.replies = queue.Queue()

    def write(self, data):
        for line in data.decode().splitlines():
            self.replies.put(json.loads(line))

    def flush(self):
        pass


class WriteCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="10km-mcpwrite-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.root = os.path.join(self.tmp, "loop")
        os.makedirs(self.root)
        make_loop(self.root, "basic")
        self.stubs = os.path.join(self.tmp, "bin")
        os.makedirs(self.stubs)
        for name in ("msm", "10km"):
            path = os.path.join(self.stubs, name)
            with open(path, "w") as f:
                f.write("#!/usr/bin/env python3\n" + STUB)
            os.chmod(path, 0o755)
        self.cfg = config.Config({"LOOP_ROOT": self.root})
        self.env = dict(testenv.clean_env(), STUB_DIR=self.tmp)
        self.next_id = 0
        self.got = {}


    def plan(self, **plan):
        with open(os.path.join(self.tmp, "plan.json"), "w") as f:
            json.dump(plan, f)

    def runs(self, name="runs.jsonl"):
        try:
            with open(os.path.join(self.tmp, name)) as f:
                return [json.loads(line) for line in f]
        except OSError:
            return []

    def server(self, env=None, read_only=False, timeout=mcpwrite.WRITE_TIMEOUT):
        self.tools = mcpwrite.write_tools(self.cfg, bin_dir=self.stubs,
                                          env=self.env if env is None else env, timeout=timeout)
        self.out = Out()
        self.srv = mcp.Server(self.tools, self.out, read_only=read_only,
                              info={"name": "10km", "version": "t"})
        return self.srv

    def send(self, name, arguments=None, client=True, method="tools/call"):
        if not hasattr(self, "srv"):
            self.server()
        self.next_id += 1
        meta = dict(META, **(CLIENT if client else {}))
        params = {"_meta": meta}
        if method == "tools/call":
            params.update(name=name, arguments=arguments or {})
        self.srv.handle_line(json.dumps({"jsonrpc": "2.0", "id": self.next_id, "method": method,
                                         "params": params}))
        return self.next_id

    def reply(self, request_id):
        deadline = time.time() + WAIT
        while request_id not in self.got:
            message = self.out.replies.get(timeout=max(0.1, deadline - time.time()))
            self.got[message["id"]] = message
        return self.got.pop(request_id)

    def call(self, name, arguments=None, client=True):
        """A tools/call result, checked against the tool's outputSchema."""
        message = self.reply(self.send(name, arguments, client))
        self.assertIn("result", message, message)
        result = message["result"]
        self.assertEqual(result["resultType"], "complete")
        if "structuredContent" in result:
            tool = next(t for t in self.tools if t["name"] == name)
            self.assertEqual(schemacheck.validate(tool["outputSchema"],
                                                  result["structuredContent"]), [], name)
        texts = [c for c in result["content"] if c["type"] == "text"]
        self.assertEqual(len(texts), 1, result)
        return result

    def ok(self, name, arguments=None, client=True):
        result = self.call(name, arguments, client)
        self.assertFalse(result["isError"], result)
        return result["structuredContent"]

    def error(self, name, arguments=None, client=True):
        result = self.call(name, arguments, client)
        self.assertTrue(result["isError"], result)
        return result


class TestArgv(WriteCase):
    def test_each_tool_runs_its_command(self):  # M58 M59 M61 M63 M66 M83 M89 M96 M117 M119 M32
        calls = [
            ("issues.answer", {"id": 1, "resolution": "yes"},
             ["msm", "issue", "update", "1", {"status": "answered", "resolution": "yes"}]),
            ("issues.resolve", {"id": 2, "resolution": "done"},
             ["msm", "issue", "update", "2", {"status": "resolved", "resolution": "done"}]),
            ("issues.update", {"id": 3, "severity": "blocking"},
             ["msm", "issue", "update", "3", {"severity": "blocking"}]),
            ("issues.update", {"id": 4, "urgent_if": "the build breaks", "assignee_role": "curator"},
             ["msm", "issue", "update", "4", {"urgent_if": "the build breaks",
                                              "assignee_role": "curator"}]),
            ("issues.update", {"id": 5, "urgent_if": ""}, ["msm", "issue", "update", "5",
                                                          {"urgent_if": None}]),
            ("issues.update", {"id": 5, "urgent_if": None, "severity": "low"},
             ["msm", "issue", "update", "5", {"urgent_if": None, "severity": "low"}]),
            ("issues.create", {"type": "backlog", "title": "T", "assignee_role": "planner",
                               "description": "D", "severity": "high", "urgent_if": "U"},
             ["msm", "issue", "create", {"type": "backlog", "title": "T", "description": "D",
                                         "assignee_role": "planner", "severity": "high",
                                         "urgent_if": "U"}]),
            ("loop.stop", {}, ["10km", "pause"]),
            ("loop.stop", {"reason": "lunch"}, ["10km", "pause", "lunch"]),
            ("loop.kill", {}, ["10km", "pause", "--now"]),
            ("loop.kill", {"reason": "fire"}, ["10km", "pause", "--now", "fire"]),
            ("loop.resume", {}, ["10km", "resume"]),
            ("loop.dispatch", {}, ["10km", "dispatch"]),
            ("loop.start", {}, ["10km", "start"]),
            ("budget.set", {"total": 250}, ["10km", "config", "set", "budget.total", "250"]),
            ("budget.set", {"total": 12.5}, ["10km", "config", "set", "budget.total", "12.5"]),
            ("sessions.done", {"name": "s-1"}, ["10km", "session", "done", "s-1"]),
            ("sessions.start_one_shot", {"user": "ann", "message": "fix the -- docs\nplease"},
             ["10km", "session", "start", "ann", "--detach", "--", "fix the -- docs\nplease"]),
            ("sessions.stop_agent", {"name": "s-2"}, ["10km", "session", "stop", "s-2"]),
            ("sessions.cancel", {"name": "s-3"}, ["10km", "session", "cancel", "s-3"]),
            ("sessions.start_interactive", {"user": "ann"},
             ["10km", "session", "start", "ann", "--terminal", "--cols", "120", "--rows", "36"]),
            ("sessions.start_interactive", {"user": "bo", "cols": 80, "rows": 24},
             ["10km", "session", "start", "bo", "--terminal", "--cols", "80", "--rows", "24"]),
            ("sessions.restart_interactive", {"name": "s-4"},
             ["10km", "session", "run", "s-4", "--terminal"]),
        ]
        for name, arguments, _ in calls:
            out = self.ok(name, arguments)
            self.assertEqual(out["code"], 0)
            self.assertEqual(out["stdout"], "ok\n")
            self.assertEqual(out["stderr"], "")
            self.assertIsInstance(out["secs"], float)
        runs = self.runs()
        self.assertEqual(len(runs), len(calls))
        for run, (name, _, want) in zip(runs, calls):
            got = [run["exe"]] + [json.loads(a) if a.startswith("{") else a for a in run["argv"]]
            self.assertEqual(got, want, name)
            self.assertEqual(run["LOOP_ROOT"], self.root)
            self.assertEqual(os.path.realpath(run["cwd"]), os.path.realpath(self.root))

    def test_schedule_tools_run_msm_and_10km(self):  # M116
        calls = [
            ("schedules.create", {"name": "health", "times": ["*/15 * * * *"], "prompt": "prompts/health.md",
                                  "timezone": "Europe/Oslo", "timeout": 60, "enabled": False},
             ["msm", "schedule", "create", {"name": "health", "times": ["*/15 * * * *"],
                                            "prompt": "prompts/health.md", "timezone": "Europe/Oslo",
                                            "timeout": 60, "enabled": False}]),
            ("schedules.create", {"name": "digest", "times": ["@daily"], "prompt": "p.md"},
             ["msm", "schedule", "create", {"name": "digest", "times": ["@daily"],
                                            "prompt": "p.md"}]),
            ("schedules.update", {"name": "health", "times": ["@hourly"], "timezone": ""},
             ["msm", "schedule", "update", "health", {"times": ["@hourly"], "timezone": None}]),
            ("schedules.update", {"name": "health", "timezone": None, "timeout": None},  # R58
             ["msm", "schedule", "update", "health", {"timezone": None, "timeout": None}]),
            ("schedules.run", {"name": "health"}, ["10km", "schedule", "run", "health"]),
        ]
        for name, arguments, _ in calls:
            self.assertEqual(self.ok(name, arguments)["code"], 0)
        for run, (name, _, want) in zip(self.runs(), calls):
            got = [run["exe"]] + [json.loads(a) if a.startswith("{") else a for a in run["argv"]]
            self.assertEqual(got, want, name)
        for name, arguments in (("schedules.update", {"name": "health"}),
                                ("schedules.create", {"name": " ", "times": ["@daily"], "prompt": "x"}),
                                ("schedules.create", {"name": "x", "times": [1], "prompt": "x"}),
                                ("schedules.create", {"name": "x", "times": ["@daily"], "prompt": " "}),
                                ("schedules.run", {"name": ""})):
            with self.subTest(tool=name, arguments=arguments):
                self.error(name, arguments)
        self.assertEqual(len(self.runs()), len(calls))  # M62: nothing ran

    def test_create_issue_defaults(self):  # M61
        self.ok("issues.create", {"type": "escalation", "title": "T", "assignee_role": "operator"})
        payload = json.loads(self.runs()[0]["argv"][2])
        self.assertEqual(payload, {"type": "escalation", "title": "T",
                                   "assignee_role": "operator", "severity": "low"})
        for arguments, argument in (
                ({"type": "backlog", "title": "T", "assignee_role": "planner",
                  "severity": "urgent"}, "severity"),
                ({"type": "backlog", "title": "T"}, "assignee_role"),
                ({"type": "backlog", "title": "T", "assignee_role": "planner",
                  "operator": "alice"}, "operator")):
            result = self.error("issues.create", arguments)
            self.assertIn(f"argument {argument}", result["content"][0]["text"])
        self.assertEqual(len(self.runs()), 1)

    def test_tools_in_order_with_the_result_schema(self):  # M15 M34
        tools = mcpwrite.write_tools(self.cfg)
        self.assertEqual([t["name"] for t in tools], WRITES)
        for t in tools:
            self.assertTrue(t["write"])
            self.assertEqual(t["outputSchema"]["required"], ["code", "stdout", "stderr", "secs"])
            for key in ("inputSchema", "outputSchema"):
                self.assertLessEqual(schemacheck.keywords(t[key]), schemacheck.ALLOWED)
        names = [t["name"] for t in mcp.tools(self.cfg)]
        self.assertEqual(names[-len(WRITES):], WRITES)  # after the read tools

    def test_commands_from_this_10kms_own_bin(self):  # M32
        runner = mcpwrite.Runner(self.cfg, env={"PATH": "/usr/bin"})
        self.assertEqual(runner.bin_dir, config.BIN)
        self.assertEqual(runner.env["PATH"].split(os.pathsep)[0], config.BIN)
        for name in ("msm", "10km"):
            self.assertTrue(os.access(os.path.join(config.BIN, name), os.X_OK))

    def test_reason_never_becomes_the_now_option(self):  # M63
        result = self.error("loop.stop", {"reason": "--now"})
        self.assertIn("reason", result["content"][0]["text"])
        self.assertEqual(self.runs(), [])


class TestIdentity(WriteCase):
    def test_loop_session_passed_through(self):  # M30
        self.server(env=dict(self.env, LOOP_SESSION="cycle1-worker1-abcdefgh"))
        self.ok("issues.answer", {"id": 7, "resolution": "r"})
        self.ok("loop.resume")
        for run in self.runs():
            self.assertEqual(run["LOOP_SESSION"], "cycle1-worker1-abcdefgh")

    def test_loop_session_absent_for_the_operator(self):  # M28 M29
        env = dict(self.env)
        env.pop("LOOP_SESSION", None)
        self.server(env=env)
        self.ok("issues.answer", {"id": 7, "resolution": "r"})
        self.assertIsNone(self.runs()[0]["LOOP_SESSION"])

    def test_server_environment_by_default(self):  # M28
        with mock.patch.dict(os.environ, {"LOOP_SESSION": "agent-x", "STUB_DIR": self.tmp}):
            tools = mcpwrite.write_tools(self.cfg, bin_dir=self.stubs)
        tools[WRITES.index("loop.resume")]["handler"]({})
        self.assertEqual(self.runs()[0]["LOOP_SESSION"], "agent-x")

    def test_msm_rules_apply_not_the_servers(self):  # M30 M34
        """A refusal by msm (here: the stub exiting EPERM) is the tool's isError result,
        with msm's code and output; the server adds no check of its own."""
        self.plan(exit=3, stdout="", stderr='{"code": 3, "message": "not yours"}\n')
        self.server(env=dict(self.env, LOOP_SESSION="cycle1-worker1-abcdefgh"))
        result = self.error("issues.answer", {"id": 7, "resolution": "r"})
        self.assertEqual(result["structuredContent"]["code"], 3)
        self.assertIn("not yours", result["structuredContent"]["stderr"])
        self.assertIn("exited 3", result["content"][0]["text"])
        self.assertIn("not yours", result["content"][0]["text"])

    def test_read_only_hides_the_write_tools(self):  # M31
        srv = self.server(read_only=True)
        self.assertEqual(srv.tools, [])
        reply = self.reply(self.send("issues.answer", {"id": 7, "resolution": "r"}))
        self.assertEqual(reply["error"]["code"], -32602)
        self.assertIn("Unknown tool", reply["error"]["message"])
        listed = self.reply(self.send(None, method="tools/list"))["result"]["tools"]
        self.assertEqual(listed, [])
        self.assertEqual(self.runs(), [])

    def test_read_only_command(self):  # M31 M66 M100
        def names(*args):
            p = subprocess.run([os.path.join(testenv.BIN, "10km"), "mcp", *args],
                               input=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list",
                                                 "params": {"_meta": META}}) + "\n" +
                               json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                           "params": {"_meta": META, "name": "loop.resume"}}) + "\n",
                               capture_output=True, text=True, timeout=WAIT,
                               env=dict(testenv.clean_env(), LOOP_ROOT=self.root))
            replies = {m["id"]: m for m in map(json.loads, p.stdout.splitlines())}
            return [t["name"] for t in replies[1]["result"]["tools"]], replies[2]
        everything, _ = names()
        self.assertEqual(everything[-len(WRITES):], WRITES)
        read_only, call = names("--read-only")
        self.assertFalse(set(WRITES) & set(read_only))
        self.assertEqual(read_only, [n for n in everything if n not in WRITES])
        self.assertEqual(call["error"]["code"], -32602)


class TestResults(WriteCase):
    def test_exit_codes(self):  # M34
        for code in (0, 1, 7):
            self.plan(exit=code, stdout="out\n", stderr="err\n")
            result = self.call("loop.dispatch")
            self.assertEqual(result["isError"], code != 0)
            self.assertEqual(result["structuredContent"],
                             dict(result["structuredContent"], code=code, stdout="out\n",
                                  stderr="err\n"))

    def test_time_out_kills_the_command_and_what_it_started(self):  # M33
        self.plan(sleep=60, child=True)
        self.server(timeout=1)
        t0 = time.monotonic()
        result = self.error("loop.dispatch")
        self.assertLess(time.monotonic() - t0, 30)
        out = result["structuredContent"]
        self.assertIsNone(out["code"])
        self.assertIn("timed out after 1 s", out["stderr"])
        self.assertIn("timed out", result["content"][0]["text"])
        self.assertGreaterEqual(out["secs"], 1)
        run = self.runs()[0]
        deadline = time.time() + 10
        while (alive(run["pid"]) or alive(run["child"])) and time.time() < deadline:
            time.sleep(0.1)
        self.assertFalse(alive(run["pid"]))
        self.assertFalse(alive(run["child"]))
        self.assertEqual(self.runs("ends.jsonl"), [])

    def test_default_time_out_is_120_s(self):  # M33
        self.assertEqual(mcpwrite.WRITE_TIMEOUT, 120)
        self.assertEqual(mcpwrite.Runner(self.cfg).timeout, 120)

    def test_empty_arguments_run_nothing(self):  # M62 M19
        cases = [("issues.answer", {"id": 7, "resolution": "  \n"}, "resolution"),
                 ("issues.resolve", {"id": 7, "resolution": ""}, "resolution"),
                 ("issues.create", {"type": "backlog", "title": " ",
                                    "assignee_role": "planner"}, "title"),
                 ("issues.create", {"type": " ", "title": "T", "assignee_role": "planner"},
                  "type"),
                 ("issues.answer", {"id": 0, "resolution": "r"}, "id"),
                 ("issues.answer", {"id": "3", "resolution": "r"}, "id"),  # M41: ids are integers
                 ("issues.answer", {"id": True, "resolution": "r"}, "id"),
                 ("sessions.done", {"name": ""}, "name"),
                 ("sessions.stop_agent", {"name": " "}, "name"),
                 ("sessions.cancel", {}, "name"),
                 ("sessions.start_one_shot", {"user": "ann", "message": " \n"}, "message"),
                 ("sessions.start_one_shot", {"user": "", "message": "go"}, "user"),
                 ("sessions.start_interactive", {"user": " "}, "user"),
                 ("sessions.start_interactive", {"user": "ann", "cols": 0}, "cols"),
                 ("sessions.start_interactive", {"user": "ann", "rows": 5000}, "rows"),
                 ("sessions.restart_interactive", {"name": ""}, "name"),
                 ("sessions.terminal_write", {"name": "", "data": "eA=="}, "name"),
                 ("sessions.terminal_resize", {"name": " ", "cols": 1, "rows": 1}, "name"),
                 ("issues.answer", {"id": 7}, "resolution"),
                 ("issues.update", {"id": 0, "severity": "low"}, "id"),  # M117
                 ("issues.update", {"id": "3", "severity": "low"}, "id"),
                 ("issues.update", {"id": True, "severity": "low"}, "id"),
                 ("issues.update", {"id": 3}, "severity"),
                 ("issues.update", {"id": 3, "severity": "urgent"}, "severity"),
                 ("issues.update", {"id": 3, "assignee_role": " "}, "assignee_role"),
                 ("issues.update", {"id": 3, "assignee_role": None}, "assignee_role"),
                 ("issues.update", {"id": 3, "urgent_if": 5}, "urgent_if"),
                 ("issues.update", {"id": 3, "severity": "low", "operator": "alice"},
                  "operator"),  # M19: no text to sign, so no operator
                 ("issues.update", {"id": 3, "severity": "low", "title": "x"}, "title"),
                 ("budget.set", {"total": 0}, "total"),  # M119: a number above 0
                 ("budget.set", {"total": -5}, "total"),
                 ("budget.set", {"total": "100"}, "total"),
                 ("budget.set", {"total": True}, "total"),
                 ("budget.set", {"total": 10 ** 400}, "total"),  # no float holds it
                 ("budget.set", {}, "total"),
                 ("issues.create", {}, "type")]
        for name, arguments, argument in cases:
            result = self.error(name, arguments)
            self.assertIn(f"argument {argument}", result["content"][0]["text"], name)
            self.assertNotIn("structuredContent", result)
        self.assertEqual(self.runs(), [])

    def test_never_touches_the_database(self):  # M32
        db = self.cfg.db
        with open(db, "rb") as f:
            before = f.read()
        with mock.patch("sqlite3.connect", side_effect=AssertionError("opened loop.db")):
            self.ok("issues.answer", {"id": 7, "resolution": "r"})
            self.ok("loop.kill", {"reason": "x"})
            self.ok("sessions.done", {"name": "s"})
        with open(db, "rb") as f:
            self.assertEqual(f.read(), before)
        self.assertIsNotNone(sqlite3.connect)


class TestOperator(WriteCase):
    def test_operator_and_client_appended(self):  # M60
        self.ok("issues.answer", {"id": 7, "resolution": "go", "operator": "ann"})
        self.ok("issues.resolve", {"id": 7, "resolution": "done", "operator": "ann"},
                client=False)
        self.ok("issues.answer", {"id": 7, "resolution": "plain"})
        self.ok("issues.answer", {"id": 7, "resolution": "blank", "operator": " "})
        got = [json.loads(r["argv"][3])["resolution"] for r in self.runs()]
        # After a blank line, as mtv 0.1 did (cycle 4 Planner decision).
        self.assertEqual(got, ["go\n\n(by ann via mtv)", "done\n\n(by ann via unknown)", "plain",
                               "blank"])


class TestRealMsm(WriteCase):
    """issues.update with this 10km's own msm, on a fresh database in the test's
    temporary loop: msm's rules decide (M30, M117)."""

    def msm(self, *args, session=None):
        env = dict(self.env, LOOP_ROOT=self.real)
        env.pop("LOOP_SESSION", None)
        if session:
            env["LOOP_SESSION"] = session
        p = subprocess.run([sys.executable, os.path.join(testenv.BIN, "msm"), *args], env=env,
                           capture_output=True, text=True, timeout=WAIT)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def update(self, issue, severity, session=None):
        env = dict(self.env)
        env.pop("LOOP_SESSION", None)
        if session:
            env["LOOP_SESSION"] = session
        self.tools = mcpwrite.write_tools(config.Config({"LOOP_ROOT": self.real}), env=env)
        self.srv = mcp.Server(self.tools, self.out, info={"name": "10km", "version": "t"})
        return self.call("issues.update", {"id": issue, "severity": severity})

    def setUp(self):
        super().setUp()
        self.real = os.path.join(self.tmp, "real")
        os.makedirs(self.real)
        self.out = Out()
        self.msm("init")

    def test_create_returns_the_issue(self):  # M61
        self.msm("issue", "create", json.dumps({"type": "backlog", "title": "first"}))
        self.tools = mcpwrite.write_tools(config.Config({"LOOP_ROOT": self.real}), env=self.env)
        self.srv = mcp.Server(self.tools, self.out, info={"name": "10km", "version": "t"})
        out = self.ok("issues.create", {"type": "escalation", "title": "Which way?",
                                        "assignee_role": "operator", "severity": "high"})
        issue = json.loads(out["stdout"])
        self.assertEqual((issue["id"], issue["type"], issue["severity"], issue["status"]),
                         (2, "escalation", "high", "open"))
        self.assertEqual(self.msm("issue", "get", "2")["title"], "Which way?")
        refused = self.call("issues.create", {"type": "backlog", "title": "t",
                                              "assignee_role": "nobody"})
        self.assertTrue(refused["isError"])  # msm checks the assignee (R417)
        self.assertEqual(refused["structuredContent"]["code"], 1)  # EINVAL

    def test_assignee_and_urgent_if(self):  # M117
        self.msm("issue", "create", json.dumps({"type": "backlog", "title": "t",
                                                "assignee_role": "planner", "urgent_if": "x"}))
        self.tools = mcpwrite.write_tools(config.Config({"LOOP_ROOT": self.real}), env=self.env)
        self.srv = mcp.Server(self.tools, self.out, info={"name": "10km", "version": "t"})
        self.ok("issues.update", {"id": 1, "assignee_role": "curator", "urgent_if": ""})
        issue = self.msm("issue", "get", "1")
        self.assertEqual((issue["assignee_role"], issue["urgent_if"]), ("curator", None))
        refused = self.call("issues.update", {"id": 1, "assignee_role": "nobody"})
        self.assertTrue(refused["isError"])  # msm checks the assignee (R417)
        self.assertEqual(refused["structuredContent"]["code"], 1)
        self.assertEqual(self.msm("issue", "get", "1")["assignee_role"], "curator")

    def test_operator_and_agents_change_severity(self):  # M117 M30
        backlog = json.dumps({"type": "backlog", "title": "t", "assignee_role": "planner"})
        for _ in range(3):
            self.msm("issue", "create", backlog)
        self.msm("issue", "update", "2", json.dumps({"status": "answered", "resolution": "a"}))
        self.msm("issue", "update", "3", json.dumps({"status": "resolved", "resolution": "r"}))
        operator = self.msm("session", "create", "operator", "alice")["name"]
        self.msm("session", "done", operator)
        self.msm("loop", "start")
        curator = self.msm("session", "create", "curator")["name"]

        self.assertFalse(self.update(1, "high")["isError"])  # the operator, open
        self.assertFalse(self.update(2, "blocking")["isError"])  # answered
        self.assertFalse(self.update(1, "blocking", session=curator)["isError"])  # an agent
        # msm keeps no rule against changing a resolved issue's fields (R314 orders
        # its status only), so its severity can still change.
        self.assertFalse(self.update(3, "high")["isError"])
        got = {i: self.msm("issue", "get", str(i)) for i in (1, 2, 3)}
        self.assertEqual({i: r["severity"] for i, r in got.items()},
                         {1: "blocking", 2: "blocking", 3: "high"})
        self.assertEqual([got[i]["status"] for i in (1, 2, 3)], ["open", "answered", "resolved"])
        missing = self.update(99, "low")
        self.assertTrue(missing["isError"])
        self.assertEqual(missing["structuredContent"]["code"], 3)  # ENOENT


class TestBudgetSet(WriteCase):
    def test_sets_the_budget_with_10km_config(self):  # M119
        """This 10km's own `10km config set`: the operator sets it; a session is refused."""
        env = dict(self.env)
        env.pop("LOOP_SESSION", None)
        self.tools = mcpwrite.write_tools(self.cfg, env=env)
        self.out = Out()
        self.srv = mcp.Server(self.tools, self.out, info={"name": "10km", "version": "t"})
        self.assertIn("BUDGET_TOTAL=40", self.ok("budget.set", {"total": 40})["stdout"])
        with open(os.path.join(self.root, ".10km", "config.json")) as f:
            self.assertEqual(json.load(f)["BUDGET_TOTAL"], "40")
        self.tools = mcpwrite.write_tools(self.cfg, env=dict(env, LOOP_SESSION="cycle3-worker1-cccc"))
        self.srv = mcp.Server(self.tools, self.out, info={"name": "10km", "version": "t"})
        refused = self.error("budget.set", {"total": 99})
        self.assertNotEqual(refused["structuredContent"]["code"], 0)
        with open(os.path.join(self.root, ".10km", "config.json")) as f:
            self.assertEqual(json.load(f)["BUDGET_TOTAL"], "40")


class TestSerialised(WriteCase):
    def test_writes_run_one_at_a_time_in_order(self):  # M27
        self.plan(sleep=0.5)
        ids = [self.send("loop.dispatch"), self.send("loop.resume"), self.send("loop.dispatch")]
        for i in ids:
            self.assertFalse(self.reply(i)["result"]["isError"])
        runs, ends = self.runs(), {e["pid"]: e["end"] for e in self.runs("ends.jsonl")}
        self.assertEqual([r["argv"] for r in runs], [["dispatch"], ["resume"], ["dispatch"]])
        for a, b in zip(runs, runs[1:]):
            self.assertLessEqual(ends[a["pid"]], b["start"])


class TestStart(WriteCase):
    def test_start_is_detached_and_returns_once_started(self):  # M64
        """The stub leaves a child running with its stdout: the call still returns, in a
        process session of its own, with stdin closed."""
        self.plan(child=True, stdout="run-loop started\n")
        t0 = time.monotonic()
        out = self.ok("loop.start")
        self.assertLess(time.monotonic() - t0, 30)
        self.assertEqual(out["stdout"], "run-loop started\n")
        run = self.runs()[0]
        self.assertTrue(alive(run["child"]))  # outlives the call
        self.assertNotEqual(run["sid"], os.getsid(0))
        self.assertEqual(run["sid"], run["pid"])  # a session leader
        self.assertEqual(run["stdin"], "")

    def test_start_and_dispatch_are_refused_in_a_session(self):  # M64 M63 R384
        """The real `10km start` and `10km dispatch`, which refuse before doing anything."""
        self.tools = mcpwrite.write_tools(self.cfg, bin_dir=config.BIN, env=dict(
            self.env, LOOP_ROOT=self.root, LOOP_SESSION="cycle1-worker1-abcdefgh"))
        self.out = Out()
        self.srv = mcp.Server(self.tools, self.out, read_only=False,
                              info={"name": "10km", "version": "t"})
        beat = os.path.join(self.root, ".10km", "dispatch.json")
        before = testenv.read(beat)
        for tool, command in (("loop.start", "start"), ("loop.dispatch", "dispatch")):
            result = self.error(tool)
            self.assertEqual(result["structuredContent"]["code"], 1)
            self.assertIn(f"10km {command}: refused in session cycle1-worker1-abcdefgh",
                          result["structuredContent"]["stderr"])
        self.assertFalse(os.path.exists(os.path.join(self.root, ".10km", "run-loop.log")))
        self.assertEqual(testenv.read(beat), before)  # no pass ran

    def test_no_start_in_a_container(self):  # M65
        self.server(env=dict(self.env, TENKM_CONTAINER="1"))
        result = self.error("loop.start")
        text = result["content"][0]["text"]
        self.assertIn("container", text)
        self.assertIn("scheduler", text)
        self.assertEqual(self.runs(), [])
        self.ok("loop.resume")  # other writes still run there
        self.assertTrue(mcpwrite.in_container({"TENKM_CONTAINER": "1"}))
        self.assertFalse(mcpwrite.in_container({}))
        self.assertFalse(mcpwrite.in_container({"TENKM_CONTAINER": "0"}))

    def test_image_marks_the_container(self):  # M65
        with open(os.path.join(testenv.CODE, "Dockerfile")) as f:
            self.assertRegex(f.read(), r"\n\s*TENKM_CONTAINER=1\b")


class TestDescriptions(unittest.TestCase):
    def test_say_what_runs_and_what_cant_be_undone(self):  # M67
        tools = {t["name"]: t["description"] for t in
                 mcpwrite.write_tools(config.Config({"LOOP_ROOT": "/nonexistent"}))}
        runs = {"issues.answer": "msm issue update", "issues.resolve": "msm issue update",
                "issues.update": "msm issue update",
                "issues.create": "msm issue create", "loop.stop": "10km pause",
                "loop.kill": "10km pause --now", "loop.resume": "10km resume",
                "loop.start": "10km start", "loop.dispatch": "10km dispatch",
                "budget.set": "10km config set budget.total",
                "sessions.done": "10km session done",
                "schedules.create": "msm schedule create", "schedules.update": "msm schedule update",
                "schedules.run": "10km schedule run",
                "sessions.start_one_shot": "10km session start <user> --detach --",
                "sessions.stop_agent": "10km session stop", "sessions.cancel": "10km session cancel",
                "sessions.start_interactive": "10km session start <user> --terminal",
                "sessions.restart_interactive": "10km session run <name> --terminal"}
        writes = {"sessions.terminal_write": "terminal.in",  # M98, M99: the FIFOs directly
                  "sessions.terminal_resize": "terminal.ctl"}
        self.assertEqual(set(runs) | set(writes), set(WRITES))
        for name, command in runs.items():
            self.assertIn(f"runs `{command}", tools[name], name)
            self.assertRegex(tools[name], r"can't|not merged|undoes|undone|again", name)
        for name, fifo in writes.items():
            self.assertRegex(tools[name], rf"writes .* to its {fifo}", name)
            self.assertRegex(tools[name], r"can't|again", name)
        kill = tools["loop.kill"]
        for consequence in ("agents", "stopped", "sessions expired", "not merged"):
            self.assertIn(consequence, kill)
        cancel = tools["sessions.cancel"]  # M67
        for consequence in ("won't be merged", "Uncommitted changes are lost", "branches"):
            self.assertIn(consequence, cancel)


if __name__ == "__main__":
    unittest.main()
