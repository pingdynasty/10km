"""tenkm.mcpwrite: the write tools of `10km mcp` (docs/requirements-mcp.md,
Identity and Permissions, Write Tools: M28-M34, M58-M67; the one-shot operator
session tools of Operator Sessions: M83, M89).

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
import json
import os
import signal
import subprocess
import sys
import tempfile
import time

from . import mcp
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


def _tail(data):
    return data[-OUTPUT_CAP:].decode("utf-8", errors="replace")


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


def run_script(exe, args, env, timeout, cwd=None, label=None):
    """Runs the Python script `exe` with `args` as the write tools do (M33): in a
    session of its own, stdin closed, output in temporary files, its process group
    killed after `timeout` seconds. Returns ({code, stdout, stderr, secs}, timed_out);
    code is None when it couldn't start or was killed. Also status.report's and
    metrics.report's runner (M56, M109)."""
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
        stdout, stderr = _tail(out.read()), _tail(err.read())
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


def _obj(props=None, required=()):
    schema = {"type": "object", "properties": props or {}}
    if required:
        schema["required"] = list(required)
    return schema


S = {"type": "string"}


def write_tools(cfg, bin_dir=None, env=None, timeout=WRITE_TIMEOUT):
    """The write tools, in tools/list order (spec §2's table; M15, M58-M67)."""
    runner = Runner(cfg, bin_dir, env, timeout)

    def run(argv):
        return _finish(argv, runner.run(argv))

    def resolution(tool, arguments):  # M60
        text = _non_empty(tool, arguments, "resolution")
        operator = (arguments.get("operator") or "").strip()
        if operator:
            text += f"\n\n(by {operator} via {mcp.request_client() or 'unknown'})"  # as mtv 0.1
        return text

    def issue_update(tool, status):  # M58, M59
        def handler(arguments):
            issue = _non_empty(tool, arguments, "id")
            text = resolution(tool, arguments)
            return run(["msm", "issue", "update", issue,
                        json.dumps({"status": status, "resolution": text})])
        return handler

    def create_backlog(arguments):  # M61
        title = _non_empty("issues.create_backlog", arguments, "title")
        return run(["msm", "issue", "create", json.dumps({
            "type": "backlog", "title": title, "description": arguments.get("description") or "",
            "assignee_role": "planner", "severity": arguments.get("severity") or "low"})])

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

    def session_command(tool, verb):  # M66, M83
        def handler(arguments):
            name = _non_empty(tool, arguments, "name")
            return run(["10km", "session", verb, name])
        return handler

    def start_one_shot(arguments):  # M89
        user = _non_empty("sessions.start_one_shot", arguments, "user")
        message = _non_empty("sessions.start_one_shot", arguments, "message")
        return run(["10km", "session", "start", user, "--detach", "--", message])

    reason = _obj({"reason": S})
    answer_in = _obj({"id": S, "resolution": S, "operator": S}, ("id", "resolution"))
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
        ("issues.create_backlog",
         _obj({"title": S, "description": S,
                  "severity": {"type": "string", "enum": list(SEVERITIES)}}, ("title",)),
         create_backlog,
         "Create a backlog item for the Planner: runs `msm issue create` with type backlog, "
         "the title (non-empty), description and severity (low, high or blocking; default "
         "low). It can't be deleted here, only resolved."),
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
         "is the main process. loop.stop stops the loop again."),
        ("loop.dispatch", _obj(), lambda a: run(["10km", "dispatch"]),
         "Run one Dispatcher pass now: runs `10km dispatch`, which may start agents, time out "
         "or expire sessions and advance the loop's phase, as the scheduled pass would. What "
         "it starts or expires isn't undone."),
        ("sessions.start_one_shot", _obj({"user": S, "message": S}, ("user", "message")),
         start_one_shot,
         "Start a one-shot operator session: runs `10km session start <user> --detach -- "
         "<message>`, which creates the session (a worktree of every repo on its own branch) "
         "and runs the operator's agent (OPERATOR_AGENT, permission checks off) on the "
         "instructions in message (non-empty), unattended, detached from this server; stdout "
         "is the session name. What the agent does can't be undone here: stop it with "
         "sessions.stop_agent, discard the session with sessions.cancel."),
        ("sessions.stop_agent", _obj({"name": S}, ("name",)),
         session_command("sessions.stop_agent", "stop"),
         "Stop an operator session's agent: runs `10km session stop <name>`, which stops it "
         "within KILL_GRACE. The session stays active with its commits; its uncommitted "
         "changes stay in its worktrees. The stopped run can't be resumed."),
        ("sessions.cancel", _obj({"name": S}, ("name",)),
         session_command("sessions.cancel", "cancel"),
         "Cancel an operator session: runs `10km session cancel <name>`, which stops its "
         "agent and removes its worktrees, directory and record, so the Curator never sees it "
         "and its work won't be merged. Its branches are kept (stdout names each with its "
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
