"""tenkm.mcpwrite: the write tools of `10km mcp` (docs/requirements-mcp.md,
Identity and Permissions, Write Tools: M28-M34, M58-M67, M117, M119; the operator session
tools of Operator Sessions: M83, M89, M96, M98-M100).

sessions.terminal_write and sessions.terminal_resize are the exception to M32:
they don't change the loop's state, only pass bytes to a running agent's
terminal, so they write the terminal host's FIFOs directly (a subprocess per
keystroke would make typing lag) and return the same {code, stdout, stderr, secs}.

A write tool changes the loop only by running msm or a 10km command, from this
10km's own bin/ (as other 10km commands find them, not from PATH), in a
subprocess with the server's environment (M32). `LOOP_SESSION` passes through
when the server has it and is absent when it hasn't, so msm applies its own rules
to the caller (M29, M30); the server adds none. The subprocess runs in a session
of its own with stdin closed and its output in temporary files, so nothing it
leaves running holds the server's pipes; after the time-out (120 s) its process
group is killed (M33). Every write returns {code, stdout, stderr, secs}, and a
non-zero or missing code is an isError result that still carries them (M34).

    from tenkm import mcpwrite
    mcpwrite.write_tools(cfg)                        # what `10km mcp` serves
    mcpwrite.write_tools(cfg, bin_dir=stubs, env=e, timeout=1)  # tests

Standard library only (M108).
"""
import base64
import binascii
import errno
import json
import math
import os
import pathlib
import re
import signal
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time

from . import mcp, msm
from .config import BIN
from .mcptools import ToolError

WRITE_TIMEOUT = 120          # M33
OUTPUT_CAP = 64 * 1024       # the tail of stdout and of stderr kept in a result
CONTAINER_VAR = "TENKM_CONTAINER"  # M65: set by the image (Dockerfile ENV)
SEVERITIES = ("low", "high", "blocking")

RESULT = {"type": "object",
          "properties": {"code": {"type": ["integer", "null"]},
                         "stdout": {"type": "string"}, "stderr": {"type": "string"},
                         "secs": {"type": "number"}},
          "required": ["code", "stdout", "stderr", "secs"]}


def in_container(env):
    """M65: whether this loop runs in 10km's container, where run-loop is the main
    process. The image sets TENKM_CONTAINER=1 (Dockerfile), which `docker exec`
    passes to every process it starts there."""
    return env.get(CONTAINER_VAR, "") not in ("", "0")


def _tail(data, cap=OUTPUT_CAP):
    return data[-cap:].decode("utf-8", errors="replace")


class Runner:
    """Runs msm or 10km for the write tools (M32-M34), one call at a time (the
    server serialises writes, M27)."""

    def __init__(self, cfg, bin_dir=None, env=None, timeout=WRITE_TIMEOUT):
        self.cfg = cfg
        self.bin_dir = bin_dir or BIN
        self.timeout = timeout
        # The environment the server was started in (M28), with the loop it serves.
        env = dict(os.environ if env is None else env)
        env["LOOP_ROOT"] = cfg.root
        env["PATH"] = os.pathsep.join(p for p in (self.bin_dir, env.get("PATH")) if p)
        self.env = env

    def run(self, argv):
        """argv[0] is "msm" or "10km": {code, stdout, stderr, secs}. code is None
        when the command couldn't start or was killed at the time-out (M33)."""
        exe = os.path.join(self.bin_dir, argv[0])
        cwd = self.cfg.root if os.path.isdir(self.cfg.root) else None
        result, _ = run_script(exe, argv[1:], self.env, self.timeout, cwd=cwd, label=argv[0])
        return result


def run_script(exe, args, env, timeout, cwd=None, label=None, stdout_cap=OUTPUT_CAP):
    """Runs the Python script `exe` with `args` as the write tools do (M33): in a
    session of its own, stdin closed, output in temporary files, its process group
    killed after `timeout` seconds. Returns ({code, stdout, stderr, secs}, timed_out);
    code is None when it couldn't start or was killed. Also status.report's
    runner (M56). stdout_cap: the bytes of stdout kept, its tail (status.get takes
    more, M114)."""
    t0 = time.monotonic()
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        try:
            p = subprocess.Popen([sys.executable, exe, *args], cwd=cwd, env=env,
                                 stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                 start_new_session=True)
        except OSError as e:
            return ({"code": None, "stdout": "", "stderr": f"Can't run {label or exe}: {e}",
                     "secs": round(time.monotonic() - t0, 3)}, False)
        timed_out = False
        try:
            code = p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(p.pid, signal.SIGKILL)  # the command and what it started
            except OSError:
                p.kill()
            p.wait()
            code = None
        secs = round(time.monotonic() - t0, 3)
        out.seek(0)
        err.seek(0)
        stdout, stderr = _tail(out.read(), stdout_cap), _tail(err.read())
    if timed_out:
        stderr += (("\n" if stderr and not stderr.endswith("\n") else "")
                   + f"10km mcp: timed out after {timeout} s; killed\n")
    return {"code": code, "stdout": stdout, "stderr": stderr, "secs": secs}, timed_out


def _label(argv):
    """The command as a short phrase for messages, without JSON arguments."""
    words = [a for a in argv if not a.startswith("{")]
    return " ".join(words[:4])


def _finish(argv, result):
    """M34: the result, or isError (with the result) when the code isn't 0."""
    if result["code"] == 0:
        return result
    last = (result["stderr"].strip().splitlines() or result["stdout"].strip().splitlines()
            or [""])[-1]
    if result["code"] is None:
        what = "timed out" if "timed out after" in result["stderr"] else "could not run"
    else:
        what = f"exited {result['code']}"
    raise ToolError(f"{_label(argv)} {what}" + (f": {last[:300]}" if last else ""), result)


def _summary(name):
    def text(result):
        first = (result["stdout"].strip().splitlines() or [""])[0]
        return (f"{name}: exit {result['code']} in {result['secs']} s"
                + (f": {first[:150]}" if first else ""))
    return text


def _non_empty(tool, arguments, name):
    """M62: a required text argument, non-empty after trimming, else nothing runs."""
    value = arguments.get(name, "")
    if not value.strip():
        raise ToolError(f"{tool}: argument {name}: must not be empty")
    return value


SESSION_NAME = re.compile(r"[A-Za-z0-9._-]+")
FIFO_TIMEOUT = 5  # seconds a terminal write waits for the host to take its input


def _terminal_dir(cfg, tool, name):
    """An interactive session's directory (M98, M99), or ToolError."""
    if not SESSION_NAME.fullmatch(name) or name in (".", ".."):
        raise ToolError(f"{tool}: no session {name!r} in this loop")
    directory = os.path.join(cfg.root, name)
    try:  # read-only, as the read tools read loop.db (M35)
        db = sqlite3.connect(pathlib.Path(os.path.abspath(cfg.db)).as_uri() + "?mode=ro", uri=True, timeout=5)
        try:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version != msm.SCHEMA_VERSION:   # R359
                raise ToolError(f"{tool}: the loop database is schema version {version}; this 10km "
                                f"reads version {msm.SCHEMA_VERSION}")
            row = db.execute("SELECT kind, closed FROM sessions WHERE name = ?", (name,)).fetchone()
            row = dict(zip(("kind", "closed"), row)) if row else None
        finally:
            db.close()
    except sqlite3.Error as e:
        raise ToolError(f"{tool}: can't read the session: {e}")
    if row is None or row["kind"] != "interactive" or row["closed"]:
        raise ToolError(f"{tool}: {name} is not an interactive operator session of this loop")
    return directory


def _to_fifo(tool, directory, fifo, data):
    """Write data to the terminal host's FIFO: {code, stdout, stderr, secs}.
    ToolError when the agent isn't alive: its exit code is recorded, or no host has
    the FIFO open for reading (ENXIO)."""
    t0 = time.monotonic()
    code = _terminal_code(directory)
    if code is not None:
        raise ToolError(f"{tool}: the agent isn't alive: it exited {code}")
    try:
        fd = os.open(os.path.join(directory, fifo), os.O_WRONLY | os.O_NONBLOCK
                     | getattr(os, "O_NOFOLLOW", 0))
    except OSError as e:
        if e.errno in (errno.ENXIO, errno.ENOENT):
            raise ToolError(f"{tool}: the agent isn't alive: no terminal host is running")
        raise ToolError(f"{tool}: can't open {fifo}: {e}")
    try:
        if not stat.S_ISFIFO(os.fstat(fd).st_mode):
            raise ToolError(f"{tool}: {fifo} is not a FIFO")
        sent, deadline = 0, t0 + FIFO_TIMEOUT
        while sent < len(data):
            try:
                sent += os.write(fd, data[sent:])
            except BlockingIOError:
                if time.monotonic() > deadline:
                    raise ToolError(f"{tool}: the terminal took {sent} of {len(data)} bytes in "
                                    f"{FIFO_TIMEOUT} s; the agent isn't reading")
                time.sleep(0.02)
            except BrokenPipeError:
                raise ToolError(f"{tool}: the agent isn't alive: its terminal host exited")
    finally:
        os.close(fd)
    return {"code": 0, "stdout": f"wrote {len(data)} bytes to {fifo}\n", "stderr": "",
            "secs": round(time.monotonic() - t0, 3)}


def _terminal_code(directory):
    try:
        with open(os.path.join(directory, "terminal.json")) as f:
            code = json.load(f).get("code")
    except (OSError, ValueError, AttributeError):
        return None
    return code if isinstance(code, int) and not isinstance(code, bool) else None


def _obj(props=None, required=()):
    schema = {"type": "object", "properties": props or {}}
    if required:
        schema["required"] = list(required)
    return schema


S = {"type": "string"}
INT = {"type": "integer"}


def write_tools(cfg, bin_dir=None, env=None, timeout=WRITE_TIMEOUT):
    """The write tools, in tools/list order (spec §2's table; M15, M58-M67, M117)."""
    runner = Runner(cfg, bin_dir, env, timeout)

    def run(argv):
        return _finish(argv, runner.run(argv))

    def resolution(tool, arguments):  # M60
        text = _non_empty(tool, arguments, "resolution")
        operator = (arguments.get("operator") or "").strip()
        if operator:
            text += f"\n\n(by {operator} via {mcp.request_client() or 'unknown'})"  # as mtv 0.1
        return text

    def issue_id(tool, arguments):  # M41, R409
        issue = arguments.get("id")
        if isinstance(issue, bool) or not isinstance(issue, int) or issue < 1:
            raise ToolError(f"{tool}: argument id: must be an issue's id, an integer from 1")
        return issue

    def issue_update(tool, status):  # M58, M59
        def handler(arguments):
            issue = issue_id(tool, arguments)
            text = resolution(tool, arguments)
            return run(["msm", "issue", "update", str(issue),
                        json.dumps({"status": status, "resolution": text})])
        return handler

    def update_issue(arguments):  # M117; severity: the schema's enum (M19); msm checks the rest
        tool = "issues.update"
        issue = issue_id(tool, arguments)
        data = {k: arguments[k] for k in ("severity", "urgent_if", "assignee_role") if k in arguments}
        if not data:
            raise ToolError(f"{tool}: argument severity, urgent_if or assignee_role: give at "
                            "least one")
        if "assignee_role" in data:
            _non_empty(tool, data, "assignee_role")  # a string, by the schema
        if "urgent_if" in data and not data["urgent_if"]:
            data["urgent_if"] = None  # "" or null clears it
        return run(["msm", "issue", "update", str(issue), json.dumps(data)])

    def create_issue(arguments):  # M61, M62; msm checks the assignee (R417)
        data = {"type": _non_empty("issues.create", arguments, "type"),
                "title": _non_empty("issues.create", arguments, "title"),
                "assignee_role": arguments.get("assignee_role"),
                "severity": arguments.get("severity") or "low"}
        data.update({k: arguments[k] for k in ("description", "urgent_if") if k in arguments})
        return run(["msm", "issue", "create", json.dumps(data)])

    def pause(now):  # M63
        def handler(arguments):
            reason = (arguments.get("reason") or "").strip()
            if reason == "--now":  # `10km pause` would read it as the option
                raise ToolError("argument reason: must not be the option --now")
            return run(["10km", "pause", *(["--now"] if now else []), *([reason] if reason else [])])
        return handler

    def start(arguments):  # M64, M65
        if in_container(runner.env):
            raise ToolError("loop.start: this loop runs in a container, where run-loop is the "
                            "main process and already the scheduler; nothing was run. Use "
                            "loop.resume to resume a stopped loop, or restart the container.")
        return run(["10km", "start"])

    def budget_set(arguments):  # M119: a finite number above 0, as the budget reads it (R374)
        total = arguments.get("total")
        try:
            ok = (not isinstance(total, bool) and isinstance(total, (int, float))
                  and math.isfinite(total) and total > 0)
        except OverflowError:  # an integer too large for a float
            ok = False
        if not ok:
            raise ToolError("budget.set: argument total: must be a number above 0")
        return run(["10km", "config", "set", "budget.total",
                    str(total) if isinstance(total, int) else repr(float(total))])

    def schedule_fields(tool, arguments, names):  # M116
        data = {k: arguments[k] for k in names if k in arguments}
        if "times" in data and (not isinstance(data["times"], list)
                                or not all(isinstance(t, str) for t in data["times"])):
            raise ToolError(f"{tool}: argument times: must be a list of strings")
        if "timezone" in data and data["timezone"] == "":
            data["timezone"] = None  # UTC
        return data

    def schedule_create(arguments):  # M116
        tool = "schedules.create"
        _non_empty(tool, arguments, "name")
        _non_empty(tool, arguments, "prompt")
        return run(["msm", "schedule", "create", json.dumps(schedule_fields(
            tool, arguments, ("name", "times", "prompt", "timezone", "timeout", "enabled")))])

    def schedule_update(arguments):  # M116
        tool = "schedules.update"
        name = _non_empty(tool, arguments, "name")
        data = schedule_fields(tool, arguments, ("times", "prompt", "timezone", "timeout", "enabled"))
        if not data:
            raise ToolError(f"{tool}: give at least one of times, prompt, timezone, timeout, enabled")
        return run(["msm", "schedule", "update", name, json.dumps(data)])

    def schedule_run(arguments):  # M116
        return run(["10km", "schedule", "run", _non_empty("schedules.run", arguments, "name")])

    def session_command(tool, verb):  # M66, M83
        def handler(arguments):
            name = _non_empty(tool, arguments, "name")
            return run(["10km", "session", verb, name])
        return handler

    def start_one_shot(arguments):  # M89
        user = _non_empty("sessions.start_one_shot", arguments, "user")
        message = _non_empty("sessions.start_one_shot", arguments, "message")
        return run(["10km", "session", "start", user, "--detach", "--", message])

    def size(tool, arguments, name, default=None):
        value = arguments.get(name, default)
        if isinstance(value, bool) or not isinstance(value, int) or not 0 < value <= 1000:
            raise ToolError(f"{tool}: argument {name}: must be an integer from 1 to 1000")
        return value

    def start_interactive(arguments):  # M96
        tool = "sessions.start_interactive"
        user = _non_empty(tool, arguments, "user")
        cols, rows = size(tool, arguments, "cols", 120), size(tool, arguments, "rows", 36)
        return run(["10km", "session", "start", user, "--terminal", "--cols", str(cols),
                    "--rows", str(rows)])

    def restart_interactive(arguments):  # M96
        name = _non_empty("sessions.restart_interactive", arguments, "name")
        return run(["10km", "session", "run", name, "--terminal"])

    def terminal_write(arguments):  # M98: straight to the FIFO, not a 10km command
        tool = "sessions.terminal_write"
        directory = _terminal_dir(cfg, tool, _non_empty(tool, arguments, "name"))
        try:
            data = base64.b64decode(arguments.get("data") or "", validate=True)
        except (binascii.Error, ValueError):
            raise ToolError(f"{tool}: argument data: must be base64")
        return _to_fifo(tool, directory, "terminal.in", data)

    def terminal_resize(arguments):  # M99
        tool = "sessions.terminal_resize"
        directory = _terminal_dir(cfg, tool, _non_empty(tool, arguments, "name"))
        cols, rows = size(tool, arguments, "cols"), size(tool, arguments, "rows")
        return _to_fifo(tool, directory, "terminal.ctl", f"{cols} {rows}\n".encode())

    reason = _obj({"reason": S})
    answer_in = _obj({"id": INT, "resolution": S, "operator": S}, ("id", "resolution"))
    specs = [
        ("issues.answer", answer_in, issue_update("issues.answer", "answered"),
         "Answer an issue: runs `msm issue update <id>` setting status answered and the "
         "resolution (non-empty), as the operator, or as the calling session under msm's rules. "
         "With operator, '(by <operator> via <client>)' is appended after a blank line. The "
        "answer is recorded "
         "and the role that raised the issue acts on it; it can't be withdrawn, only followed "
         "by another update."),
        ("issues.resolve", answer_in, issue_update("issues.resolve", "resolved"),
         "Resolve an issue: runs `msm issue update <id>` setting status resolved and the "
         "resolution (non-empty), under msm's rules. With operator, '(by <operator> via "
         "<client>)' is appended after a blank line. A resolved issue is closed: it can't be reopened."),
        ("issues.update",
         _obj({"id": INT, "severity": {"type": "string", "enum": list(SEVERITIES)},
               "urgent_if": {"type": ["string", "null"]}, "assignee_role": S}, ("id",)),
         update_issue,
         "Change an issue: runs `msm issue update <id>` setting the fields given, at least one: "
         "severity (low, high or blocking), urgent_if (empty or null clears it), assignee_role "
         "(planner, curator, operator or a schedule's role, as msm checks), as the operator, "
         "or as the calling session under msm's rules. The previous values are not kept: "
         "update again to change them back."),
        ("issues.create",
         _obj({"type": S, "title": S, "assignee_role": S, "description": S,
               "severity": {"type": "string", "enum": list(SEVERITIES)}, "urgent_if": S},
              ("type", "title", "assignee_role")),
         create_issue,
         "Create an issue: runs `msm issue create` with the type and title (each non-empty; "
         "by convention `backlog` or `escalation`), assignee_role (planner, curator, operator "
         "or a schedule's role, as msm checks), description, severity (low, high or "
         "blocking; default low) and urgent_if, as the operator, or as the calling session "
         "under msm's rules; stdout is the created issue as JSON, with its id. It can't be "
         "deleted here, only resolved."),
        ("loop.stop", reason, pause(False),
         "Stop the loop gently: runs `10km pause [reason]`. Running agents finish their work "
         "and nothing new starts; loop.resume undoes it."),
        ("loop.kill", reason, pause(True),
         "Stop the loop now: runs `10km pause --now [reason]`. Running agents and gate runs "
         "are stopped and their sessions expired, so their unfinished work is not merged; this can't be "
         "undone (loop.resume restarts the loop, not the stopped work). Operator sessions "
         "are left alone."),
        ("loop.resume", _obj(), lambda a: run(["10km", "resume"]),
         "Resume a stopped loop: runs `10km resume`; the Dispatcher starts agents again. "
         "loop.stop stops it again."),
        ("loop.start", _obj(), start,
         "Start the loop: runs `10km start` detached (its own session, stdio closed), which "
         "starts run-loop unless one runs, so it outlives this server, and starts or resumes "
         "the loop; returns once it has started. Not available in a container, where run-loop "
         "is the main process. Refused when this server runs in a session (LOOP_SESSION set). "
         "loop.stop stops the loop again."),
        ("loop.dispatch", _obj(), lambda a: run(["10km", "dispatch"]),
         "Run one Dispatcher pass now: runs `10km dispatch`, which may start agents, time out "
         "or expire sessions and advance the loop's phase, as the scheduled pass would. What "
         "it starts or expires isn't undone. Refused when this server runs in a session "
         "(LOOP_SESSION set)."),
        ("budget.set", _obj({"total": {"type": "number"}}, ("total",)), budget_set,
         "Set the loop's budget: runs `10km config set budget.total <total>` (a number above 0, "
         "in the unit spend is counted in), which only the operator may do; the Dispatcher "
         "stops the loop when spend reaches it. The previous total is not kept: set it again "
         "to change it back (`10km config unset budget.total` removes it)."),
        ("schedules.create",
         _obj({"name": S, "times": {"type": "array", "items": S}, "prompt": S,
               "timezone": {"type": ["string", "null"]}, "timeout": {"type": ["integer", "null"]},
               "enabled": {"type": "boolean"}}, ("name", "times", "prompt")),
         schedule_create,
         "Create a schedule: runs `msm schedule create`. name: [a-z][a-z0-9-]*; times: a list of "
         "5-field cron expressions, @hourly, @daily, @weekly, @monthly or '@cycles N' (any of "
         "them fires); prompt: its prompt file in the loop repo (its runs are agent sessions "
         "with worktrees, merged by the Curator; its name is their role); timezone: an IANA name (default "
         "UTC); timeout: seconds; enabled (default true). It runs first at its first time. "
         "It can't be removed here (`msm schedule remove` can); change or disable it with "
         "schedules.update."),
        ("schedules.update",
         _obj({"name": S, "times": {"type": "array", "items": S}, "prompt": S,
               "timezone": {"type": ["string", "null"]}, "timeout": {"type": ["integer", "null"]},
               "enabled": {"type": "boolean"}}, ("name",)),
         schedule_update,
         "Change a schedule: runs `msm schedule update <name>` with the given fields (times, "
         "prompt, timezone, timeout, enabled; null clears timezone, to UTC, or timeout, to its "
         "role's); a change to times or timezone sets when it is next due from now. The previous values are not kept: update again to change them back."),
        ("schedules.run", _obj({"name": S}, ("name",)), schedule_run,
         "Run a schedule once, now: runs `10km schedule run <name>`, which makes it due now "
         "and wakes run-loop. It starts when a free place allows, after any open run of it, "
         "and only while the loop runs; then it keeps its times. A started run "
         "can't be taken back."),
        ("sessions.start_one_shot", _obj({"user": S, "message": S}, ("user", "message")),
         start_one_shot,
         "Start a one-shot operator session: runs `10km session start <user> --detach -- "
         "<message>`, which creates the session (a worktree of every repo on its own branch) "
         "and runs the operator's agent (OPERATOR_AGENT, permission checks off) on the "
         "instructions in message (non-empty), unattended, detached from this server; stdout "
         "is the session name. What the agent does can't be undone here: stop it with "
         "sessions.stop_agent, discard the session with sessions.cancel."),
        ("sessions.start_interactive",
         _obj({"user": S, "cols": INT, "rows": INT}, ("user",)), start_interactive,
         "Start an interactive operator session: runs `10km session start <user> --terminal "
         "--cols <cols> --rows <rows>` (default 120 x 36), which creates the session (a "
         "worktree of every repo on its own branch) and runs the operator's agent "
         "(OPERATOR_AGENT, permission checks off) on a terminal of that size, detached from "
         "this server; stdout is the session name. Read the terminal with "
         "sessions.terminal_read, type with sessions.terminal_write. What the agent does "
         "can't be undone here: stop it with sessions.stop_agent, discard the session with "
         "sessions.cancel."),
        ("sessions.restart_interactive", _obj({"name": S}, ("name",)), restart_interactive,
         "Start an interactive session's agent again: runs `10km session run <name> "
         "--terminal`, which starts a new agent in the session once the last one has exited "
         "(refused while it runs); its output follows a separator line in the same terminal "
         "log. The earlier agent's conversation is not resumed."),
        ("sessions.terminal_write", _obj({"name": S, "data": S}, ("name", "data")),
         terminal_write,
         "Type into an interactive session's terminal: writes the base64-decoded data (keys "
         "as bytes: text, Enter as \\r, Ctrl-C as \\x03, escape sequences) to its terminal.in, "
         "which the agent reads as keyboard input; an error when the agent isn't alive. What "
         "is typed reaches the agent at once and can't be taken back."),
        ("sessions.terminal_resize",
         _obj({"name": S, "cols": INT, "rows": INT}, ("name", "cols", "rows")),
         terminal_resize,
         "Resize an interactive session's terminal: writes '<cols> <rows>' to its "
         "terminal.ctl; the agent sees the new size (SIGWINCH) and may redraw. An error when "
         "the agent isn't alive. Resize again to change it back."),
        ("sessions.stop_agent", _obj({"name": S}, ("name",)),
         session_command("sessions.stop_agent", "stop"),
         "Stop an operator session's agent: runs `10km session stop <name>`, which stops it "
         "within KILL_GRACE. The session keeps its status and its commits; its uncommitted "
         "changes stay in its worktrees. The stopped run can't be resumed."),
        ("sessions.cancel", _obj({"name": S}, ("name",)),
         session_command("sessions.cancel", "cancel"),
         "Cancel an operator session: runs `10km session cancel <name>`, which stops its "
         "agent and closes the session as cancelled: its worktrees and directory are removed, "
         "so the Curator never sees it and its work won't be merged; its record stays. Its branches are kept (stdout names each with its "
         "last commit). Uncommitted changes are lost. This can't be undone."),
        ("sessions.done", _obj({"name": S}, ("name",)), session_command("sessions.done", "done"),
         "Mark a session done: runs `10km session done <name>`, handing its committed work to "
         "the Curator to merge. It can't be marked active again; uncommitted changes in its "
         "worktrees are not merged."),
    ]
    return [{"name": name, "description": description, "inputSchema": schema,
             "outputSchema": RESULT, "handler": handler, "write": True,
             "summary": _summary(name)}
            for name, schema, handler, description in specs]
