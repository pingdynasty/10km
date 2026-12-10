"""Script tests: the bin/ entry points (session, gate, dispatch) run as
subprocesses against a temporary loop (ScriptLoop), never the live one.
ScriptCase gives each test a fresh one; other script and scenario tests reuse both.
"""
import fcntl
import glob
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: E402  (test config, no caller env: tests/testenv.py)
from tenkm.launchers import process  # noqa: E402
from testenv import BIN, CODE, SUFFIX, read_env, wait_for  # noqa: E402


class ScriptLoop:
    """A temporary loop: <base>/root with central/loop and central/project, and its
    database at <base>/state/loop.db. 10km settings (names in defaults.env) go in its
    config.json, as `10km config set` would, and stay; other variables (gates,
    FAKE_*) in the environment of the commands run."""

    def __init__(self, base, **settings):
        self.base = base
        self.root = os.path.join(base, "root")
        self.db = os.path.join(base, "state", "loop.db")
        os.makedirs(os.path.dirname(self.db))
        self.env = dict(testenv.clean_env(), **testenv.GIT_ID, **testenv.HOST_GIT_OFF)
        self.central = os.path.join(self.root, "central")
        # Agents find the loop's commands (gate, curate-*) on AGENT_PATH, as `10km
        # create` writes it (R384).
        self.env.update(LOOP_ROOT=self.root, MSM_DB=self.db)
        self.set(**dict(dict(NOTIFY_CMD="", LOOP_AGENT="sleep 30", KILL_GRACE="2",
                             AGENT_PATH=os.pathsep.join([os.path.join(self.central, "loop",
                                                                      "bin"),
                                                         self.env.get("PATH", os.defpath)])),
                        **settings))
        testenv.loop_repo(os.path.join(self.central, "loop"))
        testenv.project_repo(os.path.join(self.central, "project"))
        self.ok("init")
        testenv.quiet_auditor(self.db)

    def set(self, **values):
        """10km settings into config.json (they stay), the rest into the environment."""
        settings, rest = testenv.split_settings(values)
        testenv.write_settings(self.root, **settings)
        self.env.update(rest)

    def run(self, script, *args, session=None, env=None, environ=None,
            timeout=testenv.DEADLINE):
        """Run bin/<script> with the loop's environment, and env: its 10km settings
        set in config.json first (they stay), the rest for this run only; environ
        goes in its environment as is, settings too. session sets LOOP_SESSION."""
        settings, rest = testenv.split_settings(env or {})
        testenv.write_settings(self.root, **settings)
        e = dict(self.env, **rest, **(environ or {}))
        if session:
            e["LOOP_SESSION"] = session
        return subprocess.run([os.path.join(BIN, script), *map(str, args)], env=e, capture_output=True,
                              text=True, timeout=timeout)

    def ok(self, script, *args, **kw):
        """Run a script that must succeed; return its stdout as JSON if it is JSON."""
        p = self.run(script, *args, **kw)
        if p.returncode != 0:
            raise AssertionError(f"{script} {' '.join(map(str, args))} exited {p.returncode}:\n"
                                 f"{p.stdout}\n{p.stderr}")
        try:
            return json.loads(p.stdout)
        except ValueError:
            return p.stdout

    def msm(self, *args, session=None):
        return self.ok("msm", *args, session=session)

    def git(self, cwd, *args):
        command = ["git"] + (["-C", cwd] if cwd else []) + list(args)
        return subprocess.run(command, env=self.env, check=True, capture_output=True,
                              text=True).stdout.strip()

    def sessions(self, role=None):
        """The open sessions (closed ones are history, H7)."""
        return [s for s in self.msm("session", "list", '{"closed": false}')
                if role is None or s["role"] == role]

    def closed(self):
        return {s["name"] for s in self.msm("session", "list", '{"closed": true}')}

    def active(self, role=None):
        return [s for s in self.sessions(role) if s["status"] == "active"]

    def session(self, role, username=None, **kw):
        args = [role] + ([username] if username else [])
        return self.ok("session", *args, **kw)

    def done(self, name):
        return self.msm("session", "done", name, session=name)

    def start(self):
        """Start the loop as the operator: phase plan."""
        return self.msm("loop", "start")

    def plan(self, *shortnames):
        """Run a Planner by hand: one task per shortname. Leaves phase = execute."""
        planner = self.session("planner")["name"]
        tasks = [{"shortname": s, "instructions": f"do {s}", "branch": planner}
                 for s in shortnames]
        self.msm("cycle", "create", json.dumps({"planner_session": planner,
                                                "headline": "test", "tasks": tasks}),
                 session=planner)
        self.done(planner)
        return planner

    def contribute(self, username="mars"):
        """A done operator session: work the Curator takes in any phase."""
        name = self.session("operator", username)["name"]
        self.done(name)
        return name

    def worktree(self, session, repo="project"):
        return os.path.join(self.root, session, repo)

    def repo(self, repo):
        return os.path.join(self.central, repo)

    def commit(self, session, repo, path, text, message="change"):
        wt = self.worktree(session, repo)
        with open(os.path.join(wt, path), "w") as f:
            f.write(text)
        self.git(wt, "add", path)
        subprocess.run(["git", "-C", wt, "commit", "-q", "-m", message], check=True,
                       capture_output=True, env=dict(self.env, LOOP_SESSION=session))

    def branches(self, repo):
        return self.git(self.repo(repo), "branch", "--format=%(refname:short)").split()

    def evidence(self, pattern="*"):
        return sorted(glob.glob(os.path.join(self.root, ".10km", "evidence", pattern)))

    def kill_all(self):
        """Kill agents and gate runs left running."""
        try:
            for s in self.sessions():
                testenv.kill_handle(s.get("handle"))  # checks it is still the agent
        except AssertionError:
            pass
        for path in self.evidence("running-*.json"):
            try:
                with open(path) as f:
                    run = json.load(f)
                testenv.kill_handle(f"process:{int(run['pgid'])}:{run['started']}")
            except (OSError, ValueError, KeyError, TypeError):
                pass


class ScriptCase(unittest.TestCase):
    """A fresh ScriptLoop per test, with `settings` as its environment."""

    settings = {}

    def setUp(self):
        tmp = tempfile.mkdtemp(prefix="10km-scripts-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        self.loop = ScriptLoop(tmp, **self.settings)
        self.addCleanup(self.loop.kill_all)
        self.tmp = tmp

    def dispatch(self, **env):
        """Run a Dispatcher pass that must succeed; its stdout."""
        p = self.loop.run("dispatch", env=env)
        self.assertExit(p, 0)
        return p.stdout

    def assertExit(self, p, code):
        self.assertEqual(p.returncode, code, f"stdout:\n{p.stdout}\nstderr:\n{p.stderr}")

    def assertError(self, p, code):
        """A failed script: exit status code, and the same code in its JSON error."""
        self.assertExit(p, code)
        self.assertEqual(json.loads(p.stderr.strip().splitlines()[-1])["code"], code)


# --- session -----------------------------------------------------------------

class TestSessionScript(ScriptCase):
    @testenv.slow
    def test_creates_record_directory_branch_and_worktree_per_repo(self):
        s = self.loop.session("operator", "mars")
        name = s["name"]
        self.assertRegex(name, rf"^operator-mars-{SUFFIX}$")
        self.assertEqual(s["working_directory"], os.path.join(self.loop.root, name))
        self.assertEqual(self.loop.msm("session", "get", name)["status"], "active")
        for repo in ("loop", "project"):
            wt = self.loop.worktree(name, repo)
            self.assertEqual(self.loop.git(wt, "symbolic-ref", "--short", "HEAD"), name)
            self.assertEqual(self.loop.git(wt, "rev-parse", "HEAD"),
                             self.loop.git(self.loop.repo(repo), "rev-parse", "main"))
        self.assertTrue(os.path.isdir(os.path.join(s["working_directory"], "scratch")))  # R18

    @testenv.slow
    def test_names_follow_role_cycle_and_counters(self):
        self.loop.start()
        planner = self.loop.plan("a", "b")
        self.assertRegex(planner, rf"^cycle1-planner-{SUFFIX}$")
        w1 = self.loop.session("worker")["name"]
        w2 = self.loop.session("worker")["name"]
        self.assertRegex(w1, rf"^cycle1-worker1-{SUFFIX}$")
        self.assertRegex(w2, rf"^cycle1-worker2-{SUFFIX}$")
        self.assertEqual(self.loop.msm("task", "get", "--session", w1)["shortname"], "a")
        self.assertEqual(self.loop.msm("task", "get", "--session", w2)["shortname"], "b")
        self.assertRegex(self.loop.session("auditor")["name"], rf"^schedule-auditor-1-{SUFFIX}$")

    @testenv.slow
    def test_precondition_failures_exit_with_msm_code_and_leave_nothing(self):
        cases = [(["planner"], 2),               # loop stopped
                 (["curator"], 2),               # stopped
                 (["nobody"], 1),                # unknown role
                 (["operator"], 1),              # operator needs a username
                 (["planner", "mars"], 1),       # only operators take one
                 (["operator", "Bad_Name"], 1)]  # username syntax
        for args, code in cases:
            with self.subTest(args=args):
                self.assertError(self.loop.run("session", *args), code)
        self.loop.start()
        self.loop.session("planner")
        self.assertError(self.loop.run("session", "planner"), 2)  # one active Planner
        self.assertError(self.loop.run("session", "worker"), 2)   # phase is plan
        self.assertEqual([s["role"] for s in self.loop.sessions()], ["planner"])
        self.assertEqual(sorted(os.listdir(self.loop.root)), [".10km", "central"] +
                         [s["name"] for s in self.loop.sessions()])

    def test_usage_errors_are_einval_not_a_traceback(self):
        for args in ([], ["operator", "mars", "extra"]):
            with self.subTest(args=args):
                p = self.loop.run("session", *args)
                self.assertExit(p, 1)
                self.assertNotIn("Traceback", p.stderr)
        self.assertEqual(self.loop.sessions(), [])

    @testenv.slow
    def test_branch_name_taken_is_eagain_and_rolls_back_other_repos(self):
        taken = "operator-mars-aaaaaaaa"  # in the second repo only
        self.loop.git(self.loop.repo("project"), "branch", taken)
        p = self.loop.run("session", "operator", "mars",
                          env=testenv.fixed_suffix(os.path.join(self.tmp, "site")))
        self.assertError(p, 4)
        self.assertEqual(self.loop.sessions(), [])
        self.assertFalse(os.path.exists(os.path.join(self.loop.root, taken)))
        self.assertNotIn(taken, self.loop.branches("loop"))  # the loop worktree was undone
        self.assertIn(taken, self.loop.branches("project"))  # someone else's: kept
        self.assertEqual(self.loop.git(self.loop.repo("loop"), "worktree", "list").count("\n"), 0)

    @testenv.slow
    def test_git_failure_is_egit_and_rolls_back(self):
        self.loop.git(self.loop.repo("project"), "config", "tenkm.curatedBranch", "missing")
        self.assertError(self.loop.run("session", "operator", "mars"), 5)
        self.assertEqual(self.loop.sessions(), [])
        self.assertEqual([b for b in self.loop.branches("loop") if b != "main"], [])
        self.assertEqual(sorted(os.listdir(self.loop.root)), [".10km", "central"])

    @testenv.slow
    def test_crash_after_the_record_is_recovered_by_the_dispatcher(self):
        self.loop.start()
        self.loop.contribute()
        p = self.loop.run("session", "curator", env={"TENKM_FAULT": "session:after-record"})
        self.assertExit(p, 99)
        [crashed] = self.loop.sessions("curator")
        self.assertEqual((crashed["status"], crashed.get("handle")), ("active", None))
        self.assertError(self.loop.run("session", "curator"), 2)  # it still holds the role
        # The Dispatcher times the handle-less session out, and launches a new Curator.
        self.loop.ok("dispatch", env={"CURATOR_TIMEOUT": "-1", "LAUNCH_BACKOFF": "0"})  # R401
        curators = {s["name"]: s for s in self.loop.sessions("curator")}
        self.assertEqual(curators.pop(crashed["name"])["status"], "expired")
        [new] = curators.values()
        self.assertEqual(new["status"], "active")
        self.assertTrue(new["handle"].startswith("process:"))
        issues = self.loop.msm("issue", "list")
        self.assertTrue(any(crashed["name"] in i["title"] for i in issues))

    @testenv.slow
    def test_crash_between_worktrees_leaves_a_retryable_loop(self):
        self.loop.start()
        p = self.loop.run("session", "planner",
                          env={"TENKM_FAULT": "session:after-worktree:loop"})
        self.assertExit(p, 99)
        [crashed] = self.loop.sessions("planner")
        # Expiry frees the role; a new Planner gets the same cycle and fresh worktrees.
        self.loop.msm("session", "expired", crashed["name"])
        planner = self.loop.session("planner")["name"]
        self.assertRegex(planner, rf"^cycle1-planner-{SUFFIX}$")
        self.assertTrue(os.path.isdir(self.loop.worktree(planner, "project")))


# --- gate --------------------------------------------------------------------

class GateCase(ScriptCase):
    def setUp(self):
        super().setUp()
        self.name = self.loop.session("operator", "mars")["name"]

    def gate(self, gates, tier="worker", name=None, **env):
        setting = {"worker": "WORKER_GATES", "validation": "VALIDATION_GATES"}[tier]
        p = self.loop.run("gate", tier, session=name or self.name,
                          env=dict({setting: gates}, **env))
        try:
            results = json.loads(p.stdout)
        except ValueError:
            results = None
        return p, results


@testenv.slow
class TestGateScript(GateCase):
    def test_refuses_without_an_active_session(self):
        self.assertExit(self.loop.run("gate", "worker"), 2)  # LOOP_SESSION unset
        self.assertExit(self.loop.run("gate", "worker", session="no-such-session"), 2)
        self.assertExit(self.loop.run("gate", session=self.name), 2)
        self.assertExit(self.loop.run("gate", "everything", session=self.name), 2)
        self.loop.done(self.name)
        p, _ = self.gate("true")
        self.assertExit(p, 2)
        self.assertIn("not an active session", p.stderr)

    def test_no_gates_pass(self):
        p, results = self.gate("")
        self.assertExit(p, 0)
        self.assertEqual(results, [])

    def test_passes_then_skips_on_the_same_tree_in_any_session(self):
        gates = "echo one\nloop: test -f loop.env"
        p, results = self.gate(gates)
        self.assertExit(p, 0)
        self.assertEqual([(r["repo"], r["result"]) for r in results],
                         [("project", "passed"), ("loop", "passed")])
        with open(results[0]["log"]) as f:
            self.assertIn("one", f.read())
        p, again = self.gate(gates)
        self.assertEqual([r["result"] for r in again], ["skipped", "skipped"])
        self.assertEqual([r["log"] for r in again], [r["log"] for r in results])
        other = self.loop.session("operator", "venus")["name"]
        p, theirs = self.gate(gates, name=other)
        self.assertEqual([r["result"] for r in theirs], ["skipped", "skipped"])
        self.loop.commit(other, "project", "f", "x")
        p, changed = self.gate(gates, name=other)
        self.assertEqual([r["result"] for r in changed], ["passed", "skipped"])

    def test_each_finished_run_is_timed(self):  # R362
        p, results = self.gate("echo one\nfalse")
        self.assertExit(p, 1)
        path = os.path.join(os.path.dirname(results[0]["log"]), "gates.jsonl")
        with open(path) as f:
            lines = [json.loads(line) for line in f]
        self.assertEqual([(x["session"], x["repo"], x["command"], x["rc"]) for x in lines],
                         [(self.name, "project", "echo one", 0), (self.name, "project", "false", 1)])
        for x in lines:
            self.assertGreaterEqual(x["secs"], 0)
            self.assertLessEqual(x["started_at"], x["ended_at"])
            self.assertEqual(x["log"], [r["log"] for r in results if r["command"] == x["command"]][0])
        self.gate("echo one")                      # skipped: not run, so not timed again
        with open(path) as f:
            self.assertEqual(len(f.readlines()), 2)

    def timings(self):
        [path] = self.loop.evidence("gates.jsonl") or [None]
        if not path:
            return []
        with open(path) as f:
            return [json.loads(line) for line in f]

    def test_a_run_waited_on_twice_is_timed_once(self):  # R362
        command = "sleep 1; echo finished"
        p, _ = self.gate(command, GATE_WAIT="0")
        self.assertExit(p, 3)
        self.assertEqual(self.timings(), [])          # not finished: not timed
        self.assertExit(self.gate(command, GATE_WAIT="30")[0], 0)
        self.assertExit(self.gate(command, GATE_WAIT="30")[0], 0)   # skipped now
        [line] = self.timings()
        self.assertEqual((line["rc"], line["killed"]), (0, False))
        self.assertGreaterEqual(line["secs"], 1)

    def test_a_killed_run_has_no_duration(self):  # R362
        p, _ = self.gate("sleep 60", GATE_WAIT="0")
        self.assertExit(p, 3)
        [running] = self.loop.evidence("running-*.json")
        with open(running) as f:
            os.killpg(json.load(f)["pgid"], signal.SIGKILL)
        self.assertExit(self.gate("sleep 60", GATE_WAIT="10")[0], 1)
        [line] = self.timings()
        self.assertEqual((line["rc"], line["killed"], line["secs"], line["ended_at"]),
                         (137, True, None, None))

    def test_tiers_read_their_own_setting(self):
        p = self.loop.run("gate", "validation", session=self.name,
                          env={"WORKER_GATES": "false", "VALIDATION_GATES": "true"})
        self.assertExit(p, 0)
        p = self.loop.run("gate", "worker", session=self.name,
                          env={"WORKER_GATES": "false", "VALIDATION_GATES": "true"})
        self.assertExit(p, 1)

    def test_failure_stops_reports_and_keeps_every_run_as_evidence(self):
        gates = "echo checking; test -f ok\necho never"
        p, results = self.gate(gates)
        self.assertExit(p, 1)
        self.assertEqual([r["result"] for r in results], ["failed"])  # stops at the first
        self.assertIn("gate failed: echo checking; test -f ok (in project)", p.stderr)
        self.assertIn("checking", p.stderr)  # the log's tail
        first = results[0]["log"]
        p, results = self.gate(gates)
        self.assertExit(p, 1)
        second = results[0]["log"]
        self.assertNotEqual(first, second)  # a failure is rerun, into a new log
        self.loop.commit(self.name, "project", "ok", "fixed")
        p, results = self.gate(gates)
        self.assertExit(p, 0)
        self.assertEqual([r["result"] for r in results], ["passed", "passed"])
        for log in (first, second):
            with open(log) as f:
                self.assertIn("checking", f.read())

    def test_exit_and_errexit_in_a_gate_still_record_its_status(self):
        for command, code in (("exit 0", 0), ("exit 4", 1), ("set -e; false; true", 1)):
            with self.subTest(command=command):
                self.assertExit(self.gate(command)[0], code)

    def test_gate_runs_in_the_session_worktree_with_scratch_dir(self):
        scratch = os.path.join(self.loop.root, self.name, "scratch")
        wt = self.loop.worktree(self.name, "project")
        command = (f'test "$(pwd -P)" = "$(cd {wt} && pwd -P)" && '
                   f'test "$SCRATCH_DIR" = "{scratch}" && test -d "$SCRATCH_DIR"')
        p, _ = self.gate(command)
        self.assertExit(p, 0)

    def test_still_running_exits_3_and_a_rerun_waits_on_the_same_run(self):
        command = "sleep 1; echo finished"
        p, results = self.gate(command, GATE_WAIT="0")
        self.assertExit(p, 3)
        self.assertEqual(results[0]["result"], "running")
        p, again = self.gate(command, GATE_WAIT="30")
        self.assertExit(p, 0)
        self.assertEqual((again[0]["result"], again[0]["log"]), ("passed", results[0]["log"]))
        self.assertEqual(len(self.loop.evidence(f"{self.name}-*.log")), 1)

    def test_a_quick_gate_returns_well_under_a_second(self):
        # R34: waiting on the detached run doesn't round a quick gate up to a
        # second. What is timed is that wait: from the gate command's own end (it
        # writes the time) to `gate`'s exit, not the start-up of python, bash and git
        # before it, which a loaded host can stretch past a second (0.88 s once).
        # Best of three distinct runs.
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        waits = []
        for n in range(3):
            end = os.path.join(tmp, f"end{n}")
            p, results = self.gate(f"{shlex.quote(sys.executable)} -c "
                                   f"\"import time; open('{end}', 'w').write(repr(time.time()))\"")
            exited = time.time()
            self.assertExit(p, 0)
            self.assertEqual(results[0]["result"], "passed")
            with open(end) as f:
                waits.append(exited - float(f.read()))
        self.assertLess(min(waits), 0.5, waits)

    def test_killed_gate_counts_as_failed_and_is_rerun(self):
        command = "sleep 60"
        p, results = self.gate(command, GATE_WAIT="0")
        self.assertExit(p, 3)
        [running] = self.loop.evidence("running-*.json")
        with open(running) as f:
            run = json.load(f)
        testenv.kill_handle(f"process:{run['pgid']}:{run['started']}")  # verified: the run it started
        p, failed = self.gate(command, GATE_WAIT="10")
        self.assertExit(p, 1)
        self.assertEqual(failed[0]["log"], results[0]["log"])
        with open(results[0]["log"][:-4] + ".rc") as f:
            self.assertEqual(f.read().strip(), "137")
        p, rerun = self.gate(command, GATE_WAIT="0")
        self.assertExit(p, 3)
        self.assertNotEqual(rerun[0]["log"], results[0]["log"])


class TestEntryPoints(unittest.TestCase):
    def test_old_python_exits_with_a_message(self):
        path = os.path.join(CODE, "tenkm", "__init__.py")
        with open(path) as f, mock.patch.object(sys, "version_info", (3, 7, 16)):
            with self.assertRaises(SystemExit) as e:
                exec(compile(f.read(), path, "exec"), {"__name__": "tenkm"})
        self.assertIn("needs Python 3.9 or later", str(e.exception.code))

    def test_msm_finds_the_root_from_its_code(self):
        tmp = tempfile.mkdtemp(prefix="10km-root-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        testenv.loop_repo(os.path.join(tmp, "central", "loop"))
        env = {k: v for k, v in testenv.clean_env().items() if k not in ("LOOP_ROOT", "MSM_DB")}
        msm = os.path.join(tmp, "central", "loop", "bin", "msm")
        subprocess.run([msm, "init"], env=env, check=True, capture_output=True)
        self.assertTrue(os.path.exists(os.path.join(tmp, ".10km", "loop.db")))


class TestGateWait(unittest.TestCase):
    def test_waiting_on_another_calls_run_polls_quickly_then_backs_off(self):
        # R34: a rerun waiting on a run it didn't start checks often at first,
        # then at most once a second.
        from tenkm import gate
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        sleeper = subprocess.Popen(["sleep", "60"], start_new_session=True)
        self.addCleanup(sleeper.wait)
        self.addCleanup(sleeper.kill)
        run = {"rc": os.path.join(tmp, "gate.rc"), "pgid": sleeper.pid}
        steps = []

        def sleep(seconds):
            steps.append(seconds)
            if len(steps) == 8:
                with open(run["rc"], "w") as f:
                    f.write("0\n")

        with mock.patch.object(gate.time, "sleep", sleep):
            self.assertTrue(gate._wait(run, None, 60))
        self.assertEqual(steps, [0.05, 0.1, 0.2, 0.4, 0.8, 1.0, 1.0, 1.0])

    def test_a_quick_run_gives_its_own_status_whatever_ps_says(self):  # R34
        # A gate that finishes at once must not be taken for killed, even if ps
        # misses its process group.
        from tenkm import gate
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        for command, status in (("true", 0), ("exit 3", 3)):
            run = {"rc": os.path.join(tmp, f"{status}.rc")}
            child = subprocess.Popen(["bash", "-c", gate.recording(command, run["rc"])],
                                     start_new_session=True)
            run["pgid"] = child.pid
            with mock.patch.object(gate.process, "_group_exists", return_value=False):
                self.assertTrue(gate._wait(run, child, 10))
            self.assertEqual(gate._rc(run), status)

    def test_a_late_status_of_another_calls_run_is_not_taken_for_killed(self):  # R34
        from tenkm import gate
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        run = {"rc": os.path.join(tmp, "gate.rc"), "pgid": 999999}
        def write():  # atomically, as the gate's wrapper does: never seen empty
            with open(run["rc"] + ".tmp", "w") as f:
                f.write("0\n")
            os.replace(run["rc"] + ".tmp", run["rc"])
        writer = threading.Timer(0.5, write)
        writer.start()
        self.addCleanup(writer.cancel)
        with mock.patch.object(gate.process, "_group_exists", return_value=False):
            self.assertTrue(gate._wait(run, None, 10))
        self.assertEqual(gate._rc(run), 0)


# --- dispatch ----------------------------------------------------------------

@testenv.slow
class TestDispatchScript(ScriptCase):
    def test_stopped_loop_launches_nothing(self):
        self.loop.contribute()
        self.dispatch()
        self.assertEqual([s["role"] for s in self.loop.sessions()], ["operator"])

    def test_launches_agent_with_prompt_handle_and_environment(self):
        self.loop.start()
        agent = 'env > env.txt; msm session done "$SESSION"'
        out = self.dispatch(LOOP_AGENT=agent)
        [planner] = self.loop.sessions("planner")
        name, directory = planner["name"], planner["working_directory"]
        self.assertIn(f"launched {name} (process:", out)
        self.assertTrue(planner["handle"].startswith("process:"))
        self.assertTrue(wait_for(lambda: self.loop.msm("session", "get", name)["status"]
                                 == "done"))
        env = read_env(os.path.join(directory, "env.txt"))
        prompt = os.path.join(directory, "prompt.txt")
        for key, value in (("SESSION", name), ("LOOP_SESSION", name), ("PROMPT_FILE", prompt),
                           ("LOOP_ROOT", self.loop.root), ("MSM_DB", self.loop.db),
                           ("SCRATCH_DIR", os.path.join(directory, "scratch"))):
            self.assertEqual(env[key], value)
        self.assertIn(name, env["FIRST_MESSAGE"])
        self.assertIn(prompt, env["FIRST_MESSAGE"])
        self.assertEqual(env["PATH"].split(os.pathsep)[0],
                         os.path.join(self.loop.central, "loop", "bin"))
        with open(prompt) as f:
            text = f.read()
        self.assertIn(f"Session: {name}", text)
        self.assertIn("Repos: loop, project", text)
        with open(os.path.join(CODE, "prompts", "planner.md")) as f:
            self.assertIn(f.read(), text)
        self.assertTrue(os.path.exists(os.path.join(directory, "agent.log")))

    def test_agent_path_and_loop_env_reach_agents_and_their_gates(self):  # R384 R338
        tools = testenv.pinned_tools(self)
        loop_bin = os.path.join(self.loop.central, "loop", "bin")
        pinned = os.pathsep.join([loop_bin, tools, os.environ["PATH"]])  # the caller's lacks tools
        testenv.unset_settings(self.loop.root, "AGENT_PATH")
        self.loop.ok("10km", "config", "set", "AGENT_PATH", pinned)
        gates = ('pinned-tool > "$SCRATCH_DIR/gate.txt"; '
                 'printf %s "$PATH" > "$SCRATCH_DIR/gate.path"; '
                 'printf %s "$PROJECT_TOOL" > "$SCRATCH_DIR/gate.tool"')
        with open(os.path.join(self.loop.repo("loop"), "loop.env"), "w") as f:
            f.write(f"WORKER_GATES={shlex.quote(gates)}\n"
                    'PROJECT_TOOL=/opt/project-tool\nPATH="/loop/tools:$PATH"\n')
        self.loop.start()
        agent = ('pinned-tool > tool.txt; printf %s "$PATH" > path.txt; env > env.txt; '
                 'gate worker > gate.json; msm session done "$SESSION"')
        self.dispatch(LOOP_AGENT=agent)
        [planner] = self.loop.sessions("planner")
        name, directory = planner["name"], planner["working_directory"]
        self.assertTrue(wait_for(lambda: self.loop.msm("session", "get", name)["status"]
                                 == "done"))
        path = "/loop/tools" + os.pathsep + pinned  # AGENT_PATH, as loop.env adds to it
        self.assertEqual(testenv.read(os.path.join(directory, "path.txt")), path)
        self.assertEqual(testenv.read(os.path.join(directory, "tool.txt")), "pinned\n")
        env = read_env(os.path.join(directory, "env.txt"))
        self.assertEqual(env["PROJECT_TOOL"], "/opt/project-tool")
        self.assertEqual((env["BACKLOG_SIZE"], env["BUDGET_TOTAL"]), ("50", ""))  # config show's
        for setting in ("AGENT_PATH", "GATE_WAIT"):
            self.assertNotIn(setting, env)  # neither its PATH nor a loop.env setting it lacks
        self.assertIn("WORKER_GATES", env)  # what loop.env sets reaches the agent
        scratch = os.path.join(directory, "scratch")
        self.assertEqual(testenv.read(os.path.join(scratch, "gate.txt")), "pinned\n")
        self.assertEqual(testenv.read(os.path.join(scratch, "gate.path")), path)
        self.assertEqual(testenv.read(os.path.join(scratch, "gate.tool")), "/opt/project-tool")

    def test_without_agent_path_agents_get_the_callers_path(self):  # R384
        testenv.unset_settings(self.loop.root, "AGENT_PATH")
        self.loop.start()
        msm = shlex.quote(os.path.join(BIN, "msm"))  # not on the caller's PATH
        agent = f'printf %s "$PATH" > path.txt; {msm} session done "$SESSION"'
        self.dispatch(LOOP_AGENT=agent)
        [planner] = self.loop.sessions("planner")
        name, directory = planner["name"], planner["working_directory"]
        self.assertTrue(wait_for(lambda: self.loop.msm("session", "get", name)["status"]
                                 == "done"))
        self.assertEqual(testenv.read(os.path.join(directory, "path.txt")),
                         self.loop.env["PATH"])  # no bin directories in front

    def test_rerun_launches_nothing_twice(self):
        self.loop.start()
        self.dispatch()
        self.dispatch()
        self.assertEqual(len(self.loop.sessions("planner")), 1)

    def test_contributions_get_a_curator_in_any_phase(self):
        self.loop.start()
        self.loop.contribute()
        self.dispatch()  # the Planner waits until the operator's work is merged
        self.assertEqual(sorted(s["role"] for s in self.loop.sessions()
                                if s["status"] == "active"), ["curator"])

    def test_workers_up_to_max_then_as_slots_free(self):
        self.loop.start()
        self.loop.plan("a", "b", "c")
        self.dispatch(MAX_CONCURRENT_AGENTS="2")
        workers = self.loop.sessions("worker")
        self.assertEqual(len(workers), 2)
        self.dispatch(MAX_CONCURRENT_AGENTS="2")
        self.assertEqual(len(self.loop.sessions("worker")), 2)
        self.loop.done(workers[0]["name"])
        self.dispatch(MAX_CONCURRENT_AGENTS="2")
        self.assertEqual(len(self.loop.sessions("worker")), 3)
        self.dispatch(MAX_CONCURRENT_AGENTS="5")  # no waiting task: launches fail harmlessly
        self.assertEqual(len(self.loop.sessions("worker")), 3)
        self.assertEqual({t["status"] for t in self.loop.msm("task", "list")},
                         {"done", "active"})
        self.assertEqual(self.loop.sessions("curator"), [])

    def test_agent_limit_caps_every_role_curator_first(self):  # R325
        self.loop.start()
        self.loop.plan("a", "b", "c")
        self.loop.contribute()
        self.dispatch(MAX_CONCURRENT_AGENTS="2")
        self.assertEqual(sorted(s["role"] for s in self.loop.active()), ["curator", "worker"])
        self.dispatch(MAX_CONCURRENT_AGENTS="2")  # at the limit: nothing more
        self.assertEqual(len(self.loop.active()), 2)
        self.dispatch(MAX_CONCURRENT_AGENTS="0")  # no limit
        self.assertEqual(len(self.loop.active("worker")), 3)

    def test_agent_limit_refuses_the_planner_too(self):  # R325
        self.loop.start()
        self.loop.session("operator", "mars")  # operator sessions don't count
        self.loop.session("auditor")  # an agent: it counts
        self.dispatch(MAX_CONCURRENT_AGENTS="1")
        self.assertEqual(self.loop.sessions("planner"), [])
        self.dispatch(MAX_CONCURRENT_AGENTS="2")
        self.assertEqual(len(self.loop.active("planner")), 1)

    def test_agents_get_max_tasks_per_cycle_in_their_environment(self):  # R326
        self.loop.start()
        self.dispatch(LOOP_AGENT="printenv MAX_TASKS_PER_CYCLE > max.txt; sleep 30", MAX_TASKS_PER_CYCLE="3")
        [planner] = self.loop.sessions("planner")
        path = os.path.join(planner["working_directory"], "max.txt")
        self.assertTrue(wait_for(lambda: os.path.exists(path) and os.path.getsize(path)))
        self.assertEqual(testenv.read(path).strip(), "3")

    def test_time_out_sends_sigterm_first_and_relaunches_the_role(self):
        self.loop.start()
        agent = "trap 'echo term > term.txt; exit 0' TERM; touch ready; while :; do sleep 0.1; done"
        self.dispatch(LOOP_AGENT=agent)
        [first] = self.loop.sessions("planner")
        self.assertTrue(wait_for(lambda: os.path.exists(
            os.path.join(first["working_directory"], "ready"))))
        out = self.dispatch(LOOP_AGENT=agent, PLANNER_TIMEOUT="-1", KILL_GRACE="10",
                            LAUNCH_BACKOFF="0")  # relaunched at once: no hold (R401)
        self.assertIn(f"expired {first['name']} (timed out)", out)
        self.assertTrue(os.path.exists(os.path.join(first["working_directory"], "term.txt")))
        planners = {s["name"]: s["status"] for s in self.loop.sessions("planner")}
        self.assertEqual(planners.pop(first["name"]), "expired")
        self.assertEqual(list(planners.values()), ["active"])  # the next Planner
        self.assertEqual(self.loop.msm("issue", "list"), [])  # the stop was confirmed
        # The expired agent can no longer change state.
        p = self.loop.run("msm", "session", "done", first["name"], session=first["name"])
        self.assertError(p, 2)

    def test_agent_ignoring_sigterm_is_killed(self):
        self.loop.start()
        agent = "trap '' TERM; touch ready; while :; do sleep 0.1; done"
        self.dispatch(LOOP_AGENT=agent)
        [first] = self.loop.sessions("planner")
        self.assertTrue(wait_for(lambda: os.path.exists(
            os.path.join(first["working_directory"], "ready"))))
        start = time.time()
        self.dispatch(LOOP_AGENT="sleep 30", PLANNER_TIMEOUT="-1", KILL_GRACE="1")
        self.assertGreaterEqual(time.time() - start, 1)
        self.assertIs(process.alive(None, first["handle"]), False)
        self.assertEqual(self.loop.msm("session", "get", first["name"])["status"], "expired")
        self.assertEqual(self.loop.msm("issue", "list"), [])

    def test_agent_that_died_is_expired_after_the_start_grace(self):
        self.loop.start()
        self.dispatch(LOOP_AGENT="touch exited; exit 1")
        [first] = self.loop.sessions("planner")
        self.assertTrue(wait_for(lambda: os.path.exists(
            os.path.join(first["working_directory"], "exited"))))
        self.dispatch(LOOP_AGENT="sleep 30")  # within START_GRACE: left alone
        self.assertEqual(self.loop.msm("session", "get", first["name"])["status"], "active")
        out = self.dispatch(LOOP_AGENT="sleep 30", START_GRACE="0")
        self.assertIn(f"expired {first['name']} (not running)", out)

    def test_launcher_failure_removes_the_session(self):
        self.loop.start()
        out = self.dispatch(LOOP_AGENT="")
        self.assertIn("launch planner failed", out)
        self.assertEqual(self.loop.sessions(), [])
        self.assertEqual(self.loop.branches("loop"), ["main"])
        self.assertEqual(sorted(os.listdir(self.loop.root)), [".10km", "central"])
        # Once fixed, the next pass launches (no launch backoff hold: R401).
        self.dispatch(LOOP_AGENT="sleep 30", LAUNCH_BACKOFF="0")
        self.assertEqual(len(self.loop.sessions("planner")), 1)

    def test_taken_branch_names_are_retried_then_given_up(self):
        self.loop.start()
        self.loop.git(self.loop.repo("loop"), "branch", "cycle1-planner-aaaaaaaa")
        self.dispatch(**testenv.fixed_suffix(os.path.join(self.tmp, "site")))
        self.assertEqual(self.loop.sessions(), [])

    def test_concurrent_pass_is_skipped(self):
        self.loop.start()
        os.makedirs(os.path.join(self.loop.root, ".10km"), exist_ok=True)
        with open(os.path.join(self.loop.root, ".10km", "dispatch.lock"), "w") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            self.dispatch()
            self.assertEqual(self.loop.sessions(), [])
        self.dispatch()
        self.assertEqual(len(self.loop.sessions("planner")), 1)

    def test_refused_in_a_session(self):  # R384
        self.loop.start()
        for command in (("dispatch",), ("10km", "dispatch")):
            p = self.loop.run(*command, environ={"LOOP_SESSION": "cycle9-worker1-gonegone"})
            self.assertExit(p, 1)
            self.assertIn("10km dispatch: refused in session cycle9-worker1-gonegone "
                          "(LOOP_SESSION is set): run it from the operator's shell. The "
                          "Dispatcher acts for the operator, not for a session.", p.stderr)
        self.assertEqual(self.loop.sessions(), [])  # nothing launched

    def test_broken_config_is_reported_and_the_pass_still_runs(self):
        self.loop.start()
        with open(os.path.join(self.loop.repo("loop"), "loop.env"), "w") as f:
            f.write("if then\n")
        out = self.dispatch()
        self.assertIn("config error", out)
        self.assertEqual(len(self.loop.sessions("planner")), 1)


if __name__ == "__main__":
    unittest.main()
