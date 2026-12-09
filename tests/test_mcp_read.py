"""`10km mcp`'s read tools through the server, on every fixture loop
(docs/requirements-mcp.md M12-M16, M41-M57, M76, M106's protocol part).

Each test starts `10km mcp` as a subprocess on loops built by tests/mtvfixtures.py
(every kind it defines, and a loop that has never run), discovers it, lists its
tools and calls every read tool, at its defaults and with the limits mtv passes;
each structuredContent is checked against the tool's outputSchema with
tests/schemacheck.py. The data itself is checked against mtv 0.1's golden files in
tests/test_loopdata.py; here, what the wire carries.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: E402  (test config, no caller env: tests/testenv.py)
import mcpcalls  # noqa: E402
import schemacheck  # noqa: E402
import sessionfixtures  # noqa: E402
from test_mcp import Client, META, VERSION  # noqa: E402

BUDGET = 16 * 1024  # M57, bytes of the serialised tools/call result


class ReadCase(unittest.TestCase):
    """`10km mcp` on fixture loops, one server per loop."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="10km-mcp-read-")
        cls.kinds = mcpcalls.kinds()
        cls.roots = {kind: mcpcalls.build(os.path.join(cls.tmp, kind or "never-run"), kind)
                     for kind in cls.kinds + (None,)}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def start(self, kind, *args):
        env = dict(testenv.clean_env(), LOOP_ROOT=self.roots[kind])
        p = subprocess.Popen([os.path.join(testenv.BIN, "10km"), "mcp", *args],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, env=env)
        self.addCleanup(self._stop, p)
        return Client(p.stdin, p.stdout)

    @staticmethod
    def _stop(p):
        if p.poll() is None:
            p.kill()
        p.wait()
        for f in (p.stdin, p.stdout):
            f.close()

    def call_all(self, client, calls):
        """Pipeline every call (M25), then the results in call order."""
        ids = [client.request("tools/call", {"name": t, "arguments": a}) for t, a in calls]
        return [client.reply(i) for i in ids]

    def assertConforms(self, tool, message, label):
        self.assertIn("result", message, label)
        result = message["result"]
        self.assertEqual(result["resultType"], "complete", label)  # M12
        self.assertEqual(result["_meta"]["io.modelcontextprotocol/serverInfo"]["name"], "10km")
        self.assertFalse(result["isError"], f"{label}: {result['content']}")
        data = result["structuredContent"]
        self.assertIsInstance(data, dict, label)
        self.assertEqual(schemacheck.validate(tool["outputSchema"], data), [], label)
        texts = [c for c in result["content"] if c["type"] == "text"]  # M16
        self.assertEqual(len(texts), 1, label)
        text = texts[0]["text"]
        self.assertTrue(text.startswith(tool["name"] + ":"), f"{label}: {text}")
        self.assertNotIn("\n", text, label)
        self.assertLessEqual(len(text), 300, label)
        self.assertNotEqual(text, json.dumps(data), label)


class TestReadTools(ReadCase):
    def test_discover_and_list_on_every_fixture(self):  # M14 M15 M106
        self.assertIn("basic", self.kinds)
        for kind in self.kinds + (None,):
            with self.subTest(fixture=kind):
                c = self.start(kind)
                discover = c.result("server/discover")
                self.assertEqual(discover["supportedVersions"], [VERSION])
                self.assertIn(os.path.abspath(self.roots[kind]), discover["instructions"])
                names = [t["name"] for t in c.result("tools/list")["tools"]]
                self.assertEqual(names[:len(mcpcalls.READ_TOOLS)], list(mcpcalls.READ_TOOLS))
                listed = c.result("tools/list", meta=dict(META))["tools"]
                self.assertEqual([t["name"] for t in listed], names)  # M15: fixed

    def test_read_only_lists_the_same_read_tools(self):  # M15 M31
        c = self.start("basic", "--read-only")
        tools = c.result("tools/list")["tools"]
        self.assertEqual([t["name"] for t in tools], list(mcpcalls.READ_TOOLS))

    def test_every_read_tool_conforms_on_every_fixture(self):  # M16 M41-M56 M106
        called = set()
        for kind in self.kinds:
            c = self.start(kind)
            tools = {t["name"]: t for t in c.result("tools/list")["tools"]}
            calls = mcpcalls.calls(self.roots[kind])
            called |= {t for t, _ in calls}
            for (tool, args), message in zip(calls, self.call_all(c, calls)):
                label = f"{kind}: {tool} {json.dumps(args)}"
                with self.subTest(label):
                    self.assertConforms(tools[tool], message, label)
        self.assertEqual(called, set(mcpcalls.READ_TOOLS))  # every read tool, on some record

    def test_limits_are_honoured_through_the_server(self):  # M42 M45 M47 M49 M52
        c = self.start("mixed")
        page = c.tool("cycles.list", {"offset": 10, "limit": 5})["structuredContent"]
        self.assertEqual((page["total"], page["offset"], [r["id"] for r in page["rows"]]),
                         (12, 10, [2, 1]))
        self.assertEqual(len(c.tool("cycles.list", {})["structuredContent"]["rows"]), 12)
        spans = c.tool("sessions.timeline", {"limit": 2})["structuredContent"]
        self.assertEqual(len(spans["rows"]), 2)
        c = self.start("basic")
        issues = c.tool("issues.list", {"type": "escalation", "q": "LICEN"})["structuredContent"]
        self.assertEqual([r["id"] for r in issues["rows"]], [2])  # M48; M41: ids are integers
        self.assertEqual([r["name"] for r in c.tool("schedules.list", {})["structuredContent"]["rows"]],
                         ["auditor"])
        log = c.tool("sessions.log", {"name": "cycle3-worker1-cccc", "tail_bytes": 40})
        self.assertTrue(log["structuredContent"]["truncated"])  # M51

    def test_session_worktrees_and_commits_through_the_server(self):  # M84 M85 M110 M111
        c = self.start("sessions")
        names = [t["name"] for t in c.result("tools/list")["tools"]]
        self.assertEqual(names.index("sessions.worktrees"), names.index("sessions.search") + 1)
        result = c.tool("sessions.worktrees", {"name": sessionfixtures.ACTIVE, "max_commits": 1})
        proj = result["structuredContent"]["repos"][1]
        self.assertEqual((proj["repo"], proj["curated_branch"], proj["ahead"], proj["behind"],
                          len(proj["commits"]), proj["commits_truncated"], proj["files_total"]),
                         ("proj", "trunk", 2, 1, 1, True, 3))
        self.assertEqual(result["content"][0]["text"],
                         f"sessions.worktrees: {sessionfixtures.ACTIVE}, 2 repos; loop on "
                         f"{sessionfixtures.ACTIVE}: 0 ahead, 0 behind, 0 uncommitted; proj on "
                         f"{sessionfixtures.ACTIVE}: 2 ahead, 1 behind, 3 uncommitted")
        broken = c.tool("sessions.worktrees", {"name": sessionfixtures.BROKEN})
        self.assertTrue(broken["isError"])
        self.assertIn("no worktree of proj", broken["content"][0]["text"])
        removed = c.tool("sessions.get", {"name": sessionfixtures.REMOVED})
        self.assertEqual(len(removed["structuredContent"]["commits"]), 3)
        self.assertIn("3 commits on the curated branches", removed["content"][0]["text"])
        # M110, M111: exit_code and cancelled, through the server and in the summary.
        oneshot = c.tool("sessions.get", {"name": sessionfixtures.ONESHOT})
        self.assertEqual((oneshot["structuredContent"]["exit_code"], oneshot["structuredContent"]["cancelled"]),
                         (3, False))
        self.assertIn("agent exited 3", oneshot["content"][0]["text"])
        cancelled = c.tool("sessions.get", {"name": sessionfixtures.CANCELLED})["structuredContent"]
        self.assertEqual((cancelled["cancelled"], cancelled["exit_code"], cancelled["branches"][0]["subject"]),
                         (True, None, "Add d"))   # M110: null once closed

    def test_unknown_ids_are_tool_errors(self):  # M46
        c = self.start("basic")
        for (tool, args), message in zip(mcpcalls.unknown_ids(),
                                         self.call_all(c, mcpcalls.unknown_ids())):
            with self.subTest(tool=tool):
                result = message["result"]
                self.assertTrue(result["isError"], result)
                self.assertNotIn("structuredContent", result)
                self.assertIn(str(next(iter(args.values()))), result["content"][0]["text"])

    def test_bad_arguments_are_tool_errors_naming_them(self):  # M19
        c = self.start("basic")
        for tool, args, word in (("cycles.get", {"id": "one"}, "id"),
                                 ("cycles.list", {"limit": -1}, "limit"),
                                 ("metrics.buckets", {"by": "week"}, "by"),
                                 ("docs.get", {"name": "README"}, "name"),
                                 ("loop.live", {"verbose": True}, "verbose")):
            with self.subTest(tool=tool, args=args):
                result = c.tool(tool, args)
                self.assertTrue(result["isError"], result)
                self.assertIn(word, result["content"][0]["text"])

    def test_a_loop_that_has_never_run_is_served(self):  # M76
        c = self.start(None)
        tools = {t["name"]: t for t in c.result("tools/list")["tools"]}
        calls = list(mcpcalls.DEFAULTS) + [(t, a) for t, a in mcpcalls.unknown_ids()]
        for (tool, args), message in zip(calls, self.call_all(c, calls)):
            with self.subTest(tool=tool):
                result = message["result"]
                if result["isError"]:
                    self.assertIn("No loop database", result["content"][0]["text"])
                else:
                    self.assertConforms(tools[tool], message, tool)
        changes = c.tool("loop.changes", {})
        self.assertFalse(changes["isError"])
        self.assertEqual(c.tool("repos.status", {})["structuredContent"], {"repos": []})


class TestPayloadBudget(ReadCase):
    def test_defaults_under_16k_on_every_fixture(self):  # M57
        for kind in self.kinds:
            c = self.start(kind)
            root = self.roots[kind]
            calls = list(mcpcalls.DEFAULTS)
            # The tools that need an id: the first record's, at default parameters.
            for tool, args in mcpcalls.calls(root):
                if mcpcalls.required(tool) and tool not in {t for t, _ in calls}:
                    if len(args) == 1:
                        calls.append((tool, args))
            for (tool, args), message in zip(calls, self.call_all(c, calls)):
                with self.subTest(fixture=kind, tool=tool):
                    size = len(json.dumps(message["result"], separators=(",", ":")).encode())
                    limit = 4 * BUDGET if tool == "status.get" else BUDGET  # M57 exempts it
                    self.assertLess(size, limit, f"{kind}: {tool} {args}: {size} bytes")


class TestSdkConformance(unittest.TestCase):
    """`make conformance`'s script, when the SDK's Python is here (M107). The
    Curator's gate runs it as `make conformance`; this runs it in `make test` too,
    so a Worker sees it fail first."""

    def test_sdk_client_on_every_fixture(self):  # M107
        sdk = os.environ.get("MCP_SDK_PYTHON", "")
        if not (sdk and os.access(sdk, os.X_OK)):
            self.skipTest("MCP_SDK_PYTHON is not set to a Python with the MCP SDK")
        p = subprocess.run([sdk, os.path.join(testenv.TESTS, "sdk_conformance.py")],
                           env=testenv.clean_env(), capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, timeout=testenv.DEADLINE)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        for kind in mcpcalls.kinds() + ("never-run",):
            self.assertIn(f"ok   {kind}: ", p.stdout)
        self.assertIn("--read-only hides", p.stdout)


if __name__ == "__main__":
    unittest.main()
