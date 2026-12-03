"""tenkm.create: a new loop root from the 10km checkout it runs from.

    10km create <dir> [--agent NAME] [--branch NAME]

It clones the checkout into <dir>/central/loop, on a branch of the loop's own
(default: <dir>'s name), the curated branch for the loop, so `main` keeps
following the source and updates can be merged from it. In the clone, `local` is
the checkout and `origin` the checkout's origin, both fetched from and never
pushed to. It writes the loop's files:

- central/loop/loop.env, the loop's own settings, from the template (no gates),
  committed on the loop's branch;
- .10km/config.json, the operator's settings: AGENT_PATH (the loop's bin, the
  Python running 10km if python3 on PATH is another, then the PATH create ran
  with), and a preset's agent commands if --agent names one;
- host.env, for the operator's shell only: `. ./host.env` sets LOOP_ROOT and puts
  the loop's bin and the Python running 10km on PATH. 10km never reads it.

Then it runs init: `10km status` works at once, and kickoff comes next.
"""
import os
import shlex
import shutil
import subprocess
import sys

from . import config, configcmd, init, msm, presets
from .config import CODE_ROOT
from .locks import lock

STATE_SETTINGS = ("MSM_DB", "MSM_LOG", "USAGE_LOG")


class CreateError(Exception):
    pass


def _git(cwd, *args, check=True):
    p = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True)
    if check and p.returncode:
        raise CreateError(f"git {' '.join(args)}: {p.stderr.strip()}")
    return p.stdout.strip() if p.returncode == 0 else None


def _same(a, b):
    return os.path.realpath(a) == os.path.realpath(b)


def python_dir(executable=None, path=None):
    """The directory of the Python running 10km, if `python3` there is that Python
    and `python3` on path (default: PATH) isn't; else None."""
    executable = executable or sys.executable
    directory = os.path.dirname(executable)
    here = os.path.join(directory, "python3")
    if not (os.access(here, os.X_OK) and _same(here, executable)):
        return None
    found = shutil.which("python3", path=path)
    return None if found and _same(found, executable) else directory


def host_env_text(dest, python=None):
    """host.env for the loop in dest: the operator's shell setup, nothing else.
    python: a directory to put on PATH, after the loop's bin (python_dir())."""
    lines = [f"# Your shell's setup for the loop in {dest}: `. ./host.env` sets LOOP_ROOT",
             "# and puts the loop's 10km and msm, and the Python that runs them, on PATH.",
             "# 10km never reads this file. Settings: `10km config list`; the operator's",
             "# with `10km config set`, the loop's gates in central/loop/loop.env.",
             'LOOP_ROOT="${LOOP_ROOT-$(cd "$(dirname "${BASH_SOURCE[0]:-${(%):-%x}}")" && pwd)}"']
    if python:
        lines += [f"__tenkm_python={shlex.quote(python)}",
                  'case "$(command -v python3)" in',
                  '  "$__tenkm_python/python3") ;;',
                  '  *) PATH="$__tenkm_python:$PATH" ;;',
                  "esac",
                  "unset __tenkm_python"]
    lines += ['case ":$PATH:" in',
              '  *":$LOOP_ROOT/central/loop/bin:"*) ;;',
              '  *) PATH="$LOOP_ROOT/central/loop/bin:$PATH" ;;',
              "esac",
              "export LOOP_ROOT PATH",
              ""]
    return "\n".join(lines)


def write_loop_env(loop, out=print):
    """Write the loop's loop.env from the template, and commit it on the loop's
    branch, unless it is the template already."""
    path = os.path.join(loop, config.LOOP_ENV)
    with open(config.LOOP_TEMPLATE, encoding="utf-8") as f:
        text = f.read()
    try:
        with open(path, encoding="utf-8") as f:
            if f.read() == text:
                return
    except FileNotFoundError:
        pass
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    who = [] if _git(loop, "config", "user.email", check=False) else [
        "-c", "user.name=10km", "-c", "user.email=10km@localhost"]
    _git(loop, "add", config.LOOP_ENV)
    _git(loop, *who, "commit", "-q", "--no-verify", "-m", "loop.env: the loop's own settings")


def agent_path(loop_bin, path=None, python=None):
    """The AGENT_PATH create writes (R341) and `doctor --fix` sets (R391): loop_bin
    (the loop's central/loop/bin, so agents find its msm, 10km and gate), then
    python (python_dir()), then path (default: this PATH) without loop_bin."""
    path = os.environ.get("PATH", "") if path is None else path
    rest = [p for p in path.split(os.pathsep) if p != loop_bin] if path else []
    return os.pathsep.join([loop_bin] + ([python] if python else []) + rest)


def operator_settings(loop_bin, agent=None, path=None, python=None):
    """What create puts in config.json: AGENT_PATH (agent_path()) and a preset's
    agent commands."""
    stored = {"AGENT_PATH": agent_path(loop_bin, path, python)}
    if agent:
        stored.update(presets.settings(agent))
    return stored


def write_config(cfg, settings, out=print):
    """Add settings to config.json; those it holds already stay as they are."""
    with lock(cfg, "config"):
        stored = configcmd._read(cfg)
        kept = sorted(k for k in settings if k in stored)
        for k, v in settings.items():
            stored.setdefault(k, v)
        configcmd._write(cfg, stored)
    if kept:
        out(f"{cfg.store_path}: kept its {', '.join(kept)}")


def run(dest, agent=None, branch=None, source=CODE_ROOT, out=print):
    """Create the loop root at dest. Returns its central loop path."""
    dest = os.path.abspath(dest)
    loop = os.path.join(dest, "central", "loop")
    if agent and agent not in presets.PRESETS:
        raise CreateError(f"no preset {agent!r}; presets: {', '.join(presets.PRESETS)}")
    if os.path.lexists(loop):
        raise CreateError(f"{loop} already exists")
    top = _git(source, "rev-parse", "--show-toplevel", check=False)
    if not top or not _same(top, source):
        raise CreateError(f"{source} is not a git checkout: 10km create clones it")
    branch = branch or os.path.basename(dest)
    if branch == "main" or _git(source, "check-ref-format", "--branch", branch,
                                check=False) is None:
        raise CreateError(f"{branch!r} can't be the loop's branch: give --branch NAME "
                          "(not main, which follows the source)")
    if _git(source, "status", "--porcelain"):
        out(f"warning: {source} has uncommitted changes; only committed work is cloned")
    origin = _git(source, "remote", "get-url", "origin", check=False)
    if _git(source, "rev-parse", "--is-shallow-repository") == "true":
        out(f"warning: {source} is shallow: updates must come from origin, after "
            "`git fetch --unshallow origin` in the loop repo")

    os.makedirs(os.path.dirname(loop), exist_ok=True)
    _git(dest, "clone", "-q", "--origin", "local", source, loop)
    _git(loop, "remote", "set-url", "--push", "local", "no-push")
    if origin:
        _git(loop, "remote", "add", "origin", origin)
        _git(loop, "remote", "set-url", "--push", "origin", "no-push")
    _git(loop, "switch", "-q", "-c", branch)

    write_loop_env(loop, out)

    host = os.path.join(dest, "host.env")
    if os.path.exists(host):
        out(f"{host} exists: left as it is")
    else:
        with open(host, "w", encoding="utf-8") as f:
            f.write(host_env_text(dest, python_dir()))
    for name in STATE_SETTINGS:  # another loop's database must not be initialised
        os.environ.pop(name, None)
    cfg = config.load(dest)
    try:
        write_config(cfg, operator_settings(os.path.join(loop, "bin"), agent,
                                            python=python_dir()), out)
    except configcmd.ConfigError as e:
        raise CreateError(str(e)) from None
    try:
        init.run(cfg)
    except msm.MSMError as e:  # e.g. an earlier loop's state left in <dest>/.10km
        raise CreateError(e.message) from None

    out(f"Created the loop in {dest}, branch {branch} of {loop}")
    out(f"  local:  {source} (fetch only)"
        + (f"\n  origin: {origin} (fetch only)" if origin else ""))
    if not agent:
        out("  no agent commands yet: set them with `10km config set LOOP_AGENT <command>` "
            "and `10km config set OPERATOR_AGENT <command>`")
    out(f"Next:\n  . {host}\n  10km kickoff")
    return loop


def main(argv):
    args, opts, i = [], {}, 0
    while i < len(argv):
        if argv[i] in ("--agent", "--branch") and i + 1 < len(argv):
            opts[argv[i][2:]] = argv[i + 1]
            i += 2
        elif argv[i].startswith("-"):
            args = []
            break
        else:
            args.append(argv[i])
            i += 1
    if len(args) != 1:
        print("usage: 10km create <dir> [--agent NAME] [--branch NAME]", file=sys.stderr)
        return 1
    try:
        run(args[0], **opts)
    except CreateError as e:
        print(f"10km create: {e}", file=sys.stderr)
        return 1
    return 0
