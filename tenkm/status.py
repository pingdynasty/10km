"""tenkm.status: the status report from the database and git (R10), as text or as
JSON (R394).

    collect(cfg, now)       the report's data: the JSON object of `10km status --json`
    text(data, tz)          that data as the text report of `10km status`
    report(cfg, now, tz)    text(collect(cfg, now), tz)

Times in the data are ISO 8601 UTC to the second, durations whole seconds; the
fields are documented in docs/usage.md ("Status as JSON"). FORMAT changes only when
a field is renamed, removed or changes meaning; new fields don't change it.
"""
import os

from . import budget, control, dispatch, gitutil, msm, runloop, timefmt, version
from .metrics import table

FORMAT = 1


def _pid(handle):
    """The pid of a process launcher's handle ("process:<pid>:<start>"), else None."""
    parts = (handle or "").split(":", 2)
    if len(parts) == 3 and parts[0] == "process" and parts[1].isdigit():
        return int(parts[1])
    return None


def _printable(text):
    """Text with "?" for each non-printable character but newlines (agent-written
    text must not reach the terminal as escapes)."""
    return "".join(c if c.isprintable() or c == "\n" else "?" for c in text)


# --- data ---------------------------------------------------------------------

def _loop(loop):
    return {"stopped": bool(loop["stopped"]), "reason": loop.get("reason") or None,
            "phase": loop["phase"], "cycle": loop["current_cycle"],
            "empty_cycles": loop.get("empty_cycles") or 0}


def _dispatcher(cfg, loop, now):
    """R337: the last Dispatcher pass, run-loop, and whether passes are overdue on
    a loop that isn't stopped."""
    beat = dispatch.last_heartbeat(cfg)
    pid = runloop.running(cfg)
    return {"last_pass": {"finished_at": timefmt.iso(beat.get("finished_at")),
                          "result": beat.get("result")} if beat else None,
            "run_loop": {"running": pid is not None, "pid": pid or None},
            "overdue": not loop["stopped"] and control.overdue(cfg, now),
            "interval_secs": _number(runloop.dispatch_interval(cfg))}


def _number(x):
    """An integral float as an int (60, not 60.0)."""
    return int(x) if float(x).is_integer() else x


def _budget(cfg):
    """R378, R379: None without a budget."""
    s = budget.state(cfg)
    if s is None:
        return None
    if "error" in s:
        return {"valid": False, "error": s["error"], "source": s["source"], "total": None,
                "spent": None, "unit": None, "percent": None, "dollars_not_counted": False}
    return {"valid": True, "error": None, "source": s["source"], "total": s["total"],
            "spent": s["spent"], "unit": s["unit"], "percent": s["percent"],
            "dollars_not_counted": bool(s["mixed"])}


def _cycle(cycle):
    if not cycle:
        return None
    return {"id": cycle["id"], "status": cycle["status"],
            "planned_at": timefmt.iso(cycle.get("planned_at")),
            "headline": cycle.get("headline") or None, "report": cycle.get("report") or None,
            "tasks": [{"id": t["id"], "shortname": t["shortname"], "status": t["status"],
                       "session": t.get("session") or None} for t in cycle["tasks"]]}


def _active(cfg, s, now):
    """R361: an active session's start, how long it has run, and its role's
    time-out (none for an operator's, R156)."""
    return {"name": s["name"], "role": s["role"], "cycle": s.get("cycle"),
            "started_at": timefmt.iso(s["started_at"]),
            "running_secs": timefmt.seconds(s["started_at"], now),
            "timeout_secs": None if s["role"] == "operator" else cfg.timeout(s["role"]),
            "handle": s.get("handle") or None, "pid": _pid(s.get("handle"))}


def _inactive(s):
    """R361: an inactive session's start, end and how long it ran (null without a
    readable end)."""
    ended = timefmt.parse(s.get("ended_at"))
    return {"name": s["name"], "role": s["role"], "cycle": s.get("cycle"),
            "status": s["status"], "started_at": timefmt.iso(s["started_at"]),
            "ended_at": timefmt.iso(ended),
            "ran_secs": None if ended is None else timefmt.seconds(s["started_at"], ended)}


def _repos(cfg):
    """Each repo's main branch and its latest commit."""
    rows = []
    for repo in cfg.repos():
        path = cfg.repo_path(repo)
        if not os.path.isdir(path):
            continue
        branch = gitutil.main_branch(cfg, repo)
        rc, out, _ = gitutil.run(path, "log", "-1", "--format=%h%x00%cI%x00%s", branch, "--")
        parts = out.split("\x00", 2) if rc == 0 else []
        if len(parts) == 3:
            rows.append({"name": repo, "branch": branch, "commit": parts[0],
                         "committed_at": timefmt.iso(parts[1]), "subject": parts[2].rstrip("\n")})
        else:
            rows.append({"name": repo, "branch": branch, "commit": None, "committed_at": None,
                         "subject": None})
    return rows


def collect(cfg, now=None):
    """The status report's data (R394); `now` fixes the clock, for tests."""
    now = (timefmt.parse(now) or timefmt.now()).replace(microsecond=0)
    with msm.reading(cfg.db) as m:  # no write lock (a report)
        loop = m.loop_get()
        try:
            cycle = m.cycle_get()
        except msm.MSMError:
            cycle = None
        active = m.list("session", '{"status": "active"}')
        inactive = [s for s in m.list("session", '{"closed": false}') if s["status"] != "active"]
        issues = m.list("issue", '{"status": "open"}')
        answered = m.list("issue", '{"status": "answered"}')
        audits = m.list("audit")
    escalations = sorted((i for i in issues if i["type"] == "escalation"),
                         key=lambda i: i["severity"] != "blocking")
    return {
        "format": FORMAT,
        "project": cfg.project_name,
        "generated_at": timefmt.iso(now),
        "version": version.info(),
        "loop": _loop(loop),
        "dispatcher": _dispatcher(cfg, loop, now),
        "budget": _budget(cfg),
        "cycle": _cycle(cycle),
        "sessions": {"active": [_active(cfg, s, now) for s in active],
                     "inactive": [_inactive(s) for s in inactive]},
        "escalations": [{"id": i["id"], "severity": i["severity"], "title": i["title"],
                         "assignee_role": i.get("assignee_role") or None,
                         "created_at": timefmt.iso(i["created_at"]),
                         "open_secs": timefmt.seconds(i["created_at"], now)}
                        for i in escalations],
        "backlog_open": sum(1 for i in issues if i["type"] == "backlog"),
        "answered": [{"id": i["id"], "type": i["type"], "title": i["title"],
                      "assigner_role": i.get("assigner_role") or None,
                      "answered_at": timefmt.iso(i.get("answered_at"))} for i in answered],
        "audits": {"count": len(audits),
                   "last_at": timefmt.iso(audits[-1]["created_at"]) if audits else None},
        "repos": _repos(cfg),
    }


# --- text ---------------------------------------------------------------------

def _duration(secs):
    return "?" if secs is None else timefmt.elapsed(secs)


def _limit(secs):
    return f"{secs // 3600}h" if secs >= 3600 and secs % 3600 == 0 else timefmt.elapsed(secs)


def _loop_line(loop):
    state = "stopped" + (f" ({loop['reason']})" if loop["reason"] else "") \
        if loop["stopped"] else "running"
    line = f"Loop: {state}, phase {loop['phase']}, cycle {loop['cycle']}"
    n = loop["empty_cycles"]
    if n > 0:
        line += f", {n} empty cycle{'s' if n != 1 else ''} in a row"
    return line


def _dispatcher_line(d, now, tz):
    beat = d["last_pass"]
    if beat:
        at = beat["finished_at"]
        line = (f"Dispatcher: last pass {timefmt.clock(at, now, tz)}, {timefmt.ago(at, now)}"
                f" ({beat['result'] or '?'})")
    else:
        line = "Dispatcher: no pass recorded"
    if d["run_loop"]["running"]:
        line += f"; run-loop running (pid {d['run_loop']['pid'] or '?'})"
    if d["overdue"]:
        line += (f"; OVERDUE (DISPATCH_INTERVAL {d['interval_secs']:g}s): "
                 "`10km start`, or check your scheduler")
    return line


def _budget_line(b):
    """R379, as tenkm.budget words it."""
    if b is None:
        return None
    if not b["valid"]:
        return budget.line({"error": b["error"], "source": b["source"]})
    return budget.line({"total": b["total"], "spent": b["spent"], "unit": b["unit"],
                        "percent": b["percent"], "mixed": b["dollars_not_counted"]})


def text(data, tz=None):
    """The text report of `data` (collect's), times in `tz` (default: the local
    zone). A session or an escalation shows when it started and how long it has
    lasted, R361, R395; an event (a plan, a pass, an answer, an audit) when it
    happened and how long ago."""
    now = data["generated_at"]

    def clock(t):
        return timefmt.clock(t, now, tz)

    def when(t):
        return f"{clock(t)}, {timefmt.ago(t, now)}"

    lines = [f"{data['project']} loop, {timefmt.stamp(now, tz)}", _loop_line(data["loop"]),
             _dispatcher_line(data["dispatcher"], now, tz)]
    spend = _budget_line(data["budget"])
    if spend:
        lines.append(spend)
    cycle = data["cycle"]
    if cycle:
        lines.append(f"\nCycle {cycle['id']} ({cycle['status']}, planned "
                     f"{when(cycle['planned_at'])}):")
        if cycle["headline"]:
            lines.append(f"  {cycle['headline']}")
        lines += table([(t["status"], t["shortname"], t["session"] or "")
                         for t in cycle["tasks"]])
        if cycle["report"]:
            lines.append(f"  Report: {cycle['report']}")
    active, inactive = data["sessions"]["active"], data["sessions"]["inactive"]
    lines.append(f"\nActive sessions: {len(active)}")
    lines += table([(s["name"], f"started {clock(s['started_at'])}",
                     f"running for {_duration(s['running_secs'])}"
                     + ("" if s["timeout_secs"] is None else f" of {_limit(s['timeout_secs'])}"),
                     f"pid {s['pid']}" if s["pid"] is not None else s["handle"] or "no handle")
                    for s in active])
    if inactive:
        lines.append(f"Waiting to be curated or closed: {len(inactive)}")
        lines += table([(s["name"], f"started {clock(s['started_at'])}",
                         f"ran {_duration(s['ran_secs'])}",
                         f"{s['status']} {timefmt.ago(s['ended_at'], now)}") for s in inactive])
    lines.append(f"\nOpen escalations: {len(data['escalations'])}")
    for i in data["escalations"]:
        lines.append(f"  [{i['severity']}] {i['title']}  -> {i['assignee_role'] or '?'}"
                     f"  raised {clock(i['created_at'])}, open for {_duration(i['open_secs'])}")
    lines.append(f"Open backlog items: {data['backlog_open']}")
    lines.append(f"Answered issues: {len(data['answered'])}")
    for i in data["answered"]:
        lines.append(f"  [{i['type']}] {i['title']}  -> {i['assigner_role'] or '?'}"
                     f"  answered {when(i['answered_at'])}")
    audits = data["audits"]
    lines.append(f"Audits: {audits['count']}"
                 + (f", last {when(audits['last_at'])}" if audits["last_at"] else ""))
    lines.append("")
    rows = [("Repository", "Branch", "Commit", "When", "Message")]
    for r in data["repos"]:
        rows.append((r["name"], r["branch"], r["commit"], timefmt.ago(r["committed_at"], now),
                     r["subject"]) if r["commit"] else
                    (r["name"], r["branch"], "-", "-", "(no commits)"))
    lines += table(rows, indent="")
    lines.append(f"\n{data['version']['text']}")
    return _printable("\n".join(lines))


def report(cfg, now=None, tz=None):
    """The status report as text; `now` and `tz` (default: the local zone) fix the
    clock, for tests."""
    return text(collect(cfg, now), tz)
