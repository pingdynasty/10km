"""tenkm.dispatch: one Dispatcher pass (R136-R160).

It records the usage of agents that have exited, checks the budget (R375-R378),
holds the launches of a role whose agents keep dying soon after launch (R401),
starts the runs of due schedules (R414-R430), closes ended script runs (R427),
and notifies only fatal errors and a reached budget (R300), after the pass and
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
from .config import CODE_ROOT
from .launchers import process
from .locks import lock

# How a script run's runner (tenkm.schedrun) is started: from this 10km's code.
SCHEDRUN = ("import sys; sys.path.insert(0, sys.argv[1]); from tenkm import schedrun; "
            "sys.exit(schedrun.main(sys.argv[2:]))")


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
        self.streaks = {}  # role: its quick deaths, as held() found them (R401)

    def notice(self, title, body="", priority="default", key=None):
        self.notices.append((title, body, priority, key))

    # --- expiry ------------------------------------------------------------
    def expire_sessions(self):
        """R155-R159."""
        with msm.transaction(self.cfg.db) as m:
            active = m.list("session", '{"status": "active"}')
            limits = {r["name"]: r["timeout"] for r in m.list("schedule")}
        for s in active:
            if s["role"] == "operator":
                continue
            age = (self.now - parse_time(s["started_at"])).total_seconds()
            handle = s.get("handle")
            launcher = launchers.for_handle(handle) if handle else None
            if age > (limits.get(s.get("schedule")) or self.cfg.timeout(s["role"])):  # R430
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
        reset_launches(self.cfg)  # R401: these expiries are no quick deaths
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
                        if s.get("kind") != "script"  # no harness (R427)
                        and ((s["role"] == "operator" and s.get("handle"))
                             or (s["status"] != "active" and s["role"] != "operator"))]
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
                           "AND role != 'operator' AND kind IS NOT 'script'")[0]  # R427
        return active >= limit

    def quick_deaths(self, role):
        """R401: the role's latest quick deaths, newest first: sessions that expired
        within LAUNCH_FAIL_WINDOW seconds of their start, and failed launches
        (record_launch_failure; each counts once, as itself, not as its session).
        The first session that didn't die quickly (done, or lived longer, or still
        active past the window) ends the streak, and so does the operator's last
        stop of the agents or resume (reset_launches): what ended then or before
        isn't counted (a failed launch in the reset's own second is counted: it is
        stamped when it fails, and the reset is written before the loop resumes).
        Each is {"name": session or None, "ended", "error": the
        launch's error or None, "first": for a failed launch, the streak it extended
        (streak_id), so a streak outlasting KEPT_FAILURES keeps its notice key}."""
        window = self.cfg.int("LAUNCH_FAIL_WINDOW", 900)
        reset = launches_reset(self.cfg)
        failures = launch_failures(self.cfg, role)
        failed = {f["session"] for f in failures if f["session"]}
        where, arg = sessions_of(role)
        with msm.transaction(self.cfg.db) as m:
            rows = m.db.execute(
                f"SELECT name, status, started_at, ended_at FROM sessions WHERE {where} "
                "AND kind IS NOT 'script' ORDER BY started_at DESC, rowid DESC", (arg,)).fetchall()
        events = [(f["at"], None, f) for f in reversed(failures)] + \
                 [(parse_time(s["started_at"]), s, None) for s in rows if s["name"] not in failed]
        events.sort(key=lambda e: e[0], reverse=True)  # stable: ties keep this order
        streak = []
        for at, s, f in events:
            if f is not None:
                if reset is not None and at < reset:
                    break
                streak.append({"name": f["session"], "ended": at, "error": f["error"],
                               "first": f["first"], "failed": True})
                continue
            if s["status"] == "active":
                if (self.now - at).total_seconds() > window:
                    break  # a launch that outlived the window
                continue   # it may still die quickly (trial)
            # A row a crash or migration left without ended_at ended at its start.
            ended = parse_time(s["ended_at"] or s["started_at"])
            if s["status"] != "expired" or (reset is not None and ended <= reset) or \
                    (ended - at).total_seconds() > window:
                break
            streak.append({"name": s["name"], "ended": ended, "error": None, "first": None,
                           "failed": False})
        return streak

    def trial(self, role, after):
        """R401: the hold's trial launch: the active session of role started after
        `after` (the streak's newest death) that may still die quickly; or None when
        there is none, or when one of them has outlived LAUNCH_FAIL_WINDOW, which
        ends the trial (the role launches as usual)."""
        window = self.cfg.int("LAUNCH_FAIL_WINDOW", 900)
        where, arg = sessions_of(role)
        with msm.transaction(self.cfg.db) as m:
            rows = m.db.execute(f"SELECT name, started_at FROM sessions WHERE {where} "
                                "AND status = 'active' AND kind IS NOT 'script'",
                                (arg,)).fetchall()
        young = None
        for s in rows:
            started = parse_time(s["started_at"])
            if started <= after:
                continue
            if (self.now - started).total_seconds() > window:
                return None
            young = young or s["name"]
        return young

    def held(self, role):
        """R401: True while role's launches are held after LAUNCH_FAIL_LIMIT quick
        deaths in a row: for LAUNCH_BACKOFF seconds after the newest, doubling with
        each further one, up to LAUNCH_BACKOFF_MAX; then one trial launch, held
        again while it runs, until it outlives the window. The operator is notified
        once per streak (critical, R300)."""
        limit = self.cfg.int("LAUNCH_FAIL_LIMIT", 3)
        if limit <= 0:
            return False
        streak = self.streaks[role] = self.quick_deaths(role)
        # A schedule's ends in `:`, which names can't hold, so `ab` doesn't forget `ab-c`.
        prefix = f"launch-held-{role}:" if role.startswith("scheduled:") else f"launch-held-{role}-"
        label = f"schedule {role[len('scheduled:'):]}" if role.startswith("scheduled:") else role
        if len(streak) < limit:
            notify.forget(self.cfg, prefix)
            return False
        cap = self.cfg.int("LAUNCH_BACKOFF_MAX", 1800)
        wait = min(self.cfg.int("LAUNCH_BACKOFF", 180) * 2 ** min(len(streak) - limit, 32),
                   cap)
        retry = streak[0]["ended"] + timedelta(seconds=min(max(wait, 0), 10 ** 9))
        if self.now >= retry:
            trial = self.trial(role, streak[0]["ended"])
            if trial is None:
                return False
            log(f"launch {label} held: {len(streak)} quick deaths, trial {trial} running")
            return True
        newest = streak[0]
        when = f"{newest['ended']:%Y-%m-%dT%H:%M:%SZ}"
        if newest["failed"]:  # the cause is in the launch error, not an agent's log
            what = f"a launch that failed at {when}" + \
                (f" ({newest['name']})" if newest["name"] else "")
            advice = (f"The launch error: {newest['error'] or 'unknown'}. Check it, "
                      "and fix its cause.")
        else:
            what = newest["name"]
            advice = ("Check the agent's log and what it needs to start, such as its "
                      "credentials.")
        self.notice(f"{label} launches held: {len(streak)} quick deaths",
                    f"The last {len(streak)} {label} launches failed, or their sessions "
                    f"expired within {self.cfg.int('LAUNCH_FAIL_WINDOW', 900)} seconds of "
                    f"their launch (the newest: {what}). The Dispatcher holds {label} "
                    f"launches, for up to {cap} seconds after each quick death, then "
                    f"launches one at a time until one lives longer. {advice}", "critical",
                    key=prefix + streak_id(streak))  # the streak's first: once per streak
        log(f"launch {label} held: {len(streak)} quick deaths, retry after "
            f"{retry:%Y-%m-%dT%H:%M:%SZ}")
        return True

    def launch(self, role, schedule=None):
        """R148-R151, R325, R401; a schedule's prompt run (R422). Returns True if
        launched."""
        who = backoff_key(role, schedule)  # R401: a scheduled run's is its schedule's
        if self.at_agent_limit() or self.held(who):
            return False
        session = None
        for _ in range(3):
            try:
                session = sessions.create(self.cfg, role, schedule_arg(role, schedule),
                                          setup=self.setup)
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
        what = f"{role} session {name}" + (
            f" (schedule {schedule['name']})" if role == "scheduled" else "")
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
        """R417: record a schedule's run, once launched."""
        m.schedule_started(schedule["name"], name, self.now)

    def launch_script(self, role, schedule):
        """R426: a schedule's script run, as a session without worktrees, by
        tenkm.schedrun, as a process group whatever LAUNCHER is; not held by
        MAX_CONCURRENT_AGENTS or the launch backoff (R427). True if launched."""
        try:
            session = sessions.create(self.cfg, role, schedule_arg(role, schedule))
        except sessions.SessionError as e:
            if e.code != msm.EPERM:
                self.script_failed(schedule, f"{e.code} {e.message}")
            return False
        name, directory = session["name"], session["working_directory"]
        env = self.agent_env(name, "", "", directory)
        for k in ("PROMPT_FILE", "FIRST_MESSAGE"):
            env.pop(k, None)
        command = schedule["run"][len("script "):].strip()
        timeout = schedule.get("timeout") or self.cfg.timeout(role)
        log_path = os.path.join(directory, "agent.log")
        with msm.transaction(self.cfg.db) as m:
            m.session_update(name, {"handle": f"pending:{os.getpid()}"})
        try:
            handle = process.spawn([sys.executable, "-c", SCHEDRUN, CODE_ROOT, log_path,
                                    str(timeout), command], env["SCRATCH_DIR"], env, log_path)
        except Exception as e:  # a failed start must not stop the pass
            sessions.close(self.cfg, name)
            self.script_failed(schedule, str(e))
            return False
        with msm.transaction(self.cfg.db) as m:
            m.session_update(name, {"handle": handle})
            self.started(m, schedule, name)
        notify.forget(self.cfg, start_failed_key(schedule["name"]))
        log(f"launched {name} ({handle})")
        return True

    def script_failed(self, schedule, error):
        """R426: a script run that couldn't start waits for its next time rather than
        being retried every pass (with only `@cycles N`, which has none, it is retried);
        the operator is told once, until one starts."""
        name = schedule["name"]
        log(f"launch {name} failed: {error}")
        with msm.transaction(self.cfg.db) as m:
            row = m.get_row("schedule", name)
            m.schedule_set_due(name, cron.next_time(json.loads(row["times"]), row["timezone"],
                                                    self.now))
        self.notice(f"Schedule {name} couldn't start its script", f"{error}. It runs again "
                    "at its next time.", key=start_failed_key(name))

    def close_scripts(self):
        """R427: close the script runs that have ended. Closing stops what they left
        running (sessions.close_all), so a background child can't keep a schedule's
        run open."""
        try:
            with msm.transaction(self.cfg.db) as m:
                ended = [s for s in m.list("session", '{"closed": false, "kind": "script"}')
                         if s["status"] != "active"]
        except msm.MSMError as e:
            log(f"script runs not closed: {e.message}")
            return
        names = [s["name"] for s in ended]
        if names:
            try:
                sessions.close_all(self.cfg, names)
            except Exception as e:  # never stops the pass
                log(f"script runs not closed: {e}")

    def failed(self, role, error, session=None):
        """R401: record a failed launch, newer than the streak held() found, so it
        extends that streak (or starts one)."""
        record_launch_failure(self.cfg, role, error, session,
                              self.now if self.fixed else None,  # None: when it fails
                              streak_id(self.streaks.get(role) or []) or None)

    def prompt(self, role, session, schedule=None):
        """The common prompt and the role's; for a schedule's run, its prompt file
        (R422), relative to the central loop worktree, which must exist (OSError)."""
        parts = [f"Session: {session['name']}\nWorktrees: {session['working_directory']}\n"
                 f"Repos: {', '.join(self.cfg.repos())}\n"]
        loop = os.path.join(self.cfg.central, "loop")
        paths = [os.path.join(loop, "prompts", "common.md")]
        own = None
        if schedule is not None:
            own = os.path.join(loop, schedule["run"][len("prompt "):].strip())
            paths.append(own)
            if role == "scheduled":  # R428: what decides its turn next time (R325)
                parts.append(f"You are a run of the schedule {schedule['name']}. When you have "
                             "finished, put your report on your session: `msm session update "
                             "\"$LOOP_SESSION\" '{\"report\": \"...\"}'`.\n")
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
        """R418: an enabled schedule with `@cycles N` is due now once the loop's current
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

    def due_schedules(self, m, stopped):
        """R420, R325: the due schedules, in the order this pass tries them, as
        (schedule, whether it goes before the Curator). Due: enabled, due_at passed, no
        open run of it, and, for a prompt, the loop not stopped (R423). The longest
        overdue first, after those whose last run ended without a report, which go
        after the phase's role."""
        rows = []
        for s in m.list("schedule", '{"enabled": true}'):
            if not s["due_at"] or parse_time(s["due_at"]) > self.now:
                continue
            if m.one("SELECT 1 FROM sessions WHERE schedule = ? AND closed = 0", s["name"]):
                continue
            if stopped and not s["run"].startswith("script "):
                continue
            if not self.prompt_ready(s):
                continue
            rows.append((self.ended_without_report(m, s), s["due_at"], s["name"], s))
        return [(r[3], not r[0]) for r in sorted(rows, key=lambda r: r[:3])]

    def run_one(self, candidates):
        """R420: start the first of `candidates` that can start (one that can't, say
        held or at the agent limit, doesn't hold up the others); True once one has."""
        for schedule in candidates:
            if self.run_schedule(schedule):
                return True
        return False

    def prompt_ready(self, schedule):
        """R434: a prompt run waits, without a failed launch, until its file is in the
        central loop worktree (an operator session's, merged); the operator is told
        once (passive), and again only after the file has been there."""
        if not schedule["run"].startswith("prompt "):
            return True
        file = schedule["run"][len("prompt "):].strip()
        key = f"schedule-prompt-missing-{schedule['name']}:"  # `:` ends it (as start_failed_key)
        if os.path.isfile(os.path.join(self.cfg.central, "loop", file)):
            notify.forget(self.cfg, key)
            return True
        log(f"schedule {schedule['name']} waits: {file} is not in the curated loop worktree")
        self.notice(f"Schedule {schedule['name']} waits for its prompt",
                    f"{file} is not in central/loop yet. The schedule runs once a merged "
                    "session adds it.", "passive", key=key)
        return False

    @staticmethod
    def ended_without_report(m, schedule):
        """Whether the schedule's last run ended (done or expired) with no report on its
        session, so its next run waits its turn (R325)."""
        if not schedule["last_session"]:
            return False
        row = m.one("SELECT status, report FROM sessions WHERE name = ?", schedule["last_session"])
        return row is not None and row["status"] != "active" and not row["report"]

    def run_schedule(self, schedule):
        role = "auditor" if schedule["name"] == msm.AUDITOR else "scheduled"
        if schedule["run"].startswith("script "):
            return self.launch_script(role, schedule)
        return self.launch(role, schedule)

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
        self.close_scripts()
        budget.check(self.cfg, self.notice, log)  # R375: may stop the loop
        with msm.transaction(self.cfg.db) as m:
            loop = m.loop_get()
            self.cycles_due(m)
            due = self.due_schedules(m, loop["stopped"])
        if loop["stopped"]:  # R139; a due script still runs (R423)
            self.run_one(s for s, _ in due)
            return
        # R325: before the Curator, so one runs even at MAX_CONCURRENT_AGENTS=1
        started = self.run_one(s for s, first in due if first)
        self.launch("curator")
        if loop["phase"] == "plan":
            self.launch("planner")
        elif loop["phase"] == "execute":
            while self.launch("worker"):
                pass
        if not started:  # last, after a run without a report (R325)
            self.run_one(s for s, first in due if not first)

    def flush(self):
        for title, body, priority, key in self.notices:
            notify.send(self.cfg, title, body, priority, key)


def start_failed_key(name):
    """The notice key of a schedule's failed script start, ending in `:`, which names
    can't hold, so forgetting it (a prefix) forgets only this one."""
    return f"schedule-start-failed-{name}:"


def backoff_key(role, schedule):
    """R401: what a launch backoff streak is kept for: the role, or, for a run of a
    schedule other than the Auditor's, `scheduled:<schedule>`, so one broken schedule
    holds back only its own runs."""
    return f"scheduled:{schedule['name']}" if role == "scheduled" and schedule else role


def sessions_of(key):
    """The SQL condition and argument selecting a backoff key's sessions."""
    if key.startswith("scheduled:"):
        return "role = 'scheduled' AND schedule = ?", key[len("scheduled:"):]
    return "role = ?", key


def schedule_arg(role, schedule):
    """sessions.create's second argument for a schedule's run: its name for a
    scheduled session (R421); none for the Auditor and other roles."""
    return schedule["name"] if role == "scheduled" and schedule is not None else None


LAUNCH_RESET = "launch-reset.json"


def reset_launches(cfg, now=None):
    """R401: record that the operator stopped the agents or resumed the loop now, so
    sessions that ended until then count in no launch backoff streak."""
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


LAUNCH_FAILURES = "launch-failures.json"
KEPT_FAILURES = 100  # per role: more than any streak needs to reach LAUNCH_BACKOFF_MAX


def streak_id(streak):
    """R401: what names a streak (newest first), for its notice's key: its first
    quick death's session, or the time it failed; a failed launch that extended a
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


def launch_failures(cfg, role):
    """The recorded failed launches of role, oldest first, each {"at": datetime,
    "error", "session": name or None}; entries that can't be read are skipped."""
    out, kept = [], _read_failures(cfg).get(role)
    for f in kept if isinstance(kept, list) else []:
        try:
            out.append({"at": parse_time(f["at"]), "error": str(f.get("error") or ""),
                        "session": f.get("session") or None,
                        "first": str(f.get("first") or "") or None})
        except (TypeError, KeyError, ValueError, AttributeError):
            continue
    return out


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
