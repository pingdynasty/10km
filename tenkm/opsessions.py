"""tenkm.opsessions: operator sessions with an agent run through the launcher
(docs/requirements-mcp.md, Operator Sessions: M77-M82, M86-M88; `kind` of M85).

    start_one_shot(cfg, user, message)  `10km session start <user> --detach -- <message>`
    start_interactive(cfg, user, cols, rows)
                                        `10km session start <user> --terminal [--cols N --rows N]`
    restart_interactive(cfg, name)      `10km session run <name> --terminal`
    stop_agent(cfg, name)               `10km session stop <name>`
    cancel(cfg, name)                   `10km session cancel <name>`

A one-shot session's agent runs as the Dispatcher runs agent roles (M77): through
LAUNCHER, its handle on the session record, its output in <session dir>/agent.log,
and a usage.jsonl line with role operator once it has exited (the Dispatcher's
next pass, `session stop` or the session's removal records it). The Dispatcher
never times out, stops or counts operator sessions (M78, tenkm/dispatch.py). The
session's kind (M85) is in <session dir>/session.json while the session exists,
and in its usage line after.

An interactive session's agent (M90-M94) runs on a pseudo-terminal held by
tenkm/termhost.py, which the launcher starts in place of OPERATOR_AGENT (the
host runs OPERATOR_AGENT); the host's own messages go to agent.log, the agent's
terminal to terminal.log, and its exit code to terminal.json.

Each function returns an exit status and prints what the operator needs; errors
go to stderr as `<code>: <message>`, with msm's codes.
"""
import json
import os
import shlex
import sys
import time

from . import gitutil, launchers, msm, sessions, usage

ONE_SHOT = "one_shot"
INTERACTIVE = "interactive"
HOST = os.path.join(os.path.dirname(os.path.abspath(__file__)), "termhost.py")
TERMINAL_LOG, TERMINAL_IN, TERMINAL_CTL, TERMINAL_STATUS = (
    "terminal.log", "terminal.in", "terminal.ctl", "terminal.json")
DEFAULT_COLS, DEFAULT_ROWS = 120, 36


class OpError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def operator_env(cfg, session=None, message="", one_shot=False, base=None):
    """The environment OPERATOR_AGENT runs in: the loop's, the session's, and
    FIRST_MESSAGE and ONE_SHOT=1 as asked (R127)."""
    env = {k: v for k, v in (os.environ if base is None else base).items()
           if k not in ("LOOP_SESSION", "SESSION", "FIRST_MESSAGE", "ONE_SHOT")}
    loop = cfg.repo_path("loop")
    env.update(LOOP_ROOT=cfg.root, MSM_DB=cfg.db, MSM_LOG=cfg.action_log,
               PATH=os.pathsep.join([os.path.join(loop, "bin"), env.get("PATH", "")]),
               PYTHONPATH=os.pathsep.join(p for p in (loop, env.get("PYTHONPATH")) if p))
    if session:
        env.update(LOOP_SESSION=session, SESSION=session)
    if message:
        env["FIRST_MESSAGE"] = message
    if one_shot:
        env["ONE_SHOT"] = "1"
    return env


def intro(session):
    """The session introduction OPERATOR_AGENT starts with (R127, M86)."""
    loop = os.path.join(session["working_directory"], "loop")
    return (f"You are the operator's agent in the 10km operator session {session['name']}, in "
            f"its loop worktree {loop}. Read prompts/session.md there and follow it.")


def start_one_shot(cfg, user, message):
    """M86, M87: create an operator session and launch OPERATOR_AGENT on it with
    ONE_SHOT=1, detached; print the session name. Without a message, or without
    OPERATOR_AGENT, nothing is created."""
    if not message.strip():
        raise OpError(msm.EINVAL, "--detach needs the instructions: "
                                  "10km session start <username> --detach -- <message>")
    if not cfg.agent_command("operator"):
        raise OpError(msm.EINVAL, "no agent command for the operator: set OPERATOR_AGENT "
                                  "in host.env")
    try:
        s = sessions.create(cfg, "operator", user)
    except sessions.SessionError as e:
        raise OpError(e.code, e.message)
    name, directory = s["name"], s["working_directory"]
    try:
        usage.write_kind(directory, ONE_SHOT)
        first = f"{intro(s)}\n\nThe operator's instructions: {message}"
        env = operator_env(cfg, name, first, one_shot=True)
        with msm.transaction(cfg.db) as m:  # as the Dispatcher does, before the launch
            m.session_update(name, {"handle": f"pending:{os.getpid()}"})
        # The agent works in the session's loop worktree, as in a terminal (R127).
        handle = launchers.get(cfg).launch(cfg, dict(s, working_directory=os.path.join(
            directory, "loop")), "operator", env, os.path.join(directory, "agent.log"))
        with msm.transaction(cfg.db) as m:
            m.session_update(name, {"handle": handle})
    except Exception as e:
        sessions.remove(cfg, name)
        raise OpError(msm.EINVAL, f"launch failed, session {name} removed: {e}")
    print(name)
    print(f"Agent log: {os.path.join(directory, 'agent.log')}\n"
          f"Stop the agent: 10km session stop {name}\n"
          f"Cancel the session: 10km session cancel {name}", file=sys.stderr)
    return 0


def _operator_session(cfg, name):
    with msm.transaction(cfg.db) as m:
        m.check_caller()
        row = m.one("SELECT * FROM sessions WHERE name = ?", name)
    if row is None:
        raise OpError(msm.ENOENT, f"no session {name}")
    s = dict(row)
    if s["role"] != "operator":
        raise OpError(msm.EPERM, f"{name} is not an operator session; stop the loop's "
                                 "agents with 10km pause --now")
    return s


def _stop(cfg, s):
    """Stop a session's agent (M80): "stopped", "not running" or "none" (no handle).
    Raises OpError if the launcher can't stop it."""
    handle = s.get("handle")
    if not handle:
        return "none"
    launcher = launchers.for_handle(handle)
    if launcher is None:
        raise OpError(msm.EPERM, f"can't stop the agent of {s['name']}: its launcher is "
                                 f"unknown (handle {handle})")
    if launcher.alive(cfg, handle) is False:
        return "not running"
    if not launcher.stop(cfg, handle):
        raise OpError(msm.EPERM, f"the launcher could not stop the agent of {s['name']} "
                                 f"(handle {handle}); stop it by hand")
    return "stopped"


def stop_agent(cfg, name):
    """M80: stop an operator session's agent within KILL_GRACE; the session stays
    active with its commits. Its usage is recorded (M77)."""
    s = _operator_session(cfg, name)
    state = _stop(cfg, s)
    if state != "none":
        usage.safe_record(cfg, s)
    print({"none": f"{name} has no agent to stop",
           "not running": f"The agent of {name} is not running",
           "stopped": f"Stopped the agent of {name}"}[state]
          + f"; the session stays {s['status']}.")
    return 0


def _branch_heads(cfg, name):
    """(repo, branch, last commit) of each repo where the session's branch exists."""
    heads = []
    for repo in cfg.repos():
        path = cfg.repo_path(repo)
        if os.path.isdir(path) and gitutil.branch_exists(cfg, repo, name):
            last = gitutil.git(path, "log", "-1", "--format=%h %s", name, check=False)
            heads.append((repo, name, last))
    return heads


def cancel(cfg, name):
    """M81, M82: end an operator session without merging it. Stops its agent,
    removes its worktrees, directory and record (so no Curator sees it), keeps its
    branches and prints each with its last commit; logs `session cancel`."""
    s = _operator_session(cfg, name)
    if s["status"] != "active":
        with msm.transaction(cfg.db) as m:
            if m.active("curator"):
                raise OpError(msm.EPERM, f"{name} is {s['status']} and a Curator is running, "
                                         "which may be merging it; cancel it after the Curator")
    _stop(cfg, s)
    heads = _branch_heads(cfg, name)
    with msm.transaction(cfg.db) as m:
        m.check_caller()
        m.log("session cancel", name=name, role=s["role"], cycle=s["cycle"],
              branches={repo: last for repo, _, last in heads})
    sessions.remove(cfg, name, protected={name})  # usage first, then all but branches
    print(f"Cancelled {name}: not merged; uncommitted changes are lost.")
    for repo, branch, last in heads:
        print(f"{repo}: branch {branch} at {last}")
    return 0


# --- interactive sessions (M90-M94) -------------------------------------------

class _HostConfig:
    """cfg as the launcher sees it for an interactive session: the operator's agent
    command is the terminal host's, which runs OPERATOR_AGENT (M90)."""

    def __init__(self, cfg, command):
        self._cfg, self._command = cfg, command

    def agent_command(self, role):
        return self._command

    def __getattr__(self, name):
        return getattr(self._cfg, name)


def terminal_status(directory):
    """The session's terminal.json ({cols, rows, code, ...}), or {}."""
    try:
        with open(os.path.join(directory, TERMINAL_STATUS)) as f:
            status = json.load(f)
    except (OSError, ValueError):
        return {}
    return status if isinstance(status, dict) else {}


def _write_status(directory, status):
    tmp = os.path.join(directory, TERMINAL_STATUS + ".tmp")
    with open(tmp, "w") as f:
        json.dump(status, f)
    os.replace(tmp, os.path.join(directory, TERMINAL_STATUS))


def _check_size(cols, rows):
    for what, n in (("--cols", cols), ("--rows", rows)):
        if not 0 < n <= 1000:
            raise OpError(msm.EINVAL, f"{what} must be between 1 and 1000, not {n}")


def _launch_terminal(cfg, s, cols, rows):
    """Launch the terminal host for session s (a record) on a cols x rows terminal;
    the handle goes on the session record (M77, M90)."""
    name, directory = s["name"], s["working_directory"]
    for fifo in (TERMINAL_IN, TERMINAL_CTL):
        path = os.path.join(directory, fifo)
        if not os.path.exists(path):
            os.mkfifo(path, 0o600)
    # Until the host writes its own: the size, and no exit code (the agent runs).
    _write_status(directory, {"cols": cols, "rows": rows, "code": None})
    env = operator_env(cfg, name, intro(s))
    env["TENKM_TERMINAL_AGENT"] = cfg.agent_command("operator")
    grace = max(0.5, cfg.int("KILL_GRACE", 10) / 2)  # the host stops the agent first
    host = " ".join(shlex.quote(a) for a in (sys.executable, "-I", HOST, directory, str(cols),
                                             str(rows), str(grace)))
    with msm.transaction(cfg.db) as m:  # as the Dispatcher does, before the launch
        m.session_update(name, {"handle": f"pending:{os.getpid()}"})
    handle = launchers.get(cfg).launch(_HostConfig(cfg, f"exec {host}"), dict(
        s, working_directory=os.path.join(directory, "loop")), "operator", env,
        os.path.join(directory, "agent.log"))
    with msm.transaction(cfg.db) as m:
        m.session_update(name, {"handle": handle})
    return handle


def _print_terminal(name, directory):
    print(name)
    print(f"Terminal log: {os.path.join(directory, TERMINAL_LOG)}\n"
          f"Type into it: {os.path.join(directory, TERMINAL_IN)}\n"
          f"Stop the agent: 10km session stop {name}\n"
          f"Cancel the session: 10km session cancel {name}", file=sys.stderr)


def start_interactive(cfg, user, cols=DEFAULT_COLS, rows=DEFAULT_ROWS):
    """M90: create an operator session and run OPERATOR_AGENT interactively (no
    ONE_SHOT) on a cols x rows pseudo-terminal held by the terminal host, launched
    detached; print the session name. Without OPERATOR_AGENT nothing is created."""
    _check_size(cols, rows)
    if not cfg.agent_command("operator"):
        raise OpError(msm.EINVAL, "no agent command for the operator: set OPERATOR_AGENT "
                                  "in host.env")
    try:
        s = sessions.create(cfg, "operator", user)
    except sessions.SessionError as e:
        raise OpError(e.code, e.message)
    name, directory = s["name"], s["working_directory"]
    try:
        usage.write_kind(directory, INTERACTIVE)
        _launch_terminal(cfg, s, cols, rows)
    except Exception as e:
        sessions.remove(cfg, name)
        raise OpError(msm.EINVAL, f"launch failed, session {name} removed: {e}")
    _print_terminal(name, directory)
    return 0


def restart_interactive(cfg, name):
    """M94: start the agent again in an active interactive session whose agent has
    exited, at the terminal's last size; its output follows a separator line in the
    same terminal.log. Refused while the agent is alive, or can't be known not to be."""
    s = _operator_session(cfg, name)
    directory = s["working_directory"]
    if s["status"] != "active":
        raise OpError(msm.EPERM, f"{name} is {s['status']}: only an active session's agent "
                                 "can be started again")
    if usage.read_kind(directory) != INTERACTIVE:
        raise OpError(msm.EPERM, f"{name} is not an interactive session (started with "
                                 "10km session start <username> --terminal)")
    handle = s.get("handle")
    if handle:
        launcher = launchers.for_handle(handle)
        state = launcher.alive(cfg, handle) if launcher is not None else None
        if state is not False:
            raise OpError(msm.EPERM, f"the agent of {name} is " + (
                "still running: stop it first with 10km session stop " + name if state
                else f"not known to have exited (handle {handle})"))
    status = terminal_status(directory)
    cols, rows = status.get("cols"), status.get("rows")
    if not (isinstance(cols, int) and isinstance(rows, int) and 0 < cols <= 1000
            and 0 < rows <= 1000):
        cols, rows = DEFAULT_COLS, DEFAULT_ROWS
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    with open(os.path.join(directory, TERMINAL_LOG), "ab") as f:
        f.write(f"\r\n\x1b[0m--- 10km: agent restarted at {stamp} "
                f"(the last exited {status.get('code')}) ---\r\n".encode())
    try:
        _launch_terminal(cfg, s, cols, rows)
    except Exception as e:
        raise OpError(msm.EINVAL, f"launch failed: {e}")
    _print_terminal(name, directory)
    return 0
