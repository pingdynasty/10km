"""tenkm.version: 10km's version and the code revision it runs from (R396).

    from tenkm import version
    version.info()   # {"tenkm": "0.1.0", "commit": "a1b2c3d", "tag": "v0.1.0",
                     #  "commits_after": 4, "dirty": False,
                     #  "text": "10km 0.1.0 (a1b2c3d, 4 commits after v0.1.0)"}

The revision is git's view of the checkout this package runs from (in a loop, its
central loop worktree): only read-only git commands, without optional locks, so a
status report never takes the index lock from a Curator merging there. When git is
missing, refuses the checkout (dubious ownership, say) or the code isn't the top of a
checkout of its own, the revision fields are null and the text says "revision
unavailable".
"""
import os
import re
import subprocess

from . import __version__

CODE_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
# git describe --long: <tag>-<commits after it>-g<sha>
DESCRIBE = re.compile(r"^(?P<tag>.+)-(?P<after>\d+)-g(?P<sha>[0-9a-f]+)$")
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


def revision(root=CODE_ROOT):
    """{commit, tag, commits_after, dirty} of the checkout at `root`: its short
    commit, the newest release tag (`v<digit>...`) it descends from and how many
    commits it is past it (tag and commits_after None without one), and whether
    tracked files have uncommitted changes. None when `root` isn't the top of a git
    checkout with a commit, or git can't be run."""
    top = _git(root, "rev-parse", "--show-toplevel")
    if not top or os.path.realpath(top) != os.path.realpath(root):
        return None
    commit = _git(root, "rev-parse", "--short=7", "HEAD")
    if not commit:
        return None
    tag = after = None
    m = DESCRIBE.match(_git(root, "describe", "--tags", "--match", "v[0-9]*", "--long",
                            "--abbrev=7") or "")
    if m:
        tag, after = m["tag"], int(m["after"])
    changes = _git(root, "status", "--porcelain", "--untracked-files=no")
    return {"commit": commit, "tag": tag, "commits_after": after,
            "dirty": None if changes is None else bool(changes)}


def text(v):
    """The version line (R396): "10km 0.2.0 (a1b2c3d)" at its own release tag,
    "10km 0.2.0 (a1b2c3d, 4 commits after v0.1.0, local changes)", "(a1b2c3d, at
    v0.1.0)" on another release tag, "(a1b2c3d, release unknown)" without one, and
    "10km 0.2.0 (revision unavailable)" when git can't read the checkout."""
    line = f"10km {v['tenkm']}"
    if not v.get("commit"):
        return f"{line} (revision unavailable)"
    parts = [v["commit"]]
    if v.get("tag"):
        n = v["commits_after"]
        if n:
            parts.append(f"{n} commit{'s' if n != 1 else ''} after {v['tag']}")
        elif v["tag"] != "v" + v["tenkm"]:
            parts.append(f"at {v['tag']}")
    else:
        parts.append("release unknown")
    if v.get("dirty"):
        parts.append("local changes")
    return f"{line} ({', '.join(parts)})"


def info(root=CODE_ROOT):
    """The version and revision as a dict, with its `text` (R396)."""
    rev = revision(root) or {"commit": None, "tag": None, "commits_after": None,
                             "dirty": None}
    v = {"tenkm": __version__, **rev}
    v["text"] = text(v)
    return v
