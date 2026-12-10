"""tenkm.config: loop settings (docs/usage.md, "Settings").

Each setting has one home, and every 10km process reads the files itself when it
starts:

- `defaults.env`, next to this code: 10km's defaults, every 10km setting, KEY=value;
- `.10km/config.json` in the state directory: the settings the operator sets
  (`10km config set`), over the defaults.

The environment sets no setting. It says only which loop this is: LOOP_ROOT and the
state paths (MSM_DB, MSM_LOG, USAGE_LOG), and, in 10km's tests, LOOP_DEFAULTS.

`loop.env` in the central loop worktree is not read for settings: it is sourced
only when an agent is launched, to build its environment (launch_env), and holds
the loop's gates (WORKER_GATES, VALIDATION_GATES, GATE_WAIT) and Curator cache
(CURATOR_CACHE, CURATOR_CACHE_VAR), which `gate` reads
from the agent's environment. A change applies to the next process launched; an
agent keeps the environment it was launched with.

    from tenkm import config
    cfg = config.load()
    cfg.root, cfg.central, cfg.repos(), cfg.int("MAX_TASKS_PER_CYCLE", 0)
"""
import json
import os
import re
import shutil
import subprocess
import sys

CODE_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
BIN = os.path.join(CODE_ROOT, "bin")
DEFAULTS = os.path.join(CODE_ROOT, "defaults.env")
LOOP_TEMPLATE = os.path.join(CODE_ROOT, "tenkm", "loop.env.template")
LOOP_ENV = "loop.env"  # in the central loop worktree
STORE = "config.json"  # in the state directory: `10km config set`
# A file read after defaults.env, at the defaults' level: 10km's tests set it
# (tests/testenv.py) to make every agent command fail unless a test sets a fake.
TEST_DEFAULTS = "LOOP_DEFAULTS"
# Where the loop's state is, relative to the loop root: from the environment only,
# and at an agent's launch set as its session's variables.
STATE_PATHS = ("MSM_DB", "MSM_LOG", "USAGE_LOG")
# The loop's own settings: only in loop.env, so in agents' environment; `gate` reads
# them from there (the gates, and the Curator cache, R402). Not 10km settings:
# `10km config set` refuses them.
LOOP_SETTINGS = ("WORKER_GATES", "VALIDATION_GATES", "GATE_WAIT", "CURATOR_CACHE",
                 "CURATOR_CACHE_VAR")
NAME = re.compile(r"^[A-Z][A-Z0-9_]*$")
ASSIGNMENT = re.compile(r'^([A-Za-z_][A-Za-z0-9_]*)=(.*)$')
LOOP_ENV_TIMEOUT = 10  # seconds sourcing loop.env may take before it is a config error
SHELL_VARS = ("_", "SHLVL", "PWD", "OLDPWD")  # bash's own, not loop.env's
# A session's variables: what 10km sets in an agent's environment last, at its
# launch (SCRATCH_DIR: its session's scratch directory; gate sets it too, for a gate
# run); loop.env doesn't override them.
SESSION_VARS = ("LOOP_ROOT", "LOOP_SESSION", "SESSION", "MSM_DB", "MSM_LOG", "USAGE_LOG",
                "PROMPT_FILE", "FIRST_MESSAGE", "ONE_SHOT", "SCRATCH_DIR")
ROLES = ("planner", "worker", "curator")  # the Dispatcher's fixed roles
# Every other role the Dispatcher launches is a schedule's (R417): its runs take
# SCHEDULE_TIMEOUT and SCHEDULE_AGENT.
SCHEDULE = "schedule"
# What `10km config show` leaves out, and so the Dispatcher's agents don't get in
# their environment (shown_settings): commands, which may hold secrets (NOTIFY_CMD,
# LAUNCHER, and every *_AGENT setting: NOT_SHOWN_SUFFIX), and AGENT_PATH (agents
# get it as PATH).
NOT_SHOWN = ("NOTIFY_CMD", "LAUNCHER", "AGENT_PATH")
NOT_SHOWN_SUFFIX = "_AGENT"


class Config(dict):
    """Settings as a dict of strings (LOOP_ROOT and the state paths from the
    environment, then each setting at its effective value), with typed accessors and
    derived paths."""

    sources = {}       # setting name -> where its value comes from (load sets it)
    store_ignored = ()  # settings config.json holds that `set` refuses: ignored

    @property
    def root(self):
        return self.get("LOOP_ROOT") or default_root()

    @property
    def central(self):
        return os.path.join(self.root, "central")

    @property
    def state_dir(self):
        """Per-loop runtime files (locks, notices): <root>/.10km."""
        return os.path.join(self.root, ".10km")

    @property
    def db(self):
        """The state database: MSM_DB, else <root>/.10km/loop.db."""
        return self.get("MSM_DB") or os.path.join(self.state_dir, "loop.db")

    @property
    def action_log(self):
        """The action log: MSM_LOG, else actions.log next to the database."""
        return self.get("MSM_LOG") or os.path.join(os.path.dirname(os.path.abspath(self.db)),
                                                   "actions.log")

    @property
    def usage_log(self):
        """The usage log, one JSON line per agent run: USAGE_LOG, else usage.jsonl
        next to the database."""
        return self.get("USAGE_LOG") or os.path.join(os.path.dirname(os.path.abspath(self.db)),
                                                     "usage.jsonl")

    @property
    def store_path(self):
        """The operator's settings, written by `10km config set`."""
        return os.path.join(self.state_dir, STORE)

    @property
    def loop_env_path(self):
        return loop_env_path(self.root)

    def source(self, name):
        """Where a setting's value comes from: "config.json", "defaults.env", or None
        when it isn't set."""
        return self.sources.get(name) if name in self else None

    def int(self, name, default):
        value = self.get(name, "")
        try:
            return int(value) if value != "" else default
        except ValueError:
            return default

    def lines(self, name):
        """A setting holding one item per line, without blanks."""
        return [line.strip() for line in self.get(name, "").splitlines() if line.strip()]

    def projects(self):
        """Project repo names: every git repo in central/ other than the loop repo."""
        try:
            names = sorted(os.listdir(self.central))
        except OSError:
            return []
        return [n for n in names if n != "loop" and not n.startswith(".")
                and os.path.exists(os.path.join(self.central, n, ".git"))]

    @property
    def project_name(self):
        """PROJECT_NAME, else the first project repo, else the loop root's basename."""
        return (self.get("PROJECT_NAME") or (self.projects() or [None])[0]
                or os.path.basename(os.path.abspath(self.root)))

    def repos(self):
        """Every repo with a worktree per session: the loop repo, then the projects."""
        return ["loop"] + self.projects()

    def repo_path(self, repo):
        return os.path.join(self.central, repo)

    def timeout(self, role):
        """Session time-out in seconds: <ROLE>_TIMEOUT for a fixed role, SCHEDULE_TIMEOUT
        for a schedule's runs (any other role), else SESSION_TIMEOUT."""
        name = role if role in ROLES else SCHEDULE
        return self.int(f"{name.upper()}_TIMEOUT", self.int("SESSION_TIMEOUT", 3600))

    def agent_command(self, role):
        """The agent command for a role: <ROLE>_AGENT for a fixed role, SCHEDULE_AGENT
        for a schedule's runs (any other role), else LOOP_AGENT; empty if neither is set.
        The operator's agent is interactive, so OPERATOR_AGENT doesn't fall back to
        LOOP_AGENT."""
        if role == "operator":
            return self.get("OPERATOR_AGENT", "")
        name = role if role in ROLES else SCHEDULE
        return self.get(f"{name.upper()}_AGENT") or self.get("LOOP_AGENT", "")


def default_root():
    """The loop root: the parent of central/ when this code is the central loop
    worktree (run from a loop directory), else /loop."""
    parent = os.path.dirname(CODE_ROOT)
    if os.path.basename(parent) == "central":
        return os.path.dirname(parent)
    return "/loop"


def loop_env_path(root):
    return os.path.join(root, "central", "loop", LOOP_ENV)


def store_path(root):
    return os.path.join(root, ".10km", STORE)


def read_defaults(path=DEFAULTS):
    """A defaults file's settings: KEY=value lines, the value as is to the end of its
    line (a pair of surrounding double quotes removed); # comments and blank lines
    skipped. A missing file is no settings."""
    out = {}
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except FileNotFoundError:
        return out
    for line in text.splitlines():
        m = ASSIGNMENT.match(line.strip())
        if not m or line.lstrip().startswith("#"):
            continue
        value = m.group(2)
        if len(value) >= 2 and value[0] == value[-1] == '"':
            value = value[1:-1]
        out[m.group(1)] = value
    return out


def keys():
    """Every 10km setting: those defaults.env sets (`10km config set` accepts each)."""
    return set(read_defaults())


def read_store_file(root):
    """Every setting in <root>/.10km/config.json, a JSON object of setting names to
    strings (numbers are taken as their text), and an error message or None. A
    missing file is no settings; an unreadable or malformed one is no settings and
    an error."""
    path = store_path(root)
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}, None
    except (OSError, ValueError) as e:
        return {}, f"{path}: {e}"
    if not isinstance(data, dict):
        return {}, f"{path}: not a JSON object"
    out = {}
    for k, v in data.items():
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            v = str(v)
        if not NAME.match(k) or not isinstance(v, str) or "\0" in v:
            return {}, f"{path}: {k!r} is not a setting name with a string value"
        out[k] = v
    return out, None


def read_store(root, allowed=None):
    """config.json's settings `set` accepts (allowed, default keys()),
    an error or None (read_store_file), and the names it holds that `set` doesn't
    accept, which are ignored."""
    stored, error = read_store_file(root)
    allowed = keys() if allowed is None else allowed
    ignored = sorted(k for k in stored if k not in allowed)
    return {k: v for k, v in stored.items() if k in allowed}, error, ignored


def _pairs(items):
    return dict(item.split("=", 1) for item in items if "=" in item)


def bash():
    """bash on this process's PATH, else /bin/bash: for running commands in an
    environment whose PATH (AGENT_PATH) may not hold it. In a process running in an
    agent's environment (`gate`, an agent's `notify`), this PATH is the agent's."""
    return shutil.which("bash") or "/bin/bash"


def read_loop_env(path, env, settings=(), timeout=None):
    """Source loop.env with bash in env, without the names in settings (so it sets
    its own values for them). Returns (what it sets or changes, error or None). A
    missing file sets nothing; one that takes over timeout seconds (default
    LOOP_ENV_TIMEOUT) is an error."""
    timeout = LOOP_ENV_TIMEOUT if timeout is None else timeout
    if not os.path.exists(path):
        return {}, None
    clean = {k: v for k, v in env.items() if k not in settings}
    script = ('set -a; . "$1" >&2 || exit $?; set +a; printf "TENKM_LOOP_ENV_OK=1\\0"; '
              '"$2" -0')
    # bash and env from this process's PATH: env's PATH (an agent's) may lack them.
    printenv = shutil.which("env") or "/usr/bin/env"
    try:
        out = subprocess.run([bash(), "-c", script, "loop.env", path, printenv], env=clean,
                             stdin=subprocess.DEVNULL, capture_output=True, check=False,
                             timeout=timeout)
    except subprocess.TimeoutExpired:  # run() has killed its bash
        return {}, f"loop.env failed ({path}): it took over {timeout:g} s"
    except OSError as e:
        return {}, f"loop.env failed ({path}): {e}"
    items = out.stdout.decode("utf-8", "surrogateescape").split("\0")
    if out.returncode or "TENKM_LOOP_ENV_OK=1" not in items:
        error = out.stderr.decode("utf-8", "replace").strip()
        return {}, f"loop.env failed ({path}): {error or f'exit status {out.returncode}'}"
    after = _pairs(items[items.index("TENKM_LOOP_ENV_OK=1") + 1:])
    return {k: v for k, v in after.items()
            if clean.get(k) != v and k not in SHELL_VARS}, None


def load(root=None, env=None):
    """The settings: defaults.env (and LOOP_DEFAULTS), then config.json's, over them.
    From the environment (env, default os.environ) only LOOP_ROOT, the state paths
    and LOOP_DEFAULTS. Reads no loop.env; changes nothing in os.environ."""
    env = os.environ if env is None else env
    root = root or env.get("LOOP_ROOT") or default_root()
    defaults = read_defaults()
    names = set(defaults)
    if env.get(TEST_DEFAULTS):
        defaults.update(read_defaults(env[TEST_DEFAULTS]))
    stored, store_error, store_ignored = read_store(root, names)
    cfg = Config(defaults)
    cfg.update(stored)
    cfg.sources = dict(dict.fromkeys(defaults, "defaults.env"),
                       **dict.fromkeys(stored, "config.json"))
    cfg.store_ignored = store_ignored
    cfg["LOOP_ROOT"] = root
    if store_error:  # a broken file must not stop the loop; report it
        cfg["TENKM_STORE_ERROR"] = store_error
    for name in STATE_PATHS:
        if env.get(name):
            cfg[name] = os.path.join(os.path.abspath(root), env[name])
    return cfg


def loop_env(cfg, base):
    """What loop.env sets or changes when sourced in base, and an error or None."""
    return read_loop_env(loop_env_path(cfg.root), base)


def launch_env(cfg, base):
    """The environment an agent 10km launches starts from (R384, steps a-c), and an
    error or None: base (the launching command's), PATH set to AGENT_PATH if it is
    set, then loop.env sourced in it with that PATH: whatever it sets or changes (PATH
    too) overrides base, apart from the session's variables. If loop.env can't be
    sourced it adds nothing, and the error says why: the agent is launched without
    it. The loop's own settings (the gates) are dropped from base first, so they
    come only from this loop.env, or are unset and fail closed (R392)."""
    env = {k: v for k, v in base.items() if k not in LOOP_SETTINGS}
    if cfg.get("AGENT_PATH"):
        env["PATH"] = cfg["AGENT_PATH"]
    changed, error = loop_env(cfg, env)
    env.update((k, v) for k, v in changed.items() if k not in SESSION_VARS)
    return env, error


def shown(name):
    """True for a setting `10km config show` prints and agents get (NOT_SHOWN)."""
    return name not in NOT_SHOWN and not name.endswith(NOT_SHOWN_SUFFIX)


def shown_settings(cfg):
    """What `10km config show` prints and the Dispatcher's (and launch-test's) agents
    get in their environment (R384, step d): every 10km setting but NOT_SHOWN's, at its
    effective value (empty when unset), the numbers the Dispatcher reads as it
    applies them: MAX_TASKS_PER_CYCLE 0 and SESSION_TIMEOUT 3600 when unset or not a
    number, each <ROLE>_TIMEOUT (SCHEDULE_TIMEOUT too) else SESSION_TIMEOUT."""
    out = {name: cfg.get(name, "") for name in sorted(keys()) if shown(name)}
    out["MAX_TASKS_PER_CYCLE"] = str(cfg.int("MAX_TASKS_PER_CYCLE", 0))
    out["SESSION_TIMEOUT"] = str(cfg.int("SESSION_TIMEOUT", 3600))
    for role in ROLES + (SCHEDULE,):
        out[f"{role.upper()}_TIMEOUT"] = str(cfg.timeout(role))
    return out


def command(script):
    """The argv that runs one of 10km's own scripts: a Python script with the
    interpreter running this code (a host's python3 may be too old), else as is."""
    try:
        with open(script, "rb") as f:
            first = f.readline(200)
    except OSError:
        first = b""
    return [sys.executable, script] if first.startswith(b"#!") and b"python" in first \
        else [script]
