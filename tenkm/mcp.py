"""tenkm.mcp: `10km mcp`, the loop's MCP server on stdin and stdout.

Requirements: docs/requirements-mcp.md (Command, Protocol, Concurrency, Identity
and Permissions, Change Notification). MCP revision 2026-07-28 only: stateless,
newline-delimited JSON-RPC 2.0, every request carrying its protocol version and
client capabilities in `_meta`.

    10km mcp [--read-only]

The tool registry. A tool is a dict

    {"name", "description", "inputSchema", "outputSchema", "handler", "write": bool}

and may add "summary": a function from the result to the one-line text item
(default: a generic summary). `handler(arguments) -> dict` returns the
structuredContent; it raises `tenkm.mcptools.ToolError(message)` for an isError
result (M19, M20). The server validates `arguments` against `inputSchema` first
(M19). `tools(cfg)` lists the tools served, in tools/list order (M15).

    from tenkm import config, mcp
    mcp.serve(config.load(), read_only=False)          # what `10km mcp` runs
    mcp.Server(tools, out, read_only=True).serve(inp)  # tests: any tool list
"""
import base64
import hashlib
import json
import os
import queue
import sys
import threading
import time
import traceback

from .mcptools import ToolError

PROTOCOL_VERSION = "2026-07-28"  # M7
SUPPORTED_VERSIONS = [PROTOCOL_VERSION]

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
UNSUPPORTED_PROTOCOL_VERSION = -32022

META_VERSION = "io.modelcontextprotocol/protocolVersion"
META_CAPABILITIES = "io.modelcontextprotocol/clientCapabilities"
META_CLIENT = "io.modelcontextprotocol/clientInfo"
META_SERVER = "io.modelcontextprotocol/serverInfo"

# Cache hints: discover and tools/list depend only on how the server was started.
DISCOVER_TTL_MS = 3600 * 1000
TOOLS_TTL_MS = 3600 * 1000
# loop.changes' time bucket (M38).
CHANGES_BUCKET_SECS = 15

TOOL_KEYS = ("name", "description", "inputSchema", "outputSchema", "handler", "write")

def version():
    """This 10km's version, `tenkm.__version__` (M12, R396)."""
    from . import __version__
    return __version__


def log(message):
    """A line on stderr (M2: stdout carries MCP messages only)."""
    print(f"10km mcp: {message}", file=sys.stderr, flush=True)


# --- argument validation (M17 subset of JSON Schema) -------------------------

_TYPES = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: (isinstance(v, int) and not isinstance(v, bool))
    or (isinstance(v, float) and v.is_integer()),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
}


def _json_type(value):
    for name in ("null", "boolean", "integer", "number", "string", "array", "object"):
        if _TYPES[name](value):
            return name
    return type(value).__name__


class ArgumentError(Exception):
    """An argument that fails its schema; the message names it (M19)."""


def check_value(schema, value, path):
    """value checked against schema (type, properties, required, items, enum; M17),
    with integral floats made ints. Raises ArgumentError naming path."""
    types = schema.get("type")
    if types is not None:
        types = [types] if isinstance(types, str) else list(types)
        if not any(_TYPES.get(t, lambda v: False)(value) for t in types):
            raise ArgumentError(f"argument {path}: expected {' or '.join(types)}, "
                                f"got {_json_type(value)}")
        if isinstance(value, float) and "integer" in types and "number" not in types:
            value = int(value)
    if "enum" in schema and value not in schema["enum"]:
        raise ArgumentError(f"argument {path}: must be one of "
                            f"{', '.join(json.dumps(e) for e in schema['enum'])}")
    if isinstance(value, dict):
        for name in schema.get("required", ()):
            if name not in value:
                raise ArgumentError(f"argument {path}.{name}: required")
        props = schema.get("properties", {})
        value = {k: check_value(props[k], v, f"{path}.{k}") if k in props else v
                 for k, v in value.items()}
    if isinstance(value, list) and "items" in schema:
        value = [check_value(schema["items"], v, f"{path}[{i}]") for i, v in enumerate(value)]
    return value


def check_arguments(schema, arguments):
    """A tool's arguments checked against its inputSchema (M19): the arguments, or
    ArgumentError naming the first bad one. Names the schema doesn't declare are
    errors too, so a mistyped parameter isn't silently ignored."""
    props = schema.get("properties", {})
    for name in arguments:
        if name not in props:
            known = ", ".join(props) or "none"
            raise ArgumentError(f"argument {name}: unknown (this tool takes: {known})")
    for name in schema.get("required", ()):
        if name not in arguments:
            raise ArgumentError(f"argument {name}: required")
    return {k: check_value(props[k], v, k) for k, v in arguments.items()}


def summary(name, data):
    """A short human-readable line about a result (M16): not a copy of the data."""
    if not isinstance(data, dict):
        return f"{name}: {_json_type(data)}"
    parts = []
    for key, value in data.items():
        if isinstance(value, (list, dict)):
            parts.append(f"{key}: {len(value)} item{'s' if len(value) != 1 else ''}")
        elif isinstance(value, str) and len(value) > 40:
            parts.append(f"{key}: {len(value)} chars")
        else:
            parts.append(f"{key}={json.dumps(value)}")
    text = f"{name}: " + (", ".join(parts) or "empty")
    return text if len(text) <= 200 else text[:197] + "..."


# --- the request context ------------------------------------------------------

_context = threading.local()


def request_client():
    """In a tool handler: the calling request's clientInfo name, or None (M60)."""
    return getattr(_context, "client", None)


def check_tools(tools):
    """The registry contract: each tool has every key, and names are unique."""
    seen = set()
    for tool in tools:
        missing = [k for k in TOOL_KEYS if k not in tool]
        if missing:
            raise ValueError(f"tool {tool.get('name', '?')}: missing {', '.join(missing)}")
        if tool["name"] in seen:
            raise ValueError(f"tool {tool['name']}: listed twice")
        seen.add(tool["name"])
    return tools


class ProtocolError(Exception):
    """A JSON-RPC error reply: code, message and optional data."""

    def __init__(self, code, message, data=None):
        super().__init__(message)
        self.code, self.message, self.data = code, message, data


def _id_key(request_id):
    """Request ids: strings or integers (1 and "1" differ); None if invalid."""
    if isinstance(request_id, bool) or not isinstance(request_id, (str, int)):
        return None
    return (type(request_id).__name__, request_id)


class Server:
    """One MCP server on a pair of binary streams.

    The reading thread answers server/discover and tools/list itself; each
    tools/call runs on a thread of its own (M26), write tools one at a time in
    arrival order on the writer thread (M27). Replies are written whole, one line
    each, as they are ready (M25)."""

    def __init__(self, tools, out, read_only=False, instructions="", info=None):
        check_tools(tools)
        self.read_only = read_only
        self.tools = [t for t in tools if not (read_only and t["write"])]  # M31
        self.by_name = {t["name"]: t for t in self.tools}
        self.out = out
        self.instructions = " ".join(instructions.split())  # one line (M14)
        self.info = info or {"name": "10km", "version": version()}  # M12
        self._out_lock = threading.Lock()
        self._pending = {}  # id key -> cancelled? (M21)
        self._pending_lock = threading.Lock()
        self._writes = queue.Queue()
        self._writer = None
        self._busy = 0  # tool calls received and not yet finished
        self._idle = threading.Condition()

    # --- I/O ---

    def serve(self, inp):
        """Read requests from inp, one per line, until it closes; then finish the
        tool calls already received, and return (M3)."""
        while True:
            line = inp.readline()
            if not line:
                break
            if line.strip():
                self.handle_line(line)
        with self._idle:
            self._idle.wait_for(lambda: self._busy == 0)

    def _started(self):
        with self._idle:
            self._busy += 1

    def _finished(self):
        with self._idle:
            self._busy -= 1
            self._idle.notify_all()

    def send(self, message):
        """Write one message as one line (M8). False if stdout is gone."""
        data = json.dumps(message, separators=(",", ":")).encode() + b"\n"
        with self._out_lock:
            try:
                self.out.write(data)
                self.out.flush()
                return True
            except (BrokenPipeError, ValueError, OSError):
                return False

    def reply(self, request_id, result=None, error=None):
        """Send a request's reply, unless it was cancelled (M21)."""
        if error is not None:
            message = {"jsonrpc": "2.0", "id": request_id, "error": error}
        else:
            result = dict(result, resultType="complete")  # M12
            result["_meta"] = dict(result.get("_meta") or {}, **{META_SERVER: self.info})
            message = {"jsonrpc": "2.0", "id": request_id, "result": result}
        key = _id_key(request_id)
        with self._pending_lock:
            cancelled = self._pending.pop(key, False) if key else False
        if not cancelled:
            self.send(message)

    def error(self, request_id, e):
        err = {"code": e.code, "message": e.message}
        if e.data is not None:
            err["data"] = e.data
        self.reply(request_id, error=err)

    # --- dispatch ---

    def handle_line(self, line):
        """One line from the client: a request, a notification, or junk (M24)."""
        try:
            message = json.loads(line.decode("utf-8") if isinstance(line, bytes) else line)
        except (ValueError, UnicodeDecodeError) as e:
            self.error(None, ProtocolError(PARSE_ERROR, f"Parse error: {e}"))
            return
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            self.error(None, ProtocolError(INVALID_REQUEST,
                                           "Invalid request: not a JSON-RPC 2.0 object"))
            return
        if "method" not in message:
            return  # a response from the client: this server sends no requests (M22)
        method = message["method"]
        if "id" not in message:
            if method == "notifications/cancelled":  # other notifications: ignored (M21)
                self.cancel(message.get("params"))
            return
        request_id = message["id"]
        if _id_key(request_id) is None or not isinstance(method, str):
            bad = "id" if _id_key(request_id) is None else "method"
            self.error(request_id if bad != "id" else None,
                       ProtocolError(INVALID_REQUEST, f"Invalid request: bad {bad}"))
            return
        try:
            self.request(request_id, method, message.get("params"))
        except ProtocolError as e:
            self.error(request_id, e)

    def cancel(self, params):
        """notifications/cancelled: no reply will be sent for that request (M21)."""
        key = _id_key(params.get("requestId")) if isinstance(params, dict) else None
        with self._pending_lock:
            if key in self._pending:
                self._pending[key] = True

    def request(self, request_id, method, params):
        handlers = {"server/discover": self.discover, "tools/list": self.list_tools,
                    "tools/call": self.call_tool}
        if method not in handlers:  # M13
            raise ProtocolError(METHOD_NOT_FOUND, f"Method not found: {method}")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            raise ProtocolError(INVALID_PARAMS, "Invalid params: params must be an object")
        meta = self.check_meta(params.get("_meta"))
        handlers[method](request_id, params, meta)

    def check_meta(self, meta):
        """The required request _meta (M10) and its protocol version (M11)."""
        if not isinstance(meta, dict):
            raise ProtocolError(INVALID_PARAMS, f"Invalid params: _meta with {META_VERSION} "
                                f"and {META_CAPABILITIES} is required")
        requested = meta.get(META_VERSION)
        if not isinstance(requested, str):
            raise ProtocolError(INVALID_PARAMS, f"Invalid params: _meta.{META_VERSION} "
                                "is required (a string)")
        if not isinstance(meta.get(META_CAPABILITIES), dict):
            raise ProtocolError(INVALID_PARAMS, f"Invalid params: _meta.{META_CAPABILITIES} "
                                "is required (an object)")
        if requested not in SUPPORTED_VERSIONS:
            raise ProtocolError(UNSUPPORTED_PROTOCOL_VERSION,
                                f"Unsupported protocol version: {requested}",
                                {"supported": SUPPORTED_VERSIONS, "requested": requested})
        return meta

    def discover(self, request_id, params, meta):  # M14
        self.reply(request_id, {"supportedVersions": SUPPORTED_VERSIONS,
                                "capabilities": {"tools": {}},
                                "instructions": self.instructions,
                                "ttlMs": DISCOVER_TTL_MS, "cacheScope": "private"})

    def list_tools(self, request_id, params, meta):  # M15
        tools = []
        for t in self.tools:
            tools.append({"name": t["name"], "description": t["description"],
                          "inputSchema": t["inputSchema"], "outputSchema": t["outputSchema"]})
        self.reply(request_id, {"tools": tools, "ttlMs": TOOLS_TTL_MS, "cacheScope": "private"})

    def call_tool(self, request_id, params, meta):  # M18
        name = params.get("name")
        if not isinstance(name, str):
            raise ProtocolError(INVALID_PARAMS, "Invalid params: tools/call needs a name "
                                "(a string)")
        tool = self.by_name.get(name)
        if tool is None:  # M18, M31: hidden write tools are unknown too
            raise ProtocolError(INVALID_PARAMS, f"Unknown tool: {name}")
        arguments = params.get("arguments")
        if arguments is None:
            arguments = {}  # optional in MCP 2026-07-28 (CallToolRequestParams)
        if not isinstance(arguments, dict):
            raise ProtocolError(INVALID_PARAMS, "Invalid params: tools/call arguments must be "
                                "an object")
        client = meta.get(META_CLIENT)
        client = client.get("name") if isinstance(client, dict) else None
        key = _id_key(request_id)
        with self._pending_lock:
            self._pending[key] = False
        job = (request_id, tool, arguments, client)
        self._started()
        if tool["write"]:
            self._writes.put(job)  # M27: one at a time, in arrival order
            if self._writer is None:
                self._writer = threading.Thread(target=self._write_loop, daemon=True)
                self._writer.start()
        else:
            threading.Thread(target=self._run, args=job, daemon=True).start()  # M26

    def _write_loop(self):
        while True:
            job = self._writes.get()
            key = _id_key(job[0])
            with self._pending_lock:
                cancelled = self._pending.get(key, False)
                if cancelled:  # cancelled before it started: don't run it (M21)
                    self._pending.pop(key, None)
            if cancelled:
                self._finished()
            else:
                self._run(*job)

    def _run(self, request_id, tool, arguments, client):
        try:
            self.reply(request_id, self.run_tool(tool, arguments, client))
        finally:
            self._finished()

    def run_tool(self, tool, arguments, client=None):
        """A tools/call result: structuredContent and a summary, or isError with the
        message (M16, M19, M20)."""
        try:
            arguments = check_arguments(tool["inputSchema"], arguments)
        except ArgumentError as e:
            return _error_result(f"{tool['name']}: {e}")
        _context.client = client
        try:
            data = tool["handler"](arguments)
            text = (tool.get("summary") or (lambda d: summary(tool["name"], d)))(data)
            json.dumps(data)  # fail here, as a tool error, rather than in send
        except ToolError as e:
            return _error_result(str(e), e.data)
        except Exception as e:  # M20: a tool that fails while running
            log(f"{tool['name']} failed:\n{traceback.format_exc().rstrip()}")
            return _error_result(f"{tool['name']} failed: {type(e).__name__}: {e}")
        finally:
            _context.client = None
        return {"content": [{"type": "text", "text": text}], "structuredContent": data,
                "isError": False}


def _error_result(message, data=None):
    result = {"content": [{"type": "text", "text": message}], "isError": True}
    if data is not None:  # M34: a failed write still returns {code, stdout, stderr, secs}
        result["structuredContent"] = data
    return result


# --- tools ----------------------------------------------------------------------

def changes_token(cfg, now=None):
    """loop.changes' token (M38): the sizes and mtimes of loop.db, its WAL,
    usage.jsonl and dispatch.json, and the current 15-second bucket."""
    from .dispatch import HEARTBEAT
    now = time.time() if now is None else now
    parts = []
    for path in (cfg.db, cfg.db + "-wal", cfg.usage_log,
                 os.path.join(cfg.state_dir, HEARTBEAT)):
        try:
            st = os.stat(path)
            parts.append(f"{st.st_size}:{st.st_mtime_ns}")
        except OSError:
            parts.append("-")
    parts.append(str(int(now // CHANGES_BUCKET_SECS)))
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:24]


def changes_tool(cfg):
    """loop.changes(since?) -> {token, changed} (M37-M40)."""
    def handler(arguments):
        token = changes_token(cfg)
        since = arguments.get("since")
        return {"token": token, "changed": since is None or since != token}  # M39

    return {
        "name": "loop.changes",
        "description": ("Whether the loop's state may have changed since a token from an "
                        "earlier call. Returns {token, changed}: pass token back as `since` "
                        "next time; without `since`, changed is true. The token changes when "
                        "loop.db, its WAL, usage.jsonl or dispatch.json change, and at least "
                        "every 15 seconds. Agent and terminal logs are not covered."),
        "inputSchema": {"type": "object",
                        "properties": {"since": {"type": ["string", "null"]}}},
        "outputSchema": {"type": "object",
                         "properties": {"token": {"type": "string"},
                                        "changed": {"type": "boolean"}},
                         "required": ["token", "changed"]},
        "handler": handler,
        "write": False,
        "summary": lambda d: f"loop.changes: changed={json.dumps(d['changed'])}",
    }


def _n(count, word):
    return f"{count} {word}{'' if count == 1 else 's'}"


def _code_summary(name):
    return lambda d: (f"{name}: exit {d['code']} in {d['secs']} s, "
                      f"{_n(len(d['stdout'].splitlines()), 'line')} on stdout, "
                      f"{len(d['stderr'].splitlines())} on stderr")


def _page_summary(name, what):
    return lambda d: (f"{name}: {_n(len(d['rows']), what)} of {d['total']}"
                      + (f" from offset {d['offset']}" if d["offset"] else ""))


def _live_summary(d):
    loop, c = d["loop"] or {}, d["counts"]
    state = "stopped" if loop.get("stopped") else "running"
    return (f"loop.live: {d['name']}, {state}, cycle {loop.get('current_cycle', 0)} "
            f"({loop.get('phase', '?')}); {_n(len(d['sessions']), 'session')}, "
            f"{_n(len(d['escalations']), 'open escalation')}, {c.get('backlog_open', 0)} open "
            f"backlog item(s); cost ${c['cost']}, {c['credits']} credits")


def _schema_summary(d):
    missing = sum(len(v) for v in d["missing"].values())
    return (f"loop.schema: user_version {d['user_version']}, "
            f"{'supported' if d['supported'] else 'not supported'}"
            + (f", {_n(missing, 'missing column')}" if missing else ""))


def _cycle_summary(d):
    return (f"cycles.get: cycle {d['id']} ({d['status']}), {_n(len(d['tasks']), 'task')}, "
            f"{_n(len(d['usage']), 'usage record')}: {d.get('headline') or 'no headline'}")


def _session_summary(d):
    s = d["session"]
    where = (f"{s['role']}, {s['status']}" + (", closed" if s.get("closed") else "")
             if s else "record removed")
    return (f"sessions.get: {d['name']} ({where}), {_n(len(d['usage']), 'usage record')}"
            + (f", {_n(len(d['commits']), 'commit')} on the curated branches" if "commits" in d else "")
            + (", cancelled" if d.get("cancelled") else "")
            + (f", agent exited {d['exit_code']}" if d.get("exit_code") is not None else ""))


def _worktrees_summary(d):
    parts = [f"{r['repo']} on {r['branch']}: {r['ahead'] or 0} ahead, {r['behind'] or 0} behind, "
             f"{r['files_total']} uncommitted" for r in d["repos"]]
    text = f"sessions.worktrees: {d['name']}, {_n(len(d['repos']), 'repo')}" + "".join(
        "; " + p for p in parts)
    return text if len(text) <= 200 else text[:197] + "..."


def _log_summary(d):
    if not d["exists"]:
        return "sessions.log: no agent.log"
    return (f"sessions.log: {_n(len(d['events']), 'event')}"
            + (" (tail of a longer log)" if d.get("truncated") else ""))


# M16: each read tool's one-line text item, not a copy of its structuredContent.
READ_SUMMARIES = {
    "loop.live": _live_summary,
    "loop.schema": _schema_summary,
    "cycles.list": _page_summary("cycles.list", "cycle"),
    "cycles.get": _cycle_summary,
    "tasks.get": lambda d: f"tasks.get: task {d.get('shortname')} of cycle {d['cycle']}, {d['status']}",
    "issues.list": _page_summary("issues.list", "issue"),
    "issues.get": lambda d: (f"issues.get: issue{d['id']} ({d['type']}), {d['status']}"
                             f"{', ' + d['severity'] if d.get('severity') else ''}: {d.get('title')}"),
    "schedules.list": lambda d: f"schedules.list: {_n(len(d['rows']), 'schedule')}",
    "schedules.get": lambda d: (f"schedules.get: {d['name']}, "
                                + ("disabled" if not d["enabled"] else f"due {d['due_at'] or 'after cycles'}")
                                + (f", last run {d['last_session']} ({d['last_status']})"
                                   if d.get("last_session") else "")),
    "sessions.get": _session_summary,
    "sessions.search": lambda d: (f"sessions.search: {_n(len(d['rows']), 'session')} of {d['total']}"
                                  + (f", ${d['totals']['cost_usd']}" if d['totals']['cost_usd'] is not None else "")
                                  + (f", {d['totals']['credits']} credits" if d['totals']['credits'] is not None
                                     else "")),
    "sessions.worktrees": _worktrees_summary,
    "sessions.log": _log_summary,
    "sessions.terminal_read": lambda d: (
        f"sessions.terminal_read: {_n(len(base64.b64decode(d['data'])), 'byte')} to offset "
        f"{d['offset']}; the agent " + ("is running" if d["alive"] else
                                         f"exited {d['code']}" if d["code"] is not None
                                         else "is not running")),
    "sessions.timeline": lambda d: (f"sessions.timeline: {_n(len(d['rows']), 'span')} of "
                                    f"{d['total']}"),
    "metrics.buckets": lambda d: (f"metrics.buckets: {_n(len(d['keys']), d['by'] + ' bucket')}, "
                                  f"total ${d['total']}, {d['credits']} credits, "
                                  f"{_n(d['sessions'], 'usage record')}"),
    "docs.get": lambda d: (f"docs.get: {d['name']}, {_n(len(d['text'].splitlines()), 'line')}"
                           if d["text"] else f"docs.get: {d['name']} doesn't exist (empty)"),
    "repos.status": lambda d: f"repos.status: {_n(len(d['repos']), 'repo')}" + "".join(
        f"; {r['name']} on {r['branch']}" + (f", {r['dirty']} uncommitted" if r["dirty"] else "")
        for r in d["repos"][:5]),
    "status.report": _code_summary("status.report"),
    "status.get": lambda d: (f"status.get: {d['project']}, "
                             + ("stopped" if d["loop"]["stopped"] else "running")
                             + f", phase {d['loop']['phase']}, cycle {d['loop']['cycle']}; "
                             f"{_n(len(d['sessions']['active']), 'active session')}, "
                             f"{_n(len(d['escalations']) + sum(d['escalations_more'].values()), 'open escalation')}"
                             f" to the operator; 10km {d['version']['tenkm']}"
                             f" ({d['version']['commit'] or 'unknown'})"),
    "gates.failures": lambda d: f"gates.failures: {_n(len(d['rows']), 'failed gate run')}" + (
        f"; newest {d['rows'][0]['command']} in {d['rows'][0]['repo']} ({d['rows'][0]['session']}), "
        f"exit {d['rows'][0]['rc']}" if d["rows"] else ""),
    "host.stats": lambda d: ("host.stats: "
                             + (f"load {d['load'][0]}" if d["load"] else "load unknown")
                             + f", {d['cpus'] or '?'} CPUs"
                             + (f", {d['mem_available'] // 2 ** 20} of {d['mem_total'] // 2 ** 20} MiB "
                                "memory available" if d["mem_total"] and d["mem_available"] is not None
                                else "")
                             + (f", {d['disk_free'] // 2 ** 30} GiB disk free"
                                if d["disk_free"] is not None else "")),
}


def read_tools(cfg):
    """The read tools over cfg's loop (tenkm.loopdata, M41-M56), each with its
    summary (M16). The data layer reads the files the change token covers (M38)."""
    from .loopdata import LoopData, Usage, read_tools as data_tools
    data = LoopData(cfg.root)
    data.db, data.usage = cfg.db, Usage(cfg.usage_log)  # MSM_DB and USAGE_LOG, as cfg
    data.cfg = cfg  # repos and curated branches for sessions.worktrees and commits (M84, M85)
    return [dict(t, summary=READ_SUMMARIES[t["name"]]) for t in data_tools(data)]


def tools(cfg):
    """Every tool `10km mcp` serves, in tools/list order (M15): spec §2's table,
    loop.live first and loop.changes second, then the write tools (PH3)."""
    from .mcpwrite import write_tools
    reads = read_tools(cfg)
    return reads[:1] + [changes_tool(cfg)] + reads[1:] + write_tools(cfg)


def instructions(cfg):
    """server/discover's instructions: one line naming the loop and its root (M14)."""
    return (f"10km loop {cfg.project_name} at {os.path.abspath(cfg.root)}: its state as "
            f"read tools; call loop.changes with the last token to know when to re-read.")


USAGE = "usage: 10km mcp [--read-only]"


def main(cfg, argv):
    """`10km mcp [--read-only]`: serve until stdin closes (M1-M3)."""
    if any(a != "--read-only" for a in argv):
        print(USAGE, file=sys.stderr)
        return 2
    read_only = "--read-only" in argv
    # M2: only MCP messages on stdout. Keep the real stdout for them and point fd 1
    # (print, and any subprocess) at stderr.
    sys.stdout.flush()
    out = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)
    server = Server(tools(cfg), out, read_only=read_only, instructions=instructions(cfg))
    log(f"serving {os.path.abspath(cfg.root)}{' (read-only)' if read_only else ''}, "
        f"MCP {PROTOCOL_VERSION}")
    try:
        server.serve(sys.stdin.buffer)
    except KeyboardInterrupt:
        pass
    return 0
