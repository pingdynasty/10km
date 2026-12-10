"""tenkm.dispatch: one Dispatcher pass (R136-R160).

It records the usage of agents that have exited, checks the budget (R375-R378),
holds the launches of a role whose launches or sessions keep failing (R401),
starts the runs of due schedules (R414-R418), and notifies only fatal errors and a reached budget (R300), after the pass and
outside the dispatch lock. Each pass records when it
ended and how in <state dir>/dispatch.json, the heartbeat `10km status` reports
(R337).
"""
import json
import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone

from . import budget, config, cron, launchers, msm, notify, sessions, usage
from .locks import lock


def parse_time(text):
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def log(message):
    print(f"{datetime.now().astimezone():%Y-%m-%d %H:%M:%S%z} {message}", flush=True)


class DatabaseUnreadable(Exception):
    """The database can't be read, or holds no loop record."""


class Pass:
    def __init__(self, cfg, now=None):
        self.cfg = cfg
        self.now = now or datetime.now(timezone.utc)
        self.fixed = now is not None  # a test's clock: failures are stamped with it
        self.launcher = launchers.get(cfg)
        self.notices = []
        self.setup = {}  # sessions.repo_setup, read by the pass's first launch
        self.streaks = {}  # role: its strikes, as held() found them (R401)

    def notice(self, title, body="", priority="default", key=None):
        self.notices.append((title, body, priority, key))

    # --- expiry ------------------------------------------------------------
    def expire_sessions(self):
        """R155-R159."""
        with msm.transaction(self.cfg.db) as m:
            active = m.list("session", '{"status": "active"}')
            limits = {r["name"]: r["timeout"] for r in m.list("schedule")}  # R417
        for s in active:
            if s["role"] == "operator":
                continue
            age = (self.now - parse_time(s["started_at"])).total_seconds()
            handle = s.get("handle")
            launcher = launchers.for_handle(handle) if handle else None
            if age > (limits.get(msm.session_schedule(s)) or self.cfg.timeout(s["role"])):  # R417
                stopped = launcher is not None and launcher.stop(self.cfg, handle)
                self.expire(s["name"], "timed out")
                if not stopped:
                    self.escalate_unstopped(s, handle, "timed out")
            elif launcher is not None and age > self.cfg.int("START_GRACE", 180) \
                    and launcher.alive(self.cfg, handle) is False:
                self.expire(s["name"], "not running")

    def stop_agents(self):
        """R336: stop the running agents of every session but operator sessions, and
        expire them. Waits for a pass in progress, so none launches meanwhile."""
        with lock(self.cfg, "dispatch"):
            with msm.transaction(self.cfg.db) as m:
                active = [s for s in m.list("session", '{"status": "active"}')
                          if s["role"] != "operator"]
            for s in active:
                handle = s.get("handle")
                launcher = launchers.for_handle(handle) if handle else None
                stopped = launcher is not None and launcher.stop(self.cfg, handle)
                self.expire(s["name"], "stopped by the operator")
                if not stopped:
                    self.escalate_unstopped(s, handle, "was stopped by the operator")
        return [s["name"] for s in active]

    def escalate_unstopped(self, s, handle, what):
        """R158."""
        with msm.transaction(self.cfg.db) as m:
            m.create("issue", {
                "type": "escalation",
                "title": f"Agent may still be running: {s['name']}",
                "description": f"Session {s['name']} {what} and was expired, but its "
                               f"launcher could not confirm the agent stopped (handle "
                               f"{handle}). Stop it by hand if it is still running.",
                "assignee_role": "operator", "severity": "high"})
        log(f"escalated {s['name']}: agent may still be running")

    def expire(self, name, why):
        """Mark a session expired, unless it finished or was closed meanwhile."""
        with msm.transaction(self.cfg.db) as m:
            row = m.one("SELECT status FROM sessions WHERE name = ?", name)
            if row is None or row["status"] != "active":
                return
            m.session_status(name, "expired", reason=why)
        log(f"expired {name} ({why})")

    # --- usage -------------------------------------------------------------
    def record_usage(self):
        """Record each finished session whose agent has exited, once, and each
        operator session whose launched agent has exited (M77). Never raises."""
        try:
            with msm.transaction(self.cfg.db) as m:
                done = [s for s in m.list("session", '{"closed": false}')
                        if (s["role"] == "operator" and s.get("handle"))
                        or (s["status"] != "active" and s["role"] != "operator")]
            seen = usage.recorded(self.cfg)
        except Exception as e:
            log(f"usage not recorded: {e}")
            return
        for s in done:
            if s["name"] in seen:
                continue
            handle = s.get("handle") or ""
            launcher = launchers.for_handle(handle) if handle else None
            if launcher is None and s["role"] == "operator":
                continue  # a launch in progress ("pending:"): removal records it
            try:
                if launcher is not None and launcher.alive(self.cfg, handle) is not False:
                    continue  # still writing its log, or can't tell: removal records it
            except Exception:
                continue
            usage.safe_record(self.cfg, s, log)

    # --- launching ---------------------------------------------------------
    def at_agent_limit(self):
        """R325: MAX_CONCURRENT_AGENTS of the Dispatcher's agents are active."""
        limit = self.cfg.int("MAX_CONCURRENT_AGENTS", 0)
        if limit <= 0:
            return False
        with msm.transaction(self.cfg.db) as m:
            active = m.one("SELECT COUNT(*) FROM sessions WHERE status = 'active' "
                           "AND role != 'operator'")[0]
        return active >= limit

    def strikes(self, role):
        """R401: the role's strikes in a row, newest first: its failed launches
        (record_launch_failure) and sessions that ended without being done, by when
        they ended, back to its newest done session or the last `10km resume`. Each is
        {"name": session or None, "ended", "error": a failed launch's or None,
        "first": the streak a failed launch extended (streak_id), or None}."""
        with msm.transaction(self.cfg.db) as m:
            return strikes(self.cfg, m.db, role)

    def held(self, role):
        """R401: True while role's launches are held: for LAUNCH_BACKOFF seconds after
        its newest strike, doubled for each earlier strike in a row (0: no hold). At
        LAUNCH_STRIKE_LIMIT strikes in a row (0: no limit) the loop is stopped, or, for
        a schedule's role, the schedule disabled, with a critical notice (R300)."""
        streak = self.streaks[role] = self.strikes(role)
        prefix = f"launch-held-{role}:"  # `:` ends a role, so `ab`'s are never `ab-c`'s
        if not streak:
            notify.forget(self.cfg, prefix)
            return False
        limit = self.cfg.int("LAUNCH_STRIKE_LIMIT", 8)
        if limit > 0 and len(streak) >= limit:
            self.struck_out(role, streak, f"{prefix}{streak_id(streak)}:{len(streak)}")
        retry = retry_at(self.cfg, streak)
        if retry is None or self.now >= retry:
            return False
        log(f"launch {role} held: {len(streak)} strikes, retry after "
            f"{retry:%Y-%m-%dT%H:%M:%SZ}")
        return True

    def struck_out(self, role, streak, key):
        """R401: LAUNCH_STRIKE_LIMIT strikes of role in a row: stop the loop, or disable
        the role's schedule, once for each streak and length (key), whether or not the
        notice is delivered (a schedule the operator enables again is disabled again
        only at its next strike); the notice is sent until delivered."""
        acted = struck_out_key(self.cfg, role) == key
        if acted and (key in notify._load(self.cfg) or any(n[3] == key for n in self.notices)):
            return  # done for this strike
        with msm.transaction(self.cfg.db) as m:
            schedule = m.one("SELECT enabled FROM schedules WHERE name = ?", role) is not None
            if not acted:
                if schedule:
                    m.schedule_update(role, {"enabled": False})
                else:
                    m.loop_stop(f"launch backoff: {len(streak)} strikes of {role} in a row")
        if not acted:
            record_struck_out(self.cfg, role, key)
            log(f"launch {role}: {len(streak)} strikes in a row; "
                + ("schedule disabled" if schedule else "loop stopped"))
        newest = streak[0]
        what = (f"The Dispatcher disabled the schedule {role}; enable it again once fixed."
                if schedule else "The Dispatcher stopped the loop; `10km resume` once fixed.")
        if newest["error"]:  # a failed launch: the cause is in its error
            cause = f"The newest, a launch, failed: {newest['error']}."
        else:
            cause = (f"The newest, {newest['name']}, ended without being done: check its "
                     "agent's log, and what the agent needs to start, such as its credentials.")
        self.notice(f"{role}: {len(streak)} strikes in a row",
                    f"The last {len(streak)} {role} launches failed, or their sessions ended "
                    f"without being done. {what} {cause}", "critical", key=key)

    def launch(self, role, schedule=None):
        """R148-R151, R325, R401; a schedule's prompt run (R418). Returns True if
        launched."""
        who = role  # R401: per role, a schedule's included
        if self.at_agent_limit() or self.held(who):
            return False
        session = None
        for _ in range(3):
            try:
                session = sessions.create(self.cfg, role, setup=self.setup)
                break
            except sessions.SessionError as e:
                if e.code == sessions.EAGAIN:
                    continue
                if e.code != msm.EPERM:
                    log(f"launch {role} failed: {e.code} {e.message}")
                    self.failed(who, e.message)
                return False
        if session is None:
            return False
        name, directory = session["name"], session["working_directory"]
        prompt_file = os.path.join(directory, "prompt.txt")
        try:
            text = self.prompt(role, session, schedule)
            with open(prompt_file, "w", encoding="utf-8") as f:
                f.write(text)
        except (OSError, ValueError) as e:
            log(f"launch {role} failed: prompt not written: {e}")
            self.failed(who, f"prompt not written: {e}", name)
            sessions.close(self.cfg, name)
            return False
        what = f"{role} session {name}"
        first_message = (f"You are the 10km {what}. Your worktrees are in "
                         f"{directory}. Read your instructions in {prompt_file} and follow them.")
        env = self.agent_env(name, prompt_file, first_message, directory)
        # If this pass dies after launching but before recording the real handle,
        # the pending handle makes the time-out report the session, not expire it.
        with msm.transaction(self.cfg.db) as m:
            m.session_update(name, {"handle": f"pending:{os.getpid()}"})
        try:
            handle = self.launcher.launch(self.cfg, session, role, env,
                                          os.path.join(directory, "agent.log"))
        except Exception as e:  # a launcher failure must not stop the pass
            log(f"launch {role} failed: {e}")
            self.failed(who, f"launcher: {e}", name)
            sessions.close(self.cfg, name)
            return False
        with msm.transaction(self.cfg.db) as m:
            m.session_update(name, {"handle": handle})
            if schedule is not None:
                self.started(m, schedule, name)
        log(f"launched {name} ({handle})")
        return True

    def started(self, m, schedule, name):
        """R416: record a schedule's run, once launched."""
        m.schedule_started(schedule["name"], self.now)

    def failed(self, role, error, session=None):
        """R401: record a failed launch, newer than the streak held() found, so it
        extends that streak (or starts one)."""
        record_launch_failure(self.cfg, role, error, session,
                              self.now if self.fixed else None,  # None: when it fails
                              streak_id(self.streaks.get(role) or []) or None)

    def prompt(self, role, session, schedule=None):
        """The common prompt and the role's; for a schedule's run, its prompt file
        (R418), relative to the central loop worktree, which must exist (OSError)."""
        parts = [f"Session: {session['name']}\nRole: {role}\n"
                 f"Worktrees: {session['working_directory']}\n"
                 f"Repos: {', '.join(self.cfg.repos())}\n"]
        loop = os.path.join(self.cfg.central, "loop")
        paths = [os.path.join(loop, "prompts", "common.md")]
        own = None
        if schedule is not None:
            own = os.path.join(loop, schedule["prompt"])
            paths.append(own)
        else:
            paths.append(os.path.join(loop, "prompts", f"{role}.md"))
        for path in paths:
            if path == own or os.path.exists(path):
                with open(path, encoding="utf-8", errors="replace") as f:
                    parts.append(f.read())
        return "\n".join(parts)

    def agent_env(self, name, prompt_file, first_message, directory=None):
        """An agent's environment (R384): the caller's, with PATH and loop.env's
        variables (config.launch_env), then the settings its prompt reads
        (config.shown_settings, as `10km config show` prints them), then the
        session's variables, SCRATCH_DIR the scratch directory in its session
        directory (default: the prompt file's). If loop.env can't be sourced, the agent gets none of it, so its
        gates fail closed (R392); that is logged."""
        base = {k: v for k, v in os.environ.items() if not k.startswith(("LOOP_SESSION", "TENKM_"))}
        code = os.path.join(self.cfg.central, "loop")  # the loop's own 10km, as for operators
        env, error = config.launch_env(self.cfg, base)
        if error:
            log(f"config error: {error}; {name} is launched without it, and its gates "
                "fail closed")
        env.update(config.shown_settings(self.cfg))
        for k in config.SESSION_VARS:
            env.pop(k, None)
        env.update(SESSION=name, LOOP_SESSION=name, PROMPT_FILE=prompt_file,
                   FIRST_MESSAGE=first_message, SCRATCH_DIR=sessions.ensure_scratch(
                       directory or os.path.dirname(prompt_file)),
                   LOOP_ROOT=self.cfg.root, MSM_DB=self.cfg.db,
                   MSM_LOG=self.cfg.action_log, USAGE_LOG=self.cfg.usage_log,
                   PYTHONPATH=os.pathsep.join(p for p in (code, env.get("PYTHONPATH")) if p))
        return env

    # --- schedules ---------------------------------------------------------
    def cycles_due(self, m):
        """R416: an enabled schedule with `@cycles N` is due now once the loop's current
        cycle is N past its last run's (its session's `cycle`; a session without one,
        the cycle when it started), or, without a last run, past the cycle when the
        schedule was created; unless it is due sooner already."""
        current = m.loop()["current_cycle"]
        for s in m.list("schedule", '{"enabled": true}'):
            n = cron.cycles(s["times"])
            if n is None or (s["due_at"] and parse_time(s["due_at"]) <= self.now):
                continue
            last = s["last_session"] and m.one(
                "SELECT cycle, started_at FROM sessions WHERE name = ?", s["last_session"])
            if last:
                base = last["cycle"] if last["cycle"] is not None else m.cycle_at(last["started_at"])
            else:
                base = m.cycle_at(s["created_at"])
            if current >= base + n:
                m.schedule_set_due(s["name"], self.now)

    def due_schedules(self, m):
        """R417, R325: the due schedules, in the order this pass tries them. Due: enabled, due_at passed, no
        open run of it, and its prompt file in the central loop worktree (R418). The longest
        overdue first; a failing schedule is held by the launch backoff (R401)."""
        rows = []
        for s in m.list("schedule", '{"enabled": true}'):
            if not s["due_at"] or parse_time(s["due_at"]) > self.now:
                continue
            if m.open_run(s):
                continue
            if not self.prompt_ready(s):
                continue
            rows.append((s["due_at"], s["name"], s))
        return [r[2] for r in sorted(rows, key=lambda r: r[:2])]

    def run_one(self, candidates):
        """R417: start the first of `candidates` that can start (one that can't, say
        held or at the agent limit, doesn't hold up the others); True once one has."""
        for schedule in candidates:
            if self.run_schedule(schedule):
                return True
        return False

    def prompt_ready(self, schedule):
        """R418: a prompt run starts only once its file is in the central loop worktree
        (a merged session added it); until then it stays due. Not a failed launch."""
        return os.path.isfile(os.path.join(self.cfg.central, "loop", schedule["prompt"]))

    def run_schedule(self, schedule):
        return self.launch(schedule["name"], schedule)  # R417: its name is its role

    # --- the pass ----------------------------------------------------------
    def check_database(self):
        """Raise DatabaseUnreadable unless the database opens and has a loop record."""
        try:
            with msm.transaction(self.cfg.db) as m:
                m.loop_get()
        except (sqlite3.DatabaseError, msm.MSMError) as e:
            raise DatabaseUnreadable(str(e)) from e

    def run(self):
        self.check_database()
        self.expire_sessions()
        self.record_usage()
        budget.check(self.cfg, self.notice, log)  # R375: may stop the loop
        with msm.transaction(self.cfg.db) as m:
            loop = m.loop_get()
            self.cycles_due(m)
            due = self.due_schedules(m)
        if loop["stopped"]:
            return
        self.run_one(due)  # R325: before the Curator, so one runs even at MAX_CONCURRENT_AGENTS=1
        self.launch("curator")
        if loop["phase"] == "plan":
            self.launch("planner")
        elif loop["phase"] == "execute":
            while self.launch("worker"):
                pass

    def flush(self):
        for title, body, priority, key in self.notices:
            notify.send(self.cfg, title, body, priority, key)


LAUNCH_RESET = "launch-reset.json"


def reset_launches(cfg, now=None):
    """R401: record that the loop was resumed (`10km resume`) now, which ends every
    launch backoff streak."""
    stamp = f"{now or datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ}"
    path = os.path.join(cfg.state_dir, LAUNCH_RESET)
    try:
        os.makedirs(cfg.state_dir, exist_ok=True)
        with open(path + ".new", "w", encoding="utf-8") as f:
            json.dump({"at": stamp}, f)
        os.replace(path + ".new", path)
    except OSError as e:
        log(f"launch backoff reset not recorded: {e}")


def launches_reset(cfg):
    """When reset_launches last ran, or None."""
    try:
        with open(os.path.join(cfg.state_dir, LAUNCH_RESET), encoding="utf-8") as f:
            return parse_time(json.load(f)["at"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


MAX_HOLD = 10 ** 9  # seconds: a longer hold would overflow a datetime


_READ = object()


def strikes(cfg, db, role, failures=None, reset=_READ):
    """R401: role's strikes in a row, newest first (Pass.strikes), from db, a
    connection to loop.db, read-only or not, whose rows are sqlite3.Row. failures
    (launch_failures(cfg, role)) and reset (launches_reset(cfg)) are read unless given."""
    reset = launches_reset(cfg) if reset is _READ else reset
    failures = launch_failures(cfg, role) if failures is None else failures
    failed = {f["session"] for f in failures}
    sessions, done = [], None
    for r in db.execute("SELECT name, status, started_at, ended_at FROM sessions "  # newest end
                        "WHERE role = ? AND status != 'active' ORDER BY "        # first; ties:
                        "COALESCE(ended_at, started_at) DESC, rowid DESC", (role,)):  # newest row
        if r["name"] in failed:
            continue
        ended = parse_time(r["ended_at"] or r["started_at"])
        if reset is not None and ended <= reset:
            break
        if r["status"] == "done":
            done = ended
            break
        sessions.append({"name": r["name"], "ended": ended, "error": None, "first": None})
    # A failed launch in the resume's own second, or the done session's, counts: it
    # is stamped when it fails, after them.
    fails = [{"name": f["session"], "ended": f["at"], "error": f["error"] or "unknown",
              "first": f["first"]} for f in failures
             if (reset is None or f["at"] >= reset) and (done is None or f["at"] >= done)]
    return sorted(fails + sessions, key=lambda d: d["ended"], reverse=True)  # stable


def retry_at(cfg, streak):
    """R401: when a streak's hold ends (LAUNCH_BACKOFF after its newest strike,
    doubled for each earlier one), or None without strikes or holds."""
    backoff = cfg.int("LAUNCH_BACKOFF", 30)
    if not streak or backoff <= 0:
        return None
    wait = min(backoff * 2 ** min(len(streak) - 1, 40), MAX_HOLD)
    return streak[0]["ended"] + timedelta(seconds=wait)


def backoff_state(cfg, db, now=None):
    """M118: each role with strikes in a row, by role: {role, strikes, held_until
    (ISO UTC while its launches are held, else null), limit (LAUNCH_STRIKE_LIMIT,
    null for none)}, for the Dispatcher's fixed roles and the schedules' roles. Reads
    loop.db through db and the launch records, once each; writes nothing."""
    now = now or datetime.now(timezone.utc)
    roles = set(config.ROLES) | {r[0] for r in db.execute("SELECT name FROM schedules")}
    reset, recorded = launches_reset(cfg), launch_failures_all(cfg)
    limit = cfg.int("LAUNCH_STRIKE_LIMIT", 8)
    out = []
    for role in sorted(roles):
        streak = strikes(cfg, db, role, recorded.get(role, []), reset)
        if not streak:
            continue
        retry = retry_at(cfg, streak)
        out.append({"role": role, "strikes": len(streak),
                    "held_until": f"{retry:%Y-%m-%dT%H:%M:%SZ}" if retry and now < retry else None,
                    "limit": limit if limit > 0 else None})
    return out
LAUNCH_STRUCK = "launch-struck.json"


def _read_struck(cfg):
    try:
        with open(os.path.join(cfg.state_dir, LAUNCH_STRUCK), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def struck_out_key(cfg, role):
    """R401: the key (streak and length) of role's streak that the Dispatcher last
    stopped the loop or disabled its schedule at, or None."""
    return _read_struck(cfg).get(role)


def record_struck_out(cfg, role, key):
    """R401: record that the Dispatcher acted at role's streak `key`. Only the
    Dispatcher writes it, under its lock. Never raises."""
    path = os.path.join(cfg.state_dir, LAUNCH_STRUCK)
    data = _read_struck(cfg)
    data[role] = key
    try:
        os.makedirs(cfg.state_dir, exist_ok=True)
        with open(path + ".new", "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(path + ".new", path)
    except OSError as e:
        log(f"launch backoff action not recorded: {e}")


LAUNCH_FAILURES = "launch-failures.json"
KEPT_FAILURES = 100  # per role: more than a streak needs to reach LAUNCH_STRIKE_LIMIT


def streak_id(streak):
    """R401: what names a streak (newest first), for its notice's key: its first
    strike's session, or the time it failed; a failed launch that extended a
    streak carries that streak's id ("first"). "" for none."""
    if not streak:
        return ""
    d = streak[-1]
    return d["first"] or d["name"] or f"failed-{d['ended']:%Y%m%dT%H%M%SZ}"


def record_launch_failure(cfg, role, error, session=None, now=None, first=None):
    """R401: record a failed launch of role, with its error, its session, if one
    was created, and the id of the streak it extends (streak_id), if any, so it
    counts in the role's streak. Never raises."""
    stamp = f"{now or datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ}"
    path = os.path.join(cfg.state_dir, LAUNCH_FAILURES)
    try:
        with lock(cfg, "launch-failures"):
            data = _read_failures(cfg)
            kept = data.get(role) if isinstance(data.get(role), list) else []
            kept.append({"at": stamp, "error": str(error)[:500], "session": session,
                         "first": first})
            data[role] = kept[-KEPT_FAILURES:]
            with open(path + ".new", "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(path + ".new", path)
    except OSError as e:
        log(f"launch failure not recorded: {e}")


def _read_failures(cfg):
    try:
        with open(os.path.join(cfg.state_dir, LAUNCH_FAILURES), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def launch_failures(cfg, role, data=None):
    """The recorded failed launches of role, oldest first, each {"at": datetime,
    "error", "session": name or None}; entries that can't be read are skipped.
    data: the records file as read (_read_failures), else it is read."""
    out, kept = [], (_read_failures(cfg) if data is None else data).get(role)
    for f in kept if isinstance(kept, list) else []:
        try:
            out.append({"at": parse_time(f["at"]), "error": str(f.get("error") or ""),
                        "session": f.get("session") or None,
                        "first": str(f.get("first") or "") or None})
        except (TypeError, KeyError, ValueError, AttributeError):
            continue
    return out


def launch_failures_all(cfg):
    """launch_failures for every role recorded, from one read of the file."""
    data = _read_failures(cfg)
    return {role: launch_failures(cfg, role, data) for role in data}


HEARTBEAT = "dispatch.json"


def record_heartbeat(cfg, started, result):
    """R337: write the pass's start and end times and result, atomically."""
    path = os.path.join(cfg.state_dir, HEARTBEAT)
    beat = {"started_at": started, "finished_at": f"{datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ}",
            "pid": os.getpid(), "result": result}
    try:
        os.makedirs(cfg.state_dir, exist_ok=True)
        with open(path + ".new", "w", encoding="utf-8") as f:
            json.dump(beat, f)
        os.replace(path + ".new", path)
    except OSError as e:
        log(f"heartbeat not recorded: {e}")


def last_heartbeat(cfg):
    """The last pass's heartbeat (a dict), or None if none was recorded."""
    try:
        with open(os.path.join(cfg.state_dir, HEARTBEAT), encoding="utf-8") as f:
            beat = json.load(f)
    except (OSError, ValueError):
        return None
    return beat if isinstance(beat, dict) else None


def refused_in_session(command):
    """`10km start` and `10km dispatch` act for the operator, not for a session: with
    LOOP_SESSION set, say so and return 1 (R384); else None."""
    session = os.environ.get("LOOP_SESSION")
    if not session:
        return None
    print(f"10km {command}: refused in session {session} (LOOP_SESSION is set): run it "
          f"from the operator's shell. {'run-loop' if command == 'start' else 'The Dispatcher'} "
          "acts for the operator, not for a session.", file=sys.stderr)
    return 1


def run_pass(cfg=None, now=None):
    """One Dispatcher pass. Returns an exit status."""
    os.environ.pop("LOOP_SESSION", None)  # the Dispatcher acts for the operator
    cfg = cfg or config.load()
    started = f"{datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ}"
    result = "failed"
    try:
        result = _pass(cfg, now)
        return 0
    finally:
        if result is not None:  # None: another pass holds the lock
            record_heartbeat(cfg, started, result)


def _pass(cfg, now):
    """The pass; returns its result for the heartbeat, None if another runs."""
    if cfg.get("TENKM_STORE_ERROR"):
        log(f"config error: {cfg['TENKM_STORE_ERROR']}")
    p = Pass(cfg, now)
    with lock(cfg, "dispatch", blocking=False) as locked:
        if not locked:
            return None
        if not os.path.exists(cfg.db):
            if os.path.isdir(cfg.central):
                p.notice("Loop database missing", f"No database at {cfg.db}, but the loop "
                         f"exists at {cfg.root}. Check MSM_DB.", "critical", key="db-missing")
                p.flush()
            return "no database"
        notify.forget(cfg, "db-missing")
        result = "ok"
        try:
            p.run()
            notify.forget(cfg, "db-unreadable")
        except (sqlite3.DatabaseError, DatabaseUnreadable) as e:  # other MSMErrors raise
            p.notice("Loop database unreadable", f"{cfg.db}: {e}. The Dispatcher starts "
                     "nothing until it can read the database.", "critical", key="db-unreadable")
            result = "database unreadable"
    p.flush()
    return result


def main(argv=None):
    return refused_in_session("dispatch") or run_pass()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
