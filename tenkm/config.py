"""tenkm.config: loop settings.

Settings come from `config.env` in the central loop worktree, sourced as shell, so
it can use `${NAME-default}` to let the environment override it. Before the central
worktree exists (during init), the config.env next to this code is used. host.env
(the host's) is sourced first and wins over config.env; `.10km/config.json` (the
operator's, written by `10km config set`) wins over both; the environment wins
over all three (R338, R371).

    from tenkm import config
    cfg = config.load()
    cfg.root, cfg.central, cfg.repos(), cfg.int("MAX_TASKS_PER_CYCLE", 0)
"""
import json
import os
import re
import subprocess

CODE_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
BIN = os.path.join(CODE_ROOT, "bin")
STATE_PATHS = ("MSM_DB", "MSM_LOG", "USAGE_LOG")  # relative to the loop root
STORE = "config.json"  # in the state directory: `10km config set` (R371)
NAME = re.compile(r"^[A-Z][A-Z0-9_]*$")
DEFAULT = re.compile(r'^([A-Z][A-Z0-9_]*)="\$\{\1-', re.M)
ROLE_TIMEOUTS = ("PLANNER_TIMEOUT", "WORKER_TIMEOUT", "CURATOR_TIMEOUT", "AUDITOR_TIMEOUT")
HOST_SETTINGS = ("LOOP_AGENT", "PLANNER_AGENT", "WORKER_AGENT", "CURATOR_AGENT",
                 "AUDITOR_AGENT", "OPERATOR_AGENT", "AGENT_PATH")
# The settings load() exported from host.env: {name: [the value before, the value
# exported]}, as JSON. A child process reads it to tell them from settings its
# caller set, so it reads the files again with the same precedence (R338, R371).
EXPORTED = "LOOP_EXPORTED"
SHELL_VARS = ("_", "SHLVL", "PWD", "OLDPWD")  # bash's own, not host.env's
# Set in an agent's environment when AGENT_PATH gave it its PATH: a 10km command run
# there (a gate, say) keeps that PATH, whatever host.env does to PATH (R389).
PINNED = "TENKM_AGENT_PATH"


class Config(dict):
    """Settings as a dict of strings, with typed accessors and derived paths."""

    sources = {}  # setting name -> where its value comes from (load sets it)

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
        """The operator's settings, written by `10km config set` (R371)."""
        return os.path.join(self.state_dir, STORE)

    def source(self, name):
        """Where a setting's value comes from: "environment", "config.json",
        "host.env", "config.env", or None when it isn't set (R370)."""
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
        """Session time-out in seconds: <ROLE>_TIMEOUT, else SESSION_TIMEOUT."""
        return self.int(f"{role.upper()}_TIMEOUT", self.int("SESSION_TIMEOUT", 3600))

    def agent_command(self, role):
        """The agent command for a role: <ROLE>_AGENT, else LOOP_AGENT; empty if
        neither is set. The operator's agent is interactive, so OPERATOR_AGENT
        doesn't fall back to LOOP_AGENT."""
        if role == "operator":
            return self.get("OPERATOR_AGENT", "")
        return self.get(f"{role.upper()}_AGENT") or self.get("LOOP_AGENT", "")


def default_root():
    """The loop root: the parent of central/ when this code is the central loop
    worktree (run from a loop directory), else /loop."""
    parent = os.path.dirname(CODE_ROOT)
    if os.path.basename(parent) == "central":
        return os.path.dirname(parent)
    return "/loop"


def config_path(root):
    path = os.environ.get("LOOP_CONFIG") or os.path.join(root, "central", "loop", "config.env")
    if not os.path.exists(path):
        path = os.path.join(CODE_ROOT, "config.env")
    return path


def store_path(root):
    return os.path.join(root, ".10km", STORE)


def read_store(root):
    """The settings in <root>/.10km/config.json, a JSON object of setting names to
    strings (numbers are taken as their text), and an error message or None. A
    missing file is no settings; an unreadable or malformed one is no settings and
    an error (R373)."""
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


def settable(root):
    """R372: the settings config.json may hold: those config.env sets (this code's
    and the loop's, as `X="${X-...}"`), the per-role time-outs and BUDGET_TOTAL;
    not the state paths, nor the host's agent commands."""
    names = set(ROLE_TIMEOUTS) | {"BUDGET_TOTAL"}
    for path in (os.path.join(CODE_ROOT, "config.env"), config_path(root)):  # LOOP_CONFIG too
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                names.update(DEFAULT.findall(f.read()))
        except OSError:
            continue
    return names - set(STATE_PATHS) - set(HOST_SETTINGS)


def _exported():
    """EXPORTED's record, {} if unset or unreadable."""
    try:
        marks = json.loads(os.environ.get(EXPORTED) or "{}")
    except ValueError:
        return {}
    if not isinstance(marks, dict):
        return {}
    return {k: v for k, v in marks.items() if isinstance(v, list) and len(v) == 2}


def _caller_env():
    """os.environ as the caller set it: each setting this process (or a parent)
    exported from host.env, and still holding that value, put back as it was."""
    env = dict(os.environ)
    env.pop(EXPORTED, None)
    for k, (before, value) in _exported().items():
        if env.get(k) != value:
            continue  # changed since: the caller's
        if before is None:
            env.pop(k, None)
        else:
            env[k] = before
    return env


def _export(given, hosted, cfg):
    """Export what host.env sets, at its effective value (config.json's where it
    wins), and record it in EXPORTED; put back what an earlier load exported that
    host.env no longer sets."""
    old = _exported()
    marks = {}
    for k in hosted:
        value = cfg.get(k)
        if value is None:
            continue
        marks[k] = [given.get(k), value]
        if os.environ.get(k) != value:
            os.environ[k] = value
    for k, (before, value) in old.items():
        if k not in marks and os.environ.get(k) == value:
            if before is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = before
    if marks:
        os.environ[EXPORTED] = json.dumps(marks, sort_keys=True)
    else:
        os.environ.pop(EXPORTED, None)


def _pairs(items):
    return dict(item.split("=", 1) for item in items if "=" in item)


def agent_path(cfg, front=(), caller=None):
    """The PATH an agent gets (R386, R387): front (the loop's bin directories), then
    the loop's own .10km/bin if it exists, then AGENT_PATH from host.env, so agents
    find the same tools whatever shell started run-loop or the command. Without
    AGENT_PATH (a loop created before it), caller: the PATH 10km was started with
    (default: this process's)."""
    caller = os.environ.get("PATH", "") if caller is None else caller
    own = os.path.join(cfg.state_dir, "bin")
    parts = list(front) + ([own] if os.path.isdir(own) else [])
    return os.pathsep.join(parts + [cfg.get("AGENT_PATH") or caller])


def set_agent_path(cfg, env, front=()):
    """Give env, an agent's environment, the agent's PATH (agent_path, from env's
    PATH), and mark it pinned when AGENT_PATH set it (PINNED), else unmark it."""
    env["PATH"] = agent_path(cfg, front, env.get("PATH", ""))
    if cfg.get("AGENT_PATH"):
        env[PINNED] = "1"
    else:
        env.pop(PINNED, None)
    return env


def caller_path():
    """The PATH this command was started with, before load() exported host.env's."""
    return _caller_env().get("PATH", "")


def host_env_path(root):
    """This host's settings: <root>/host.env, outside the repos."""
    return os.path.join(root, "host.env")


def load(root=None):
    """Read host.env, then config.env, with the current environment applied, then
    .10km/config.json, and return a Config. Settings are written X="${X-default}",
    so the environment overrides both, and host.env overrides config.env.
    config.json's settings override both files but not the environment (R371).
    What host.env sets is also exported, at its effective value (config.json's
    where that wins), so agents, gates and every command they run inherit it; it is
    recorded in LOOP_EXPORTED, so a child's load() takes it for host.env's, not the
    caller's, and reads the files again: a change to config.json applies to the
    next command that loads the settings, even under a long-running run-loop. In an
    agent whose PATH AGENT_PATH set (PINNED), PATH stays as the agent got it (R389)."""
    env = _caller_env()
    if root:
        env["LOOP_ROOT"] = root
    env.setdefault("LOOP_ROOT", default_root())
    given = dict(env)  # the environment, which wins over every file
    path = config_path(env["LOOP_ROOT"])
    host = host_env_path(env["LOOP_ROOT"])
    stored, store_error = read_store(env["LOOP_ROOT"])
    allowed = settable(env["LOOP_ROOT"])
    ignored = sorted(k for k in stored if k not in allowed)
    if ignored and not store_error:  # R373: only what `set` accepts
        store_error = (f"{store_path(env['LOOP_ROOT'])}: ignored {', '.join(ignored)}: not "
                       "settings `10km config set` accepts")
    stored = {k: v for k, v in stored.items() if k in allowed and k not in given}
    hosted = {}
    host_set = set()
    if os.path.exists(path) or os.path.exists(host):
        script = ('set -a; if [ -f "$2" ]; then . "$2" >&2 || exit $?; fi; printf "TENKM_HOST_ENV=1\\0"; env -0; printf "TENKM_HOST_ENV=0\\0"; '
                  'if [ -f "$1" ]; then . "$1" >&2 || exit $?; fi; set +a; '
                  'printf "TENKM_CONFIG_OK=1\\0"; env -0')
        out = subprocess.run(["bash", "-c", script, "config", path, host],
                             env=env, capture_output=True, check=False)
        items = out.stdout.decode().split("\0")
        if out.returncode == 0 and "TENKM_CONFIG_OK=1" in items:
            hosted = _pairs(items[items.index("TENKM_HOST_ENV=1") + 1:
                                  items.index("TENKM_HOST_ENV=0")])
            host_set = {k for k, v in hosted.items()
                        if env.get(k) != v and k not in SHELL_VARS}
            env = _pairs(items[items.index("TENKM_CONFIG_OK=1") + 1:])
            if given.get(PINNED) and "PATH" in given:  # in an agent: its PATH (R389)
                host_set.discard("PATH")
                env["PATH"] = given["PATH"]
        else:
            # A broken config must not stop the loop; keep the environment and report.
            failed = "config.env" if "TENKM_HOST_ENV=0" in items else "host.env"
            env["TENKM_CONFIG_ERROR"] = (f"{failed} failed: " + out.stderr.decode().strip()
                                         ).rstrip(": ")
    if store_error:  # a broken config.json must not stop the loop either (R373)
        env["TENKM_STORE_ERROR"] = store_error
    sources = {}
    for k, v in env.items():
        if k in given and given[k] == v:
            sources[k] = "environment"
        elif k in hosted and hosted[k] == v and given.get(k) != v:
            sources[k] = "host.env"
        else:
            sources[k] = "config.env"
    env.update(stored)
    sources.update(dict.fromkeys(stored, "config.json"))
    cfg = Config(env)
    cfg.sources = sources
    cfg["LOOP_CONFIG_PATH"] = path
    cfg["LOOP_HOST_ENV_PATH"] = host
    # Exported, so msm calls in this process and its children use the same files.
    for name in STATE_PATHS:
        if cfg.get(name):
            cfg[name] = os.path.join(os.path.abspath(cfg.root), cfg[name])
            os.environ[name] = cfg[name]
    _export(given, host_set, cfg)
    return cfg
