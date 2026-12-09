"""tenkm.init: prepare a loop directory.

    10km init      create the database if there is none (or migrate a version 4
                   one to version 5, tenkm.migrate), and register the
                   central repos: record each one's curated branch
                   (tenkm.curatedBranch, from an old tenkm.defaultBranch or
                   tenkm.mainBranch, which are kept) and install the loop's
                   git hooks, where not already set.

Hooks: init generates tenkm-hooks/ in each repo's git common dir. Each hook
there runs the loop's hook of that name (hooks/), then the one git would run
without the loop: in a core.hooksPath inherited from global or system config,
else in the repo's own hooks dir. Rerun init when the inherited dir changes.
Init sets no core.hooksPath in the central repos, so commits made there run the
host's own hooks; it enables extensions.worktreeConfig, and each session worktree
sets its own core.hooksPath to the generated dir (session_hooks_path). A repo
with a local core.hooksPath keeps it, in every worktree. Needs git 2.26.

Kickoff (`10km kickoff`) calls this; run it again after adding a repo to central/.
The central worktrees are the source of truth for which repos the loop has: init
never clones or creates project repos. `create_loop_repo` makes a loop repo from a
copy of 10km, for the container's first start and for tests.
"""
import os
import shlex
import shutil
import subprocess

from . import gitutil, migrate as migration, msm
from .config import CODE_ROOT, LOOP_TEMPLATE


def create_loop_repo(dest, source=CODE_ROOT, branch="main"):
    """Create a loop repo at dest from a copy of the 10km code, with one commit.

    From a git checkout, copy only the tracked files as they are in the working
    copy; else (the container's /opt/10km) the whole tree, less .git, caches,
    databases and editor files. Its loop.env is the template's, as `10km create`
    writes it: a fork's own gates are not copied."""
    tracked = _tracked_files(source)
    if tracked is None:
        shutil.copytree(source, dest, symlinks=True,
                        ignore=shutil.ignore_patterns(".git", "__pycache__", "*.db*", ".#*", "*~"))
    else:
        _copy_files(source, dest, tracked)
    template = os.path.join(source, "tenkm", "loop.env.template")
    shutil.copyfile(template if os.path.exists(template) else LOOP_TEMPLATE,
                    os.path.join(dest, "loop.env"))
    env = dict(os.environ)
    env.setdefault("GIT_AUTHOR_NAME", "10km")
    env.setdefault("GIT_AUTHOR_EMAIL", "10km@localhost")
    env.setdefault("GIT_COMMITTER_NAME", env["GIT_AUTHOR_NAME"])
    env.setdefault("GIT_COMMITTER_EMAIL", env["GIT_AUTHOR_EMAIL"])
    for args in (["init", "-q", "-b", branch], ["add", "-A"], ["commit", "-q", "-m", "Loop repo"]):
        subprocess.run(["git", "-C", dest, *args], env=env, check=True, capture_output=True)


def _tracked_files(source):
    """The paths git tracks in source if it is the top of a git work tree, else None."""
    def git(*args):
        return subprocess.run(["git", "-C", source, *args], capture_output=True)
    top = git("rev-parse", "--show-toplevel")
    if top.returncode or not _same_dir(os.fsdecode(top.stdout.strip()), source):
        return None
    listed = git("ls-files", "-z")
    if listed.returncode:
        return None
    return [os.fsdecode(p) for p in listed.stdout.split(b"\0") if p]


def _copy_files(source, dest, paths):
    """Copy paths (relative to source) to dest, keeping symlinks and modes and
    skipping those deleted from the working copy."""
    os.makedirs(dest)
    for rel in paths:
        src, dst = os.path.join(source, rel), os.path.join(dest, rel)
        if not os.path.lexists(src):
            continue
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if os.path.isdir(src) and not os.path.islink(src):  # a submodule
            shutil.copytree(src, dst, symlinks=True, ignore=shutil.ignore_patterns(".git"))
        else:
            shutil.copy2(src, dst, follow_symlinks=False)


HEARTBEAT = "dispatch.json"  # in the state dir: tenkm.dispatch.HEARTBEAT


DB_MARKER = "database"  # in the state dir: the database init created (R342)


def never_ran(cfg):
    """No database, action log, heartbeat or database marker: the loop has never
    run or been initialised, here or with another MSM_DB."""
    paths = (cfg.db, cfg.action_log, os.path.join(cfg.state_dir, HEARTBEAT),
             os.path.join(cfg.state_dir, DB_MARKER))
    return not any(os.path.exists(p) for p in paths)


def recorded_db(cfg):
    """The database path init recorded in the state dir, or None."""
    try:
        with open(os.path.join(cfg.state_dir, DB_MARKER), encoding="utf-8") as f:
            return f.read().strip() or None
    except OSError:
        return None


def has_run_message(cfg):
    recorded = recorded_db(cfg)
    where = (f"; its database was created at {recorded}"
             if recorded and os.path.realpath(recorded) != os.path.realpath(cfg.db) else "")
    return f"No database at {cfg.db}, but this loop has run before{where}: check MSM_DB"


def record_db(cfg):
    """Record the database's path in the state dir, so a loop that was initialised
    (by `10km create` or kickoff) but never started is known to have a database even
    when MSM_DB is forgotten (R342)."""
    path, want = os.path.join(cfg.state_dir, DB_MARKER), os.path.abspath(cfg.db) + "\n"
    try:
        with open(path, encoding="utf-8") as f:
            if f.read() == want:
                return
    except OSError:
        pass
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        os.makedirs(cfg.state_dir, exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(want)
        os.replace(tmp, path)
    except OSError as e:  # EACCES, ENOSPC...: an error to report, not a traceback
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise msm.MSMError(msm.EPERM, f"can't record the database's path in {path}: "
                                      f"{e.strerror or e}") from None


def run(cfg, migrate=False):
    """Create the database if needed and register the central repos. Safe to rerun.
    Refuses (ENOENT) to create the database of a loop that has run before: a new,
    empty one would split its state. With migrate (`10km init`), a version 4
    database is migrated to version 5 first (tenkm.migrate)."""
    loop = cfg.repo_path("loop")
    if not os.path.exists(os.path.join(loop, ".git")):
        raise msm.MSMError(msm.ENOENT, f"no loop repo at {loop}; run 10km from a loop "
                                       "directory, or set LOOP_ROOT")
    if not os.path.exists(cfg.db) and not never_ran(cfg):
        raise msm.MSMError(msm.ENOENT, has_run_message(cfg))
    report = {}
    migrated = migration.run(cfg) if migrate else None
    with msm.transaction(cfg.db, create=True) as m:
        if m.one("SELECT name FROM sqlite_master WHERE name = 'loop'"):
            report["database"] = "existing"
        else:
            m.init()
            report["database"] = "created"
    if migrated:
        report["database"] = "migrated"
        report["migration"] = migrated
    record_db(cfg)
    report.update(register(cfg))
    return report


def register(cfg):
    """Record each central repo's curated branch (tenkm.curatedBranch) and install the
    loop's hooks, where not already set; the database isn't opened. Every repo is
    handled; BranchNotSet at the end, naming each repo whose branch couldn't be set.
    {repo: curated branch}."""
    hooks = os.path.join(cfg.repo_path("loop"), "hooks")
    report, unset = {}, []
    for repo in cfg.repos():
        path = cfg.repo_path(repo)
        try:
            record_branch(path, repo)
        except gitutil.BranchNotSet as e:
            unset.append(str(e))
        install_hooks(path, hooks)
        report[repo] = gitutil.configured_branch(path)
    if unset:
        raise gitutil.BranchNotSet("; ".join(unset))
    return report


def record_branch(path, repo=None):
    """Set a repo's tenkm.curatedBranch, if unset, to its old name's value
    (tenkm.defaultBranch, else tenkm.mainBranch), else the checked-out branch. The
    old names are kept, for agents still on prompts that read them; `10km doctor
    --fix` removes them (unset_old_branch_keys). Idempotent. BranchNotSet if there
    is no branch to set."""
    old = gitutil.old_branch_keys(path)
    if not gitutil.configured_branch(path):
        branch = next((old[k] for k in gitutil.OLD_BRANCH_KEYS if old.get(k)), None)
        if not branch:
            rc, branch, _ = gitutil.run(path, "symbolic-ref", "--short", "HEAD")
            if rc != 0 or not branch:  # detached: nothing to take it from
                raise gitutil.BranchNotSet(gitutil.branch_not_set(
                    repo or os.path.basename(path), path, detached=True))
        gitutil.git(path, "config", "--local", "--replace-all", gitutil.BRANCH_KEY, branch)


def unset_old_branch_keys(path):
    """Remove a repo's old names of tenkm.curatedBranch, once that is set; the
    names removed."""
    old = gitutil.old_branch_keys(path)
    if not old or not gitutil.configured_branch(path):
        return []
    for key in old:
        gitutil.git(path, "config", "--local", "--unset-all", key)
    return list(old)


def _executables(d):
    """The names of the executable files in dir d; hook names have no dot (*.sample)."""
    if not d or not os.path.isdir(d):
        return set()
    return {n for n in os.listdir(d) if "." not in n
            and os.path.isfile(os.path.join(d, n)) and os.access(os.path.join(d, n), os.X_OK)}


def _hook_script(own, inherited):
    """A hook that runs own, if given, then inherited, if given and still there."""
    lines = ["#!/bin/sh", "# Generated by 10km init; rerun init to update."]
    if own:
        lines.append(f'{shlex.quote(own)} "$@" || exit')
    if inherited:
        q = shlex.quote(inherited)
        lines += [f"[ -x {q} ] || exit 0", f'exec {q} "$@"']
    return "\n".join(lines) + "\n"


def write_hooks(gen, hooks, inherited):
    """Make gen hold a wrapper for each hook in hooks or inherited, and nothing else.
    Files are replaced atomically, so a crash leaves working hooks."""
    own, chained = _executables(hooks), _executables(inherited)
    names = own | chained
    os.makedirs(gen, exist_ok=True)
    for name in sorted(names):
        tmp = os.path.join(gen, f".{name}.tmp")
        with open(tmp, "w") as f:
            f.write(_hook_script(os.path.join(hooks, name) if name in own else None,
                                 os.path.join(inherited, name) if name in chained else None))
        os.chmod(tmp, 0o755)
        os.replace(tmp, os.path.join(gen, name))
    for name in set(os.listdir(gen)) - names:
        os.remove(os.path.join(gen, name))


def install_hooks(path, hooks):
    """Generate the repo's hooks dir and enable per-worktree config, unless the repo
    has a local core.hooksPath. Reads config with --show-scope (git 2.26+)."""
    rc, out, err = gitutil.run(path, "config", "--show-scope", "--type=path", "--get-all",
                               "core.hooksPath")
    if rc not in (0, 1):  # 1: not set
        raise msm.MSMError(msm.EINVAL, f"10km init needs git 2.26 or later: {err}")
    values = dict(line.split("\t", 1) for line in out.splitlines() if "\t" in line)
    if values.get("local"):
        return
    gen = generated_dir(path)
    # Chain what git would run without us: the global or system hooksPath (relative
    # to the worktree, as git resolves it), else the repo's own hooks dir.
    inherited = (values.get("global") or values.get("system")
                 or os.path.join(os.path.dirname(gen), "hooks"))
    inherited = os.path.join(path, inherited)
    if _same_dir(inherited, gen):
        inherited = ""
    write_hooks(gen, hooks, inherited)
    gitutil.git(path, "config", "--local", "extensions.worktreeConfig", "true")


def generated_dir(path):
    """The generated hooks dir of the repo at path: tenkm-hooks/ in its common dir."""
    common = gitutil.git(path, "rev-parse", "--git-common-dir")
    return os.path.abspath(os.path.join(path, common, "tenkm-hooks"))


def session_hooks_path(path):
    """The core.hooksPath for `git config --worktree` in a new session worktree of
    the central repo at path: its generated hooks dir, or None if init hasn't set
    the repo up for it or the repo has a local core.hooksPath."""
    if gitutil.ok(path, "config", "--local", "--get", "core.hooksPath"):
        return None
    enabled = gitutil.git(path, "config", "--local", "--type=bool", "--get",
                          "extensions.worktreeConfig", check=False)
    gen = generated_dir(path)
    return gen if enabled == "true" and os.path.isdir(gen) else None


def _same_dir(a, b):
    return os.path.realpath(a) == os.path.realpath(b)
