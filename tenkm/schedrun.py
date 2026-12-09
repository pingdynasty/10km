"""tenkm.schedrun: run a schedule's script in its session (R419).

    python3 -m tenkm.schedrun <log> <timeout> <command>

The Dispatcher launches this as a process group, with the session's environment
(LOOP_SESSION, MSM_DB, ... as any agent's), in the session's scratch directory, its
output appended to <log> (the session's agent.log). It runs <command> with `sh -c`,
its output going to the same log, then puts the log's tail on the session as its
report, and marks the session done when the command exits 0, else expired. A
<timeout> above 0 (seconds; empty or 0 for none) stops the command when it has run
that long: the session is expired with the tail as its report, then the whole
process group, this process included, is ended. When the Dispatcher stops the run
first (its time-out, `10km pause --now`), it expires the session itself.

Standard library only.
"""
import os
import signal
import subprocess
import sys

from . import msm

REPORT_MAX = 4096  # bytes of the output's end kept as the report


def tail(path, limit=REPORT_MAX):
    """The last `limit` bytes of the file at path, as text, after `...` when cut;
    empty when it can't be read."""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - limit))
            data = f.read(limit)
    except OSError:
        return ""
    text = data.decode("utf-8", "replace")
    return "...\n" + text if size > limit else text


def finish(name, status, report, reason=None):
    """Record the run's report and status; False if the session no longer takes it
    (the Dispatcher expired it meanwhile)."""
    try:
        with msm.transaction() as m:
            m.check_caller()
            m.update_row("session", name, {"report": report})
            m.session_status(name, status, reason=reason)
        return True
    except msm.MSMError as e:
        print(f"schedrun: {name}: not recorded: {e.message}", file=sys.stderr, flush=True)
        return False


def main(argv):
    if len(argv) != 3:
        print("usage: python3 -m tenkm.schedrun <log> <timeout> <command>", file=sys.stderr)
        return 2
    log, timeout, command = argv
    name = os.environ.get("LOOP_SESSION", "")
    seconds = int(timeout) if timeout.isdigit() and int(timeout) > 0 else None
    with open(log, "ab") as out:
        child = subprocess.Popen(["sh", "-c", command], stdin=subprocess.DEVNULL,
                                 stdout=out, stderr=out)
    try:
        code = child.wait(timeout=seconds)
    except subprocess.TimeoutExpired:
        with open(log, "a", encoding="utf-8") as out:
            out.write(f"\n--- 10km: stopped after its time-out of {seconds} seconds ---\n")
        finish(name, "expired", tail(log), f"timed out after {seconds} seconds")
        group = os.getpgrp()
        if group == os.getpid() and group > 1:  # our own group, from the launch
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            os.killpg(group, signal.SIGTERM)
            try:
                child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
            signal.signal(signal.SIGTERM, signal.SIG_DFL)
            child.kill()
            os.killpg(group, signal.SIGKILL)  # what is left, this process included
        child.kill()
        return 124
    report = tail(log) or f"(no output; exit status {code})"  # never empty (R325)
    if code == 0:
        finish(name, "done", report)
    else:
        finish(name, "expired", report, f"exit status {code}")
    return code if 0 <= code < 256 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
