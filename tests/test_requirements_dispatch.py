"""Requirements on sessions, the Dispatcher, session time-out and resume not
covered elsewhere."""
import fcntl
import json
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from io import StringIO
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: E402  (test config, no caller env: tests/testenv.py)
from testenv import BIN, SUFFIX, wait_for  # noqa: E402
from test_curate_scripts import CurateScriptCase  # noqa: E402
from test_loop import LoopCase  # noqa: E402
from test_scripts import ScriptCase  # noqa: E402
from tenkm import dispatch, loopdata, msm, sessions  # noqa: E402


@testenv.slow
class TestSessionScriptRules(ScriptCase):
    def test_creation_waits_for_the_session_lock(self):  # R128
        state = os.path.join(self.loop.root, ".10km")
        os.makedirs(state, exist_ok=True)
        with open(os.path.join(state, "session.lock"), "w") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            p = subprocess.Popen([os.path.join(BIN, "session"), "operator", "mars"],
                                 env=self.loop.env, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
            self.addCleanup(p.kill)
            time.sleep(1)
            self.assertIsNone(p.poll())  # blocked on the lock
            self.assertEqual(self.loop.sessions(), [])
        self.assertEqual(p.wait(timeout=testenv.DEADLINE), 0)
        self.assertEqual([s["role"] for s in self.loop.sessions()], ["operator"])

    def test_done_or_expired_sessions_are_inactive(self):  # R120
        self.loop.start()
        op = self.loop.session("operator", "mars")["name"]
        self.assertError(self.loop.run("session", "curator"), 2)  # active: not curatable
        self.loop.msm("session", "expired", op)
        self.loop.session("curator")  # expired counts as inactive work to curate

    def test_operator_sessions_are_interactive_or_one_shot(self):  # R127
        agent = 'printf "%s|%s" "${ONE_SHOT-}" "${FIRST_MESSAGE-}" > "../$SESSION.out"'
        seen = []
        for message in ([], ["--", "do", "this"]):
            p = self.loop.run("10km", "session", "start", "mars", *message,
                              env={"OPERATOR_AGENT": agent})
            self.assertExit(p, 0)
            name = p.stdout.split()[1]
            with open(os.path.join(self.loop.root, name, f"{name}.out")) as f:
                seen.append(f.read().split("|", 1))
        self.assertEqual([one_shot for one_shot, _ in seen], ["", "1"])
        for _, first_message in seen:
            self.assertIn("prompts/session.md", first_message)
        self.assertNotIn("do this", seen[0][1])
        self.assertIn("do this", seen[1][1])

    def test_sessions_not_launched_by_the_dispatcher_have_no_handle(self):  # R160
        self.loop.start()
        names = [self.loop.session("operator", "mars")["name"],
                 self.loop.session("planner")["name"]]
        self.loop.ok("dispatch", env={"START_GRACE": "0"})
        for name in names:
            s = self.loop.msm("session", "get", name)
            self.assertEqual((s.get("handle"), s["status"]), (None, "active"))


class TestDispatchRules(ScriptCase):
    def test_run_loop_dispatches_every_interval(self):  # R136
        """Each pass logs when it starts: passes keep coming, at least the interval
        apart. Waits on the passes, so a loaded host only makes it slower."""
        log = os.path.join(self.tmp, "passes.log")
        fake = os.path.join(self.loop.central, "loop", "bin", "dispatch")
        with open(fake, "w") as f:
            f.write(f"#!{sys.executable}\nimport time\n"
                    f"with open({log!r}, 'a') as f:\n    f.write(f'{{time.time()}}\\n')\n")
        os.chmod(fake, 0o755)
        self.loop.set(DISPATCH_INTERVAL="0.2")  # config.json: the environment sets none
        p = subprocess.Popen([os.path.join(BIN, "run-loop")], start_new_session=True,
                             env=self.loop.env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        def passes():
            try:
                with open(log) as f:
                    return [float(t) for t in f.read().split()]
            except (OSError, ValueError):  # not written yet, or mid-write
                return []
        try:
            self.assertTrue(testenv.wait_for(lambda: len(passes()) >= 3, interval=0.05))
        finally:
            p.kill()  # this run-loop only; its passes exit by themselves
            p.wait()
        starts = passes()
        gaps = [b - a for a, b in zip(starts, starts[1:])]
        self.assertGreaterEqual(min(gaps), 0.2, gaps)  # sleeps the interval between passes

    @testenv.slow
    def test_done_auditor_gets_a_curator_in_the_execute_phase(self):  # R140
        self.loop.start()
        self.loop.plan("a")
        auditor = self.loop.session("auditor")["name"]
        self.loop.done(auditor)
        self.dispatch(MAX_CONCURRENT_AGENTS="1")  # the Curator only
        self.assertEqual(self.loop.msm("loop", "get")["phase"], "execute")
        self.assertEqual(len(self.loop.active("curator")), 1)

    @testenv.slow
    def test_curate_phase_launches_a_curator_without_waiting(self):  # R143 R167 R122
        self.loop.start()
        self.loop.plan()  # an empty cycle goes straight to curate
        self.assertEqual(self.loop.msm("loop", "get")["phase"], "curate")
        self.loop.session("operator", "mars")
        self.loop.session("auditor")
        self.dispatch()
        [curator] = self.loop.active("curator")
        self.assertRegex(curator["name"], rf"^cycle1-curator-{SUFFIX}$")
        self.assertTrue(curator["handle"].startswith("process:"))
        self.assertEqual(self.loop.active("planner") + self.loop.active("worker"), [])

    @testenv.slow
    def test_operator_sessions_never_time_out(self):  # R156
        self.loop.start()
        op = self.loop.session("operator", "mars")["name"]
        for _ in range(2):
            self.dispatch(SESSION_TIMEOUT="-1", OPERATOR_TIMEOUT="-1")
        self.assertEqual(self.loop.msm("session", "get", op)["status"], "active")
        self.assertFalse(any(op in i["title"] for i in self.loop.msm("issue", "list")))
        self.assertTrue(any(s["status"] == "expired" for s in self.loop.sessions("planner")))


@testenv.slow
class TestLaunching(LoopCase):
    def test_taken_branch_name_is_tried_three_times(self):  # R148 R149
        self.start_loop()
        real = sessions.create
        calls = []

        def taken(times):
            def create(cfg, role, username=None, setup=None):
                calls.append(role)
                if len(calls) <= times:
                    raise sessions.SessionError(sessions.EAGAIN, "taken")
                return real(cfg, role, username, setup)
            return create

        with mock.patch.object(sessions, "create", taken(3)):
            self.assertFalse(dispatch.Pass(self.cfg).launch("curator"))
        self.assertEqual(calls, ["curator"] * 3)
        calls.clear()
        with mock.patch.object(sessions, "create", taken(2)):
            self.assertTrue(dispatch.Pass(self.cfg).launch("curator"))
        self.assertEqual(len(calls), 3)

    def test_launcher_is_configured_for_the_loop(self):  # R152
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        package = os.path.join(tmp, "tenkm_test_launchers")
        os.makedirs(package)
        open(os.path.join(package, "__init__.py"), "w").close()
        with open(os.path.join(package, "fake.py"), "w") as f:
            f.write("def launch(cfg, session, role, env, log_path):\n"
                    "    return 'fake:' + role\n"
                    "def alive(cfg, handle):\n    return True\n"
                    "def stop(cfg, handle):\n    return True\n")
        sys.path.insert(0, tmp)
        self.addCleanup(sys.path.remove, tmp)
        self.addCleanup(sys.modules.pop, "tenkm_test_launchers.fake", None)
        self.addCleanup(sys.modules.pop, "tenkm_test_launchers", None)
        self.start_loop()
        dispatch.run_pass(self.reload(LAUNCHER="tenkm_test_launchers.fake"))
        with self.m() as m:
            [curator] = [s for s in m.list("session") if s["role"] == "curator"]
        self.assertEqual(curator["handle"], "fake:curator")


@testenv.slow
class TestCuratorCrash(CurateScriptCase):
    def test_a_pass_cut_short_is_redone_by_the_next_curator(self):  # R164 R165
        planner, (w1,) = self.cycle(("a.txt", "a"))
        before = self.main("project")
        first = self.curator()
        self.step_ok(first, "select")
        self.step_ok(first, "merge", planner, w1)
        self.loop.msm("session", "expired", first)
        self.assertEqual(self.main("project"), before)
        second = self.curator()
        self.assertEqual({s["name"] for s in self.step_ok(second, "select")}, {planner, w1})
        self.step_ok(second, "merge", planner, w1)
        self.step_ok(second, "publish", "--report", "r", "--accepted", w1)
        self.assertEqual(self.central("project", "a.txt"), "a")
        self.loop.msm("session", "expired", second)
        published = (self.main("loop"), self.main("project"))
        third = self.curator()
        self.assertEqual(self.step_ok(third, "select"), [])
        self.step_ok(third, "merge")
        self.step_ok(third, "publish")
        self.assertEqual((self.main("loop"), self.main("project")), published)
        self.assertEqual(self.tasks()[w1], "accepted")


class TestLoopControl(ScriptCase):
    """`10km start|pause|resume|stop` and the Dispatcher heartbeat."""

    settings = {"DISPATCH_INTERVAL": "1"}

    def runner(self):
        """The running run-loop's pid, or None."""
        from tenkm import config, runloop
        return runloop.running(config.load(self.loop.root))

    def setUp(self):
        super().setUp()
        self.addCleanup(self.kill_runner)

    def kill_runner(self):
        pid = self.runner()  # from the run-loop lock this test's loop holds
        if pid and pid > 1:
            os.kill(pid, signal.SIGKILL)

    def heartbeat(self):
        return testenv.read(os.path.join(self.loop.root, ".10km", "dispatch.json"))

    @testenv.slow
    def test_start_runs_one_run_loop_and_stop_ends_it(self):  # R331 R332 R335
        self.loop.start()
        self.loop.msm("loop", "stop", "operator")
        p = self.loop.run("10km", "start")
        self.assertExit(p, 0)
        self.assertIn("run-loop started", p.stdout)
        self.assertFalse(self.loop.msm("loop", "get")["stopped"])  # resumed
        pid = self.runner()
        self.assertTrue(pid)       # start returns once run-loop holds its lock and has logged
        self.assertIn("run-loop started", testenv.read(os.path.join(self.loop.root, ".10km", "run-loop.log")))
        p = self.loop.run("10km", "start")
        self.assertIn(f"already running (pid {pid})", p.stdout)
        self.assertExit(self.loop.run("run-loop"), 1)  # R332: one per loop
        self.assertEqual(self.runner(), pid)
        p = self.loop.run("10km", "stop")
        self.assertExit(p, 0)
        self.assertIsNone(self.runner())
        loop = self.loop.msm("loop", "get")
        self.assertEqual((loop["stopped"], loop["reason"]), (1, "stopped by the operator"))

    @testenv.slow
    def test_start_and_dispatch_run_with_10kms_python(self):  # R390
        stub = os.path.join(self.tmp, "old-python")
        os.makedirs(stub)
        with open(os.path.join(stub, "python3"), "w") as f:
            f.write("#!/bin/sh\necho 'python3 on PATH: too old' >&2; exit 1\n")
        os.chmod(os.path.join(stub, "python3"), 0o755)
        env = dict(self.loop.env, PATH=stub + os.pathsep + self.loop.env["PATH"])
        p = subprocess.run([sys.executable, os.path.join(BIN, "10km"), "start"], env=env,
                           capture_output=True, text=True, timeout=testenv.DEADLINE)
        self.assertExit(p, 0)
        self.assertTrue(wait_for(lambda: '"result": "ok"' in (self.heartbeat() or "")),
                        testenv.read(os.path.join(self.loop.root, ".10km", "run-loop.log")))
        self.assertNotIn("too old", testenv.read(os.path.join(self.loop.root, ".10km",
                                                              "run-loop.log")))
        p = subprocess.run([sys.executable, os.path.join(BIN, "10km"), "stop"], env=env,
                           capture_output=True, text=True, timeout=testenv.DEADLINE)
        self.assertExit(p, 0)

    def test_start_starts_a_loop_that_never_started(self):  # R331
        self.assertExit(self.loop.run("10km", "resume"), 1)  # nothing to resume yet
        p = self.loop.run("10km", "start")
        self.assertExit(p, 0)
        self.assertIn("the first Planner runs", p.stdout)
        loop = self.loop.msm("loop", "get")
        self.assertEqual((loop["stopped"], loop["phase"]), (0, "plan"))
        self.assertTrue(self.runner())

    def test_start_initialises_a_loop_that_never_ran(self):  # R342
        os.remove(self.loop.db)
        os.remove(os.path.join(self.loop.root, ".10km", "database"))  # never initialised
        p = self.loop.run("10km", "start")
        self.assertExit(p, 0)
        self.assertIn("Initialised the loop", p.stdout)
        self.assertEqual(self.loop.msm("loop", "get")["phase"], "plan")

    def test_a_forgotten_msm_db_is_refused_on_a_loop_never_started(self):  # R342
        """Initialised (as by `10km create`) with its database elsewhere, never started:
        without MSM_DB, start, init, kickoff and doctor --fix make no new database."""
        marker = os.path.join(self.loop.root, ".10km", "database")
        self.assertEqual(testenv.read(marker), os.path.abspath(self.loop.db) + "\n")
        default = os.path.join(self.loop.root, ".10km", "loop.db")
        env = {k: v for k, v in self.loop.env.items() if k != "MSM_DB"}
        for args in (("start",), ("init",), ("kickoff", "--", "x"), ("doctor", "--fix")):
            with self.subTest(args=args):
                p = subprocess.run([os.path.join(BIN, "10km"), *args], env=env, capture_output=True,
                                   text=True, stdin=subprocess.DEVNULL, timeout=testenv.DEADLINE)
                self.assertNotEqual(p.returncode, 0, p.stdout)
                self.assertIn("check MSM_DB", p.stdout + p.stderr)
                self.assertFalse(os.path.exists(default))
        p = subprocess.run([os.path.join(BIN, "10km"), "start"], env=env, capture_output=True,
                           text=True, stdin=subprocess.DEVNULL, timeout=testenv.DEADLINE)
        self.assertIn(f"its database was created at {os.path.abspath(self.loop.db)}", p.stderr)
        self.assertIsNone(self.runner())

    def test_the_database_record(self):  # R342
        """init records the database; a failure to write the record is an error, with no
        temporary file left; a path through a symlink is the same database."""
        from tenkm import config, init, msm
        from unittest import mock
        env = dict(LOOP_ROOT=self.loop.root, MSM_DB=self.loop.db)
        with mock.patch.dict(os.environ, env):
            cfg = config.load(self.loop.root)
            marker = os.path.join(cfg.state_dir, init.DB_MARKER)
            os.remove(marker)
            with mock.patch.object(init.os, "replace", side_effect=OSError(28, "No space left on device")):
                with self.assertRaises(msm.MSMError) as cm:
                    init.run(cfg)
            self.assertIn(f"can't record the database's path in {marker}: No space left", cm.exception.message)
            self.assertEqual([n for n in os.listdir(cfg.state_dir) if n.endswith(".tmp")], [])
            self.assertFalse(os.path.exists(marker))
            init.run(cfg)
            self.assertEqual(init.recorded_db(cfg), os.path.abspath(self.loop.db))
            link = os.path.join(self.tmp, "state-link")
            os.symlink(os.path.dirname(self.loop.db), link)
            os.remove(self.loop.db)
            with mock.patch.dict(os.environ, MSM_DB=os.path.join(link, "loop.db")):
                message = init.has_run_message(config.load(self.loop.root))
            self.assertNotIn("its database was created at", message)
            self.assertIn("check MSM_DB", message)

    def test_start_refuses_a_missing_database_of_a_loop_that_ran(self):  # R342
        self.dispatch()  # a heartbeat
        os.remove(self.loop.db)
        p = self.loop.run("10km", "start")
        self.assertExit(p, 1)
        self.assertIn("has run before", p.stderr)
        self.assertFalse(os.path.exists(self.loop.db))
        self.assertIsNone(self.runner())

    @testenv.slow
    def test_pause_keeps_run_loop_and_resume_continues(self):  # R333 R334
        self.loop.start()
        self.loop.ok("10km", "start")
        pid = self.runner()
        p = self.loop.run("10km", "pause", "for", "lunch")
        self.assertExit(p, 0)
        loop = self.loop.msm("loop", "get")
        self.assertEqual((loop["stopped"], loop["reason"]), (1, "for lunch"))
        self.assertEqual(self.runner(), pid)
        self.loop.ok("10km", "pause")  # an earlier reason is kept
        self.assertEqual(self.loop.msm("loop", "get")["reason"], "for lunch")
        self.assertExit(self.loop.run("10km", "resume"), 0)
        self.assertFalse(self.loop.msm("loop", "get")["stopped"])

    @testenv.slow
    def test_resume_is_refused_while_a_blocking_escalation_is_open(self):  # R334 R313
        self.loop.start()
        self.loop.msm("issue", "create", '{"type": "escalation", "title": "help", '
                      '"assignee_role": "operator", "severity": "blocking"}')
        self.loop.msm("loop", "stop", "blocked")
        self.assertExit(self.loop.run("10km", "resume"), 2)  # EPERM
        self.assertTrue(self.loop.msm("loop", "get")["stopped"])

    @testenv.slow
    def test_without_now_agents_run_on(self):  # R336
        self.loop.start()
        self.dispatch()
        self.assertEqual([s["role"] for s in self.loop.active()], ["planner"])
        self.loop.ok("10km", "pause")
        self.assertEqual([s["role"] for s in self.loop.active()], ["planner"])

    @testenv.slow
    def test_planner_finishes_while_paused_and_workers_start_on_resume(self):  # R380 R381
        self.loop.start()
        self.dispatch()
        [planner] = self.loop.active("planner")
        self.loop.ok("10km", "pause")
        name = planner["name"]
        self.loop.msm("cycle", "create", json.dumps({
            "planner_session": name, "headline": "h",
            "tasks": [{"shortname": "a", "instructions": "do a", "branch": name}]}), session=name)
        self.loop.done(name)
        self.dispatch()  # stopped: launches nothing (R139)
        self.assertEqual(self.loop.active(), [])
        loop = self.loop.msm("loop", "get")
        self.assertEqual((loop["stopped"], loop["phase"]), (True, "execute"))
        self.loop.ok("10km", "resume")
        self.dispatch()
        self.assertEqual([s["role"] for s in self.loop.active()], ["worker"])

    @testenv.slow
    def test_now_stops_agents_and_gate_runs(self):  # R336
        self.loop.start()
        op = self.loop.session("operator", "mars")["name"]
        self.dispatch()
        planner = self.loop.active("planner")[0]
        gate_run = subprocess.Popen(["sleep", "600"], start_new_session=True)
        self.addCleanup(gate_run.kill)
        from tenkm.launchers import process
        evidence = os.path.join(self.loop.root, ".10km", "evidence")
        os.makedirs(evidence, exist_ok=True)
        with open(os.path.join(evidence, "running-x.json"), "w") as f:
            json.dump({"pgid": gate_run.pid, "started": process._ps(gate_run.pid, "lstart"),
                       "rc": os.path.join(evidence, "x.rc"), "log": "x.log"}, f)
        p = self.loop.run("10km", "pause", "--now")
        self.assertExit(p, 0)
        self.assertIn("Stopped 1 agent", p.stdout)
        self.assertIn("1 gate run", p.stdout)
        status = {s["name"]: s["status"] for s in self.loop.sessions()}
        self.assertEqual((status[planner["name"]], status[op]), ("expired", "active"))
        self.assertFalse(process.alive(None, planner["handle"]))
        self.assertIsNotNone(gate_run.wait(timeout=testenv.DEADLINE))

    @testenv.slow
    def test_status_reports_the_last_pass_and_overdue_passes(self):  # R337
        self.loop.start()
        self.assertIn("Dispatcher: no pass recorded; OVERDUE", self.loop.ok("10km", "status"))
        self.dispatch()
        beat = json.loads(self.heartbeat())
        self.assertEqual(beat["result"], "ok")
        text = self.loop.ok("10km", "status")
        self.assertIn("Dispatcher: last pass", text)
        self.assertNotIn("OVERDUE", text)
        beat["finished_at"] = "2026-01-01T00:00:00Z"
        with open(os.path.join(self.loop.root, ".10km", "dispatch.json"), "w") as f:
            json.dump(beat, f)
        self.assertIn("OVERDUE", self.loop.ok("10km", "status"))
        self.loop.msm("loop", "stop", "operator")
        self.assertNotIn("OVERDUE", self.loop.ok("10km", "status"))  # stopped: not due


class TestLaunchBackoff(LoopCase):
    """R401: each strike holds its role's launches, the hold doubling with each
    earlier strike in a row; at LAUNCH_STRIKE_LIMIT the loop stops. Sessions are
    seeded as rows and each pass gets a fixed `now`, so nothing waits on the clock and
    no agent is launched."""

    T0 = datetime(2026, 1, 5, 12, 0, tzinfo=timezone.utc)
    QUICK, LONG = 200, 3 * 3600  # seconds a session lived

    def seed(self, role, lives, after=None):
        """Ended sessions of role, oldest first, from (status, seconds lived), each
        started 10 minutes after the one before, the first at T0 (or 10 minutes
        after `after`). Returns when the newest ended."""
        fmt = "%Y-%m-%dT%H:%M:%SZ"
        first = self.T0 if after is None else after + timedelta(minutes=10)
        with self.m() as m:
            n = m.one("SELECT COUNT(*) FROM sessions WHERE role = ?", role)[0]
            for i, (status, lived) in enumerate(lives):
                start = first + timedelta(minutes=10 * i)
                end = start + timedelta(seconds=lived)
                m.db.execute("INSERT INTO sessions (name, role, status, started_at, ended_at) "
                             "VALUES (?, ?, ?, ?, ?)", (f"{role}-seed{n + i}", role, status,
                                                         start.strftime(fmt), end.strftime(fmt)))
        return end

    def quick(self, n):
        return [("expired", self.QUICK)] * n

    def held(self, role, now, cfg=None):
        with redirect_stdout(StringIO()):
            return dispatch.Pass(cfg or self.cfg, now=now).held(role)

    def notifications(self):
        return testenv.read(os.path.join(self.cfg.central, "loop", "NOTIFICATIONS.md")) \
            if os.path.exists(os.path.join(self.cfg.central, "loop", "NOTIFICATIONS.md")) else ""

    def row(self, name, role, status, started, ended):
        fmt = "%Y-%m-%dT%H:%M:%SZ"
        with self.m() as m:
            m.db.execute("INSERT INTO sessions (name, role, status, started_at, ended_at) "
                         "VALUES (?, ?, ?, ?, ?)", (name, role, status, started.strftime(fmt),
                                                    ended.strftime(fmt)))

    def test_holds_double_from_the_first_strike(self):  # R401
        end = None
        for n, wait in ((1, 30), (2, 60), (3, 120), (4, 240), (7, 1920)):
            while len(dispatch.Pass(self.cfg).strikes("curator")) < n:
                end = self.seed("curator", self.quick(1), after=end)
            self.assertTrue(self.held("curator", end + timedelta(seconds=wait - 1)), n)
            self.assertFalse(self.held("curator", end + timedelta(seconds=wait)), n)
        out = StringIO()
        with redirect_stdout(out):
            dispatch.Pass(self.cfg, now=end).held("curator")
        self.assertIn(f"launch curator held: 7 strikes, retry after "
                      f"{end + timedelta(seconds=1920):%Y-%m-%dT%H:%M:%SZ}", out.getvalue())
        cfg = self.reload(LAUNCH_BACKOFF="10")
        self.assertTrue(self.held("curator", end + timedelta(seconds=639), cfg))
        self.assertFalse(self.held("curator", end + timedelta(seconds=640), cfg))

    def test_backoff_state_for_clients(self):  # M118 R401
        end = self.seed("curator", self.quick(3))
        self.seed("worker", [("expired", self.QUICK), ("done", self.LONG)])  # a done one: none
        with self.m() as m:
            m.schedule_create({"name": "health", "times": ["@daily"], "prompt": "p.md"})
        with redirect_stdout(StringIO()):
            dispatch.record_launch_failure(self.cfg, "health", "no agent", now=end)
            dispatch.record_launch_failure(self.cfg, "gone", "no agent", now=end)  # no schedule
        with closing(sqlite3.connect(f"file:{self.cfg.db}?mode=ro", uri=True)) as con:
            con.row_factory = sqlite3.Row
            state = dispatch.backoff_state(self.cfg, con, now=end + timedelta(seconds=1))
        self.assertEqual(state, [
            {"role": "curator", "strikes": 3,
             "held_until": f"{end + timedelta(seconds=120):%Y-%m-%dT%H:%M:%SZ}", "limit": 8},
            {"role": "health", "strikes": 1,
             "held_until": f"{end + timedelta(seconds=30):%Y-%m-%dT%H:%M:%SZ}", "limit": 8}])
        cfg = self.reload(LAUNCH_STRIKE_LIMIT="0", LAUNCH_BACKOFF="0")
        with closing(sqlite3.connect(f"file:{self.cfg.db}?mode=ro", uri=True)) as con:
            con.row_factory = sqlite3.Row
            state = dispatch.backoff_state(cfg, con, now=end)
        self.assertEqual([(r["role"], r["held_until"], r["limit"]) for r in state],
                         [("curator", None, None), ("health", None, None)])
        live = loopdata.LoopData(self.root).live()["launch_backoff"]  # the clock: long after
        self.assertEqual([(r["role"], r["strikes"], r["held_until"]) for r in live],
                         [("curator", 3, None), ("health", 1, None)])

    def test_no_backoff_never_holds(self):  # R401
        end = self.seed("curator", self.quick(3))
        self.assertFalse(self.held("curator", end + timedelta(seconds=1),
                                   self.reload(LAUNCH_BACKOFF="0")))

    def test_a_done_session_ends_the_streak_by_when_they_ended(self):  # R401
        end = self.seed("curator", self.quick(3) + [("done", self.QUICK)])
        self.assertFalse(self.held("curator", end + timedelta(seconds=1)))
        # A done session that started before three strikes but ended after them.
        t = self.T0 + timedelta(days=1)
        self.row("planner-a", "planner", "done", t, t + timedelta(minutes=50))
        for i in range(3):
            self.row(f"planner-{i}", "planner", "expired", t + timedelta(minutes=5 + 5 * i),
                     t + timedelta(minutes=20))
        self.assertEqual(dispatch.Pass(self.cfg).strikes("planner"), [])
        # Sessions that expired after hours are strikes too: time-outs, say.
        end = self.seed("worker", [("expired", self.LONG)] * 3)
        self.assertEqual(len(dispatch.Pass(self.cfg).strikes("worker")), 3)
        self.assertTrue(self.held("worker", end + timedelta(seconds=119)))

    def test_rows_started_together_are_ordered_by_insertion(self):  # R401
        fmt = "%Y-%m-%dT%H:%M:%SZ"
        start = self.T0.strftime(fmt)
        end = (self.T0 + timedelta(seconds=self.QUICK)).strftime(fmt)
        with self.m() as m:
            for i, status in enumerate(["expired"] * 3 + ["done"]):  # the done one is newest
                m.db.execute("INSERT INTO sessions (name, role, status, started_at, ended_at) "
                             "VALUES (?, 'worker', ?, ?, ?)", (f"w{i}", status, start, end))
        self.assertEqual(dispatch.Pass(self.cfg).strikes("worker"), [])

    def test_the_limit_stops_the_loop_with_one_notice(self):  # R401 R41 R300
        with self.m() as m:
            m.loop_start()
        end = self.seed("curator", self.quick(7))
        with redirect_stdout(StringIO()):
            p = dispatch.Pass(self.cfg, now=end)
            p.held("curator")
            self.assertEqual(p.notices, [])  # seven: held, the loop runs on
            end = self.seed("curator", self.quick(1), after=end)  # the eighth
            p = dispatch.Pass(self.cfg, now=end)
            self.assertTrue(p.held("curator"))
            self.assertTrue(p.held("curator"))  # again in the pass: nothing more
            [(title, body, priority, _)] = p.notices
            p.flush()
            again = dispatch.Pass(self.cfg, now=end + timedelta(seconds=10))
            again.held("curator")
            again.flush()
        loop = self.loop_record()
        self.assertTrue(loop["stopped"])
        self.assertEqual(loop["reason"], "launch backoff: 8 strikes of curator in a row")
        self.assertEqual((title, priority), ("curator: 8 strikes in a row", "critical"))
        self.assertIn("stopped the loop", body)
        self.assertIn("curator-seed7", body)  # the newest, to look at
        self.assertEqual(self.notifications().count("curator: 8 strikes in a row"), 1)
        dispatch.reset_launches(self.cfg, now=end)  # `10km resume`
        self.assertEqual(dispatch.Pass(self.cfg, now=end).strikes("curator"), [])

    def test_long_holds_are_capped_rather_than_overflow(self):  # R401
        with self.m() as m:
            m.loop_start()
        end = self.seed("curator", self.quick(40))
        later = end + timedelta(days=365 * 30)
        cfg = self.reload(LAUNCH_STRIKE_LIMIT="0")
        self.assertTrue(self.held("curator", later, cfg))  # 2**39 × 30 s: capped
        self.assertFalse(self.held("curator", end + timedelta(seconds=dispatch.MAX_HOLD), cfg))
        cfg = self.reload(LAUNCH_STRIKE_LIMIT="0", LAUNCH_BACKOFF=str(10 ** 30))
        self.assertTrue(self.held("curator", later, cfg))
        with redirect_stdout(StringIO()):
            dispatch.Pass(cfg, now=later).run()  # a whole pass, no overflow

    def test_after_a_resume_a_new_streak_stops_the_loop_again(self):  # R401 R300
        from tenkm import control
        with self.m() as m:
            m.loop_start()

        def strike_out(end):
            with redirect_stdout(StringIO()):
                p = dispatch.Pass(self.cfg, now=end)
                p.held("curator")
                p.flush()
            return [n[0] for n in p.notices]

        end = self.seed("curator", self.quick(8))
        self.assertEqual(strike_out(end), ["curator: 8 strikes in a row"])
        self.assertTrue(self.loop_record()["stopped"])
        resumed = end + timedelta(minutes=5)

        class Clock(datetime):  # `10km resume` at `resumed`
            @classmethod
            def now(cls, tz=None):
                return resumed

        with mock.patch("tenkm.control.datetime", Clock), redirect_stdout(StringIO()), \
                redirect_stderr(StringIO()):
            self.assertEqual(control.resume(self.cfg), 0)
        self.assertFalse(self.loop_record()["stopped"])
        self.assertEqual(strike_out(resumed), [])  # the streak ended
        end = self.seed("curator", self.quick(8), after=resumed)  # a new one, as long
        self.assertEqual(strike_out(end), ["curator: 8 strikes in a row"])
        self.assertTrue(self.loop_record()["stopped"])
        self.assertEqual(self.notifications().count("curator: 8 strikes in a row"), 2)

    def test_no_limit_never_stops(self):  # R401
        with self.m() as m:
            m.loop_start()
        end = self.seed("curator", self.quick(9))
        self.assertTrue(self.held("curator", end, self.reload(LAUNCH_STRIKE_LIMIT="0")))
        self.assertFalse(self.loop_record()["stopped"])

    def loop_record(self):
        with self.m() as m:
            return m.loop_get()

    def test_the_settings_are_set_and_shown_as_10km_settings(self):  # R400
        from tenkm import config, configcmd
        self.assertEqual({k: v for k, v in config.shown_settings(self.cfg).items()
                          if k.startswith("LAUNCH_")},
                         {"LAUNCH_BACKOFF": "30", "LAUNCH_STRIKE_LIMIT": "8"})
        with redirect_stdout(StringIO()):
            self.assertEqual(configcmd.main(self.cfg, ["set", "launch.strike.limit", "3"]), 0)
        cfg = config.load()
        self.assertEqual((cfg["LAUNCH_STRIKE_LIMIT"], cfg.source("LAUNCH_STRIKE_LIMIT")),
                         ("3", "config.json"))

    def test_the_hold_is_per_role(self):  # R401
        end = self.seed("curator", self.quick(4))
        self.assertTrue(self.held("curator", end + timedelta(seconds=10)))
        self.assertFalse(self.held("worker", end + timedelta(seconds=10)))

    def failed_launches(self, n, at, gap=600, role="curator"):
        """n launches of role, `gap` seconds apart from `at`, each failing; returns
        when the newest failed. Each pass has a fixed `now`: nothing waits."""
        for i in range(n):
            p = dispatch.Pass(self.cfg, now=at + timedelta(seconds=gap * i))
            with redirect_stdout(StringIO()):
                self.assertFalse(p.launch(role))
            self.assertEqual(p.notices, [])
        return at + timedelta(seconds=gap * (n - 1))

    def assert_strikes_with_error(self, end, error, n=3, role="curator"):
        streak = dispatch.Pass(self.cfg, now=end).strikes(role)
        self.assertEqual(len(streak), n)
        self.assertIn(error, streak[0]["error"])
        wait = 30 * 2 ** (n - 1)
        self.assertTrue(self.held(role, end + timedelta(seconds=wait - 1)))
        self.assertFalse(self.held(role, end + timedelta(seconds=wait)))

    def test_failed_session_creation_counts_as_a_strike(self):  # R401 R19
        self.start_loop()
        project = self.cfg.repo_path("project")
        subprocess.run(["git", "-C", project, "config", "--unset", "tenkm.curatedBranch"],
                       check=True)
        end = self.failed_launches(3, self.T0)
        self.assertEqual(self.sessions("curator"), [])  # no row: creation failed
        self.assertEqual([d["name"] for d in dispatch.Pass(self.cfg).strikes("curator")], [None] * 3)
        self.assert_strikes_with_error(end, "tenkm.curatedBranch is not set")

    def test_a_taken_name_or_a_refused_role_is_no_failed_launch(self):  # R401 R133 R134
        for code in (sessions.EAGAIN, msm.EPERM):
            with mock.patch("tenkm.sessions.create",
                            side_effect=sessions.SessionError(code, "no")):
                self.failed_launches(3, self.T0)
        self.assertEqual(dispatch.launch_failures(self.cfg, "curator"), [])
        self.assertFalse(self.held("curator", self.T0 + timedelta(seconds=1)))

    def test_an_unwritten_prompt_counts_as_a_strike(self):  # R401
        self.start_loop()
        with mock.patch.object(dispatch.Pass, "prompt", side_effect=ValueError("bad prompt")):
            end = self.failed_launches(3, self.T0)
        self.assertEqual(len(self.sessions("curator", closed=True)), 3)  # closed, as before
        self.assert_strikes_with_error(end, "prompt not written: bad prompt")

    def test_a_launcher_failure_counts_as_a_strike(self):  # R401
        class Launcher:  # the launcher interface (tenkm.launchers), nothing started
            @staticmethod
            def launch(cfg, session, role, env, log_path):
                raise RuntimeError("no such terminal")

        self.start_loop()
        with mock.patch("tenkm.launchers.get", return_value=Launcher):
            end = self.failed_launches(3, self.T0)
        self.assertEqual(len(self.sessions("curator", closed=True)), 3)
        self.assert_strikes_with_error(end, "launcher: no such terminal")

    def test_the_notice_names_the_cause_of_the_newest_strike(self):  # R401
        with self.m() as m:
            m.loop_start()
        end = self.seed("curator", self.quick(7))
        dispatch.record_launch_failure(self.cfg, "curator", "boom", now=end + timedelta(seconds=20))
        with redirect_stdout(StringIO()):
            p = dispatch.Pass(self.cfg, now=end + timedelta(seconds=30))
            p.held("curator")
        [(_, body, _, _)] = p.notices
        self.assertIn("The newest, a launch, failed: boom.", body)

    def test_a_failure_after_a_resume_counts_whenever_its_pass_began(self):  # R401
        from tenkm import control
        with self.m() as m:
            m.loop_start()
            m.loop_stop("operator")
        resumed = []
        with mock.patch("tenkm.msm.MSM.loop_resume", autospec=True,
                        side_effect=msm.MSMError(msm.EPERM, "refused")), \
                redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            self.assertEqual(control.resume(self.cfg), msm.EPERM)
        self.assertIsNone(dispatch.launches_reset(self.cfg))  # refused: no reset
        with mock.patch("tenkm.msm.MSM.loop_resume", autospec=True,
                        side_effect=lambda self: resumed.append(datetime.now(timezone.utc))), \
                redirect_stdout(StringIO()):
            self.assertEqual(control.resume(self.cfg), 0)
        # The reset is as of before the loop resumed, so no launch after it is older.
        self.assertLessEqual(dispatch.launches_reset(self.cfg), resumed[0])
        p = dispatch.Pass(self.cfg)
        p.now -= timedelta(hours=1)  # a pass that began before the resume
        p.failed("curator", "boom")  # stamped when it fails: not before the reset
        self.assertEqual(len(p.strikes("curator")), 1)

    def test_failed_launches_and_strikes_make_one_streak(self):  # R401
        end = self.seed("curator", self.quick(2))
        dispatch.record_launch_failure(self.cfg, "curator", "boom", now=end + timedelta(seconds=60))
        streak = dispatch.Pass(self.cfg, now=end).strikes("curator")
        self.assertEqual([d["name"] for d in streak], [None, "curator-seed1", "curator-seed0"])
        # Failures older than a done session don't count.
        self.seed("curator", [("done", self.QUICK)], after=end + timedelta(seconds=60))
        self.assertEqual(dispatch.Pass(self.cfg).strikes("curator"), [])

    def test_resume_ends_every_streak(self):  # R401
        for i in range(3):
            dispatch.record_launch_failure(self.cfg, "curator", "boom",
                                           now=self.T0 + timedelta(seconds=60 * i))
        end = self.seed("planner", self.quick(2))
        self.assertTrue(self.held("curator", self.T0 + timedelta(seconds=130)))
        dispatch.reset_launches(self.cfg, now=max(end, self.T0 + timedelta(seconds=120)))
        self.assertFalse(self.held("curator", self.T0 + timedelta(seconds=130)))
        self.assertEqual(dispatch.Pass(self.cfg).strikes("planner"), [])

    def execute_phase(self, tasks=4):
        """A started loop in the execute phase, with `tasks` waiting tasks."""
        with self.m() as m:
            m.loop_start()
            planner = m.session_create("planner")["name"]
        with msm.transaction(self.cfg.db, caller=planner) as m:
            m.cycle_create({"planner_session": planner, "headline": "h", "tasks": [
                {"shortname": f"t{i}", "instructions": "i", "branch": planner}
                for i in range(tasks)]})
            m.session_status(planner, "done")

    def active(self, role):
        return [s["name"] for s in self.sessions(role) if s["status"] == "active"]

    def test_timed_out_workers_expire_their_tasks_and_the_cycle_moves_on(self):  # R401 R67 R110
        """Three Workers time out in a row: their tasks expire, the phase moves to
        curate and the Curator launches as ever; only the Workers' later launches are
        held (strikes are per role)."""
        class Launcher:  # the launcher interface (tenkm.launchers), nothing started
            launch = staticmethod(lambda cfg, session, role, env, log_path:
                                  f"fake:{session['name']}")
            alive = staticmethod(lambda cfg, handle: True)
            stop = staticmethod(lambda cfg, handle: True)

        self.cfg = self.reload(WORKER_TIMEOUT="600")
        self.execute_phase(tasks=3)
        with mock.patch("tenkm.launchers.get", return_value=Launcher), \
                mock.patch("tenkm.launchers.for_handle", return_value=Launcher), \
                redirect_stdout(StringIO()):
            dispatch.Pass(self.cfg, now=self.T0).run()
            self.assertEqual(len(self.active("worker")), 3)
            with self.m() as m:  # as if launched at T0
                m.db.execute("UPDATE sessions SET started_at = ? WHERE role = 'worker'",
                             (f"{self.T0:%Y-%m-%dT%H:%M:%SZ}",))
            dispatch.Pass(self.cfg, now=self.T0 + timedelta(seconds=601)).run()  # time-outs
        with self.m() as m:
            self.assertEqual([t["status"] for t in m.list("task")], ["expired"] * 3)  # R67
            self.assertEqual(m.loop_get()["phase"], "curate")                      # R110
        self.assertEqual(len(self.active("curator")), 1)  # not held by the Workers' strikes
        with self.m() as m:  # msm stamped ended_at with the wall clock: hold from it
            last = max(dispatch.parse_time(s["ended_at"]) for s in m.list("session", '{"role": "worker"}'))
        with redirect_stdout(StringIO()):
            self.assertTrue(dispatch.Pass(self.cfg, now=last + timedelta(seconds=10)).held("worker"))

    def test_agents_stopped_by_the_operator_are_no_strikes(self):  # R401 R336
        from tenkm import control
        self.cfg = self.reload(LOOP_AGENT="sleep 300")
        self.execute_phase(tasks=3)
        with redirect_stdout(StringIO()):
            dispatch.Pass(self.cfg).run()
            self.assertEqual(len(self.active("worker")), 3)
            self.assertEqual(control.pause(self.cfg, now=True), 0)  # they expire at once
            self.assertEqual(self.active("worker"), [])
            self.assertEqual(len(self.sessions("worker")), 3)
            self.assertEqual(control.resume(self.cfg), 0)
            p = dispatch.Pass(self.cfg)
            p.run()
            self.assertFalse(p.held("worker"))
        self.assertEqual(p.notices, [])
        self.assertEqual(len(self.active("curator")), 1)  # it curates the stopped work
        os.remove(os.path.join(self.cfg.state_dir, dispatch.LAUNCH_RESET))
        with redirect_stdout(StringIO()):  # without the resume they would be strikes
            self.assertTrue(dispatch.Pass(self.cfg).held("worker"))


if __name__ == "__main__":
    unittest.main()
