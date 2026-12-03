"""Requirements on sessions, the Dispatcher, session time-out and resume not
covered elsewhere."""
import fcntl
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from io import StringIO
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: E402  (test config, no caller env: tests/testenv.py)
from testenv import BIN, SUFFIX, wait_for  # noqa: E402
from test_curate_scripts import CurateScriptCase  # noqa: E402
from test_loop import LoopCase  # noqa: E402
from test_scripts import ScriptCase  # noqa: E402
from tenkm import dispatch, msm, sessions  # noqa: E402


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
        self.loop.msm("issue", "create", '{"type": "escalation", "title": "ESC1: help", '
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
    """R401: quick deaths in a row hold a role's launches, with a doubling wait and
    one notice per streak. Sessions are seeded as rows and each pass gets a fixed
    `now`, so nothing waits on the clock and no agent is launched."""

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
        return dispatch.Pass(cfg or self.cfg, now=now).held(role)

    def notifications(self):
        return testenv.read(os.path.join(self.cfg.central, "loop", "NOTIFICATIONS.md")) \
            if os.path.exists(os.path.join(self.cfg.central, "loop", "NOTIFICATIONS.md")) else ""

    def test_quick_deaths_hold_the_role_logged_and_notified_once(self):  # R401
        self.start_loop()
        end = self.seed("curator", self.quick(3))
        p = dispatch.Pass(self.cfg, now=end + timedelta(seconds=60))
        out = StringIO()
        with redirect_stdout(out):
            self.assertFalse(p.launch("curator"))
        self.assertIn("launch curator held: 3 quick deaths, retry after "
                      f"{end + timedelta(seconds=180):%Y-%m-%dT%H:%M:%SZ}", out.getvalue())
        self.assertEqual(len(self.sessions("curator")), 3)  # none launched
        [(title, body, priority, key)] = p.notices
        self.assertEqual((title, priority), ("curator launches held: 3 quick deaths", "critical"))
        self.assertIn("curator-seed2", body)
        p.flush()
        with redirect_stdout(StringIO()):
            again = dispatch.Pass(self.cfg, now=end + timedelta(seconds=120))
            self.assertTrue(again.held("curator"))
            again.flush()
        self.assertEqual(self.notifications().count("curator launches held"), 1)
        self.assertFalse(self.held("curator", end + timedelta(seconds=180)))  # the wait is over
        self.assertEqual(key, "launch-held-curator-curator-seed0")  # the streak's first

    def test_the_hold_doubles_up_to_the_cap(self):  # R401
        with redirect_stdout(StringIO()):
            end = self.seed("curator", self.quick(5))  # 180 * 2^2 = 720 s
            self.assertTrue(self.held("curator", end + timedelta(seconds=719)))
            self.assertFalse(self.held("curator", end + timedelta(seconds=720)))
            end = self.seed("planner", self.quick(9))  # 180 * 2^6 is over the 1800 s cap
            self.assertTrue(self.held("planner", end + timedelta(seconds=1799)))
            self.assertFalse(self.held("planner", end + timedelta(seconds=1800)))
            cfg = self.reload(LAUNCH_BACKOFF="10", LAUNCH_BACKOFF_MAX="15")
            self.assertTrue(self.held("planner", end + timedelta(seconds=14), cfg))
            self.assertFalse(self.held("planner", end + timedelta(seconds=15), cfg))

    def test_a_done_or_long_lived_session_ends_the_streak(self):  # R401
        for role, lives in (("curator", self.quick(3) + [("done", self.QUICK)]),
                            ("planner", self.quick(3) + [("expired", self.LONG)]),
                            ("auditor", [("expired", self.LONG)] + self.quick(2))):
            end = self.seed(role, lives)
            p = dispatch.Pass(self.cfg, now=end + timedelta(seconds=10))
            self.assertFalse(p.held(role), role)
            self.assertEqual(p.notices, [], role)
        end = self.seed("worker", self.quick(3))  # the window is a setting
        cfg = self.reload(LAUNCH_FAIL_WINDOW="100")
        self.assertFalse(self.held("worker", end + timedelta(seconds=10), cfg))

    def test_the_end_of_a_streak_allows_a_new_notice(self):  # R401
        end = self.seed("curator", self.quick(3))
        with redirect_stdout(StringIO()):
            p = dispatch.Pass(self.cfg, now=end + timedelta(seconds=10))
            self.assertTrue(p.held("curator"))
            p.flush()
            end = self.seed("curator", [("done", self.LONG)], after=end)
            self.assertFalse(self.held("curator", end))  # forgets the notice
            end = self.seed("curator", self.quick(3), after=end)
            p = dispatch.Pass(self.cfg, now=end + timedelta(seconds=10))
            self.assertTrue(p.held("curator"))
            p.flush()
        self.assertEqual(self.notifications().count("curator launches held"), 2)

    def test_the_settings_are_set_and_shown_as_10km_settings(self):  # R400
        from tenkm import config, configcmd
        self.assertEqual({k: v for k, v in config.shown_settings(self.cfg).items()
                          if k.startswith("LAUNCH_")},
                         {"LAUNCH_FAIL_LIMIT": "3", "LAUNCH_FAIL_WINDOW": "900",
                          "LAUNCH_BACKOFF": "180", "LAUNCH_BACKOFF_MAX": "1800"})
        with redirect_stdout(StringIO()):
            self.assertEqual(configcmd.main(self.cfg, ["set", "launch.backoff.max", "600"]), 0)
        cfg = config.load()
        self.assertEqual((cfg["LAUNCH_BACKOFF_MAX"], cfg.source("LAUNCH_BACKOFF_MAX")),
                         ("600", "config.json"))
        end = self.seed("worker", self.quick(8))
        with redirect_stdout(StringIO()):
            self.assertTrue(self.held("worker", end + timedelta(seconds=599), cfg))
        self.assertFalse(self.held("worker", end + timedelta(seconds=600), cfg))

    def test_the_hold_is_per_role_and_can_be_disabled(self):  # R401
        end = self.seed("curator", self.quick(4))
        now = end + timedelta(seconds=10)
        with redirect_stdout(StringIO()):
            self.assertTrue(self.held("curator", now))
        self.assertFalse(self.held("worker", now))
        self.assertFalse(self.held("curator", now, self.reload(LAUNCH_FAIL_LIMIT="0")))
        with redirect_stdout(StringIO()):
            self.assertTrue(self.held("curator", now, self.reload(LAUNCH_FAIL_LIMIT="4")))
        self.assertFalse(self.held("curator", now, self.reload(LAUNCH_FAIL_LIMIT="5")))

    def test_rows_started_together_are_ordered_by_insertion(self):  # R401
        fmt = "%Y-%m-%dT%H:%M:%SZ"
        start = self.T0.strftime(fmt)
        end = (self.T0 + timedelta(seconds=self.QUICK)).strftime(fmt)
        with self.m() as m:
            for i, status in enumerate(["expired"] * 3 + ["done"]):  # the done one is newest
                m.db.execute("INSERT INTO sessions (name, role, status, started_at, ended_at) "
                             "VALUES (?, 'worker', ?, ?, ?)", (f"w{i}", status, start, end))
        self.assertEqual(dispatch.Pass(self.cfg).quick_deaths("worker"), [])

    def test_a_new_streak_notifies_again(self):  # R401
        end = self.seed("curator", self.quick(3))
        with redirect_stdout(StringIO()):
            p = dispatch.Pass(self.cfg, now=end + timedelta(seconds=10))
            self.assertTrue(p.held("curator"))
            p.flush()
            dispatch.reset_launches(self.cfg, now=end)  # ends the streak, nothing forgotten
            end = self.seed("curator", self.quick(3), after=end)
            p = dispatch.Pass(self.cfg, now=end + timedelta(seconds=10))
            self.assertTrue(p.held("curator"))
            self.assertEqual(len(dispatch.Pass(self.cfg).quick_deaths("curator")), 3)
            p.flush()
        self.assertEqual(self.notifications().count("curator launches held"), 2)

    def failed_launches(self, n, at, gap=60, role="curator"):
        """n launches of role, `gap` seconds apart from `at`, each failing; returns
        when the newest failed. Each pass has a fixed `now`: nothing waits."""
        for i in range(n):
            p = dispatch.Pass(self.cfg, now=at + timedelta(seconds=gap * i))
            with redirect_stdout(StringIO()):
                self.assertFalse(p.launch(role))
            self.assertEqual(p.notices, [])
        return at + timedelta(seconds=gap * (n - 1))

    def assert_held_with_error(self, end, error, role="curator"):
        """Held after the streak, the notice naming `error`, sent once; then the
        hold's wait (LAUNCH_BACKOFF, 180 s) runs out."""
        out = StringIO()
        with redirect_stdout(out):
            p = dispatch.Pass(self.cfg, now=end + timedelta(seconds=10))
            self.assertTrue(p.held(role))
            [(title, body, priority, key)] = p.notices
            p.flush()
            again = dispatch.Pass(self.cfg, now=end + timedelta(seconds=20))
            self.assertTrue(again.held(role))
            again.flush()
        self.assertEqual((title, priority), (f"{role} launches held: 3 quick deaths", "critical"))
        self.assertIn(error, body)
        self.assertTrue(key.startswith(f"launch-held-{role}-"), key)
        self.assertEqual(self.notifications().count(f"{role} launches held"), 1)
        self.assertIn(f"launch {role} held: 3 quick deaths, retry after "
                      f"{end + timedelta(seconds=180):%Y-%m-%dT%H:%M:%SZ}", out.getvalue())
        self.assertFalse(self.held(role, end + timedelta(seconds=180)))  # a trial may launch

    def test_failed_session_creation_counts_as_a_quick_death(self):  # R401 R19
        self.start_loop()
        project = self.cfg.repo_path("project")
        subprocess.run(["git", "-C", project, "config", "--unset", "tenkm.curatedBranch"],
                       check=True)
        end = self.failed_launches(3, self.T0)
        self.assertEqual(self.sessions("curator"), [])  # no row: creation failed
        streak = dispatch.Pass(self.cfg, now=end).quick_deaths("curator")
        self.assertEqual([d["name"] for d in streak], [None] * 3)
        self.assertIn("tenkm.curatedBranch is not set", streak[0]["error"])
        self.assert_held_with_error(end, "tenkm.curatedBranch is not set")
        # The trial fails too: held again, for twice as long.
        end = self.failed_launches(1, end + timedelta(seconds=180))
        with redirect_stdout(StringIO()):
            self.assertTrue(self.held("curator", end + timedelta(seconds=359)))
        self.assertFalse(self.held("curator", end + timedelta(seconds=360)))

    def test_a_taken_name_or_a_refused_role_is_no_failed_launch(self):  # R401 R133 R134
        for code in (sessions.EAGAIN, msm.EPERM):
            with mock.patch("tenkm.sessions.create",
                            side_effect=sessions.SessionError(code, "no")):
                self.failed_launches(3, self.T0)
        self.assertEqual(dispatch.launch_failures(self.cfg, "curator"), [])
        self.assertFalse(self.held("curator", self.T0 + timedelta(seconds=130)))

    def test_an_unwritten_prompt_counts_as_a_quick_death(self):  # R401
        self.start_loop()
        with mock.patch.object(dispatch.Pass, "prompt", side_effect=ValueError("bad prompt")):
            end = self.failed_launches(3, self.T0)
        self.assertEqual(len(self.sessions("curator", closed=True)), 3)  # closed, as before
        self.assertEqual(len(dispatch.Pass(self.cfg, now=end).quick_deaths("curator")), 3)
        self.assert_held_with_error(end, "prompt not written: bad prompt")

    def test_a_launcher_failure_counts_as_a_quick_death(self):  # R401
        class Launcher:  # the launcher interface (tenkm.launchers), nothing started
            @staticmethod
            def launch(cfg, session, role, env, log_path):
                raise RuntimeError("no such terminal")

        self.start_loop()
        with mock.patch("tenkm.launchers.get", return_value=Launcher):
            end = self.failed_launches(3, self.T0)
        self.assertEqual(len(self.sessions("curator", closed=True)), 3)
        self.assertEqual(len(dispatch.Pass(self.cfg, now=end).quick_deaths("curator")), 3)
        self.assert_held_with_error(end, "launcher: no such terminal")

    def test_a_long_streak_of_failed_launches_keeps_its_notice_key(self):  # R401
        keys = []
        with mock.patch.object(dispatch, "KEPT_FAILURES", 4), redirect_stdout(StringIO()):
            for i in range(10):  # more than are kept
                p = dispatch.Pass(self.cfg, now=self.T0 + timedelta(hours=i))
                p.held("curator")
                keys += [n[3] for n in p.notices]
                p.failed("curator", f"boom {i}")
            self.assertEqual(len(dispatch.launch_failures(self.cfg, "curator")), 4)
            p = dispatch.Pass(self.cfg, now=self.T0 + timedelta(hours=9, seconds=10))
            self.assertTrue(p.held("curator"))
            keys += [n[3] for n in p.notices]
        self.assertEqual(set(keys), {"launch-held-curator-failed-20260105T120000Z"})
        self.assertIn("boom 9", p.notices[0][1])

    def test_the_notice_names_the_cause_of_the_newest_quick_death(self):  # R401
        dispatch.record_launch_failure(self.cfg, "curator", "boom", now=self.T0)
        end = self.seed("curator", self.quick(2))  # newer: sessions that died
        with redirect_stdout(StringIO()):
            p = dispatch.Pass(self.cfg, now=end + timedelta(seconds=10))
            self.assertTrue(p.held("curator"))
        [(_, body, _, _)] = p.notices
        self.assertNotIn("boom", body)
        self.assertIn("Check the agent's log", body)
        dispatch.record_launch_failure(self.cfg, "curator", "boom again",
                                       now=end + timedelta(seconds=20))
        with redirect_stdout(StringIO()):
            p = dispatch.Pass(self.cfg, now=end + timedelta(seconds=30))
            self.assertTrue(p.held("curator"))
        [(_, body, _, _)] = p.notices
        self.assertIn("The launch error: boom again.", body)
        self.assertNotIn("agent's log", body)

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
        self.assertEqual(len(p.quick_deaths("curator")), 1)

    def test_failed_launches_and_quick_deaths_make_one_streak(self):  # R401
        end = self.seed("curator", self.quick(2))
        dispatch.record_launch_failure(self.cfg, "curator", "boom", now=end + timedelta(seconds=60))
        streak = dispatch.Pass(self.cfg, now=end).quick_deaths("curator")
        self.assertEqual([d["name"] for d in streak], [None, "curator-seed1", "curator-seed0"])
        with redirect_stdout(StringIO()):
            self.assertTrue(self.held("curator", end + timedelta(seconds=70)))
        # Failures older than a done session don't count.
        self.seed("curator", [("done", self.QUICK)], after=end + timedelta(seconds=60))
        self.assertEqual(dispatch.Pass(self.cfg).quick_deaths("curator"), [])

    def test_resume_or_a_long_lived_launch_ends_a_streak_of_failed_launches(self):  # R401
        for i in range(3):
            dispatch.record_launch_failure(self.cfg, "curator", "boom",
                                           now=self.T0 + timedelta(seconds=60 * i))
        end = self.T0 + timedelta(seconds=120)
        with redirect_stdout(StringIO()):
            self.assertTrue(self.held("curator", end + timedelta(seconds=10)))
        dispatch.reset_launches(self.cfg, now=end)  # `10km resume`, or a stop --now
        self.assertFalse(self.held("curator", end + timedelta(seconds=10)))
        os.remove(os.path.join(self.cfg.state_dir, dispatch.LAUNCH_RESET))
        fmt = "%Y-%m-%dT%H:%M:%SZ"
        started = end + timedelta(seconds=30)
        with self.m() as m:  # then a launch that is still running
            m.db.execute("INSERT INTO sessions (name, role, status, started_at) "
                         "VALUES ('curator-live', 'curator', 'active', ?)", (started.strftime(fmt),))
        with redirect_stdout(StringIO()):  # young: the hold's trial, still held
            self.assertTrue(self.held("curator", started + timedelta(seconds=600)))
        self.assertFalse(self.held("curator", started + timedelta(seconds=901)))  # outlived it
        self.assertEqual(dispatch.Pass(self.cfg, now=started + timedelta(seconds=901))
                         .quick_deaths("curator"), [])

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

    def test_after_the_hold_one_trial_launch_at_a_time(self):  # R401
        """With a fake launcher whose agents are always alive, so what each pass
        launches depends only on the sessions and the pass's `now`, not on real
        processes, the host's load or the wall clock."""
        launched = []

        class Launcher:  # the launcher interface (tenkm.launchers), nothing started
            @staticmethod
            def launch(cfg, session, role, env, log_path):
                launched.append(session["name"])
                return f"fake:{session['name']}"

            alive = staticmethod(lambda cfg, handle: True)
            stop = staticmethod(lambda cfg, handle: True)

        self.execute_phase()
        self.seed("worker", self.quick(3))  # long ago: the hold is over
        out = StringIO()
        with mock.patch("tenkm.launchers.get", return_value=Launcher), \
                redirect_stdout(out):
            dispatch.Pass(self.cfg).run()
            self.assertEqual(len(launched), 1)  # one trial, not four
            [trial] = launched
            with self.m() as m:
                started = dispatch.parse_time(m.get_row("session", trial)["started_at"])
            dispatch.Pass(self.cfg, now=started + timedelta(seconds=600)).run()
            self.assertEqual(launched, [trial])  # it may still die quickly: held
            self.assertIn(f"launch worker held: 3 quick deaths, trial {trial} running",
                          out.getvalue())
            # It outlived the window (900 s): the other three tasks' Workers launch.
            dispatch.Pass(self.cfg, now=started + timedelta(seconds=901)).run()
        self.assertEqual(len(launched), 4, out.getvalue())
        self.assertEqual(sorted(self.active("worker")), sorted(launched))

    def test_agents_stopped_by_the_operator_are_no_quick_deaths(self):  # R401 R336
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
        with redirect_stdout(StringIO()):  # without the reset they would be quick deaths
            self.assertTrue(dispatch.Pass(self.cfg).held("worker"))


if __name__ == "__main__":
    unittest.main()
