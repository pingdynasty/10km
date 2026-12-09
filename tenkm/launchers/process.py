"""The process launcher: runs the role's agent command as a detached process group.

Handle: "process:<pid>:<start time>". The pid is also the process group id. The
start time (from `ps`, in UTC and the C locale) guards against pid reuse: a
recycled pid has a different start time, so it is never treated as ours.

The agent counts as alive while any process in its group is alive, so children
that outlive the agent's own process are found and stopped too.

A group is signalled only when it is verifiably the agent's: its leader is the
process the handle names (same pid and start time), or, once the leader has
exited, a member of the group started no earlier than it did. A handle whose pid
isn't a number above 1 is refused: signalling group 0 or 1 would reach the
caller's own group or every process.
"""
import os
import re
import signal
import subprocess
import time
from datetime import datetime

from .. import config

PS_ENV = dict(os.environ, TZ="UTC", LC_ALL="C")


def _ps(pid, field):
    p = subprocess.run(["ps", "-o", f"{field}=", "-p", str(pid)],
                       capture_output=True, text=True, env=PS_ENV)
    return p.stdout.strip() if p.returncode == 0 else ""


HANDLE = re.compile(r"process:([1-9][0-9]*):(.*)", re.S)
LSTART = "%a %b %d %H:%M:%S %Y"  # ps lstart in the C locale


def _parse(handle):
    """(pid, start time) of a handle; ValueError unless the pid is a number above 1."""
    m = HANDLE.fullmatch(handle or "")
    if not m or int(m.group(1)) <= 1:
        raise ValueError(f"not a process handle: {handle!r}")
    return int(m.group(1)), m.group(2)


def _when(lstart):
    try:
        return datetime.strptime(" ".join(lstart.split()), LSTART)
    except ValueError:
        return None


def _members(pgid):
    """Start times of the group's running processes (zombies don't count)."""
    # One -o per field: procps-ng 3.3.10 reads "pgid=,stat=,lstart=" as a single
    # column (pgid, headed ",stat=,lstart="), so no group would have a member.
    p = subprocess.run(["ps", "-A", "-o", "pgid=", "-o", "stat=", "-o", "lstart="],
                       capture_output=True, text=True, env=PS_ENV)
    out = []
    for line in p.stdout.splitlines():
        fields = line.split(None, 2)
        if len(fields) == 3 and fields[0] == str(pgid) and not fields[1].startswith("Z"):
            out.append(_when(fields[2]))
    return out


def _group_exists(pgid):
    """True if any process in the group is running (zombies don't count)."""
    return bool(_members(pgid))


def _ours(pid, started):
    """Whether group `pid` is verifiably the agent's (see the module docstring)."""
    state = _state(f"process:{pid}:{started}")
    if state == "ours":
        return _group_exists(pid)
    if state == "reused":
        return False
    t0 = _when(started)
    return t0 is not None and any(t is not None and t >= t0 for t in _members(pid))


def _state(handle):
    """'ours' if the group leader is our process, 'gone' if it has exited, or
    'reused' if another process now has its pid."""
    pid, started = _parse(handle)
    current = _ps(pid, "lstart")
    if not current:
        return "gone"
    return "ours" if current == started else "reused"


def launch(cfg, session, role, env, log_path):
    """Run the role's agent command with config.bash() (bash on this process's PATH,
    else /bin/bash), not env's (AGENT_PATH may hold none), in a new process group."""
    command = cfg.agent_command(role)
    if not command:
        name = role if role in config.ROLES else config.SCHEDULE  # a schedule's runs
        raise RuntimeError(f"no agent command for {role}: `10km config set LOOP_AGENT <command>` "
                           f"(or {name.upper()}_AGENT)")
    return spawn([config.bash(), "-c", command], session["working_directory"], env, log_path)


def spawn(argv, cwd, env, log_path):
    """Run argv in cwd as a new process group, its output appended to log_path; its
    handle. A schedule's script runs (R419) are started this way, whatever LAUNCHER is."""
    with open(log_path, "ab") as log:
        p = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=log,
                             stderr=log, start_new_session=True)
    return f"process:{p.pid}:{_ps(p.pid, 'lstart')}"


def alive(cfg, handle):
    """True while the agent's group runs; None if it can't tell (no start time, or
    not a valid handle)."""
    try:
        pid, started = _parse(handle)
    except ValueError:
        return None
    if not started:
        return None  # a pid without a start time (migrated from an old database)
    return _ours(pid, started)


def stop(cfg, handle):
    """SIGTERM to the agent's group, a grace period, then SIGKILL; each signal only
    while the group is verifiably the agent's. True when it is gone; False when it
    can't be told or stopped (an invalid handle, no start time, no permission)."""
    try:
        pid, started = _parse(handle)
    except ValueError:
        return False
    if not started:
        return False  # can't be sure the pid is still ours
    for sig in (signal.SIGTERM, signal.SIGKILL):
        if not _ours(pid, started):
            return True
        try:
            os.killpg(pid, sig)
        except ProcessLookupError:
            return True
        except PermissionError:
            return False
        for _ in range(cfg.int("KILL_GRACE", 10) if sig == signal.SIGTERM else 2):
            if not _ours(pid, started):
                return True
            time.sleep(1)
    return not _ours(pid, started)
