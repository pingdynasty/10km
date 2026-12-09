"""tenkm.control: the operator's start, pause, resume and stop (R331-R336).

    10km start               start run-loop unless one runs; start or resume the loop
    10km pause [--now] [reason]
                             stop the loop; run-loop keeps running
    10km resume              resume a stopped loop
    10km stop [--now]        stop the loop and run-loop

Without --now, running agents finish their work; with it, they and their gate
runs are stopped and their sessions expired.
"""
import fcntl
import os
import select
import signal
import subprocess
import sys
import threading
from datetime import datetime, timezone

from . import dispatch, gate, gitutil, init, msm, runloop, timefmt
from . import config
from .config import BIN

START_WAIT = 60  # at most, seconds `start` waits for run-loop to say it holds its lock
STOP_WAIT = 60  # at most, seconds `stop` waits for run-loop's pass to end


def _loop(cfg):
    with msm.transaction(cfg.db) as m:
        return m.loop_get()


def never_started(loop):
    """True before the first `loop start`: msm init leaves phase curate, cycle 0."""
    return loop["phase"] == "curate" and loop["current_cycle"] == 0


never_ran = init.never_ran  # no database, action log or heartbeat


def _wait_unlocked(cfg, seconds):
    """True once run-loop's lock is free, waiting at most `seconds`: a blocking flock,
    which returns the moment run-loop exits, not a poll."""
    try:
        f = open(runloop.lock_path(cfg))
    except FileNotFoundError:
        return True
    done, result = threading.Event(), []

    def take():  # gets the lock the moment run-loop lets it go, and gives it back at once
        try:
            fcntl.flock(f, fcntl.LOCK_SH)
            fcntl.flock(f, fcntl.LOCK_UN)
            result.append(True)
        except OSError:
            result.append(False)
        finally:
            f.close()
            done.set()
    threading.Thread(target=take, daemon=True).start()
    return done.wait(seconds) and result == [True]


def spawn(cfg):
    """Start this code's run-loop detached, in this environment (the operator's:
    start() refuses in a session), with the Python running this code (it runs the
    central loop repo's own dispatch with it too), logging to
    <state dir>/run-loop.log. Returns (pid or None, log path)."""
    script = os.path.join(BIN, "run-loop")
    os.makedirs(cfg.state_dir, exist_ok=True)
    log = os.path.join(cfg.state_dir, "run-loop.log")
    ready_r, ready_w = os.pipe()
    try:
        try:
            with open(log, "ab") as f:
                subprocess.Popen(config.command(script), stdin=subprocess.DEVNULL, stdout=f,
                                 stderr=f, start_new_session=True, pass_fds=(ready_w,),
                                 env=dict(os.environ, LOOP_ROOT=cfg.root,
                                          **{runloop.READY_FD: str(ready_w)}))
        finally:
            os.close(ready_w)
        # run-loop writes a byte once it holds its lock; the pipe closes (EOF) if it
        # exits first. START_WAIT only bounds a run-loop that hangs before either.
        if select.select([ready_r], [], [], START_WAIT)[0]:
            os.read(ready_r, 1)
    finally:
        os.close(ready_r)
    return runloop.running(cfg), log


def start(cfg):
    """R331 R342. Refused in a session (R384): run-loop acts for the operator, not for
    a session."""
    refused = dispatch.refused_in_session("start")
    if refused:
        return refused
    if not os.path.exists(cfg.db):
        if not never_ran(cfg):
            print(f"{init.has_run_message(cfg)}.", file=sys.stderr)
            return 1
        try:
            init.run(cfg)
        except msm.MSMError as e:
            print(f"{e.code}: {e.message}", file=sys.stderr)
            return e.code
        except gitutil.GitError as e:  # a repo without its curated branch
            print(e, file=sys.stderr)
            return 1
        print(f"Initialised the loop: {cfg.db}")
    pid = runloop.running(cfg)
    if pid is None:
        pid, log = spawn(cfg)
        if pid is None:
            print(f"run-loop did not start: see {log}", file=sys.stderr)
            return 1
        print(f"run-loop started (pid {pid}), log {log}")
    else:
        print(f"run-loop is already running (pid {pid or '?'})")
    loop = _loop(cfg)
    if not loop["stopped"]:
        print("Loop: running")
        return 0
    if never_started(loop):
        with msm.transaction(cfg.db) as m:
            m.loop_start()
        print("Loop: started, phase plan: the first Planner runs")
        return 0
    return resume(cfg)


def offer_start(cfg, interactive, ask=input):
    """After kickoff (R296): ask whether to start the loop, if it is stopped and
    someone is there to answer; else say how."""
    if not _loop(cfg)["stopped"]:
        return 0
    if not interactive:
        print("When the loop is ready: `10km start`.")
        return 0
    try:
        answer = ask("Start the loop now? [Y/n] ").strip().lower()
    except EOFError:
        answer = "n"
    if answer in ("", "y", "yes"):
        return start(cfg)
    print("Later: `10km start`.")
    return 0


def resume(cfg):
    loop = _loop(cfg)
    if not loop["stopped"]:
        print("Loop: running")
    elif never_started(loop):
        print("The loop has never started: `10km start` starts it.", file=sys.stderr)
        return 1
    else:
        # R401: a fresh start for held roles, as of before the loop runs again, so no
        # launch failing after the resume is stamped before it; only if it resumes
        at = datetime.now(timezone.utc)
        try:
            with msm.transaction(cfg.db) as m:
                m.loop_resume()
        except msm.MSMError as e:
            print(f"{e.code}: {e.message}", file=sys.stderr)
            return e.code
        dispatch.reset_launches(cfg, at)
        print(f"Loop: resumed, phase {loop['phase']}")
    if runloop.running(cfg) is None and overdue(cfg):
        print("Nothing seems to run the Dispatcher: `10km start` runs run-loop, or run "
              "`10km dispatch` from your scheduler.", file=sys.stderr)
    return 0


def _stop_loop(cfg, reason):
    """Stop the loop; a stopped loop keeps its reason (R382)."""
    with msm.transaction(cfg.db) as m:
        loop = m.loop_get()
        if loop["stopped"]:  # nothing to change, so no caller check either
            print(f"Loop: already stopped ({loop['reason']})")
            return
        m.loop_stop(reason)
    print(f"Loop: stopped ({reason})")


def _stop_agents(cfg):
    names = dispatch.Pass(cfg).stop_agents()
    runs = gate.stop_runs(cfg)
    print(f"Stopped {len(names)} agent{'s' if len(names) != 1 else ''}"
          + (f" ({', '.join(names)})" if names else "")
          + f" and {runs} gate run{'s' if runs != 1 else ''}")


def pause(cfg, now=False, reason=None):
    _stop_loop(cfg, reason or "paused by the operator")
    if now:
        _stop_agents(cfg)
    else:
        print("Running agents finish their work; run-loop keeps running.")
    return 0


def stop(cfg, now=False):
    _stop_loop(cfg, "stopped by the operator")
    status = 0
    pid = runloop.running(cfg)
    if pid is None:
        print("run-loop: not running")
    elif not pid:
        print("run-loop is starting: run `10km stop` again", file=sys.stderr)
        status = 1
    else:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        if _wait_unlocked(cfg, STOP_WAIT):
            print(f"run-loop stopped (pid {pid})")
        else:
            print(f"run-loop (pid {pid}) is still finishing its pass", file=sys.stderr)
            status = 1
    if now:
        _stop_agents(cfg)
    else:
        print("Running agents finish their work.")
    return status


def schedule_run(cfg, name, kill=os.kill):
    """`10km schedule run <name>` (R414): make the schedule due now (`msm schedule
    due`), then wake run-loop with SIGUSR1 so the next pass comes at once. Its exit
    status."""
    try:
        with msm.transaction(cfg.db) as m:
            m.schedule_due(name)
    except msm.MSMError as e:
        print(f"{e.code}: {e.message}", file=sys.stderr)
        return e.code
    pid = runloop.running(cfg)
    if pid is not None and pid > 1:
        try:
            kill(pid, signal.SIGUSR1)
            print(f"Schedule {name} is due now; run-loop (pid {pid}) starts a pass.")
            return 0
        except (ProcessLookupError, PermissionError):
            pass
    print(f"Schedule {name} is due now; it runs at the next Dispatcher pass "
          "(run-loop is not running).")
    return 0


def overdue(cfg, now=None):
    """True if no pass was recorded, or the last one ended over three intervals
    ago (at least two minutes)."""
    beat = dispatch.last_heartbeat(cfg)
    at = timefmt.parse(beat.get("finished_at")) if beat else None
    if at is None:
        return True
    limit = max(3 * runloop.dispatch_interval(cfg), 120)
    return ((timefmt.parse(now) or timefmt.now()) - at).total_seconds() > limit


def main(cfg, command, argv):
    now = "--now" in argv
    args = [a for a in argv if a != "--now"]
    if command == "start" and not argv:
        return start(cfg)
    if command == "resume" and not argv:
        return resume(cfg)
    if command == "pause":
        return pause(cfg, now, " ".join(args) or None)
    if command == "stop" and not args:
        return stop(cfg, now)
    print(__doc__, file=sys.stderr)
    return 1
