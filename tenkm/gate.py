"""tenkm.gate: run the configured gates for a session.

    gate worker        WORKER_GATES (Workers, before done)
    gate validation    VALIDATION_GATES (the Curator, Step 7)

The gates are the loop's own settings, from loop.env, read from this environment
only: the agent's, built at its launch (R384). Each gate is one line of its
tier's variable: `command`, or `repo: command` to run it in another repo's
worktree (default: the first project repo). A tier's variable unset (loop.env
doesn't set it, or couldn't be sourced at the agent's launch) fails closed:
exit 2, running nothing; set but empty, the tier has no gates and passes. Gates
run in the calling session's worktree (LOOP_SESSION), in its agent's environment,
with SCRATCH_DIR set to the session's scratch directory, with the bash on this
process's PATH (the agent's), else /bin/bash.

A loop may keep a cache for its Curator's gates (R402): CURATOR_CACHE, a directory
(relative to the loop root unless absolute), and CURATOR_CACHE_VAR, the variable
the gates read it from, both in loop.env. A Curator's gates get that variable set
to the directory, created if need be; every other session's gates run with it
unset, even when their agent's environment sets it (gate_env). Runs that pass the
cache take turns: each holds <cache>.lock while it runs (gate_argv).

- A gate already passed on the same tree is skipped.
- A gate runs detached, so a tool-call time limit can't kill it; `gate` waits up
  to GATE_WAIT seconds, and rerunning it waits on the same run.
- Every run's log is kept as evidence and never overwritten.
- Every finished run adds a line to <evidence>/gates.jsonl: its session, repo,
  command, start and end, seconds and exit status, for the Auditor (R362). It is
  written by the call that sees the run finish, so a run nobody waits on again
  isn't timed; a killed run (status 128 or more) has no duration.

A pass is only cached for committed work: with uncommitted changes the gate runs
but its result isn't reused.

Exit status: 0 all passed, 1 a gate failed, 2 refused, 3 still running (rerun to wait).
"""
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import time

from . import config, gitutil, msm, sessions
from .launchers import process
from .locks import lock

EXIT_FAILED, EXIT_REFUSED, EXIT_RUNNING = 1, 2, 3
TIERS = {"worker": "WORKER_GATES", "validation": "VALIDATION_GATES"}
GATE_WAIT = 540  # seconds, when the environment doesn't set GATE_WAIT
POLL_FIRST, POLL_MAX = 0.05, 1.0  # seconds between checks on a run, backing off
STATUS_GRACE = 2.0  # seconds a finished run's status file may take to appear
VAR_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def recording(command, rc_path, close_fd=None):
    """A bash script running command in a subshell, so its own exit or set -e can't
    skip recording its exit status in rc_path; it exits with that status. close_fd:
    a descriptor the script holds (a lock) and the command doesn't get."""
    close = f" {close_fd}>&-" if close_fd is not None else ""
    return (f'(\n{command}\n){close}\nrc=$?\n'
            f'echo "$rc" > "{rc_path}.tmp" && mv "{rc_path}.tmp" "{rc_path}"\nexit "$rc"\n')


LOCK_FD = 9  # the Curator cache's lock, in a gate run's bash (not in its command)
# Run as `python -c LOCKER lock bash script`: take the lock (waiting for it), keep it
# on LOCK_FD and become bash, which holds it until the run has recorded its status.
LOCKER = (f"import fcntl, os, sys\n"
          f"fd = os.open(sys.argv[1], os.O_CREAT | os.O_RDWR, 0o600)\n"
          f"fcntl.flock(fd, fcntl.LOCK_EX)\n"
          f"if fd != {LOCK_FD}:\n    os.dup2(fd, {LOCK_FD})\n    os.close(fd)\n"
          f"os.execv(sys.argv[2], [sys.argv[2], '-c', sys.argv[3]])\n")


def gate_argv(command, rc_path, cache=None):
    """The argv of a gate run: bash running recording(command), from 10km's PATH (the
    environment's, AGENT_PATH, may lack it). With the Curator cache, the run holds
    <cache>.lock first, so runs that share the cache take turns (R402)."""
    if cache is None:
        return [config.bash(), "-c", recording(command, rc_path)]
    return [sys.executable, "-I", "-c", LOCKER, cache.rstrip(os.sep) + ".lock",
            config.bash(), recording(command, rc_path, LOCK_FD)]


def gates(cfg, tier, env=None):
    """A tier's gates, as (repo, command), from env (default os.environ); None if env
    doesn't set the tier's variable."""
    env = os.environ if env is None else env
    text = env.get(TIERS[tier])
    if text is None:
        return None
    projects = cfg.projects()
    default = projects[0] if projects else "loop"
    out = []
    for line in (line.strip() for line in text.splitlines()):
        if not line:
            continue
        repo, sep, command = line.partition(": ")
        if sep and repo in cfg.repos():
            out.append((repo, command))
        else:
            out.append((default, line))
    return out


def _evidence(cfg, *sub):
    """<state dir>/evidence, or a dir in it."""
    path = os.path.join(cfg.state_dir, "evidence", *sub)
    os.makedirs(path, exist_ok=True)
    return path


def _load(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _save(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, path)


def _new_log(evidence, name):
    """A log path that doesn't exist yet: evidence is never overwritten."""
    n = 0
    while True:
        path = os.path.join(evidence, f"{name}{'-' + str(n) if n else ''}.log")
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(fd)
            return path
        except FileExistsError:
            n += 1


class GateEnvError(Exception):
    """The gate's environment can't be built (the cache directory can't be made)."""


def cache_var(env=None):
    """CURATOR_CACHE_VAR from env (default os.environ): a variable name, or None when
    it is unset, empty, or not a name a gate could be given (a session's variable,
    PATH or the cache's own settings, which the cache must not replace); a bad name is
    reported on stderr."""
    env = os.environ if env is None else env
    var = env.get("CURATOR_CACHE_VAR", "").strip()
    if not var:
        return None
    if not VAR_NAME.fullmatch(var) or var in config.SESSION_VARS or var in (
            "PATH", "CURATOR_CACHE", "CURATOR_CACHE_VAR"):
        print(f"gate: CURATOR_CACHE_VAR {var!r} isn't a variable a gate can be given; "
              "the gates run without the Curator cache", file=sys.stderr)
        return None
    return var


def gate_env(cfg, session, scratch, env=None):
    """The environment a gate runs in (R402): env (default os.environ, the agent's)
    with SCRATCH_DIR, and the Curator cache: for a Curator session, the variable
    CURATOR_CACHE_VAR names set to CURATOR_CACHE (under the loop root unless
    absolute; created here); for every other session, or with CURATOR_CACHE empty,
    that variable removed. GateEnvError when the cache directory can't be made."""
    return _gate_env(cfg, session, scratch, env)[0]


def _gate_env(cfg, session, scratch, env=None):
    """(gate_env's environment, the Curator cache it passes or None)."""
    env = dict(os.environ if env is None else env)
    var = cache_var(env)
    cache = env.get("CURATOR_CACHE", "")
    env["SCRATCH_DIR"] = scratch
    if var is None:
        return env, None
    env.pop(var, None)
    if session.get("role") != "curator" or not cache:
        return env, None
    cache = os.path.join(cfg.root, cache)  # an absolute cache stays as it is
    try:
        os.makedirs(cache, exist_ok=True)
    except OSError as e:
        raise GateEnvError(f"the Curator cache {cache} can't be made: {e}") from None
    env[var] = cache
    return env, cache


def run_gate(cfg, session, repo, command, wait):
    """Run one gate in <session working_directory>/<repo>, in this environment.
    Returns (status, log): status 'passed', 'skipped', 'failed', 'running'."""
    cwd = os.path.join(session["working_directory"], repo)
    cacheable = not gitutil.git(cwd, "status", "--porcelain")
    tree = gitutil.git(cwd, "rev-parse", "HEAD^{tree}")
    key = f"{hashlib.sha1(command.encode()).hexdigest()[:12]}-{tree[:12]}"
    if not cacheable:
        key += f"-dirty-{session['name']}"
    evidence = _evidence(cfg)
    passed_path = os.path.join(evidence, "passed.json")
    running_path = os.path.join(evidence, f"running-{key}.json")
    child = None  # the run, if this call started it
    with lock(cfg, "gate"):
        passed = _load(passed_path, {})
        if cacheable and key in passed:
            return "skipped", passed[key]
        run = _load(running_path, None)
        if run is None or os.path.exists(run["rc"]) and _rc(run) != 0:
            log = _new_log(evidence, f"{session['name']}-{repo}-{key}")
            rc_path = log[:-4] + ".rc"
            scratch = sessions.scratch_dir(session["working_directory"])
            os.makedirs(scratch, exist_ok=True)
            with open(log, "ab") as f:
                f.write(f"$ {command}\n# repo {repo}, tree {tree}\n".encode())
                f.flush()
                t0 = time.time()  # before it starts: a quick run's status may be written at once
                try:
                    env, cache = _gate_env(cfg, session, scratch)
                    child = subprocess.Popen(gate_argv(command, rc_path, cache),
                                             cwd=cwd, stdout=f, stderr=f,
                                             stdin=subprocess.DEVNULL, start_new_session=True,
                                             env=env)
                except (OSError, GateEnvError) as e:  # it never ran: a failed gate, retried next call
                    f.write(f"gate did not start: {e}\n".encode())
                    return "failed", log
            run = {"log": log, "rc": rc_path, "command": command, "repo": repo,
                   "pgid": child.pid, "started": process._ps(child.pid, "lstart"),
                   "t0": t0, "session": session["name"]}
            _save(running_path, run)
    if not _wait(run, child, wait):
        return "running", run["log"]
    with lock(cfg, "gate"):
        try:
            os.remove(running_path)  # a failed run is retried on the next call
            _time_run(evidence, run)  # once: by the call that clears it
        except FileNotFoundError:
            pass
        if _rc(run) != 0:
            return "failed", run["log"]
        if cacheable:
            passed = _load(passed_path, {})
            passed[key] = run["log"]
            _save(passed_path, passed)
        return "passed", run["log"]


def _time_run(evidence, run):
    """R362: one line in <evidence>/gates.jsonl for a finished run. Its end is when
    its status was recorded. Never raises: timings must not fail a gate."""
    try:
        t0 = run.get("t0")
        t1 = os.path.getmtime(run["rc"])
        rc = _rc(run)
        killed = rc >= 128  # its end is when a later call noticed, not when it stopped
        line = {"session": run.get("session"), "repo": run.get("repo"),
                "command": run.get("command"), "rc": rc, "killed": killed,
                "started_at": _iso(t0) if t0 else None,
                "ended_at": None if killed else _iso(t1),
                "secs": max(0.0, round(t1 - t0, 1)) if t0 and not killed else None,  # mtime granularity
                "log": run.get("log")}
        with open(os.path.join(evidence, "gates.jsonl"), "a") as f:
            f.write(json.dumps(line) + "\n")
    except (OSError, TypeError, ValueError):
        pass


def _iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def stop_runs(cfg):
    """R336: stop the gate runs still running, in every evidence dir. Returns how
    many it stopped. A run recorded without its start time is left alone: its
    process group id may have been reused."""
    stopped = 0
    pattern = os.path.join(cfg.state_dir, "evidence", "**", "running-*.json")
    for path in glob.glob(pattern, recursive=True):
        run = _load(path, None)
        if not isinstance(run, dict) or not run.get("started") or os.path.exists(run["rc"]):
            continue
        handle = f"process:{run['pgid']}:{run['started']}"
        if process.alive(cfg, handle) and process.stop(cfg, handle):
            stopped += 1
    return stopped


def _record(run, rc):
    """Record rc as the run's status, unless the run recorded its own."""
    if not os.path.exists(run["rc"]):
        with open(run["rc"] + ".new", "w") as f:
            f.write(f"{rc}\n")
        os.replace(run["rc"] + ".new", run["rc"])


def _appears(path, grace):
    """True if path exists now or within grace seconds."""
    deadline = time.monotonic() + grace
    while not os.path.exists(path):
        if time.monotonic() >= deadline:
            return False
        time.sleep(POLL_FIRST)
    return True


def _wait(run, child, wait):
    """Wait up to wait seconds for the run to record its status; True once it has.
    If this call started the run, child is its process: it is waited on, and its
    exit code is the status (the wrapper exits with it). A run started by an
    earlier call is polled with back-off; once none of its processes are left, its
    status file should appear within STATUS_GRACE, else it was killed: record 137."""
    deadline = time.monotonic() + wait
    interval = POLL_FIRST
    while not os.path.exists(run["rc"]):
        if child is not None and child.poll() is not None:
            code = child.returncode
            _record(run, code if code >= 0 else 128 - code)
            return True
        if child is None and not process._group_exists(run["pgid"]) \
                and not _appears(run["rc"], STATUS_GRACE):
            _record(run, 137)  # killed before it could record its status
            return True
        left = deadline - time.monotonic()
        if left <= 0:
            return False
        step = min(interval, left)
        if child is not None and child.poll() is None:
            try:
                child.wait(step)
            except subprocess.TimeoutExpired:
                pass
        else:
            time.sleep(step)
        interval = min(interval * 2, POLL_MAX)
    return True


def _rc(run):
    try:
        with open(run["rc"]) as f:
            return int(f.read().strip() or 1)
    except (OSError, ValueError):
        return 1


def tail(path, n=40):
    """The last n lines of a log, or "" if it can't be read."""
    try:
        with open(path, errors="replace") as f:
            return "".join(f.readlines()[-n:])
    except OSError:
        return ""


def wait_seconds(env=None):
    """GATE_WAIT from env (default os.environ), else GATE_WAIT's default."""
    value = (os.environ if env is None else env).get("GATE_WAIT", "")
    try:
        return int(value) if value.strip() else GATE_WAIT
    except ValueError:
        return GATE_WAIT


def main(argv):
    if len(argv) != 1 or argv[0] not in TIERS:
        print("usage: gate worker|validation", file=sys.stderr)
        return EXIT_REFUSED
    cfg = config.load()
    name = os.environ.get("LOOP_SESSION", "")
    with msm.transaction(cfg.db) as m:
        session = m.one("SELECT * FROM sessions WHERE name = ?", name) if name else None
    if session is None or session["status"] != "active":
        print(f"LOOP_SESSION {name or '(unset)'} is not an active session; stop.", file=sys.stderr)
        return EXIT_REFUSED
    if gates(cfg, argv[0]) is None:  # fail closed: the gates are unknown (R392)
        print(f"gates not run: {TIERS[argv[0]]} is not set in this environment: loop.env "
              "sets no gates for this tier, or couldn't be sourced when this agent was "
              f"launched. Set {TIERS[argv[0]]} in {config.loop_env_path(cfg.root)} (empty for "
              "none); it applies to agents launched after it is merged.", file=sys.stderr)
        return EXIT_REFUSED
    return run_tier(cfg, argv[0], dict(session), wait_seconds())


def run_tier(cfg, tier, session, wait):
    """Run a tier's gates in order, stopping at the first that fails or is still
    running; print the results as JSON. Returns the exit status."""
    results, status = [], 0
    for repo, command in gates(cfg, tier) or []:
        state, log = run_gate(cfg, session, repo, command, wait)
        results.append({"repo": repo, "command": command, "result": state, "log": log})
        if state == "running":
            status = EXIT_RUNNING
            break
        if state == "failed":
            print(f"gate failed: {command} (in {repo})\n--- last lines of {log} ---\n"
                  f"{tail(log)}", file=sys.stderr)
            status = EXIT_FAILED
            break
    print(json.dumps(results, indent=1))
    return status
