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

FORMAT = 3  # 2: operator escalations by assignee (R411), other open issues by role and type;
#            3: schedules (R414) where audits were
# Free text agents, the operator or git wrote is cut to these characters, ending in
# CUT (R394), so the text report stays about a page and status.get small (M57).
LIMITS = {"reason": 120, "headline": 120, "report": 300, "shortname": 40, "title": 80,
          "subject": 72, "type": 40}
CUT = "..."


SEVERITIES = ("blocking", "high", "low")  # msm's, highest first
SHOWN = 4  # R394: the escalations and answered issues listed; the rest are counted


def _top(items, when):
    """(the SHOWN items of highest severity, the most recent `when` first; the rest
    counted by severity, {blocking, high, low})."""
    rank = {s: n for n, s in enumerate(SEVERITIES)}
    ordered = sorted(sorted(items, key=lambda i: i.get(when) or "", reverse=True),
                     key=lambda i: rank.get(i.get("severity"), len(SEVERITIES)))
    more = {s: 0 for s in SEVERITIES}
    for i in ordered[SHOWN:]:
        if i.get("severity") in more:
            more[i["severity"]] += 1
    return ordered[:SHOWN], more


def _other(issues):
    """R394: the open issues not assigned to the operator, counted by assignee role and
    type: [{assignee_role (null for none), type, count}], by role, then type."""
    counts = {}
    for i in issues:
        key = (i.get("assignee_role"), _cut(i["type"], "type"))
        counts[key] = counts.get(key, 0) + 1
    return [{"assignee_role": role, "type": kind, "count": n}
            for (role, kind), n in sorted(counts.items(), key=lambda kv: (kv[0][0] or "", kv[0][1]))]


def _cut(text, field):
    """`text` cut to LIMITS[field] characters with CUT at the end; None stays None."""
    limit = LIMITS[field]
    if not isinstance(text, str) or len(text) <= limit:
        return text
    return text[:limit - len(CUT)] + CUT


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
    return {"stopped": bool(loop["stopped"]), "reason": _cut(loop.get("reason") or None, "reason"),
            "phase": loop["phase"], "cycle": loop["current_cycle"]}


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
            "headline": _cut(cycle.get("headline") or None, "headline"),
            "report": _cut(cycle.get("report") or None, "report"),
            "tasks": [{"id": t["id"], "shortname": _cut(t["shortname"], "shortname"), "status": t["status"],
                       "session": t.get("session") or None} for t in cycle["tasks"]]}


def _active(cfg, s, now, limits=None):
    """R361: an active session's start, how long it has run, and its time-out: its
    schedule's `timeout`, else its role's, as the Dispatcher applies it (none for an
    operator's, R156)."""
    limit = (limits or {}).get(msm.session_schedule(s)) or cfg.timeout(s["role"])
    return {"name": s["name"], "role": s["role"], "cycle": s.get("cycle"),
            "started_at": timefmt.iso(s["started_at"]),
            "running_secs": timefmt.seconds(s["started_at"], now),
            "timeout_secs": None if s["role"] == "operator" else limit,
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
    """Each repo's curated branch and its latest commit."""
    rows = []
    for repo in cfg.repos():
        path = cfg.repo_path(repo)
        if not os.path.isdir(path):
            continue
        branch = gitutil.configured_branch(path) or ""  # "": not set (doctor fails)
        rc, out, _ = gitutil.run(path, "log", "-1", "--format=%h%x00%cI%x00%s", branch, "--") \
            if branch else (1, "", "")
        parts = out.split("\x00", 2) if rc == 0 else []
        if len(parts) == 3:
            rows.append({"name": repo, "branch": branch, "commit": parts[0],
                         "committed_at": timefmt.iso(parts[1]),
                         "subject": _cut(parts[2].rstrip("\n"), "subject")})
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
        schedules = m.list("schedule")
        last = {s["name"]: s for s in m.list("session")}  # R414: each one's last run
        runs = {s["name"]: last.get(s["last_session"]) for s in schedules}
        waiting = {s["name"]: m.open_issues_for(s["name"]) for s in schedules}
    mine = [i for i in issues if i.get("assignee_role") == "operator"]  # R411, as R313
    shown, more = _top(mine, "created_at")
    answers, answers_more = _top([i for i in answered if i.get("assigner_role") == "operator"],
                                 "answered_at")
    return {
        "format": FORMAT,
        "project": cfg.project_name,
        "generated_at": timefmt.iso(now),
        "version": {k: v for k, v in version.info().items() if k != "text"},
        "loop": _loop(loop),
        "dispatcher": _dispatcher(cfg, loop, now),
        "budget": _budget(cfg),
        "cycle": _cycle(cycle),
        "sessions": {"active": [_active(cfg, s, now, {r["name"]: r["timeout"] for r in schedules})
                                for s in active],
                     "inactive": [_inactive(s) for s in inactive]},
        # R394: the open escalations to the operator: the SHOWN of highest severity,
        # the most recent first; the rest counted by severity
        "escalations": [{"id": i["id"], "type": _cut(i["type"], "type"), "severity": i["severity"],
                         "title": _cut(i["title"], "title"),
                         "created_at": timefmt.iso(i["created_at"]),
                         "open_secs": timefmt.seconds(i["created_at"], now)} for i in shown],
        "escalations_more": more,
        "other_issues": _other(i for i in issues if i.get("assignee_role") != "operator"),
        # R394: the issues the operator raised that are answered, for the operator to
        # act on and resolve: as the escalations, by the most recent answer
        "answered": [{"id": i["id"], "type": _cut(i["type"], "type"), "severity": i["severity"],
                      "title": _cut(i["title"], "title"),
                      "answered_at": timefmt.iso(i.get("answered_at"))} for i in answers],
        "answered_more": answers_more,
        # R414: each schedule, when it is next due and its last run
        "schedules": [{"name": s["name"], "enabled": s["enabled"],
                       "due_at": timefmt.iso(s["due_at"]),
                       "last_at": timefmt.iso((runs[s["name"]] or {}).get("started_at")),
                       "last_status": (runs[s["name"]] or {}).get("status"),
                       "open_issues": waiting[s["name"]]} for s in schedules],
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
    return f"Loop: {state}, phase {loop['phase']}, cycle {loop['cycle']}"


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
    lasted, R361; an event (a plan, a pass, an answer, a schedule's run) when it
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
    sessions = data["sessions"]
    active, inactive = sessions["active"], sessions["inactive"]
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
                         s["status"]) for s in inactive])
    def more(counts):
        """R394: "  and 6 more: 2 blocking, 3 high, 1 low", or nothing."""
        n = sum(counts.values())
        return [f"  and {n} more: " + ", ".join(f"{counts[s]} {s}" for s in SEVERITIES
                                                if counts.get(s))] if n else []

    lines.append(f"\nOpen escalations to the operator: "
                 f"{len(data['escalations']) + sum(data['escalations_more'].values())}")
    for i in data["escalations"]:
        kind = "" if i["type"] == "escalation" else f" {i['type']}"
        lines.append(f"  issue{i['id']} [{i['severity']}{kind}] {i['title']}"
                     f"  raised {clock(i['created_at'])}, open for {_duration(i['open_secs'])}")
    lines += more(data["escalations_more"])
    other = data["other_issues"]
    lines.append(f"Other open issues: {sum(r['count'] for r in other)}")
    roles = []
    for r in other:
        if not roles or roles[-1][0] != r["assignee_role"]:
            roles.append((r["assignee_role"], []))
        roles[-1][1].append(f"{r['count']} {r['type']}")
    for role, counts in roles:
        lines.append(f"  {role or 'unassigned'}: {', '.join(counts)}")
    lines.append(f"Answered, for the operator to resolve: "
                 f"{len(data['answered']) + sum(data['answered_more'].values())}")
    for i in data["answered"]:
        lines.append(f"  issue{i['id']} [{i['severity']} {i['type']}] {i['title']}  answered {when(i['answered_at'])}")
    lines += more(data["answered_more"])
    lines.append(f"Schedules: {len(data['schedules'])}")
    for r in data["schedules"]:
        due = "disabled" if not r["enabled"] else \
            f"due {clock(r['due_at'])}" if r["due_at"] else "due after cycles"
        last = f", last {when(r['last_at'])} ({r['last_status'] or 'removed'})" \
            if r["last_at"] else ""
        waits = f"; {r['open_issues']} open issue(s) assigned, waiting" \
            if not r["enabled"] and r.get("open_issues") else ""
        lines.append(f"  {r['name']}: {due}{last}{waits}")
    lines.append("")
    rows = [("Repository", "Branch", "Commit", "When", "Message")]
    for r in data["repos"]:
        rows.append((r["name"], r["branch"], r["commit"], timefmt.ago(r["committed_at"], now),
                     r["subject"]) if r["commit"] else
                    (r["name"], r["branch"] or "-", "-", "-",
                     "(no commits)" if r["branch"] else "(tenkm.curatedBranch not set)"))
    lines += table(rows, indent="")
    lines.append(f"\n{version.text(data['version'])}")
    return _printable("\n".join(lines))


def report(cfg, now=None, tz=None):
    """The status report as text; `now` and `tz` (default: the local zone) fix the
    clock, for tests."""
    return text(collect(cfg, now), tz)
