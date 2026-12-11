"""The environment every test runs in: the test config, and nothing from the caller.

Importing this module (every test module does, first) removes from os.environ
whatever could point the tests at a live loop or a real agent harness (LOOP_*,
MSM_*, TENKM_*, *_AGENT, AGENT_PATH, the session variables, and the names
defaults.env sets), and sets LOOP_DEFAULTS to tests/defaults.env, read after the
code's defaults, in which every agent command fails loudly unless the test sets its
own fake. Subprocesses the tests start inherit it.

`clean_env()` gives the same environment as a dict, for tests that build their
own. tests/run.py imports this module in each test process too.
"""
import glob
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time

TESTS = os.path.dirname(os.path.abspath(__file__))
CODE = os.path.dirname(TESTS)
BIN = os.path.join(CODE, "bin")
DEFAULTS = os.path.join(TESTS, "defaults.env")  # LOOP_DEFAULTS: failing agent commands
FAKE_AGENT = os.path.join(TESTS, "fake-agent")
AGENT_VARS = ("LOOP_AGENT", "PLANNER_AGENT", "WORKER_AGENT", "CURATOR_AGENT",
              "SCHEDULE_AGENT", "OPERATOR_AGENT")
# Real agent harnesses: no default test may run one.
HARNESSES = ("claude", "codex", "kiro-cli")
# The git identity of test commits, and of the loop repos tests create.
GIT_ID = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
          "GIT_COMMITTER_EMAIL": "t@t"}
# Keeps the host's system and global git config (hooks, for one, which slow every
# commit) out of test loops; tests of inherited config set their own.
# The auditor schedule as test loops have it: no clock time, so a pass on a real
# clock never finds it due by chance (07:00 UTC, msm init's); `msm schedule due
# auditor` (R414) still makes it due.
QUIET_AUDITOR = {"times": ["@cycles 1000000"]}


def quiet_auditor(db):
    """Give the database's auditor schedule QUIET_AUDITOR's times, as `msm schedule
    update` would, but without an action log line: a loop that never ran still looks
    so (R342)."""
    con = sqlite3.connect(db)
    try:
        with con:
            con.execute("UPDATE schedules SET times = ?, due_at = NULL WHERE name = 'auditor'",
                        (json.dumps(QUIET_AUDITOR["times"]),))
    finally:
        con.close()
HOST_GIT_OFF = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
# The random suffix of a session name.
SUFFIX = r"[a-z0-9]{8}"
# Seconds a test waits for a condition or a script before it fails: generous, so a
# loaded host (Workers gating at once) makes tests slower, not failing.
DEADLINE = 300
# A loop repo built once per run by tests/run.py, which tests copy (loop_repo()).
TEMPLATE_VAR = "TESTS_LOOP_TEMPLATE"

LEAKY = re.compile(r"^(LOOP_|MSM_|TENKM_)|^(SESSION|PROMPT_FILE|FIRST_MESSAGE|ONE_SHOT|"
                   r"SCRATCH_DIR|PYTHONPATH|USAGE_LOG|AGENT_PATH|CURATOR_CACHE|CURATOR_CACHE_VAR)$|"
                   r"_(AGENT|TIMEOUT|GATES)$")


def settings():
    """Names set in the code's defaults.env: the caller's values must not leak in."""
    with open(os.path.join(CODE, "defaults.env")) as f:
        return set(re.findall(r"^\s*(?:\[.*\]\s*\|\|\s*)?([A-Z_]+)=", f.read(), re.M))


def clean_env(env=None):
    """env (default os.environ) without anything that could point a test at another
    loop or a real agent (agents run these tests inside a live loop session), and
    with LOOP_DEFAULTS set to the tests' defaults."""
    drop = settings()
    env = os.environ if env is None else env
    clean = {k: v for k, v in env.items() if not LEAKY.search(k) and k not in drop}
    clean["LOOP_DEFAULTS"] = DEFAULTS
    return clean


def slow(test):
    """Mark a test method or class slow: `make test` (tests/run.py) leaves it out,
    `make test-all` (run.py --all) and `python3 -m unittest discover tests` run it.
    Subclasses of a slow class are slow too. A whole module is marked with
    `SLOW = True` at its top level. In a class with setUpClass, mark the class: it
    runs as one unit, which is slow if any of its tests is."""
    test.slow_test = True
    return test


# Git config for the template repo's commit, and kept in its .git/config (so in
# every copy): no automatic gc. A loop repo of many files commits more loose
# objects than gc.auto allows, and a background gc would pack and prune them while
# other tests copy the template.
NO_GC = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "gc.auto", "GIT_CONFIG_VALUE_0": "0"}


def make_template(dest):
    """Build the run's template loop repo at dest (tests/run.py does, once per run),
    with gc.auto=0 (NO_GC) and its objects packed."""
    sys.path.insert(0, CODE)
    from tenkm import init
    saved = dict(os.environ)
    try:  # create_loop_repo reads the git identity from os.environ
        os.environ.update(GIT_ID, **NO_GC)
        init.create_loop_repo(dest, source=CODE)
    finally:
        os.environ.clear()
        os.environ.update(saved)
    # Its objects in one pack, and no sample hooks: half the files, so each copy
    # (loop_repo(), in most tests' setup) takes half the time.
    for args in (["config", "gc.auto", "0"], ["repack", "-adq"], ["prune-packed", "-q"]):
        subprocess.run(["git", "-C", dest, *args], check=True, capture_output=True)
    for hook in glob.glob(os.path.join(dest, ".git", "hooks", "*.sample")):
        os.remove(hook)


def loop_repo(dest):
    """Create a loop repo at dest as init.create_loop_repo(dest) does, a copy of the
    code with one commit by GIT_ID: a copy of the run's template if tests/run.py
    made one (TEMPLATE_VAR), which is faster than a fresh repo, else a fresh repo."""
    template = os.environ.get(TEMPLATE_VAR)
    if template and os.path.isdir(os.path.join(template, ".git")):
        shutil.copytree(template, dest, symlinks=True)
    else:
        make_template(dest)


def project_repo(path, branch="main"):
    """A git repo at path with one empty commit on branch, as kickoff leaves one."""
    env = dict(os.environ, **GIT_ID, **HOST_GIT_OFF)
    for args in (["init", "-q", "-b", branch, path],
                 ["-C", path, "commit", "-q", "--allow-empty", "-m", "start"]):
        subprocess.run(["git", *args], env=env, check=True, capture_output=True)


def wait_for(predicate, timeout=DEADLINE, interval=0.1):
    """Poll predicate until it is true or timeout seconds pass; its last value."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


def release_file(case):
    """A path, outside any loop, for tests/fake-agent's wait mode (FAKE_RELEASE): the
    agent holds until the test creates it, so a test can see it running without
    racing a fixed delay (LEARNINGS.md: wait on a condition, not on time)."""
    directory = tempfile.mkdtemp()
    case.addCleanup(shutil.rmtree, directory, True)
    return os.path.join(directory, "release")


def read(path):
    """A file's text, or None if it doesn't exist."""
    try:
        with open(path) as f:
            return f.read()
    except FileNotFoundError:
        return None


def pinned_tools(case):
    """A directory, outside any loop and not on PATH, holding `pinned-tool`, which
    prints "pinned": what an AGENT_PATH finds and the caller's PATH doesn't (R384)."""
    directory = os.path.join(tempfile.mkdtemp(), "my tools")
    case.addCleanup(shutil.rmtree, os.path.dirname(directory), True)
    os.makedirs(directory)
    tool = os.path.join(directory, "pinned-tool")
    with open(tool, "w") as f:
        f.write("#!/bin/sh\necho pinned\n")
    os.chmod(tool, 0o755)
    return directory


def read_env(path):
    """The variables in a file written by `env`."""
    return dict(line.split("=", 1) for line in (read(path) or "").splitlines() if "=" in line)


def fixed_suffix(directory):
    """Env that makes session name suffixes predictable ("aaaaaaaa") in scripts: a
    sitecustomize.py in directory, put on PYTHONPATH."""
    os.makedirs(directory, exist_ok=True)
    with open(os.path.join(directory, "sitecustomize.py"), "w") as f:
        f.write("import secrets\nsecrets.choice = lambda seq: seq[0]\n")
    return {"PYTHONPATH": directory}


def is_setting(name):
    """Whether name is a 10km setting (defaults.env sets it): one that only
    config.json or a LOOP_DEFAULTS file changes, never the environment (R14)."""
    return name in settings()


def split_settings(values):
    """(the 10km settings in values, the rest): settings go in a test loop's
    config.json (write_settings), the rest (gates, FAKE_*, PATH) in the environment."""
    mine = {k: v for k, v in values.items() if is_setting(k)}
    return mine, {k: v for k, v in values.items() if k not in mine}


def write_settings(root, **values):
    """Set 10km settings in the test loop <root>'s .10km/config.json, over what it
    holds, as `10km config set` would: they stay for the rest of the test."""
    import json
    if not values:
        return
    path = os.path.join(root, ".10km", "config.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        with open(path) as f:
            stored = json.load(f)
    except FileNotFoundError:
        stored = {}
    stored.update(values)
    with open(path + ".tmp", "w") as f:
        json.dump(stored, f)
    os.replace(path + ".tmp", path)


def unset_settings(root, *names):
    """Remove settings from the test loop <root>'s config.json, as `10km config unset`."""
    import json
    path = os.path.join(root, ".10km", "config.json")
    with open(path) as f:
        stored = json.load(f)
    for name in names:
        stored.pop(name, None)
    with open(path + ".tmp", "w") as f:
        json.dump(stored, f)
    os.replace(path + ".tmp", path)


def isolate():
    """Apply clean_env() to os.environ, in place."""
    clean = clean_env()
    os.environ.clear()
    os.environ.update(clean)


isolate()


class _NoGrace:
    """A config for cleanup: 2 s for SIGTERM (a terminal host stops its agent)."""
    def int(self, key, default):
        return 2


def kill_handle(handle):
    """Stop a session's agent a test left behind, through the process launcher's
    stop: it signals the group only while it is verifiably the agent's (pid above 1,
    the same start time), so a stale or made-up handle never reaches another
    process. Not a `process:` handle: nothing."""
    from tenkm.launchers import process
    if (handle or "").startswith("process:"):
        process.stop(_NoGrace(), handle)


def running(pid):
    """Whether process pid exists and isn't a zombie, by `ps`: tests never signal a
    process to find out, not even with signal 0."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 1:
        return False
    p = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
    return p.returncode == 0 and bool(p.stdout.strip()) and not p.stdout.strip().startswith("Z")
