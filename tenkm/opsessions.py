"""tenkm.opsessions: operator sessions with an agent run through the launcher
(docs/requirements-mcp.md, Operator Sessions: M77-M82, M86-M88; `kind` of M85).

    start_one_shot(cfg, user, message)  `10km session start <user> --detach -- <message>`
    stop_agent(cfg, name)               `10km session stop <name>`
    cancel(cfg, name)                   `10km session cancel <name>`

A one-shot session's agent runs as the Dispatcher runs agent roles (M77): through
LAUNCHER, its handle on the session record, its output in <session dir>/agent.log,
and a usage.jsonl line with role operator once it has exited (the Dispatcher's
next pass, `session stop` or the session's removal records it). The Dispatcher
never times out, stops or counts operator sessions (M78, tenkm/dispatch.py). The
session's kind (M85) is in <session dir>/session.json while the session exists,
and in its usage line after.

Each function returns an exit status and prints what the operator needs; errors
go to stderr as `<code>: <message>`, with msm's codes.
"""
import os
import sys

from . import gitutil, launchers, msm, sessions, usage

ONE_SHOT = "one_shot"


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
