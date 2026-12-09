"""tenkm.metrics: sessions, times, commits and harness usage per cycle and role (R26, R267).

Harness usage is tokens and cost (Claude Code) or credits (kiro-cli).

Closed sessions stay in the sessions table with their times (H8); task and cycle
rows add outcomes, usage.jsonl (tenkm.usage) the per-run figures, and the action
log's session lines fill in what a row lacks. Commits are counted by Loop-Session
trailer on each repo's curated branch.

    data = metrics.collect(cfg, cycle=None)   # {"sessions", "summary", "notes"}
    print(metrics.text(data))
"""
import json
import os
from datetime import datetime, timedelta, timezone

from . import gitutil, msm, timefmt, usage

# The fixed roles first; schedules' roles (the Auditor's, say) and script runs after.
ROLE_ORDER = {r: i for i, r in enumerate(("planner", "worker", "curator", "operator"))}
TRAILER = "Loop-Session"


def fmt_time(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ") if t else None


def read_jsonl(path):
    """The JSON objects in a JSON-lines file; a missing file or bad lines are skipped."""
    try:
        with open(path) as f:
            lines = f.readlines()
    except OSError:
        return []
    records = []
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            records.append(record)
    return records


def trailer_commits(cfg):
    """Each commit on each repo's curated branch, newest first per repo, as
    (repo, sha, epoch seconds or None, subject, {session names in its Loop-Session
    trailers}). Also behind sessions.get's `commits` (M85)."""
    for repo in cfg.repos():
        path = cfg.repo_path(repo)
        if not os.path.isdir(path):
            continue
        branch = gitutil.configured_branch(path)
        if not branch:  # not set: doctor fails; nothing to read
            continue
        rc, out, _ = gitutil.run(path, "log", branch, "--format=%x00%H%x1f%ct%x1f%s%n"
                                 f"%(trailers:key={TRAILER},valueonly)")
        if rc != 0:
            continue
        for chunk in out.split("\0"):
            lines = chunk.splitlines()
            if not lines:
                continue
            sha, ct, subject = (lines[0].split("\x1f", 2) + ["", ""])[:3]
            try:
                at = int(ct)
            except ValueError:
                at = None
            # Trailers are agent-written: skip values that could carry terminal escapes.
            names = {v.strip() for v in lines[1:] if v.strip().isprintable() and v.strip()}
            yield repo, sha, at, subject, names


def commits_by_session(cfg):
    """({session: {repo: count}}, {session: latest commit time}) from the
    Loop-Session trailers on each repo's curated branch."""
    found, latest = {}, {}
    for repo, _, ct, _, names in trailer_commits(cfg):
        try:
            at = datetime.fromtimestamp(ct, timezone.utc) if ct is not None else None
        except (ValueError, OverflowError, OSError):
            at = None
        for name in names:
            repos = found.setdefault(name, {})
            repos[repo] = repos.get(repo, 0) + 1
            if at and (name not in latest or at > latest[name]):
                latest[name] = at
    return found, latest


SESSION_EVENTS = {"session create": 0, "session done": 1, "session expired": 1,
                  "session close": 2, "session remove": 2}


def session_event(get, action, at):
    """Note a logged session create, done, expired, close or remove on its session."""
    slot = SESSION_EVENTS.get(action.get("command"))
    name = action.get("name")
    if slot is None or not at or not isinstance(name, str) or not name:
        return
    s = get(name)
    if not s.role and isinstance(action.get("role"), str):
        s.role = action["role"]
    if s.cycle is None and isinstance(action.get("cycle"), int):
        s.cycle = action["cycle"]
    s.logged[slot] = s.logged[slot] or at
    if slot == 1 and not s.logged_outcome:
        s.logged_outcome = action["command"].split()[1]


class _Session:
    def __init__(self, name):
        self.name = name
        self.role = None
        self.cycle = None
        self.status = None      # session status, if the row survives
        self.task = None        # (shortname, status) for Workers
        self.cycle_outcome = None  # "planned" or "curated" if a cycle row names it
        self.logged_outcome = None  # "done" or "expired" from the action log
        self.times = {}         # source -> [start, end]
        self.logged = [None, None, None]  # logged create, done or expired, remove
        self.usage = []
        self.commits = {}

    def span(self):
        """(start, end, source): the best surviving start and end."""
        create, ended, removed = self.logged
        times = dict(self.times, log=(create, ended or removed))
        for source in ("session", "task", "log", "usage"):
            start, end = times.get(source, (None, None))
            if start or end:
                return start, end, source
        return None, None, None

    def outcome(self):
        """The task status for a Worker, "planned" or "curated" for a session a cycle
        row names, else the session status; none of these change on removal."""
        if self.task:
            return self.task[1]
        return self.cycle_outcome or self.status or self.logged_outcome or "unknown"

    def usage_totals(self):
        totals = {}
        for record in self.usage:
            for field in usage.FIGURES:
                value = record.get(field)
                if usage.is_number(value):
                    totals[field] = totals.get(field, 0) + value
        if self.usage:
            totals["runs"] = len(self.usage)
        return totals


def open_cycle(cycles, at):
    """The cycle planned but not yet curated at `at`, or None (R266)."""
    if not at:
        return None
    for c in sorted(cycles, key=lambda c: c["id"], reverse=True):
        planned, curated = timefmt.parse(c.get("planned_at")), timefmt.parse(c.get("curated_at"))
        if planned and planned <= at and (curated is None or at < curated):
            return c["id"]
    return None


def collect(cfg, cycle=None):
    """Metrics for every session the database, action log, usage log or git know of,
    optionally only those of one cycle."""
    sessions = {}

    def get(name):
        if name not in sessions:
            sessions[name] = _Session(name)
        return sessions[name]

    with msm.transaction(cfg.db) as m:
        rows = m.list("session")
        tasks = m.list("task")
        cycles = m.list("cycle")
    for r in rows:
        s = get(r["name"])
        s.role, s.status = r["role"], r["status"]
        if r["cycle"] is not None:
            s.cycle = r["cycle"]
        s.times["session"] = [timefmt.parse(r["started_at"]), timefmt.parse(r["ended_at"])]
    for t in tasks:
        if not t.get("session"):
            continue
        s = get(t["session"])
        s.role, s.cycle = s.role or "worker", t["cycle"]
        s.task = (t["shortname"], t["status"])
        s.times["task"] = [timefmt.parse(t.get("started_at")), timefmt.parse(t.get("done_at"))]
    for c in cycles:
        if c.get("planner_session"):
            s = get(c["planner_session"])
            s.role, s.cycle = s.role or "planner", s.cycle if s.cycle is not None else c["id"]
            s.cycle_outcome = "planned"
        if c.get("curator_session"):
            s = get(c["curator_session"])
            s.role, s.cycle = s.role or "curator", s.cycle if s.cycle is not None else c["id"]
            s.cycle_outcome = "curated"
    runs = read_jsonl(cfg.usage_log)
    for record in runs:
        name = record.get("session")
        if not isinstance(name, str) or not name:
            continue
        s = get(name)
        s.role = s.role or record.get("role")
        if s.cycle is None and isinstance(record.get("cycle"), int):
            s.cycle = record["cycle"]
        s.usage.append(record)
        end = timefmt.parse(record.get("recorded_at"))
        if end:
            ms = record.get("duration_ms")
            start = end - timedelta(milliseconds=ms) if usage.is_number(ms) else None
            span = s.times.setdefault("usage", [None, None])
            if start and (span[0] is None or start < span[0]):
                span[0] = start
            if span[1] is None or end > span[1]:
                span[1] = end
    for action in read_jsonl(cfg.action_log):
        session_event(get, action, timefmt.parse(action.get("at")))
    # The loop start: the earliest start of a session the loop itself recorded.
    loop_start = min((s.span()[0] for s in sessions.values() if s.span()[0]), default=None)
    commits, latest = commits_by_session(cfg)
    earlier = {}  # known only by trailers, all older than the loop start: an earlier loop's
    for name, repos in commits.items():
        if name not in sessions and loop_start and latest.get(name) \
                and latest[name] < loop_start:
            earlier[name] = sum(repos.values())
            continue
        get(name).commits = repos

    records = []
    for s in sessions.values():
        start, end, source = s.span()
        cyc = s.cycle if s.cycle is not None else open_cycle(cycles, start)
        if cycle is not None and cyc != cycle:
            continue
        duration = (end - start).total_seconds() if start and end else None
        records.append({
            "session": s.name, "role": s.role or "unknown", "cycle": cyc,
            "task": s.task[0] if s.task else None, "outcome": s.outcome(),
            "start": fmt_time(start), "end": fmt_time(end), "duration_s": duration,
            "times_from": source, "commits": dict(sorted(s.commits.items())),
            "usage": s.usage_totals()})
    records.sort(key=lambda r: (r["cycle"] is None, r["cycle"] or 0,
                                ROLE_ORDER.get(r["role"], 9), r["start"] or "", r["session"]))
    return {"sessions": records, "summary": summarize(records),
            "notes": notes(records, cfg.usage_log, bool(runs), earlier)}


def summarize(records):
    """Totals per cycle and role."""
    groups = {}
    for r in records:
        g = groups.setdefault((r["cycle"], r["role"]), {
            "cycle": r["cycle"], "role": r["role"], "sessions": 0, "duration_s": 0,
            "untimed": 0, "commits": 0, "usage": {}})
        g["sessions"] += 1
        if r["duration_s"] is None:
            g["untimed"] += 1
        else:
            g["duration_s"] += r["duration_s"]
        g["commits"] += sum(r["commits"].values())
        for k, v in r["usage"].items():
            g["usage"][k] = g["usage"].get(k, 0) + v
    return [groups[k] for k in sorted(groups, key=lambda k: (
        k[0] is None, k[0] or 0, ROLE_ORDER.get(k[1], 9)))]


def notes(records, upath, have_usage, earlier=None):
    """What the figures can't tell, and what they leave out, in plain words."""
    out = []
    if not have_usage:
        out.append(f"No usage records in {upath}: no harness time, turns, tokens or cost.")
    if earlier:
        out.append(f"Left out {len(earlier)} sessions known only by Loop-Session trailers "
                   f"older than the loop start ({sum(earlier.values())} commits): "
                   "an earlier loop's history.")
    untimed = [r["session"] for r in records if r["duration_s"] is None]
    if untimed:
        out.append(f"No duration for: {', '.join(untimed)}.")
    return out


def _elapsed(seconds):
    return "-" if seconds is None else timefmt.elapsed(seconds)


def _agent(u):
    """The harness's own time for a usage total."""
    return _elapsed(u["duration_ms"] / 1000) if "duration_ms" in u else "-"


def _num(value, fmt="{:,}"):
    return "-" if value is None else fmt.format(value)


def text(data, now=None, tz=None):
    """The metrics as readable text tables; `now` and `tz` fix the clock, for tests."""
    head = ("cycle", "role", "session", "task", "outcome", "start", "time", "from",
            "commits", "agent", "turns", "in tok", "out tok", "cost", "credits")
    rows = []
    for r in data["sessions"]:
        u = r["usage"]
        rows.append((_num(r["cycle"], "{}"), r["role"], r["session"], r["task"] or "",
                     r["outcome"], timefmt.clock(r["start"], now, tz) if r["start"] else "-",
                     _elapsed(r["duration_s"]), r["times_from"] or "-", str(sum(r["commits"].values())),
                     _agent(u), _num(u.get("num_turns")), _num(u.get("input_tokens")),
                     _num(u.get("output_tokens")), _num(u.get("total_cost_usd"), "${:.2f}"),
                     _num(u.get("credits"), "{:.2f}")))
    lines = ["Sessions:"] + table([head] + rows)
    head = ("cycle", "role", "sessions", "time", "commits", "agent", "in tok", "out tok", "cost",
            "credits")
    rows = []
    for g in data["summary"]:
        u = g["usage"]
        time = _elapsed(g["duration_s"]) + (f" ({g['untimed']} untimed)" if g["untimed"] else "")
        rows.append((_num(g["cycle"], "{}"), g["role"], str(g["sessions"]), time,
                     str(g["commits"]), _agent(u),
                     _num(u.get("input_tokens")), _num(u.get("output_tokens")),
                     _num(u.get("total_cost_usd"), "${:.2f}"), _num(u.get("credits"), "{:.2f}")))
    lines += ["", "By cycle and role:"] + table([head] + rows)
    if data["notes"]:
        lines += ["", "Notes:"] + [f"- {n}" for n in data["notes"]]
    return "\n".join(lines)


def table(rows, indent="  "):
    """Rows of cells, left-aligned in columns two spaces apart."""
    widths = [max(len(str(c)) for c in col) for col in zip(*rows)]
    return [(indent + "  ".join(str(c).ljust(w) for c, w in zip(r, widths))).rstrip()
            for r in rows]
