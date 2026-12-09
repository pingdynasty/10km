"""tenkm.msm: the loop state machine.

Manages only the database (SQLite). Every call runs in one transaction:

    from tenkm import msm
    with msm.transaction() as m:
        print(m.loop_get())

The rules (preconditions, side effects, phase transitions) live here, so the
CLI and ad-hoc scripts behave the same. `main()` is the `msm` command: JSON on
stdout, errors as JSON {"code", "message"} on stderr. Errors raise MSMError with
code 1 EINVAL, 2 EPERM or 3 ENOENT.
"""
import json
import os
import re
import secrets
import sqlite3
import string
import sys
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

from . import config, cron

EINVAL, EPERM, ENOENT = 1, 2, 3

# The fixed roles; each prompt schedule is a role too, named after it (R417), and a
# script schedule's runs have the role `script`.
ROLES = ("planner", "worker", "curator", "operator")
SCRIPT = "script"
ASSIGNEES = ("planner", "curator", "operator")  # and prompt schedules' roles (R417)
SCHEMA_VERSION = 5

SCHEMA = """
CREATE TABLE loop (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  current_cycle INTEGER NOT NULL,
  last_issue INTEGER NOT NULL DEFAULT 0,
  phase TEXT NOT NULL CHECK (phase IN ('plan','execute','curate')),
  stopped INTEGER NOT NULL,
  reason TEXT,
  updated_at TEXT NOT NULL);
CREATE TABLE sessions (
  name TEXT PRIMARY KEY,
  role TEXT NOT NULL,
  cycle INTEGER,
  status TEXT NOT NULL CHECK (status IN ('active','done','expired','cancelled')),
  handle TEXT,
  working_directory TEXT,
  kind TEXT CHECK (kind IN ('one_shot','interactive','script')),
  started_at TEXT NOT NULL,
  ended_at TEXT,
  closed INTEGER NOT NULL DEFAULT 0,
  cost_usd REAL,
  credits REAL,
  agent_log TEXT);
CREATE TABLE cycles (
  id INTEGER PRIMARY KEY,
  status TEXT NOT NULL CHECK (status IN ('open','closed')),
  planner_session TEXT,
  planned_at TEXT NOT NULL,
  headline TEXT,
  report TEXT,
  curator_session TEXT,
  curated_at TEXT);
CREATE TABLE tasks (
  id TEXT PRIMARY KEY,
  seq INTEGER NOT NULL,
  cycle INTEGER NOT NULL,
  shortname TEXT NOT NULL,
  instructions TEXT NOT NULL,
  branch TEXT NOT NULL,
  session TEXT,
  report TEXT,
  status TEXT NOT NULL CHECK (status IN ('waiting','active','done','expired','accepted','rejected')),
  created_at TEXT NOT NULL,
  started_at TEXT,
  done_at TEXT,
  curated_at TEXT);
CREATE TABLE issues (
  id INTEGER PRIMARY KEY,
  type TEXT NOT NULL CHECK (length(trim(type)) > 0),
  title TEXT NOT NULL,
  description TEXT,
  assigner_session TEXT,
  assigner_role TEXT NOT NULL,
  assignee_role TEXT,
  severity TEXT NOT NULL DEFAULT 'low' CHECK (severity IN ('low','high','blocking')),
  urgent_if TEXT,
  status TEXT NOT NULL CHECK (status IN ('open','answered','resolved')),
  branch TEXT,
  created_at TEXT NOT NULL,
  answered_at TEXT,
  resolved_at TEXT,
  resolution TEXT);
CREATE TABLE schedules (
  name TEXT PRIMARY KEY CHECK (name GLOB '[a-z]*' AND name NOT GLOB '*[^a-z0-9-]*'
         AND name NOT IN ('planner','worker','curator','operator','script','all')),
  times TEXT NOT NULL,
  timezone TEXT,
  run TEXT NOT NULL CHECK (run GLOB 'prompt ?*' OR run GLOB 'script ?*'),
  timeout INTEGER CHECK (timeout > 0),
  enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0,1)),
  due_at TEXT,
  last_session TEXT,
  created_at TEXT NOT NULL);
"""

# Per resource: table, key column, fields accepted on create and update.
RESOURCES = {
    "session": dict(table="sessions", key="name",
                    update=("handle", "working_directory", "status")),
    "task": dict(table="tasks", key="id",
                 update=("shortname", "instructions", "branch", "report", "status")),
    "cycle": dict(table="cycles", key="id", update=("headline", "report")),
    "issue": dict(table="issues", key="id",
                  create=("type", "title", "description", "assignee_role", "severity",
                          "urgent_if", "branch"),
                  required=("type", "title"),
                  update=("title", "description", "assignee_role", "severity",
                          "urgent_if", "status", "branch", "resolution")),
    "schedule": dict(table="schedules", key="name",
                     create=("name", "times", "run", "timezone", "timeout", "enabled"),
                     required=("name", "times", "run"),
                     update=("times", "timezone", "run", "timeout", "enabled")),
}
# A schedule's fields only msm and the Dispatcher set (R414).
SCHEDULE_STATE = ("name", "due_at", "last_session", "created_at")
SCHEDULE_NAME = re.compile(r"^[a-z][a-z0-9-]*$")
RESERVED = ROLES + (SCRIPT, "all")  # R414: its name is its runs' role; `all`: any, in filters
AUDITOR = "auditor"  # the built-in schedule (R414)
# msm init's auditor schedule: daily at 07:00 UTC.
AUDITOR_DEFAULT = {"times": ["0 7 * * *"], "timezone": None, "run": "prompt prompts/auditor.md"}

HIDDEN = {"seq"}
USERNAME = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
UNRESOLVED = ("open", "answered")
KINDS = ("one_shot", "interactive")  # operator sessions' kinds (R360); a script run's is script
ISSUE_STATUSES = ("open", "answered", "resolved")
ISSUE_TRANSITIONS = {("open", "answered"), ("open", "resolved"), ("answered", "resolved")}


class MSMError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def suffix():
    alphabet = string.ascii_lowercase + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(8))


def to_dict(row):
    if row is None:
        return None
    d = {k: row[k] for k in row.keys() if k not in HIDDEN}
    if "stopped" in d:
        d["stopped"] = bool(d["stopped"])
    if "closed" in d:
        d["closed"] = bool(d["closed"])
    if "times" in d and isinstance(d["times"], str):
        d["times"] = json.loads(d["times"])
    if "enabled" in d and d["enabled"] is not None:
        d["enabled"] = bool(d["enabled"])
    if "current_cycle" in d:
        d.pop("id", None)
    return d


def parse_json(text, kind=dict):
    try:
        value = json.loads(text)
    except (TypeError, json.JSONDecodeError) as e:
        raise MSMError(EINVAL, f"invalid JSON: {e}")
    if not isinstance(value, kind):
        raise MSMError(EINVAL, f"expected a JSON {kind.__name__}")
    return value


class MSM:
    """The state machine over an open transaction. caller is the caller's session
    name (LOOP_SESSION, R86), or None for the operator and the Dispatcher."""

    def __init__(self, db, caller=None):
        self.db = db
        self.caller = caller or None
        self.actions = []  # action log lines (R89), written after the commit

    # --- callers -----------------------------------------------------------
    def caller_session(self):
        if self.caller is None:
            return None
        return self.one("SELECT * FROM sessions WHERE name = ?", self.caller)

    def check_caller(self):
        """R87."""
        if self.caller is None:
            return
        s = self.caller_session()
        if s is None or s["closed"] or s["status"] in ("expired", "cancelled"):
            raise MSMError(EPERM, f"session {self.caller} is no longer active; stop")

    def is_agent(self):
        s = self.caller_session() if self.caller else None
        return s is not None and s["role"] != "operator"

    def check_loop_record(self):
        """R88. Call after check_caller."""
        if self.loop()["stopped"] and self.is_agent():
            raise MSMError(EPERM, "only the operator can change a stopped loop")

    def log(self, command, **detail):
        self.actions.append(json.dumps({"at": now(), "session": self.caller,
                                        "command": command, **detail}))

    def check_open(self, cycle_id):
        row = self.one("SELECT status FROM cycles WHERE id = ?", cycle_id)
        if row is not None and row["status"] == "closed":
            raise MSMError(EPERM, f"cycle {cycle_id} is closed and can't be changed")

    # --- helpers -----------------------------------------------------------
    def one(self, sql, *args):
        return self.db.execute(sql, args).fetchone()

    def loop(self):
        row = self.one("SELECT * FROM loop WHERE id = 1")
        if row is None:
            raise MSMError(ENOENT, "loop not initialised; run `msm init`")
        return row

    def set_loop(self, **fields):
        fields["updated_at"] = now()
        cols = ", ".join(f"{k} = ?" for k in fields)
        self.db.execute(f"UPDATE loop SET {cols} WHERE id = 1", tuple(fields.values()))

    def current_cycle(self):
        return self.one("SELECT * FROM cycles WHERE id = ?", self.loop()["current_cycle"])

    def get_row(self, res, key):
        spec = RESOURCES[res]
        row = self.one(f"SELECT * FROM {spec['table']} WHERE {spec['key']} = ?", key)
        if row is None:
            raise MSMError(ENOENT, f"{res} {key} not found")
        return row

    def update_row(self, res, key, fields):
        spec = RESOURCES[res]
        if not fields:
            return
        cols = ", ".join(f"{k} = ?" for k in fields)
        try:
            self.db.execute(f"UPDATE {spec['table']} SET {cols} WHERE {spec['key']} = ?",
                            (*fields.values(), key))
        except sqlite3.IntegrityError as e:
            raise MSMError(EINVAL, str(e))

    def task_for_session(self, name):
        row = self.one("SELECT * FROM tasks WHERE session = ?", name)
        if row is None:
            raise MSMError(ENOENT, f"no task for session {name}")
        return row

    def check_fields(self, data, allowed):
        bad = set(data) - set(allowed)
        if bad:
            raise MSMError(EINVAL, f"fields not allowed: {', '.join(sorted(bad))}")

    # --- init and loop -----------------------------------------------------
    def init(self):
        if self.one("SELECT name FROM sqlite_master WHERE name = 'loop'"):
            raise MSMError(EPERM, "database already exists")
        for statement in SCHEMA.split(";"):
            if statement.strip():
                self.db.execute(statement)
        self.db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        t = now()
        self.db.execute("INSERT INTO loop (id, current_cycle, last_issue, "
                        "phase, stopped, reason, updated_at) VALUES (1, 0, 0, 'curate', 1, NULL, ?)",
                        (t,))
        self.insert_schedule(dict(AUDITOR_DEFAULT, name=AUDITOR), t)  # R414
        return to_dict(self.loop())

    def loop_get(self):
        return to_dict(self.loop())

    def loop_start(self):
        self.check_caller()
        self.check_loop_record()
        if not self.loop()["stopped"]:
            raise MSMError(EPERM, "loop is not stopped")
        self.set_loop(stopped=0, reason=None, phase="plan")
        self.log("loop start")
        return to_dict(self.loop())

    def loop_resume(self):
        """Resume a stopped loop (R75, R313)."""
        self.check_caller()
        self.check_loop_record()
        loop = self.loop()
        if not loop["stopped"]:
            raise MSMError(EPERM, "loop is not stopped")
        self.check_no_blocking_escalation()
        self.set_loop(stopped=0, reason=None)
        self.log("loop resume")
        return to_dict(self.loop())

    def check_no_blocking_escalation(self):
        """R313: an open blocking issue assigned to the operator, whatever its type (R411)."""
        row = self.one("SELECT id FROM issues WHERE status = 'open' AND severity = 'blocking' "
                       "AND assignee_role = 'operator' ORDER BY id LIMIT 1")
        if row is not None:
            raise MSMError(EPERM, f"blocking operator escalation issue{row['id']} is open: "
                                  "answer it before resuming")

    def loop_stop(self, reason):
        """Stop the loop; the reason is required (R41, R76). A stopped loop is left as it
        is: the first stop's reason stands (R382)."""
        self.check_caller()
        if not isinstance(reason, str) or not reason.strip():
            raise MSMError(EINVAL, "loop stop: a reason is required")
        loop = self.loop()
        if loop["stopped"]:
            return to_dict(loop)
        self.set_loop(stopped=1, reason=reason)
        self.log("loop stop", reason=reason)
        return to_dict(self.loop())

    def loop_update(self, data):
        self.check_caller()
        self.check_loop_record()
        self.loop()
        self.check_fields(data, ("reason",))
        self.set_loop(**data)
        return to_dict(self.loop())

    # --- sessions ----------------------------------------------------------
    def active(self, role):
        return self.one("SELECT 1 FROM sessions WHERE role = ? AND status = 'active'", role)

    def pending_contributions(self):
        """Inactive operator sessions and prompt runs of schedules (R91); closed ones
        aren't (R120), and script runs have no work to merge (R419)."""
        return self.one("SELECT 1 FROM sessions WHERE role NOT IN ('planner', 'worker', 'curator', "
                        "'script') AND status != 'active' AND closed = 0 AND kind IS NOT 'script'")

    def session_create(self, role, username=None, root=None, kind=None):
        """R44; kind (R360): how an operator session's agent is launched, set here and
        never changed: one_shot, interactive, or None. A prompt schedule's run has the
        schedule's name as its role; a script schedule's has the role `script`, its
        schedule's name as the second argument (R417)."""
        self.check_caller()
        prompt_schedule = None
        if role not in ROLES and role != SCRIPT:
            prompt_schedule = self.one("SELECT * FROM schedules WHERE name = ?", role)
            if prompt_schedule is None or not prompt_schedule["run"].startswith("prompt "):
                raise MSMError(EINVAL, f"unknown role {role}: not a fixed role or a prompt "
                                       "schedule's")
        if (username is not None) != (role in ("operator", SCRIPT)):
            raise MSMError(EINVAL, "a username is required for, and only for, operator sessions, "
                                   "and a schedule's name for, and only for, script runs")
        if kind is not None and (role != "operator" or kind not in KINDS):
            raise MSMError(EINVAL, f"--kind is one of {', '.join(KINDS)}, for operator sessions only")
        loop = self.loop()
        stopped, phase, current = loop["stopped"], loop["phase"], loop["current_cycle"]
        cycle, task, schedule = None, None, None
        if role == "planner":
            if phase != "plan" or stopped or self.active("planner") or self.active("curator"):
                raise MSMError(EPERM, "planner needs phase = plan, not stopped, no active "
                                      "planner or curator")
            cur = self.current_cycle()
            cycle = current if cur and cur["status"] == "open" else current + 1
            base = f"cycle{cycle}-planner"
        elif role == "curator":
            if stopped or self.active("curator"):
                raise MSMError(EPERM, "curator needs not stopped and no active curator")
            if phase != "curate" and not self.pending_contributions():
                raise MSMError(EPERM, "curator needs phase = curate, or inactive operator "
                                      "or schedule work")
            cycle = current
            base = f"cycle{cycle}-curator"
        elif role == "worker":
            if phase != "execute" or stopped:
                raise MSMError(EPERM, "worker needs phase = execute, not stopped")
            task = self.one("SELECT * FROM tasks WHERE cycle = ? AND status = 'waiting' "
                            "ORDER BY seq LIMIT 1", current)
            if task is None:
                raise MSMError(EPERM, "no waiting task")
            cycle = current
            n = self.one("SELECT COUNT(*) FROM sessions WHERE role = 'worker' AND cycle = ?",
                         cycle)[0]  # closed ones included (R123)
            base = f"cycle{cycle}-worker{n + 1}"
        elif prompt_schedule is not None or role == SCRIPT:
            schedule = role if prompt_schedule is not None else username
            row = self.get_row("schedule", schedule)
            kind = "script" if row["run"].startswith("script ") else None
            if role == SCRIPT and kind is None:
                raise MSMError(EINVAL, f"{schedule} runs a prompt: its runs' role is {schedule}")
            if stopped and kind is None:  # R93, R418: a prompt runs only while the loop runs
                raise MSMError(EPERM, f"{role} ({schedule}) needs not stopped, no open "
                                      f"{schedule} session")
            if self.open_run(row):  # R417: its last_session
                raise MSMError(EPERM, f"{role} ({schedule}) needs no open {schedule} session")
            n = len(self.runs_of(schedule))
            base = f"schedule-{schedule}-{n + 1}"  # R122, R124: closed ones included
            cycle = current  # R417: the loop's cycle when it ran
        else:
            if not USERNAME.match(username):
                raise MSMError(EINVAL, "username must match [a-z0-9]+(-[a-z0-9]+)*")
            base = f"operator-{username}"
        name = f"{base}-{suffix()}"
        while self.one("SELECT 1 FROM sessions WHERE name = ?", name):
            name = f"{base}-{suffix()}"
        t = now()
        root = root or os.environ.get("LOOP_ROOT", "/loop")
        self.db.execute("INSERT INTO sessions (name, role, cycle, status, handle, "
                        "working_directory, kind, started_at) "
                        "VALUES (?, ?, ?, 'active', NULL, ?, ?, ?)",
                        (name, role, cycle, os.path.join(root, name), kind, t))
        if schedule is not None:  # R417: its run, open until closed
            self.update_row("schedule", schedule, {"last_session": name})
        if task is not None:
            self.db.execute("UPDATE tasks SET session = ?, started_at = ?, status = 'active' "
                            "WHERE id = ?", (name, t, task["id"]))
        self.log("session create", name=name, role=role, cycle=cycle, **({"kind": kind} if kind else {}))
        if task is not None:
            self.log("task claim", task=task["id"], worker=name)
        return to_dict(self.get_row("session", name))

    def runs_of(self, schedule):
        """R124: the names of a schedule's runs: sessions named
        `schedule-<schedule>-<n>-<random>`, closed ones included."""
        rows = self.db.execute("SELECT name FROM sessions WHERE name LIKE ?",
                               (f"schedule-{schedule}-%",)).fetchall()
        return [r["name"] for r in rows if schedule_of(r["name"]) == schedule]

    def open_run(self, schedule_row):
        """R417: the schedule's last run, if it isn't closed (its `last_session`)."""
        name = schedule_row["last_session"]
        row = name and self.one("SELECT closed FROM sessions WHERE name = ?", name)
        return bool(row) and not row["closed"]

    def session_status(self, name, status, reason=None):
        """done or expired; `reason`, why an expiry happened, goes to the action log (R89)."""
        if status not in ("done", "expired"):
            raise MSMError(EINVAL, "status must be done or expired")
        self.check_caller()
        s = self.get_row("session", name)
        if s["status"] == status:
            return to_dict(s)
        if s["status"] != "active" or s["closed"]:
            raise MSMError(EPERM, f"session {name} is {'closed' if s['closed'] else s['status']}")
        t = now()
        self.update_row("session", name, {"status": status, "ended_at": t})
        role = s["role"]
        self.log(f"session {status}", name=name, role=role, cycle=s["cycle"],
                 **({"reason": reason} if reason else {}))
        if role == "worker":
            changed = self.db.execute("UPDATE tasks SET status = ?, done_at = ? "
                                      "WHERE session = ? AND status = 'active'",
                                      (status, t, name)).rowcount
            if changed:
                self.log(f"task {status}", worker=name)
        # Phase transitions (R109-R111).
        loop, cur = self.loop(), self.current_cycle()
        is_open = cur is not None and cur["status"] == "open"
        if role == "planner" and status == "done" and loop["phase"] == "plan" and is_open:
            n = self.one("SELECT COUNT(*) FROM tasks WHERE cycle = ?", cur["id"])[0]
            self.set_loop(phase="execute" if n else "curate")
        elif role == "worker" and loop["phase"] == "execute":
            left = self.one("SELECT COUNT(*) FROM tasks WHERE cycle = ? "
                            "AND status IN ('waiting','active')", loop["current_cycle"])[0]
            if not left:
                self.set_loop(phase="curate")
        elif role == "curator" and status == "done" and loop["phase"] == "curate" and not is_open:
            self.set_loop(phase="plan")
        return to_dict(self.get_row("session", name))

    def session_update(self, name, data):
        self.check_caller()
        self.check_fields(data, RESOURCES["session"]["update"])
        self.get_row("session", name)
        status = data.pop("status", None)
        if data:
            self.update_row("session", name, data)
        if status is not None:
            return self.session_status(name, status)
        return to_dict(self.get_row("session", name))

    def session_keep(self, name, cost_usd=None, credits=None, agent_log=None):
        """Before closing (H1, H2): record a session's costs and, if given, its agent
        log, while its files still exist. A kept log is never replaced by none, so a
        rerun after a crash (the files gone) keeps it."""
        self.check_caller()
        s = self.get_row("session", name)
        if s["closed"]:
            return
        fields = {"cost_usd": cost_usd, "credits": credits}
        if agent_log is not None:
            fields["agent_log"] = agent_log
        self.update_row("session", name, fields)

    def session_close(self, name, cancelled=False):
        """Close a session (H1): its record stays, as history. An active session
        becomes expired, or cancelled (H6); a Worker's active task returns to waiting
        (R68). Closing a closed session changes nothing (H2). sessions.close keeps its
        costs and log first and removes its files before this."""
        self.check_caller()
        s = self.get_row("session", name)
        if s["closed"]:
            return to_dict(s)
        fields = {"closed": 1}
        if cancelled:
            if s["role"] != "operator":
                raise MSMError(EPERM, "only operator sessions can be cancelled")
            fields.update(status="cancelled", ended_at=now())   # R353: when it was cancelled
        elif s["status"] == "active":
            fields.update(status="expired", ended_at=now())
        if self.db.execute("UPDATE tasks SET status = 'waiting', session = NULL, started_at = NULL "
                           "WHERE session = ? AND status = 'active'", (name,)).rowcount:
            self.log("task returned", worker=name)
        self.update_row("session", name, fields)
        self.log("session close", name=name, role=s["role"], cycle=s["cycle"],
                 status=fields.get("status", s["status"]))
        return to_dict(self.get_row("session", name))

    def session_remove(self, name):
        """Delete a closed session's record (H10): the operator's, in person or through
        an operator session (R94, R107)."""
        self.check_caller()
        if self.caller is not None and self.caller_session()["role"] != "operator":
            raise MSMError(EPERM, "only the operator can remove a session's record")
        s = self.get_row("session", name)
        if not s["closed"]:
            raise MSMError(EPERM, f"session {name} is open: close it first")
        self.db.execute("DELETE FROM sessions WHERE name = ?", (name,))
        self.log("session remove", name=name, role=s["role"], cycle=s["cycle"])
        return {"removed": name}

    def session_discard(self, name):
        """Delete the record of a session whose creation failed (R131): it never ran,
        so it leaves no history."""
        self.db.execute("DELETE FROM sessions WHERE name = ?", (name,))

    # --- tasks -------------------------------------------------------------
    def task_update(self, task, data):
        self.check_caller()
        self.check_fields(data, RESOURCES["task"]["update"])
        self.check_open(task["cycle"])
        if data.get("status") in ("accepted", "rejected"):
            data["curated_at"] = now()
        self.update_row("task", task["id"], data)
        self.log("task update", task=task["id"], fields=sorted(data))
        return to_dict(self.get_row("task", task["id"]))

    def task_remove(self, task):
        self.check_caller()
        if task["cycle"] == self.loop()["current_cycle"]:
            raise MSMError(EPERM, "tasks of the current cycle cannot be removed")
        self.db.execute("DELETE FROM tasks WHERE id = ?", (task["id"],))
        self.log("task remove", task=task["id"])
        return {"removed": task["id"]}

    # --- cycles ------------------------------------------------------------
    def cycle_create(self, data):
        self.check_caller()
        self.check_fields(data, ("planner_session", "headline", "tasks"))
        tasks = data.get("tasks")
        if not isinstance(data.get("headline"), str) or not isinstance(tasks, list):
            raise MSMError(EINVAL, "cycle create needs headline and tasks")
        for t in tasks:
            if not isinstance(t, dict) or set(t) != {"shortname", "instructions", "branch"} \
                    or not all(isinstance(v, str) for v in t.values()):
                raise MSMError(EINVAL, "each task needs exactly shortname, instructions, branch")
        # R326: the setting as 10km reads it (config.json over the defaults), never
        # from the environment.
        settings = config.load()
        if settings.get("TENKM_STORE_ERROR"):  # the defaults apply; say so (R373)
            print(f"msm: warning: {settings['TENKM_STORE_ERROR']}: MAX_TASKS_PER_CYCLE "
                  "is its default", file=sys.stderr)
        limit = settings.int("MAX_TASKS_PER_CYCLE", 0)
        if limit > 0 and len(tasks) > limit:
            raise MSMError(EINVAL, f"a cycle has at most MAX_TASKS_PER_CYCLE = {limit} tasks, "
                                   f"not {len(tasks)}")
        loop = self.loop()
        if loop["phase"] != "plan":  # R69; also while stopped, so a Planner finishes (R380)
            raise MSMError(EPERM, "cycle create needs phase = plan")
        t = now()
        cur = self.current_cycle()
        if cur is not None and cur["status"] == "open":
            cycle_id = cur["id"]
            self.db.execute("DELETE FROM tasks WHERE cycle = ?", (cycle_id,))
            self.db.execute("UPDATE cycles SET planner_session = ?, planned_at = ?, headline = ? "
                            "WHERE id = ?", (data.get("planner_session"), t, data["headline"],
                                             cycle_id))
        else:
            cycle_id = loop["current_cycle"] + 1
            self.db.execute("INSERT INTO cycles (id, status, planner_session, planned_at, headline)"
                            " VALUES (?, 'open', ?, ?, ?)",
                            (cycle_id, data.get("planner_session"), t, data["headline"]))
            self.set_loop(current_cycle=cycle_id)
        for seq, task in enumerate(tasks):
            self.db.execute("INSERT INTO tasks (id, seq, cycle, shortname, instructions, branch, "
                            "status, created_at) VALUES (?, ?, ?, ?, ?, ?, 'waiting', ?)",
                            (str(uuid.uuid4()), seq, cycle_id, task["shortname"],
                             task["instructions"], task["branch"], t))
        self.log("cycle create", cycle=cycle_id, tasks=[t["shortname"] for t in tasks])
        return self.cycle_get(cycle_id)

    def cycle_curate(self, data):
        """R73, R81."""
        self.check_caller()
        self.check_fields(data, ("curator_session", "report", "tasks"))
        cur = self.current_cycle()
        if cur is None or cur["status"] != "open":
            raise MSMError(EPERM, "no open cycle")
        verdicts = data.get("tasks") or []
        if not isinstance(verdicts, list):
            raise MSMError(EINVAL, "tasks must be a list of {id, status}")
        t = now()
        for v in verdicts:
            if not isinstance(v, dict) or set(v) != {"id", "status"} \
                    or v["status"] not in ("accepted", "rejected"):
                raise MSMError(EINVAL, "each task verdict needs id and status accepted|rejected")
            task = self.get_row("task", v["id"])
            if task["cycle"] != cur["id"]:
                raise MSMError(EINVAL, f"task {v['id']} is not in cycle {cur['id']}")
            self.db.execute("UPDATE tasks SET status = ?, curated_at = ? WHERE id = ?",
                            (v["status"], t, v["id"]))
        self.db.execute("UPDATE cycles SET status = 'closed', curator_session = ?, report = ?, "
                        "curated_at = ? WHERE id = ?",
                        (data.get("curator_session"), data.get("report"), t, cur["id"]))
        self.log("cycle curate", cycle=cur["id"],
                 verdicts={v["id"]: v["status"] for v in verdicts})
        return self.cycle_get(cur["id"])

    def cycle_get(self, cycle_id=None):
        if cycle_id is None:
            cycle_id = self.loop()["current_cycle"]
        c = to_dict(self.get_row("cycle", int(cycle_id)))
        rows = self.db.execute("SELECT * FROM tasks WHERE cycle = ? ORDER BY seq", (c["id"],))
        c["tasks"] = [to_dict(r) for r in rows]
        return c

    def cycle_remove(self, cycle_id):
        self.check_caller()
        cycle_id = int(cycle_id)
        self.get_row("cycle", cycle_id)
        if cycle_id == self.loop()["current_cycle"]:
            raise MSMError(EPERM, "the current cycle cannot be removed")
        self.db.execute("DELETE FROM tasks WHERE cycle = ?", (cycle_id,))
        self.db.execute("DELETE FROM cycles WHERE id = ?", (cycle_id,))
        self.log("cycle remove", cycle=cycle_id)
        return {"removed": cycle_id}

    # --- issues ------------------------------------------------------------
    def create(self, res, data):
        self.check_caller()
        spec = RESOURCES[res]
        self.check_fields(data, spec["create"])
        missing = [f for f in spec["required"] if f not in data]
        if missing:
            raise MSMError(EINVAL, f"missing fields: {', '.join(missing)}")
        t = now()
        kind = data["type"]
        if not isinstance(kind, str) or not kind.strip():  # R84, R174: any label but empty
            raise MSMError(EINVAL, "an issue's type must be a non-empty string")
        self.check_assignee(data.get("assignee_role"))
        s = self.caller_session()
        issue_id = self.loop()["last_issue"] + 1  # R84, R409: never reused
        row = dict(data, id=issue_id, assigner_session=self.caller,
                   assigner_role=s["role"] if s else "operator", status="open", created_at=t)
        self.set_loop(last_issue=issue_id)
        cols = ", ".join(row)
        marks = ", ".join("?" for _ in row)
        try:
            self.db.execute(f"INSERT INTO {spec['table']} ({cols}) VALUES ({marks})",
                            tuple(row.values()))
        except sqlite3.IntegrityError as e:
            raise MSMError(EINVAL, str(e))
        self.log(f"{res} create", id=row["id"])
        return to_dict(self.get_row(res, row["id"]))

    def update(self, res, key, data):
        self.check_caller()
        self.check_fields(data, RESOURCES[res]["update"])
        row = self.get_row(res, key)
        if res == "cycle":
            self.check_open(key)
        if res == "issue" and "assignee_role" in data:
            self.check_assignee(data["assignee_role"])
        if res == "issue" and data.get("status") in ISSUE_STATUSES:
            if self.check_issue_status(row["status"], data["status"]):
                data[f"{data['status']}_at"] = now()
        self.update_row(res, key, data)
        self.log(f"{res} update", id=key, fields=sorted(data))
        return to_dict(self.get_row(res, key))

    def check_assignee(self, role):
        """R417: an issue is assigned to the Planner, the Curator, the operator or a
        prompt schedule's role (the Auditor's, say), or to no one; EINVAL otherwise."""
        if role is None or role in ASSIGNEES:
            return
        row = self.one("SELECT run FROM schedules WHERE name = ?", role) \
            if isinstance(role, str) else None
        if row is None or not row["run"].startswith("prompt "):
            raise MSMError(EINVAL, f"assignee_role {role!r}: assign an issue to "
                                   f"{', '.join(ASSIGNEES)} or a prompt schedule's role")

    def open_issues_for(self, name):
        return self.one("SELECT COUNT(*) FROM issues WHERE assignee_role = ? AND status = 'open'",
                        name)[0]

    @staticmethod
    def check_issue_status(old, new):
        """True if old -> new changes the status (R314, R318); EPERM if not allowed.
        Setting the current status again is a no-op, so a rerun is safe."""
        if old == new:
            return False
        if (old, new) not in ISSUE_TRANSITIONS:
            raise MSMError(EPERM, f"issue status cannot go from {old} to {new}")
        return True

    def remove(self, res, key):
        self.check_caller()
        row = self.get_row(res, key)
        if res == "issue" and row["status"] in UNRESOLVED:
            raise MSMError(EPERM, f"{row['status']} issues cannot be removed")
        spec = RESOURCES[res]
        self.db.execute(f"DELETE FROM {spec['table']} WHERE {spec['key']} = ?", (key,))
        self.log(f"{res} remove", id=key)
        return {"removed": key}

    # --- schedules (R414-R419) ----------------------------------------------
    @staticmethod
    def schedule_fields(data):
        """Check and convert a schedule's given fields for the database; EINVAL."""
        out = {}
        for k, v in data.items():
            try:
                if k == "times":
                    out[k] = json.dumps(cron.check_times(v))
                elif k == "timezone":
                    out[k] = cron.check_timezone(v)
                elif k == "run":
                    if not isinstance(v, str) or not any(
                            v.startswith(p) and v[len(p):].strip() for p in ("prompt ", "script ")):
                        raise ValueError("run is `prompt <file>` or `script <command>`")
                    out[k] = v
                elif k == "timeout":
                    if v is not None and (not isinstance(v, int) or isinstance(v, bool) or v <= 0):
                        raise ValueError("timeout is a number of seconds above 0, or null")
                    out[k] = v
                elif k == "enabled":
                    if not isinstance(v, bool):
                        raise ValueError("enabled is true or false")
                    out[k] = int(v)
                else:
                    out[k] = v
            except ValueError as e:
                raise MSMError(EINVAL, f"schedule {k}: {e}")
        return out

    @staticmethod
    def check_schedule_name(name):
        """R414: lower case, [a-z][a-z0-9-]*, not a fixed role or `script`: a prompt
        schedule's name is its runs' role, and their sessions are `schedule-<name>-<n>-...`."""
        if not isinstance(name, str) or not SCHEDULE_NAME.match(name):
            raise MSMError(EINVAL, "a schedule's name matches [a-z][a-z0-9-]*")
        if name in RESERVED:
            raise MSMError(EINVAL, f"{name} is reserved: {', '.join(RESERVED)} can't name a "
                                   "schedule")

    def insert_schedule(self, data, t):
        row = self.schedule_fields(data)
        times, zone = json.loads(row["times"]), row.get("timezone")
        row.update(due_at=cron.iso(cron.next_time(times, zone, cron.parse_iso(t))),  # 
                   created_at=t)
        try:
            self.db.execute(f"INSERT INTO schedules ({', '.join(row)}) VALUES "
                            f"({', '.join('?' for _ in row)})", tuple(row.values()))
        except sqlite3.IntegrityError as e:
            raise MSMError(EINVAL, str(e))

    def schedule_create(self, data):
        self.check_caller()
        spec = RESOURCES["schedule"]
        state = sorted(set(data) & set(SCHEDULE_STATE) - {"name"})
        if state:
            raise MSMError(EPERM, f"msm and the Dispatcher set {', '.join(state)}")
        self.check_fields(data, spec["create"])
        missing = [f for f in spec["required"] if f not in data]
        if missing:
            raise MSMError(EINVAL, f"missing fields: {', '.join(missing)}")
        name = data["name"]
        self.check_schedule_name(name)
        if self.one("SELECT 1 FROM schedules WHERE name = ?", name):
            raise MSMError(EPERM, f"schedule {name} exists")
        self.insert_schedule(data, now())
        self.log("schedule create", name=name)
        return to_dict(self.get_row("schedule", name))

    def schedule_update(self, name, data):
        self.check_caller()
        state = sorted(set(data) & set(SCHEDULE_STATE))
        if state:
            raise MSMError(EPERM, f"msm and the Dispatcher set {', '.join(state)}")
        self.check_fields(data, RESOURCES["schedule"]["update"])
        row = self.get_row("schedule", name)
        fields = self.schedule_fields(data)
        if fields.get("run", "").startswith("script ") and row["run"].startswith("prompt ") \
                and self.open_issues_for(name):  # R417: its role would go
            raise MSMError(EPERM, f"open issues are assigned to {name}: answer or reassign "
                                  "them before making it a script")
        t = now()
        # ; re-enabled, it waits for its next time, as a new one does
        if "times" in fields or "timezone" in fields or (fields.get("enabled") and not row["enabled"]):
            times = json.loads(fields.get("times", row["times"]))
            zone = fields["timezone"] if "timezone" in fields else row["timezone"]
            fields["due_at"] = cron.iso(cron.next_time(times, zone, cron.parse_iso(t)))
        if fields:
            self.update_row("schedule", name, fields)
        self.log("schedule update", name=name, fields=sorted(data))
        return to_dict(self.get_row("schedule", name))

    def schedule_due(self, name):
        """R414: due now; it runs once, when the run rules allow."""
        self.check_caller()
        row = self.get_row("schedule", name)
        if not row["enabled"]:
            raise MSMError(EPERM, f"schedule {name} is disabled")
        self.update_row("schedule", name, {"due_at": now()})
        self.log("schedule due", name=name)
        return to_dict(self.get_row("schedule", name))

    def schedule_remove(self, name):
        self.check_caller()
        self.get_row("schedule", name)
        if name == AUDITOR:  # R414
            raise MSMError(EPERM, "the auditor schedule can't be removed; disable it instead")
        if self.open_issues_for(name):  # R417
            raise MSMError(EPERM, f"open issues are assigned to {name}: answer, resolve or "
                                  "reassign them first")
        self.db.execute("DELETE FROM schedules WHERE name = ?", (name,))
        self.log("schedule remove", name=name)
        return {"removed": name}

    def schedule_started(self, name, at):
        """The Dispatcher, when it has launched a run (R416): the next due time from
        `times` after `at`, null with only `@cycles N`. `session create` set
        `last_session`; the run's time and cycle are its session's."""
        row = self.get_row("schedule", name)
        due = cron.next_time(json.loads(row["times"]), row["timezone"], at)
        self.update_row("schedule", name, {"due_at": cron.iso(due)})

    def cycle_at(self, at):
        """The loop's cycle at time `at`: the newest cycle planned then or before, 0
        before the first (R416)."""
        return self.one("SELECT COALESCE(MAX(id), 0) FROM cycles WHERE planned_at <= ?", at)[0]

    def schedule_set_due(self, name, at):
        """The Dispatcher: for `@cycles N` (R416), and after a script run that
        couldn't start (R419)."""
        self.update_row("schedule", name, {"due_at": cron.iso(at)})

    def list(self, res, filt=None):
        spec = RESOURCES[res]
        filt = parse_json(filt) if filt else {}
        cols = {r[1] for r in self.db.execute(f"PRAGMA table_info({spec['table']})")} - HIDDEN
        bad = set(filt) - cols
        if bad:
            raise MSMError(EINVAL, f"unknown filter fields: {', '.join(sorted(bad))}")
        where, args = [], []
        for k, v in filt.items():
            if v is None:
                where.append(f"{k} IS NULL")
            else:
                where.append(f"{k} = ?")
                args.append(int(v) if isinstance(v, bool) else v)
        sql = f"SELECT * FROM {spec['table']}"
        if where:
            sql += " WHERE " + " AND ".join(where)
        order = {"tasks": "cycle, seq", "sessions": "started_at"}.get(spec["table"], spec["key"])
        sql += f" ORDER BY {order}"
        rows = [to_dict(r) for r in self.db.execute(sql, args)]
        for r in rows:  # a kept agent log (H5) is read with `session get`, not listed
            r.pop("agent_log", None)
        return rows


RUN_NAME = re.compile(r"^schedule-([a-z][a-z0-9-]*)-([0-9]+)-[a-z0-9]{8}$")


def schedule_of(name):
    """The schedule a run's session name names (`schedule-<name>-<n>-<random>`, R122),
    or None."""
    m = RUN_NAME.match(name or "")
    return m.group(1) if m else None


def session_schedule(session):
    """The schedule a session is a run of (R417): any run's name is
    `schedule-<name>-<n>-<random>`, and a prompt schedule's role is its name (so an
    Auditor session from before schedules is the auditor's); else None."""
    return schedule_of(session["name"]) or (
        session["role"] if session["role"] not in ROLES + (SCRIPT,) else None)


def issue_id(text):
    """An issue's id from the command line: `12`, or `issue12` as text names it (R409)."""
    text = str(text).strip()
    if text.startswith("issue"):
        text = text[len("issue"):]
    if not (text.isascii() and text.isdigit()):
        raise MSMError(EINVAL, f"an issue id is a number, e.g. 12 or issue12, not {text!r}")
    return int(text)


def db_path():
    """The database path: MSM_DB (relative to LOOP_ROOT), or <LOOP_ROOT>/.10km/loop.db."""
    root = os.environ.get("LOOP_ROOT", "/loop")
    return os.path.join(root, os.environ.get("MSM_DB") or os.path.join(".10km", "loop.db"))


MIGRATES = 4  # the older version `10km init` migrates (tenkm.migrate)


def older_version_message(version):
    """R359: why a database of an older `version` is refused, and what to do."""
    text = (f"the database is version {version}, from an older 10km; this 10km needs "
            f"version {SCHEMA_VERSION}.")
    if version == MIGRATES:
        return (text + " Run this 10km's `10km init` to migrate it, once no agent session "
                "is active, or use the 10km it was created with.")
    return text + " Use the 10km it was created with."


def check_version(db):
    """H9, R359: refuse a database an older 10km created; `10km init` migrates version 4
    (tenkm.migrate), and nothing else does."""
    if not db.execute("SELECT name FROM sqlite_master WHERE name = 'loop'").fetchone():
        return
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version < SCHEMA_VERSION:
        raise MSMError(EPERM, older_version_message(version))


def connect(path=None, create=False):
    path = path or db_path()
    if not create and not os.path.exists(path):
        raise MSMError(ENOENT, f"no database at {path}")
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    db = sqlite3.connect(path, isolation_level=None, timeout=30)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA journal_mode = WAL")
    except sqlite3.Error:
        db.close()
        raise
    return db


@contextmanager
def reading(path=None):
    """Open the database and yield an MSM in one read-only DEFERRED transaction, for
    reports (`10km status`): it takes no write lock, so it never waits for, or holds
    up, a writer, and `PRAGMA query_only` refuses any write. Rolled back at the end."""
    db = connect(path or db_path())
    try:
        db.execute("PRAGMA query_only = ON")
        db.execute("BEGIN DEFERRED")
        try:
            check_version(db)
            yield MSM(db, os.environ.get("LOOP_SESSION"))
        finally:
            if db.in_transaction:  # never mask the error that ended it
                try:
                    db.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
    finally:
        db.close()


@contextmanager
def transaction(path=None, create=False, caller=None):
    """Open the database and yield an MSM in one IMMEDIATE transaction.

    caller defaults to LOOP_SESSION. Commits on success, rolls back on any
    exception, and appends the transaction's actions to the action log.
    """
    path = path or db_path()
    db = connect(path, create)
    m = None
    try:
        db.execute("BEGIN IMMEDIATE")
        check_version(db)
        m = MSM(db, caller if caller is not None else os.environ.get("LOOP_SESSION"))
        try:
            yield m
        except BaseException:
            db.execute("ROLLBACK")
            raise
        db.execute("COMMIT")
    finally:
        db.close()
    if m.actions:
        with open(action_log_path(path), "a") as f:
            f.write("".join(line + "\n" for line in m.actions))


def action_log_path(db=None):
    """The action log: MSM_LOG (relative to LOOP_ROOT), or actions.log next to the database."""
    if os.environ.get("MSM_LOG"):
        return os.path.join(os.environ.get("LOOP_ROOT", "/loop"), os.environ["MSM_LOG"])
    return os.path.join(os.path.dirname(os.path.abspath(db or db_path())), "actions.log")


USAGE = """usage: msm <command>
  init
  loop start|resume|get
  loop stop <reason>
  loop update <json>
  session create <role> [username] [--kind one_shot|interactive]
  session create script <schedule>
  session update <name> <json>
  session get <name>
  session list [filter]
  session done|expired <name>
  session remove <name>
  task get|remove <id> | --session <name>
  task update <id> | --session <name> <json>
  task list [filter]
  cycle create|curate <json>
  cycle get [id]
  cycle list [filter]
  cycle update <id> <json>
  cycle remove <id>
  issue create <json>
  issue get|remove <id>
  issue list [filter]
  issue update <id> <json>
  schedule create <json>
  schedule get|remove|due <name>
  schedule list [filter]
  schedule update <name> <json>

A filter is a JSON object of field values, e.g. answered issues raised by Planners:
  issue list '{"status":"answered","assigner_role":"planner"}'
An unknown field is EINVAL; an unknown value matches nothing. An issue's id is a
number (12; issue12 is taken too), its type any non-empty label.
Issue status goes open, answered, resolved, or open to resolved (R314, R318);
other changes are EPERM. msm sets assigner_session
and assigner_role from the caller's session (R317).
A schedule: {"name", "times": [...], "run": "prompt <file>" | "script <command>",
"timezone", "timeout", "enabled"}; times are 5-field cron expressions, @hourly,
@daily, @weekly, @monthly or "@cycles N". `schedule due` makes it due now. A prompt schedule's name is a role: its runs'
(session create <name>), and issues can be assigned to it."""


def run(m, argv):
    if not argv:
        raise MSMError(EINVAL, USAGE)
    res, verb, args = argv[0], (argv[1] if len(argv) > 1 else None), argv[2:]

    def need(n_min, n_max=None):
        n_max = n_min if n_max is None else n_max
        if not n_min <= len(args) <= n_max:
            raise MSMError(EINVAL, USAGE)

    if res == "init" and verb is None:
        return m.init()
    if res == "loop":
        if verb in ("start", "resume", "get"):
            need(0)
            return {"start": m.loop_start, "resume": m.loop_resume, "get": m.loop_get}[verb]()
        if verb == "stop":
            need(1)
            return m.loop_stop(args[0])
        if verb == "update":
            need(1)
            return m.loop_update(parse_json(args[0]))
    if res == "session":
        if verb == "create":
            kind = None
            if "--kind" in args:
                i = args.index("--kind")
                if i + 1 >= len(args):
                    raise MSMError(EINVAL, USAGE)
                kind, args = args[i + 1], args[:i] + args[i + 2:]
            need(1, 2)
            return m.session_create(*args, kind=kind)
        if verb == "update":
            need(2)
            return m.session_update(args[0], parse_json(args[1]))
        if verb == "get":
            need(1)
            return to_dict(m.get_row("session", args[0]))
        if verb == "list":
            need(0, 1)
            return m.list("session", *args)
        if verb in ("done", "expired"):
            need(1)
            return m.session_status(args[0], verb)
        if verb == "remove":
            need(1)
            return m.session_remove(args[0])
    if res == "task":
        if verb == "list":
            need(0, 1)
            return m.list("task", *args)
        if verb in ("get", "remove", "update"):
            if args[:1] == ["--session"]:
                need(2, 3)
                task, rest = m.task_for_session(args[1]), args[2:]
            else:
                need(1, 2)
                task, rest = m.get_row("task", args[0]), args[1:]
            if verb == "update":
                if len(rest) != 1:
                    raise MSMError(EINVAL, USAGE)
                return m.task_update(task, parse_json(rest[0]))
            if rest:
                raise MSMError(EINVAL, USAGE)
            return to_dict(task) if verb == "get" else m.task_remove(task)
    if res == "cycle":
        if verb in ("create", "curate"):
            need(1)
            data = parse_json(args[0])
            return m.cycle_create(data) if verb == "create" else m.cycle_curate(data)
        if verb == "get":
            need(0, 1)
            return m.cycle_get(*args)
        if verb == "list":
            need(0, 1)
            return m.list("cycle", *args)
        if verb == "update":
            need(2)
            return m.update("cycle", int(args[0]), parse_json(args[1]))
        if verb == "remove":
            need(1)
            return m.cycle_remove(args[0])
    if res == "schedule":
        if verb == "create":
            need(1)
            return m.schedule_create(parse_json(args[0]))
        if verb == "get":
            need(1)
            return to_dict(m.get_row("schedule", args[0]))
        if verb == "list":
            need(0, 1)
            return m.list("schedule", *args)
        if verb == "update":
            need(2)
            return m.schedule_update(args[0], parse_json(args[1]))
        if verb == "remove":
            need(1)
            return m.schedule_remove(args[0])
        if verb == "due":
            need(1)
            return m.schedule_due(args[0])
    if res == "issue":
        key = issue_id
        if verb == "create":
            need(1)
            return m.create(res, parse_json(args[0]))
        if verb == "get":
            need(1)
            return to_dict(m.get_row(res, key(args[0])))
        if verb == "list":
            need(0, 1)
            return m.list(res, *args)
        if verb == "update":
            need(2)
            return m.update(res, key(args[0]), parse_json(args[1]))
        if verb == "remove":
            need(1)
            return m.remove(res, key(args[0]))
    raise MSMError(EINVAL, USAGE)


def main(argv):
    if argv[:1] in ([], ["-h"], ["--help"]):
        print(USAGE)
        return 0
    try:
        with transaction(create=argv[:1] == ["init"]) as m:
            result = run(m, argv)
    except MSMError as e:
        print(json.dumps({"code": e.code, "message": e.message}), file=sys.stderr)
        return e.code
    except (ValueError, KeyError, TypeError, AttributeError, sqlite3.IntegrityError) as e:
        print(json.dumps({"code": EINVAL, "message": f"invalid input: {e!r}"}), file=sys.stderr)
        return EINVAL
    except sqlite3.Error as e:
        print(json.dumps({"code": EINVAL, "message": f"database error: {e}"}), file=sys.stderr)
        return EINVAL
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
