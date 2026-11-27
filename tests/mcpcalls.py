"""The read-tool calls the MCP tests make on a fixture loop. Standard library only:
tests/sdk_conformance.py imports it under the SDK's Python (M106, M107).

    kinds()                 every kind of loop tests/mtvfixtures.py builds, then
                            "sessions" (tests/sessionfixtures.py: session worktrees)
    build(root, kind)       that loop at root (kind None: a loop that has never run)
    calls(root)             (tool, arguments) for every read tool on the loop at root:
                            defaults, the explicit limits mtv passes, and one call per
                            record for the tools that take an id or a name
    unknown_ids()           (tool, arguments) naming records no loop has (M46)

READ_TOOLS is spec §2's read-tool table in tools/list order (M15); DEFAULTS, a
call of each read tool at its default parameters (the payload budget, M57).
"""
import inspect
import json
import os
import re
import sqlite3

import mtvfixtures
import sessionfixtures

READ_TOOLS = (
    "loop.live", "loop.changes", "loop.schema", "cycles.list", "cycles.get", "tasks.get",
    "issues.list", "issues.get", "audits.list", "audits.get", "sessions.get", "sessions.search", "sessions.worktrees",
    "sessions.log", "sessions.terminal_read",
    "sessions.timeline", "metrics.buckets", "docs.get", "repos.status", "status.report",
    "metrics.report",
)

# What mtv 0.1's page asks for (mtv/static/index.html and mtv/data.py at v0.1.0):
# pages of 50, every audit, the whole agent.log tail and timeline, every bucket.
MTV_LIMITS = (
    ("cycles.list", {"offset": 0, "limit": 50}),
    ("cycles.list", {"q": "work", "offset": 0, "limit": 50}),
    ("issues.list", {"type": "all", "status": "all", "q": "", "offset": 0, "limit": 50}),
    ("issues.list", {"type": "escalation", "status": "open", "assignee_role": "operator",
                     "offset": 0, "limit": 50}),
    ("audits.list", {"limit": 500}),
    ("sessions.timeline", {"from": 0, "limit": 3000}),
    ("sessions.search", {"offset": 0, "limit": 50}),   # mtv 0.2's Sessions page
    ("metrics.buckets", {"by": "cycle"}),
    ("metrics.buckets", {"by": "hour"}),
    ("metrics.buckets", {"by": "day", "from": 0}),
    ("metrics.buckets", {"by": "month", "from": 0}),
    ("metrics.report", {"cycle": 1}),  # M109; the default call is in DEFAULTS
)

UNKNOWN = "no-such-record"
EXTRA_KINDS = ("sessions",)  # fixture kinds built by other modules than mtvfixtures


def kinds():
    """The fixture kinds mtvfixtures.make_loop builds, in the order it tests them:
    its KINDS if it has one, else every kind make_loop's `kind == '...'` and
    `kind in ('...', ...)` branches name."""
    declared = getattr(mtvfixtures, "KINDS", None)
    if declared:
        return tuple(declared) + EXTRA_KINDS
    found = []
    for m in re.finditer(r"kind (?:==|in) (\([^)]*\)|'\w+')", inspect.getsource(mtvfixtures.make_loop)):
        found += re.findall(r"'(\w+)'", m.group(1))
    return tuple(dict.fromkeys(found)) + EXTRA_KINDS


def build(root, kind):
    os.makedirs(root, exist_ok=True)
    if kind == "sessions":
        sessionfixtures.make_loop(root)
    elif kind is not None:
        mtvfixtures.make_loop(root, kind)
    return root


def _rows(root, sql):
    db = os.path.join(root, ".10km", "loop.db")
    if not os.path.exists(db):
        return []
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        return [r[0] for r in con.execute(sql)]
    finally:
        con.close()


def _usage_sessions(root):
    names = []
    try:
        with open(os.path.join(root, ".10km", "usage.jsonl"), encoding="utf-8") as f:
            for line in f:
                try:
                    session = json.loads(line).get("session")
                except ValueError:
                    continue
                if isinstance(session, str):
                    names.append(session)
    except OSError:
        pass
    return names


def _cancelled(root):
    """The sessions `10km session cancel` left a record of (M111)."""
    folder = os.path.join(root, ".10km", "cancelled")
    names = os.listdir(folder) if os.path.isdir(folder) else ()
    return sorted(n[:-len(".json")] for n in names if n.endswith(".json"))


def _with_worktrees(root):
    """The loop.db sessions with a worktree of every central/ repo (M84): the ones
    sessions.worktrees describes rather than refuses."""
    central = os.path.join(root, "central")
    repos = [r for r in (os.listdir(central) if os.path.isdir(central) else ())
             if os.path.exists(os.path.join(central, r, ".git"))]
    db = os.path.join(root, ".10km", "loop.db")
    if not os.path.exists(db):
        return []
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        rows = con.execute("select name, working_directory from sessions order by name").fetchall()
    finally:
        con.close()
    return [n for n, wd in rows if wd and os.path.isdir(wd)
            and all(os.path.exists(os.path.join(wd, r, ".git")) for r in repos)]


def _with_terminal(root):
    """The loop.db sessions with a terminal.log (M97)."""
    db = os.path.join(root, ".10km", "loop.db")
    if not os.path.exists(db):
        return []
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        rows = con.execute("select name, working_directory from sessions order by name").fetchall()
    finally:
        con.close()
    return [n for n, wd in rows if wd and os.path.isfile(os.path.join(wd, "terminal.log"))]


def required(tool):
    """The arguments a tool can't be called without; None for the tools with none."""
    return {"cycles.get": "id", "tasks.get": "id", "issues.get": "id", "audits.get": "id",
            "sessions.get": "name", "sessions.worktrees": "name", "sessions.log": "name",
            "sessions.terminal_read": "name", "docs.get": "name"}.get(tool)


DEFAULTS = tuple((t, {}) for t in READ_TOOLS if required(t) is None)


def calls(root):
    """(tool, arguments) for every read tool on the loop at root."""
    out = list(DEFAULTS) + list(MTV_LIMITS)
    out += [("cycles.get", {"id": i}) for i in _rows(root, "select id from cycles order by id")]
    out += [("tasks.get", {"id": i}) for i in _rows(root, "select id from tasks order by id")]
    out += [("issues.get", {"id": i}) for i in _rows(root, "select id from issues order by id")]
    out += [("audits.get", {"id": i}) for i in _rows(root, "select id from audits order by id")]
    sessions = (_rows(root, "select name from sessions order by name") + _usage_sessions(root)
                + _cancelled(root))
    for name in dict.fromkeys(sessions):
        out += [("sessions.get", {"name": name}), ("sessions.log", {"name": name}),
                ("sessions.log", {"name": name, "tail_bytes": 2_000_000})]
    for name in _with_terminal(root):
        out += [("sessions.terminal_read", {"name": name}),
                ("sessions.terminal_read", {"name": name, "offset": 5, "max_bytes": 7})]
    for name in _with_worktrees(root):
        out += [("sessions.worktrees", {"name": name}),
                ("sessions.worktrees", {"name": name, "max_commits": 1, "max_files": 1})]
    out += [("docs.get", {"name": n}) for n in ("GOALS", "PLAN", "LEARNINGS")]
    return out


def unknown_ids():
    return (("cycles.get", {"id": 999999}), ("tasks.get", {"id": UNKNOWN}),
            ("issues.get", {"id": UNKNOWN}), ("audits.get", {"id": 999999}),
            ("sessions.get", {"name": UNKNOWN}), ("sessions.worktrees", {"name": UNKNOWN}),
            ("sessions.terminal_read", {"name": UNKNOWN}))
