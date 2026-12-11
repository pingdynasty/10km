"""tenkm.doctor: `10km doctor` checks that a loop can run (schedules included), changing nothing (see
docs/usage.md, "Checking a loop"). Commands are only resolved, never run; the database
is opened read-only. `10km doctor --fix` (the operator's) first fixes what it safely
can, says what it did, then checks.

    results = doctor.checks(cfg)      # [(ok, name, detail), ...]
    done = doctor.fix(cfg)            # ["what it fixed", ...]
"""
import os
import pathlib
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys

from . import config, configcmd, create, gate, gitutil, init, launchers, msm
from .locks import lock

GIT_MIN = (2, 26)  # `10km init` reads config with --show-scope
PYTHON_MIN = (3, 9)
ROLES = ("planner", "worker", "curator", "schedule", "operator")  # schedule: SCHEDULE_AGENT
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
WARN = "warn"  # a check's status when the loop runs but should be fixed


def agent_path(cfg):
    """The PATH agents and gates get: AGENT_PATH, else PATH, as loop.env leaves it."""
    return config.launch_env(cfg, os.environ)[0].get("PATH", "")


def loop_env(cfg):
    """What loop.env sets when sourced, as at an agent's launch but with no 10km
    setting or gate taken from this environment (so loop.env's own show), and an
    error or None."""
    base = dict(os.environ)
    if cfg.get("AGENT_PATH"):
        base["PATH"] = cfg["AGENT_PATH"]
    return config.read_loop_env(cfg.loop_env_path, base,
                                config.keys() | set(config.LOOP_SETTINGS))


# In a word: a shell expansion doctor can't resolve ($(...), ${...}, `...`, $NAME).
EXPANSION = re.compile(r"\$[({A-Za-z0-9_@*#?$!-]|`")
OPERATORS = ";&|()<>\n"  # end a simple command's words


def _skip(command, i, end=None):
    """The index just past the quoted string, `\\x`, `$(...)`, `${...}` or backtick
    expansion starting at command[i]; with end, scan to the unquoted end character
    instead (the body of one of them). Raises ValueError if it is unterminated."""
    n = len(command)
    if end is None:
        c = command[i]
        if c == "\\":
            return i + 2
        if c == "'":
            j = command.find("'", i + 1)
            if j < 0:
                raise ValueError("no closing quotation")
            return j + 1
        if c == '"':
            return _skip(command, i + 1, '"')
        if c == "`":
            return _skip(command, i + 1, "`")
        return _skip(command, i + 2, ")" if command[i + 1] == "(" else "}")
    depth = 0
    while i < n:
        c = command[i]
        if c == end and depth == 0:
            return i + 1
        if c == "\\":
            i += 2
        elif command.startswith(("$(", "${"), i) or c == "`" or (end in ")}" and c in "'\""):
            i = _skip(command, i)
        elif end == ")" and c in "()":
            depth += 1 if c == "(" else -1
            i += 1
        else:
            i += 1
    raise ValueError(f"no closing {end}")


def _tokens(command):
    """command's words, as written (quotes and expansions kept), and its unquoted
    operator characters (OPERATORS), each its own token; comments left out. Raises
    ValueError if a quote or expansion is unterminated."""
    tokens, i, n = [], 0, len(command)
    while i < n:
        c = command[i]
        if c in " \t":
            i += 1
        elif c == "#":  # a comment, to the end of the line
            j = command.find("\n", i)
            i = n if j < 0 else j
        elif c in OPERATORS:
            tokens.append(c)
            i += 1
        else:
            start = i
            while i < n and command[i] not in " \t" and command[i] not in OPERATORS:
                if command[i] in "\\'\"`" or command.startswith(("$(", "${"), i):
                    i = _skip(command, i)
                else:
                    i += 1
            tokens.append(command[start:i])
    return tokens


def first_word(command):
    """The program a shell command starts with, after any NAME=value and
    redirections (and past a command of assignments only, `X=1; make`): unquoted,
    or as written if it holds a shell expansion (is_expansion); "(" if it starts
    with a subshell; None if there is none. Raises ValueError if it can't be parsed.
    A word with an expansion in single quotes counts as one too: not checked."""
    redirect = False
    for token in _tokens(command):
        if token in OPERATORS:
            if token == "(":
                return "("
            redirect = token in "<>"
            continue
        if redirect or ASSIGNMENT.match(token):
            redirect = False
            continue
        if is_expansion(token):
            return token
        return shlex.split(token)[0]
    return None


def is_expansion(word):
    """word holds a shell expansion: $(...), ${...}, backticks or $NAME."""
    return bool(EXPANSION.search(word))


def resolve(word, path, cwd=None):
    """Where bash would find word (a path, builtin or keyword), or None."""
    if "/" in word:
        full = os.path.join(cwd or os.getcwd(), word)
        return full if os.path.isfile(full) and os.access(full, os.X_OK) else None
    p = subprocess.run([config.bash(), "-c", 'command -v -- "$1"', "doctor", word],
                       env=dict(os.environ, PATH=path), capture_output=True, text=True)
    return p.stdout.strip() or None


def check_command(name, command, path, cwd=None):
    """A command's program resolves. One doctor can't know (a shell expansion, a
    subshell) is not checked, and passes."""
    try:
        word = first_word(command)
    except ValueError as e:
        return False, name, f"can't parse {command!r}: {e}"
    if word is None:
        return False, name, "no command"
    if word == "(" or is_expansion(word):
        return True, name, f"{word}: not checked (a shell expansion or subshell)"
    where = resolve(word, path, cwd)
    return bool(where), name, f"{word} ({where})" if where else f"{word}: not found"


def check_version(name, found, minimum, detail):
    """found (a tuple, or None if unknown) is at least minimum."""
    good = found is not None and found >= minimum
    return good, name, detail if good else f"{detail}; needs {'.'.join(map(str, minimum))}+"


def check_tools(cfg):
    out = [(bool(shutil.which(t)), t, shutil.which(t) or "not found") for t in ("bash", "git")]
    out.append(check_version("python", sys.version_info[:2], PYTHON_MIN,
                             f"{sys.version.split()[0]} ({sys.executable})"))
    if shutil.which("git"):
        text = subprocess.run(["git", "--version"], capture_output=True, text=True).stdout
        m = re.search(r"(\d+)\.(\d+)", text)
        out.append(check_version("git version", m and (int(m[1]), int(m[2])), GIT_MIN,
                                 text.strip()))
    return out


def check_config(cfg):
    """The settings files: defaults.env, loop.env (can't be sourced: a failure; 10km
    settings or session variables in it: a warning; a gate tier it doesn't set: a
    warning, "loop.env gates"), config.json (unreadable: a failure; settings `set`
    refuses: a warning)."""
    out = [(os.path.isdir(cfg.root), "loop root", cfg.root),
           (os.path.exists(config.DEFAULTS), "defaults.env", config.DEFAULTS)]
    path = cfg.loop_env_path
    loop_set, error = loop_env(cfg)
    ignored = sorted(k for k in loop_set if k in config.keys() or k in config.SESSION_VARS)
    unset = [k for k in gate.TIERS.values() if k not in loop_set]
    if error:
        out.append((False, "loop.env", f"{error}: agents are launched without it, and "
                    "their gates fail closed"))
    elif ignored:
        out.append((WARN, "loop.env", f"{path} sets {', '.join(ignored)}, which 10km "
                    "doesn't read: they only reach agents' environment (where 10km's "
                    "own values replace the settings `10km config show` prints and the "
                    "session's variables). Remove them in a session; `10km config set` "
                    "the settings"))
    else:
        out.append((True, "loop.env", path if os.path.exists(path) else f"{path}: none"))
    if unset and not error:
        where = path if os.path.exists(path) else f"{path} (none)"
        out.append((WARN, "loop.env gates", f"{where} doesn't set {', '.join(unset)}: "
                    "`gate` fails closed for that tier; set it, empty for no gates"))
    store, error = cfg.store_path, cfg.get("TENKM_STORE_ERROR")
    if error:
        out.append((False, "config.json", f"{error}: fix or remove it"))
    elif cfg.store_ignored:
        out.append((WARN, "config.json", f"{store} holds {', '.join(cfg.store_ignored)}, "
                    "which `10km config set` doesn't accept: ignored (`10km doctor --fix` "
                    "removes them)"))
    else:
        out.append((True, "config.json", store if os.path.exists(store) else f"{store}: none"))
    return out


def check_repo(cfg, repo):
    """The central worktree, curated branch and generated hooks of a repo."""
    path, name = cfg.repo_path(repo), f"repo {repo}"
    if not gitutil.ok(path, "rev-parse", "--is-inside-work-tree"):
        return [(False, name, f"{path}: not a git worktree")]
    return [(True, name, path), check_curated_branch(cfg, repo, f"{name} curated branch"),
            check_hooks(cfg, path, f"{name} hooks")]


def check_curated_branch(cfg, repo, name):
    """The repo's curated branch: set and a branch; a leftover old name warns."""
    path = cfg.repo_path(repo)
    old = gitutil.old_branch_keys(path)
    branch = gitutil.configured_branch(path)
    if not branch:
        if any(old.values()):  # init takes it from there
            return False, name, (f"{gitutil.BRANCH_KEY} not set, only its old name "
                                 f"{', '.join(old)}; run 10km init")
        detached = not gitutil.ok(path, "symbolic-ref", "-q", "HEAD")
        return False, name, gitutil.branch_not_set(repo, path, detached=detached)
    if not gitutil.branch_exists(cfg, repo, branch):
        return False, name, f"{branch}: no such branch"
    if old:
        unset = " && ".join(f"git -C {path} config --unset-all {k}" for k in old)
        values = ", ".join(f"{k} = {v}" for k, v in old.items())
        return WARN, name, (f"{branch}; the old name is still set ({values}), for agents on "
                            "the previous release's prompts: once the Curator has merged "
                            f"this release, remove it with `{unset}`, or `10km doctor --fix`")
    return True, name, branch


def check_hooks(cfg, path, name):
    """The hooks dir `10km init` generates is in use and has every loop hook."""
    local = gitutil.git(path, "config", "--local", "--type=path", "--get", "core.hooksPath",
                        check=False)
    if local:
        return True, name, "repo sets its own core.hooksPath; loop hooks not installed"
    gen = init.session_hooks_path(path)
    if gen is None:
        return False, name, "not set up; run 10km init"
    wanted = init._executables(os.path.join(cfg.repo_path("loop"), "hooks"))
    missing = sorted(wanted - init._executables(gen))
    return not missing, name, f"missing {', '.join(missing)}; run 10km init" if missing else gen


def check_repos(cfg):
    if not os.path.isdir(cfg.central):
        return [(False, "repos", f"{cfg.central}: missing")]
    return [c for repo in cfg.repos() for c in check_repo(cfg, repo)]


def check_database(cfg):
    """Its integrity, schema version and loop record, read-only."""
    path = cfg.db
    if not os.path.exists(path):
        if not init.never_ran(cfg):
            return [(False, "database", f"{path}: missing, but this loop has run before: "
                                        "check MSM_DB")]
        return [(False, "database", f"{path}: missing; run 10km init")]
    try:
        uri = pathlib.Path(os.path.abspath(path)).as_uri() + "?mode=ro"
        db = sqlite3.connect(uri, uri=True, timeout=10)
        try:
            integrity = db.execute("PRAGMA quick_check").fetchone()[0]
            version = db.execute("PRAGMA user_version").fetchone()[0]
            row = db.execute("SELECT current_cycle, phase, stopped FROM loop").fetchone()
        finally:
            db.close()
    except sqlite3.Error as e:
        return [(False, "database", f"{path}: {e}")]
    if integrity != "ok":
        return [(False, "database", f"{path}: {integrity}")]
    if row is None:
        return [(False, "database", f"{path}: no loop record; run 10km init")]
    if version > msm.SCHEMA_VERSION:
        return [(False, "database", f"{path}: schema {version} is newer than this code")]
    if version < msm.SCHEMA_VERSION:  # H9, R359
        return [(False, "database", f"{path}: {msm.older_version_message(version)}")]
    state = "stopped" if row[2] else "running"
    return [(True, "database", f"{path} (cycle {row[0]}, {row[1]}, {state})")]


def check_launcher(cfg):
    name = cfg.get("LAUNCHER") or "process"
    try:
        module = launchers.get(cfg)
    except Exception as e:  # any import failure is the finding
        return [(False, "launcher", f"{name}: {e}")]
    missing = [f for f in ("launch", "alive", "stop") if not callable(getattr(module, f, None))]
    return [(not missing, "launcher", f"{name}: no {', '.join(missing)}" if missing else name)]


def check_agent_path(cfg):
    """AGENT_PATH is set, and agents find the loop's own msm and 10km on their PATH."""
    if not cfg.get("AGENT_PATH"):
        return [(WARN, "agent PATH", "AGENT_PATH not set: agents get the PATH of the shell "
                 "that started run-loop or the command, and may not find their tools or the "
                 "loop's msm and 10km. `10km doctor --fix` sets it (the loop's bin, then "
                 "this PATH), or `10km config set AGENT_PATH <path>`")]
    path, loop_bin = agent_path(cfg), os.path.join(cfg.repo_path("loop"), "bin")
    wrong = []
    for tool in ("msm", "10km"):
        where = resolve(tool, path)
        if not where or os.path.realpath(where) != os.path.realpath(os.path.join(loop_bin, tool)):
            wrong.append(f"{tool} is {where or 'not found'}")
    if wrong:
        return [(WARN, "agent PATH", f"{'; '.join(wrong)} on agents' PATH, not the loop's "
                 f"own in {loop_bin}: put it first in AGENT_PATH (`10km config set "
                 f"AGENT_PATH <path>`); AGENT_PATH={cfg['AGENT_PATH']}")]
    return [(True, "agent PATH", cfg["AGENT_PATH"])]


def check_agents(cfg):
    path = agent_path(cfg)
    return [check_command(f"{role} agent", cfg.agent_command(role), path) for role in ROLES]


def check_gates(cfg):
    """Each gate loop.env sets resolves, on the PATH agents get."""
    path, loop_set = agent_path(cfg), loop_env(cfg)[0]
    return [check_command(f"{tier} gate {i}", command, path, cfg.repo_path(repo))
            for tier in gate.TIERS
            for i, (repo, command) in enumerate(gate.gates(cfg, tier, loop_set) or [], 1)]


def check_schedules(cfg):
    """Each enabled schedule's prompt file is in the central loop worktree, and no
    disabled one has open issues assigned to it. A warning, not a failure: the run, or
    the issues, wait."""
    if not os.path.exists(cfg.db):
        return []
    try:
        uri = pathlib.Path(os.path.abspath(cfg.db)).as_uri() + "?mode=ro"
        db = sqlite3.connect(uri, uri=True, timeout=10)
        try:
            if db.execute("PRAGMA user_version").fetchone()[0] != msm.SCHEMA_VERSION:
                return []  # check_database says why
            rows = db.execute("SELECT s.name, s.prompt, s.enabled, (SELECT COUNT(*) FROM issues i "
                              "WHERE i.assignee_role = s.name AND i.status = 'open') "
                              "FROM schedules s ORDER BY s.name").fetchall()
        finally:
            db.close()
    except sqlite3.Error:
        return []
    loop = cfg.repo_path("loop")
    out = []
    for name, prompt, enabled, waiting in rows:
        label = f"schedule {name}"
        if not enabled:
            if waiting:  # R417: they wait for its next run
                out.append((WARN, label, f"disabled, with {waiting} open issue(s) assigned to it: "
                            "they wait until it runs again; enable it, or answer or reassign "
                            "them"))
            continue
        if os.path.isfile(os.path.join(loop, prompt)):
            out.append((True, label, prompt))
        else:
            out.append((WARN, label, f"{prompt} is not in {loop}: the schedule waits until a "
                        "merged session adds it"))
    return out


def checks(cfg):
    """Every check, in order, as (ok, name, detail); ok is True, False or WARN."""
    out = check_tools(cfg) + check_config(cfg)
    if not shutil.which("git"):
        return out
    for group in (check_repos, check_database, check_launcher, check_agent_path, check_agents,
                  check_gates, check_schedules):
        out += group(cfg)
    return out


def fix(cfg):
    """Fix what can be fixed safely, as the operator: a missing AGENT_PATH, as
    `10km create` writes it, from the PATH this command was started with; settings config.json holds that `set` refuses; init
    for missing hooks and branch settings, or a database the loop never had. Returns
    what it did, one line each; raises configcmd.ConfigError if refused."""
    configcmd.check_operator(cfg)
    done = []
    with lock(cfg, "config"):
        stored = None if cfg.get("TENKM_STORE_ERROR") else configcmd._read(cfg)
        if stored is not None:
            changed = dict(stored)
            if not cfg.get("AGENT_PATH"):
                changed["AGENT_PATH"] = create.agent_path(
                    os.path.join(cfg.repo_path("loop"), "bin"), python=create.python_dir())
                done.append("agent PATH: set AGENT_PATH to the loop's bin, then this PATH, "
                            f"in {cfg.store_path}")
            for name in cfg.store_ignored:
                changed.pop(name, None)
                done.append(f"config.json: removed {name}, which `10km config set` "
                            "doesn't accept")
            if changed != stored:
                configcmd._write(cfg, changed)
    if os.path.isdir(cfg.central) and shutil.which("git") \
            and os.path.exists(os.path.join(cfg.repo_path("loop"), ".git")):
        had = {r for r in cfg.repos() if gitutil.configured_branch(cfg.repo_path(r))}
        unregistered = [name for good, name, detail in check_repos(cfg)
                        if not good and "run 10km init" in detail]
        missing_db = not os.path.exists(cfg.db)
        if missing_db and not init.never_ran(cfg):
            # A new, empty database would split the loop's state: leave it to the operator.
            done.append(f"database: not created: {init.has_run_message(cfg)}")
            if unregistered:
                try:
                    init.register(cfg)
                    done.append(f"repos: registered ({', '.join(unregistered)})")
                except gitutil.BranchNotSet as e:
                    done.append(f"repos: registered, but {e}")
        elif unregistered or missing_db:
            try:
                init.run(cfg)
                done.append("repos: ran `10km init` ("
                            + ", ".join(unregistered + (["database"] if missing_db else []))
                            + ")")
            except gitutil.BranchNotSet as e:  # the rest is done; the check says how
                done.append(f"repos: ran `10km init`, but {e}")
        done += remove_old_branch_keys(cfg, had)
    return done


def remove_old_branch_keys(cfg, had):
    """Remove the old names of tenkm.curatedBranch from the repos in `had` (those
    that had it before this --fix), but only when this is the loop's own 10km (its
    central/loop): before the Curator has merged the upgrade, agents the previous
    release launches still read them. What was done, as fix lines."""
    own = os.path.realpath(config.CODE_ROOT) == os.path.realpath(cfg.repo_path("loop"))
    done = []
    for repo in cfg.repos():
        path = cfg.repo_path(repo)
        old = gitutil.old_branch_keys(path)
        if not old or repo not in had:
            continue
        if not own:
            done.append(f"repo {repo}: kept {', '.join(old)}, the old name of "
                        f"{gitutil.BRANCH_KEY}, until the Curator has merged this release "
                        "(then run the loop's own `10km doctor --fix`)")
            continue
        removed = init.unset_old_branch_keys(path)
        done.append(f"repo {repo}: removed {', '.join(removed)}, the old name of "
                    f"{gitutil.BRANCH_KEY}")
    return done


def main(cfg, argv=()):
    argv = list(argv)
    fixing = argv == ["--fix"]
    if argv and not fixing:
        print("usage: 10km doctor [--fix]", file=sys.stderr)
        return 2
    if fixing:
        try:
            done = fix(cfg)
        except (configcmd.ConfigError, msm.MSMError, OSError, gitutil.GitError) as e:
            print(f"10km doctor --fix: {getattr(e, 'message', e)}", file=sys.stderr)
            return 1
        for line in done or ["nothing to fix"]:
            print(f"fix  {line}")
        cfg = config.load(cfg.root)
    results = checks(cfg)
    for good, name, detail in results:
        print(f"{'warn' if good == WARN else 'ok  ' if good else 'FAIL'} {name}: {detail}")
    return 0 if all(good for good, _, _ in results) else 1  # a warning doesn't fail
