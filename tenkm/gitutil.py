"""tenkm.gitutil: small git helpers used by sessions and the Curator."""
import subprocess


class GitError(Exception):
    pass


def run(repo_dir, *args):
    """Run git; return (exit status, stdout, stderr) without raising."""
    p = subprocess.run(["git", "-C", repo_dir, *args], capture_output=True, text=True)
    return p.returncode, p.stdout.strip(), p.stderr.strip()


def git(repo_dir, *args, check=True):
    """Run git in repo_dir; return its stdout. GitError if it fails and check is true."""
    rc, out, err = run(repo_dir, *args)
    if check and rc != 0:
        raise GitError(f"git {' '.join(args)} in {repo_dir}: {err}")
    return out


def ok(repo_dir, *args):
    """True if the git command succeeds."""
    return subprocess.run(["git", "-C", repo_dir, *args], capture_output=True).returncode == 0


BRANCH_KEY = "tenkm.curatedBranch"  # a repo's curated branch, which the loop merges into (R19)
OLD_BRANCH_KEYS = ("tenkm.defaultBranch", "tenkm.mainBranch")  # renamed by 10km init


class BranchNotSet(GitError):
    """A repo has no tenkm.curatedBranch."""


def configured_branch(path):
    """The branch a repo's own tenkm.curatedBranch names (not a global one), or None.
    One git call."""
    rc, out, _ = run(path, "config", "--local", "--get", BRANCH_KEY)
    return out if rc == 0 and out else None


def old_branch_keys(path):
    """{old key: value} for each old name of tenkm.curatedBranch in a repo's own config."""
    rc, out, _ = run(path, "config", "--local", "--get-regexp",
                     r"^tenkm\.(defaultbranch|mainbranch)$")
    found = {}
    for line in (out.splitlines() if rc == 0 else []):
        key, _, value = line.partition(" ")
        name = next(k for k in OLD_BRANCH_KEYS if k.lower() == key.lower())
        found[name] = value
    return found


def branch_not_set(repo, path, detached=False):
    """What to say of a repo without tenkm.curatedBranch, and how to set it."""
    return (f"repo {repo}: {BRANCH_KEY} is not set in {path}: set it to the branch the "
            f"loop merges into (`git -C {path} config {BRANCH_KEY} <branch>`)"
            + (", since no branch is checked out there" if detached else
               ", or run 10km init to set the branch checked out there"))


def main_branch(cfg, repo):
    """The repo's tenkm.curatedBranch; BranchNotSet if it has none (no fallback)."""
    path = cfg.repo_path(repo)
    out = configured_branch(path)
    if not out:
        raise BranchNotSet(branch_not_set(repo, path))
    return out


def main_branches(cfg, repos):
    """{repo: its curated branch (main_branch)}, for a step to read once."""
    return {repo: main_branch(cfg, repo) for repo in repos}


def branch_exists(cfg, repo, branch):
    return ok(cfg.repo_path(repo), "show-ref", "--verify", "--quiet", f"refs/heads/{branch}")


def branches(cfg, repo):
    """The repo's local branch names, from one git call (empty if git fails)."""
    rc, out, _ = run(cfg.repo_path(repo), "for-each-ref", "--format=%(refname:lstrip=2)",
                     "refs/heads/")
    return set(out.splitlines()) if rc == 0 else set()
