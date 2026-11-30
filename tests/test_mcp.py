"""`10km mcp`: the MCP server's command, protocol, concurrency and loop.changes
(docs/requirements-mcp.md M1-M40, M106 protocol part, M108).

`10km mcp` runs as a subprocess on a temporary loop for the command and protocol
tests; the concurrency tests run tenkm.mcp.Server in this process, on pipes, with
dummy tools (a slow read, blocking writes) that the real server doesn't have yet.
Every tools/call result is checked against its tool's outputSchema with
tests/schemacheck.py, a validator independent of the server's own checks (M17).
"""
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: E402  (test config, no caller env: tests/testenv.py)
import schemacheck  # noqa: E402

sys.path.insert(0, testenv.CODE)
from tenkm import mcp  # noqa: E402
from tenkm.mcptools import ToolError  # noqa: E402

VERSION = "2026-07-28"
META = {"io.modelcontextprotocol/protocolVersion": VERSION,
        "io.modelcontextprotocol/clientCapabilities": {},
        "io.modelcontextprotocol/clientInfo": {"name": "tests", "version": "1"}}
WAIT = 30  # seconds to wait for a reply that must come


class Client:
    """A test client on a pair of binary streams: sends lines, collects replies."""

    def __init__(self, writer, reader):
        self.writer, self.reader = writer, reader
        self.lines = queue.Queue()  # raw lines, then None at EOF
        self.got = {}  # id -> reply, for replies read while waiting for another
        self.next_id = 0
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in iter(self.reader.readline, b""):
            self.lines.put(line)
        self.lines.put(None)

    def send_raw(self, data):
        self.writer.write(data if isinstance(data, bytes) else data.encode())
        self.writer.flush()

    def send(self, message):
        self.send_raw(json.dumps(message) + "\n")

    def request(self, method, params=None, meta=META, request_id=None):
        """Send a request; its id. meta=None leaves _meta out."""
        if request_id is None:
            self.next_id += 1
            request_id = self.next_id
        params = dict(params or {})
        if meta is not None:
            params["_meta"] = meta
        self.send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        return request_id

    def notify(self, method, params=None):
        self.send({"jsonrpc": "2.0", "method": method, "params": params or {}})

    def next_message(self, timeout=WAIT):
        line = self.lines.get(timeout=timeout)
        if line is None:
            raise EOFError("the server closed stdout")
        return json.loads(line)

    def reply(self, request_id, timeout=WAIT):
        """The reply to request_id, keeping any other reply read meanwhile."""
        deadline = time.time() + timeout
        while request_id not in self.got:
            message = self.next_message(max(0.01, deadline - time.time()))
            self.got[message.get("id")] = message
        return self.got.pop(request_id)

    def call(self, method, params=None, **kw):
        return self.reply(self.request(method, params, **kw))

    def result(self, method, params=None, **kw):
        message = self.call(method, params, **kw)
        assert "result" in message, message
        return message["result"]

    def tool(self, name, arguments=None, **kw):
        params = {"name": name}
        if arguments is not None:
            params["arguments"] = arguments
        return self.result("tools/call", params, **kw)

    def close(self):
        """Close the server's stdin; every message it sends until it closes stdout."""
        self.writer.close()
        rest = []
        while True:
            line = self.lines.get(timeout=WAIT)
            if line is None:
                return [json.loads(x) for x in rest]
            rest.append(line)


class McpCase(unittest.TestCase):
    """`10km mcp` as a subprocess on a temporary loop that has never run."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="10km-mcp-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.root = os.path.join(self.tmp, "root")
        os.makedirs(self.root)
        self.env = dict(testenv.clean_env(), LOOP_ROOT=self.root)

    def start(self, *args, command=None, env=None):
        command = command or os.path.join(testenv.BIN, "10km")
        p = subprocess.Popen([command, "mcp", *args], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             env=env or self.env)
        self.addCleanup(self._stop, p)
        client = Client(p.stdin, p.stdout)
        client.process = p
        return client

    def _stop(self, p):
        if p.poll() is None:
            p.kill()
        p.wait()
        for f in (p.stdin, p.stdout, p.stderr):
            try:
                f.close()
            except OSError:
                pass

    def assertError(self, message, code):
        self.assertIn("error", message, message)
        self.assertEqual(message["error"]["code"], code, message)
        self.assertNotIn("result", message)

    def assertComplete(self, result):  # M12
        self.assertEqual(result["resultType"], "complete")
        info = result["_meta"]["io.modelcontextprotocol/serverInfo"]
        self.assertEqual(info["name"], "10km")
        self.assertIsInstance(info["version"], str)
        self.assertTrue(info["version"])


class TestCommand(McpCase):
    def test_stdout_carries_only_mcp_messages_and_stdin_close_exits(self):  # M1 M2 M3
        c = self.start()
        c.request("server/discover")
        c.send_raw(b"not json\n")
        c.request("tools/list")
        rest = c.close()
        self.assertEqual(c.process.wait(timeout=WAIT), 0)
        self.assertEqual(len(rest), 3)  # every stdout line parsed as JSON
        for message in rest:
            self.assertEqual(message["jsonrpc"], "2.0")
        err = c.process.stderr.read().decode()
        self.assertIn("10km mcp:", err)  # its log goes to stderr

    def test_finishes_calls_already_read_when_stdin_closes(self):  # M3 M25
        c = self.start()
        ids = [c.request("tools/call", {"name": "loop.changes", "arguments": {}})
               for _ in range(5)]
        rest = c.close()
        self.assertEqual(sorted(m["id"] for m in rest), ids)
        self.assertEqual(c.process.wait(timeout=WAIT), 0)

    def test_finds_its_root_and_reads_its_settings_itself(self):  # M4 M5
        root = os.path.join(self.tmp, "loops", "alpha")
        testenv.loop_repo(os.path.join(root, "central", "loop"))
        with open(os.path.join(root, "central", "loop", "loop.env"), "w") as f:
            f.write('echo "loop.env noise"\n')
        os.makedirs(os.path.join(root, ".10km"))
        with open(os.path.join(root, ".10km", "config.json"), "w") as f:
            f.write('{"PROJECT_NAME": "hostloop"}\n')
        env = {k: v for k, v in testenv.clean_env().items() if k != "LOOP_ROOT"}
        # no 10km on PATH, nothing sourced
        env["PATH"] = os.pathsep.join([os.path.dirname(sys.executable), "/usr/bin", "/bin"])
        c = self.start(command=os.path.join(root, "central", "loop", "bin", "10km"), env=env)
        result = c.result("server/discover")
        self.assertIn("hostloop", result["instructions"])
        self.assertIn(os.path.realpath(root), os.path.realpath(
            result["instructions"].split(" at ", 1)[1].split(":", 1)[0]))
        self.assertEqual(c.close(), [])  # the noise went to stderr, not stdout

    def test_bad_option_exits_before_any_output(self):  # M1 M2
        p = subprocess.run([os.path.join(testenv.BIN, "10km"), "mcp", "--bogus"],
                           env=self.env, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                           timeout=WAIT)
        self.assertNotEqual(p.returncode, 0)
        self.assertEqual(p.stdout, "")
        self.assertIn("usage: 10km mcp [--read-only]", p.stderr)

    def test_unknown_command_names_itself_on_stderr_only(self):  # M6
        p = subprocess.run([os.path.join(testenv.BIN, "10km"), "frobnicate", "x"],
                           env=self.env, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                           timeout=WAIT)
        self.assertNotEqual(p.returncode, 0)
        self.assertEqual(p.stdout, "")
        self.assertIn("unknown command frobnicate", p.stderr)

    def test_runtime_imports_only_the_standard_library(self):  # M108
        tenkm_dir = os.path.join(testenv.CODE, "tenkm")
        script = ("import sys, json; sys.path.insert(0, sys.argv[1]); "
                  "from tenkm import cli, mcp, mcptools; "
                  "print(json.dumps(sorted(m.__file__ or '' for m in list(sys.modules.values()) "
                  "if getattr(m, '__file__', None))))")
        p = subprocess.run([sys.executable, "-S", "-c", script, testenv.CODE], env=self.env,
                           capture_output=True, text=True, timeout=WAIT)
        self.assertEqual(p.returncode, 0, p.stderr)
        for path in json.loads(p.stdout):
            self.assertNotIn("site-packages", path)
            self.assertTrue(path.startswith(tenkm_dir) or not path.startswith(testenv.CODE),
                            path)


class TestProtocol(McpCase):
    def test_discover(self):  # M7 M9 M12 M14
        c = self.start()
        result = c.result("server/discover")
        self.assertComplete(result)
        self.assertEqual(result["supportedVersions"], [VERSION])
        self.assertEqual(result["capabilities"], {"tools": {}})
        self.assertNotIn("\n", result["instructions"])
        self.assertIn(self.root, result["instructions"])
        self.assertIn("root", result["instructions"])  # the loop: the root's basename
        self.assertEqual(result["cacheScope"], "private")
        self.assertIsInstance(result["ttlMs"], int)

    def test_tools_list_is_fixed_and_schemas_stay_in_the_subset(self):  # M15 M16 M17
        c = self.start()
        first = c.result("tools/list")
        self.assertComplete(first)
        self.assertEqual(first["cacheScope"], "private")
        self.assertIsInstance(first["ttlMs"], int)
        c.tool("loop.changes", {})
        self.assertEqual(c.result("tools/list")["tools"], first["tools"])
        names = [t["name"] for t in first["tools"]]
        self.assertIn("loop.changes", names)
        self.assertEqual(len(names), len(set(names)))
        for tool in first["tools"]:
            self.assertEqual(set(tool), {"name", "description", "inputSchema", "outputSchema"})
            self.assertTrue(tool["description"])
            for key in ("inputSchema", "outputSchema"):
                self.assertEqual(tool[key]["type"], "object", tool["name"])
                self.assertLessEqual(schemacheck.keywords(tool[key]), schemacheck.ALLOWED,
                                     f"{tool['name']} {key}")

    def test_every_tool_without_required_arguments_conforms_to_its_output_schema(self):  # M16
        c = self.start("--read-only")  # write tools would change the loop: test_mcp_write.py
        for tool in c.result("tools/list")["tools"]:
            if tool["inputSchema"].get("required"):
                continue
            result = c.tool(tool["name"], {})
            self.assertComplete(result)
            if result.get("isError"):
                continue
            self.assertEqual(schemacheck.validate(tool["outputSchema"],
                                                  result["structuredContent"]), [], tool["name"])
            texts = [x for x in result["content"] if x["type"] == "text"]
            self.assertEqual(len(texts), 1)
            self.assertNotEqual(texts[0]["text"], json.dumps(result["structuredContent"]))

    def test_unknown_methods_and_the_old_handshake(self):  # M9 M13 M22
        c = self.start()
        for method in ("initialize", "ping", "resources/list", "subscriptions/listen",
                       "logging/setLevel"):
            self.assertError(c.call(method), -32601)
        self.assertComplete(c.result("server/discover"))  # and it carries on

    def test_required_meta(self):  # M10
        c = self.start()
        no_version = {k: v for k, v in META.items() if not k.endswith("protocolVersion")}
        no_caps = {k: v for k, v in META.items() if not k.endswith("clientCapabilities")}
        no_info = {k: v for k, v in META.items() if not k.endswith("clientInfo")}
        for method in ("server/discover", "tools/list", "tools/call"):
            params = {"name": "loop.changes", "arguments": {}} if method == "tools/call" else {}
            self.assertError(c.call(method, params, meta=None), -32602)
            self.assertError(c.call(method, params, meta=no_version), -32602)
            self.assertError(c.call(method, params, meta=no_caps), -32602)
            self.assertError(c.call(method, params, meta=dict(META, **{
                "io.modelcontextprotocol/clientCapabilities": "all"})), -32602)
            self.assertComplete(c.result(method, params, meta=no_info))  # optional

    def test_other_protocol_version(self):  # M7 M11
        c = self.start()
        for requested in ("2025-11-25", "2099-01-01"):
            m = c.call("server/discover", meta=dict(META, **{
                "io.modelcontextprotocol/protocolVersion": requested}))
            self.assertError(m, -32022)
            self.assertEqual(m["error"]["data"], {"supported": [VERSION], "requested": requested})
            m = c.call("tools/call", {"name": "loop.changes"}, meta=dict(META, **{
                "io.modelcontextprotocol/protocolVersion": requested}))
            self.assertError(m, -32022)

    def test_bad_tool_calls_are_invalid_params(self):  # M18
        c = self.start()
        self.assertError(c.call("tools/call", {"name": "no.such.tool", "arguments": {}}), -32602)
        self.assertError(c.call("tools/call", {"arguments": {}}), -32602)
        self.assertError(c.call("tools/call", {"name": 7, "arguments": {}}), -32602)
        self.assertError(c.call("tools/call", {"name": "loop.changes", "arguments": [1]}),
                         -32602)
        self.assertError(c.call("tools/call", {"name": "loop.changes", "arguments": "x"}),
                         -32602)
        c.send({"jsonrpc": "2.0", "id": 98, "method": "tools/call"})
        self.assertError(c.reply(98), -32602)  # no params at all: no _meta
        c.send({"jsonrpc": "2.0", "id": 99, "method": "tools/list", "params": [1, 2]})
        self.assertError(c.reply(99), -32602)
        # MCP 2026-07-28 makes arguments optional: a call without them is {}
        self.assertFalse(c.tool("loop.changes").get("isError"))

    def test_arguments_failing_the_input_schema_are_tool_errors(self):  # M19
        c = self.start()
        result = c.tool("loop.changes", {"since": 5})
        self.assertComplete(result)
        self.assertTrue(result["isError"])
        self.assertNotIn("structuredContent", result)
        self.assertIn("since", result["content"][0]["text"])
        result = c.tool("loop.changes", {"sinse": "x"})
        self.assertTrue(result["isError"])
        self.assertIn("sinse", result["content"][0]["text"])

    def test_malformed_lines_get_errors_and_the_server_carries_on(self):  # M8 M24
        c = self.start()
        c.send_raw(b"{not json\n")
        self.assertError(c.next_message(), -32700)
        c.send_raw(b"\xff\xfe\n")
        self.assertError(c.next_message(), -32700)
        for bad in ([1, 2], "text", {"id": 1, "method": "tools/list"},
                    {"jsonrpc": "1.0", "id": 1, "method": "tools/list"}):
            c.send(bad)
            m = c.next_message()
            self.assertError(m, -32600)
            self.assertIsNone(m["id"])
        c.send({"jsonrpc": "2.0", "id": 1.5, "method": "tools/list", "params": {"_meta": META}})
        self.assertError(c.next_message(), -32600)
        c.send({"jsonrpc": "2.0", "id": 4, "method": 12})
        self.assertError(c.reply(4), -32600)
        self.assertComplete(c.result("server/discover"))

    def test_notifications_get_no_reply(self):  # M21
        c = self.start()
        c.notify("notifications/initialized")
        c.notify("notifications/cancelled", {"requestId": 12345})
        c.notify("notifications/whatever")
        c.send({"jsonrpc": "2.0", "id": 77, "result": {}})  # a stray response: ignored
        rid = c.request("server/discover")
        self.assertEqual(c.next_message()["id"], rid)
        self.assertEqual(c.close(), [])

    def test_string_and_integer_ids_are_distinct(self):  # M25
        c = self.start()
        c.request("server/discover", request_id="1")
        c.request("tools/list", request_id=1)
        self.assertIn("tools", c.reply(1)["result"])
        self.assertIn("supportedVersions", c.reply("1")["result"])

    def test_requests_carry_no_state(self):  # M9 M15 M31
        c = self.start("--read-only")
        names = [t["name"] for t in c.result("tools/list")["tools"]]
        self.assertIn("loop.changes", names)
        self.assertEqual([t["name"] for t in c.result("tools/list")["tools"]], names)


class TestChanges(McpCase):
    def test_token_and_changed(self):  # M37 M39 M76
        c = self.start()
        first = c.tool("loop.changes", {})["structuredContent"]
        self.assertTrue(first["changed"])
        self.assertIsInstance(first["token"], str)
        again = c.tool("loop.changes", {"since": first["token"]})["structuredContent"]
        if again["token"] == first["token"]:  # unless a 15 s bucket ended meanwhile
            self.assertFalse(again["changed"])
        self.assertTrue(c.tool("loop.changes", {"since": None})["structuredContent"]["changed"])
        self.assertTrue(c.tool("loop.changes", {"since": "x"})["structuredContent"]["changed"])

    def test_token_follows_the_state_files_and_time(self):  # M38 M40
        from tenkm import config
        cfg = config.load(self.root)
        now = 1_000_000.0
        token = mcp.changes_token(cfg, now)
        self.assertEqual(mcp.changes_token(cfg, now + 1), token)
        self.assertNotEqual(mcp.changes_token(cfg, now + 15), token)
        os.makedirs(cfg.state_dir, exist_ok=True)
        files = [cfg.db, cfg.db + "-wal", cfg.usage_log,
                 os.path.join(cfg.state_dir, "dispatch.json")]
        for path in files:
            with open(path, "a") as f:
                f.write("x")
            changed = mcp.changes_token(cfg, now)
            self.assertNotEqual(changed, token, path)
            token = changed
            stamp = os.stat(path).st_mtime_ns + 5_000_000_000
            os.utime(path, ns=(stamp, stamp))  # same size, new mtime
            self.assertNotEqual(mcp.changes_token(cfg, now), token, path)
            token = mcp.changes_token(cfg, now)
        session = os.path.join(self.root, "worker-x")
        os.makedirs(session)
        for log in ("agent.log", "terminal.log"):  # M40: not in the token
            with open(os.path.join(session, log), "w") as f:
                f.write("output\n")
        self.assertEqual(mcp.changes_token(cfg, now), token)


# --- the server core with dummy tools ------------------------------------------

def obj(**props):
    return {"type": "object", "properties": props}


class Dummy:
    """Dummy tools: a blocking read, blocking writes that log their runs, and tools
    that fail."""

    def __init__(self):
        self.release = threading.Event()
        self.started = threading.Event()
        self.runs = []
        self.lock = threading.Lock()

    def note(self, what):
        with self.lock:
            self.runs.append(what)

    def slow(self, arguments):
        self.started.set()
        assert self.release.wait(WAIT)
        return {"value": "slow"}

    def writer(self, label, block):
        def handler(arguments):
            self.note(f"start {label}")
            if block:
                self.started.set()
                assert self.release.wait(WAIT)
            self.note(f"end {label}")
            return {"value": label}
        return handler

    def tools(self):
        out = obj(value={"type": "string"})

        def tool(name, handler, write=False, schema=None):
            return {"name": name, "description": name, "inputSchema": schema or obj(),
                    "outputSchema": out, "handler": handler, "write": write}

        def tool_error(arguments):
            raise ToolError("Can't read loop.db: no such file")

        def crash(arguments):
            raise RuntimeError("boom")

        return [
            tool("fast", lambda a: {"value": "fast"}),
            tool("slow", self.slow),
            tool("write.first", self.writer("first", True), write=True),
            tool("write.second", self.writer("second", False), write=True),
            tool("tool_error", tool_error),
            tool("crash", crash),
            tool("client", lambda a: {"value": str(mcp.request_client())}),
            tool("typed", lambda a: {"value": json.dumps(a)},
                 schema={"type": "object", "required": ["n"],
                         "properties": {"n": {"type": "integer"},
                                        "kind": {"type": "string", "enum": ["a", "b"]},
                                        "ids": {"type": "array", "items": {"type": "string"}}}}),
        ]


class ServerCase(unittest.TestCase):
    """tenkm.mcp.Server in this process, on pipes."""

    def start(self, read_only=False):
        self.dummy = Dummy()
        self.logged = []
        saved = mcp.log
        mcp.log = self.logged.append
        self.addCleanup(setattr, mcp, "log", saved)
        in_r, in_w = os.pipe()
        out_r, out_w = os.pipe()
        server_out = os.fdopen(out_w, "wb")
        server = mcp.Server(self.dummy.tools(), server_out, read_only=read_only,
                            instructions="test\nloop", info={"name": "10km", "version": "t"})

        def run():
            with os.fdopen(in_r, "rb") as inp:
                server.serve(inp)
            server_out.close()

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        self.addCleanup(self.dummy.release.set)
        return Client(os.fdopen(in_w, "wb"), os.fdopen(out_r, "rb"))

    def value(self, result):
        self.assertFalse(result["isError"], result)
        return result["structuredContent"]["value"]


class TestConcurrency(ServerCase):
    def test_a_slow_call_delays_neither_discover_nor_other_reads(self):  # M25 M26
        c = self.start()
        slow = c.request("tools/call", {"name": "slow", "arguments": {}})
        self.assertTrue(self.dummy.started.wait(WAIT))
        self.assertIn("supportedVersions", c.result("server/discover"))
        self.assertEqual(self.value(c.tool("fast", {})), "fast")
        self.assertNotIn(slow, c.got)
        self.dummy.release.set()
        self.assertEqual(self.value(c.reply(slow)["result"]), "slow")

    def test_writes_run_one_at_a_time_in_arrival_order(self):  # M27
        c = self.start()
        first = c.request("tools/call", {"name": "write.first", "arguments": {}})
        second = c.request("tools/call", {"name": "write.second", "arguments": {}})
        self.assertTrue(self.dummy.started.wait(WAIT))
        self.assertEqual(self.value(c.tool("fast", {})), "fast")  # reads go on meanwhile
        self.assertEqual(self.dummy.runs, ["start first"])
        self.dummy.release.set()
        self.assertEqual(self.value(c.reply(second)["result"]), "second")
        self.assertEqual(self.value(c.reply(first)["result"]), "first")
        self.assertEqual(self.dummy.runs, ["start first", "end first", "start second",
                                           "end second"])

    def test_cancelled_requests_get_nothing_more(self):  # M21
        c = self.start()
        slow = c.request("tools/call", {"name": "slow", "arguments": {}})
        first = c.request("tools/call", {"name": "write.first", "arguments": {}})
        second = c.request("tools/call", {"name": "write.second", "arguments": {}})
        self.assertTrue(self.dummy.started.wait(WAIT))
        for rid in (slow, second):
            c.notify("notifications/cancelled", {"requestId": rid, "reason": "test"})
        c.result("server/discover")  # the notifications have been read
        self.dummy.release.set()
        self.assertEqual(self.value(c.reply(first)["result"]), "first")
        self.assertEqual(c.close(), [])
        self.assertEqual(set(c.got), set())
        self.assertNotIn("start second", self.dummy.runs)  # queued, cancelled: never run

    def test_read_only_hides_write_tools(self):  # M31
        c = self.start(read_only=True)
        names = [t["name"] for t in c.result("tools/list")["tools"]]
        self.assertNotIn("write.first", names)
        self.assertIn("fast", names)
        m = c.call("tools/call", {"name": "write.first", "arguments": {}})
        self.assertEqual(m["error"]["code"], -32602)
        self.assertEqual(self.dummy.runs, [])

    def test_tools_list_keeps_registry_order(self):  # M15
        c = self.start()
        names = [t["name"] for t in c.result("tools/list")["tools"]]
        self.assertEqual(names, [t["name"] for t in self.dummy.tools()])


class TestToolResults(ServerCase):
    def test_tool_errors_and_failures_are_is_error_results(self):  # M19 M20
        c = self.start()
        result = c.tool("tool_error", {})
        self.assertTrue(result["isError"])
        self.assertEqual(result["content"], [{"type": "text",
                                              "text": "Can't read loop.db: no such file"}])
        result = c.tool("crash", {})
        self.assertTrue(result["isError"])
        self.assertIn("boom", result["content"][0]["text"])
        self.assertEqual(result["resultType"], "complete")
        self.assertTrue(any("Traceback" in line for line in self.logged))  # on stderr
        self.assertEqual(self.value(c.tool("fast", {})), "fast")

    def test_arguments_are_checked_against_the_input_schema(self):  # M19
        c = self.start()
        for arguments, named in (({}, "n"), ({"n": "1"}, "n"), ({"n": True}, "n"),
                                 ({"n": 1, "kind": "c"}, "kind"),
                                 ({"n": 1, "ids": ["a", 2]}, "ids[1]"),
                                 ({"n": 1, "extra": 1}, "extra")):
            result = c.tool("typed", arguments)
            self.assertTrue(result["isError"], arguments)
            self.assertIn(named, result["content"][0]["text"], arguments)
        value = json.loads(self.value(c.tool("typed", {"n": 2.0, "kind": "a", "ids": []})))
        self.assertEqual(value, {"n": 2, "kind": "a", "ids": []})
        self.assertIsInstance(value["n"], int)

    def test_handlers_see_the_calling_client(self):  # M60 (for the write tools)
        c = self.start()
        self.assertEqual(self.value(c.tool("client", {})), "tests")
        no_info = {k: v for k, v in META.items() if not k.endswith("clientInfo")}
        self.assertEqual(self.value(c.tool("client", {}, meta=no_info)), "None")

    def test_instructions_are_one_line(self):  # M14
        c = self.start()
        self.assertEqual(c.result("server/discover")["instructions"], "test loop")

    def test_registry_contract(self):
        tool = Dummy().tools()[0]
        with self.assertRaises(ValueError):
            mcp.check_tools([{k: v for k, v in tool.items() if k != "write"}])
        with self.assertRaises(ValueError):
            mcp.check_tools([tool, tool])


if __name__ == "__main__":
    unittest.main()
