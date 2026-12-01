"""tenkm.version: 10km's version and the code it runs (R396).

    from tenkm import version
    version.info()   # {"tenkm": "0.2.0", "commit": "a1b2c3d", "text": "10km 0.2.0 (a1b2c3d)"}

`commit` is the newest commit of 10km's main branch that the running code includes:
the merge base of HEAD and `main` (the local branch or any remote's; of those merge
bases, the newest by committer date). In a loop, whose central loop worktree is on the loop's own branch, that is
the 10km it was created from or last merged; in a checkout on main, HEAD. The loop
branch's own commits are under repos in the status report. `main` is 10km's main:
the branch `10km create` leaves following the source (a loop's configured branch is
its own). Code on a branch that main hasn't merged shows only where it left main. Without
git, when git can't read the checkout (dubious ownership, say), outside a checkout
of its own, or with no `main` ref at all, `commit` is None and the text says "unknown". Only
read-only git commands run, without optional locks, so a report never takes the
index lock from a Curator working in central/loop.
"""
import os
import subprocess

from . import __version__

CODE_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
MAIN = "main"
# The environment git would take another repository from (a hook's, say).
GIT_ENV = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
           "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE")


def _git(root, *args):
    """git's stdout, stripped, or None if it failed or couldn't run."""
    env = {k: v for k, v in os.environ.items() if k not in GIT_ENV}
    try:
        p = subprocess.run(["git", "--no-optional-locks", "-C", root, *args],
                           capture_output=True, text=True, timeout=10,
                           stdin=subprocess.DEVNULL, env=env)
    except (OSError, subprocess.SubprocessError):
        return None
    return p.stdout.strip() if p.returncode == 0 else None


def commit(root=CODE_ROOT):
    """The short sha of the newest main-branch commit the checkout at `root`
    includes (see the module's doc); None when git can't tell, or no `main` ref
    exists (a detached checkout without one: HEAD may not be on main)."""
    top = _git(root, "rev-parse", "--show-toplevel")
    if not top or os.path.realpath(top) != os.path.realpath(root):
        return None
    head = _git(root, "rev-parse", "--verify", "--quiet", "HEAD^{commit}")
    if not head:
        return None
    mains = (_git(root, "for-each-ref", "--format=%(objectname)", f"refs/heads/{MAIN}",
                  f"refs/remotes/*/{MAIN}") or "").split()
    dated = []
    for m in mains:
        base = _git(root, "merge-base", head, m)
        when = base and _git(root, "show", "-s", "--format=%ct", base)
        if when and when.isdigit():
            dated.append((int(when), base))
    if not dated:
        return None
    return _git(root, "rev-parse", "--short=7", max(dated)[1])  # the newest, by committer date


def text(v):
    """The version line: "10km 0.2.0 (a1b2c3d)", or "10km 0.2.0 (unknown)"."""
    return f"10km {v['tenkm']} ({v['commit'] or 'unknown'})"


def info(root=CODE_ROOT):
    """The version and the commit as a dict, with its `text` (R396)."""
    v = {"tenkm": __version__, "commit": commit(root)}
    v["text"] = text(v)
    return v
