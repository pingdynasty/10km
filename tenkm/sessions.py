"""tenkm.sessions: create (R114-R135) and close sessions (H1-H6)."""
import json
import os
import shutil
import sys

from . import faults, gitutil, init, launchers, msm, usage
from .locks import lock

EAGAIN = 4  # the session's branch name is already taken
EGIT = 5    # git or worktree creation failed
SCRATCH = "scratch"  # in the session directory: SCRATCH_DIR (R18, R384)


def scratch_dir(directory):
    """A session's scratch directory, given its session directory."""
    return os.path.join(directory, SCRATCH)


def ensure_scratch(directory):
    """scratch_dir(directory), made if the session directory exists (a session from
    before 10km made one, or whose scratch was removed); never raises, so a launch
    goes on without it."""
    scratch = scratch_dir(directory)
    if os.path.isdir(directory):
        try:
            os.makedirs(scratch, exist_ok=True)
        except OSError:
            pass
    return scratch


class SessionError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def repo_setup(cfg):
    """{repo: (base, hooks)}: the branch a new worktree starts from and the
    core.hooksPath it sets (init.session_hooks_path), for a step to read once."""
    curated = gitutil.curated_branches(cfg, cfg.repos())
    return {repo: (curated[repo], init.session_hooks_path(cfg.repo_path(repo)))
            for repo in cfg.repos()}


def _add_worktree(cfg, repo, name, worktree, base):
    """`git worktree add -b name`; SessionError EAGAIN if the branch exists (R134)."""
    try:
        gitutil.git(cfg.repo_path(repo), "worktree", "add", "-q", "-b", name, worktree, base)
    except gitutil.GitError as e:
        if "already exists" in str(e) and gitutil.branch_exists(cfg, repo, name):
            raise SessionError(EAGAIN, f"branch {name} exists in {repo}")
        raise


def create(cfg, role, username=None, setup=None, kind=None):
    """Create a session for a role (R128-R131). Returns its record; raises
    SessionError with the codes of R132-R135. Callers creating several sessions
    share one setup dict; the first to need it fills it with repo_setup(cfg). kind is
    an operator session's (R360). A schedule's script run (kind script) gets only
    its directory and scratch directory: no worktrees, no branches (R419)."""
    setup = {} if setup is None else setup
    with lock(cfg, "session"):
        try:
            with msm.transaction(cfg.db) as m:
                session = m.session_create(role, username, cfg.root, kind)
        except msm.MSMError as e:
            raise SessionError(e.code, e.message)
        name, directory = session["name"], session["working_directory"]
        faults.point("session:after-record")
        created = []
        try:
            try:
                os.makedirs(scratch_dir(directory), exist_ok=True)  # R18
                if session["kind"] == "script":
                    return session
                if not setup.keys() >= set(cfg.repos()):  # first call, or a repo added
                    setup.update(repo_setup(cfg))
                for repo in cfg.repos():
                    base, hooks = setup[repo]
                    worktree = os.path.join(directory, repo)
                    _add_worktree(cfg, repo, name, worktree, base)
                    created.append(repo)
                    if hooks:
                        gitutil.git(worktree, "config", "--worktree", "core.hooksPath", hooks)
                    faults.point(f"session:after-worktree:{repo}")
            except (gitutil.GitError, OSError) as e:
                raise SessionError(EGIT, str(e))
        except BaseException:
            _undo(cfg, name, directory, created)
            raise
        return session


def _undo(cfg, name, directory, repos):
    for repo in repos:
        gitutil.ok(cfg.repo_path(repo), "worktree", "remove", "--force",
                   os.path.join(directory, repo))
        gitutil.ok(cfg.repo_path(repo), "branch", "-D", name)
    shutil.rmtree(directory, ignore_errors=True)
    try:
        with msm.transaction(cfg.db) as m:
            m.session_discard(name)
    except msm.MSMError:
        pass


def protected_branches(m):
    """Branches of unresolved issues (R206)."""
    return {i["branch"] for i in m.list("issue")
            if i["status"] in msm.UNRESOLVED and i.get("branch")}


def close(cfg, name, protected=(), cancelled=False):
    """Close a session (H1): record its usage, keep its costs and (HISTORY_LOGS=on)
    its agent log, remove its worktrees, unprotected branches and directory, then
    mark it closed. An expired caller closes nothing (R87)."""
    close_all(cfg, [name], protected, cancelled)


def close_all(cfg, names, protected=(), cancelled=False):
    """close() for several sessions, with one `branch -D` and `worktree prune` per
    repo. The database changes go last, in one transaction, so a rerun after a
    crash finishes the job (H2). Closed sessions are skipped."""
    names = list(dict.fromkeys(names))
    if not names:
        return
    with msm.transaction(cfg.db) as m:
        m.check_caller()
        records = {n: m.one("SELECT * FROM sessions WHERE name = ?", n) for n in names}
    names = [n for n in names if records[n] is None or not records[n]["closed"]]
    if not names:
        return
    present = [n for n in names if records[n] is not None]
    for name in present:  # R345: a done session's agent may still run (an operator's, at its prompt)
        _stop_running(cfg, name, records[name]["handle"])
    for name in present:
        if records[name]["kind"] != "script":  # a script run has no harness (R419)
            usage.safe_record(cfg, dict(records[name]))
    with msm.transaction(cfg.db) as m:  # while the files exist (H2)
        for name in present:
            m.session_keep(name, *usage.costs(cfg, name), kept_log(cfg, records[name]))
    branches = [n for n in names if n not in protected]
    for repo in cfg.repos():
        path = cfg.repo_path(repo)
        if not os.path.isdir(path):
            continue
        for name in names:
            gitutil.ok(path, "worktree", "remove", "--force",
                       os.path.join(cfg.root, name, repo))
        if branches:  # deletes those that exist, even if some don't
            gitutil.ok(path, "branch", "-D", *branches)
        gitutil.ok(path, "worktree", "prune")
    for name in names:
        shutil.rmtree(os.path.join(cfg.root, name), ignore_errors=True)
    with msm.transaction(cfg.db) as m:
        for name in present:
            if m.one("SELECT 1 FROM sessions WHERE name = ?", name):
                m.session_close(name, cancelled=cancelled)


def _stop_running(cfg, name, handle):
    """Stop a session's agent if its launcher says it still runs. Closing goes on
    either way: a handle that can't be read or an agent that can't be stopped is
    reported on stderr and left to the operator, so one bad handle (any session may
    set its own) never stops the Curator's scripts."""
    if not handle:
        return
    try:
        launcher = launchers.for_handle(handle)
        if launcher is None or not launcher.alive(cfg, handle):
            return
        if launcher.stop(cfg, handle):
            return
        problem = "the launcher could not stop it"
    except Exception as e:  # noqa: BLE001: as the Dispatcher's record_usage
        problem = f"{type(e).__name__}: {e}"
    print(f"closing {name}: its agent may still run ({problem}; handle {handle}); "
          "stop it by hand", file=sys.stderr)


def kept_log(cfg, session):
    """H5: the session's agent.log for its record when HISTORY_LOGS=on, else None: at
    most HISTORY_LOG_MAX bytes, its end, after a first line `...` when cut. A kiro-cli
    log with a `runFinished` event keeps only that line, its closing summary, after
    the log's non-JSON lines when the run's status isn't `success` (R367).
    None when it can't be read; that never stops the closing."""
    if (cfg.get("HISTORY_LOGS") or "off").strip().lower() != "on":
        return None
    limit = max(0, cfg.int("HISTORY_LOG_MAX", 16384))
    directory = session["working_directory"] or os.path.join(cfg.root, session["name"])
    window = max(limit, usage.TAIL_BYTES)
    try:
        with open(os.path.join(directory, "agent.log"), "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - window))
            data = f.read(window)
    except OSError:
        return None
    text = data.decode("utf-8", "replace")
    if size > window:
        text = text.split("\n", 1)[1] if "\n" in text else ""
    summary = kiro_summary(text, limit)
    if summary is not None:
        if json.loads(summary)["data"].get("status") == "success":
            return summary
        return _with_text_lines(text, summary, limit)
    text = data[-limit:].decode("utf-8", "replace") if limit else ""
    return "...\n" + text if size > limit else text


def _with_text_lines(text, summary, limit):
    """R367: a failed kiro-cli run's summary after the log's non-JSON lines (its
    stderr: warnings, errors), the last that fit in `limit` bytes with it, after a
    first line `...` when some are left out."""
    lines = []
    for line in text.splitlines():
        try:
            json.loads(line)
        except ValueError:
            if line.strip():
                lines.append(line + "\n")
    room, kept = limit - len(summary.encode("utf-8")), []
    if len(lines) and room < sum(len(x.encode("utf-8")) for x in lines):
        room -= len("...\n")  # the marker that some are left out fits too
    for line in reversed(lines):
        size = len(line.encode("utf-8"))
        if size > room:
            continue  # an over-long line doesn't stop earlier ones being kept
        room -= size
        kept.append(line)
    cut = "...\n" if len(kept) < len(lines) else ""
    return cut + "".join(reversed(kept)) + summary


def kiro_summary(text, limit):
    """R367: the last kiro-cli `runFinished` line of a log's text, at most `limit`
    bytes (its `finalText` cut to fit, `finalTextTruncated` then true), or None when
    there is none or even an empty `finalText` wouldn't fit."""
    for line in reversed(text.splitlines()):
        line = line.strip()
        if not line.startswith("{") or '"runFinished"' not in line:
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not (isinstance(event, dict) and event.get("type") == "runFinished"
                and isinstance(event.get("data"), dict)):
            continue
        if len(line.encode("utf-8")) + 1 <= limit:
            return line + "\n"
        final = event["data"].get("finalText")
        final = final if isinstance(final, str) else ""
        event["data"]["finalTextTruncated"] = True
        while True:
            event["data"]["finalText"] = final
            out = json.dumps(event, ensure_ascii=False) + "\n"
            excess = len(out.encode("utf-8")) - limit
            if excess <= 0:
                return out
            if not final:
                return None
            final = final[:max(0, len(final) - max(1, excess // 2))]
    return None
