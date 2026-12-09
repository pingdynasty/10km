"""tenkm.runloop: run a Dispatcher pass every DISPATCH_INTERVAL seconds (R136).

One runs per loop (R332): it holds <state dir>/run-loop.lock, with its pid in it,
while it runs. Each pass runs the central loop repo's own bin/dispatch, so agents
can adapt it, with the Python interpreter run-loop runs on. SIGTERM ends it once the current pass is over.
SIGUSR1 (`10km schedule run`, R414) ends the wait: the next pass starts at once, or
right after the current one.

`run-loop` is optional: anything that runs `10km dispatch` regularly (cron, a
systemd timer, launchd) does the same job.
"""
import fcntl
import os
import select
import signal
import subprocess
import sys

from . import config
from .config import BIN
from .dispatch import log

LOCK = "run-loop.lock"
READY_FD = "TENKM_RUN_LOOP_READY_FD"  # tenkm.control.spawn: a byte here once the lock is held


def lock_path(cfg):
    return os.path.join(cfg.state_dir, LOCK)


def running(cfg):
    """The pid of this loop's run-loop, 0 if one runs but its pid isn't written
    yet, or None if none runs."""
    try:
        f = open(lock_path(cfg))
    except FileNotFoundError:
        return None
    with f:
        try:
            fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            text = f.read().strip()
            return int(text) if text.isdigit() else 0
        return None


def dispatch_command(cfg):
    path = os.path.join(cfg.central, "loop", "bin", "dispatch")
    return path if os.access(path, os.X_OK) else os.path.join(BIN, "dispatch")


def run_pass(cfg):
    """One pass: the loop's dispatch, run with this Python (a host's python3 may be
    too old), without LOOP_SESSION: run-loop acts for the operator, even one a session
    started (R384), and dispatch refuses in a session. Its exit status."""
    env = {k: v for k, v in os.environ.items() if k != "LOOP_SESSION"}
    return subprocess.call(config.command(dispatch_command(cfg)), env=env)


def dispatch_interval(cfg):
    """DISPATCH_INTERVAL in seconds, as run-loop waits it: a number (fractions too),
    at least 0; 60 when unset or unreadable. The status report's overdue check uses
    the same value."""
    try:
        value = float(cfg.get("DISPATCH_INTERVAL") or 60)
    except ValueError:
        return 60.0
    return max(value, 0.0) if value == value and value != float("inf") else 60.0


def interval():
    """DISPATCH_INTERVAL, read again before each wait so a change applies."""
    return dispatch_interval(config.load())


def main(argv=None):
    cfg = config.load()
    os.environ["LOOP_ROOT"] = cfg.root
    os.makedirs(cfg.state_dir, exist_ok=True)
    # SIGTERM ends run-loop once the current pass is over. The handler only sets a flag;
    # the wake-up byte Python writes to the pipe ends the wait between passes at once.
    # Both handlers are in place before the pid is written, so a SIGUSR1 sent as soon as
    # the pid can be read (`10km schedule run`) never ends a starting run-loop.
    state = {"stop": False}
    wake_r, wake_w = os.pipe()
    os.set_blocking(wake_w, False)
    signal.set_wakeup_fd(wake_w)
    signal.signal(signal.SIGTERM, lambda signum, frame: state.update(stop=True))
    signal.signal(signal.SIGUSR1, lambda signum, frame: None)  # its wake-up byte ends the wait
    lock = open(lock_path(cfg), "a+")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print(f"run-loop is already running for {cfg.root} (pid {running(cfg) or '?'})",
              file=sys.stderr)
        return 1
    lock.truncate(0)
    lock.write(f"{os.getpid()}\n")
    lock.flush()
    log(f"run-loop started (pid {os.getpid()}) for {cfg.root}")
    ready = os.environ.pop(READY_FD, "")  # tenkm.control.spawn waits on it
    if ready.isdigit():
        try:
            os.write(int(ready), b"1")
        except OSError:
            pass
        finally:
            os.close(int(ready))
    try:
        while not state["stop"]:
            rc = run_pass(cfg)
            if rc:
                log(f"dispatch failed: {rc}")
            if not state["stop"] and select.select([wake_r], [], [], interval())[0]:
                os.read(wake_r, 512)  # a signal's wake-up bytes; the loop checks the flag
    finally:
        log("run-loop stopped")
    return 0
