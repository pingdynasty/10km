"""tenkm.configcmd: `10km config`, the operator's settings (R370-R373).

    10km config get KEY          the effective value and where it comes from
    10km config set KEY VALUE    set it in <root>/.10km/config.json
    10km config unset KEY        remove it from config.json
    10km config list             every setting `set` accepts, as `get` shows it

KEY is a setting's name (BUDGET_TOTAL) or its dotted lower-case form
(budget.total). config.json is outside the repos, so a change applies at once,
to the next command or Dispatcher pass, without a merge and while the loop is
stopped. The environment overrides it; it overrides host.env and config.env.
"""
import json
import os
import re
import sys
import tempfile

from . import budget, config, msm
from .config import HOST_SETTINGS, STATE_PATHS
from .locks import lock

DOTTED = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)*$")
MODE = 0o600


class ConfigError(Exception):
    """A refused key or value; exit status 1."""


def name(key):
    """The setting name of a key: BUDGET_TOTAL as is, budget.total upper-cased with
    underscores for dots."""
    if config.NAME.match(key):
        return key
    if DOTTED.match(key):
        return key.replace(".", "_").upper()
    raise ConfigError(f"{key!r} is not a setting name (BUDGET_TOTAL) or a dotted "
                      "lower-case key (budget.total)")


def settable(cfg):
    """R372: the settings `set` accepts (config.settable), sorted."""
    return sorted(config.settable(cfg.root))


def check_operator(cfg):
    """R372: only the operator changes settings: with LOOP_SESSION unset, or set to
    an operator session msm still takes changes from (R87); an agent's session is
    refused, as msm refuses agents' changes to a stopped loop (R88)."""
    name = os.environ.get("LOOP_SESSION")
    if not name:
        return
    try:
        with msm.transaction(cfg.db, caller=name) as m:
            m.check_caller()
            role = m.caller_session()["role"]
    except msm.MSMError as e:
        raise ConfigError(e.message) from None
    except Exception as e:  # no database to tell the session's role: refuse
        raise ConfigError(f"session {name}: can't check its role: {e}") from None
    if role != "operator":
        raise ConfigError(f"only the operator changes settings; session {name} is a "
                          f"{role}'s: raise an escalation to the operator instead")


def check(cfg, setting, value):
    """Refuse a setting `set` doesn't accept, or a bad value (R372)."""
    if setting in HOST_SETTINGS:
        raise ConfigError(f"{setting} is a host setting: set it in {config.host_env_path(cfg.root)}")
    if setting in STATE_PATHS:
        raise ConfigError(f"{setting} says where the loop's state is: set it in config.env, "
                          "in an operator session")
    if setting not in settable(cfg):
        raise ConfigError(f"unknown setting {setting}: `10km config list` lists those "
                          "`10km config set` accepts")
    if "\0" in value:
        raise ConfigError(f"{setting}: a value can't hold a NUL character")
    if setting == "BUDGET_TOTAL":
        try:
            budget.parse(value)
        except budget.BadBudget as e:
            raise ConfigError(str(e)) from None


def _read(cfg):
    """config.json's settings; ConfigError if it can't be read, so a write never
    replaces a file the operator must fix first (R373)."""
    stored, error = config.read_store(cfg.root)
    if error:
        raise ConfigError(f"{error}: fix or remove it first")
    return stored


def _write(cfg, stored):
    """R373: write config.json atomically (a temporary file in the same directory,
    renamed over it), mode 0600."""
    os.makedirs(cfg.state_dir, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=cfg.state_dir, prefix=".config.json.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(stored, f, indent=1, sort_keys=True)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, MODE)
        os.replace(tmp, cfg.store_path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def show(value):
    """A value as one printable line: as is, or as a JSON string if it holds
    newlines or other non-printable characters (agents can write config.env)."""
    return value if value.isprintable() else json.dumps(value)


def describe(cfg, setting):
    """`get`'s line: NAME=value (source), or NAME is not set."""
    source = cfg.source(setting)
    if source is None:
        return f"{setting} is not set"
    where = {"config.json": cfg.store_path, "host.env": cfg.get("LOOP_HOST_ENV_PATH"),
             "config.env": cfg.get("LOOP_CONFIG_PATH")}.get(source)
    return f"{setting}={show(cfg[setting])}  ({source}{': ' + where if where else ''})"


def get(cfg, setting):
    print(describe(cfg, setting))
    return 0


def set_(cfg, setting, value):
    check_operator(cfg)
    check(cfg, setting, value)
    with lock(cfg, "config"):
        stored = _read(cfg)
        stored[setting] = value
        _write(cfg, stored)
    print(f"{setting}={show(value)}  (config.json: {cfg.store_path})")
    _overridden(cfg, setting)
    return 0


def unset(cfg, setting):
    check_operator(cfg)
    with lock(cfg, "config"):
        stored = _read(cfg)
        if setting not in stored:
            print(f"{setting} is not in {cfg.store_path}")
            return 0
        del stored[setting]
        _write(cfg, stored)
    print(f"{setting} removed from {cfg.store_path}")
    _overridden(cfg, setting)
    return 0


def _overridden(cfg, setting):
    """Say so when the environment overrides what config.json says."""
    if cfg.source(setting) == "environment":
        print(f"note: the environment sets {setting}={show(cfg[setting])}, which wins over "
              "config.json", file=sys.stderr)


def list_(cfg):
    for setting in settable(cfg):
        print(describe(cfg, setting))
    return 0


USAGE = """usage: 10km config get KEY | set KEY VALUE | unset KEY | list
KEY: a setting's name (BUDGET_TOTAL) or its dotted form (budget.total)."""


def main(cfg, argv):
    verbs = {"get": 1, "set": 2, "unset": 1, "list": 0}
    if not argv or argv[0] not in verbs or len(argv) != verbs[argv[0]] + 1:
        print(USAGE, file=sys.stderr)
        return 1
    verb, args = argv[0], argv[1:]
    try:
        if verb == "list":
            return list_(cfg)
        setting = name(args[0])
        if verb == "get":
            return get(cfg, setting)
        if verb == "set":
            return set_(cfg, setting, args[1])
        return unset(cfg, setting)
    except ConfigError as e:
        print(f"10km config: {e}", file=sys.stderr)
        return 1
    except OSError as e:
        print(f"10km config: {e}", file=sys.stderr)
        return 1
